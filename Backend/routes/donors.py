from flask import Blueprint, request, jsonify
from database.database import db
from database.models import Donor, User
from datetime import date, timedelta, datetime
import secrets
from hmac import compare_digest
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request

donor_bp = Blueprint(
    "donors",
    __name__,
    url_prefix="/api/donors"
)


def donor_token_error(donor):
    supplied = request.headers.get("X-Donor-Token", "")
    if not donor.access_token or not supplied or not compare_digest(donor.access_token, supplied):
        return jsonify({"status": "error", "message": "A valid donor profile token is required"}), 401
    return None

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
    verify_jwt_in_request(optional=True)
    user_id = get_jwt_identity()
    user_id = int(user_id) if user_id is not None else None

    required_fields = ("name", "phone", "blood_type", "latitude", "longitude")
    missing = [field for field in required_fields if data.get(field) in (None, "")]
    if missing:
        return jsonify({"status": "error", "message": f"Missing required fields: {', '.join(missing)}"}), 400

    name = str(data["name"]).strip()
    phone = str(data["phone"]).strip()
    blood_type = str(data["blood_type"]).strip().upper()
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
    if Donor.query.filter_by(phone=phone).first():
        return jsonify({"status": "error", "message": "A donor profile with this phone already exists"}), 409

    donor = Donor(user_id=user_id, access_token=secrets.token_urlsafe(48), name=name, phone=phone, blood_type=blood_type,
                  latitude=latitude, longitude=longitude, last_donation_date=last_donation,
                  total_donations=0, opted_in_for_alerts=bool(data.get("opted_in_for_alerts", True)))
    db.session.add(donor)
    db.session.commit()
    return jsonify({"status": "success", "message": "Donor registered successfully",
                    "donor": donor.to_dict(), "access_token": donor.access_token}), 201

def donor_eligibility_payload(donor):
    if donor.last_donation_date is None:
        return {
            "eligible": True,
            "next_eligible_date": date.today().isoformat(),
            "days_remaining": 0
        }

    next_eligible_date = donor.last_donation_date + timedelta(days=90)
    days_remaining = (next_eligible_date - date.today()).days

    return {
        "eligible": date.today() >= next_eligible_date,
        "last_donation_date": donor.last_donation_date.isoformat(),
        "next_eligible_date": next_eligible_date.isoformat(),
        "days_remaining": max(days_remaining, 0)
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
        "eligibility": donor_eligibility_payload(donor),
        "impact": {
            "total_donations": donor.total_donations,
            "estimated_lives_helped": donor.total_donations * 3
        }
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

    payload = donor_eligibility_payload(donor)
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
    value = data.get("opted_in_for_alerts")
    if not isinstance(value, bool):
        return jsonify({"status": "error", "message": "opted_in_for_alerts must be a boolean"}), 400
    donor.opted_in_for_alerts = value
    db.session.commit()
    return jsonify({"status": "success", "message": "Alert preference updated", "donor": donor.to_dict()}), 200


@donor_bp.route("/<int:donor_id>/donations", methods=["POST"])
def log_donation(donor_id):
    donor = db.session.get(Donor, donor_id)
    if not donor:
        return jsonify({"status": "error", "message": "Donor not found"}), 404
    token_error = donor_token_error(donor)
    if token_error:
        return token_error
    data = request.get_json(silent=True) or {}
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
                    "donor": donor.to_dict(), "eligibility": donor_eligibility_payload(donor)}), 200

# ============================================================
# STEP 6C
# UPDATE DONOR PROFILE
# ============================================================

@donor_bp.route("/<int:donor_id>", methods=["PUT"])
def update_donor(donor_id):

    verify_jwt_in_request()

    current_user_id = get_jwt_identity()

    try:
        current_user_id = int(current_user_id)
    except (TypeError, ValueError):

        return jsonify({
            "status": "error",
            "message": "Invalid user identity"
        }), 401


    donor = db.session.get(
        Donor,
        donor_id
    )


    if not donor:

        return jsonify({
            "status": "error",
            "message": "Donor not found"
        }), 404


    # Security check
    if donor.user_id != current_user_id:

        return jsonify({
            "status": "error",
            "message": "You are not authorized to update this donor profile"
        }), 403


    data = request.get_json() or {}


    # Update phone
    if "phone" in data:
        donor.phone = data["phone"]


    # Update location
    if "latitude" in data:
        donor.latitude = data["latitude"]


    if "longitude" in data:
        donor.longitude = data["longitude"]


    # Update alert preference
    if "opted_in_for_alerts" in data:

        donor.opted_in_for_alerts = bool(
            data["opted_in_for_alerts"]
        )


    # Update name
    if "name" in data and data["name"]:

        donor.name = data["name"]

        user = db.session.get(
            User,
            donor.user_id
        )

        if user:
            user.name = data["name"]


    # Save changes
    db.session.commit()


    return jsonify({

        "status": "success",

        "message":
            "Donor profile updated successfully",

        "donor":
            donor.to_dict()

    }), 200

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

    db.session.delete(donor)

    db.session.commit()


    return jsonify({
        "status":"success",
        "message":"Donor deleted successfully"
    }),200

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
