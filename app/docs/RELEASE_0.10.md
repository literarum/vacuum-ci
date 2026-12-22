# Vacuum 0.10.0 — Route Planner & Automation Editor

Scope: incremental development of v0.9.0, without LLM or external AI. Existing data formats, providers and one-click launchers are retained. No new dependencies.

## Changes
- Shared free-space geometry for coverage, route validation and automatic route planning, avoiding conversion to JSON polygons just to check a route.
- New POST `/api/map-studio/spatial/route-plan`: two distinct points in a calibrated local plan; A* visibility graph of the clearance polygon. Direct segment fast path. Obstacles, walls, openings, furniture and no-go zones use the existing conservative model. Same-component check, 350-vertex/200-output-point limits, final per-edge validation. No physical dispatch.
- Map Studio: "Построить обход" button, display length and points, route invalidation after plan/diameter changes; stale asynchronous results discarded.
- Automation: PUT `/api/automation/rules/{id}` with revision digest; saving an edit disables the rule, retains the last execution day and ledger. Duplicate endpoint creates a disabled copy. Preview returns seven future possible wall-clock slots, skipping nonexistent DST times and presenting the first occurrence of a repeated hour. Preview is not a guarantee of runtime execution.
- UI editing, cancellation and duplication, read-only calendar preview. Prior rules are compatible with the same DB schema.

## Verification
Baseline 173 tests passed after spatial refactor. New targeted tests: 11 passed; full regression 184 passed (14.14 s in this environment). Node syntax checks, Python compilation, git diff check passed. Local uvicorn /api/health returned HTTP 200. Browser test failed before page load with ERR_BLOCKED_BY_ADMINISTRATOR; new browser assertions are included, but not executed successfully. Python environment emitted unrelated spreadsheet-runtime warmup warnings; tests and compile completed with exit code 0.
- Route cases: direct, detour checked against separate preview, disconnected spaces, obstacle goal, clearance-sensitive gap, invalid input.
- Rules: edit/disable, preserved execution history, stale revision rejection, disabled duplication, DST spring/fall, read-only preview.
- No real robot or remote GitHub write access; no physical path execution; visual and responsive quality not verified in this release. The existing path model is polygonal and not a certified collision-avoidance system. Complex maps may exceed search budget. Native tray, auto-updates, automatic device discovery and fully general graph editor remain open. 
