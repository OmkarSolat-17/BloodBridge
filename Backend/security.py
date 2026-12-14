"""Shared role and resource-owner checks for write endpoints."""
from flask import current_app, jsonify
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request

from database.database import db
from database.models import User


def authenticated_user():
    """Return the current DB user; JWT claims alone never grant a role."""
    verify_jwt_in_request()
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return None, (jsonify({"status": "error", "message": "Invalid access token identity"}), 401)
    user = db.session.get(User, user_id)
    if not user:
        return None, (jsonify({"status": "error", "message": "Account not found"}), 401)
    return user, None


def require_role(*roles):
    user, error = authenticated_user()
    if error:
        return None, error
    if user.role not in roles:
        return None, (jsonify({"status": "error", "message": "Your account role cannot perform this action"}), 403)
    return user, None


def require_bank_owner(bank):
    """Demo writes are explicitly open; normal mode is account- and bank-scoped."""
    if current_app.config.get("DEMO_MODE", False):
        return None
    user, error = require_role("blood_bank", "admin")
    if error:
        return error
    if user.role != "admin" and bank.owner_user_id != user.id:
        return jsonify({"status": "error", "message": "You can only update stock for your own blood bank"}), 403
    return None
