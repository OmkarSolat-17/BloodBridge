# BloodBridge authorization, state, and data provenance matrix

This matrix documents the current API policy after the remediation increments. It is an engineering aid, not a claim that the system is ready for real patient or donor data. `BLOODBRIDGE_DEMO_MODE=true` enables synthetic data only; it does not relax role/owner checks or enable wildcard CORS.

## Authorization classes

| Class | Credential / purpose |
|---|---|
| Public | No credential; only aggregate or intentionally public data. |
| Request capability | `X-Request-Token`, a random capability returned once at creation. Database stores only its SHA-256 digest. |
| Donor capability | `X-Donor-Token`, returned once at profile registration. Database stores only its SHA-256 digest. |
| Bank owner | JWT for a `blood_bank` account, plus ownership check against the requested bank. |
| Admin | JWT for an administrator provisioned from deployment configuration; public registration cannot create this role. |
| Test-only authorization bypass | Unit-test Flask config only. Production/demo startup defaults `AUTH_BYPASS=false`; never enable this for an internet-facing process. |

## Endpoint policy

| Endpoint group | Current policy | Notes / coverage |
|---|---|---|
| `GET /api/health`, dashboard stats, public bank list/stock, nearby banks, public request summary, prediction dashboard | Public | Responses are minimized; donor list returns only counts. Nearby-bank search is rate-limited. Bank stock remains reported data, not independently verified. |
| `POST /api/auth/register`, `/login` | Public | Only `requester` and `blood_bank` roles can self-register; minimum password length is 10. Admin accounts are provisioned through environment configuration. |
| `GET /api/auth/me` | JWT | Resolves the account from the database, not merely the JWT claims. |
| `POST /api/emergency-requests/parse`, `/create` | Public | Intake is deliberately public. `Idempotency-Key` is optional for compatibility; callers should send one to make retries safe. Parser and request-creation attempts are rate-limited using keyed address hashes: SQLite in demo mode, shared atomic Redis in non-demo mode. Nearby-bank search also has a separate per-IP quota. These are app-level controls, not edge DDoS protection. Free text is parsed but not persisted. |
| Request status GET/PUT, DELETE, token rotation, bank match, donor matching, donor broadcast/alerts, response listing | Request capability | Cancellation, deletion, and rotation require the current request token. Rotation revokes the previous token, including for idempotent requests. Deletion removes linked events, alerts, responses, and reservations, releasing an active app-side hold. In non-demo mode, fulfillment of a bank-matched request requires the matching bank owner; a request token cannot attest bank fulfillment. |
| Request-specific `GET /api/donor_alerts?request_id=...` | Request capability | Unscoped alert listing is rejected; donor-specific listing requires that donor's capability. |
| Donor profile, interval reminder, preference, donation log, update, delete, token rotation, dashboard | Donor capability | The bearer capability is scoped to one donor profile; rotation revokes the old value. Consent withdrawal expires sent alerts. Deletion removes linked alerts/responses and clears matching references. |
| Donor alert response | Donor capability | Alert claim and request acceptance use conditional database updates; only one acceptance can win. |
| Bank `/mine`, matched request queue, stock writes, request acknowledge/needs-callback/decline | Bank owner | JWT role and object ownership are checked in demo and non-demo modes. Acknowledge and callback are audited as bank-account actions; fulfillment requires a prior acknowledgement outside test bypass. Decline releases an active app-side hold, returns the request to pending, and queues only in-app donor alerts. Demo data flags affect visibility/provenance, not authorization. Newly submitted non-demo stock remains `unverified`. |
| Admin listing approval (`/verify`) and approval-event history | Admin | State changes require a reason and write an actor/timestamp audit row. The legacy `verified` flag means app-level listing approval only; it is not independent identity or stock verification. Only app-approved locations participate in non-demo matching. |
| Prediction history/run writes | Admin | Demo data mode does not bypass authorization. Submitted history remains explicitly unverified; derived indicators require three distinct months and describe past records only. |
| Appointment routes | Disabled | Blueprint is intentionally not registered until donor ownership, bank ownership, data minimization, and route tests are implemented. |
| `POST /api/blood-banks/<id>/stock/reserve` | Disabled (`410`) | Prevents standalone counter changes. Only emergency matching creates request-linked reservations. |

## Request states currently supported

```text
pending → matched_bank → fulfilled
   │          │             (terminal)
   │          ├──────────→ cancelled / expired
   ├→ matched_donor → fulfilled / cancelled / expired
   └────────────────────→ cancelled / expired
```

The donor acceptance path transitions `pending` to `matched_donor` with a conditional update. A bank match creates a request-linked `StockReservation` and changes counters inside BloodBridge only. A bank owner may record `acknowledge`, `needs_callback`, or `decline`: acknowledgment/callback are audit events while the request remains `matched_bank`; decline releases the app-side hold and returns the request to `pending`, queueing compatible in-app donor leads. Fulfillment outside isolated test bypass requires a prior bank-owner acknowledgment. These are account-authored actions in BloodBridge, not an external centre-system acknowledgement or provider delivery. `RequestEvent` records submission, app-side hold, bank response, donor response, terminal state, and donor deletion transitions; the requester sees a minimized activity timeline with the request token. A donor deletion after acceptance clears the donor link and returns the request to `pending`.

## Inventory provenance and freshness

Each stock record now has `source`, `observed_at`, and `verification_state`. Demo records are marked `simulated demo data` / `simulated`; bank-submitted values are marked `bank-submitted; unverified` / `unverified`. The application currently treats observations older than 48 hours as stale for automatic matching and presents their age/status in the bank-match result. **The 48-hour cutoff is a prototype default only**, not a clinical or partner-approved SLA; agree a threshold and component model with participating centres before a pilot.

## Remaining security/reliability gates

- Non-demo mode now requires Redis and uses an atomic shared fixed-window limiter (fails closed on Redis errors); local demo retains SQLite. Still add edge-level DDoS controls and operational abuse monitoring/alerting, and verify trusted proxy hops in the actual deployment.
- Fresh non-demo databases now use the Flask-Migrate/Alembic baseline; import-time schema creation is demo-only. Legacy SQLite has an explicit additive adoption command. CI is now configured to start PostgreSQL and Redis service containers and run a non-demo migration/readiness/quota smoke test, alongside SQLite migration checks. The workflow has not yet run in GitHub for these uncommitted changes; offline PostgreSQL SQL generation was also checked locally.
- `Backend/scheduler.py` and the single-replica Compose `expiry-scheduler` service now provide a runnable periodic worker. Deployment still must enable/monitor exactly one instance (or configure an external scheduler); it has not been run under Docker in this environment.
- Bearer/JWT tokens now use `sessionStorage` instead of persistent `localStorage` and are offered for one-time copying; this reduces persistence but does not protect against XSS or a compromised tab. Add recovery for lost tokens, retention schedules, and operator grievance/incident procedures. Token holders can rotate/delete individual requests; legacy requests without tokens need an operator retention path.
- Keep all demo/partner data clearly labeled; no live notification provider or approved e-RaktKosh feed is integrated.
