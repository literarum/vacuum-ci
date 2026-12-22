# Evidence and technical references

Проверено 2026-11-28. Фактические контрактные запросы к Ecovacs/HA не выполнялись.

- https://github.com/ecovacs-ai/ecovacs-skills-deebot-control/blob/main/references/api.md — POST deviceList, fuzzy match nickName, CloudCtl Clean, Charge, GetWorkState, GetBatteryInfo, Speed, WaterInfo, WorkMode, GetAreaList. Вложенные результаты проверяются отдельно от HTTP-кода.
- https://open.ecovacs.com/ — официальная открытая платформа.
- https://github.com/ecovacs-ai/ecovacs-mcp — официальный MCP, не интегрирован.
- https://www.home-assistant.io/integrations/ecovacs/ — сущности, SVG-карты, облачная интеграция.
- https://developers.home-assistant.io/docs/api/rest/ — HA REST.
- https://contributors.home-assistant.io/core/entities/vacuum/ — vacuum capabilities.
- https://github.com/home-assistant/core/blob/dev/homeassistant/components/image/__init__.py — image proxy.
- https://github.com/DeebotUniverse/client.py/releases — профиль ulzked.
- https://github.com/DeebotUniverse/client.py/pulls — открытые предложения r0321c, не считать выпущенными.
- https://github.com/home-assistant/core/issues/193295 — ошибка карты T30C x9ugz3.
- https://github.com/DeebotUniverse/client.py/issues/1868 — ошибка комнат T30C Gen2 20011.
- https://github.com/ju1ced/ecovacs-map-data — геометрия, будущая интеграция.

Вывод: public gateway и HA дают два интерфейса, но карта/комнаты зависят от модели. Нельзя утверждать, что реальные команды и карты проверены без физического устройства.

## v0.3 map sources
- https://help.ecovacs.com/us/support/deebot-t30c/faq-detail?id=1892&product_id=1117 — T30C mapping guide.
- https://github.com/ju1ced/ecovacs-map-data — schema, `sensor.py` and `geometry.py` inspected; no hardware claim.
- https://github.com/ecovacs-ai/ecovacs-skills-deebot-control/blob/main/references/api.md — read APIs, work state.
