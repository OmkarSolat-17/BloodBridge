import os
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, current_app, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from redis import Redis
from redis.exceptions import RedisError
from flask_migrate import Migrate
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from dotenv import load_dotenv

from database.database import db
from database.sqlite_migrations import run_sqlite_migrations
from notifications import InAppInboxAdapter
from database.models import (BloodBank, DemandHistory, Donor, DonorAlert,
                             EmergencyRequest, Prediction, RateLimitBucket,
                             Stock, User)
from routes.admin import admin_bp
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
from workflow import expire_overdue_requests

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")
load_dotenv(BASE_DIR / ".env")
FRONTEND_DIR = BASE_DIR.parent / "Frontend"
app = Flask(__name__, static_folder=str(FRONTEND_DIR / "assets"), static_url_path="/assets")
try:
    trusted_proxy_hops = int(os.getenv("BLOODBRIDGE_TRUSTED_PROXY_HOPS", "0"))
    if not 0 <= trusted_proxy_hops <= 5:
        raise ValueError
except ValueError as exc:
    raise RuntimeError("BLOODBRIDGE_TRUSTED_PROXY_HOPS must be an integer from 0 to 5") from exc
if trusted_proxy_hops:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=trusted_proxy_hops)
app.config["DEMO_MODE"] = os.getenv("BLOODBRIDGE_DEMO_MODE", "true").lower() in {"1", "true", "yes"}
# Demo fixtures must never implicitly disable authorization. Tests may opt into
# a bypass explicitly through Flask config; deployed/demo processes default safe.
app.config["AUTH_BYPASS"] = False
# Only an in-app inbox adapter ships in this repository; no external delivery.
app.config["DONOR_NOTIFICATION_ADAPTER"] = InAppInboxAdapter()
cors_origins = [origin.strip().rstrip("/") for origin in os.getenv("CORS_ORIGINS", "").split(",") if origin.strip()]
for origin in cors_origins:
    parsed_origin = urlsplit(origin)
    if ("*" in origin or parsed_origin.scheme not in {"http", "https"}
            or not parsed_origin.netloc or parsed_origin.path or parsed_origin.query
            or parsed_origin.fragment or parsed_origin.username or parsed_origin.password):
        raise RuntimeError("CORS_ORIGINS must contain exact HTTP(S) origins without paths or wildcards")
if cors_origins:
    CORS(app, origins=cors_origins)
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
    "DATABASE_URL", "sqlite:///" + str(BASE_DIR / "bloodbridge-local.db"))
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
jwt_secret = os.getenv("JWT_SECRET_KEY")
if not app.config["DEMO_MODE"] and (not jwt_secret or len(jwt_secret) < 32):
    raise RuntimeError("Set a random JWT_SECRET_KEY of at least 32 characters before running outside demo mode")
app.config["JWT_SECRET_KEY"] = jwt_secret or secrets.token_urlsafe(48)
# Persistent fixed-window quotas are keyed by a keyed hash of remote_addr, not raw IP.
app.config["RATE_LIMIT_POLICIES"] = {
    "emergency_requests.create_emergency_request": (10, 3600),
    "prd_create_request": (10, 3600),
    "emergency_requests.parse_request": (30, 60),
    "blood_banks.get_nearby_blood_banks": (60, 60),
    "prd_nearby_blood_banks": (60, 60),
    "auth.register": (5, 3600),
    "auth.login": (10, 300),
    "donors.register_donor": (3, 3600),
}
redis_url = os.getenv("REDIS_URL", "").strip()
if not app.config["DEMO_MODE"] and not redis_url:
    raise RuntimeError("Non-demo mode requires REDIS_URL for shared rate limiting")
app.config["RATE_LIMIT_REDIS"] = Redis.from_url(redis_url, decode_responses=True) if redis_url else None
if not app.config["DEMO_MODE"]:
    admin_password = os.getenv("BLOODBRIDGE_ADMIN_PASSWORD", "")
    if not os.getenv("BLOODBRIDGE_ADMIN_EMAIL") or len(admin_password) < 12:
        raise RuntimeError("Non-demo mode requires admin email and a 12+ character admin password")
db.init_app(app)
JWTManager(app)
Migrate(app, db, compare_type=True)

for blueprint, prefix in (
    (donor_bp, None), (blood_bank_bp, None),
    (matching_bp, None), (emergency_request_bp, None),
    (dashboard_bp, "/api/dashboard"), (auth_bp, None), (admin_bp, None),
    (donor_alert_bp, None), (prediction_bp, None),
):
    app.register_blueprint(blueprint, url_prefix=prefix) if prefix else app.register_blueprint(blueprint)


_REDIS_RATE_LIMIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""


@app.after_request
def apply_response_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(self), microphone=(self)")
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


@app.before_request
def apply_database_rate_limit():
    policy = current_app.config.get("RATE_LIMIT_POLICIES", {}).get(request.endpoint)
    if not policy:
        return None
    limit, window_seconds = policy
    now = datetime.utcnow()
    window_epoch = int(now.timestamp()) // window_seconds * window_seconds
    window_start = datetime.utcfromtimestamp(window_epoch)
    remote_addr = request.remote_addr or "unknown"
    key_material = f"{request.endpoint}:{remote_addr}".encode("utf-8")
    bucket_key = hmac.new(current_app.config["JWT_SECRET_KEY"].encode("utf-8"),
                          key_material, hashlib.sha256).hexdigest()
    redis_client = current_app.config.get("RATE_LIMIT_REDIS")
    if redis_client is not None:
        redis_key = f"bloodbridge:rate-limit:{window_epoch}:{bucket_key}"
        try:
            count = int(redis_client.eval(_REDIS_RATE_LIMIT_SCRIPT, 1, redis_key,
                                          window_seconds + 5))
        except RedisError:
            current_app.logger.exception("Shared rate-limit store is unavailable; failing closed")
            return jsonify({"status": "error", "message": "Request protection is temporarily unavailable"}), 503
    else:
        statement = sqlite_insert(RateLimitBucket).values(
            bucket_key=bucket_key, window_start=window_start, request_count=1
        ).on_conflict_do_update(
            index_elements=[RateLimitBucket.bucket_key, RateLimitBucket.window_start],
            set_={"request_count": RateLimitBucket.request_count + 1},
        )
        with db.engine.begin() as connection:
            connection.execute(text(
                "DELETE FROM rate_limit_buckets WHERE window_start < :cutoff"
            ), {"cutoff": now - timedelta(days=1)})
            connection.execute(statement)
            count = connection.execute(select(RateLimitBucket.request_count).where(
                RateLimitBucket.bucket_key == bucket_key,
                RateLimitBucket.window_start == window_start,
            )).scalar_one()
    if count > limit:
        current_app.logger.warning("rate_limit_exceeded endpoint=%s bucket=%s",
                                   request.endpoint, bucket_key[:16])
        retry_after = max(1, int((window_start + timedelta(seconds=window_seconds) - now).total_seconds()) + 1)
        response = jsonify({"status": "error", "message": "Too many attempts; retry after the rate-limit window"})
        response.status_code = 429
        response.headers["Retry-After"] = str(retry_after)
        return response
    return None


def initialize_database():
    """Create/update only the local SQLite demo database.

    Shared deployments must run Alembic (`flask db upgrade`) before serving;
    application import never mutates their schema.
    """
    if not app.config["DEMO_MODE"]:
        raise RuntimeError("Automatic schema creation is disabled outside demo mode; run flask db upgrade")
    if db.engine.dialect.name != "sqlite":
        raise RuntimeError("Demo mode requires SQLite; use Alembic-managed storage outside demo mode")
    db.create_all()
    with db.engine.begin() as connection:
        run_sqlite_migrations(connection, demo_mode=True)
    seed_default = os.getenv("BLOODBRIDGE_SEED_DEMO", "true").lower() in {"1", "true", "yes"}
    if seed_default:
        from seed_demo import seed_demo_data
        seed_demo_data()


def provision_admin_from_environment():
    admin_email = os.getenv("BLOODBRIDGE_ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("BLOODBRIDGE_ADMIN_PASSWORD", "")
    if not admin_email or len(admin_password) < 12:
        raise RuntimeError("Set BLOODBRIDGE_ADMIN_EMAIL and a 12+ character BLOODBRIDGE_ADMIN_PASSWORD")
    existing = User.query.filter_by(email=admin_email).first()
    if existing:
        if existing.role != "admin":
            raise RuntimeError("Configured admin email already belongs to a non-admin account")
        return False
    admin = User(name="BloodBridge Admin", email=admin_email, role="admin")
    admin.set_password(admin_password)
    db.session.add(admin)
    db.session.commit()
    return True


@app.cli.command("adopt-legacy-sqlite")
def adopt_legacy_sqlite_command():
    """Apply additive SQLite compatibility steps and stamp the Alembic baseline.

    Back up the database first. This command is for existing SQLite installs;
    new/shared deployments should use `flask db upgrade` instead.
    """
    with app.app_context():
        if db.engine.dialect.name != "sqlite":
            raise RuntimeError("adopt-legacy-sqlite only supports SQLite")
        db.create_all()
        with db.engine.begin() as connection:
            run_sqlite_migrations(connection, demo_mode=False)
        from flask_migrate import stamp
        stamp(revision="head")
    print("Legacy SQLite schema upgraded and stamped at Alembic head.")


@app.cli.command("bootstrap-admin")
def bootstrap_admin_command():
    """Create the initial administrator after applying Alembic migrations."""
    with app.app_context():
        created = provision_admin_from_environment()
    print("Administrator created." if created else "Administrator already exists; no change made.")


@app.cli.command("expire-overdue-requests")
def expire_overdue_requests_command():
    """Close 24-hour-old requests and release linked app-side stock holds."""
    count = expire_overdue_requests()
    print(f"Expired {count} overdue request(s).")


@app.route("/")
def home():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/admin")
def admin_console():
    response = send_from_directory(FRONTEND_DIR, "admin.html")
    response.headers["Cache-Control"] = "no-store"
    return response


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
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("database_readiness_failed")
        return jsonify({"status": "error", "message": "Application dependencies are unavailable"}), 503
    redis_client = current_app.config.get("RATE_LIMIT_REDIS")
    if redis_client is not None:
        try:
            redis_client.ping()
        except RedisError:
            current_app.logger.exception("redis_readiness_failed")
            return jsonify({"status": "error", "message": "Application dependencies are unavailable"}), 503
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


if app.config["DEMO_MODE"]:
    with app.app_context():
        initialize_database()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
