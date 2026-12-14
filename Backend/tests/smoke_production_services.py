"""Smoke test non-demo SQLAlchemy/PostgreSQL and shared Redis dependencies.

Run only after `flask db upgrade` with PostgreSQL and Redis configured.
"""
import sys
from pathlib import Path

# Running this file directly sets sys.path[0] to Backend/tests, not Backend.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app, db  # noqa: E402


def main():
    phase = "non-demo configuration"
    try:
        assert app.config["DEMO_MODE"] is False, "smoke test must run in non-demo mode"
        phase = "PostgreSQL connection"
        with app.app_context():
            assert db.engine.dialect.name == "postgresql", db.engine.dialect.name
        phase = "PostgreSQL and Redis readiness"
        with app.test_client() as client:
            health = client.get("/api/health")
            assert health.status_code == 200, health.get_data(as_text=True)
            assert health.headers.get("Cache-Control") == "no-store"
            phase = "Redis shared quota"
            statuses = [client.post("/api/emergency-requests/create", json={}).status_code
                        for _ in range(11)]
        assert statuses[:10] == [400] * 10, statuses
        assert statuses[10] == 429, statuses
        phase = "PostgreSQL request creation and idempotency"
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
            phase = "PostgreSQL API read"
            assert client.get("/api/emergency-requests").status_code == 200
        print("PostgreSQL writes/idempotency, Redis readiness/shared quotas, and API reads passed.")
    except Exception as error:
        detail = f"{phase}: {type(error).__name__}: {error}"
        detail = detail.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Production-service smoke failure::{detail}", flush=True)
        raise


if __name__ == "__main__":
    main()
