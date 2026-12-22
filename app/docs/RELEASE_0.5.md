# Vacuum v0.5.0 — Remote Control Center

## Scope and acceptance
Continue v0.4.0 without discarding Map Studio or previous Git history. Provide a unified manual console, bounded simulated driving, documented real-device commands, explicit HA entity mappings, and focused refactoring. Do not send undocumented motor commands, disable protective mechanisms, reset maps, or deploy to a live robot. Physical steering of T30C remains an unmet requirement.

## Implementation
- `vacuum/commands.py`: reusable typed command schema and validation; original `vacuum.app.Command` import remains compatible.
- `vacuum/drive.py`: exclusive simulator lease, 100–400 ms bounded pulses, rate limit 10/s, monotonic sequence number, 2 s expiry, explicit release and synthetic pose. Eight directions; speed is a simulation percentage. No raw-device motor traffic.
- `vacuum/controls.py`: 25 semantic controls with typed HA domain/metadata validation and simulator descriptors. Administrator-provided HA mapping must point to the intended robot. No arbitrary browser-supplied service/entity IDs.
- `vacuum/static/remote.js`: pointer/keyboard/generic standard gamepad controls, local arm/release, focus and visibility cleanup, room and geometry/image preview, basic commands, extended controls and telemetry.
- Official gateway: `Charge/stopGo`, `AutoEmpty/start` (requires observed docked state). No assumed physical emergency stop.
- HA: feature-gated `clean_spot`; `clean_area` only with explicit room-to-area mapping and pinned source frame AND geometry revision. Mode is not silently passed to HA room service; it uses the configured current device mode.
- Optional station state sensor and 25 extended controls via `button.press`, `number.set_value`, `select.select_option`, `switch.turn_on/off`. Button `unknown` until first press is valid; `unavailable` is not.
- Existing SQLite schemas preserved. No external database migration or dependency added.

## Focused three-pass audit
| Finding | Severity | Change / verification |
|---|---|---|
| No real T30C wheel command verified | High/open | Reject real drive sessions; evidence in vendor and third-party docs |
| Unbounded movement on lost client | High | Bounded pulse and expiry tested using deterministic clock |
| Late/replayed request | High | Sequence + expired/invalid lease rejection |
| Two clients controlling simultaneously | High | Exclusive lease test |
| Stop leaves a pending driving lease | High | General Stop invalidates it; old pulse rejected |
| Manual motion and scheduled task conflict | High | Schedule skipped, tested |
| Manual motion and composer conflict | High | Launch blocked, tested |
| Low battery or busy dock | High | Simulator arm rejected, tested |
| Direction arbitrary payload | High | Strict literal schema, tests |
| Oversized speed/duration / bool coercion | High | Strict numeric bounds, tests |
| New session started after UI release while arm in flight | Medium | Generation guard; late lease released (static review, E2E open) |
| Stuck key, pointer capture loss, tab blur | Medium | Cleanup handlers (static review, E2E open) |
| Held gamepad re-arms after focus loss | Medium | Explicit LB-release barrier (static review, physical gamepad open) |
| Keyboard arrows scroll versus drive ambiguity | Medium | Explicit keyboard opt-in |
| Browser choosing arbitrary HA service | High | Semantic catalog and configured exact entity/domain; contract test |
| Invalid select/number/switch values | High | Fresh server metadata and strict range/step/type checks |
| Button unavailable before first press falsely | Medium | Distinguish unknown from unavailable per HA docs |
| Duplicate HA mapping | High | Reject at configuration parsing |
| HA request ambiguity after transport error | High | Existing uncertain status, no automatic repeat; pre-dispatch control rejection separately marked |
| Room IDs confused with HA areas | High | Explicit mapping with `cleaning_area_id`; mock service contract |
| Geometry changes inside same map | High | Pinned revision and source frame; test changes geometry then map ID |
| Unsupported work mode passed to HA area action | Medium | Reject in backend, omit from UI when unsupported |
| Unknown station state | Medium/open | Optional sensor; docked required; absent station sensor leaves its activity unknown |
| Misleading physical STOP | High/open | Label programmatic STOP; hardware physical test absent |
| Duplicate HA vacuum state read | Medium | Reuse fresh state for feature flags (mock counts one GET instead of two) |
| History endpoint polled each 3 s | Medium | 15 s cadence for periodic polling, immediate explicit refresh/navigation |
| Capability list reconstructed every refresh | Low | Fingerprint unchanged data |
| History table rebuilt even unchanged | Low | Fingerprint latest rows/counts |
| Two transactions for pruning | Low | Indexed threshold delete in one transaction |
| Large room arrays passed via spread | Low | Iterative bounds calculation for remote map |
| Mixed sim setting values | Medium | Work mode and water synchronized with existing state; test |
| Real hardware and browser UI validation | High/open | Not completed; no readiness claim |

## Checks actually executed
- `python -m pytest -q --color=no`: **123 passed**, 91 previous + 32 additional test cases (including parameterized).
- Python `compileall`, `node --check` for all 3 scripts, `git diff --check`: passed.
- Local Uvicorn `/api/health`: HTTP 200.
- Browser: Chromium/Playwright navigation failed with `net::ERR_BLOCKED_BY_ADMINISTRATOR`; no browser screenshots or E2E success. Added remote journey to CI, not run on GitHub.
- All HA/Ecovacs tests use MockTransport or simulated provider. No physical T30C, no hardware gamepad, no production latency or memory profile.
- Dependency warmup hook in this environment prints an unrelated spreadsheet runtime diagnostic on Python startup; Python test and compile exit status is successful.

## Optimization bounds
At steady 3-second frontend state polling on history-related views, the new 15-second history gate reduces scheduled history reads from about 20 to 4 per minute, ignoring navigation and manual refresh; this is derived from intervals, not production timing. HA mock test observes one state GET across read + capability evaluation instead of duplicate reads; 2-second in-process cache only for capability flags. No latency, CPU or memory improvement magnitude is claimed. Primary-key threshold pruning avoids collecting all old IDs; data retention remains the latest 30,000 telemetry / 10,000 events. Frontend still uses periodic REST, not real-time hardware WebSocket.

## Primary sources
- https://github.com/ecovacs-ai/ecovacs-skills-deebot-control/blob/main/references/api.md — `Clean`, `Charge`, `AutoEmpty`, `GetWorkState` including `moving` (state only).
- https://github.com/mrbungle64/ecovacs-deebot.js/ — movement highly model specific, not a universal API.
- https://www.home-assistant.io/integrations/ecovacs/ — model-dependent button/number/select/switch entities.
- https://contributors.home-assistant.io/core/entities/button/ — unknown state until first press.
- https://www.home-assistant.io/actions/vacuum.clean_area/ — HA area IDs in `cleaning_area_id`.
- https://github.com/home-assistant/core/blob/dev/homeassistant/components/vacuum/const.py — feature masks.
- https://github.com/home-assistant/core/blob/dev/homeassistant/components/ecovacs/vacuum.py — feature gated Ecovacs area support.

## Remaining risks
Physical T30C steering protocol and hardware watchdog unknown. Browser visual/runtime, gamepad, Docker deployment, cloud integration, and GitHub CI not verified. HA configuration is trusted admin input; semantic association with the actual robot is manually verified. Station state sensor may be absent; the selected adapter may not confirm actual docking. Map geometry can change externally between validation and HA execution. More fine-grained command cancellation/priority, physical emergency stop, speed telemetry, independent brush/mop motor controls, live camera and native direct-device adapter are not implemented. No force-push. Score for the requested complete physical remote product remains below 8/10 because critical real driving and E2E are unavailable.
