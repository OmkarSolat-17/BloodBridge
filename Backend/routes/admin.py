from flask import Blueprint, jsonify, request

from database.database import db
from database.models import BloodBank
from security import require_role

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.route("/blood-banks/<int:bank_id>/verify", methods=["POST"])
def set_bank_verification(bank_id):
    admin, error = require_role("admin")
    if error:
        return error
    bank = db.session.get(BloodBank, bank_id)
    if not bank:
        return jsonify({"status": "error", "message": "Blood bank not found"}), 404
    data = request.get_json(silent=True) or {}
    verified = data.get("verified")
    if not isinstance(verified, bool):
        return jsonify({"status": "error", "message": "verified must be a boolean"}), 400
    bank.verified = verified
    db.session.commit()
    return jsonify({"status": "success", "blood_bank": bank.to_dict(),
                    "message": "Verification status updated"}), 200
