# Vacuum v0.6.0 — Mission Studio

## Scope and implementation
- 10 structured templates; constrained lexical draft suggestions (no LLM, no dispatch from text).
- Persistent guided stages, explicit confirmations, capability gating, stable command keys, blocking on uncertain response.
- Original plan revision pinned; separate snapshot and registration candidate. Automatic similarity transform delegates to v0.4 spatial core. Nearest boundaries give connection hints only; actual last robot connection point is unknown. Manual fallback selects separate saved same-floor plan.
- Scope selection after mapping: actual vendor room IDs, revision and source frame rechecked. No full-house fallback.
- Simulator executes 1–3 passes through existing workflow manager; actual adapters guide manual checks and issue single supported commands, no autonomous advancement. Real mode/clean count/edge/scrub semantics require hardware validation.
- Existing map capture refactored into lock-aware helper; stable snapshot ID prevents duplicate creation after a retry. No new dependency.
- Browser script added for draft/preview/save/cancel. Existing CI preserved.

## Verification (local)
- `python -m pytest -q --color=no`: 138 passed (123 previous + 15 new).
- New tests: no side effects from draft; 10 templates; scan/scrub restrictions; HA work mode; no whole-house fallback; map revision and IDs; 3 simulated passes with settings; pinned baseline and immutable proposal; uncalibrated registration refused; uncertainty/cancellation; auth and request guard; persistence after restart; battery threshold; new room and nearest-boundary hint; map revision drift; changed power setting.
- JS syntax and `git diff --check`: checked locally.
- HTTP server `/api/health`: 200.
- Browser smoke: Chromium `ERR_BLOCKED_BY_ADMINISTRATOR` at localhost. No screenshot or visual/E2E validation. Browser test added but not passed here.
- Physical T30C, real credentials, Docker and remote GitHub publication: not verified. No physical commands were sent.

## Failure audit
1. Text misinterprets negation/condition: never executes; editable draft.
2. Preview changes with capability status: persisted plan shown again before step confirmation.
3. Old map overwritten: separate IDs and pinned version.
4. Wrong floor: explicit same-floor check.
5. Missing calibrated scale/anchors: registration rejects, manual option.
6. Near boundary mistaken for door: status is geometric hint, not verified connection.
7. Source frame changes: refuse target dispatch.
8. Room scope unavailable: manual native selection; no whole-house fallback.
9. Mode not supported by HA: separate operator step; do not pass guessed mode.
10. Clean count may represent more than one physical pass: explicit user check.
11. Race with schedule: existing engine checks robot/drive/workflow state; guided mission does not reserve between operator steps.
12. Repeated requests: step check + deterministic command and workflow keys; crash recovery reads persisted journal, does not resend ambiguous command.
13. Settings changed during guided wait: simulator validates at workflow entry; real adapter needs operator check.
14. Physical job accepted but uncertain: blocked/no replay. Confirmation of physical result is operator responsibility.
15. Restart: persistent mission, existing workflows marked interrupted; no automatic restart.
16. Cancellation: cancels future steps only; actual current motion/cleaning needs Stop.
17. Security: existing auth and CSRF-like request guard protect new endpoints; no new raw vendor command interface.
18. Known limitations: registration only supports similarity transform and non-overlapping additions; no deformation, historical pose recovery, automatic furniture recognition, native detailed scan, forced edge path, direct scrub force, or robot-map writes.

## Evidence
- https://www.ecovacs.com/uk/shop/deebot-robotic-vacuum-cleaner/deebot-t30c-white — native quick mapping / edge cleaning are advertised; not proof of third-party command.
- https://www.ecovacs.com/ru/deebot-robotic-vacuum-cleaner/deebot-t30cwhite — TruEdge / TrueMapping manufacturer descriptions.
- https://www.home-assistant.io/integrations/ecovacs/ — integration entities and model dependency.
- https://www.home-assistant.io/changelogs/core-2026.11 — clean count for Ecovacs area cleaning change; this release does not claim to reproduce it for every model.
- Existing code: `vacuum/workflows.py`, `vacuum/mapstudio.py`, `vacuum/spatial.py`, `vacuum/providers.py`.
