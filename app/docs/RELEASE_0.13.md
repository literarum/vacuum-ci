# Vacuum v0.13.0 — Station Center

## Scope and contract
Continue the actual v0.12.0 repository (base commit 3c9f8ae). No LLM, no new runtime dependencies, no undocumented physical commands. Existing DB tables retained; additive station tables. No physical T30C or live HA account used.

## Implementation
- Station UI: status, robot charge, return/cancel/stop, separate actions, reasons for blocking, station cycle history, HA settings, diagnostic readings and maintenance checklist/log.
- HA mapped buttons: empty, wash and dry promoted to canonical actions; base cleaning uses existing typed extra control. HA state aliases normalized; configured but unavailable station sensor is unknown rather than idle. HA sensor read-only allowlist (water, bag, tray, detergent, charging, temperature, lifespans) requires user mapping and reports literal values/units. No invented percentages. HA optional station wizard provides 8 command/setting fields and 9 sensor fields plus station state entity.
- Official: additional read-only AutoEmpty diagnostic status interpretation per vendor documentation. Existing empty command is only allowed when docked and station idle; documented idle cannot establish dock presence. No invented wash/dry/stop-heater commands.
- Durable station operation and command ledger transaction before dispatch. Pending, active, ended (observed idle, not physical success), rejected, uncertain and manually reviewed. No automatic retries; ambiguous starts, unknown state, lost connection and restart require review. Explicit robot STOP marks station operation uncertain; cannot guarantee station stop. Deadline 120 s for observing activity, 6 h total after dispatch for observing end; local bounds, not hardware guarantees. An action can start and finish between observations; then remains pending/uncertain, conservatively. State cannot prove causal identity of a physical station cycle.
- Block concurrent cleaning, schedules, conflicting station operations, manual drive and program launches. Advanced workflow station steps (empty/wash/dry/clean_base) and two templates, automatic execution simulation-only. User can configure native HA wash/empty/continuous options within reported constraints.
- Maintenance: 9 local tasks, configurable 1–365 days, explicit completion and optional notes, due status and deduplicated notification on overdue task while server runs. Unknown last date not overdue. Default intervals are local suggestions, not certified model-specific values. Native notification preference unchanged.
- Existing station mappings cleared if HA URL or robot entity changes in native wizard; configure them again. Per-device DB ownership remains incomplete, use separate database when changing physical device.

## Three passes / findings
A (spec/architecture): verified previous modules preserved, no new dependencies, API uses existing auth and request guard, HA controls are server-configured, station-specific journal and UI.
B (evidence/tests): 234 pytest tests passed (216 prior + 18 new), final 17.35 seconds in current Linux environment. Targeted tests include delayed/no observed start, no duplicate dispatch, disconnect, restart, reconciliation, unknown status, command errors, simulator clean→wash→dry, HA contract via mock HTTP, unknown sensor, source status parsing, reminders, config round-trip and old bindings invalidation. First targeted pass caught doubled regex escaping in wizard; fixed and retested. JS syntax via node --check, Python compile, git diff --check passed.
C (runtime/adversarial): real localhost health returned HTTP 200; Chromium blocked local navigation ERR_BLOCKED_BY_ADMINISTRATOR, so no web screenshot/E2E claim. Native Tk station setup smoke via Xvfb passed with synthetic config; both tabs and saved binding validated. Browser CI scenario added but unexecuted. No real station tests, no actual GitHub push. Local operation guard deliberately fails closed; no proof of physical dock identity/absence of external jobs, external apps can still send commands.

## Sources
- https://github.com/ecovacs-ai/ecovacs-skills-deebot-control/blob/main/references/api.md — GetWorkState, Charge, AutoEmpty read/start and status codes. Official command surface does not establish idle=docked.
- https://www.home-assistant.io/integrations/ecovacs/ — station buttons, state, mop wash interval, auto-empty frequency, continuous cleaning, lifespan sensors, model dependent.
- https://raw.githubusercontent.com/DeebotUniverse/client.py/dev/deebot_client/events/station.py — IDLE/EMPTYING_DUSTBIN/WASHING_MOP/DRYING_MOP state enum.
- https://help.ecovacs.com/uk/support/faq-detail?id=540 — tank care.
- https://help.ecovacs.com/global/support/faq-detail?id=1730 — tray maintenance guidance (check model applicability).
- https://www.manualslib.com/manual/3757180/Ecovacs-Deebot-T30c.html?page=20 — T30C maintenance manual mirror; intervals depend on model and actual conditions.

## Limitations / critic
Backend tests and native configuration are verified; web UX, physical station, real sensor capabilities and timings unverified. Physical automatic multistage execution, heater temperature, stop drying, pump/valve control, refilling tanks, and precise tank/dust bag measurement without sensors not implemented. Optional HA diagnostics depend on explicit entity mapping; ownership of entities is user-verified. Station completion reflects only observed state transitions, not mop cleanliness. No multi-robot support. Read-only sensor refresh does not imply hardware sampling freshness. Overall station module readiness 6/10 (self-assessment; physical hardware and browser E2E remain missing).
