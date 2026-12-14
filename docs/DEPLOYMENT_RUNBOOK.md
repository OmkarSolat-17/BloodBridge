# BloodBridge deployment runbook (engineering baseline)

This is an operational checklist for a technical PoC deployment, not authorization to handle live donor or patient data. Obtain partner, clinical, privacy/legal, and security approval before any real-data pilot. Demo mode without an explicit `JWT_SECRET_KEY` generates an ephemeral per-process secret: keep it single-process, or provide the same explicit secret to every worker. Non-demo deployments must always use a persistent managed secret.

## Required service boundaries

- **Database:** PostgreSQL for a shared environment. Use `postgresql+psycopg://...`; do not put credentials in Git.
- **Rate-limit store:** Redis reachable by every web replica. Non-demo startup requires `REDIS_URL`; requests fail closed with HTTP 503 if Redis is unavailable.
- **Application server:** Gunicorn/WSGI behind a TLS-terminating reverse proxy. Do not expose Flask's built-in development server.
- **Scheduler:** exactly one managed cron/job runner must invoke expiry cleanup. Do not start a scheduler thread in each web worker.
- **Secrets:** a persistent random `JWT_SECRET_KEY` (32+ characters), initial admin email/password, database credentials, Redis credentials, and any proxy configuration belong in the deployment secret manager.

## Local containerized PoC

The repository includes `compose.yaml` with PostgreSQL, Redis, a one-shot migration/admin bootstrap, Gunicorn, and a dedicated single-replica expiry scheduler. Copy `.env.example` to `.env`, fill the required strong secrets, then run `docker compose up --build -d`; use `docker compose logs -f web expiry-scheduler` to inspect services. This is a convenience stack for engineering validation. The web port is bound to host loopback (`127.0.0.1`) by default; change that only when placing it behind a properly secured ingress. Compose runtime/config validation has not been run in this sandbox (Docker is unavailable), so confirm it in CI or a Docker-enabled environment. The stack is not internet-hardened and is not approval to process live data.

## First deployment

1. Provision PostgreSQL, Redis, TLS/reverse proxy, backups, and monitoring. Restrict database/Redis network access to the application and operator networks.
2. Install `Backend/requirements.txt` in a supported Python environment.
3. Configure `BLOODBRIDGE_DEMO_MODE=false`, `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET_KEY`, `BLOODBRIDGE_ADMIN_EMAIL`, and `BLOODBRIDGE_ADMIN_PASSWORD`. Set `CORS_ORIGINS` only to exact trusted origins if a separate frontend requires it. Set `BLOODBRIDGE_TRUSTED_PROXY_HOPS` only to the actual trusted proxy chain; otherwise leave it at zero.
4. From `Backend/`, run migrations and provision the first admin:

   ```sh
   FLASK_APP=app:app flask db upgrade
   FLASK_APP=app:app flask bootstrap-admin
   ```

   Application import does not mutate a non-demo schema. Run migrations as a release step, not independently in every web worker. Back up the database before each upgrade and rehearse rollback/restore. The current migration intentionally clears cached outputs from the old unvalidated future-window heuristic; historical demand input rows remain intact and can be reprocessed descriptively. A provisioned admin can use `/admin` for app-level listing review; each state change requires a non-sensitive reason and is audited. This process does not independently verify organization identity or stock.
5. Start the WSGI server, for example:

   ```sh
   gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 2 --access-logfile - --error-logfile - app:app
   ```

   Tune worker count and timeouts to the hosting platform. Health endpoint is `GET /api/health`; it does not prove partner availability or clinical readiness.
6. Verify that unauthenticated bank/prediction writes are denied, an authenticated bank owner cannot access another bank's records, Redis quotas return `429` with `Retry-After`, and verified-bank visibility behaves as configured. Do not use demo fixtures as production inventory.

## Expiry scheduler

Run the cleanup command every five minutes using the platform's singleton scheduler/cron facility. Example crontab entry (adjust paths, user, and log destination):

```cron
*/5 * * * * cd /srv/bloodbridge/Backend && FLASK_APP=app:app /srv/bloodbridge/.venv/bin/flask expire-overdue-requests >> /var/log/bloodbridge-expiry.log 2>&1
```

The cleanup command is safe to rerun and releases app-side holds for overdue requests. Alert if it has not succeeded within the agreed operational window. This is not a blood-centre reservation expiry mechanism.

## Existing SQLite installation

Back up the SQLite file first and test on a copy. From `Backend/`, with the intended database URL and non-demo secrets configured, run:

```sh
FLASK_APP=app:app flask adopt-legacy-sqlite
```

This applies the additive SQLite compatibility changes and stamps the Alembic baseline. It is SQLite-only. New/shared deployments should use `flask db upgrade`; do not run the SQLite adoption command on PostgreSQL.

## Monitoring, recovery, and operational gates

- Monitor API 5xx/latency, Redis connectivity and quota trips, database health/connection pool, scheduler last-success, disk capacity, and backup/restore status. Establish an on-call contact and incident/grievance path before pilot use.
- Rate-limit hashes do not replace edge DDoS controls, WAF rules, provider abuse detection, or alert triage. Validate proxy hop configuration from the actual ingress topology.
- Use encrypted backups with tested restores and retention/deletion procedures. Minimize logs; never log capability tokens, passwords, patient free text, donor phone numbers, or precise locations.
- Rotate persistent application secrets under a planned procedure. JWT key replacement invalidates existing JWTs; capability tokens require the existing rotation flow. Lost capability tokens cannot currently be recovered.
- Complete partner identity verification, inventory freshness/component policy, notification/contact handoff, local legal/clinical review, and real user/device testing before describing this as an operational health service.
