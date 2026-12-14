from flask import Blueprint, jsonify, request
from flask_jwt_extended import create_access_token

from database.database import db
from database.models import User
from security import authenticated_user

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")
# Donor profiles use their own scoped capability flow; privileged hospital/admin
# identities require an administrator-controlled provisioning process.
ALLOWED_PUBLIC_ROLES = {"blood_bank", "requester"}


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    if not isinstance(data.get("name", ""), str) or not isinstance(data.get("email", ""), str):
        return jsonify({"status": "error", "message": "name and email must be text"}), 400
    name = data.get("name", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password")
    role_value = data.get("role", "")
    if not isinstance(role_value, str):
        return jsonify({"status": "error", "message": "role must be text"}), 400
    role = role_value.strip().lower()
    if not name or not email or not isinstance(password, str) or not password:
        return jsonify({"status": "error", "message": "name, email and password are required"}), 400
    if len(name) > 100 or len(email) > 120 or len(password) < 10:
        return jsonify({"status": "error", "message": "Name/email is too long and password must be at least 10 characters"}), 400
    if role not in ALLOWED_PUBLIC_ROLES:
        return jsonify({"status": "error", "message": "Public registration is limited to blood_bank and requester roles"}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"status": "error", "message": "Email already exists"}), 409
    user = User(name=name, email=email, role=role)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return jsonify({"status": "success", "user": user.to_dict()}), 201


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    email_value = data.get("email", "")
    if not isinstance(email_value, str):
        return jsonify({"status": "error", "message": "email and password are required"}), 400
    email = email_value.strip().lower()
    password = data.get("password")
    if not isinstance(data.get("email", ""), str) or not isinstance(password, str):
        return jsonify({"status": "error", "message": "email and password are required"}), 400
    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({"status": "error", "message": "Invalid credentials"}), 401
    token = create_access_token(identity=str(user.id))
    return jsonify({"status": "success", "access_token": token, "user": user.to_dict()}), 200


@auth_bp.route("/me", methods=["GET"])
def me():
    user, error = authenticated_user()
    if error:
        return error
    return jsonify({"status": "success", "user": user.to_dict()}), 200
