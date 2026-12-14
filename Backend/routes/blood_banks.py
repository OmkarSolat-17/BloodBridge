from math import atan2, cos, radians, sin, sqrt

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import case

from database.database import db
from database.models import BloodBank, EmergencyRequest, Stock
from security import require_bank_owner, require_role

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
    if not current_app.config.get("DEMO_MODE", False):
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
        item["distance_km"] = round(calculate_distance(
            bank.latitude, bank.longitude, emergency.latitude, emergency.longitude), 1)
        items.append(item)
    return jsonify({"status": "success", "count": len(items), "requests": items})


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
    if stock:
        stock.units_available = units
    else:
        stock = Stock(blood_bank_id=blood_bank_id, blood_type=blood_type,
                      units_available=units, reserved_units=0)
        db.session.add(stock)
    db.session.commit()
    return jsonify({"status": "success", "message": "Stock updated; availability must still be confirmed directly with the blood bank",
                    "stock": stock.to_dict()}), 200


@blood_bank_bp.route("/<int:blood_bank_id>/stock/reserve", methods=["POST"])
def reserve_stock(blood_bank_id):
    data = request.get_json(silent=True) or {}
    blood_type = str(data.get("blood_type", "")).upper()
    units = _whole_units(data.get("units_required"), allow_zero=False)
    if blood_type not in BLOOD_TYPES or units is None:
        return jsonify({"status": "error", "message": "Valid blood_type and positive whole units_required are required"}), 400
    bank = db.session.get(BloodBank, blood_bank_id)
    if not bank:
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    access_error = require_bank_owner(bank)
    if access_error:
        return access_error
    stock = Stock.query.filter_by(blood_bank_id=blood_bank_id, blood_type=blood_type).first()
    if not stock:
        return jsonify({"status": "error", "message": "Blood stock not found"}), 404
    if stock.units_available < units:
        return jsonify({"status": "error", "message": "Insufficient blood stock",
                        "available_units": stock.units_available, "requested_units": units}), 409
    stock.units_available -= units
    stock.reserved_units = (stock.reserved_units or 0) + units
    db.session.commit()
    return jsonify({"status": "success", "message": "Blood units reserved in demo registry",
                    "reservation": {"blood_bank_id": blood_bank_id, "blood_type": blood_type,
                                    "units_reserved": units, "units_remaining": stock.units_available,
                                    "reserved_units": stock.reserved_units}}), 200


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
