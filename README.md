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

On the first run, a local SQLite database is created and seeded with clearly named demo records for Surat when demo mode is enabled. Seeding defaults off outside demo mode; set `BLOODBRIDGE_SEED_DEMO=true` only when you deliberately want sample data. Set `DATABASE_URL` to use another SQLAlchemy database URL. See `.env.example` for configuration.

**Demo mode is intentionally permissive.** `BLOODBRIDGE_DEMO_MODE=true` allows stock editing and request coordination without partner accounts and uses synthetic data. Do not expose it publicly or use real personal/medical data. For a secured non-demo API, set `BLOODBRIDGE_DEMO_MODE=false`, provide a strong `JWT_SECRET_KEY`, and configure `BLOODBRIDGE_ADMIN_EMAIL` / `BLOODBRIDGE_ADMIN_PASSWORD` (12+ characters). Bank partners create an account, register a location, and manage only their own stock. Admins verify locations through `POST /api/admin/blood-banks/<id>/verify` using an admin JWT; only verified banks appear in public search/matching. Bank partners see requests matched to their location and can record fulfillment. Request status uses the private `X-Request-Token` issued at creation; donor-only routes use a per-profile `X-Donor-Token` returned at registration. These capability tokens are kept in browser local storage, so browser/device access matters. The MVP still lacks token recovery/rotation, formal bank identity verification, audit/rate-limit/retention controls, and a secure requester-to-bank contact handoff.

Forecasts carry a data-source label: seeded demo rows are marked simulated; manually submitted history is explicitly unverified. Both produce a heuristic signal only.

## Core walkthrough

1. In demo mode, open **Blood banks & map** to review the explicitly simulated Surat inventory. In partner mode, only verified locations appear; all reported stock still needs direct confirmation.
2. Submit an emergency request. The text parser is rules-based/offline; browser speech-to-text is available only where supported. Review the extracted fields before submission.
3. A nearby bank with enough *exact blood-group* units is matched and units are reserved in the registry. If no bank can match, opted-in donors with compatible red-cell groups who are at least 90 days from their recorded donation may receive in-app alerts. The requester gets a token-protected status tracker and can cancel to release a bank reservation. Partner banks see their matched-request queue and can record fulfillment.
4. Register a donor in **Donor profile** and check **Donor alerts**. The 90-day interval is an app reminder, not medical eligibility advice; no SMS/push is sent.
5. Review the 28-day category-level risk dashboard. It is a simple historical supply-gap heuristic, not a validated predictive model. Source labels distinguish seeded synthetic history from unverified submitted history.

## API highlights

- `GET /api/health`
- `POST /api/emergency-requests/parse`
- `POST /api/emergency-requests/create`
- `GET /api/emergency-requests/<id>/status`
- `POST /api/donors/register`, `GET /api/donors/<id>` (profile-specific routes require the `X-Donor-Token` returned once at registration)
- `GET /api/donor_alerts?donor_id=<id>`, `POST /api/donor_alerts/<alert_id>/respond`
- `GET /api/blood-banks/nearby?lat=<lat>&long=<lon>&radius=<km>`, `GET /api/blood-banks/mine`
- `GET /api/blood-banks/<id>/requests` (partner-owned queue; matched destinations only)
- `POST /api/admin/blood-banks/<id>/verify` (admin JWT required outside demo mode)
- `GET /api/predictions/dashboard?region=Surat`, `POST /api/predictions/run`, `POST /api/predictions/history`

The PRD's underscore-style `/api/requests/...` and `/api/blood_banks/...` endpoints are retained as compatibility aliases where relevant. For the original deck/PRD gap analysis, see [docs/PROJECT_REVIEW.md](docs/PROJECT_REVIEW.md). For the deeper security/product audit and hackathon/SSIP roadmap, see [docs/DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md](docs/DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md).

## Tests

```bash
cd Backend
pip install -r requirements.txt
pip install pytest
pytest -q
```

Tests use an isolated temporary SQLite database and do not touch the demo DB.
