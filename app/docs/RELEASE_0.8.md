# Vacuum v0.8.0 — Experience Update

## Implemented
- Grouped sidebar, vector icons, mobile/tablet bottom navigation, quick links, active route indication, keyboard skip link.
- Contextual primary action, reasons for blocked commands, visible connection recovery help, demo introduction and setup guide.
- Native optional Tk wizard: provider-specific fields, masked secrets, format validation, Save / Save and launch, CLI fallback. It never sends commands. Existing databases remain intact. A running server is never killed automatically.
- System/light/dark theme; persisted welcome preference; accessible dialog labels, visible focus, reduced-motion support.
- Map room select-all/clear, focus mode with explicit exit, map help. Existing editor and spatial algorithms retained.
- GET timeout and initial-auth recovery, no automatic mutation retry, distinct server/robot connection messages.
- State age and pending-start signal; cached and fresh maps are stale when robot state is offline/old.
- Application SVG icon and manifest metadata (standalone installation support depends on browser; no offline operation implied).

## Verification
- `python -m pytest -q --color=no`: 160 passed, including 9 added tests.
- `node --check` on all frontend JS, `python -m compileall`, `git diff --check`.
- Real HTTP simulator responded 200.
- Native GUI smoke: `xvfb-run -a python tests/native_wizard_check.py`, PASS, with test settings and explicit Save and launch selection. It verifies the return intent and persistence, not full automatic server launch. Screenshot obtained and inspected.
- Browser Playwright on local HTTP: FAIL to enter page due to `ERR_BLOCKED_BY_ADMINISTRATOR`, not an application E2E verdict. Added test journeys for welcome, selection, focus and mobile navigation; these remain unexecuted.
- No physical T30C, external cloud or Windows/macOS clean-install test. Tk rendering verified only on virtual Linux display.
- No remote GitHub write access available. Local history retained.

## Remaining risks
- Browser UI, responsive layout, contrast/accessibility compliance and actual usability have not received full rendered E2E/user audit.
- Tk appearance differs by OS; on systems lacking Tk the CLI fallback is intentional.
- Device configuration validation is syntactic, not authentication against provider. User must verify connection after startup.
- Application is browser-based, not a signed native desktop application. Local launchers are preserved.
- Local map editing does not alter robot firmware; physical capability limitations from previous releases remain.
- No new schema migration. Preserve .env and SQLite files when updating.
