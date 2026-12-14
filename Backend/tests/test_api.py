import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["BLOODBRIDGE_SEED_DEMO"] = "false"

import pytest
from app import app, db
from database.models import BloodBank, Donor, DonorAlert
from routes.emergency_requests import parse_request_text
from seed_demo import seed_demo_data


@pytest.fixture()
def client():
    app.config.update(TESTING=True, DEMO_MODE=True)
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


def test_pwa_and_health_are_served(client):
    assert client.get("/").status_code == 200
    assert client.get("/manifest.json").status_code == 200
    assert client.get("/service-worker.js").status_code == 200
    assert client.get("/api/health").json["ai_parser"].startswith("offline rules")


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
    assert "latitude" not in data["request"]
    assert "requester_phone" not in data["request"]
    assert "hospital_name" not in data["request"]


def test_fallback_alerts_only_eligible_opted_in_donors_and_first_accept_wins(client):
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
    })
    assert response.status_code == 201
    assert response.json["matched_bank"] is None
    assert len(response.json["donor_alerts"]) == 4
    assert response.json["request"]["status"] == "pending"
    alerts = client.get(f"/api/donor_alerts?request_id={response.json['request']['id']}").json["alerts"]
    assert all(alert["request"]["blood_type"] == "O-" for alert in alerts)
    assert all("donor_id" not in alert for alert in alerts)
    donor_id, token = registered[0]
    own_alerts = client.get(f"/api/donor_alerts?donor_id={donor_id}", headers={"X-Donor-Token": token})
    assert own_alerts.status_code == 200 and len(own_alerts.json["alerts"]) == 1
    own_alert = own_alerts.json["alerts"][0]
    accepted = client.post(f"/api/donor_alerts/{own_alert['id']}/respond", json={"response": "accepted"}, headers={"X-Donor-Token": token})
    assert accepted.status_code == 200
    assert accepted.json["request"]["status"] == "matched_donor"
    second_id, second_token = registered[1]
    second_alerts = client.get(f"/api/donor_alerts?donor_id={second_id}", headers={"X-Donor-Token": second_token}).json["alerts"]
    rejected = client.post(f"/api/donor_alerts/{second_alerts[0]['id']}/respond", json={"response": "accepted"}, headers={"X-Donor-Token": second_token})
    assert rejected.status_code == 409
    assert client.get(f"/api/donor_alerts?donor_id={donor_id}").status_code == 401
    public_donors = client.get("/api/donors").json
    assert "donors" not in public_donors and public_donors["count"] == 7


def test_donor_registration_privacy_eligibility_and_preferences(client):
    response = client.post("/api/donors/register", json={
        "name": "Test Donor", "phone": "+91 91234 56789", "blood_type": "AB+",
        "latitude": 21.18, "longitude": 72.82, "opted_in_for_alerts": True,
    })
    assert response.status_code == 201
    donor = response.json["donor"]
    assert "phone" not in donor and "latitude" not in donor and "longitude" not in donor
    assert response.json["access_token"]
    donor_id = donor["id"]
    assert client.get(f"/api/donors/{donor_id}").status_code == 401
    headers = {"X-Donor-Token": response.json["access_token"]}
    assert client.get(f"/api/donors/{donor_id}", headers=headers).json["eligibility"]["eligible"] is True
    pref = client.put(f"/api/donors/{donor_id}/preferences", json={"opted_in_for_alerts": False}, headers=headers)
    assert pref.status_code == 200
    assert pref.json["donor"]["opted_in_for_alerts"] is False
    assert client.post(f"/api/donors/{donor_id}/donations", json={}, headers=headers).status_code == 200


def test_prediction_run_and_dashboard_are_labeled_as_heuristic(client):
    response = client.post("/api/predictions/run", json={"days": 365})
    assert response.status_code == 201
    assert response.json["count"] == 8
    assert "heuristic" in response.json["method"]
    dashboard = client.get("/api/predictions/dashboard?region=Surat")
    assert dashboard.status_code == 200
    assert dashboard.json["count"] == 8
    o_negative = next(p for p in dashboard.json["predictions"] if p["blood_type"] == "O-")
    assert o_negative["risk_score"] == "high"
    assert o_negative["not_a_guarantee"] is True
    assert o_negative["data_source"] == "simulated demo data"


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
        "name": "Coordinator", "email": "USER@example.test", "password": "long-password", "role": "hospital"
    })
    assert created.status_code == 201
    login = client.post("/api/auth/login", json={"email": "user@example.test", "password": "long-password"})
    assert login.status_code == 200
    assert login.json["access_token"]
    assert client.post("/api/auth/login", json={}).status_code == 400


def test_bank_reservations_are_released_on_cancel_and_consumed_on_fulfillment(client):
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
    assert client.get(f"/api/emergency-requests/{request_id}/status").status_code == 401
    headers = {"X-Request-Token": created["request_token"]}
    assert client.get(f"/api/emergency-requests/{request_id}/status", headers=headers).status_code == 200
    cancelled = client.put(f"/api/emergency-requests/{request_id}/status", json={"status": "cancelled"}, headers=headers)
    assert cancelled.status_code == 200
    stock = next(item for item in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if item["blood_type"] == "A+")
    assert stock["units_available"] == 8 and stock["reserved_units"] == 0

    fulfilled_request = create_request()
    fulfilled_id = fulfilled_request["request"]["id"]
    fulfilled_headers = {"X-Request-Token": fulfilled_request["request_token"]}
    fulfilled = client.put(f"/api/emergency-requests/{fulfilled_id}/status", json={"status": "fulfilled"}, headers=fulfilled_headers)
    assert fulfilled.status_code == 200
    stock = next(item for item in client.get(f"/api/blood-banks/{bank_id}/stock").json["stock"] if item["blood_type"] == "A+")
    assert stock["units_available"] == 6 and stock["reserved_units"] == 0
    assert client.put(f"/api/emergency-requests/{fulfilled_id}/status", json={"status": "cancelled"}, headers=fulfilled_headers).status_code == 409


def test_production_bank_writes_are_owner_scoped_and_admin_verification_is_required(client):
    app.config["DEMO_MODE"] = False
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
    verify = client.post(f"/api/admin/blood-banks/{bank_id}/verify", json={"verified": True},
                         headers={"Authorization": f"Bearer {admin_token}"})
    assert verify.status_code == 200
    assert verify.json["blood_bank"]["verified"] is True

    request = client.post("/api/emergency-requests/create", json={
        "blood_type": "A+", "units_required": 1,
        "latitude": 21.2, "longitude": 72.8,
    })
    assert request.status_code == 201
    assert request.json["request"]["matched_bank_id"] == bank_id
    queue = client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"})
    assert queue.status_code == 200 and queue.json["count"] == 1
    request_id = request.json["request"]["id"]
    fulfilled = client.put(f"/api/emergency-requests/{request_id}/status",
                           json={"status": "fulfilled"},
                           headers={"Authorization": f"Bearer {bank_token}"})
    assert fulfilled.status_code == 200
    assert client.get(queue_path, headers={"Authorization": f"Bearer {bank_token}"}).json["count"] == 0
    app.config["DEMO_MODE"] = True
