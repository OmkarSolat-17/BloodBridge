from flask import Blueprint, request, jsonify
from database.database import db
from database.models import (Donor, DonorConsentEvent, DonorAlert, DonorResponse,
                             EmergencyRequest, RequestEvent, User)

DONOR_CONSENT_NOTICE_VERSION = "1.0"
from datetime import date, timedelta, datetime
import secrets
from hmac import compare_digest
from hashlib import sha256
from math import isfinite
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from workflow import record_request_event

donor_bp = Blueprint(
    "donors",
    __name__,
    url_prefix="/api/donors"
)


def donor_token_error(donor):
    supplied = request.headers.get("X-Donor-Token", "")
    supplied_hash = sha256(supplied.encode("utf-8")).hexdigest() if supplied else ""
    if not donor.access_token_hash or not supplied or not compare_digest(donor.access_token_hash, supplied_hash):
        return jsonify({"status": "error", "message": "A valid donor profile token is required"}), 401
    return None

@donor_bp.route("/<int:donor_id>/token/rotate", methods=["POST"])
def rotate_donor_token(donor_id):
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"status": "error", "message": "Donor not found"}), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error
    old_hash = donor.access_token_hash
    new_token = secrets.token_urlsafe(48)
    changed = Donor.query.filter_by(id=donor.id, access_token_hash=old_hash).update(
        {Donor.access_token_hash: sha256(new_token.encode("utf-8")).hexdigest()},
        synchronize_session=False,
    )
    if not changed:
        db.session.rollback()
        return jsonify({"status": "error", "message": "Donor token changed concurrently; refresh and retry"}), 409
    db.session.commit()
    return jsonify({"status": "success", "donor_id": donor.id,
                    "access_token": new_token, "message": "Donor capability rotated"}), 200


# ============================================================
# STEP 4C
# GET DONOR PROFILE USING USER ID
# ============================================================

@donor_bp.route("/user/<int:user_id>", methods=["GET"])
def get_donor_by_user(user_id):

    # --------------------------------------------------------
    # Verify that the logged-in user is requesting
    # their own donor profile
    # --------------------------------------------------------

    verify_jwt_in_request()

    current_user_id = get_jwt_identity()

    try:
        current_user_id = int(current_user_id)
    except (TypeError, ValueError):
        return jsonify({
            "status": "error",
            "message": "Invalid user identity"
        }), 401


    if current_user_id != user_id:
        return jsonify({
            "status": "error",
            "message": "You are not authorized to access this donor profile"
        }), 403


    # --------------------------------------------------------
    # FIND DONOR USING USER ID
    # --------------------------------------------------------

    donor = Donor.query.filter_by(
        user_id=user_id
    ).first()


    if not donor:
        return jsonify({
            "status": "error",
            "message": "Donor profile not found for this user"
        }), 404


    # --------------------------------------------------------
    # SUCCESS
    # --------------------------------------------------------

    return jsonify({
        "status": "success",
        "donor": donor.to_dict()
    }), 200


@donor_bp.route("/register", methods=["POST"])
def register_donor():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    verify_jwt_in_request(optional=True)
    user_id = get_jwt_identity()
    user_id = int(user_id) if user_id is not None else None

    required_fields = ("name", "phone", "blood_type", "latitude", "longitude")
    missing = [field for field in required_fields if data.get(field) in (None, "")]
    if missing:
        return jsonify({"status": "error", "message": f"Missing required fields: {', '.join(missing)}"}), 400

    if any(not isinstance(data[field], str) for field in ("name", "phone", "blood_type")):
        return jsonify({"status": "error", "message": "name, phone and blood_type must be text"}), 400
    name = data["name"].strip()
    phone = data["phone"].strip()
    blood_type = data["blood_type"].strip().upper()
    if len(name) > 100 or len(phone) > 20:
        return jsonify({"status": "error", "message": "Name or phone is too long"}), 400
    if blood_type not in {"O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"}:
        return jsonify({"status": "error", "message": "Invalid blood_type"}), 400
    try:
        latitude, longitude = float(data["latitude"]), float(data["longitude"])
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "latitude and longitude must be valid coordinates"}), 400
    last_donation = None
    if data.get("last_donation_date"):
        try:
            last_donation = datetime.strptime(data["last_donation_date"], "%Y-%m-%d").date()
            if last_donation > date.today():
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "last_donation_date must be a past or current YYYY-MM-DD date"}), 400
    opted_in = data.get("opted_in_for_alerts", False)
    if not isinstance(opted_in, bool):
        return jsonify({"status": "error", "message": "opted_in_for_alerts must be an explicit boolean"}), 400
    if Donor.query.filter_by(phone=phone).first():
        return jsonify({"status": "error", "message": "A donor profile with this phone already exists"}), 409

    donor_token = secrets.token_urlsafe(48)
    donor = Donor(user_id=user_id, access_token_hash=sha256(donor_token.encode("utf-8")).hexdigest(),
                  name=name, phone=phone, blood_type=blood_type,
                  latitude=latitude, longitude=longitude, last_donation_date=last_donation,
                  total_donations=0, opted_in_for_alerts=opted_in)
    db.session.add(donor)
    db.session.flush()
    if opted_in:
        db.session.add(DonorConsentEvent(donor_id=donor.id, action="granted",
                                         notice_version=DONOR_CONSENT_NOTICE_VERSION))
    db.session.commit()
    return jsonify({"status": "success", "message": "Donor registered successfully",
                    "donor": donor.to_dict(), "access_token": donor_token,
                    "consent_notice_version": DONOR_CONSENT_NOTICE_VERSION if opted_in else None}), 201

def donor_interval_reminder_payload(donor):
    if donor.last_donation_date is None:
        return {
            "interval_reminder_passed": None,
            "next_reminder_date": None,
            "days_until_reminder": None,
            "basis": "No last-donation date provided; interval cannot be estimated.",
            "not_clinical_clearance": True,
        }

    next_reminder_date = donor.last_donation_date + timedelta(days=90)
    days_remaining = (next_reminder_date - date.today()).days
    return {
        "interval_reminder_passed": date.today() >= next_reminder_date,
        "last_donation_date": donor.last_donation_date.isoformat(),
        "next_reminder_date": next_reminder_date.isoformat(),
        "days_until_reminder": max(days_remaining, 0),
        "basis": "A fixed 90-day self-reported interval reminder only.",
        "not_clinical_clearance": True,
    }

@donor_bp.route("", methods=["GET"])
def get_donors():
    donors = Donor.query.all()
    counts = {}
    for donor in donors:
        counts[donor.blood_type] = counts.get(donor.blood_type, 0) + 1
    return jsonify({"status": "success", "count": len(donors), "blood_group_counts": counts})

@donor_bp.route("/<int:donor_id>", methods=["GET"])
def get_donor(donor_id):

    donor = db.session.get(Donor, donor_id)

    if not donor:
        return jsonify({
            "status": "error",
            "message": "Donor not found"
        }), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error

    return jsonify({
        "status": "success",
        "donor": donor.to_dict(),
        "interval_reminder": donor_interval_reminder_payload(donor),
        "impact": {"total_donations": donor.total_donations}
    }), 200

@donor_bp.route("/<int:donor_id>/eligibility", methods=["GET"])
def check_donor_eligibility(donor_id):

    donor = db.session.get(Donor, donor_id)

    if not donor:
        return jsonify({
            "status": "error",
            "message": "Donor not found"
        }), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error

    payload = donor_interval_reminder_payload(donor)
    payload.update({
        "status": "success",
        "donor_id": donor.id
    })

    return jsonify(payload), 200

@donor_bp.route("/<int:donor_id>/preferences", methods=["PUT"])
def update_alert_preferences(donor_id):
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"status": "error", "message": "Donor not found"}), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    value = data.get("opted_in_for_alerts")
    if not isinstance(value, bool):
        return jsonify({"status": "error", "message": "opted_in_for_alerts must be a boolean"}), 400
    if donor.opted_in_for_alerts != value:
        donor.opted_in_for_alerts = value
        db.session.add(DonorConsentEvent(
            donor_id=donor.id,
            action="granted" if value else "withdrawn",
            notice_version=DONOR_CONSENT_NOTICE_VERSION,
        ))
        if not value:
            DonorAlert.query.filter_by(donor_id=donor.id, status="sent").update(
                {DonorAlert.status: "expired"}, synchronize_session=False
            )
    db.session.commit()
    return jsonify({"status": "success", "message": "Alert preference updated",
                    "donor": donor.to_dict(), "consent_notice_version": DONOR_CONSENT_NOTICE_VERSION}), 200


@donor_bp.route("/<int:donor_id>/donations", methods=["POST"])
def log_donation(donor_id):
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"status": "error", "message": "Donor not found"}), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    try:
        donation_date = datetime.strptime(data.get("donation_date", date.today().isoformat()), "%Y-%m-%d").date()
        if donation_date > date.today():
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "donation_date must be a past or current YYYY-MM-DD date"}), 400
    donor.last_donation_date = donation_date
    donor.total_donations = (donor.total_donations or 0) + 1
    db.session.commit()
    return jsonify({"status": "success", "message": "Donation logged successfully",
                    "donor": donor.to_dict(), "interval_reminder": donor_interval_reminder_payload(donor)}), 200

# ============================================================
# STEP 6C
# UPDATE DONOR PROFILE
# ============================================================

@donor_bp.route("/<int:donor_id>", methods=["PUT"])
def update_donor(donor_id):
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"status": "error", "message": "Donor not found"}), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400

    if "name" in data:
        if not isinstance(data["name"], str) or not data["name"].strip() or len(data["name"].strip()) > 100:
            return jsonify({"status": "error", "message": "name must contain 1-100 characters"}), 400
        donor.name = data["name"].strip()
    if "phone" in data:
        if not isinstance(data["phone"], str) or not data["phone"].strip() or len(data["phone"].strip()) > 20:
            return jsonify({"status": "error", "message": "phone must contain 1-20 characters"}), 400
        phone = data["phone"].strip()
        duplicate = Donor.query.filter(Donor.phone == phone, Donor.id != donor.id).first()
        if duplicate:
            return jsonify({"status": "error", "message": "A donor profile with this phone already exists"}), 409
        donor.phone = phone
    if "blood_type" in data:
        if not isinstance(data["blood_type"], str) or data["blood_type"].strip().upper() not in {"O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"}:
            return jsonify({"status": "error", "message": "Invalid blood_type"}), 400
        donor.blood_type = data["blood_type"].strip().upper()
    if "last_donation_date" in data:
        value = data["last_donation_date"]
        if value in (None, ""):
            donor.last_donation_date = None
        else:
            try:
                parsed_date = date.fromisoformat(value) if isinstance(value, str) else None
                if parsed_date is None or parsed_date > date.today():
                    raise ValueError
                donor.last_donation_date = parsed_date
            except (TypeError, ValueError):
                return jsonify({"status": "error", "message": "last_donation_date must be a past or current YYYY-MM-DD date"}), 400
    if "latitude" in data or "longitude" in data:
        if "latitude" not in data or "longitude" not in data:
            return jsonify({"status": "error", "message": "latitude and longitude must be updated together"}), 400
        try:
            latitude, longitude = float(data["latitude"]), float(data["longitude"])
            if not isfinite(latitude) or not isfinite(longitude) or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError
            donor.latitude, donor.longitude = latitude, longitude
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Valid latitude and longitude are required"}), 400
    if "opted_in_for_alerts" in data:
        value = data["opted_in_for_alerts"]
        if not isinstance(value, bool):
            return jsonify({"status": "error", "message": "opted_in_for_alerts must be a boolean"}), 400
        if donor.opted_in_for_alerts != value:
            donor.opted_in_for_alerts = value
            db.session.add(DonorConsentEvent(donor_id=donor.id,
                                             action="granted" if value else "withdrawn",
                                             notice_version=DONOR_CONSENT_NOTICE_VERSION))
            if not value:
                DonorAlert.query.filter_by(donor_id=donor.id, status="sent").update(
                    {DonorAlert.status: "expired"}, synchronize_session=False)
    if donor.user_id and "name" in data:
        user = db.session.get(User, donor.user_id)
        if user:
            user.name = donor.name
    db.session.commit()
    return jsonify({"status": "success", "message": "Donor profile updated successfully",
                    "donor": donor.to_dict()}), 200

@donor_bp.route("/<int:donor_id>", methods=["DELETE"])
def delete_donor(donor_id):

    donor = db.session.get(Donor, donor_id)


    if not donor:
        return jsonify({
            "status":"error",
            "message":"Donor not found"
        }),404


    token_error = donor_token_error(donor)
    if token_error:
        return token_error

    # Retain no donor-linked alert/response records after erasure. If this donor
    # had won a request, return it to pending so the requester can try another path.
    matched_requests = EmergencyRequest.query.filter_by(matched_donor_id=donor.id, status="matched_donor").all()
    for emergency in matched_requests:
        emergency.matched_donor_id = None
        emergency.status = "pending"
        record_request_event(emergency.id, "donor_profile_deleted", "matched_donor", "pending",
                             actor_type="system")
    DonorConsentEvent.query.filter_by(donor_id=donor.id).update(
        {DonorConsentEvent.donor_id: None}, synchronize_session=False)
    RequestEvent.query.filter_by(actor_type="donor", actor_id=donor.id).update(
        {RequestEvent.actor_id: None}, synchronize_session=False)
    DonorResponse.query.filter_by(donor_id=donor.id).delete(synchronize_session=False)
    DonorAlert.query.filter_by(donor_id=donor.id).delete(synchronize_session=False)
    db.session.delete(donor)
    db.session.commit()
    return jsonify({"status": "success", "message": "Donor profile and linked alert data deleted"}), 200

@donor_bp.route("/<int:donor_id>/dashboard", methods=["GET"])
def donor_dashboard(donor_id):

    donor = db.session.get(
        Donor,
        donor_id
    )


    if not donor:
        return jsonify({
            "status":"error",
            "message":"Donor not found"
        }),404


    token_error = donor_token_error(donor)
    if token_error:
        return token_error

    return jsonify({

        "status":"success",

        "dashboard":{

            "name": donor.name,

            "blood_type": donor.blood_type,

            "total_donations":
                donor.total_donations,

            "available_for_alerts":
                donor.opted_in_for_alerts,

            "last_donation_date":
                donor.last_donation_date.isoformat()
                if donor.last_donation_date
                else None
        }

    })
