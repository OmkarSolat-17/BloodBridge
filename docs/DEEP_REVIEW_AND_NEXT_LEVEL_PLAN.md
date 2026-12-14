# BloodBridge: Deep Repository Audit & Next-Level Plan

**Purpose:** a practical path from this hackathon MVP toward a credible, testable PoC and (only after partner validation) a pilot. This is intentionally **not SIH-specific**; it is framed for general hackathons, Gujarat SSIP, and early product validation.

**Audit date:** 22 October 2026. This review covers the current repository, its API/models/tests, the reconstructed frontend, the existing README/project review, and official public product/policy references listed at the end. The original `PPSU-SIH-2026-53.pdf` and the pasted PRD are not present as files in this checkout; `PROJECT_REVIEW.md` records the earlier deck/PRD analysis. Preserve a copy of the approved problem statement, current PRD, and deck in the project if they are still the source of requirements.

### Implementation status update — 22 October 2026

Phase 1 now includes disabled appointment APIs, capability authorization and rotation, explicit donor opt-in, idempotent/atomic request flows, request-linked reservations/events/expiry CLI, tested SQLite compatibility migrations, an Alembic baseline and SQLite adoption command, Redis-backed shared quotas for non-demo mode, safe demo authorization/CORS boundaries, CI checks, dependency auditing, tab-scoped browser tokens, a bank-owner response flow for acknowledge/callback/decline with audited events and provisional-hold release/fallback, a descriptive historical unmet-demand indicator with an explicit three-month coverage gate (no future forecast), a local Docker Compose stack whose web port binds to loopback, and a protected admin listing-review console with reasoned approval audit history. Donor alerts now use an explicit in-app inbox adapter (`external_delivery: false`), and app-level listing approval is not presented as independent bank identity verification. The current code-level suite passes: 35 tests (33 API tests plus 2 static frontend accessibility checks for named controls/buttons and image alt attributes), Python compile, JavaScript syntax, critical Ruff checks, dependency audit, YAML parsing, `git diff --check`, and a fresh SQLite Alembic upgrade/schema check/admin bootstrap. These static checks are not a browser, keyboard, screen-reader, or WCAG audit. Docker is unavailable here, so Compose config/runtime and the configured PostgreSQL/Redis CI smoke test remain unverified until CI or a Docker-enabled environment runs them. See `docs/AUTHORIZATION_AND_STATE_MATRIX.md` for current endpoint policy. Still not complete: verifying the newly configured GitHub service-container workflow, running the Docker stack, enabling/monitoring its single-replica scheduler, abuse monitoring/edge DDoS protection, lost-token recovery, notification/contact providers, approved partner feeds, and external validation. Do not treat code-level simulation or generated migration SQL as a partner pilot.

---

## 1. Executive assessment

BloodBridge has a **compelling problem and a useful demo backbone**, but it is not yet a dependable end-to-end service. Its best idea is not “another map of blood banks.” India already has e-RaktKosh, whose public surface includes component-level stock search and last-updated information, and C-DAC describes APIs and services around blood centres, requests, donors, and camps. BloodBridge should therefore aim to be a **freshness-aware coordination layer**: make a request understandable, route it to a participating blood-centre team, record an acknowledgement/decline/reservation outcome, and activate a consented donor fallback only when appropriate. That differentiation must be confirmed with local users rather than asserted in a pitch.

The current code proves several prototype mechanics: text parsing, nearby exact-group inventory matching, a local reservation counter, an opted-in donor fallback, a basic bank portal, an app-shell PWA, and a heuristic dashboard. It does **not** yet prove that a real blood centre received the request, that stock is clinically/operationally available, that a donor was actually notified, that a request reached a human, or that a forecast is predictive. Those are important distinctions for a judge, SSIP committee, hospital, and the team itself.

**Top recommendation:** spend the next sprint on **trust and workflow integrity**, not adding more AI. Close the public appointment-data exposure, eliminate overclaims about donor eligibility/stock reservations, make consent and contact handoff explicit, and demonstrate one transparent end-to-end path with a real partner or a clearly labelled simulation. Then build the data/API integration and evidence needed to justify expanding scope.

### Product thesis to test

> BloodBridge helps a requester and a participating blood-centre team coordinate the next safe action. It shows the source and age of inventory information, records whether a centre acknowledged or declined a request, and offers a consented donor lead as a fallback—without presenting a heuristic or a self-reported donor as a clinical decision.

---

## 2. What is in the repository now

| Area | What exists | What it does not establish yet |
|---|---|---|
| Flask app | Role/capability authorization, SQLite demo migrations, Alembic baseline, PostgreSQL driver, Redis shared quotas, security headers, admin bootstrap | Live PostgreSQL/Redis behavior, deployment monitoring/recovery, edge DDoS protection, or external security review |
| Emergency workflow | Public intake with rate limits/idempotency, exact blood-group matching, app-side holds, request tokens, audited transitions, status/cancel/expiry, manual directions/call path | Verified requester/hospital, centre-confirmed inventory, secure requester-to-centre contact relay, or external message delivery |
| Donors | Explicit opt-in/withdrawal and consent events, private capabilities, potential donor leads, self-reported interval reminder, in-app inbox | Clinical screening, verified donation history, SMS/push delivery, lost-token recovery, or externally validated consent/retention policy |
| Bank partner path | Owner-scoped stock/queue actions, admin listing-review page, reasoned approval audit history, stock provenance/freshness | Independent organization verification, partner-approved data feed, component/batch/expiry inventory, or guarantee of current stock |
| Risk dashboard | Historical unmet-demand indicator with source labels, observed window, and three-month coverage gate | A validated future forecast, calibrated uncertainty, or enough clean permissioned operational history |
| Frontend | Mobile-first PWA, text-only bank list beside map, provenance disclosures, English-India voice disclosure, static accessibility checks, admin review console | Real browser/screen-reader/mobile validation, reviewed Gujarati/Hindi localization, offline transactions, external push/SMS, or field-performance measurement |
| Tests/docs | 35 local tests, SQLite migration/schema checks, compile/syntax/lint/audit checks, CI/Compose definitions, authorization/operations/improvement plans | Green CI for current branch, Docker/Compose runtime validation, live PostgreSQL/Redis smoke result, or external pilot evidence |

### Repository integrity issue found and repaired during this audit

In the current checkout, `Frontend` was still represented in Git’s index as a **gitlink** (mode `160000`) with no `.gitmodules` mapping, and the working directory contained no frontend source. The user-facing ZIP did contain the frontend. I restored its eight source/assets from that archive and replaced the gitlink in the index with ordinary frontend files. This is a repository-delivery issue, not just a UI issue: a fresh clone must contain the actual frontend without needing an undocumented submodule setup.

The ZIP artifact remains in the repository root because it was requested. It is a distribution artifact; normally it should be kept out of source control and rebuilt from a release target rather than committed alongside the source.

---

## 3. Deep findings, ranked by risk

### P0 — Resolve before calling this a real pilot or using real personal data

#### 3.1 Appointment routes expose donor-linked records and permit unauthenticated mutation

`Backend/routes/appointments.py` is registered in production and its create, list, and cancel endpoints do not require a donor token, bank-owner JWT, or any other authorization. `Appointment.to_dict()` returns donor ID, bank ID, time, status, and arbitrary notes. I reproduced this against an isolated in-memory database in non-demo mode: unauthenticated appointment creation returned **201**, donor appointment listing returned **200** with those fields, and unauthenticated cancellation returned **200**. No real data was used.

**Decision:** either remove/disable appointment routes for this MVP or implement a complete authorization model (donor ownership for donor operations; bank ownership for bank operations), data minimization, input validation, and tests. Do not leave an attractive but unsafe endpoint merely because the frontend does not link to it.

**Implementation update (2026-10-22):** the appointment blueprint is no longer registered, so those routes return 404. This is a deliberate deferral, not a completed appointment product.

#### 3.2 “Eligible donor” is not a clinically safe product claim

`donor_eligibility_payload()` and both donor matching paths use a fixed 90-day check. Donor records do not include enough information to establish medical eligibility; no medical officer review, hemoglobin check, screening questionnaire, deferral history, component/donation type, or verified donation record exists. The UI and API currently risk turning “passed a simple date filter” into “eligible.” Official Indian sources describe medical-officer assessment and additional criteria; e-RaktKosh also presents a donor questionnaire and says its answers are general guidance, not a substitute for professional advice. NBTC standards and e-RaktKosh pages differ in how they express interval guidance, so the team must agree the applicable, current protocol with a licensed blood-centre professional.

**Decision:** change the product language to **“potential donor lead—blood centre to screen”** and **“self-reported interval check”** until a clinician-approved policy exists. Never approve or reject a person for donation in this app. Avoid collecting sensitive screening answers unless a partner and qualified clinical workflow require them.

**Implementation update (2026-10-22):** frontend/API copy now describes a self-reported interval reminder and potential donor leads. The date filter remains a crude routing reminder and is not a clinical rule; a licensed centre must define any policy before a pilot.

#### 3.3 “Reservation” currently means an internal counter, not a blood-bank commitment

`reserve_bank_match()` decrements `Stock.units_available` and increments `reserved_units` in this application’s database. It does not call the blood centre, place a hold in its system, validate component/batch/expiry, or obtain an acknowledgement. In non-demo mode the stock is still partner-reported. The current tracker copy is better than a claim of live stock, but judges and users can still interpret a matched result as guaranteed availability.

**Decision:** call this a **“provisional app-side hold”** in demo mode. In partner mode, distinguish `candidate → sent → acknowledged → centre-confirmed/declined → fulfilled/cancelled`; only use “reserved” after a partner-confirmed action. Display source and last-confirmed time, and mark old stock **stale / call to confirm** rather than matching it as fresh.

**Implementation update (2026-10-22):** provenance/freshness and bank-account-authored acknowledge/callback/decline events now exist. Decline releases the app-side hold; fulfillment requires bank acknowledgment. This remains an in-app assertion; no centre system is contacted, and it is not a partner-confirmed reservation.

#### 3.4 Donor opt-in and personal-data purpose are not strong enough

Donor registration defaults `opted_in_for_alerts` to `True`, and the backend applies `bool(value)` rather than requiring a JSON boolean. This can turn a string such as `"false"` into true. The UI checkbox begins checked. Request intake accepts/stores patient/requester fields and up to 1,000 characters of raw text; raw text may contain names, phone numbers, or other health context. Donor/request capability tokens are stored in plaintext in the database and browser local storage.

**Decision:** make opt-in **false by default**, capture a separate affirmative consent event, reject non-booleans, explain exactly what data is used/shared and for how long, keep request text ephemeral where possible, redact before logs/analytics, and provide an easy withdraw/delete path. Hash capability tokens at rest and support rotation/revocation. Ask a privacy/legal mentor to review the final notice and retention plan; this document is engineering guidance, not legal advice.

**Implementation update (2026-10-22):** donor opt-in defaults off with strict JSON boolean validation and grant/withdrawal events; legacy opt-ins without a grant event are disabled by migration. Raw request text is parsed but not persisted. Capability tokens are hashed server-side, rotatable, and now tab-scoped in browser storage. Data notice wording, legally approved retention, lost-token recovery, and independent legal review remain open.

#### 3.5 Multiple production routes bypass the new bank authorization controls

The new non-demo security covers important bank stock operations, but “production mode” is not equivalent to “all write routes secured.” Examples visible in route code:

- `/api/appointments/*`: no auth (see above).
- `POST /api/predictions/history` and `/api/predictions/run`: open writes/compute, allowing untrusted forecast-data injection or resource abuse.
- `/api/donor_alerts` can be called without a donor ID and returns the global alert list; request-specific alert data is not consistently protected.
- `GET /api/emergency-requests/<id>/match-donors` and `/responses` do not consistently require the request capability token.
- Emergency request creation is open and has no rate limit/idempotency control. Public intake can be a deliberate feature, but it needs abuse controls and a safe requester flow.
- Account registration allows several public roles, but requester/hospital workflows and their permissions are not implemented as full products.

**Decision:** build an explicit endpoint authorization matrix and apply it to every route. For each endpoint specify anonymous/public, requester capability, donor capability, bank owner, or admin. Add tests for no token, wrong role, wrong owner, expired/revoked token, and object-ID substitution. Keep emergency intake public only if product discovery supports that choice, and then add rate limits, abuse monitoring, field restrictions, and an optional verified callback path.

**Implementation update (2026-10-22):** the endpoint matrix and regression tests are maintained in `docs/AUTHORIZATION_AND_STATE_MATRIX.md` and `Backend/tests/test_api.py`. Prediction writes are admin-only, request/donor capabilities protect scoped routes, donor-alert queries require scope, bank operations check ownership, and emergency intake has persistent/shared rate limits depending on mode. Admin/role, wrong-owner, revoked-token, migration, and race cases have coverage; operational abuse triage and external callback verification remain open.

#### 3.6 Demo mode currently combines synthetic data with authorization bypass

`DEMO_MODE` controls more than the dataset: it enables wildcard CORS, permits unauthenticated bank registration/stock writes, and makes `require_bank_owner()` return success. That is acceptable only for a local throwaway walkthrough. It also means the default demo cannot convincingly demonstrate the owner/admin security story, even though non-demo mode has those controls.

**Implementation update (2026-10-22):** the first safe-demo boundary is now implemented. `DEMO_MODE` controls synthetic-data labeling/visibility only; `AUTH_BYPASS` defaults false and is enabled only explicitly in isolated test config. Bank register/write/queue operations and prediction writes require their normal JWT roles in demo mode too. CORS is opt-in through exact `CORS_ORIGINS` in every mode, and the bank portal now keeps the owner login visible in demo mode. Tests cover anonymous denial and authenticated owner workflow. Remaining: separate seed behavior already has its own flag, add seeded synthetic operator accounts only if their credentials can be provisioned safely, and further split provider/integration configuration. Do not enable auth bypass on a public process.

#### 3.7 First-donor-acceptance and request creation need concurrency/idempotency tests

The stock counter uses a conditional update, which is a good start. Donor acceptance, however, reads request/alert state and later commits without a compare-and-set/row lock. Two simultaneous acceptances may both see `pending`; a sequential test does not prove “first accept wins” under concurrency. Retries of request creation can also create duplicate emergencies/reservations because there is no idempotency key.

**Implementation update (2026-10-22):** donor acceptance and stock reservation use conditional updates; tests exercise concurrent donor acceptance and request creation/idempotency, and stock rows/reservations have uniqueness constraints. The current stock dimension remains blood-group-only; component/lot-level inventory is intentionally deferred pending centre guidance.

### P1 — Needed for an honest and genuinely differentiated product

#### 3.8 The inventory model omits dimensions users and centres need

`Stock` only models `(blood_bank_id, blood_type, units_available, reserved_units)`. It has a `last_updated` timestamp but no blood component, source, freshness policy, lot/expiry, or external source identifier; the database does not enforce one row per bank/type. e-RaktKosh’s public search exposes blood group and **component** selection and a **Last Updated** field. Its public surface also includes bank/camp information. The current model therefore cannot faithfully match PRBC vs platelets vs plasma, detect expired inventory, or express confidence in a stale record.

**Implementation update (2026-10-22):** source, observation time, verification state, freshness filtering, and a unique bank/blood-group stock key are implemented. Component, lot, expiry, and component-specific matching remain intentionally unimplemented until participating centres advise what they can maintain and verify.

#### 3.9 The “28-day forecast” is a historical category, not yet a forecast

`score_shortage_risk()` uses total unmet share and a light monthly adjustment. The seasonal adjustment divides the current month’s count by the average across the number of months present, which is not a sound same-month seasonal baseline. The score then labels the next 28 days despite no demonstrated training/backtest against future outcomes. The endpoint is public, and the frontend may trigger a prediction run when loading the dashboard. With limited or synthetic history, the useful answer is **“insufficient verified history”**, not a confident category.

**Implementation update (2026-10-22):** the UI/API now call this a historical unmet-demand indicator, expose the exact aggregate ratio and observed date window, require three distinct months per blood group, and invalidate prior future-window heuristic cache rows. No forecast is produced. A validated predictive model remains out of scope until permissioned operational outcomes and backtesting evidence exist.

#### 3.10 No real notification/handoff channel closes the emergency loop

Donor alerts are database rows displayed when a donor opens the app; no SMS, push, WhatsApp, or email provider is connected. The requester receives no secure contact handoff, and the bank queue does not establish that a human read or accepted a request. As a result, the loop is fully demonstrable in one browser/database but not yet an operational emergency coordination service.

**Decision:** add an adapter-based notification service and a minimal auditable delivery state (`queued/sent/failed/acknowledged`). For a hackathon, use a sandbox/fake provider and label it; for a field PoC, pick **one** approved channel with consent, opt-out, delivery receipts, and partner ownership. Add a deliberate human contact bridge—preferably the blood centre calls the requester through a consented/controlled relay, rather than exposing donor or patient contact data broadly.

**Implementation update (2026-10-22):** `Backend/notifications.py` now defines a notification-adapter contract and an `InAppInboxAdapter` that persists actionable `DonorAlert` rows. API and UI say alerts are only available in-app (`external_delivery: false`); the internal `sent` state means response availability, not proof of delivery. No external provider, provider outbox, delivery receipt, or contact relay is implemented. The next externally validated step is to select one consented channel with a partner; only then should an external adapter/outbox be enabled.

#### 3.11 Database migrations and supported deployment need a clear choice

**Implementation update (2026-10-22):** non-demo app import no longer creates or mutates schema. A Flask-Migrate/Alembic baseline now creates the current schema; `flask db upgrade` is exercised in CI against a fresh SQLite database, and PostgreSQL offline SQL generation was checked locally. `flask adopt-legacy-sqlite` runs the additive compatibility path and stamps the Alembic baseline for existing SQLite files after a backup. PostgreSQL is wired through psycopg, but no live PostgreSQL service was available for runtime/upgrade testing. Demo mode remains SQLite-only and uses the legacy additive ledger. Gunicorn is included as the production WSGI server; deployment still requires provisioned PostgreSQL, Redis, secrets, TLS, backups, and operator-managed scheduling/monitoring.

### P2 — Quality, accessibility, and demo polish

- The PWA caches same-origin shell files, but map tiles, Leaflet from unpkg, and Google Fonts are external. Offline should be described as **shell/offline guidance**, not offline operation. Add a text-only bank list fallback and clearly disclose browser speech recognition/provider behavior.
- The UI assumes English and `en-IN` voice recognition; no Gujarati/Hindi request language path is implemented. Add Gujarati, Hindi, and English copy/voice with manual confirmation before claiming multilingual intake.
- The frontend is a single large HTML page, a large JS file, and mostly minified CSS. This is fast for a hackathon, but changes are hard to verify. Split by feature and add browser tests before substantially expanding it.
- No CI, lint/type checks, browser automation, accessibility checks, security dependency scanning, operational logs, backups, or deployment runbook were found. There are 14 API tests, but no tests for the appointment route, many authorization routes, concurrency, real browser/PWA install, or migrations.
- Several copy elements still overstate “eligible donors,” “live”/reservation semantics, “lives touched” (a fixed `donations × 3` estimate), or a 2–4 week forecast. Use “potential donor lead,” “self-reported,” “historical signal,” and sourced/qualified impact language.

**Implementation update (2026-10-22):** CI now runs small static HTML checks for labeled controls, named buttons, and image alt attributes. The request form discloses that browser speech recognition is English (India) only and audio handling depends on the browser/provider. These changes do not substitute for browser automation, keyboard/screen-reader testing, or a WCAG audit.

---

## 4. Research implications and positioning

### Do not pitch as a replacement for e-RaktKosh

The official e-RaktKosh search surface supports state/district, blood group, component, bank category, and last-updated stock display. C-DAC describes e-RaktKosh as supporting blood-stock and centre information, online requests, donor registration/pledge, camps, dashboards, and open APIs. Before writing an integration, ask the relevant operator/C-DAC for API documentation, approval, test access, usage terms, and freshness/attribution rules. **Do not scrape the website or imply official partnership/API access without permission.**

A viable differentiated wedge is narrower and stronger: **explain data freshness and source; orchestrate a multi-step request with an actual centre acknowledgement; provide a consented fallback when that centre cannot help; and measure response time/outcomes.** A quick landscape check also found TheBloodApp publicly describes e-RaktKosh-backed availability, emergency requests, donor alerts/response tracking, and camps. That is the provider’s own product description—not an independent quality or impact audit—but it is enough to show that a feature checklist alone is not a defensible novelty claim. Interview users and compare the actual flows. If existing tools already solve the target workflow, pivot to a specific local gap instead of claiming novelty by default.

### Treat donor suitability as a professional decision

NBTC guidance assigns donor fitness review to a medical officer. The e-RaktKosh FAQ includes eligibility prompts and directs users to professional guidance. BloodBridge can help people self-report preferences and remember dates, but should not label someone “clinically eligible,” promise compatibility, or substitute for blood-bank screening. Resolve applicable whole-blood/component deferral rules with a local licensed blood centre before encoding any filter.

### Make privacy a product feature, not a footer

The DPDP Rules, 2025 were published by MeitY with a staged commencement schedule; the Gazette’s commencement clause makes several rules effective later than the publication date. Regardless of the applicable commencement date for a particular obligation, design now for a clear standalone notice, itemized data/purpose, consent withdrawal, rights/grievance route, data processor disclosure, retention/deletion, access controls, and breach response. Confirm the current commencement notifications and legal applicability with qualified counsel before a pilot.

### Why this matters for hackathons and SSIP

SSIP 2.0 distinguishes a PoC (show that the core idea works) from a prototype/basic MVP with key features, and describes institutional mentorship, incubation, IP, and milestone-based support. For a general hackathon, optimize for a reliable live demo, clear novelty grounded in evidence, technical depth, measurable impact, and a credible next step. For an SSIP proposal, keep the scope costed and milestone-based: validated user need, PoC evidence, prototype deliverables, mentor/partner plan, IP/open-source review, and a measurable pilot question. Do not sell a weekend build as a deployed health product.

---

## 5. Recommended build plan

### Phase 0 — Product discovery and pitch reset (1–3 days)

**Goal:** prove a narrow local problem worth solving and avoid duplicate features.

1. Interview 2–3 blood-centre staff, 1–2 hospital/ER coordinators, 1 NGO/community organizer, and 5–8 donors/request coordinators. Ask them to walk through the last real coordination incident (with no patient-identifying information): source of availability, how recent it was, who called whom, where delays occurred, and what “confirmed” means.
2. Draw today’s workflow and compare e-RaktKosh, each partner’s process, and community groups. Identify one measurable failure point, not a generic “blood is hard to find” claim.
3. Agree one launch segment and one component, one geography (Surat is the seed-data geography, not a strategic requirement), and one user who owns each state transition.
4. Obtain a non-binding letter of interest or pilot mentor if possible. Do not collect live donor/patient data until the institution has approved the workflow and safeguards.
5. Rewrite the problem statement, one-sentence value proposition, success metric, assumptions, and explicit non-goals. Keep citations for every external impact statistic in the pitch.

**Gate:** at least two independent frontline stakeholders confirm the same coordination gap and can explain how they would use/own the proposed workflow.

### Phase 1 — Safety, repo integrity, and reliability (2–4 days)

1. Keep the frontend as normal tracked source (the gitlink was replaced in this branch); remove generated ZIP/DB/bytecode from source history on the next clean release branch/commit.
2. Secure or disable the appointment routes; add route-by-route authorization tests. Secure request-specific donor matching/responses, prediction writes, and unfiltered donor alerts.
3. Change donor consent to explicit opt-in, default off, strict boolean validation, and auditable withdrawal. Remove unneeded free-text persistence and correct donor/impact language.
4. Introduce an authorization matrix and a status transition table. Add request idempotency, a reservation entity, conditional state transitions, race tests, and cleanup for expired requests.
5. Add versioned migrations; test migration from the existing SQLite file. Choose supported databases and deployment modes explicitly.
6. Add CI: Python compile + pytest, JavaScript syntax, lint, dependency audit, and a smoke test of PWA/API routes.

**Gate:** unauthorized reads/writes fail by role and owner; two simultaneous donor accepts yield one winner; repeated request submission with the same idempotency key cannot double-reserve; migration tests pass.

### Phase 2 — One genuine end-to-end partner workflow (1–2 weeks)

1. Add component and inventory provenance/freshness fields; define a stale threshold with partners. Show **source, last updated, and status** at every match.
2. Implement the request state machine with event history: `submitted → routed → acknowledged → confirmed/declined → fulfilled/cancelled/expired`. Distinguish a candidate match from partner-confirmed stock.
3. Build one partner response screen: accept/decline/needs-callback, confirm component/units and stock timestamp, capture operational outcome, and only mark fulfillment from an authorized role.
4. Add a minimal consented contact/handoff and one notification adapter. Keep a simulator for judges; add a real channel only with the relevant provider, opt-in, templates, monitoring, and partner approval.
5. Integrate with an approved test/sandbox feed if e-RaktKosh access is granted. If not, use an openly documented synthetic fixture and clearly label it; never imply live data.
6. Provide a fall-through manual path: if integration/channel is down, show bank contact/directions and tell the requester to call directly. No single external dependency should hide safety-critical contact information.

**Gate:** a partner can receive, acknowledge, decline/confirm, and close a request in a test workflow; requester sees the state; every inventory item has an auditable source/time; demo clearly distinguishes simulated from partner-confirmed data.

### Phase 3 — Measurable intelligence and local usability (1–3 weeks, after reliable data exists)

1. Replace fixed “eligibility” with a self-reported **screening reminder** and a clinician-approved, versioned policy if partners want a date filter. All UI/API language must say that final screening is done by staff.
2. Rename current risk output to a historical unmet-demand indicator. Compare simple baselines, use temporal holdouts, report error/calibration and confidence, and show “insufficient history” when evidence is weak. No ML model until there is adequate, permissioned, representative data.
3. Localize primary user flows into Gujarati, Hindi, and English; support browser capabilities with typed alternatives; test actual phones and low-bandwidth connections. Explicitly explain what voice recognition does and does not send/store.
4. Add accessible map/list fallback, stale-data states, larger tap targets, offline emergency information (not an offline claim for live transactions), and a real install test on Android Chrome.
5. Add analytics limited to operational events, not raw patient text or donor coordinates. Track funnel drop-off and latency with consent and retention limits.

**Gate:** usability sessions with at least five target users; no critical accessibility or mobile workflow blocker; forecasts remain hidden/qualified unless backtest and minimum-data criteria are met.

### Phase 4 — Evidence, SSIP/hackathon package, and pilot readiness (2–6 weeks)

- **Evidence:** measure request-to-acknowledgement time, stock freshness, confirmed-match rate, donor opt-in/response rate, cancellations, stale-match rate, and completion rate. Report sample size and date range. Do not claim lives saved from database activity.
- **Pilot:** 1–3 centres, one city/region, one chosen component/workflow, named staff owner, defined operating hours/escalation, incident contact, training, data-sharing approval, and a rollback/manual fallback.
- **SSIP:** submit a costed PoC/prototype plan through the institution’s SSIP contact; identify a domain mentor and technical/security mentor; include milestones, budget, test evidence, partner letter, IP/open-source inventory, and a realistic commercial/implementation path. Verify current eligibility and submission windows with the institute/SSIP portal.
- **Hackathon pitch:** present problem evidence → live 3-minute request workflow → what is truly integrated vs simulated → measured results (even if small) → architecture/safety → pilot ask. A successful demo is not a reason to overstate readiness.

---

## 6. Target architecture (keep the hackathon stack, add boundaries)

```text
Mobile PWA
  ├─ requester flow + capability/session handling
  ├─ donor opt-in/alerts
  └─ partner bank queue
          │ same-origin JSON API
Flask application (retain for PoC)
  ├─ request workflow + explicit authorization policy
  ├─ matching (component, location, freshness; never clinical approval)
  ├─ bank/source adapters (demo fixture | approved e-RaktKosh/partner feed)
  ├─ notification adapter + durable outbox (simulator | approved provider)
  └─ audit/event history
          │
PostgreSQL for shared pilot / SQLite for local demo
  ├─ versioned Alembic migrations
  ├─ inventory observations + reservation records
  ├─ minimal PII kept separate and access-controlled
  └─ aggregate, provenance-tagged forecast history
```

Do not make `DEMO_MODE` the only boundary. Separate **demo fixtures**, **authentication requirements**, **provider adapters**, **CORS**, **database**, and **seed behavior** so that enabling a demo dataset never silently disables security. For a hackathon, the simulator and real provider should implement the same interface so the demo can be replaced without rewriting business logic.

### Core domain records to add/refine

- `InventoryObservation`: centre, component, blood group, units, source, observed/received time, freshness status, external ID; batch/expiry only where partners permit and can maintain it.
- `RequestEvent`: actor, transition, timestamp, reason, source; append-only for audit and operational metrics.
- `Reservation`: request, specific observation/centre, units, state, expiry, release/consume event, partner reference; enforce transactional invariants.
- `Consent`: donor, purpose/channel, notice version, grant/revoke timestamps; no default opt-in.
- `NotificationOutbox`: request/recipient/channel/template/delivery state/provider ref; never store unnecessary message body or PHI.
- `ForecastRun`: input window, source coverage, method/version, output, backtest metadata; distinguish illustrative demo from evidence-backed signal.

---

## 7. Suggested judge-facing demo and success criteria

### 4-minute demo story

1. Start with the real coordination gap supported by two or three short stakeholder observations—not an unverified national statistic.
2. Show one request with a component, units, urgency, and a confirmed location; voice parsing is optional, with manual confirmation visible.
3. Show the bank result with **source + last update + freshness**. In a simulated run, show the “SIMULATED” label in the result itself, not only in a distant banner.
4. In a second request, demonstrate the no-stock route: an opted-in donor receives a simulated/approved-channel alert, a donor responds, and the bank remains the final screening authority.
5. Show the event/status trail and one metric: e.g. “request submitted → centre acknowledged in X minutes in our N-request test.” If no real partner data exists, show synthetic test numbers labelled as such.
6. End with the pilot ask: one participating centre, an approved data path, a staff owner, a mentor, and a short measurable experiment.

### Metrics to instrument before making impact claims

- Request completion and time-to-acknowledgement (median/p90).
- Percentage of stock observations within the agreed freshness limit.
- Candidate-match-to-centre-confirmation rate; stale/false-match rate.
- Donor notification delivery and response rate (only for consented channels).
- Completion/cancellation rate and time-to-close.
- Parser field accuracy by language and field (blood group/component/units/urgency); measure abstention as well as accuracy.
- Forecast baseline error and calibration, only if there is sufficient operational history.

---

## 8. Do now / do later / do not claim

### Do now

1. Fix the P0 appointment/auth/consent issues and add CI/security tests.
2. Validate the exact pain with local users and distinguish the product from e-RaktKosh.
3. Add component + freshness provenance and an end-to-end partner acknowledgement workflow.
4. Use one simulated or approved notification channel with truthful labels.
5. Ship a crisp local demo plus an SSIP-ready, costed PoC plan.

### Defer until evidence/partner access

- National-scale coverage, predictive ML, multiple notification channels, automated camp scheduling, a full hospital account portal, component/batch inventory across every blood product, and automated e-RaktKosh synchronization.

### Do not claim

- “Real-time availability” for seeded or manually entered stock.
- “Reservation confirmed” when only the BloodBridge counter changed.
- “Eligible donor,” “safe match,” or “lives saved” from self-reported records or heuristic arithmetic.
- “AI-powered forecast” without a connected model, evaluation data, and a reproducible backtest.
- “Only/first solution” without a documented competitor and workflow comparison.
- “Offline emergency service” when only the application shell is cached.

---

## 9. Research sources consulted

1. **e-RaktKosh, Blood Stock Availability** — official search fields include state/district, blood group, blood component, bank category, and a “Last Updated” column: [stock availability](https://eraktkosh.mohfw.gov.in/BLDAHIMS/bloodbank/stockAvailability.cnt).
2. **C-DAC, e-RaktKosh product information** — describes blood-centre, stock, camp, donor, online request, dashboard and open-API capabilities; API documentation, access terms, and authorization still need to be obtained from the operator: [C-DAC product page](https://www.cdac.in/index.aspx?id=product_details&productId=e-RaktKosh).
3. **TheBloodApp, public product description** — the provider describes e-RaktKosh-backed availability, requests, donor alerts/response tracking, and camps. Use this as a lead for competitive discovery, not as independent evidence of efficacy: [TheBloodApp](https://www.thebloodapp.com/).
4. **e-RaktKosh FAQ** — includes donor screening guidance and says blood availability should be checked with its current/live status and latest update: [official FAQ](https://eraktkosh.mohfw.gov.in/BLDAHIMS/bloodbank/eraktkoshfaq.cnt).
5. **National Blood Transfusion Council (NBTC), Blood Bank Standards** — discusses medical-officer assessment and donor-selection standards: [NBTC standards](http://nbtc.naco.gov.in/page/bloodbankstandard/). Confirm current local protocol with a licensed partner before translating any criteria into software.
6. **MeitY, Digital Personal Data Protection Rules, 2025** — final Gazette text and staged commencement information: [MeitY Rules 2025](https://www.meity.gov.in/documents/act-and-policies/digital-personal-data-protection-rules-2025-gDOxUjMtQWa?pageTitle=Digital-Personal-Data-Protection-Rules-2025). Applicability and current effective dates require qualified legal review.
7. **Government of Gujarat, SSIP 2.0 policy PDF** — defines PoC and prototype stages and describes mentorship/incubation and milestone-oriented support: [SSIP 2.0 official policy](https://www.ssipgujarat.in/datafiles/SSIP_2.0_Education_Department_Gujarat.pdf). Confirm current application instructions with the institution’s SSIP cell.
8. **Smart India Hackathon, post-win implementation guidance** — useful as one program example, not as a requirement for general hackathons: it calls hackathon outputs feasibility prototypes and describes further development, a project plan, mentors, and cybersecurity expertise before deployment: [SIH implementation guidance](https://www.sih.gov.in/projectImplementation).

---

## Bottom line

BloodBridge has enough working pieces to make a strong prototype, but the winning move is to **make the smallest real workflow trustworthy**. Prove that one verified source and one human partner can move a request from intake to acknowledged outcome, show exactly what is simulated, and measure the delay removed. Close the authorization, donor-consent, clinical-language, freshness, and data-protection gaps before expanding the feature list. That gives the project a stronger hackathon demo and a much more defensible SSIP PoC than adding another unvalidated “AI” feature.
