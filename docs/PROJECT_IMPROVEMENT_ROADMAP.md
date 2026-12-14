# BloodBridge — Next Improvement Roadmap

**Prepared:** 22 October 2026
**Relationship to:** [`DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md`](DEEP_REVIEW_AND_NEXT_LEVEL_PLAN.md)
**Purpose:** turn the deep review into a practical next sequence without treating code, synthetic data, or a demo as evidence of blood-centre operations.

## Is the previous plan finished?

**Not fully.** The code changes that can be implemented and checked in this workspace are substantially in place: safer authorization and consent boundaries, request lifecycle controls, migrations, rate limits, an in-app-only alert adapter, an admin listing-review console with approval audit, a deployment scaffold, and local automated tests. The current local suite passes, but Docker/Compose and the configured live PostgreSQL/Redis smoke test have not been run here.

The plan's discovery, partner workflow, clinical/privacy/legal review, approved data access, external delivery, and real-world evaluation gates remain open. Do not call the product pilot-ready or an operational health service until those gates have evidence and named owners.

## Product guardrails for every phase

- Keep demo and synthetic data visibly labeled; never call it live or partner-confirmed.
- Treat a BloodBridge stock adjustment as an **app-side hold**, not a blood-centre reservation.
- Treat donor records as **potential leads**; licensed blood-centre staff make screening decisions.
- Do not send donor, patient, or requester information to a provider until the purpose, consent, channel, retention, and partner responsibilities are approved.
- Do not introduce forecasting or impact claims without permissioned data and reproducible evaluation.
- Preserve manual fallback instructions when an integration is unavailable.

## Phase A — Close local verification gaps

**Priority:** P0 · **Owner:** engineering · **External dependency:** Docker-enabled runner or CI

1. Run the checked-in CI workflow on the current branch after the changes are available to GitHub Actions. Confirm fresh SQLite migrations, PostgreSQL/Redis service startup, quota behavior, idempotent writes, and PWA/API tests.
2. On a Docker-enabled host, run `docker compose config --quiet`, build all services, and exercise startup, health checks, migration/bootstrap, web readiness, and scheduler logs.
3. Verify the host web port is loopback-bound by default. Document any intentional ingress change and place it behind TLS and access controls.
4. Test recovery procedures: restart services, restore a database backup, and confirm the scheduler runs exactly once.

**Exit criteria:** CI is green for the actual branch contents; Compose config/build and smoke tests pass on a Docker-enabled environment; failures and recovery steps are documented. These checks establish technical behavior only, not product or clinical readiness.

## Phase B — Validate the local problem before adding features

**Priority:** P0 · **Owner:** product lead · **External dependency:** local blood-centre and hospital/community participants

1. Conduct the interview set proposed in the deep review: blood-centre staff, hospital/ER coordinators, community organizers, donors, and request coordinators. Do not collect patient-identifying details.
2. Map one recent coordination workflow: source of stock information, how freshness is checked, who calls whom, what acknowledgement means, and where delays occur.
3. Compare the partner's existing process and e-RaktKosh. Pick one measurable failure point and one participant who owns each transition.
4. Record what the partner can actually supply: component, units, source, update time, confirmation semantics, operating hours, and escalation contact.
5. Obtain a named operational owner and a non-binding expression of interest before describing the work as a partner pilot.

**Exit criteria:** at least two independent frontline participants confirm the same narrow problem; one centre can name a workflow owner and describe a feasible test; product scope and non-goals are written down. Until then, retain demo mode and simulated data only.

## Phase C — Agree a safe partner workflow and data contract

**Priority:** P0 · **Owner:** product + partner operations · **External dependency:** partner and qualified clinical/privacy review

1. Agree one centre, one geography, one component, one request type, service hours, fallback, and escalation ownership.
2. Define what “received,” “acknowledged,” “can help,” “confirmed,” “declined,” and “fulfilled” mean. A bank account action in BloodBridge is not automatically an external centre-system confirmation.
3. Agree inventory provenance, allowed fields, update cadence, freshness cutoff, expiry/batch requirements, and a stop condition for stale data.
4. Define requester-to-centre contact handling: what is shared, when it is shared, who can access it, what consent is captured, and how a requester can withdraw/delete information.
5. Obtain privacy/legal and clinical review of notice text, retention/deletion, screening language, donor consent, and the partner's operational responsibilities.

**Exit criteria:** written partner-approved data contract, status semantics, privacy notice/retention policy, escalation/fallback, and named owners. If any of these are unavailable, do not enable real personal data or external contact.

## Phase D — Implement one approved channel and complete the loop

**Priority:** P1 · **Owner:** engineering + partner operations · **External dependency:** provider sandbox/credentials and partner approval

1. Keep the existing in-app inbox as the default and clearly label its delivery semantics.
2. Select one channel only after Phase C: provider sandbox first, real channel only with consent and partner approval.
3. Implement durable delivery lifecycle and idempotency for that channel: queued, attempted, sent/accepted by provider, failed, acknowledged, and expired. Do not equate provider acceptance with human receipt.
4. Minimize payloads; avoid patient free text and donor contact details; log identifiers/state only, never bearer tokens or sensitive message bodies.
5. Add provider timeouts, retry/backoff, deduplication, failure handling, operator-visible status, opt-out, and a manual call/directions fallback.
6. Add the partner-side action needed to confirm the selected component/units and actual availability. Keep fulfillment limited to an authorized, audited partner action.

**Exit criteria:** a sandbox/test workflow proves a single request can be created, delivered through the approved test channel, acknowledged by a human tester, declined/closed, and audited without duplicate delivery. Demo results remain labeled as simulated; production claims require partner-run evidence.

## Phase E — Local usability, accessibility, and language validation

**Priority:** P1 · **Owner:** design/engineering · **External dependency:** target users and fluent reviewers

1. Run browser-based keyboard and screen-reader checks, including request intake, donor consent, bank login, status tracker, and map/list fallback. Fix critical blockers before a field test.
2. Test on representative Android devices and constrained networks. Measure load time and ensure the text-only bank list and direct-call/manual fallback remain usable if map tiles or external fonts fail.
3. Localize primary flows into Gujarati, Hindi, and English only with fluent human review of safety, consent, date, number, and blood-group wording. Keep manual confirmation and typed alternatives. Do not infer clinical meaning from a translation.
4. Test speech recognition on supported browsers, disclose provider/audio behavior, and verify transcription and parsed fields before any request is submitted.
5. Describe offline behavior accurately: cached shell and guidance only; no offline request submission, stock, or delivery guarantees.

**Exit criteria:** no critical keyboard/screen-reader/mobile blocker in the tested flows; reviewed translations; measured device/network results; and the offline boundary is visible in-product.

## Phase F — Operate a small, measurable PoC

**Priority:** P1 · **Owner:** named pilot operator + partner · **External dependency:** approval, trained users, operational support

1. Limit the pilot to the agreed centre, component, geography, user roles, and dates. Provision no live data until approvals are complete.
2. Train staff; document hours, escalation, incident/grievance contact, data deletion, backup/restore, and rollback to the partner's existing process.
3. Measure request completion, time to human acknowledgement, stock observation freshness, confirmation/decline rate, stale-match rate, cancellations, and donor opt-in/response only if an approved channel is used.
4. Report denominators, sample size, date range, data source, missing data, and limitations. Do not translate activity counts into “lives saved.”
5. Review incidents and workflow burden with staff before expanding or adding features.

**Exit criteria:** partner-approved test report and decision to stop, revise, or expand. No scale-up based only on successful demos or synthetic records.

## Phase G — Funding, release, and scale decisions

**Priority:** P2 · **Owner:** project lead · **External dependency:** institution/SSIP and partner process

- Prepare a costed plan from real quotes and institution requirements (hosting, provider messages, support, security review, training, and partner integration); do not invent or imply approved funding.
- Assemble the current PRD/problem statement, partner letter, mentor names, test report, budget, milestones, IP/open-source inventory, and realistic commercial/implementation path.
- Verify current SSIP/hackathon eligibility and dates with the institution rather than relying on old programme guidance.
- Consider additional components, regions, feeds, predictive analytics, or hospital accounts only after the current PoC has evidence and a partner owner.

**Exit criteria:** institution confirms submission requirements; budget is sourced; partner evidence and operating plan are current; all product claims are supported.

## Immediate backlog, in order

| Order | Work item | Can be done in this repository now? | Done when |
|---|---|---|---|
| 1 | Run CI on current pushed branch and Docker Compose/service smoke | No, requires remote CI/Docker runtime | Real workflow and runtime logs are green and retained |
| 2 | Prepare and conduct privacy-safe local interviews | Preparation yes; validation no | Discovery gate in Phase B is met with notes and consent |
| 3 | Approve partner data/status/contact contract | No, requires partner and review | Phase C artifacts are signed off by named owners |
| 4 | Add one external provider adapter | Scaffold only; cannot send safely yet | Phase D approval, credentials, consent and sandbox test exist |
| 5 | Browser/device/accessibility and language testing | Static source checks only | Phase E is completed with real device/reviewer results |
| 6 | Pilot and impact report | No, requires operating partner and real events | Phase F evidence exists with denominators and limitations |

## Stop conditions

Pause rollout and return to the partner/manual workflow if stock provenance is missing or stale, a notification/contact path is unapproved, consent cannot be established, the assigned operator is unavailable, data deletion/incident handling is not defined, or the application cannot reliably surface the manual fallback. A successful software test does not waive these conditions.
