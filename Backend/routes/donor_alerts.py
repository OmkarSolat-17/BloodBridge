from hashlib import sha256
from hmac import compare_digest

from flask import Blueprint, request, jsonify

from database.database import db
from database.models import Donor, DonorAlert, DonorResponse, EmergencyRequest
from workflow import record_request_event


donor_alert_bp = Blueprint(
    "donor_alerts",
    __name__,
    url_prefix="/api/donor_alerts"
)


def _donor_token_matches(donor, supplied_token):
    if not donor or not donor.access_token_hash or not supplied_token:
        return False
    digest = sha256(supplied_token.encode("utf-8")).hexdigest()
    return compare_digest(donor.access_token_hash, digest)


def _request_token_matches(emergency, supplied_token):
    if not emergency or not emergency.request_token_hash or not supplied_token:
        return False
    digest = sha256(supplied_token.encode("utf-8")).hexdigest()
    return compare_digest(emergency.request_token_hash, digest)


@donor_alert_bp.route("/<int:alert_id>/respond", methods=["POST"])
def respond_to_alert(alert_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    response = data.get("response")

    if response == "rejected":
        response = "declined"

    if response not in ["accepted", "declined"]:
        return jsonify({
            "status": "error",
            "message": "response must be accepted or declined"
        }), 400

    alert = db.session.get(DonorAlert, alert_id)

    if not alert:
        return jsonify({
            "status": "error",
            "message": "Donor alert not found"
        }), 404
    donor = db.session.get(Donor, alert.donor_id)
    supplied_token = request.headers.get("X-Donor-Token", "")
    if not _donor_token_matches(donor, supplied_token):
        return jsonify({"status": "error", "message": "A valid donor profile token is required"}), 401

    emergency = db.session.get(
        EmergencyRequest,
        alert.emergency_request_id
    )

    if not emergency:
        return jsonify({
            "status": "error",
            "message": "Emergency request not found"
        }), 404

    if alert.status != "sent":
        return jsonify({
            "status": "error",
            "message": "Alert has already been answered or expired",
            "alert": alert.to_dict()
        }), 409

    if response == "declined" and emergency.status in {"fulfilled", "matched_bank", "matched_donor", "expired", "cancelled"}:
        return jsonify({"status": "error", "message": "This request has already been matched or closed",
                        "request": emergency.to_dict()}), 409

    # Claim this alert atomically before writing a response. This prevents two
    # parallel actions on the same alert (including accept-vs-decline races).
    changed = DonorAlert.query.filter_by(id=alert.id, status="sent").update(
        {DonorAlert.status: response}, synchronize_session=False
    )
    if not changed:
        db.session.rollback()
        return jsonify({"status": "error", "message": "Alert has already been answered or expired"}), 409
    db.session.expire(alert)

    if response == "accepted":
        # The request itself is also a compare-and-set, so only one donor can win.
        changed = EmergencyRequest.query.filter_by(id=emergency.id, status="pending").update(
            {EmergencyRequest.status: "matched_donor",
             EmergencyRequest.matched_donor_id: alert.donor_id},
            synchronize_session=False,
        )
        if not changed:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "This request has already been matched or closed",
                "request": emergency.to_dict()
            }), 409
        db.session.expire(emergency)

    record_request_event(
        emergency.id,
        "donor_accepted" if response == "accepted" else "donor_declined",
        "pending" if response == "accepted" else emergency.status,
        "matched_donor" if response == "accepted" else emergency.status,
        actor_type="donor", actor_id=donor.id,
    )
    db.session.add(DonorResponse(
        emergency_request_id=alert.emergency_request_id,
        donor_id=alert.donor_id,
        response="accepted" if response == "accepted" else "rejected"
    ))

    if response == "accepted":
        # Expire remaining offers after the atomic request transition.
        for other in DonorAlert.query.filter_by(emergency_request_id=emergency.id, status="sent").all():
            if other.id != alert.id:
                other.status = "expired"

    db.session.commit()

    return jsonify({
        "status": "success",
        "message": "Alert response recorded successfully",
        "alert": alert.to_dict(),
        "request": emergency.to_dict()
    }), 200


@donor_alert_bp.route("", methods=["GET"])
def list_alerts():
    donor_id = request.args.get("donor_id", type=int)
    request_id = request.args.get("request_id", type=int)

    query = DonorAlert.query

    if donor_id is None and request_id is None:
        return jsonify({"status": "error", "message": "donor_id or request_id is required"}), 400

    if donor_id is not None:
        donor = db.session.get(Donor, donor_id)
        supplied_token = request.headers.get("X-Donor-Token", "")
        if not _donor_token_matches(donor, supplied_token):
            return jsonify({"status": "error", "message": "A valid donor profile token is required"}), 401
        query = query.filter_by(donor_id=donor_id)

    if request_id is not None:
        emergency = db.session.get(EmergencyRequest, request_id)
        supplied_token = request.headers.get("X-Request-Token", "")
        if not _request_token_matches(emergency, supplied_token):
            return jsonify({"status": "error", "message": "A valid request tracking token is required"}), 401
        query = query.filter_by(emergency_request_id=request_id)

    alerts = query.order_by(DonorAlert.created_at.desc()).all()
    payload = []
    for alert in alerts:
        item = alert.to_dict()
        emergency = db.session.get(EmergencyRequest, alert.emergency_request_id)
        if emergency:
            item["request"] = {
                "id": emergency.id,
                "blood_type": emergency.blood_type,
                "units_required": emergency.units_required,
                "urgency": emergency.urgency,
                "status": emergency.status,
                "area": "Nearby area"
            }
        payload.append(item)

    return jsonify({
        "status": "success",
        "count": len(alerts),
        "alerts": payload
    }), 200
