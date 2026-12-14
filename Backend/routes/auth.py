from flask import Blueprint, jsonify, request
from flask_jwt_extended import create_access_token

from database.database import db
from database.models import User
from security import authenticated_user

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")
ALLOWED_PUBLIC_ROLES = {"donor", "blood_bank", "hospital", "requester"}


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = data.get("password")
    role = str(data.get("role", "")).strip().lower()
    if not name or not email or not isinstance(password, str) or not password:
        return jsonify({"status": "error", "message": "name, email and password are required"}), 400
    if len(name) > 100 or len(email) > 120 or len(password) < 8:
        return jsonify({"status": "error", "message": "Name/email is too long and password must be at least 8 characters"}), 400
    if role not in ALLOWED_PUBLIC_ROLES:
        return jsonify({"status": "error", "message": "role must be donor, blood_bank, hospital or requester"}), 400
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
    email = str(data.get("email", "")).strip().lower()
    password = data.get("password")
    if not email or not isinstance(password, str):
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
