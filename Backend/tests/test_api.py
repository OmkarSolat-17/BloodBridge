import os
import sys
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["BLOODBRIDGE_SEED_DEMO"] = "false"

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager
from app import app, db
from database.sqlite_migrations import migrate_legacy_capability_tokens, run_sqlite_migrations
from sqlalchemy import create_engine, text
from database.models import (BloodBank, DemandHistory, Donor, DonorAlert,
                             EmergencyRequest, Prediction)
from routes.emergency_requests import parse_request_text
from seed_demo import seed_demo_data


@pytest.fixture()
def client():
    app.config.update(TESTING=True, DEMO_MODE=True, AUTH_BYPASS=True)
    with app.app_context():
        db.drop_all()
        db.create_all()
        seed_demo_data()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def test_parser_handles_hyphenated_blood_type_and_urgent_quantity():
    result = parse_request_text("Need 2 units of O-negative urgently")
    assert result["blood_type"] == "O-"
    assert result["quantity_units"] == 2
    assert result["urgency_level"] == "critical"
    assert result["ai_connected"] is False


def test_parser_leaves_missing_details_for_confirmation():
    result = parse_request_text("Please help, need blood soon")
    assert result["blood_type"] is None
    assert result["quantity_units"] is None


def test_demo_data_does_not_implicitly_bypass_authorization_or_enable_wildcard_cors(client):
    app.config["AUTH_BYPASS"] = False
    try:
        bank = BloodBank.query.first()
        stock_write = client.post(f"/api/blood-banks/{bank.id}/stock", json={
            "blood_type": "A+", "units_available": 4,
        })
        bank_create = client.post("/api/blood-banks/register", json={
            "name": "Unowned demo write", "latitude": 21.18, "longitude": 72.82,
        })
        history_write = client.post("/api/predictions/history", json={
            "region": "Surat", "blood_type": "A+", "date": date.today().isoformat(),
            "units_requested": 10, "units_donated": 8,
        })
        assert stock_write.status_code == bank_create.status_code == history_write.status_code == 401
        cors_response = client.get("/api/health", headers={"Origin": "https://untrusted.example"})
        assert "Access-Control-Allow-Origin" not in cors_response.headers
        registration = client.post("/api/auth/register", json={
            "name": "Demo bank operator", "email": "safe-demo-bank@example.test",
            "password": "strong-demo-pass-123", "role": "blood_bank",
        })
        assert registration.status_code == 201
        login = client.post("/api/auth/login", json={
            "email": "safe-demo-bank@example.test", "password": "strong-demo-pass-123",
        })
        headers = {"Authorization": f"Bearer {login.json['access_token']}"}
        bank = client.post("/api/blood-banks/register", json={
            "name": "Operator-owned demo centre", "latitude": 21.18, "longitude": 72.82,
        }, headers=headers)
        assert bank.status_code == 201
        bank_id = bank.json["blood_bank"]["id"]
        owned_stock = client.post(f"/api/blood-banks/{bank_id}/stock", json={
            "blood_type": "A+", "units_available": 2,
        }, headers=headers)
        assert owned_stock.status_code == 200
        assert owned_stock.json["stock"]["source"] == "simulated demo data"
    finally:
        app.config["AUTH_BYPASS"] = True


def test_pwa_and_health_are_served(client):
    home = client.get("/")
    assert home.status_code == 200
    assert b"audio handling depend on your browser" in home.data
    manifest = client.get("/manifest.json")
    assert manifest.status_code == 200
    assert manifest.is_json
    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert worker.headers["Service-Worker-Allowed"] == "/"
    assert worker.headers["Cache-Control"] == "no-cache"
    assert b"bloodbridge-shell-v8" in worker.data
    assert client.get("/assets/app.js").status_code == 200
    admin_page = client.get("/admin")
    assert admin_page.status_code == 200
    assert admin_page.headers["Cache-Control"] == "no-store"
    assert b"app-level listing approval only" in admin_page.data
    assert client.get("/assets/admin.js").status_code == 200
    health = client.get("/api/health")
    assert health.json["ai_parser"].startswith("offline rules")
    assert health.headers["Cache-Control"] == "no-store"
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert health.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=(self)" in health.headers["Permissions-Policy"]


def test_public_parser_and_nearby_search_have_independent_rate_limits(client):
    endpoint_policies = {
        "emergency_requests.parse_request": (1, 60),
        "blood_banks.get_nearby_blood_banks": (1, 60),
    }
    original = app.config["RATE_LIMIT_POLICIES"]
    app.config["RATE_LIMIT_POLICIES"] = endpoint_policies
    environ = {"REMOTE_ADDR": "198.51.100.91"}
    try:
        parse_url = "/api/emergency-requests/parse"
        first_parse = client.post(parse_url, json={"text": "Need 2 units of A positive"}, environ_base=environ)
        limited_parse = client.post(parse_url, json={"text": "Need 2 units of A positive"}, environ_base=environ)
        nearby_url = "/api/blood-banks/nearby?lat=21.18&long=72.82&radius=50"
        first_nearby = client.get(nearby_url, environ_base=environ)
        limited_nearby = client.get(nearby_url, environ_base=environ)
        assert first_parse.status_code == 200 and limited_parse.status_code == 429
        assert first_nearby.status_code == 200 and limited_nearby.status_code == 429
    finally:
        app.config["RATE_LIMIT_POLICIES"] = original


def test_seeded_demo_opt_ins_have_explicit_simulated_consent_events(client):
    from database.models import DonorConsentEvent
    demo_donors = Donor.query.filter_by(opted_in_for_alerts=True).all()
    assert demo_donors
    for donor in demo_donors:
        event = DonorConsentEvent.query.filter_by(donor_id=donor.id, action="granted").one()
        assert event.notice_version == "simulated-demo-consent-v1"


def test_public_request_intake_has_persistent_ip_scoped_rate_limit(client):
    from database.models import RateLimitBucket
    endpoint = "emergency_requests.create_emergency_request"
    original = app.config["RATE_LIMIT_POLICIES"]
    app.config["RATE_LIMIT_POLICIES"] = {endpoint: (2, 60)}
    environ = {"REMOTE_ADDR": "198.51.100.77"}
    try:
        first = client.post("/api/emergency-requests/create", json={}, environ_base=environ)
        second = client.post("/api/emergency-requests/create", json={}, environ_base=environ)
        limited = client.post("/api/emergency-requests/create", json={}, environ_base=environ)
        assert first.status_code == second.status_code == 400
        assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
        bucket = RateLimitBucket.query.one()
        assert bucket.request_count == 3
        assert "198.51.100.77" not in bucket.bucket_key
    finally:
        app.config["RATE_LIMIT_POLICIES"] = original


def test_shared_redis_rate_limit_is_atomic_and_fails_closed(client):
    class FakeRedis:
        def __init__(self):
            self.counts = {}
            self.keys = []
            self.fail = False

        def ping(self):
            if self.fail:
                from redis.exceptions import ConnectionError
                raise ConnectionError("test unavailable")
            return True

        def eval(self, script, number_of_keys, key, ttl):
            assert "INCR" in script and number_of_keys == 1 and ttl > 0
            if self.fail:
                from redis.exceptions import ConnectionError
                raise ConnectionError("test unavailable")
            self.keys.append(key)
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    store = FakeRedis()
    original_policies = app.config["RATE_LIMIT_POLICIES"]
    original_store = app.config.get("RATE_LIMIT_REDIS")
    app.config["RATE_LIMIT_POLICIES"] = {"emergency_requests.create_emergency_request": (2, 60)}
    app.config["RATE_LIMIT_REDIS"] = store
    environ = {"REMOTE_ADDR": "198.51.100.78"}
    try:
        assert client.post("/api/emergency-requests/create", json={}, environ_base=environ).status_code == 400
        assert client.post("/api/emergency-requests/create", json={}, environ_base=environ).status_code == 400
        limited = client.post("/api/emergency-requests/create", json={}, environ_base=environ)
        assert limited.status_code == 429
        assert store.keys and all("198.51.100.78" not in key for key in store.keys)
        store.fail = True
        unavailable = client.post("/api/emergency-requests/create", json={}, environ_base=environ)
        assert unavailable.status_code == 503
        assert client.get("/api/health").status_code == 503
    finally:
        app.config["RATE_LIMIT_POLICIES"] = original_policies
        app.config["RATE_LIMIT_REDIS"] = original_store


def test_request_requires_valid_details(client):
    response = client.post("/api/emergency-requests/create", json={"latitude": 21.1, "longitude": 72.8})
    assert response.status_code == 400
    assert "blood_type" in response.json["message"]
    response = client.post("/api/emergency-requests/create", json={
        "blood_type": "O+", "units_required": 0, "latitude": 21.1, "longitude": 72.8
    })
    assert response.status_code == 400


def test_exact_stock_match_reserves_requested_units(client):
    response = client.post("/api/requests/create", json={
        "text": "2 units of A positive, urgent", "latitude": 21.189, "longitude": 72.814,
        "bank_radius_km": 50,
    })
    assert response.status_code == 201
    data = response.json
    assert data["request"]["blood_type"] == "A+"
    assert data["request"]["status"] == "matched_bank"
    assert data["matched_bank"]["blood_bank"]["name"].startswith("Demo")
    assert data["matched_bank"]["stock"]["reserved_units"] == 2
    assert data["matched_bank"]["stock"]["freshness_status"] == "fresh"
    assert data["matched_bank"]["stock"]["source"] == "simulated demo data"
    assert "latitude" not in data["request"]
    assert "requester_phone" not in data["request"]
    assert "hospital_name" not in data["request"]


def test_fallback_alerts_only_opted_in_potential_donor_leads_and_first_accept_wins(client):
    registered = []
    for index in (1, 2):
        result = client.post("/api/donors/register", json={
            "name": f"Opted Donor {index}", "phone": f"+91 98888 0000{index}",
            "blood_type": "O-", "latitude": 21.18, "longitude": 72.82,
            "opted_in_for_alerts": True,
        })
        assert result.status_code == 201
        registered.append((result.json["donor"]["id"], result.json["access_token"]))
    response = client.post("/api/emergency-requests/create", json={
        "raw_text": "Need 2 units of O-negative urgently", "latitude": 21.180,
        "longitude": 72.820, "donor_radius_km": 20,
    }, headers={"Idempotency-Key": "fallback-alert-inapp-2026"})
    assert response.status_code == 201
    assert response.json["matched_bank"] is None
    assert len(response.json["donor_alerts"]) == 4
    assert all(item["delivery_channel"] == "in_app"
               and item["delivery_state"] == "available_in_app_only"
               and item["external_delivery"] is False
               and item["alert_status"] == "available_in_app"
               for item in response.json["donor_alerts"])
    assert response.json["request"]["status"] == "pending"
    assert response.json["delivery_channel"] == "in_app"
    assert response.json["delivery_state"] == "available_in_app_only"
    assert response.json["external_delivery"] is False
    replay = client.post("/api/emergency-requests/create", json={
        "raw_text": "Need 2 units of O-negative urgently", "latitude": 21.180,
        "longitude": 72.820, "donor_radius_km": 20,
    }, headers={"Idempotency-Key": "fallback-alert-inapp-2026"})
    assert replay.status_code == 200
    assert replay.json["delivery_state"] == "available_in_app_only"
    assert replay.json["external_delivery"] is False
    assert len(replay.json["donor_alerts"]) == 4
    assert all(item["alert_status"] == "available_in_app"
               and item["delivery_channel"] == "in_app"
               and item["external_delivery"] is False for item in replay.json["donor_alerts"])
    request_headers = {"X-Request-Token": response.json["request_token"]}
    alerts_response = client.get(f"/api/donor_alerts?request_id={response.json['request']['id']}", headers=request_headers)
    assert alerts_response.status_code == 200
    alerts = alerts_response.json["alerts"]
    assert client.get(f"/api/donor_alerts?request_id={response.json['request']['id']}").status_code == 401
    assert all(alert["request"]["blood_type"] == "O-" for alert in alerts)
    assert all(alert["delivery_channel"] == "in_app"
               and alert["delivery_state"] == "available_in_app_only"
               and alert["external_delivery"] is False for alert in alerts)
    assert all("donor_id" not in alert for alert in alerts)
    donor_id, token = registered[0]
    own_alerts = client.get(f"/api/donor_alerts?donor_id={donor_id}", headers={"X-Donor-Token": token})
    assert own_alerts.status_code == 200 and len(own_alerts.json["alerts"]) == 1
    own_alert = own_alerts.json["alerts"][0]
    second_id, second_token = registered[1]
    second_headers = {"X-Donor-Token": second_token}
    second_alerts = client.get(f"/api/donor_alerts?donor_id={second_id}", headers=second_headers)
    assert len(second_alerts.json["alerts"]) == 1
    second_alert_id = second_alerts.json["alerts"][0]["id"]
    withdrawal = client.put(f"/api/donors/{second_id}/preferences", json={"opted_in_for_alerts": False}, headers=second_headers)
    assert withdrawal.status_code == 200
    assert client.get(f"/api/donor_alerts?donor_id={second_id}", headers=second_headers).json["alerts"][0]["status"] == "expired"
    accepted = client.post(f"/api/donor_alerts/{own_alert['id']}/respond", json={"response": "accepted"}, headers={"X-Donor-Token": token})
    assert accepted.status_code == 200
    assert accepted.json["request"]["status"] == "matched_donor"
    final_tracker = client.get(f"/api/emergency-requests/{response.json['request']['id']}/status", headers=request_headers)
    assert "donor_accepted" in [event["event_type"] for event in final_tracker.json["events"]]
    assert client.post(f"/api/donor_alerts/{own_alert['id']}/respond", json={"response": "accepted"}, headers={"X-Donor-Token": token}).status_code == 409
    rejected = client.post(f"/api/donor_alerts/{second_alert_id}/respond", json={"response": "accepted"}, headers=second_headers)
    assert rejected.status_code == 409
    assert client.get(f"/api/donor_alerts?donor_id={donor_id}").status_code == 401
    public_donors = client.get("/api/donors").json
    assert "donors" not in public_donors and public_donors["count"] == 7


def test_concurrent_donor_acceptances_have_exactly_one_winner(tmp_path):
    from database.models import EmergencyRequest, DonorResponse
    from routes.donor_alerts import donor_alert_bp
    race_app = Flask("race-test")
    race_app.config.update(
        TESTING=True, DEMO_MODE=True, SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'race.sqlite'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False, JWT_SECRET_KEY="race-test-secret-long-enough-for-jwt",
    )
    db.init_app(race_app)
    JWTManager(race_app)
    race_app.register_blueprint(donor_alert_bp)
    tokens = ["race-donor-token-one", "race-donor-token-two"]
    with race_app.app_context():
        db.create_all()
        emergency = EmergencyRequest(patient_name="Requester", blood_type="O-", units_required=1,
                                     hospital_name="Demo", latitude=21.18, longitude=72.82,
                                     urgency="high", status="pending",
                                     request_token_hash=hashlib.sha256(b"race-request-token").hexdigest())
        db.session.add(emergency)
        db.session.flush()
        alert_ids = []
        for index, token in enumerate(tokens):
            donor = Donor(name=f"Race donor {index}", phone=f"+91 90000 3300{index}",
                          blood_type="O-", latitude=21.18, longitude=72.82,
                          opted_in_for_alerts=True,
                          access_token_hash=hashlib.sha256(token.encode()).hexdigest())
            db.session.add(donor)
            db.session.flush()
            alert = DonorAlert(emergency_request_id=emergency.id, donor_id=donor.id, status="sent")
            db.session.add(alert)
            db.session.flush()
            alert_ids.append(alert.id)
        request_id = emergency.id
        db.session.commit()

    barrier = Barrier(2)
    def accept(alert_id, token):
        with race_app.test_client() as race_client:
            barrier.wait(timeout=5)
            return race_client.post(f"/api/donor_alerts/{alert_id}/respond", json={"response": "accepted"},
                                    headers={"X-Donor-Token": token}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda pair: accept(*pair), zip(alert_ids, tokens)))
    assert sorted(statuses) == [200, 409]
    with race_app.app_context():
        assert db.session.get(EmergencyRequest, request_id).status == "matched_donor"
        assert DonorResponse.query.filter_by(emergency_request_id=request_id).count() == 1
        assert DonorAlert.query.filter_by(emergency_request_id=request_id, status="accepted").count() == 1
        assert DonorAlert.query.filter_by(emergency_request_id=request_id, status="expired").count() == 1
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


def test_concurrent_idempotent_request_retries_create_one_request(tmp_path):
    from routes.emergency_requests import emergency_request_bp
    race_app = Flask("idempotency-race-test")
    race_app.config.update(
        TESTING=True, DEMO_MODE=True, SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'idempotency.sqlite'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False, JWT_SECRET_KEY="idempotency-race-secret-long-enough",
    )
    db.init_app(race_app)
    JWTManager(race_app)
    race_app.register_blueprint(emergency_request_bp)
    with race_app.app_context():
        db.create_all()
    barrier = Barrier(2)
    payload = {"blood_type": "AB+", "units_required": 1, "latitude": 21.18, "longitude": 72.82}
    key = "parallel-request-retry-2026"
    def submit():
        with race_app.test_client() as race_client:
            barrier.wait(timeout=5)
            return race_client.post("/api/emergency-requests/create", json=payload,
                                    headers={"Idempotency-Key": key})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: submit(), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert responses[0].json["request"]["id"] == responses[1].json["request"]["id"]
    assert responses[0].json["request_token"] == responses[1].json["request_token"]
    with race_app.app_context():
        assert EmergencyRequest.query.filter_by(idempotency_key_hash=hashlib.sha256(key.encode()).hexdigest()).count() == 1
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


def test_donor_registration_privacy_eligibility_and_preferences(client):
    response = client.post("/api/donors/register", json={
        "name": "Test Donor", "phone": "+91 91234 56789", "blood_type": "AB+",
        "latitude": 21.18, "longitude": 72.82, "opted_in_for_alerts": True,
    })
    assert response.status_code == 201
    donor = response.json["donor"]
    assert "phone" not in donor and "latitude" not in donor and "longitude" not in donor
    assert response.json["access_token"]
    assert db.session.get(Donor, donor["id"]).access_token_hash != response.json["access_token"]
    assert response.json["consent_notice_version"] == "1.0"
    from database.models import DonorConsentEvent
    assert DonorConsentEvent.query.filter_by(donor_id=donor["id"], action="granted").count() == 1
    donor_id = donor["id"]
    assert client.get(f"/api/donors/{donor_id}").status_code == 401
    headers = {"X-Donor-Token": response.json["access_token"]}
    assert client.get(f"/api/donors/{donor_id}", headers=headers).json["interval_reminder"]["interval_reminder_passed"] is None
    pref = client.put(f"/api/donors/{donor_id}/preferences", json={"opted_in_for_alerts": False}, headers=headers)
    assert pref.status_code == 200
    assert pref.json["donor"]["opted_in_for_alerts"] is False
    from database.models import DonorConsentEvent
    assert [event.action for event in DonorConsentEvent.query.filter_by(donor_id=donor_id).order_by(DonorConsentEvent.id)] == ["granted", "withdrawn"]
    assert client.put(f"/api/donors/{donor_id}/preferences", json={"opted_in_for_alerts": "true"}, headers=headers).status_code == 400
    assert client.post(f"/api/donors/{donor_id}/donations", json={}, headers=headers).status_code == 200


def test_historical_indicator_has_exact_method_source_and_observation_window(client):
    response = client.post("/api/predictions/run", json={"days": 365})
    assert response.status_code == 201
    assert response.json["count"] == 8
    assert "max(0, requested - donated) / requested" in response.json["method"]
    assert response.json["minimum_history_months"] == 3
    assert "not a forecast" in response.json["disclaimer"]
    dashboard = client.get("/api/predictions/dashboard?region=Surat")
    assert dashboard.status_code == 200
    assert dashboard.json["count"] == 8
    o_negative = next(p for p in dashboard.json["predictions"] if p["blood_type"] == "O-")
    assert o_negative["risk_score"] == "high"
    assert o_negative["not_a_forecast"] is True
    assert o_negative["analysis_window_start"]
    assert o_negative["analysis_window_end"]
    assert "forecast_window_start" not in o_negative
    assert o_negative["data_source"] == "simulated demo data"


def test_demo_dashboard_computes_historical_indicator_read_only(client):
    Prediction.query.delete()
    db.session.commit()
    app.config["AUTH_BYPASS"] = False
    try:
        dashboard = client.get("/api/predictions/dashboard?region=Surat")
        assert dashboard.status_code == 200
        assert dashboard.json["count"] == 8
        assert Prediction.query.count() == 0
        assert dashboard.json["predictions"][0]["analysis_window_start"]
        assert client.post("/api/predictions/run", json={"days": 365}).status_code == 401
    finally:
        app.config["AUTH_BYPASS"] = True


def test_historical_indicator_requires_three_distinct_months(client):
    DemandHistory.query.delete()
    Prediction.query.delete()
    db.session.commit()
    added = client.post("/api/predictions/history", json={
        "region": "Surat", "blood_type": "AB+", "date": date.today().isoformat(),
        "units_requested": 10, "units_donated": 5,
    })
    assert added.status_code == 201
    run = client.post("/api/predictions/run", json={"days": 365})
    assert run.status_code == 422
    assert run.json["minimum_history_months"] == 3
    assert run.json["insufficient_groups"][0]["observed_months"] == 1
    assert client.get("/api/predictions/dashboard").json["count"] == 0


def test_prediction_source_labels_mixed_user_submitted_history(client):
    today = date.today().isoformat()
    added = client.post("/api/predictions/history", json={
        "region": "Surat", "blood_type": "O-", "date": today,
        "units_requested": 2, "units_donated": 1,
        "data_source": "verified live feed",
    })
    assert added.status_code == 201
    assert added.json["history"]["data_source"] == "user-submitted historical data (unverified)"
    run = client.post("/api/predictions/run", json={"days": 365})
    assert run.status_code == 201
    o_negative = next(p for p in run.json["predictions"] if p["blood_type"] == "O-")
    assert o_negative["data_source"] == "mixed data sources"


def test_bank_queue_shows_assigned_request_and_allows_demo_fulfillment(client):
    created = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 1,
        "latitude": 21.189, "longitude": 72.814,
    })
    assert created.status_code == 201
    request_id = created.json["request"]["id"]
    bank_id = created.json["request"]["matched_bank_id"]
    queue = client.get(f"/api/blood-banks/{bank_id}/requests")
    assert queue.status_code == 200 and queue.json["count"] == 1
    item = queue.json["requests"][0]
    assert item["id"] == request_id and item["destination"]
    assert "requester_phone" not in item and "latitude" not in item
    fulfilled = client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "fulfilled"})
    assert fulfilled.status_code == 200
    assert client.get(f"/api/blood-banks/{bank_id}/requests").json["count"] == 0


def test_stock_updates_validate_groups_and_nearby_donor_results_are_private(client):
    bank = BloodBank.query.first()
    invalid = client.post(f"/api/blood-banks/{bank.id}/stock", json={"blood_type": "XYZ", "units_available": -2})
    assert invalid.status_code == 400
    assert client.post(f"/api/blood-banks/{bank.id}/stock/reserve", json={"blood_type": "A+", "units_required": 1}).status_code == 410
    donor = Donor.query.filter_by(blood_type="O-").first()
    response = client.get(f"/api/matching/nearby?blood_type=O-&latitude={donor.latitude}&longitude={donor.longitude}&radius=10")
    assert response.status_code == 200
    assert response.json["count"] >= 1
    for item in response.json["donors"]:
        assert not ({"id", "name", "phone", "latitude", "longitude", "distance_km"} & item.keys())


def test_auth_routes_reject_invalid_roles_and_issue_jwt(client):
    invalid = client.post("/api/auth/register", json={
        "name": "Admin", "email": "root@example.test", "password": "long-password", "role": "admin"
    })
    assert invalid.status_code == 400
    created = client.post("/api/auth/register", json={
        "name": "Coordinator", "email": "USER@example.test", "password": "long-password", "role": "requester"
    })
    assert created.status_code == 201
    assert client.post("/api/auth/register", json={"name": "Hospital", "email": "hospital@example.test", "password": "long-password", "role": "hospital"}).status_code == 400
    login = client.post("/api/auth/login", json={"email": "user@example.test", "password": "long-password"})
    assert login.status_code == 200
    assert login.json["access_token"]
    assert client.post("/api/auth/login", json={}).status_code == 400


def test_bank_reservations_are_released_on_cancel_and_consumed_on_fulfillment(client):
    from database.models import StockReservation
    def create_request():
        return client.post("/api/emergency-requests/create", json={
            "blood_type": "A+", "units_required": 2,
            "latitude": 21.189, "longitude": 72.814,
        }).json

    created = create_request()
    bank_id = created["request"]["matched_bank_id"]
    request_id = created["request"]["id"]
    assert created["request_token"]
    assert created["matched_bank"]["stock"]["units_available"] == 6
    assert created["matched_bank"]["stock"]["reserved_units"] == 2
    assert created["matched_bank"]["reservation"]["status"] == "active"
    assert client.get(f"/api/emergency-requests/{request_id}/status").status_code == 401
    headers = {"X-Request-Token": created["request_token"]}
    assert client.get(f"/api/emergency-requests/{request_id}/status", headers=headers).status_code == 200
    cancelled = client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "cancelled"}, headers=headers)
    assert cancelled.status_code == 200
    stock = next(item for item in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if item["blood_type"] == "A+")
    assert stock["units_available"] == 8 and stock["reserved_units"] == 0
    assert db.session.query(StockReservation).filter_by(emergency_request_id=request_id).one().status == "released"

    fulfilled_request = create_request()
    fulfilled_id = fulfilled_request["request"]["id"]
    fulfilled_headers = {"X-Request-Token": fulfilled_request["request_token"]}
    fulfilled = client.put(f"/api/emergency-requests/{fulfilled_id}/status", json={"status": "fulfilled"}, headers=fulfilled_headers)
    assert fulfilled.status_code == 200
    stock = next(item for item in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if item["blood_type"] == "A+")
    assert stock["units_available"] == 6 and stock["reserved_units"] == 0
    assert db.session.query(StockReservation).filter_by(emergency_request_id=fulfilled_id).one().status == "consumed"
    assert client.put(f"/api/emergency-requests/{fulfilled_id}/status", json={"status": "cancelled"}, headers=fulfilled_headers).status_code == 409


def test_production_bank_writes_are_owner_scoped_and_admin_verification_is_required(client):
    app.config.update(DEMO_MODE=False, AUTH_BYPASS=False)
    assert client.post("/api/predictions/history", json={}).status_code == 401
    assert client.post("/api/predictions/run", json={}).status_code == 401
    assert client.post("/api/blood-banks/register", json={
        "name": "Unauth bank", "latitude": 21.2, "longitude": 72.8,
    }).status_code == 401

    def register_and_login(email, role):
        created = client.post("/api/auth/register", json={
            "name": role.title(), "email": email, "password": "strong-pass-123", "role": role,
        })
        assert created.status_code == 201
        return client.post("/api/auth/login", json={
            "email": email, "password": "strong-pass-123",
        }).json["access_token"]

    bank_token = register_and_login("bank@example.test", "blood_bank")
    other_bank_token = register_and_login("other@example.test", "blood_bank")
    bank_headers = {"Authorization": f"Bearer {bank_token}"}
    assert client.post("/api/predictions/history", json={}, headers=bank_headers).status_code == 403
    assert client.post("/api/predictions/run", json={}, headers=bank_headers).status_code == 403
    bank_response = client.post("/api/blood-banks/register", json={
        "name": "Verified Later Centre", "latitude": 21.2, "longitude": 72.8,
    }, headers={"Authorization": f"Bearer {bank_token}"})
    assert bank_response.status_code == 201
    bank_id = bank_response.json["blood_bank"]["id"]
    assert bank_response.json["blood_bank"]["verified"] is False

    path = f"/api/blood-banks/{bank_id}/stock"
    queue_path = f"/api/blood-banks/{bank_id}/requests"
    assert client.get(queue_path).status_code == 401
    assert client.get(queue_path, headers={"Authorization": f"Bearer {other_bank_token}"}).status_code == 403
    assert client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"}).status_code == 200
    assert client.post(path, json={"blood_type": "A+", "units_available": 4}).status_code == 401
    assert client.post(path, json={"blood_type": "A+", "units_available": 4},
                       headers={"Authorization": f"Bearer {other_bank_token}"}).status_code == 403
    assert client.post(path, json={"blood_type": "A+", "units_available": 4},
                       headers={"Authorization": f"Bearer {bank_token}"}).status_code == 200

    from database.models import User
    admin = User(name="Test admin", email="admin@example.test", role="admin")
    admin.set_password("another-strong-pass")
    db.session.add(admin)
    db.session.commit()
    login = client.post("/api/auth/login", json={"email": "admin@example.test", "password": "another-strong-pass"})
    admin_token = login.json["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    verify_url = f"/api/admin/blood-banks/{bank_id}/verify"
    assert client.post(verify_url, json={"verified": True}, headers=admin_headers).status_code == 400
    verify = client.post(verify_url, json={
        "verified": True, "reason": "Partner contact details reviewed by app admin",
    }, headers=admin_headers)
    assert verify.status_code == 200
    assert verify.json["blood_bank"]["verified"] is True
    approval_event = verify.json["listing_approval_event"]
    assert approval_event["actor_user_id"] == admin.id
    assert approval_event["previous_approved"] is False and approval_event["new_approved"] is True
    admin_list_url = "/api/admin/blood-banks?approval=all"
    assert client.get(admin_list_url).status_code == 401
    assert client.get(admin_list_url, headers={"Authorization": f"Bearer {bank_token}"}).status_code == 403
    admin_list = client.get(admin_list_url, headers=admin_headers)
    assert admin_list.status_code == 200
    assert any(item["id"] == bank_id for item in admin_list.json["blood_banks"])
    audit_url = f"/api/admin/blood-banks/{bank_id}/approval-events"
    assert client.get(audit_url).status_code == 401
    assert client.get(audit_url, headers={"Authorization": f"Bearer {bank_token}"}).status_code == 403
    audit = client.get(audit_url, headers=admin_headers)
    assert audit.status_code == 200 and audit.json["count"] == 1

    request = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 1,
        "latitude": 21.2, "longitude": 72.8,
    })
    assert request.status_code == 201
    assert request.json["request"]["matched_bank_id"] == bank_id
    queue = client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"})
    assert queue.status_code == 200 and queue.json["count"] == 1
    request_id = request.json["request"]["id"]
    request_token_headers = {"X-Request-Token": request.json["request_token"]}
    response_path = f"/api/blood-banks/{bank_id}/requests/{request_id}/response"
    assert client.post(response_path, json={"action": "acknowledge"}).status_code == 401
    assert client.post(response_path, json={"action": "acknowledge"},
                        headers={"Authorization": f"Bearer {other_bank_token}"}).status_code == 403
    assert client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "fulfilled"}, headers=request_token_headers).status_code == 401
    assert client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "fulfilled"}, headers={"Authorization": f"Bearer {other_bank_token}"}).status_code == 403
    assert client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "fulfilled"},
                      headers={"Authorization": f"Bearer {bank_token}"}).status_code == 409
    acknowledged = client.post(response_path, json={"action": "acknowledge"},
                               headers={"Authorization": f"Bearer {bank_token}"})
    assert acknowledged.status_code == 200
    assert acknowledged.json["bank_response"] == "bank_acknowledged"
    assert "not an external system confirmation" in acknowledged.json["note"]
    assert client.post(response_path, json={"action": "acknowledge"},
                       headers={"Authorization": f"Bearer {bank_token}"}).status_code == 409
    callback = client.post(response_path, json={"action": "needs_callback"},
                           headers={"Authorization": f"Bearer {bank_token}"})
    assert callback.status_code == 200
    assert client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "fulfilled"},
                      headers={"Authorization": f"Bearer {bank_token}"}).status_code == 409
    acknowledged_again = client.post(response_path, json={"action": "acknowledge"},
                                     headers={"Authorization": f"Bearer {bank_token}"})
    assert acknowledged_again.status_code == 200
    queue = client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"})
    assert queue.json["requests"][0]["bank_response_state"] == "bank_acknowledged"
    fulfilled = client.put(f"/api/emergency-requests/{request_id}/status",
                           json={"status": "fulfilled"},
                           headers={"Authorization": f"Bearer {bank_token}"})
    assert fulfilled.status_code == 200
    assert client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"}).json["count"] == 0

    fallback_request = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 1, "latitude": 21.2, "longitude": 72.8,
    })
    assert fallback_request.status_code == 201
    fallback_id = fallback_request.json["request"]["id"]
    fallback_response_path = f"/api/blood-banks/{bank_id}/requests/{fallback_id}/response"
    assert client.post(fallback_response_path, json={"action": "decline"},
                       headers={"Authorization": f"Bearer {other_bank_token}"}).status_code == 403
    declined = client.post(fallback_response_path,
                           json={"action": "decline"},
                           headers={"Authorization": f"Bearer {bank_token}"})
    assert declined.status_code == 200
    assert declined.json["request"]["status"] == "pending"
    assert declined.json["request"]["matched_bank_id"] is None
    assert declined.json["fallback_alerts_queued"] > 0
    assert declined.json["notification_delivery"] == "in-app only; no external provider configured"
    status = client.get(f"/api/emergency-requests/{fallback_id}/status",
                        headers={"X-Request-Token": fallback_request.json["request_token"]})
    assert status.status_code == 200
    assert "bank_declined" in [event["event_type"] for event in status.json["events"]]
    from database.models import StockReservation
    reservation = StockReservation.query.filter_by(emergency_request_id=fallback_id).one()
    assert reservation.status == "released"
    restored_stock = client.get(path, headers={"Authorization": f"Bearer {bank_token}"}).json["stock"]
    assert next(row for row in restored_stock if row["blood_type"] == "A+")["reserved_units"] == 0
    app.config.update(DEMO_MODE=True, AUTH_BYPASS=True)


def test_donor_and_request_tokens_rotate_and_revoke_previous_values(client):
    donor = client.post("/api/donors/register", json={
        "name": "Rotate donor", "phone": "+91 90000 44401", "blood_type": "B+",
        "latitude": 21.18, "longitude": 72.82,
    })
    donor_id, old_donor_token = donor.json["donor"]["id"], donor.json["access_token"]
    donor_rotated = client.post(f"/api/donors/{donor_id}/token/rotate", headers={"X-Donor-Token": old_donor_token})
    assert donor_rotated.status_code == 200
    new_donor_token = donor_rotated.json["access_token"]
    assert new_donor_token != old_donor_token
    assert client.get(f"/api/donors/{donor_id}", headers={"X-Donor-Token": old_donor_token}).status_code == 401
    assert client.get(f"/api/donors/{donor_id}", headers={"X-Donor-Token": new_donor_token}).status_code == 200

    key = "rotation-idempotency-key-2026"
    payload = {"blood_type": "A+", "units_required": 1, "latitude": 21.189, "longitude": 72.814}
    request_created = client.post("/api/emergency-requests/create", json=payload, headers={"Idempotency-Key": key})
    request_id, old_request_token = request_created.json["request"]["id"], request_created.json["request_token"]
    rotated = client.post(f"/api/emergency-requests/{request_id}/token/rotate", headers={"X-Request-Token": old_request_token})
    assert rotated.status_code == 200
    new_request_token = rotated.json["request_token"]
    assert new_request_token != old_request_token
    assert client.get(f"/api/emergency-requests/{request_id}/status", headers={"X-Request-Token": old_request_token}).status_code == 401
    assert client.get(f"/api/emergency-requests/{request_id}/status", headers={"X-Request-Token": new_request_token}).status_code == 200
    replay = client.post("/api/emergency-requests/create", json=payload, headers={"Idempotency-Key": key})
    assert replay.status_code == 200 and replay.json["request_token"] == new_request_token


def test_requester_can_delete_request_and_all_linked_data(client):
    from database.models import RequestEvent, StockReservation
    created = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 2, "latitude": 21.189, "longitude": 72.814,
    })
    request_id = created.json["request"]["id"]
    bank_id = created.json["request"]["matched_bank_id"]
    token = created.json["request_token"]
    assert client.delete(f"/api/emergency-requests/{request_id}").status_code == 401
    removed = client.delete(f"/api/emergency-requests/{request_id}", headers={"X-Request-Token": token})
    assert removed.status_code == 200
    assert db.session.get(EmergencyRequest, request_id) is None
    assert StockReservation.query.filter_by(emergency_request_id=request_id).count() == 0
    assert RequestEvent.query.filter_by(emergency_request_id=request_id).count() == 0
    stock = next(item for item in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if item["blood_type"] == "A+")
    assert stock["reserved_units"] == 0 and stock["units_available"] == 8


def test_expiry_cleanup_releases_request_linked_stock_and_records_event(client):
    from database.models import RequestEvent, StockReservation
    from workflow import expire_overdue_requests
    created = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 2, "latitude": 21.189, "longitude": 72.814,
    })
    request_id = created.json["request"]["id"]
    bank_id = created.json["request"]["matched_bank_id"]
    emergency = db.session.get(EmergencyRequest, request_id)
    emergency.created_at = datetime.utcnow() - timedelta(hours=25)
    db.session.commit()
    before = next(row for row in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if row["blood_type"] == "A+")
    assert before["reserved_units"] == 2
    assert expire_overdue_requests() == 1
    assert emergency.status == "expired"
    assert db.session.query(StockReservation).filter_by(emergency_request_id=request_id).one().status == "released"
    after = next(row for row in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if row["blood_type"] == "A+")
    assert after["reserved_units"] == 0 and after["units_available"] == before["units_available"] + 2
    assert RequestEvent.query.filter_by(emergency_request_id=request_id, event_type="expired").count() == 1


def test_stale_stock_is_labeled_and_not_automatically_matched(client):
    bank = BloodBank.query.first()
    stock = next(item for item in bank.stock if item.blood_type == "A+")
    stock.observed_at = datetime.utcnow() - timedelta(days=3)
    db.session.commit()
    response = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 1, "latitude": bank.latitude, "longitude": bank.longitude,
        "bank_radius_km": 0,
    })
    assert response.status_code == 201
    assert response.json["request"]["matched_bank_id"] is None
    listed = client.get(f"/api/blood-banks/{bank.id}/stock").json["stock"]
    stale = next(item for item in listed if item["blood_type"] == "A+")
    assert stale["freshness_status"] == "stale"
    assert stale["source"] == "simulated demo data"


def test_donor_update_and_delete_use_profile_capability_and_erase_linked_data(client):
    from database.models import DonorConsentEvent, DonorResponse, EmergencyRequest, RequestEvent
    created = client.post("/api/donors/register", json={
        "name": "Erase me", "phone": "+91 90000 11223", "blood_type": "O-",
        "latitude": 21.18, "longitude": 72.82, "opted_in_for_alerts": True,
    })
    donor_id, token = created.json["donor"]["id"], created.json["access_token"]
    headers = {"X-Donor-Token": token}
    assert client.put(f"/api/donors/{donor_id}", json={"name": "Changed"}).status_code == 401
    assert client.put(f"/api/donors/{donor_id}", json={"opted_in_for_alerts": "false"}, headers=headers).status_code == 400
    updated = client.put(f"/api/donors/{donor_id}", json={"name": "Changed"}, headers=headers)
    assert updated.status_code == 200 and updated.json["donor"]["name"] == "Changed"
    created_request = client.post("/api/emergency-requests/create", json={
        "blood_type": "O-", "units_required": 2, "latitude": 21.18, "longitude": 72.82,
    })
    assert created_request.status_code == 201 and created_request.json["donor_alerts"]
    request_id = created_request.json["request"]["id"]
    alert_id = client.get(f"/api/donor_alerts?donor_id={donor_id}", headers=headers).json["alerts"][0]["id"]
    accepted = client.post(f"/api/donor_alerts/{alert_id}/respond", json={"response": "accepted"}, headers=headers)
    assert accepted.status_code == 200
    removed = client.delete(f"/api/donors/{donor_id}", headers=headers)
    assert removed.status_code == 200
    assert db.session.get(Donor, donor_id) is None
    assert DonorResponse.query.filter_by(donor_id=donor_id).count() == 0
    assert DonorAlert.query.filter_by(donor_id=donor_id).count() == 0
    assert RequestEvent.query.filter_by(actor_type="donor", actor_id=donor_id).count() == 0
    consent_events = DonorConsentEvent.query.filter_by(donor_id=None).all()
    assert any(event.action == "granted" for event in consent_events)
    request_row = db.session.get(EmergencyRequest, request_id)
    assert request_row.status == "pending" and request_row.matched_donor_id is None


def test_legacy_capability_migration_hashes_tokens_then_erases_plaintext():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE donors (id INTEGER PRIMARY KEY, access_token VARCHAR(128), access_token_hash VARCHAR(64))"))
        connection.execute(text("CREATE TABLE emergency_requests (id INTEGER PRIMARY KEY, request_token VARCHAR(128), request_token_hash VARCHAR(64))"))
        connection.execute(text("INSERT INTO donors (id, access_token) VALUES (1, 'donor-secret')"))
        connection.execute(text("INSERT INTO emergency_requests (id, request_token) VALUES (1, 'request-secret')"))
        migrate_legacy_capability_tokens(connection, "donors", "access_token", "access_token_hash")
        migrate_legacy_capability_tokens(connection, "emergency_requests", "request_token", "request_token_hash")
        donor = connection.execute(text("SELECT access_token, access_token_hash FROM donors WHERE id=1")).one()
        request_row = connection.execute(text("SELECT request_token, request_token_hash FROM emergency_requests WHERE id=1")).one()
    assert donor.access_token is None
    assert donor.access_token_hash == hashlib.sha256(b"donor-secret").hexdigest()
    assert request_row.request_token is None
    assert request_row.request_token_hash == hashlib.sha256(b"request-secret").hexdigest()
    engine.dispose()


def test_versioned_sqlite_migration_upgrades_legacy_schema_once():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE donors (id INTEGER PRIMARY KEY, access_token VARCHAR(128), opted_in_for_alerts BOOLEAN)"))
        connection.execute(text("CREATE TABLE emergency_requests (id INTEGER PRIMARY KEY, request_token VARCHAR(128))"))
        connection.execute(text("CREATE TABLE blood_banks (id INTEGER PRIMARY KEY, name VARCHAR(150))"))
        connection.execute(text("CREATE TABLE stock (id INTEGER PRIMARY KEY, blood_bank_id INTEGER, blood_type VARCHAR(5), units_available INTEGER, reserved_units INTEGER, last_updated DATETIME)"))
        connection.execute(text("CREATE TABLE donor_consent_events (id INTEGER PRIMARY KEY, donor_id INTEGER, action VARCHAR(20))"))
        connection.execute(text("CREATE TABLE donor_alerts (id INTEGER PRIMARY KEY, donor_id INTEGER, status VARCHAR(20))"))
        connection.execute(text("CREATE TABLE donor_responses (id INTEGER PRIMARY KEY, emergency_request_id INTEGER, donor_id INTEGER)"))
        connection.execute(text("CREATE TABLE demand_history (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE predictions (id INTEGER PRIMARY KEY)"))
        connection.execute(text("INSERT INTO donors VALUES (1, 'legacy-donor-token', 1)"))
        connection.execute(text("INSERT INTO emergency_requests VALUES (1, 'legacy-request-token')"))
        connection.execute(text("INSERT INTO blood_banks VALUES (1, 'Demo Legacy Centre')"))
        connection.execute(text("INSERT INTO stock VALUES (1, 1, 'O+', 4, 0, CURRENT_TIMESTAMP)"))
        connection.execute(text("INSERT INTO donor_alerts VALUES (1, 1, 'sent')"))
        connection.execute(text("INSERT INTO predictions VALUES (1)"))
        run_sqlite_migrations(connection, demo_mode=True)
        donor = connection.execute(text("SELECT access_token, access_token_hash, opted_in_for_alerts FROM donors WHERE id=1")).one()
        emergency = connection.execute(text("SELECT request_token, request_token_hash FROM emergency_requests WHERE id=1")).one()
        stock = connection.execute(text("SELECT source, verification_state, observed_at FROM stock WHERE id=1")).one()
        alert_status = connection.execute(text("SELECT status FROM donor_alerts WHERE id=1")).scalar_one()
        revisions = connection.execute(text("SELECT count(*) FROM bloodbridge_schema_migrations")).scalar_one()
        predictions_left = connection.execute(text("SELECT count(*) FROM predictions")).scalar_one()
        run_sqlite_migrations(connection, demo_mode=True)
        assert connection.execute(text("SELECT count(*) FROM bloodbridge_schema_migrations")).scalar_one() == revisions
    assert donor.access_token is None and donor.access_token_hash == hashlib.sha256(b"legacy-donor-token").hexdigest()
    assert donor.opted_in_for_alerts == 0
    assert emergency.request_token is None and emergency.request_token_hash == hashlib.sha256(b"legacy-request-token").hexdigest()
    assert stock.source == "simulated demo data" and stock.verification_state == "simulated" and stock.observed_at
    assert alert_status == "expired" and revisions == 3 and predictions_left == 0
    engine.dispose()


def test_donor_alert_opt_in_defaults_off(client):
    response = client.post("/api/donors/register", json={
        "name": "No alerts by default", "phone": "+91 90000 56789", "blood_type": "B+",
        "latitude": 21.18, "longitude": 72.82,
    })
    assert response.status_code == 201
    assert response.json["donor"]["opted_in_for_alerts"] is False
    assert response.json["consent_notice_version"] is None


def test_appointment_endpoints_are_disabled_until_resource_authorization_exists(client):
    donor = client.post("/api/donors/register", json={
        "name": "Private donor", "phone": "+91 90000 98765", "blood_type": "O+",
        "latitude": 21.18, "longitude": 72.82, "opted_in_for_alerts": False,
    })
    assert donor.status_code == 201
    donor_id = donor.json["donor"]["id"]
    bank_id = BloodBank.query.first().id
    payload = {
        "donor_id": donor_id, "blood_bank_id": bank_id,
        "appointment_date": "2026-11-01", "appointment_time": "10:00",
        "notes": "private health note",
    }
    assert client.post("/api/appointments", json=payload).status_code == 404
    assert client.get(f"/api/appointments/donor/{donor_id}").status_code == 404
    assert client.put("/api/appointments/1/cancel", json={}).status_code == 404


def test_request_creation_is_idempotent_and_private_capabilities_are_hashed(client):
    from database.models import EmergencyRequest
    headers = {"Idempotency-Key": "unique-request-2026-10-22"}
    payload = {"blood_type": "A+", "units_required": 1, "latitude": 21.189, "longitude": 72.814}
    created = client.post("/api/emergency-requests/create", json=payload, headers=headers)
    assert created.status_code == 201
    request_id = created.json["request"]["id"]
    token = created.json["request_token"]
    assert [event["event_type"] for event in created.json["events"]] == ["submitted", "app_side_hold_created"]
    stored = db.session.get(EmergencyRequest, request_id)
    assert stored.request_token_hash != token
    assert stored.idempotency_key_hash != headers["Idempotency-Key"]
    replay = client.post("/api/emergency-requests/create", json=payload, headers=headers)
    assert replay.status_code == 200
    assert replay.json["idempotent_replay"] is True
    assert replay.json["request"]["id"] == request_id
    assert replay.json["request_token"] == token
    tracked = client.get(f"/api/emergency-requests/{request_id}/status", headers={"X-Request-Token": token})
    assert [event["event_type"] for event in tracked.json["events"]] == ["submitted", "app_side_hold_created"]
    changed = client.post("/api/emergency-requests/create", json={**payload, "units_required": 2}, headers=headers)
    assert changed.status_code == 409
    assert client.get(f"/api/emergency-requests/{request_id}/responses").status_code == 401
    assert client.get(f"/api/emergency-requests/{request_id}/match-donors").status_code == 401
