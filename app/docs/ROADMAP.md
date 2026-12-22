# Roadmap and acceptance gates

## H1 — физический адаптер
- Obtain exact class, firmware, nickname, region. Read-only discovery and battery.
- Test one command at a time on a supervised, empty floor. Record request outcome and observed physical effect. Verify start/pause/resume/stop/dock separately.
- Test room IDs, active map identity, settings and station. No blind retries. Document real capability matrix per revision.
- Add HA associated entity discovery by device registry, then explicit station actions with verified states.

## H2 — расширение
- Add direct DeebotUniverse adapter with pinned dependencies and V1/V2 profile contract tests.
- v0.3: local Map Studio, calibrated geometry, editing, snapshots/versioning, HA geometry sensor and image capture, local comparison. Remaining: source registration/alignment, native map fragment/trace adapters, firmware-specific physical remap and editing with verified rollback, source room binding for cleaning, obstacle/furniture telemetry. Hardware tests before enabling mutation.
- v0.2: durable sequential workflows with simulator job identity, restart interruption, local timezone schedules and weekday filters implemented. Remaining: verified real job identity, conditional workflows, integration triggers, notification channels, RBAC, backups, migrations.
- Add real cleaning sessions, aggregates with provenance, coverage estimates, consumables and external metering.
- AI tool calls with strict schemas and consent. No arbitrary raw commands. Plugin isolation.
- E2E desktop/tablet/mobile, keyboard, contrast, offline, network latency and browser errors. Build service worker/install assets only after secure caching design.

## H3 — масштаб и локальная работа
- Single process and SQLite are sufficient for one household prototype; migration seam is provider boundary + durable command store.
- At 30s polling, one device has 2880 poll cycles/day; official state poll has discovery + two commands = 8640 requests/day minimum before actions. Actual rate limits unknown. Prefer events or adaptive polling after measuring. Current 30s delay after work means fewer cycles with nonzero request latency.
- For many robots: per-device queue, durable scheduling, event store, connection budgets and external database; benchmark before distribution.
- Local eco-sunshine/Bumper branch only after verified hardware compatibility, recovery path and isolated test. No undocumented direct-device API assumed.

Release gate: device-specific physical verification, E2E in actual browser, deployment test, review unresolved security risks. Do not label v0.3 a complete production build.
