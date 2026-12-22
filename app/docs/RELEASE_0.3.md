# Vacuum v0.3.0 — Map Studio

Base: 0068c51 (v0.2.0). Local editor and immutable snapshots, no robot-write commands.
Target requested by user: https://github.com/literarum/Vacuum. Anonymous web fetch returned 404. No authenticated repository connector exposed; no fetch/push performed. Remote target not verified. Preserve remote history before merging.

## Evidence and design decisions

- Official T30C mapping procedure: https://help.ecovacs.com/us/support/deebot-t30c/faq-detail?id=1892&product_id=1117 — physical Quick Mapping is initiated in ECOVACS HOME; not evidence of a supported third-party map-write command.
- Official API: https://github.com/ecovacs-ai/ecovacs-skills-deebot-control/blob/main/references/api.md — room listing and map IDs; documented work-state `mapping` is not itself proof of a command to start it.
- https://github.com/ju1ced/ecovacs-map-data — optional HA sensor, schema 1/2. Examined `custom_components/ecovacs_map_data/sensor.py` and `geometry.py`: room IDs, raw coordinate pairs, active map ID; no claimed metric conversion for these pairs. Implemented independent adapter for this schema. Mock verified only; not validated on real T30C.
- https://github.com/DeebotUniverse/client.py/releases — model-specific V2 profiles. A compatible client is insufficient to prove write-back or physical rescanning.
- Shapely handles validation, split/union, STRtree candidate overlap checks; Pillow reencodes raster images, defusedxml parses SVG bounds. No SVG scripts injected into HTML. Provider SVG served as isolated image with CSP sandbox, not arbitrary uploaded SVG.
- Local authoring and robot control are separate. Local plan IDs never substitute for native device room IDs. Unknown physical scale is null; no fabricated dimensions.

## Three review passes

1. Specification/geometry: source snapshot separate; exact room area/perimeter; polygons, lines, room add/split/merge; furniture/obstacles; independent layers; revisions; export; compare and additive import. Firmware map-write, real rescan, automatic map alignment, doors as routing graph, 3D and detection of physical furniture remain unimplemented.
2. Evidence/functional: 69 pytest tests (45 previous + 24 new); mock HA sensor and image response; SQLite persistence and conflicts; malformed geometries, gaps, holes, overlapping rooms, image size, access guards; calibration; immutable versions. Python and JS syntax checks; Git diff check. No real HA instance or physical robot.
3. Adversarial/runtime: local Uvicorn HTTP health returned 200; Playwright Chromium blocked localhost navigation with ERR_BLOCKED_BY_ADMINISTRATOR. Added browser scenario to CI; not executed successfully here. Visual/mobile E2E not verified. No independent reviewer.

## Audit findings and mitigation

| # | Finding / risk | Mitigation |
|---|---|---|
|1|Read-only legacy map|Independent editor|
|2|No multi-floor plans|Persistent named plans and floors|
|3|No arbitrary room geometry|Polygons|
|4|No precise rectangle|Numeric dimensions and meter option|
|5|No coordinate editing|Vertex inspector and pointer drag|
|6|No furniture/obstacles|Typed objects, categories and notes|
|7|No wall/door geometry|Line features|
|8|No layering|Separate room/object/image/dimension toggles|
|9|No calibration|Two-point ruler or explicit scale|
|10|Invented scale risk|Null scale on snapshots|
|11|Wrong area for concave polygon|Shapely polygon area|
|12|Wrong lengths|Euclidean edge distances|
|13|Overlap double-counting|Room overlap validation|
|14|Self-crossing/zero-area contour|Server validation|
|15|No room split|Validated two-piece cut|
|16|No room merge|Contiguous union; reject holes/disjoint parts|
|17|No saved versions|Atomic SQLite revision+snapshot|
|18|Lost edits between tabs|Optimistic revision 409|
|19|No rollback|Restore as new revision|
|20|No undo/redo|Browser history|
|21|Overwriting existing map on rescan|Separate snapshot; read-only refresh|
|22|Unstable source identifiers|Stable IDs scoped to source frame|
|23|Unsafe cross-frame merge|Same source frame + user confirmation + overlap validation|
|24|No visual comparison|Overlay of previous contours where source frames match|
|25|Fake geometry from official list|Reject capture, manual plan only|
|26|HA geometry missing|Explicit image-only capture|
|27|Image privacy and active content|Authentication, bounded uploads, raster reencoding, sandbox response|
|28|Image export misunderstood|JSON explicitly geometry-only|
|29|Map access after provider disconnect|Stored plans independent of robot connection|
|30|Geometry API request amplification|Debounced metric refresh, bounding-box spatial tree|
|31|Unverified UI|Browser scenario included; no E2E success claim|
|32|Unverified firmware editing|Not implemented; no API call to robot mutation|

## Remaining risks

- Source frame equality is not proof of spatial alignment; user must visually verify. Firmware can reuse IDs and move origin/rotation. No automatic registration; local additions do not update firmware.
- Calibration is one isotropic scale; perspective distortion or inaccurate scans make measurements inaccurate. Area excludes neither furniture nor obstacles.
- Large number of versions and references may grow SQLite; backup and quotas not fully implemented. JSON export does not include reference assets.
- SVG provider images use browser image isolation and sandbox CSP; no independent security audit. SQLite not encrypted at rest.
- Browser layout, touch, keyboard and rendering unverified due to environment policy. Real hardware compatibility and Docker deployment unverified.
- Score: backend/geometry 7/10 (mock & unit coverage), full map-product functionality 5/10 (no hardware remap/edit), reliability/security 6/10, usability/visual NOT VERIFIED, overall 5/10. No claim of production readiness.

## Publication

Bundle contains local history. If remote has existing commits, inspect `git fetch` and merge normally; never force push or overwrite remote history. If remote empty, clone the bundle, set origin URL, and push main with authorized Git credentials.
