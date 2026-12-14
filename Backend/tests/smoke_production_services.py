"""Smoke test non-demo SQLAlchemy/PostgreSQL and shared Redis dependencies.

Run only after `flask db upgrade` with PostgreSQL and Redis configured.
"""
from app import app, db


def main():
    assert app.config["DEMO_MODE"] is False, "smoke test must run in non-demo mode"
    with app.app_context():
        assert db.engine.dialect.name == "postgresql", db.engine.dialect.name
    with app.test_client() as client:
        health = client.get("/api/health")
        assert health.status_code == 200, health.get_data(as_text=True)
        assert health.headers.get("Cache-Control") == "no-store"
        statuses = [client.post("/api/emergency-requests/create", json={}).status_code
                    for _ in range(11)]
    assert statuses[:10] == [400] * 10, statuses
    assert statuses[10] == 429, statuses
    payload = {"blood_type": "A+", "units_required": 1,
               "latitude": 21.189, "longitude": 72.814}
    headers = {"Idempotency-Key": "ci-postgres-redis-smoke-2026"}
    environ = {"REMOTE_ADDR": "198.51.100.42"}
    with app.test_client() as client:
        created = client.post("/api/emergency-requests/create", json=payload,
                              headers=headers, environ_base=environ)
        assert created.status_code == 201, created.get_data(as_text=True)
        replay = client.post("/api/emergency-requests/create", json=payload,
                             headers=headers, environ_base=environ)
        assert replay.status_code == 200 and replay.json["idempotent_replay"] is True
        assert client.get("/api/emergency-requests").status_code == 200
    print("PostgreSQL writes/idempotency, Redis readiness/shared quotas, and API reads passed.")


if __name__ == "__main__":
    main()
