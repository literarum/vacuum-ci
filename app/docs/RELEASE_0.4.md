# Vacuum 0.4.0 — Map Studio Pro

## Scope and validation

Based on commit 405b036 (v0.3.0). Five requested modules implemented as local spatial tools; physical targeted scanning and writing robot navigation maps remain unavailable/unverified. This release does not make new robot control calls.

### Acceptance checks

| Requirement | Result |
|---|---|
| CAD edge snapping, orthogonalization, wall and door geometry | Tested API and numerical outcomes |
| 3D projected floor, walls, furniture, height/volume, camera | JavaScript and static contract checked; browser runtime not verified |
| Register shifted/rotated/scaled room maps, show residual, safely add rooms | Numerical API tests; UI runtime not verified |
| Compare external point samples and occupancy frontiers | API tests; no hardware source |
| Model cleaning coverage and accessibility | Tests for overlap, missing trace, gaps, doorway connectivity, heatmap |
| Furniture catalog and dimensions/clearance | API tests; browser interactions not verified |
| Regression and no side effects | Automated tests including no robot command side effects |

### Three passes

1. Specification/data representation: existing schema preserved via optional properties; immutable saved versions; no new dependencies; explicit local plan vs device map boundary.
2. Evidence/tests: run `python -m pytest -q`, `node --check vacuum/static/mapstudio.js`, `node --check vacuum/static/app.js`, `git diff --check`. New tests: `tests/test_spatial.py`. Previous 69 tests retained.
3. Adversarial/runtime: fail on missing scale, ambiguous/collinear anchors, excessive residual, contradictory scan scale, invalid doors/clearance, unknown trace syntax and oversized traces. Separate coverage estimates and source labels. Actual localhost HTTP GET returned 200; Playwright Chromium blocked navigation (`ERR_BLOCKED_BY_ADMINISTRATOR`) before UI could execute. Browser scenarios extended, not passed. Real HA/T30C, Docker and remote deployment not tested.

### Important residual risks

- Registration relies on corresponding names or user anchors, not raw scan matching/ICP; similar rooms or incorrect anchors can align incorrectly even with low RMS. Inspect preview.
- Point cloud nearest-neighbor difference is not semantic wall or furniture recognition. Occupancy frontier analysis is 4-connected on externally supplied cells, not motion planning.
- The 3D view is an orthographic SVG mesh with approximate painter ordering; no real depth buffer, live sensor heights, or verified rendering.
- Existing wall and door lines are separate objects: edit door positions if walls move. Door analysis removes only openings collinear with explicit walls.
- Free area and admissible center area assume a circular robot and declared obstacles. Furniture legs, cables, door motion, thresholds, carpet and dynamic objects are not captured. Coverage is a geometric sweep estimate, not cleanliness.
- Trace from HA is in unverified raw coordinates. Source-frame ID is not proof of coordinate alignment or job identity. User confirmation required. Missing or long gaps are not connected. Density can double-count lines on tile boundaries.
- Heatmap/point cloud/frontier analysis results are transient; geometry and dimensions persist in versioned plans. Raw traces and occupancy grids are not automatically archived.
- Limit: 300 plan features, 256 vertices each, 5000 vertices for 3D, 4000 trace points, 100 segments, 5000 points per cloud, 160x160 occupancy grid. No large-map performance benchmarks.
- Physical T30C compatibility, browser visual fidelity, deployment and GitHub write access remain unverified.

## Source verified this release

- Ecovacs Map Data README: https://github.com/ju1ced/ecovacs-map-data
- Published sensor schema: https://raw.githubusercontent.com/ju1ced/ecovacs-map-data/main/custom_components/ecovacs_map_data/sensor.py
- Compact trace grammar and discontinuities: https://raw.githubusercontent.com/ju1ced/ecovacs-map-data/main/custom_components/ecovacs_map_data/geometry.py

No code copied from upstream: a limited independent parser implemented for the published format.

## API

`/api/map-studio/spatial/` provides `catalog` (GET), `cad`, `align`, `analyze`, `cloud-compare`, `frontiers` (POST). Existing authentication and request guard apply. The endpoints are CPU-local and do not dispatch provider commands.
