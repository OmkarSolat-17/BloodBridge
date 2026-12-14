from math import atan2, cos, radians, sin, sqrt
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import case

from database.database import db
from database.models import (BloodBank, EmergencyRequest, RequestEvent, Stock,
                             StockReservation)
from security import authenticated_user, require_bank_owner, require_role
from workflow import record_request_event

blood_bank_bp = Blueprint("blood_banks", __name__, url_prefix="/api/blood-banks")
BLOOD_TYPES = {"O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"}


def calculate_distance(lat1, lon1, lat2, lon2):
    earth_radius_km = 6371.0
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    a = min(1.0, max(0.0, a))
    return earth_radius_km * 2 * atan2(sqrt(a), sqrt(1 - a))


def _coordinates(lat, lon):
    try:
        latitude, longitude = float(lat), float(lon)
        if -90 <= latitude <= 90 and -180 <= longitude <= 180:
            return latitude, longitude
    except (TypeError, ValueError):
        pass
    return None


def _whole_units(value, allow_zero=True):
    if isinstance(value, bool):
        return None
    try:
        units = int(value)
        if str(value).strip() != str(units):
            return None
        if (units >= 0 if allow_zero else units > 0) and units <= 100000:
            return units
    except (TypeError, ValueError):
        pass
    return None


@blood_bank_bp.route("/mine", methods=["GET"])
def get_owned_banks():
    user, error = require_role("blood_bank")
    if error:
        return error
    banks = BloodBank.query.filter_by(owner_user_id=user.id).order_by(BloodBank.name).all()
    return jsonify({"status": "success", "count": len(banks),
                    "blood_banks": [bank.to_dict() for bank in banks]})


@blood_bank_bp.route("/register", methods=["POST"])
def register_blood_bank():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    coordinates = _coordinates(data.get("latitude"), data.get("longitude"))
    if not name or len(name) > 150 or not coordinates:
        return jsonify({"status": "error", "message": "A name (1-150 characters) and valid latitude/longitude are required"}), 400
    owner_user_id = None
    if not current_app.config.get("AUTH_BYPASS", False):
        owner, error = require_role("blood_bank")
        if error:
            return error
        owner_user_id = owner.id
    bank = BloodBank(name=name, owner_user_id=owner_user_id,
                     latitude=coordinates[0], longitude=coordinates[1],
                     contact_phone=(str(data.get("contact_phone", "")).strip()[:20] or None),
                     verified=False)
    db.session.add(bank)
    db.session.commit()
    return jsonify({"status": "success", "message": "Blood bank registered; verification is still required",
                    "blood_bank": bank.to_dict()}), 201


@blood_bank_bp.route("/<int:blood_bank_id>/requests", methods=["GET"])
def get_bank_requests(blood_bank_id):
    bank = db.session.get(BloodBank, blood_bank_id)
    if not bank:
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    access_error = require_bank_owner(bank)
    if access_error:
        return access_error
    urgency_priority = case(
        (EmergencyRequest.urgency == "critical", 0),
        (EmergencyRequest.urgency == "high", 1),
        else_=2,
    )
    requests = (EmergencyRequest.query
                .filter_by(matched_bank_id=blood_bank_id, status="matched_bank")
                .order_by(urgency_priority, EmergencyRequest.created_at.asc()).limit(100).all())
    items = []
    for emergency in requests:
        item = emergency.to_dict()
        item["destination"] = emergency.hospital_name
        latest_response = (RequestEvent.query.filter(
            RequestEvent.emergency_request_id == emergency.id,
            RequestEvent.event_type.in_(("bank_acknowledged", "bank_needs_callback")),
        ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).first())
        item["bank_response_state"] = latest_response.event_type if latest_response else None
        item["distance_km"] = round(calculate_distance(
            bank.latitude, bank.longitude, emergency.latitude, emergency.longitude), 1)
        items.append(item)
    return jsonify({"status": "success", "count": len(items), "requests": items})


@blood_bank_bp.route("/<int:blood_bank_id>/requests/<int:request_id>/response", methods=["POST"])
def record_bank_request_response(blood_bank_id, request_id):
    bank = db.session.get(BloodBank, blood_bank_id)
    emergency = db.session.get(EmergencyRequest, request_id)
    if not bank or not emergency or emergency.matched_bank_id != bank.id:
        return jsonify({"status": "error", "message": "Matched request not found for this bank"}), 404
    if emergency.status != "matched_bank":
        return jsonify({"status": "error", "message": "Request is no longer awaiting a bank response"}), 409
    access_error = require_bank_owner(bank)
    if access_error:
        return access_error
    user, auth_error = authenticated_user()
    if auth_error:
        return auth_error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    action = data.get("action")
    if action not in {"acknowledge", "needs_callback", "decline"}:
        return jsonify({"status": "error", "message": "action must be acknowledge, needs_callback, or decline"}), 400

    previous = (RequestEvent.query.filter(
        RequestEvent.emergency_request_id == emergency.id,
        RequestEvent.event_type.in_(("bank_acknowledged", "bank_needs_callback")),
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).first())
    previous_action = previous.event_type if previous else None
    allowed = {
        None: {"acknowledge", "needs_callback", "decline"},
        "bank_acknowledged": {"needs_callback", "decline"},
        "bank_needs_callback": {"acknowledge", "decline"},
    }
    if action not in allowed.get(previous_action, set()):
        return jsonify({"status": "error", "message": "That bank response has already been recorded"}), 409

    actor_id = user.id
    if action == "decline":
        changed = EmergencyRequest.query.filter_by(
            id=emergency.id, status="matched_bank", matched_bank_id=bank.id,
        ).update({EmergencyRequest.status: "pending",
                  EmergencyRequest.matched_bank_id: None}, synchronize_session=False)
        if not changed:
            db.session.rollback()
            return jsonify({"status": "error", "message": "Request changed concurrently; refresh and retry"}), 409
        reservation = StockReservation.query.filter_by(
            emergency_request_id=emergency.id, status="active",
        ).first()
        if reservation:
            released = StockReservation.query.filter_by(
                id=reservation.id, status="active",
            ).update({StockReservation.status: "released"}, synchronize_session=False)
            if not released:
                db.session.rollback()
                return jsonify({"status": "error", "message": "Reservation changed concurrently; refresh and retry"}), 409
            stock = db.session.get(Stock, reservation.stock_id)
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - reservation.units)
                stock.units_available += reservation.units
        else:
            # Older matched requests predate reservation rows but decremented counters directly.
            stock = Stock.query.filter_by(blood_bank_id=bank.id,
                                          blood_type=emergency.blood_type).first()
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - emergency.units_required)
                stock.units_available += emergency.units_required
        db.session.expire(emergency)
        record_request_event(emergency.id, "bank_declined", "matched_bank", "pending",
                             actor_type="bank", actor_id=actor_id)
        # In-app fallback only: no external donor notification provider is configured.
        from routes.emergency_requests import create_donor_alerts
        alerts = create_donor_alerts(emergency, radius_km=25, limit=5)
        if alerts:
            record_request_event(emergency.id, "donor_alerts_queued", "pending", "pending",
                                 actor_type="system")
        db.session.commit()
        return jsonify({"status": "success", "request": emergency.to_dict(),
                        "bank_response": "declined", "fallback_alerts_queued": len(alerts),
                        "notification_delivery": "in-app only; no external provider configured"}), 200

    event_type = "bank_acknowledged" if action == "acknowledge" else "bank_needs_callback"
    record_request_event(emergency.id, event_type, "matched_bank", "matched_bank",
                         actor_type="bank", actor_id=actor_id)
    db.session.commit()
    return jsonify({"status": "success", "request": emergency.to_dict(),
                    "bank_response": event_type,
                    "note": "Recorded by this bank account in BloodBridge; this is not an external system confirmation."}), 200


@blood_bank_bp.route("", methods=["GET"])
def get_blood_banks():
    query = BloodBank.query
    if not current_app.config.get("DEMO_MODE", False):
        query = query.filter(BloodBank.verified.is_(True))
    banks = query.order_by(BloodBank.name).all()
    return jsonify({"status": "success", "count": len(banks), "blood_banks": [bank.to_dict() for bank in banks]})


@blood_bank_bp.route("/<int:blood_bank_id>/stock", methods=["GET"])
def get_stock(blood_bank_id):
    bank = db.session.get(BloodBank, blood_bank_id)
    if not bank or (not current_app.config.get("DEMO_MODE", False) and not bank.verified):
        return jsonify({"status": "error", "message": "Verified blood bank not found"}), 404
    rows = Stock.query.filter_by(blood_bank_id=blood_bank_id).order_by(Stock.blood_type).all()
    return jsonify({"status": "success", "blood_bank_id": blood_bank_id,
                    "stock": [row.to_dict() for row in rows]})


@blood_bank_bp.route("/<int:blood_bank_id>/stock", methods=["POST"])
def update_stock(blood_bank_id):
    data = request.get_json(silent=True) or {}
    blood_type = str(data.get("blood_type", "")).upper()
    units = _whole_units(data.get("units_available"))
    if blood_type not in BLOOD_TYPES or units is None:
        return jsonify({"status": "error", "message": "blood_type must be valid and units_available a non-negative whole number"}), 400
    bank = db.session.get(BloodBank, blood_bank_id)
    if not bank:
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    access_error = require_bank_owner(bank)
    if access_error:
        return access_error
    stock = Stock.query.filter_by(blood_bank_id=blood_bank_id, blood_type=blood_type).first()
    source = "simulated demo data" if current_app.config.get("DEMO_MODE", False) else "bank-submitted; unverified"
    verification_state = "simulated" if current_app.config.get("DEMO_MODE", False) else "unverified"
    if stock:
        stock.units_available = units
        stock.source = source
        stock.observed_at = datetime.utcnow()
        stock.verification_state = verification_state
    else:
        stock = Stock(blood_bank_id=blood_bank_id, blood_type=blood_type,
                      units_available=units, reserved_units=0, source=source,
                      observed_at=datetime.utcnow(), verification_state=verification_state)
        db.session.add(stock)
    db.session.commit()
    return jsonify({"status": "success", "message": "Stock updated; availability must still be confirmed directly with the blood bank",
                    "stock": stock.to_dict()}), 200


@blood_bank_bp.route("/<int:blood_bank_id>/stock/reserve", methods=["POST"])
def reserve_stock(blood_bank_id):
    # Avoid untracked counter changes until reservations have a durable request
    # link, lifecycle, and release/consume audit trail.
    return jsonify({"status": "error",
                    "message": "Manual stock reservations are disabled until request-linked reservation tracking is available"}), 410


@blood_bank_bp.route("/nearby", methods=["GET"])
def get_nearby_blood_banks():
    latitude = request.args.get("lat", request.args.get("latitude"))
    longitude = request.args.get("long", request.args.get("longitude"))
    coordinates = _coordinates(latitude, longitude)
    try:
        radius = float(request.args.get("radius", 25))
        if not 0 <= radius <= 500:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "radius must be between 0 and 500 km"}), 400
    if not coordinates:
        return jsonify({"status": "error", "message": "Valid lat/latitude and long/longitude are required"}), 400
    nearby = []
    bank_query = BloodBank.query
    if not current_app.config.get("DEMO_MODE", False):
        bank_query = bank_query.filter(BloodBank.verified.is_(True))
    for bank in bank_query.all():
        distance = calculate_distance(*coordinates, bank.latitude, bank.longitude)
        if distance <= radius:
            item = bank.to_dict()
            item["distance_km"] = round(distance, 2)
            item["stock"] = [row.to_dict() for row in bank.stock]
            nearby.append(item)
    nearby.sort(key=lambda item: (item["distance_km"], item["id"]))
    return jsonify({"status": "success", "radius_km": radius,
                    "count": len(nearby), "blood_banks": nearby})
