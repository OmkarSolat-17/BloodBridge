from flask import Blueprint, jsonify, request
from sqlalchemy import select

from database.database import db
from database.models import BloodBank, BloodBankApprovalEvent
from security import require_role

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.route("/blood-banks", methods=["GET"])
def list_bank_listings_for_admin():
    _, error = require_role("admin")
    if error:
        return error
    review_state = request.args.get("approval", "all")
    query = BloodBank.query
    if review_state == "pending":
        query = query.filter(BloodBank.verified.is_(False))
    elif review_state == "approved":
        query = query.filter(BloodBank.verified.is_(True))
    elif review_state != "all":
        return jsonify({"status": "error", "message": "approval must be all, pending, or approved"}), 400
    banks = query.order_by(BloodBank.created_at.desc(), BloodBank.id.desc()).limit(500).all()
    return jsonify({"status": "success", "count": len(banks),
                    "blood_banks": [bank.to_dict() for bank in banks]}), 200


@admin_bp.route("/blood-banks/<int:bank_id>/verify", methods=["POST"])
def set_bank_verification(bank_id):
    admin, error = require_role("admin")
    if error:
        return error
    bank = db.session.get(BloodBank, bank_id)
    if not bank:
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    approved = data.get("verified")
    if not isinstance(approved, bool):
        return jsonify({"status": "error", "message": "verified must be a boolean"}), 400
    reason = data.get("reason")
    if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 500:
        return jsonify({"status": "error", "message": "reason must be 10-500 characters; do not include personal or clinical data"}), 400

    previous = bool(bank.verified)
    event = None
    if previous != approved:
        event = BloodBankApprovalEvent(
            blood_bank_id=bank.id,
            actor_user_id=admin.id,
            previous_approved=previous,
            new_approved=approved,
            reason=reason.strip(),
        )
        db.session.add(event)
        bank.verified = approved
    db.session.commit()
    return jsonify({
        "status": "success",
        "blood_bank": bank.to_dict(),
        "listing_approval_event": event.to_dict() if event else None,
        "message": "App-level listing approval updated; this does not verify identity or stock independently",
    }), 200


@admin_bp.route("/blood-banks/<int:bank_id>/approval-events", methods=["GET"])
def get_bank_approval_events(bank_id):
    _, error = require_role("admin")
    if error:
        return error
    if not db.session.get(BloodBank, bank_id):
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    events = db.session.execute(
        select(BloodBankApprovalEvent)
        .where(BloodBankApprovalEvent.blood_bank_id == bank_id)
        .order_by(BloodBankApprovalEvent.created_at.desc(), BloodBankApprovalEvent.id.desc())
        .limit(100)
    ).scalars().all()
    return jsonify({"status": "success", "count": len(events),
                    "events": [event.to_dict() for event in events]}), 200
