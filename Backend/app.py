import os
from pathlib import Path

from flask import Flask, jsonify, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from sqlalchemy import text
from dotenv import load_dotenv

from database.database import db
from database.models import (BloodBank, DemandHistory, Donor, DonorAlert,
                             EmergencyRequest, Prediction, Stock, User)
from routes.admin import admin_bp
from routes.appointments import appointment_bp
from routes.auth import auth_bp
from routes.blood_banks import (blood_bank_bp, get_nearby_blood_banks,
                                register_blood_bank, update_stock)
from routes.dashboard import dashboard_bp
from routes.donor_alerts import donor_alert_bp
from routes.donors import donor_bp
from routes.emergency_requests import (broadcast_request_to_donors,
                                       create_emergency_request,
                                       emergency_request_bp,
                                       get_request_status,
                                       match_request_to_bank)
from routes.matching import matching_bp
from routes.predictions import prediction_bp

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")
load_dotenv(BASE_DIR / ".env")
FRONTEND_DIR = BASE_DIR.parent / "Frontend"
app = Flask(__name__, static_folder=str(FRONTEND_DIR / "assets"), static_url_path="/assets")
app.config["DEMO_MODE"] = os.getenv("BLOODBRIDGE_DEMO_MODE", "true").lower() in {"1", "true", "yes"}
if app.config["DEMO_MODE"]:
    CORS(app)
elif os.getenv("CORS_ORIGINS"):
    CORS(app, origins=[origin.strip() for origin in os.getenv("CORS_ORIGINS", "").split(",") if origin.strip()])
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
    "DATABASE_URL", "sqlite:///" + str(BASE_DIR / "bloodbridge-local.db"))
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
jwt_secret = os.getenv("JWT_SECRET_KEY")
if not app.config["DEMO_MODE"] and not jwt_secret:
    raise RuntimeError("Set JWT_SECRET_KEY before running outside demo mode")
app.config["JWT_SECRET_KEY"] = jwt_secret or "local-demo-secret-change-this-before-deployment-please-000000000000"
if not app.config["DEMO_MODE"]:
    admin_password = os.getenv("BLOODBRIDGE_ADMIN_PASSWORD", "")
    if not os.getenv("BLOODBRIDGE_ADMIN_EMAIL") or len(admin_password) < 12:
        raise RuntimeError("Non-demo mode requires admin email and a 12+ character admin password")
db.init_app(app)
JWTManager(app)

for blueprint, prefix in (
    (donor_bp, None), (appointment_bp, None), (blood_bank_bp, None),
    (matching_bp, None), (emergency_request_bp, None),
    (dashboard_bp, "/api/dashboard"), (auth_bp, None), (admin_bp, None),
    (donor_alert_bp, None), (prediction_bp, None),
):
    app.register_blueprint(blueprint, url_prefix=prefix) if prefix else app.register_blueprint(blueprint)


def add_column_if_missing(connection, table_name, column_name, column_sql):
    columns = connection.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
    if column_name not in {column[1] for column in columns}:
        connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_sql}"))


def initialize_database():
    db.create_all()
    # Additive compatibility migration for earlier hackathon DB files.
    with db.engine.begin() as connection:
        for name, sql in (
            ("requester_name", "requester_name VARCHAR(100)"),
            ("requester_phone", "requester_phone VARCHAR(20)"),
            ("raw_text", "raw_text TEXT"),
            ("matched_bank_id", "matched_bank_id INTEGER"),
            ("matched_donor_id", "matched_donor_id INTEGER"),
            ("request_token", "request_token VARCHAR(128)"),
        ):
            add_column_if_missing(connection, "emergency_requests", name, sql)
        add_column_if_missing(connection, "donors", "access_token", "access_token VARCHAR(128)")
        add_column_if_missing(connection, "blood_banks", "owner_user_id", "owner_user_id INTEGER")
        add_column_if_missing(connection, "demand_history", "data_source", "data_source VARCHAR(120) DEFAULT 'user-submitted historical data (unverified)'")
        add_column_if_missing(connection, "predictions", "data_source", "data_source VARCHAR(120) DEFAULT 'user-submitted historical data (unverified)'")
    admin_email = os.getenv("BLOODBRIDGE_ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("BLOODBRIDGE_ADMIN_PASSWORD", "")
    if admin_email and admin_password and not User.query.filter_by(email=admin_email).first():
        admin = User(name="BloodBridge Admin", email=admin_email, role="admin")
        admin.set_password(admin_password)
        db.session.add(admin)
        db.session.commit()
    seed_default = "true" if app.config["DEMO_MODE"] else "false"
    if os.getenv("BLOODBRIDGE_SEED_DEMO", seed_default).lower() in {"1", "true", "yes"}:
        from seed_demo import seed_demo_data
        seed_demo_data()


@app.route("/")
def home():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/manifest.json")
def manifest():
    return send_from_directory(FRONTEND_DIR, "manifest.json")


@app.route("/service-worker.js")
def service_worker():
    response = send_from_directory(FRONTEND_DIR, "service-worker.js")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/api/health")
def health_check():
    return jsonify({"status": "success", "message": "BloodBridge API is running",
                    "demo_data": app.config["DEMO_MODE"],
                    "ai_parser": "offline rules; no external AI provider configured"})


# Stable underscore aliases retained for the PRD and any early client builds.
app.add_url_rule("/api/blood_banks/register", "prd_register_blood_bank", register_blood_bank, methods=["POST"])
app.add_url_rule("/api/blood_banks/<int:blood_bank_id>/stock", "prd_update_stock", update_stock, methods=["POST"])
app.add_url_rule("/api/blood_banks/nearby", "prd_nearby_blood_banks", get_nearby_blood_banks, methods=["GET"])
app.add_url_rule("/api/requests/create", "prd_create_request", create_emergency_request, methods=["POST"])
app.add_url_rule("/api/requests/<int:request_id>/status", "prd_request_status", get_request_status, methods=["GET"])
app.add_url_rule("/api/requests/<int:request_id>/match", "prd_match_request", match_request_to_bank, methods=["POST"])
app.add_url_rule("/api/requests/<int:request_id>/broadcast", "prd_broadcast_request", broadcast_request_to_donors, methods=["POST"])


with app.app_context():
    initialize_database()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
