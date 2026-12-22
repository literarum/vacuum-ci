# v0.2.0 — implementation and verification

## Scope
Incremental revision of commit ac02062, not a rewrite. New Cleaning Composer, persistent run tracking, simulator corrections and calendar scheduling. No changes to actual Ecovacs command payloads. No connection to physical device or cloud account.

## Findings and fixes (three passes)
1. Presets were single commands → persisted multi-step plans with room lists, modes, bounded passes.
2. No job correlation → wait for matching simulator job identity and completion marker.
3. Early transition on acknowledgement → require actual simulated completion before advancing.
4. Parallel scenarios → partial unique DB index plus engine lock.
5. Manual commands conflicting with workflow → reject conflicting actions; stop/dock cancel future steps.
6. Ambiguous cancellation → distinct cancel-future-steps vs physical stop.
7. Restart could replay work → mark active plans interrupted on startup.
8. Double launch → client key and payload identity check at backend.
9. Unknown rooms → validate before launch, show inaccessible selections in editor.
10. Low battery between steps → recheck before each dispatch.
11. Unexpected job replacement → fail closed.
12. Hanging step → bounded timeout, no automatic retry.
13. Real adapters lack trustworthy job correlation → simulator-only gate.
14. Simulator returning on low battery could remain stuck → initialize return timer.
15. Idle/paused time incorrectly accrued after commands → read before changing simulated state.
16. UTC-only schedule → explicit IANA zone, weekday filtering.
17. Duplicate local hour → persist local date, execute at most once that day.
18. Nonexistent DST minute → do not catch up.
19. Old schedule compatibility → separate options table, defaults UTC daily.
20. Schedule could compete with active workflow → skip with event.
21. No schedule disable → persistent toggle.
22. Battery check before remote state refresh → recheck before dispatch.
23. Workflow run DOM churn → only replace if changed, restore focus when possible.
24. Wrong form button disabled → select actual submit.
25. Missing plan preview → display stage details before launch.

## Verification
Prior 28 regression tests retained, 12 new workflow tests, 5 new schedule tests.
Actual test counts and commands are recorded in final release response. Test results use simulator and mocked HTTP contracts.
Chromium launched but navigation to local HTTP server failed with `ERR_BLOCKED_BY_ADMINISTRATOR`; HTTP `/api/health` returned 200. Browser test extended to composer create/launch/cancel, NOT executed successfully. Visual/mobile result not verified. Docker and physical robot not tested.
GitHub connector exposed no callable action; no configured git remote, no gh CLI or environment token. No remote publication performed.

## Residual risk
A single process and one physical device per deployment remain assumptions. Multi-worker execution unsupported. Existing real adapters are not hardware-verified. Schedule timing is best effort while the server runs; slow or unavailable providers can miss minutes. The simulator is not a physical model. Cancellation does not stop the current step. No end-to-end proof of the frontend. Do not use with an unsupervised physical device until acceptance testing.
