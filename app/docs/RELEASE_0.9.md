# Vacuum 0.9.0 — Local Workspace
## Changes
- Local-only decision logic; no LLM dependency/service. Existing vendor cloud integrations remain.
- Rules stored in SQLite with daily idempotency, timezone/day filters, explicit enablement, battery and state checks, audit results. Condition is rechecked after provider refresh before command dispatch.
- New personal workspace preferences in browser storage, context recommendations, local event center, reduced motion/large text and simple mode.
- Route preview endpoint calculates line containment in feasible center polygons after obstacles/walls are subtracted; does not dispatch. Map editor supports manual route points, export, undo, contextual furniture edits and drag. Route preview is invalidated after map changes. HA room polygons can be viewed without assuming trace coordinate alignment. Candidate rooms below 90% estimated coverage are presented for review, not automatically cleaned.
- Daily SQLite snapshots are opt-in, seven dated snapshots retained, copy via separate reader, integrity checked. Offline recovery into a new file verifies provider, disables schedules/rules/backup, interrupts active workflows and blocks in-progress guided missions. Previous database retained.
- Optional Tk launch center. Standard one-click launch remains. Native center is not a standalone desktop webview or system tray.
## Validation
- 173 pytest tests passed (160 previous, 13 new); tested rule lifecycle, low charge, duplicate trigger, fresh state recheck, authorization, route obstruction, uncalibrated maps, backup rotation and recovery provider isolation.
- Native Tk launch center smoke passed under Xvfb; actual screenshot captured. Buttons present and close interaction checked. Recovery core separately tested; full desktop launch/configuration interactions and OS-specific launchers not verified.
- HTTP server /api/health returned 200. Chromium navigation blocked by ERR_BLOCKED_BY_ADMINISTRATOR; no web screenshots, E2E, visual/responsive or accessibility certification. New browser smoke cases included in CI, not executed remotely.
- No physical T30C tests, no publication to GitHub. No network API claims added.
## Residual requirements and limits
- Full visual drag/drop widget layout, arbitrary workflow graph, automated multi-step real-device mission execution, real-time MQTT/WebSocket telemetry, voice input without language models, system tray, OS autostart, verified/signed update channel, automatic dependency discovery, full design-system visual audit are not complete. The application has a deterministic advisor, not general conversational reasoning.
- Map/route geometry is not a physical safety guarantee. User must verify scale, model dimensions, map completeness and hardware capability. Actual Point & Go, SLAM and firmware map edits remain unsupported/unverified.
- Auto backups require the server running and use local disk space; no remote backup, no automatic replacement of a live database. Keep external copies; this is not a disaster recovery guarantee.
- Event history limited to last 100 in UI, read markers per browser/provider, not shared accounts. Rule execution minute can be missed while server is unavailable, or if network latency prevents a tick. No retries by design.
- No LLM/AI network calls. Browser, Tk, SQLite, Shapely and existing adapters are retained. No additional runtime dependencies introduced.
