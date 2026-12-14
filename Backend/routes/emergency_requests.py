"""Emergency intake, exact-stock matching, and donor broadcast fallback."""
from datetime import date, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
from math import atan2, cos, isfinite, radians, sin, sqrt
import json
import re
import secrets

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import case
from sqlalchemy.exc import IntegrityError

from database.database import db
from database.models import (BloodBank, Donor, DonorAlert, DonorResponse,
                             EmergencyRequest, RequestEvent, Stock,
                             StockReservation)
from workflow import create_stock_reservation, record_request_event
from notifications import InAppInboxAdapter
from security import authenticated_user, require_bank_owner

emergency_request_bp = Blueprint(
    "emergency_requests", __name__, url_prefix="/api/emergency-requests"
)

BLOOD_TYPES = {"O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"}
# Red-cell donor compatibility. Blood bank inventory matching stays exact-type only.
DONOR_COMPATIBILITY = {
    "O-": ["O-"], "O+": ["O-", "O+"],
    "A-": ["O-", "A-"], "A+": ["O-", "O+", "A-", "A+"],
    "B-": ["O-", "B-"], "B+": ["O-", "O+", "B-", "B+"],
    "AB-": ["O-", "A-", "B-", "AB-"],
    "AB+": ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"],
}


def normalize_blood_type(value):
    if value is None:
        return None
    value = re.sub(r"\s+", "", str(value).upper())
    for word, symbol in (("POSITIVE", "+"), ("NEGATIVE", "-"),
                         ("PLUS", "+"), ("MINUS", "-"),
                         ("POS", "+"), ("NEG", "-")):
        value = value.replace(word, symbol)
    value = value.replace("0", "O")
    return value if value in BLOOD_TYPES else None


def parse_request_text(text):
    """Small transparent offline parser used when no NLP provider is configured."""
    normalized = (text or "").upper()
    blood_type = None
    for match in re.finditer(r"\b(AB|A|B|O|0)\s*(?:[- ]\s*)?(POSITIVE|NEGATIVE|PLUS|MINUS|POS|NEG|\+|-)(?![A-Z])", normalized):
        blood_type = normalize_blood_type(match.group(1) + match.group(2))
        if blood_type:
            break
    if blood_type is None:
        match = re.search(r"\b(AB|A|B|O|0)\s+(POSITIVE|NEGATIVE|PLUS|MINUS)\b", normalized)
        if match:
            blood_type = normalize_blood_type(match.group(1) + match.group(2))

    units_match = re.search(r"\b(\d+)\s*(?:UNITS?|BAGS?|BOTTLES?)\b", normalized)
    quantity = int(units_match.group(1)) if units_match else None
    if quantity is None:
        word_numbers = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}
        units_match = re.search(r"\b(ONE|TWO|THREE|FOUR|FIVE)\s+(?:UNITS?|BAGS?)\b", normalized)
        quantity = word_numbers[units_match.group(1)] if units_match else None

    if any(word in normalized for word in ("CRITICAL", "URGENT", "EMERGENCY", "ASAP", "IMMEDIATELY")):
        urgency = "critical"
    elif any(word in normalized for word in ("HIGH PRIORITY", "VERY SOON", "SERIOUS")):
        urgency = "high"
    else:
        urgency = "medium"
    return {"blood_type": blood_type, "quantity_units": quantity, "urgency_level": urgency,
            "parser": "offline_rules", "ai_connected": False}


def calculate_distance(lat1, lon1, lat2, lon2):
    earth_radius_km = 6371.0
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    a = min(1.0, max(0.0, a))
    return earth_radius_km * 2 * atan2(sqrt(a), sqrt(1 - a))


def get_compatible_blood_types(blood_type):
    return DONOR_COMPATIBILITY.get(blood_type, [])


def _valid_coordinates(data):
    try:
        lat, lon = float(data["latitude"]), float(data["longitude"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon
    except (KeyError, TypeError, ValueError):
        return None


def _token_digest(token):
    return sha256(token.encode("utf-8")).hexdigest()


def get_notification_adapter():
    adapter = current_app.config.get("DONOR_NOTIFICATION_ADAPTER")
    if adapter is None:
        adapter = InAppInboxAdapter()
        current_app.config["DONOR_NOTIFICATION_ADAPTER"] = adapter
    return adapter


def _request_token_for_key_hash(key_hash, version=1):
    secret = current_app.config["JWT_SECRET_KEY"].encode("utf-8")
    message = f"bloodbridge-request:{key_hash}:{version}".encode("utf-8")
    return hmac_new(secret, message, "sha256").hexdigest()


def _request_token_for_idempotency(key, version=1):
    return _request_token_for_key_hash(_token_digest(key), version)


def request_token_error(emergency):
    supplied = request.headers.get("X-Request-Token", "")
    supplied_hash = _token_digest(supplied) if supplied else ""
    if not emergency.request_token_hash or not supplied or not compare_digest(emergency.request_token_hash, supplied_hash):
        return jsonify({"status": "error", "message": "A valid request tracking token is required"}), 401
    return None


def _existing_request_payload(emergency, token):
    bank = db.session.get(BloodBank, emergency.matched_bank_id) if emergency.matched_bank_id else None
    matched_bank = None
    if bank:
        distance = calculate_distance(emergency.latitude, emergency.longitude, bank.latitude, bank.longitude)
        stock = Stock.query.filter_by(blood_bank_id=bank.id, blood_type=emergency.blood_type).first()
        reservation = StockReservation.query.filter_by(emergency_request_id=emergency.id).first()
        matched_bank = {"blood_bank": bank.to_dict(), "stock": stock.to_dict() if stock else None,
                        "reservation": reservation.to_dict() if reservation else None,
                        "distance_km": round(distance, 2)}
    alerts = DonorAlert.query.filter_by(emergency_request_id=emergency.id).all()
    events = RequestEvent.query.filter_by(emergency_request_id=emergency.id).order_by(RequestEvent.created_at.asc(), RequestEvent.id.asc()).all()
    reservation = StockReservation.query.filter_by(emergency_request_id=emergency.id).first()
    delivery_metadata = get_notification_adapter().response_metadata()
    return {"status": "success", "message": "Request already created for this idempotency key",
            "request": emergency.to_dict(), "request_token": token, "matched_bank": matched_bank,
            "reservation": reservation.to_dict() if reservation else None,
            "events": [event.to_dict() for event in events],
            "donor_alerts": [{
                "alert_status": "available_in_app" if alert.status == "sent" else alert.status,
                **delivery_metadata,
            } for alert in alerts],
            **delivery_metadata,
            "idempotent_replay": True}


def calculate_donor_score(donor, distance):
    score = max(0, 40 - int(distance * 2))
    reasons = ["Potential donor lead selected by approximate distance; blood-centre screening is required"]
    if donor.total_donations:
        score += min(20, donor.total_donations * 4)
        reasons.append("Donation history on file")
    if donor.opted_in_for_alerts:
        score += 10
    return score, reasons


def find_nearest_bank_with_stock(emergency, radius_km=50):
    freshness_cutoff = datetime.utcnow() - timedelta(hours=48)
    query = Stock.query.join(BloodBank).filter(
        Stock.blood_type == emergency.blood_type,
        Stock.units_available >= emergency.units_required,
        Stock.observed_at >= freshness_cutoff,
    )
    if not current_app.config.get("DEMO_MODE", False):
        query = query.filter(BloodBank.verified.is_(True))
    rows = query.all()
    matches = []
    for stock in rows:
        bank = stock.blood_bank
        distance = calculate_distance(emergency.latitude, emergency.longitude,
                                      bank.latitude, bank.longitude)
        if distance <= radius_km:
            matches.append((distance, bank.id, bank, stock))
    if not matches:
        return None
    distance, _, bank, stock = min(matches, key=lambda item: (item[0], item[1]))
    return {"distance_km": distance, "bank": bank, "stock": stock}


def reserve_bank_match(emergency, radius_km=50):
    candidates = []
    freshness_cutoff = datetime.utcnow() - timedelta(hours=48)
    stock_query = Stock.query.join(BloodBank).filter(
        Stock.blood_type == emergency.blood_type,
        Stock.units_available >= emergency.units_required,
        Stock.observed_at >= freshness_cutoff,
    )
    if not current_app.config.get("DEMO_MODE", False):
        stock_query = stock_query.filter(BloodBank.verified.is_(True))
    stock_rows = stock_query.all()
    for stock in stock_rows:
        bank = stock.blood_bank
        distance = calculate_distance(emergency.latitude, emergency.longitude,
                                      bank.latitude, bank.longitude)
        if distance <= radius_km:
            candidates.append((distance, bank.id, bank, stock))
    candidates.sort(key=lambda item: (item[0], item[1]))
    for distance, _, bank, stock in candidates:
        # Conditional SQL update makes the reservation atomic under concurrent requests.
        changed = Stock.query.filter(Stock.id == stock.id).filter(
            Stock.units_available >= emergency.units_required
        ).update({
            Stock.units_available: Stock.units_available - emergency.units_required,
            Stock.reserved_units: Stock.reserved_units + emergency.units_required,
        }, synchronize_session=False)
        if changed:
            db.session.expire(stock)
            previous_status = emergency.status
            emergency.matched_bank_id = bank.id
            emergency.status = "matched_bank"
            reservation = create_stock_reservation(emergency, stock)
            db.session.flush()
            record_request_event(emergency.id, "app_side_hold_created", previous_status,
                                 "matched_bank", actor_type="system")
            return {"blood_bank": bank.to_dict(), "stock": stock.to_dict(),
                    "reservation": reservation.to_dict(), "distance_km": round(distance, 2)}
    return None


def potential_donor_leads(emergency, radius_km=25, limit=5):
    donors = Donor.query.filter(
        Donor.blood_type.in_(get_compatible_blood_types(emergency.blood_type)),
        Donor.opted_in_for_alerts.is_(True),
    ).all()
    today = date.today()
    matches = []
    for donor in donors:
        if donor.last_donation_date and today < donor.last_donation_date + timedelta(days=90):
            continue
        distance = calculate_distance(emergency.latitude, emergency.longitude,
                                      donor.latitude, donor.longitude)
        if distance <= radius_km:
            score, reasons = calculate_donor_score(donor, distance)
            matches.append({"donor": donor, "distance": distance, "score": score, "reasons": reasons})
    return sorted(matches, key=lambda item: (item["distance"], -item["score"]))[:limit]


def create_donor_alerts(emergency, radius_km=25, limit=5):
    alerts = []
    for match in potential_donor_leads(emergency, radius_km, limit):
        donor = match["donor"]
        alert = DonorAlert.query.filter_by(emergency_request_id=emergency.id, donor_id=donor.id).first()
        if alert:
            continue
        adapter = get_notification_adapter()
        adapter.enqueue(emergency.id, donor.id)
        # Requesters receive only a broad distance band, never donor identity or contact.
        distance_band = max(5, int((match["distance"] + 4.999) // 5) * 5)
        alerts.append({"approximate_distance": f"within {distance_band} km",
                       "alert_status": "available_in_app",
                       **adapter.response_metadata()})
    return alerts


def _positive_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    if isinstance(value, str) and not re.fullmatch(r"\d+", value.strip()):
        return None
    try:
        number = int(value)
        return number if 0 < number <= 100 else None
    except (TypeError, ValueError):
        return None


@emergency_request_bp.route("/parse", methods=["POST"])
def parse_request():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    text = data.get("text") or data.get("raw_text") or ""
    if not isinstance(text, str) or not text.strip():
        return jsonify({"status": "error", "message": "text is required"}), 400
    return jsonify({"status": "success", "parsed": parse_request_text(text)})


@emergency_request_bp.route("", methods=["POST"])
@emergency_request_bp.route("/create", methods=["POST"])
def create_emergency_request():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    raw_text = data.get("raw_text") or data.get("text") or ""
    if not isinstance(raw_text, str):
        return jsonify({"status": "error", "message": "raw_text must be text"}), 400
    raw_text = raw_text[:1000]
    parsed = parse_request_text(raw_text)
    blood_type = normalize_blood_type(data.get("blood_type") or parsed["blood_type"])
    quantity = _positive_int(data.get("units_required", data.get("quantity_units", parsed["quantity_units"])))
    urgency = str(data.get("urgency", data.get("urgency_level", parsed["urgency_level"]))).lower()
    coordinates = _valid_coordinates(data)
    if not blood_type:
        return jsonify({"status": "error", "message": "A valid blood_type is required (A+, A-, B+, B-, AB+, AB-, O+, O-)"}), 400
    if not quantity:
        return jsonify({"status": "error", "message": "units_required must be an integer from 1 to 100"}), 400
    if urgency not in {"critical", "high", "medium"}:
        return jsonify({"status": "error", "message": "urgency must be critical, high or medium"}), 400
    if not coordinates:
        return jsonify({"status": "error", "message": "Valid latitude and longitude are required"}), 400
    lat, lon = coordinates
    try:
        bank_radius = float(data.get("bank_radius_km", 50))
        donor_radius = float(data.get("donor_radius_km", 25))
        if not isfinite(bank_radius) or not isfinite(donor_radius):
            raise ValueError
        bank_radius = min(max(bank_radius, 0), 500)
        donor_radius = min(max(donor_radius, 0), 500)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Search radius must be a finite number"}), 400

    for field, limit in (("patient_name", 100), ("requester_name", 100),
                         ("requester_phone", 20), ("hospital_name", 150)):
        if data.get(field) is not None and not isinstance(data.get(field), str):
            return jsonify({"status": "error", "message": f"{field} must be text"}), 400

    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    idempotency_key_hash = None
    idempotency_payload_hash = None
    if idempotency_key:
        if not re.fullmatch(r"[A-Za-z0-9._:-]{16,200}", idempotency_key):
            return jsonify({"status": "error", "message": "Idempotency-Key must be 16-200 safe characters"}), 400
        idempotency_key_hash = _token_digest(idempotency_key)
        canonical_payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        idempotency_payload_hash = _token_digest(canonical_payload)
        previous = EmergencyRequest.query.filter_by(idempotency_key_hash=idempotency_key_hash).first()
        if previous:
            if previous.idempotency_payload_hash != idempotency_payload_hash:
                return jsonify({"status": "error", "message": "Idempotency-Key was already used for a different request"}), 409
            token = _request_token_for_key_hash(previous.idempotency_key_hash, previous.request_token_version or 1)
            return jsonify(_existing_request_payload(previous, token)), 200

    patient_name = (data.get("patient_name") or data.get("requester_name") or "Requester").strip()[:100]
    requester_name = (data.get("requester_name") or data.get("patient_name") or "Requester").strip()[:100]
    request_phone = (data.get("requester_phone") or "").strip()[:20] or None
    hospital_name = (data.get("hospital_name") or "Location provided by requester").strip()[:150]
    request_token = _request_token_for_idempotency(idempotency_key) if idempotency_key else secrets.token_urlsafe(48)
    emergency = EmergencyRequest(
        patient_name=patient_name, requester_name=requester_name,
        requester_phone=request_phone, raw_text=None,
        request_token_hash=_token_digest(request_token),
        idempotency_key_hash=idempotency_key_hash,
        idempotency_payload_hash=idempotency_payload_hash,
        blood_type=blood_type, units_required=quantity,
        hospital_name=hospital_name,
        latitude=lat, longitude=lon, urgency=urgency, status="pending",
    )
    bank_match = None
    alerts = []
    try:
        db.session.add(emergency)
        db.session.flush()
        record_request_event(emergency.id, "submitted", None, "pending", actor_type="requester")
        bank_match = reserve_bank_match(emergency, bank_radius)
        if not bank_match:
            alerts = create_donor_alerts(emergency, donor_radius)
            if alerts:
                record_request_event(emergency.id, "donor_alerts_queued", "pending", "pending", actor_type="system")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if idempotency_key_hash:
            previous = EmergencyRequest.query.filter_by(idempotency_key_hash=idempotency_key_hash).first()
            if previous and previous.idempotency_payload_hash == idempotency_payload_hash:
                token = _request_token_for_key_hash(previous.idempotency_key_hash, previous.request_token_version or 1)
                return jsonify(_existing_request_payload(previous, token)), 200
        raise
    events = RequestEvent.query.filter_by(emergency_request_id=emergency.id).order_by(RequestEvent.created_at.asc(), RequestEvent.id.asc()).all()
    return jsonify({"status": "success", "message": "Emergency request created",
                    "parsed": parsed, "request": emergency.to_dict(),
                    "request_token": request_token,
                    "matched_bank": bank_match, "donor_alerts": alerts,
                    **get_notification_adapter().response_metadata(),
                    "events": [event.to_dict() for event in events],
                    "matching_mode": "exact blood-type demo/partner inventory; compatible opted-in potential donor leads for blood-centre screening",
                    "donor_screening_notice": "Date-based interval is a self-reported reminder only; this app does not determine clinical eligibility.",
                    "demo_data_notice": "Inventory and donors may include simulated demonstration records."}), 201


@emergency_request_bp.route("/<int:request_id>", methods=["DELETE"])
def delete_emergency_request(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error

    reservation = StockReservation.query.filter_by(emergency_request_id=request_id).first()
    if reservation and reservation.status == "active":
        stock = db.session.get(Stock, reservation.stock_id)
        if stock:
            stock.reserved_units = max(0, (stock.reserved_units or 0) - reservation.units)
            stock.units_available += reservation.units
    elif not reservation and emergency.status == "matched_bank" and emergency.matched_bank_id:
        stock = Stock.query.filter_by(blood_bank_id=emergency.matched_bank_id,
                                      blood_type=emergency.blood_type).first()
        if stock:
            stock.reserved_units = max(0, (stock.reserved_units or 0) - emergency.units_required)
            stock.units_available += emergency.units_required

    DonorAlert.query.filter_by(emergency_request_id=request_id).delete(synchronize_session=False)
    DonorResponse.query.filter_by(emergency_request_id=request_id).delete(synchronize_session=False)
    RequestEvent.query.filter_by(emergency_request_id=request_id).delete(synchronize_session=False)
    StockReservation.query.filter_by(emergency_request_id=request_id).delete(synchronize_session=False)
    db.session.delete(emergency)
    db.session.commit()
    return jsonify({"status": "success", "message": "Request and linked activity data deleted"}), 200


@emergency_request_bp.route("", methods=["GET"])
def get_emergency_requests():
    urgency_priority = case(
        (EmergencyRequest.urgency == "critical", 0),
        (EmergencyRequest.urgency == "high", 1),
        else_=2,
    )
    items = EmergencyRequest.query.order_by(urgency_priority, EmergencyRequest.created_at.asc()).limit(100).all()
    return jsonify({"status": "success", "requests": [item.to_dict() for item in items]})


@emergency_request_bp.route("/<int:request_id>/token/rotate", methods=["POST"])
def rotate_request_token(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    old_version = emergency.request_token_version or 1
    new_version = old_version + 1
    new_token = (_request_token_for_key_hash(emergency.idempotency_key_hash, new_version)
                 if emergency.idempotency_key_hash else secrets.token_urlsafe(48))
    changed = EmergencyRequest.query.filter_by(
        id=emergency.id, request_token_version=old_version,
        request_token_hash=emergency.request_token_hash,
    ).update({EmergencyRequest.request_token_hash: _token_digest(new_token),
              EmergencyRequest.request_token_version: new_version}, synchronize_session=False)
    if not changed:
        db.session.rollback()
        return jsonify({"status": "error", "message": "Request token changed concurrently; refresh and retry"}), 409
    db.session.commit()
    return jsonify({"status": "success", "request_id": emergency.id,
                    "request_token": new_token, "message": "Request tracking token rotated"}), 200


@emergency_request_bp.route("/<int:request_id>/status", methods=["GET"])
def get_request_status(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    bank = db.session.get(BloodBank, emergency.matched_bank_id) if emergency.matched_bank_id else None
    alerts = DonorAlert.query.filter_by(emergency_request_id=request_id).all()
    reservation = StockReservation.query.filter_by(emergency_request_id=request_id).first()
    events = RequestEvent.query.filter_by(emergency_request_id=request_id).order_by(RequestEvent.created_at.asc(), RequestEvent.id.asc()).all()
    return jsonify({"status": "success", "request": emergency.to_dict(),
                    "matched_bank": bank.to_dict() if bank else None,
                    "reservation": reservation.to_dict() if reservation else None,
                    "events": [event.to_dict() for event in events],
                    "donor_alerts": [alert.to_dict() for alert in alerts]})


@emergency_request_bp.route("/<int:request_id>/match", methods=["POST"])
def match_request_to_bank(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    if emergency.status != "pending":
        return jsonify({"status": "error", "message": "Request is no longer pending"}), 409
    data = request.get_json(silent=True) or {}
    try:
        radius = min(max(float(data.get("radius_km", 50)), 0), 500)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "radius_km must be numeric"}), 400
    match = reserve_bank_match(emergency, radius)
    if not match:
        db.session.commit()
        return jsonify({"status": "success", "matched": False, "request": emergency.to_dict()}), 200
    db.session.commit()
    return jsonify({"status": "success", "matched": True, "request": emergency.to_dict(), "matched_bank": match}), 200


@emergency_request_bp.route("/<int:request_id>/broadcast", methods=["POST"])
def broadcast_request_to_donors(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    if emergency.status == "matched_bank":
        return jsonify({"status": "error", "message": "Request already matched to a bank"}), 409
    data = request.get_json(silent=True) or {}
    try:
        radius = min(max(float(data.get("radius_km", 25)), 0), 500)
        limit = min(max(int(data.get("limit", 5)), 1), 50)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid radius or limit"}), 400
    alerts = create_donor_alerts(emergency, radius, limit)
    if alerts:
        record_request_event(emergency.id, "donor_alerts_queued", emergency.status,
                             emergency.status, actor_type="requester")
    db.session.commit()
    return jsonify({"status": "success", "request": emergency.to_dict(),
                    "total_in_app_alerts": len(alerts),
                    **get_notification_adapter().response_metadata(),
                    "alerts": alerts})


@emergency_request_bp.route("/<int:request_id>/match-donors", methods=["GET"])
def match_donors(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    matches = potential_donor_leads(emergency, request.args.get("radius", 25, type=float), 5)
    return jsonify({"status": "success", "total_matches": len(matches),
                    "recommended_donors": [{"blood_type": item["donor"].blood_type,
                    "approximate_distance": f"within {max(5, int((item['distance'] + 4.999) // 5) * 5)} km",
                    "approximate_area": "Nearby area; exact donor identity and address hidden"} for item in matches]})


@emergency_request_bp.route("/<int:request_id>/alert-donors", methods=["POST"])
def alert_donors(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    data = request.get_json(silent=True) or {}
    try:
        alerts = create_donor_alerts(emergency, min(max(float(data.get("radius_km", 25)), 0), 500), min(max(int(data.get("limit", 5)), 1), 50))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid radius or limit"}), 400
    if alerts:
        record_request_event(emergency.id, "donor_alerts_queued", emergency.status,
                             emergency.status, actor_type="requester")
    db.session.commit()
    return jsonify({"status": "success", "emergency_id": request_id, "total_alerts_sent": len(alerts), "alerts": alerts})


@emergency_request_bp.route("/<int:request_id>/responses", methods=["GET"])
def get_donor_responses(request_id):
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    access_error = request_token_error(emergency)
    if access_error:
        return access_error
    responses = DonorResponse.query.filter_by(emergency_request_id=request_id).all()
    return jsonify({"status": "success", "total_responses": len(responses),
                    "responses": [{"response": row.response} for row in responses]})


@emergency_request_bp.route("/<int:request_id>/status", methods=["PUT"])
def update_emergency_status(request_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    emergency = db.session.get(EmergencyRequest, request_id)
    if not emergency:
        return jsonify({"status": "error", "message": "Emergency request not found"}), 404
    new_status = data.get("status")
    transitions = {
        "pending": {"cancelled", "expired"},
        "matched_bank": {"fulfilled", "cancelled", "expired"},
        "matched_donor": {"fulfilled", "cancelled", "expired"},
        "fulfilled": set(), "expired": set(), "cancelled": set(),
    }
    if new_status not in transitions:
        return jsonify({"status": "error", "message": "Invalid status"}), 400
    if new_status not in transitions.get(emergency.status, set()):
        return jsonify({"status": "error", "message": f"Cannot transition request from {emergency.status} to {new_status}"}), 409

    # A requester capability cannot attest that a blood centre fulfilled a
    # partner-matched request. Production fulfillment belongs to that bank owner.
    bank_actor_id = None
    if new_status == "fulfilled" and emergency.status == "matched_bank" and emergency.matched_bank_id:
        if not current_app.config.get("AUTH_BYPASS", False):
            bank = db.session.get(BloodBank, emergency.matched_bank_id)
            bank_error = require_bank_owner(bank) if bank else None
            if bank_error:
                return bank_error
            bank_user, bank_auth_error = authenticated_user()
            if bank_auth_error:
                return bank_auth_error
            bank_actor_id = bank_user.id
            latest_bank_response = (RequestEvent.query.filter(
                RequestEvent.emergency_request_id == emergency.id,
                RequestEvent.event_type.in_(("bank_acknowledged", "bank_needs_callback")),
            ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).first())
            if not latest_bank_response or latest_bank_response.event_type != "bank_acknowledged":
                return jsonify({"status": "error", "message": "The bank owner must acknowledge this request in the partner queue before marking it fulfilled"}), 409
    else:
        token_error = request_token_error(emergency)
        if token_error and not current_app.config.get("AUTH_BYPASS", False):
            return token_error
        if token_error and new_status != "fulfilled":
            return token_error

    previous_status = emergency.status
    changed = EmergencyRequest.query.filter_by(id=emergency.id, status=previous_status).update(
        {EmergencyRequest.status: new_status}, synchronize_session=False)
    if not changed:
        db.session.rollback()
        return jsonify({"status": "error", "message": "Request status changed concurrently; refresh and retry"}), 409
    db.session.expire(emergency)

    if previous_status == "matched_bank" and new_status in {"fulfilled", "cancelled", "expired"}:
        reservation = StockReservation.query.filter_by(emergency_request_id=emergency.id).first()
        if reservation and reservation.status == "active":
            reservation_changed = StockReservation.query.filter_by(id=reservation.id, status="active").update(
                {StockReservation.status: "consumed" if new_status == "fulfilled" else "released"},
                synchronize_session=False)
            if not reservation_changed:
                db.session.rollback()
                return jsonify({"status": "error", "message": "Reservation changed concurrently; refresh and retry"}), 409
            stock = db.session.get(Stock, reservation.stock_id)
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - reservation.units)
                if new_status in {"cancelled", "expired"}:
                    stock.units_available += reservation.units
        elif not reservation:
            # Compatibility for legacy matched requests created before reservation rows existed.
            stock = Stock.query.filter_by(blood_bank_id=emergency.matched_bank_id,
                                          blood_type=emergency.blood_type).first()
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - emergency.units_required)
                if new_status in {"cancelled", "expired"}:
                    stock.units_available += emergency.units_required
        emergency.matched_bank_id = None if new_status != "fulfilled" else emergency.matched_bank_id

    if new_status in {"fulfilled", "cancelled", "expired"}:
        for alert in DonorAlert.query.filter_by(emergency_request_id=emergency.id).all():
            if alert.status == "sent":
                alert.status = "expired"
    if new_status != "fulfilled" and previous_status == "matched_bank":
        emergency.matched_bank_id = None
    record_request_event(
        emergency.id, new_status, previous_status, new_status,
        actor_type="bank" if new_status == "fulfilled" and previous_status == "matched_bank" else "requester",
        actor_id=bank_actor_id,
    )
    db.session.commit()
    return jsonify({"status": "success", "request": emergency.to_dict()})
