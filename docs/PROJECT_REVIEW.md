# BloodBridge — deck, PRD, and repository review

## Materials reviewed

- **Deck:** `PPSU-SIH-2026-53.pdf`, a six-page PDF export of the SIH 2026 idea submission for Team StrawHats. No separate `.ppt`/`.pptx` attachment was available in this workspace.
- **PRD:** the requirements pasted in the conversation.
- **Project:** the checked-out public repository `OmkarSolat-17/BloodBridge` at its initial commit.

## 1. What the deck proposes

The deck frames BloodBridge as one network with two complementary modes:

1. **Predictive layer:** analyze historical and seasonal demand by blood group and region; expose Low / Medium / High risk; alert banks early enough to plan stock or donation camps.
2. **Emergency layer:** accept text/voice requests, parse blood group/units/urgency/location, match nearby inventory with compatibility and distance in mind, reserve stock, and fall back to nearby donors.

The technical slides describe HTML/CSS/JS, Flask REST APIs, SQLite/SQLAlchemy, JWT/roles, a prediction engine, a matching engine, and a donor fallback. Feasibility and impact slides emphasize reduced search/coordination time, better use of perishable stock, and a phased pilot with a few partner banks.

### Deck strengths

- The “predictive + real-time” distinction is memorable and consistent with the product problem.
- The emergency fallback sequence is easy to pitch and gives the demo an understandable story.
- Pilot risks (stock freshness, incomplete data, donor logistics) are explicitly acknowledged rather than ignored.
- A small partner-bank pilot is a more credible path than claiming immediate nationwide integration.

### Deck claims to handle carefully in the live pitch

- Claims such as “the only workflow” and capability comparisons need defensible competitive research; present them as the team's proposed differentiator unless independently benchmarked.
- The infrastructure, waste, and inventory statistics on the slides should retain their original citations and dates. This review did not independently verify them. Clearly distinguish historical published figures from BloodBridge's own measurements.
- A simulated stock registry is not “real-time availability.” Say **demo inventory** unless a participating bank has actually updated and confirmed its stock.
- The deck's “AI” label is ahead of the currently connected implementation: there is no external NLP model or trained forecast in the prototype. Describe the current parser and risk score as transparent rules/heuristics, then pitch AI/data integrations as a next step.
- Matching coordinates a search; it cannot guarantee clinical compatibility, blood-component suitability, safe transport, or fulfillment. Keep clinician/blood-bank confirmation in the workflow.

## 2. PRD alignment and MVP cut

### Must-have path

The core user journey is:

`donor/bank records → stock update → text/voice request → structured confirmation → nearest exact-type stock match and reserve → donor broadcast if unavailable → donor response → status tracking`

A separate planning journey is:

`historical demand → transparent categorical risk estimate → bank planning signal`

The implementation favors understandable, working basics over pretending external services exist: voice is browser speech-to-text where supported; request parsing is offline rules; donor alerts are in-app records; stock/history data is marked synthetic; and prediction is a short historical supply-gap heuristic.

### Important PRD decisions reflected in code

- Blood-bank inventory is matched on the **requested blood type exactly**. Donor fallback uses the explicit red-cell compatibility table and filters for opt-in, distance, and the 90-day reminder interval.
- Availability is reserved/deducted in the app stock registry when a request is matched (synthetic in demo mode; partner-reported in non-demo mode).
- Phone numbers and exact donor coordinates are not serialized in public donor-list or donor-alert responses. Donor profile, eligibility, preference, donation-log, and donor alert-response routes require a random per-profile capability token. Request free text/contact/exact coordinates are omitted from public request JSON.
- First donor acceptance wins; outstanding alerts expire after a match.
- Forecasts are labeled as heuristic planning signals, not guaranteed predictions.

### Intentionally not represented as complete

- No Gemini/Groq API key/provider is configured. Parser results identify themselves as `offline_rules`; speech input is browser speech-to-text where supported.
- No verified e-RaktKosh API/data feed, SMS/push delivery, or independent partner identity verification. Non-demo mode has JWT-based bank accounts, owner-scoped stock writes, an admin verification endpoint, and a matched-request queue, but still needs operational hardening and identity checks.
- Seeded Surat stock, donors, and history are synthetic in demo mode. Non-demo bank stock is partner-reported and is not independently verified or guaranteed current; submitted forecast history is marked unverified.
- The 90-day count is only an app reminder. It is not a clinical determination of donor eligibility; qualified medical staff decide.
- No component-level matching, expiry/batch-level inventory, inter-bank transfer, audit-grade fulfillment verification, or secure requester-to-bank consent/contact handoff.
- The regional forecast is not trained or backtested. Source labels are explicit, but estimates do not establish 2–4 week predictive accuracy.

## 3. Repository baseline and defects found

At the initial commit the repository had Flask route/model files but no usable checked-out frontend: `Frontend` was an empty/broken Git submodule pointer with no `.gitmodules` mapping. The code had no setup guide or automated tests, checked in Python bytecode and a mutable SQLite database, and could not start in the clean environment because its Python dependencies were not installed. Inspection also found concrete integration and correctness defects:

- `app.py` imported a donor-broadcast function that did not exist in the route module, so application startup failed before serving requests.
- Donor logging code referenced an undefined `user_id`; several JSON handlers assumed a body existed and converted unchecked values into model fields.
- Text parsing silently defaulted missing units to one, and the original blood-type regex did not reliably handle symbols such as `O+`/`O-`.
- Stock matching did not consistently account for reservations; donor alert acceptance could let multiple donors claim/replace the same request.
- The client, PWA assets, installability metadata, and offline behavior were absent.
- Public serializers exposed donor phone/location and request contact/free text, conflicting with the PRD privacy requirement.

## 4. Changes in this completion pass

- Replaced the missing submodule frontend with a responsive, mobile-first single-page PWA: dashboard, emergency intake, rules-based parse preview, voice input where the browser supports it, donor profile/reminder, bank list/map, stock editor for demo, and donor alerts/acceptance.
- Made Flask serve the UI, manifest, worker, static assets, and API from one origin. The service worker caches the app shell and gives a clear offline response for API calls.
- Added a clearly marked deterministic synthetic Surat demo seed and a visible simulated-data notice.
- Reworked request validation, matching, donor eligibility/fallback, and status payloads; retained PRD-style endpoint aliases. The requester UI now has a polling status tracker, activity links back to requests, and cancellation that releases reserved demo units.
- Reworked prediction generation to be explicit about its historical supply-gap/seasonality heuristic and per-record provenance; seeded data is labeled simulated and submitted history unverified. The dashboard offers a qualified community-camp planning signal when categories score high.
- Fixed donor registration/donation handling, first-accept behavior, and donor privacy serialization.
- Added a configurable demo/production mode, JWT bank partner portal, owner-scoped stock writes, bank onboarding, admin verification, verified-only production bank discovery/matching, and bank-specific matched-request fulfillment queue. Production mode defaults demo seeding off and requires an admin bootstrap plus a configured JWT secret.
- Added setup/security instructions and expanded isolated API/integration coverage to 14 tests; stopped tracking Python bytecode and the local runtime database.

## 5. Next steps before a real pilot or judging claims of production readiness

1. Agree blood component and compatibility policy with blood-bank clinicians; model components, units, expiry, reservations, releases, and fulfillment audit trails.
2. Add verified partner onboarding, authentication/authorization for every write, requester/donor consent, private contact exchange, rate limits, audit logs, and secure data retention.
3. Replace the demo dataset only with licensed/approved, timestamped operational data; make staleness visible and require direct bank confirmation.
4. Connect an optional, provider-backed NLP service behind strict schema validation and keep deterministic fallback; measure parsing accuracy on representative Gujarati/English/Hindi requests.
5. Validate forecasting with enough history, appropriate seasonality, calibration/backtesting, and transparent confidence; do not promise 2–4 week accuracy before measurement.
6. Test with 2–3 partner banks and clinical/NGO coordinators, then define measured response-time, match accuracy, alert acceptance, and stock freshness targets.
