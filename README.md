# BloodBridge

BloodBridge is a hackathon prototype for coordinating emergency blood requests, blood-bank stock, opted-in donors, and transparent regional shortage-risk signals.

> **Safety and data notice:** This repository is a demonstration, not a clinical or emergency service. Seeded inventory, donors, and historical demand are synthetic; they are not e-RaktKosh data and must not be treated as live availability. Confirm blood suitability and stock with qualified staff and the blood bank. No actual SMS/push notification or external AI provider is connected.

## Run locally

Python 3.10+ is recommended.

```bash
cd Backend
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open <http://localhost:5000>. Flask serves the mobile-first PWA and JSON API from the same origin. The application binds to `0.0.0.0` for hosted preview compatibility.

A non-demo PostgreSQL/Redis PoC stack is also defined in `compose.yaml`: copy `.env.example` to `.env`, fill `JWT_SECRET_KEY`, admin credentials, `POSTGRES_PASSWORD`, and `REDIS_PASSWORD` with unique strong values, then run `docker compose up --build -d`. It starts PostgreSQL, Redis, a one-shot migration/admin bootstrap, the Gunicorn web service, and a single expiry-scheduler service. Port 8000 is for local testing; put a TLS reverse proxy in front before any network exposure. This compose profile is infrastructure scaffolding, not a validated or approved health-service deployment.

On the first local demo run, a SQLite database is created and can be seeded with clearly named Surat demo records. Seeding defaults off outside demo mode; set `BLOODBRIDGE_SEED_DEMO=true` only when you deliberately want sample data. Demo startup uses the additive SQLite compatibility ledger. For a fresh shared deployment, set `BLOODBRIDGE_DEMO_MODE=false`, configure `DATABASE_URL=postgresql+psycopg://...`, `REDIS_URL`, `JWT_SECRET_KEY`, and admin variables; then from `Backend/` run `FLASK_APP=app:app flask db upgrade` followed by `FLASK_APP=app:app flask bootstrap-admin`. Non-demo app startup does not mutate the schema. Existing SQLite installations should be backed up and adopted with `FLASK_APP=app:app flask adopt-legacy-sqlite`; do not use that command on PostgreSQL. Start a deployment with Gunicorn (not `python app.py`), and either run the single-replica `expiry-scheduler` Compose service or schedule `FLASK_APP=app:app flask expire-overdue-requests` externally. See `.env.example` and `docs/DEPLOYMENT_RUNBOOK.md` for setup and operational checks.

**Demo data is not an authorization mode.** `BLOODBRIDGE_DEMO_MODE=true` enables clearly labeled synthetic records and allows unverified demo locations to appear in demo search/matching; it does not bypass role or owner checks. Bank writes and request queues require a bank-owner JWT, and prediction-history/run writes require an admin JWT. Use the bank portal to create an account and register a location; public account registration is limited to requester and blood-bank roles, while admin/hospital identities must be provisioned by an administrator. Admins mark locations approved in BloodBridge through `POST /api/admin/blood-banks/<id>/verify`; each state change requires a reason and is audited. This is app-level approval, not independent identity or stock verification. Only app-approved listings appear outside demo mode. Keep synthetic data separate from real personal/medical data. If no `JWT_SECRET_KEY` is supplied in demo mode, the process creates an ephemeral random secret, so bank sessions expire on restart; use one worker or provide the same explicit secret to every demo worker. `CORS_ORIGINS` is opt-in and must list exact trusted origins. Provide a strong `JWT_SECRET_KEY` and configure `BLOODBRIDGE_ADMIN_EMAIL` / `BLOODBRIDGE_ADMIN_PASSWORD` (12+ characters) for non-demo deployments. Request status uses the private `X-Request-Token` issued at creation; donor-only routes use a per-profile `X-Donor-Token` returned at registration. These capability tokens are hashed at rest and can be rotated; the browser keeps them in tab-scoped `sessionStorage` and offers a one-time copy, reducing persistent exposure but not protecting against XSS or a compromised tab. A lost token still cannot be recovered without a working current token. Appointment endpoints are disabled. Donor alert opt-in defaults off, grants/withdrawals are recorded, and donors can delete their profile in-app or through the token-protected DELETE endpoint, which also removes linked alert/response data. Emergency request creation remains public: use the optional `Idempotency-Key` header (16–200 safe characters) to make retries safe. The MVP still lacks token recovery, formal bank identity verification, edge-level DDoS controls and abuse monitoring/alerting, a request retention schedule and legacy-record deletion path, and a secure requester-to-bank contact handoff. Stock observations older than 48 hours are excluded from automatic matching; that is a prototype default, not a partner-approved freshness SLA. Manual standalone stock reservations return `410`; the emergency-request flow creates the supported request-linked app-side hold.

**Abuse control:** public request creation is limited to 10 attempts per IP per hour, donor registration to 3/hour, account registration to 5/hour, and login to 10 per 5 minutes. Local demo mode uses SQLite; non-demo mode requires Redis and uses an atomic shared fixed-window counter, failing closed with 503 when Redis is unavailable. The shared application limit is not an edge/distributed DDoS defense. Behind a trusted reverse proxy, set `BLOODBRIDGE_TRUSTED_PROXY_HOPS` to the exact trusted hop count; do not trust arbitrary forwarded headers.

The historical unmet-demand indicator carries source labels: seeded demo rows are marked simulated; manually submitted history is explicitly unverified. It uses the descriptive ratio `0 if requested ≤ 0; otherwise max(0, requested − donated) / requested` after a minimum three-month coverage gate. It describes past records only; it is not a forecast.

## Core walkthrough

1. In demo mode, open **Blood banks & map** to review the explicitly simulated Surat inventory. In partner mode, only app-approved listings appear; approval is not independent identity verification, and all reported stock still needs direct confirmation.
2. Submit an emergency request. The text parser is rules-based/offline; browser speech-to-text is available only where supported. Review the extracted fields before submission.
3. A nearby bank with enough *exact blood-group* units may be matched and inventory adjusted in BloodBridge's database; this is only an app-side hold, not a blood-centre commitment. If no bank can match, opted-in potential donor leads with compatible red-cell groups may receive in-app alerts. The date-based interval is only a self-reported reminder, never a clinical eligibility decision. A requester can send an `Idempotency-Key` to make retries safe; status tracking uses a private token. Partner banks see matched requests and can acknowledge, request a callback, decline (releasing the app-side hold and queueing in-app donor leads), then record fulfillment after acknowledgment. These actions are recorded in BloodBridge; no external notification or centre-system integration is implied.
4. Register a donor in **Donor profile** and check **Donor alerts**. Alert consent defaults off; no SMS/push is sent. A licensed blood centre must screen anyone who responds.
5. Review the historical unmet-demand indicator. It aggregates the documented supply-gap ratio across submitted history with at least three distinct months per blood group. Source labels distinguish seeded synthetic history from unverified submitted history; no future need is predicted.

## API highlights

- `GET /api/health`
- `POST /api/emergency-requests/parse`
- `POST /api/emergency-requests/create`
- `GET /api/emergency-requests/<id>/status`, `POST /api/emergency-requests/<id>/token/rotate`, `DELETE /api/emergency-requests/<id>` (request capability required; rotation revokes the previous token; deletion removes linked activity and releases any active app-side hold)
- `POST /api/donors/register`, `GET /api/donors/<id>`, `POST /api/donors/<id>/token/rotate` (profile routes require the `X-Donor-Token` returned once at registration; rotation revokes the previous token)
- `GET /api/donor_alerts?donor_id=<id>`, `POST /api/donor_alerts/<alert_id>/respond`
- `GET /api/blood-banks/nearby?lat=<lat>&long=<lon>&radius=<km>`, `GET /api/blood-banks/mine`
- `GET /api/blood-banks/<id>/requests`, `POST /api/blood-banks/<bank_id>/requests/<request_id>/response` (partner-owned queue and acknowledge/needs-callback/decline actions; fulfillment requires prior acknowledgment outside tests)
- `/admin` (noindex administrative listing-review UI; requires a provisioned admin account)
- `GET /api/admin/blood-banks?approval=all|pending|approved`, `POST /api/admin/blood-banks/<id>/verify`, `GET /api/admin/blood-banks/<id>/approval-events` (admin JWT required; state changes require an audit reason and are explicitly app-level, not independent identity/stock verification)
- `GET /api/predictions/dashboard?region=Surat`, `POST /api/predictions/run`, `POST /api/predictions/history`

The PRD's underscore-style `/api/requests/...` and `/api/blood_banks/...` endpoints are retained as compatibility aliases where relevant. For the original deck/PRD gap analysis, see [docs/PROJECT_REVIEW.md](docs/PROJECT_REVIEW.md). For the deeper security/product audit and hackathon/SSIP roadmap, see [docs/DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md](docs/DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md). The sequenced next-step plan, with code tasks separated from external gates, is [docs/PROJECT_IMPROVEMENT_ROADMAP.md](docs/PROJECT_IMPROVEMENT_ROADMAP.md). Current endpoint access, state transitions, provenance, and open safety gates are listed in [docs/AUTHORIZATION_AND_STATE_MATRIX.md](docs/AUTHORIZATION_AND_STATE_MATRIX.md).

## Tests

```bash
cd Backend
pip install -r requirements.txt
pip install pytest
pytest -q
```

API tests use an isolated temporary SQLite database and do not touch the demo DB. The suite also has static HTML checks for programmatic form labels, named buttons, and image alt attributes; these do not replace browser, keyboard, screen-reader, or WCAG testing.
