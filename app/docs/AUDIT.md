# Vacuum v0.1 — three-pass audit / verification ledger

Scope: newly generated code only. No existing repository or app was supplied. This is a combined design review and verification ledger, not a claim that 30 pre-existing defects were reproduced. Status "guard" means prevention in design, "fixed" means code was revised during review, and "open" means remaining risk.

| # | Severity | Finding / failure mode | Treatment | Evidence |
|---:|---|---|---|---|
| 1 | High | Gateway fuzzy match can select wrong robot | guard: exact unique nickname and candidate check | test_fuzzy_collision |
| 2 | High | Outer success can mask nested failure | guard: unwrap nested code/ret/errno | test_gateway_nested |
| 3 | High | Transport timeout can leave physical result ambiguous | guard: uncertain, no retry loop | code review |
| 4 | High | Repeated request could start twice | guard: durable idempotency key | test_duplicate |
| 5 | High | Same key with different payload | guard: HTTP 409 | test_duplicate |
| 6 | High | Lost process during dispatch | guard: restart marks dispatch uncertain | test_restart_uncertain |
| 7 | High | Second Start while first has not appeared in state | fixed: 120s pending guard | code review; cross-restart reconciliation remains open |
| 8 | High | Start while robot already active | guard: status checks | test_conflict |
| 9 | High | Pause/resume in impossible states | guard: state checks | test_start_pause_resume_stop |
| 10 | High | Stale state used for physical command | fixed: fresh preflight for real providers, stale cutoff | test_offline + review |
| 11 | High | Station actions when robot not docked | guard: state restriction | test_dock |
| 12 | High | Incorrect room IDs | fixed: validate selection | test_bad_room |
| 13 | High | Old room IDs after map change | fixed: list fingerprint on official adapter; full geometry identity unverified | test_room_fingerprint |
| 14 | High | Real and simulated histories mixed | fixed: provider DB marker | test_db_isolation |
| 15 | High | Credentials leak to frontend | guard: server env only | source review |
| 16 | High | Unauthorized device commands | guard: token required for real adapter; session cookie | test_auth |
| 17 | High | Browser cross-origin writes | guard: custom request header, no CORS | test_csrf |
| 18 | High | DNS rebinding/foreign Host | guard: host allowlist | test_bad_host |
| 19 | High | Remote SVG active content | fixed: image proxy MIME filter and sandbox CSP | code review, runtime not verified |
| 20 | High | Schedule duplicate on restart/tick | guard: last_day persisted, deterministic key | test_schedule_once_and_skip |
| 21 | Medium | Missed schedule may fire unexpectedly later | guard: no catch-up outside UTC minute | code review |
| 22 | Medium | Start unexpectedly activates wet mode | fixed: official default dry; HA current mode disclosed | source review |
| 23 | Medium | HA ignores requested work mode | fixed: unsupported mode rejected | code review |
| 24 | Medium | Unsupported command exposed in UI | guard: capability and state gating + backend checks | test_conflict + static review |
| 25 | Medium | Invalid values or arbitrary command parameters | guard: typed action, strict ranges and allowlist | test_bad_setting / test_unexpected_arg |
| 26 | Medium | Map fetch failure falsely marked fresh | fixed: map_failed cache flag | code review |
| 27 | Medium | User-controlled names/notes injected as HTML | guard: DOM textContent, no innerHTML | test_html_contract |
| 28 | Medium | Broken form labels, duplicate IDs, dead navigation anchors | checked: HTML contract test | test_html_contract |
| 29 | Medium | History request error falsely indicates robot offline | fixed: separate state and secondary error paths | review |
| 30 | Medium | Stale room selection still interactive | fixed: disable controls for stale map | review |
| 31 | Medium | Missing battery value treated as zero | guard: show unknown; scheduler skips absent charge | tests / review |
| 32 | Medium | CSV formula injection through state string | guard: status allowlist, numeric normalized values | test_export + review |
| 33 | Medium | Unbounded telemetry/event growth | guard: retention row caps; commands/notes still unbounded | review |
| 34 | Medium | User expects full PWA/AI/physical map | explicit simulation and feature gaps in UI + README | review |
| 35 | High | Real firmware compatibility and station/map errors | OPEN: physical robot unavailable | sources + mock only |
| 36 | High | Browser runtime, responsive layout, actual UX | OPEN: Chromium navigation blocked by administrator | failed browser_check.py |
| 37 | High | Local deployment/remote publication | OPEN: Docker executable and authenticated GitHub connection unavailable | environment check |
| 38 | Medium | Full accessibility, screen reader, visual contrast | OPEN: static labels/focus CSS only; no visual or AT runtime | static review |
| 39 | High | Concurrent workers bypass local queue/sessions | OPEN: deploy one process only; durable distributed locking needed before scaling | architecture review |
| 40 | High | Session/credential and multiuser hardening | OPEN: no TLS termination built in, no RBAC/2FA, limited rate limiting | architecture review |
| 41 | Medium | Poll cadence may exceed vendor quota | OPEN: official limits unknown, 30s interval and adaptive strategy needed | roadmap |
| 42 | Medium | PWA install/offline | OPEN: manifest only; no offline control, icons or service worker | source review |

## Passes
1. Spec and source contracts: compared public API, HA integration, model-specific reports. Rejected direct root access and fictitious local provider. Chose single process + SQLite + static frontend instead of build toolchain. 
2. Implementation and failure-first: compile, targeted pytest, review command state, cache, auth, and map identities; revised code; rerun tests.
3. Runtime/product self-critic: local Uvicorn HTTP smoke, static HTML contracts, Node syntax. Chromium launched but its navigation to 127.0.0.1 was blocked. E2E and visual polish NOT VERIFIED. No independent reviewer available.

## Release status
Prototype, NOT production-ready. Critical physical/E2E/repo publication gates not met. Self-assessment of requested full product: 5/10 overall; server correctness on tested scope 7/10; completeness 4/10; security/reliability 5/10; maintainability 6/10; usability and visual polish not verified. These are subjective assessments, not independent scores. 

## v0.14.0 — трёхпроходный аудит UX и надёжности (02.12.2026)

48 исправленных дефектов с воспроизведением и проверкой — см. [RELEASE_0.14.md](RELEASE_0.14.md). Изменения статусов ранее открытых пунктов:

- #36 (Browser runtime, responsive layout): в этой среде Chromium работает; `tests/browser_check.py` пройден, сделан тур скриншотов desktop/mobile в светлой и тёмной темах. Статус: **проверено на симуляторе**; физический робот не участвовал.
- #38 (доступность): исправлены рамка фокуса заголовка, подписи полей, локализованные кнопки файлов; скринридеры по-прежнему **НЕ ПРОВЕРЕНЫ**.
- Новый: монотонные таймеры с нулевым значением могли пропускать первый опрос после загрузки ОС — **исправлено** (`-inf`), регрессионные тесты.
- Остаются открытыми: #35 (физическая совместимость), #37 (развёртывание на чистых ОС), #39, #40, #41, #42.

## v0.15.0 — полный аудит кода (02.12.2026)

55 исправлений — см. [RELEASE_0.15.md](RELEASE_0.15.md). Изменения статусов:

- #33 (неограниченный рост данных): журнал команд ограничен 20 000 записей; расписания, пресеты и записи обслуживания — лимитами. Статус: **исправлено**.
- Новый: фоновый цикл останавливался навсегда при любом неожиданном исключении — **исправлено**, регрессионный тест.
- #37 (развёртывание): `compose` без `.env`, HEALTHCHECK, `.dockerignore` — **исправлено в файлах**; сборка образа **НЕ ПРОВЕРЕНА** (нет демона Docker).
- #40 (усиление безопасности): `HA_URL` проверяется при старте сервера, словарь попыток входа ограничен. RBAC/2FA по-прежнему отсутствуют.

## v0.16.0 — третий прогон: код и UX/UI (02.12.2026)

50 исправлений кода и 52 — интерфейса, см. [RELEASE_0.16.md](RELEASE_0.16.md). Изменения статусов:

- Новый (безопасность): чтение карты держало замок команд — STOP мог ждать сетевой запрос карты. **Исправлено**, тест подтверждает регрессию на старом коде.
- Новый: горячие клавиши не работали в русской раскладке. **Исправлено**, E2E.
- #38 (доступность): клавиатурный выбор комнат, `role` SVG, скрытые от экранного диктора значки, размеры флажков и ссылок. Скринридеры **НЕ ПРОВЕРЕНЫ**.
- #33 (рост данных): ограничены журналы запусков, срабатываний, операций станции и миссий; добавлены индексы.

## v0.17.0 — дизайн и онбординг (03.12.2026)

См. [RELEASE_0.17.md](RELEASE_0.17.md). Изменения статусов:

- UX-01/UX-05 (дизайн-система, понятность): новая система стилей, главная вокруг карты, подзаголовки разделов; контраст AA во всех темах — **проверено зондом**.
- Онбординг (guided tours, подсказки): мастер, чек-лист, 15 туров — **проверено E2E** и прогоном всех 45 подсказок на компьютере и телефоне. Скринридеры **НЕ ПРОВЕРЕНЫ**.
- Сравнение с ECOVACS HOME основано на публичных описаниях и обзорах, не на собственном тестировании официального приложения.

## v0.18.0 — без выдуманных данных, элементы управления, сверка ТЗ

См. [RELEASE_0.18.md](RELEASE_0.18.md) и [TZ_VERIFICATION.md](TZ_VERIFICATION.md). Изменения статусов:

- UX-05: «без фиктивного показания робота» — выполнено. По умолчанию адаптер `none`, демо только по явному выбору. Проверено `test_no_mock_data.py` и `browser_none_check.py`.
- UX-05: собственные флажки, радиокнопки, списки, ползунки и полосы прокрутки со стрелками. Проверено визуально в Chromium в обеих темах; Firefox и Safari не запускались.
- SYS-04, ST-07, ST-08: частично → расширено. Добавлены сеансы, прогноз зарядки и статистика станции по наблюдениям; тесты в `test_insights.py`.
- Все 56 требований ТЗ — в матрице с доказательствами; ссылки на тесты проверяет `test_tz_matrix.py`.

## v0.19.0 — простой первый запуск, доработка функций ТЗ (03.12.2026)

См. [RELEASE_0.19.md](RELEASE_0.19.md). Изменения:

- UX-03, DEV-02: подключение прямо в приложении. Поиск робота, проверка до сохранения, применение без перезапуска, автоматический пароль, чек-лист первой уборки. Тесты: `test_setup.py`; браузер: `browser_setup_check.py` с учебным Home Assistant.
- DEV-05: пошаговая проверка связи с советом на первом сломанном шаге (`test_v019.py`, `browser_none_check.py`, `browser_v019_check.py`, ручной прогон по HTTP через учебный HA).
- ST-07, SYS-04, UX-07, SYS-01 — расширено, статус «частично» сохранён честно:
  - ST-07 — тихие часы;
  - SYS-04 — оценка окончания;
  - UX-07 — офлайн-оболочка;
  - SYS-01 — журнал входов.
- Самопроверка нашла и исправила 7 недочётов (список в отчёте). Проверял один агент, это не независимый аудит.

## v0.20.0 — 50 доработок (03.12.2026)

См. [RELEASE_0.20.md](RELEASE_0.20.md): таблица из 50 пунктов со статусами «Сделано / Частично / Невозможно здесь» и доказательствами. Изменения статусов ТЗ:

- DEV-05 — расширено:
  - время каждого шага;
  - один запрос списка устройств;
  - история связи;
  - автопроверка;
  - обезличенный отчёт.
- ST-07 — расширено: окна по дням, перенос, приглушение уведомлений, предупреждения у расписаний. Статус «частично» сохранён, физическая станция не проверялась.
- SYS-01 — расширено: блокировка, сеансы, доверенные прокси, хранилище паролей (опционально), отдельное хранение журнала входов.
- UX-05 — проверено axe-core на всех разделах: 0 замечаний. Экранные дикторы **не проверены**.
- Не проверено: физический робот, настоящее облако и HA, Firefox и WebKit локально (добавлены в CI), реальные системные хранилища паролей.
- Самопроверка нашла 7 недочётов, все исправлены (список в отчёте). Проверял один агент, это не независимый аудит.


## v0.21.0 — автоматический мастер подключения (03.12.2026)

Найдено и исправлено при работе над мастером:

1. Неверный ключ ECOVACS или токен HA в мастере возвращал 401. Фронтенд трактует 401 как конец сеанса и открывал окно входа. Теперь 422 (`tests/test_setup_scan.py::test_discover_tells_wrong_token_from_wrong_device_from_nothing`).
2. Неверный код сброса пароля возвращал 401. Человек видел «Сеанс закончился» вместо «Неверный код». Теперь 422 (`tests/test_v020.py`).
3. «Карта не выбрана» распознавалась, только когда это первое предупреждение. Теперь она отдельная подсказка в сценарии `connected` (`test_working_connection_without_map_is_connected_with_a_map_hint`).
4. Недоступное облако ECOVACS сопровождалось советом про адрес Home Assistant. Теперь это отдельное исправление `network` (`test_ecovacs_cloud_unreachable_points_at_the_internet_not_an_address`).
5. Заголовок «Восстановление связи» не появлялся, если поиск завершался после открытия окна. Проверяется в `browser_setup_check.py`.

## v0.22.0 — интуитивность интерфейса (03.12.2026)

Разбор скриншотов всех 15 разделов (компьютер и телефон) в демо-режиме. Основные проблемы и что сделано:

1. **15 пунктов меню,** из них 5 похожих про планирование. Сделано короткое меню по умолчанию для новых пользователей и подзаголовки с примерами.
2. **Технический жаргон** (ID, IANA, LLM, API, SQLite, CONFIGURE-VACUUM). Заменён обычными словами.
3. **«Пульт».** Около 30 постоянных кнопок «Применить», ручное движение первым. Теперь кнопки появляются по изменению, порядок изменён, дополнительные настройки свёрнуты.
4. **«Обзор».** Дубль запуска и «0 мин 0 с» до первой уборки. Исправлено.
5. **Телефон.** «Миссии» в нижней панели заменены на «Расписание», убрана пятая кнопка вверху.

## v0.36.1 — все страницы, ST-08, DEV-06 (04.12.2026)

- Все 15 разделов приведены к единому стилю. Аудит вёрстки на 4 ширинах: переполнения, перекрытия и обрезки — 0.
- ST-08: прогноз замены расходников по датчикам ресурса (оценка, минимум 3 дня наблюдений, сброс при замене).
- DEV-06: исходящие уведомления на адрес пользователя. Без записей входа, без перенаправлений, адрес хранится как секрет.
- Подробности: [RELEASE_0.36.1.md](RELEASE_0.36.1.md).

## v0.36.0 — команды T30C, результат команд, обновление, станция, организация интерфейса (04.12.2026)

Отзыв: 9 пунктов (см. [RELEASE_0.36.md](RELEASE_0.36.md)). Корень «ничего не происходит»: 20003 «rcp not support» на V1-командах профиля T20 для класса x9ugz3.

Сделано:
- V2-профиль для встроенного HA;
- проверка результата команды;
- пульт через `move` (экспериментально);
- заглушка карты с «Построить карту»;
- удалён свет за курсором;
- экран запуска в дизайне v5;
- обновление на месте из GitHub с откатом;
- автопривязка станции;
- переработаны «Док-станция», окно привязок, «Настройки» (вкладки) и «Пульт» (пульт первым).

Не проверено на живом роботе: команды V2 через HA, `move` на T30C.

## v0.35.0 — дизайн «Спокойное стекло» (04.12.2026)

Отзыв: объёмные кнопки, яркие цвета, мало плоскости, нет игры света на стекле, сырой текст.

Исправлено:
- палитра на нейтральной основе с одним акцентом;
- плоские панели контента;
- стекло с кантом и бликом за курсором — только на навигации;
- кнопки 32/44 px;
- оформлены чекбоксы, дни недели, выбор файла и таблица параметров;
- `text-wrap`, `hyphens`;
- учитываются reduced-transparency, contrast и motion.

Проверка:
- pytest 494;
- 9/9 браузерных сценариев;
- axe color-contrast: 0 в обеих темах;
- аудит вёрстки: 0 переполнений, наложений и обрезаний.

Подробности — в [RELEASE_0.35.md](RELEASE_0.35.md).

## v0.34.2 — вход в ECOVACS после изменения ECOVACS (04.12.2026)

- Отчёт: `sendEmailVerifyCode` → 0003 на каждой попытке (изменение ECOVACS ~26–28.11.2026, без исправления в HA/deebot-client).
- Исправление входа во встроенном HA (`vacuum/ecovacs_login2_patch.py`, `LocalHA.ecovacs_fix`): login2 / EMAIL_LOGIN_RISK_CHECK / loginByRiskVerify, всё-или-ничего, идемпотентно, перезапуск HA до выдачи ключа.
- Найдено при проверке: ключ доступа, выданный перед перезапуском HA, иногда терялся (401, «Extra data» в ответе) — исправлено порядком действий; после перезапуска Vacuum ждёт страницы настройки интеграций (404 → ожидание).
- Тесты: `tests/test_ecovacs_login2.py` (10); сквозная проверка с настоящим HA 2026.12.0 и имитацией ECOVACS.

## v0.34.1 — «Завершить работу и выйти» (04.12.2026)

- Запрос пользователя: кнопка, которая завершает сервер, закрывает панель и все процессы.
- Было: «Выключить Vacuum» только в настройках, системный `confirm()`, HA останавливался уже после ответа (страница не знала, чем кончилось), окно pywebview и значок в трее оставались открытыми, после замены `<body>` фоновые таймеры панели сыпали ошибками.
- Стало: кнопка в боковой панели и в настройках, своё окно подтверждения с повторным подтверждением при программе/ручном управлении (`force`), остановка LAN и HA до ответа, опрос `/api/health` до реальной остановки, итоговая страница поверх панели (без ошибок в консоли), `launch.watch_server` закрывает окно и значок, аварийный `os._exit` в `launch.serve` через 2 минуты после команды. С других устройств кнопки нет и запрос отклоняется.
- Тесты: `tests/test_quit.py` (5), `tests/browser_quit_check.py`, проверка отсутствия кнопки на телефоне в `browser_devices_check.py`.

## v0.34.0 — сброс пароля встроенного HA, доступ из домашней сети, прокрутка (04.12.2026)

Отчёт пользователя на 0.33.0 (Windows 11, Docker): `provider none`, `VACUUM_HA_PORT=8123` (в 0.32.1 было 8124), журнал событий пуст, в отчёте нет сведений о Home Assistant. Вход «ничего не делает», «У меня уже есть Home Assistant» ничего не находит, окно входа HA — «адрес недоступен».

Причина (по коду и признакам отчёта): папку Vacuum заменили свежей загрузкой — `.env` новый (порт выбран заново, `HA_LOCAL_PASSWORD` нет), а Home Assistant в томе Docker остался настроенным с пользователем `vacuum` и старым паролем. `token()` в этом случае отвечал «Этот Home Assistant уже настроен вручную. Войдите в него через «У меня уже есть Home Assistant»» — тупик: путь «свой HA» ищет HA в сети, а встроенный слушает только 127.0.0.1. Журнал HA в отчёт не попадал, поэтому по отчёту это не было видно.

Сделано:
- `LocalHA.reset_password()`: `python -m homeassistant --script auth -c <config> change_password vacuum <новый>` (Docker: `docker exec`, WSL: внутри дистрибутива, python: venv), затем перезапуск HA (работающий HA держит пользователей в памяти) и вход. Вызывается, когда пароля в `.env` нет или он не подходит. Нет пользователя `vacuum` → понятная ошибка, чужой HA не трогается. **Проверено на настоящем Home Assistant 2026.12.0**: удалён `.env` → новый пароль, перезапуск за 8 с, токен выдан; неверный сохранённый пароль — тоже.
- Отчёт `/api/system/report`: `home_assistant` — состояние, 60 записей журнала подключения, 120 строк журнала HA (замаскированы; журнал и лог — только на этом компьютере).
- Доступ с других устройств (`vacuum/lan.py`, `vacuum/qr.py`): по умолчанию выключен. Включение запускает второй uvicorn-слушатель на 0.0.0.0 (порт 8001, если свободен; запоминается) в том же процессе без второго lifespan. Запросы через него помечаются (`scope["vacuum_lan"]`) и всегда требуют сеанс — пароль Vacuum или 6-значный код с экрана компьютера (10 минут, 10 неверных попыток сжигают код, общая блокировка 10/15 мин по адресу). Host — только IP частной сети или имя компьютера (защита от DNS rebinding). Настройка, журнал, сброс пароля, «Выключить Vacuum», управление доступом — только с компьютера (`guard` отказывает и для помеченных запросов). Сеансы устройств — 30 дней, видны в «Где выполнен вход»; выключение доступа завершает их. Docker/обратный прокси со своими правилами (`VACUUM_ALLOWED_HOSTS`, `VACUUM_TOKEN`) не затронуты.
- QR-кодер без зависимостей (байтовый режим, уровень M, версии 1–10): матрицы совпадают с эталонным qrcodegen (Project Nayuki) во всех 352 сочетаниях текст/версия/маска; коды читаются zxing-cpp.
- Интерфейс: кнопка «На телефоне» (на ширине <1440 — значок), окно с переключателем, QR, адресом, кодом и таймером, инструкции для iPhone/iPad, Android, компьютера, «Не открывается?» (гостевая сеть, тип сети и брандмауэр Windows, VPN, сон, смена адреса); на телефоне — экран ввода кода (6 цифр отправляются сами), ссылка из QR (`#pair=`) входит без ввода и убирается из адресной строки.
- Прокрутка: внутри окон, боковой панели и полей — тонкая «плавающая» полоса без стрелок с отступом от скруглений (раньше квадратная полоса со стрелками вылезала за углы окна настройки и боковой панели); у страницы — стрелки-шевроны (Chromium берёт стиль полосы страницы у `body`). Окна: кнопка закрытия рядом с заголовком и на телефоне; «Помощь» — пункты по левому краю; шапка на телефоне — сетка 3×2; ввод пароля снова под подписью.

Проверено: pytest 479; 8 браузерных сценариев, новый `browser_devices_check.py` (включение на компьютере, телефон iPhone 13 через настоящий слушатель: код, неверный код, ссылка из QR, выключение, полоса прокрутки окна внутри углов); аудит вёрстки — 0 переполнений на 5 ширинах; все 11 окон на 1100×560 и на телефоне.

Не проверено: настоящая сеть Wi-Fi с телефоном (здесь нет второго устройства — слушатель проверен на этой машине); окно брандмауэра Windows; Docker-вариант сброса пароля на Windows (команды те же, что проверены на python-движке).

## v0.33.0 — ECOVACS 1013: Home Assistant 2026.12, код подтверждения, повторный вход (03.12.2026)

Отчёт пользователя на 0.32.1: Home Assistant в Docker запустился за 16 с (исправление 0.32 сработало). Новые ошибки:
1. `deebot_client.authentication … failure code 1013 (Please update to the latest version to continue.)` — облако ECOVACS отвергает вход приложения версии 1.6.3 (deebot-client в HA 2026.2.3). Известная проблема с июля 2026 ([HA #177893](https://github.com/home-assistant/core/issues/177893), [client.py #1705](https://github.com/DeebotUniverse/client.py/issues/1705)). HA 2026.12.0 (deebot-client 18.7.0, appVersion 3.14.0) переводит 1013 в `DeviceVerificationRequiredError`: ECOVACS шлёт код на e-mail, config flow показывает шаг `device_verification` (поле `verification_code`) и сохраняет `account_credentials`, чтобы перезапуск не требовал нового кода. Полный фикс части аккаунтов ([client.py #1920](https://github.com/DeebotUniverse/client.py/pull/1920)) на 03.12.2026 ещё черновик.
2. `ValueError: Vacuum 2026-12-03 23:05 already exists` — имя долгосрочного токена было с точностью до минуты; второй вход в ту же минуту падал.

Сделано:
- `HA_VERSION=2026.12.0`, Python 3.14 (требование HA ≥3.14.2). Метка `vacuum-ha-version` в venv: старая установка (python/WSL) переустанавливается; venv по `VACUUM_HA_VENV` вне `.vacuum-runtime` не трогается. Docker: в проверке контейнера ещё и образ; старый образ Vacuum удаляется после пересоздания (том с настройками остаётся).
- `FIRST_START` дополнен `ffmpeg`, `infrared`, `radio_frequency`, `hassio`: на настоящем HA 2026.12.0 без них при старте докачивались `ha-ffmpeg`, `rf-protocols`, `infrared-protocols`, `aiohasupervisor`; после — ни одной докачки.
- `add_ecovacs` проходит шаги по именам полей формы: `mode` → `cloud`, затем учётные данные; форма с `verification_code` → `NeedsCode`, flow запоминается на 30 мин. `POST /api/setup/local-ha/ecovacs/verify {code}`. Ошибки `invalid_verification_code`, `code_expired` (flow исчез, например после перезапуска HA).
- Токен: `_token()` переиспользует проверенный токен (свой или из `.env`), имя нового — с секундами и случайным суффиксом.
- Мастер: блок «Код из письма ECOVACS» (адрес замаскирован, «Прислать новый код»), подсказка в журнале.
- Тест `browser_check.py`: гонка «клик по summary → reload раньше события toggle» (редкое падение) — теперь ждёт запись в localStorage.

Проверено на настоящем Home Assistant 2026.12.0 (Python 3.14, здесь): установка компонентов, первый запуск за 2–8 с без докачек, onboarding, токен и его переиспользование, два токена подряд без конфликта имён, config flow «mode → account» до запроса в облако ECOVACS (отсюда облако недоступно → `cannot_connect`). Шаг с кодом проверен на имитации по исходникам `config_flow.py` 2026.12.0. pytest 467, 7 браузерных сценариев.

Не проверено: настоящий вход в ECOVACS с кодом (нужен аккаунт и доступ к облаку); образ Docker 2026.12.0 на Windows. По сообщениям в [client.py #1705](https://github.com/DeebotUniverse/client.py/issues/1705) у части аккаунтов вход остаётся 1013 и после подтверждения — это ограничение ECOVACS/библиотеки, не Vacuum.

## v0.32.1 — Docker: перезапуск и диагностика вместо 15 минут ожидания (03.12.2026)

Пользователь снова получил «Home Assistant не ответил за 15 минут» (вероятно, ещё на 0.31.0: 0.32.0 не попала в `main`).
- **Причина.** `_spawn` для уже **работающего** контейнера вызывал `docker start` — это no-op без новых строк журнала. `_wait_until_up` ждал строк «Now listening»/«initialized» в `docker logs --since` и ответа на порту; не получал ни того, ни другого (старый порт или сломанное хранилище) и ждал `START_SECONDS=900`.
- **Исправление.** Работающий, но не отвечающий контейнер перезапускается (`docker restart -t 30`). Через 45 с без ответа каждые 20 с `docker_probe`: `docker inspect` (State.Running/ExitCode) и проверка изнутри контейнера (`docker exec … python3 -c INSIDE_PROBE`, одна строка без переводов строк и двойных кавычек — для командной строки Windows). Остановился → ошибка сразу, с кодом и последними строками. Отвечает внутри, но не снаружи дважды подряд → новый порт и новый контейнер (до 2 раз), затем ошибка с советом перезапустить Docker Desktop. Подсказки журнала для обоих случаев.
- **Нестабильный тест** `test_demo_and_the_open_api_key_are_gone` (упоминался в 0.30): `save()` пишет в `os.environ`, и `VACUUM_HA_MANAGED=1` из одного теста заставлял приложение следующего запускать встроенный HA в фоне, а тот писал `VACUUM_HA_ENGINE` в чужой `.env`. В `conftest.py` окружение восстанавливается после каждого теста; 3 полных прогона подряд — зелёные.
- **Проверка.** pytest 461 (+5), 7 браузерных сценариев. Проверка изнутри контейнера проверена на настоящем HTTP-сервере (ответ 400 → 0, никого → 1). Docker Desktop на Windows — не проверен (нет Windows).

## v0.32.0 — рефакторинг, оптимизация, экран запуска (03.12.2026)

По просьбе пользователя (журнал с `FileExistsError: [Errno 17] File exists: '/config/.storage'`, «глубокий рефакторинг и оптимизация», «экран начальной загрузки и первого запуска — в общем дизайне»):
- **Docker на Windows.** `/config` был папкой Windows, смонтированной в контейнер; через файловый обмен Docker Desktop Home Assistant получал `FileExistsError` при каждой записи в `.storage` и ничего не сохранял. Теперь `/config` — том Docker `vacuum-home-assistant-config`, `configuration.yaml` копируется `docker cp`. Существующий контейнер проверяется (`docker container inspect`): если /config — папка или опубликован не тот порт (тогда HA не ответил бы никогда — вероятная причина прежнего «не ответил за 15 минут»), он пересоздаётся; полные данные входа (`onboarding`, `auth`, `auth_provider.homeassistant`) переносятся в новый том.
- **Прерванная установка.** Папка `venv` без `hass` удаляется перед `uv venv` (uv 0.8+ отказывался её переиспользовать). Удаляется только папка внутри `.vacuum-runtime`; в WSL — `/opt/vacuum-ha/venv`.
- **Экран запуска** (`launch.py`, `PAGE`) переделан под дизайн v4.4: стекло, приглушённые градиенты, шар-логотип, прогресс по трём этапам (`STAGES`), экран ошибки с журналом; axe — 0 нарушений в обеих темах.
- **Мастер подключения:** ширина 600 px, поля на всю ширину, пустой подвал скрыт, `.input-row` больше не шире экрана телефона.
- **Оптимизация.** gzip только для интерфейса (`ShellGZip`; API не сжимается из-за BREACH): 546 → 162 КБ. `Cache-Control: no-cache` + ETag для интерфейса (повторная загрузка — 304), `no-store` для API. SQLite: `synchronous=NORMAL` при WAL, индекс `events(kind,id)`.
- **Рефакторинг CSS.** Удалены правила, полностью перекрытые позже: две старые версии фона, волны `body::after`, шар и дуга главной карточки, отступ под шар. −3,8 КБ; попиксельное сравнение 36 снимков (9 разделов × 2 ширины × 2 темы) до/после: отличается только перенос строк в главной карточке (текст занял освободившееся место).
- **Python.** vulture: настоящего мёртвого кода почти нет (помечены маршруты FastAPI и валидаторы Pydantic); убрана одна неиспользуемая переменная.
- **Проверка.** pytest 457 (+8 новых), все 7 браузерных сценариев, аудит раскладки — 0 переполнений/наложений/обрезаний.
- **Не проверено:** Docker Desktop на настоящем Windows (здесь нет Windows) — перенос тома, `docker cp` с путём Windows.

## v0.31.1 — приглушённые цвета, без бликов (03.12.2026)

По просьбе пользователя («очень яркий синий… полосы-блики убрать»):
- **Палитра.** Слой `v4.4 Muted` в `style.css`: фон `#0a0920`, градиенты `#423c9c → #6236ad → #8f3496`, свечения и тени ослаблены; светлая тема — те же приглушённые оттенки.
- **Блики.** Убраны `body::after` (волны), `.next-panel::after` (дуга) и каустические полосы. Тонкая вертикальная светлая линия в главной карточке оказалась краем `.next-panel::before`: на него попадало правило преломляющего края `.panel::before`, и получался обрезанный прямоугольник. Теперь это обычный край по контуру карточки.
- **Проверка.** pytest 449, все 7 браузерных сценариев (включая axe-контраст), аудит раскладки: переполнений, наложений и обрезаний — 0.

## v0.31.0 — спокойный пульт и тщательное мытьё (03.12.2026)

По просьбе пользователя:
- **Дизайн.** Минималистичные кнопки, больше стекла с преломлением (слой `v4.3`).
- **Мытьё.** Профили качества мытья пола (`mopcare.py`, `/api/mop-care`) и дополнительная промывка мопов после влажной уборки.
- **Честно о границах.** Прижим и обороты мопов не управляются; сушку станции промывка не прерывает.
- Подробности: [RELEASE_0.31.md](RELEASE_0.31.md).

## v0.30.0 — вёрстка и журнал подключения (03.12.2026)

По просьбе пользователя: убрать перекосы и переносы, дать способ отследить ошибки подключения и установки.
- **Вёрстка.** Автоматический аудит: 15 разделов × 5 ширин. Выход за край 11 → 0, наложения 5 → 0, обрезанный текст 1 → 0, переносы 70 → 15 (оставшиеся уместны).
- **Найдено попутно.** Старые правила отступов у ряда раскрывающихся блоков (8 найдено скриптом, плюс «Что умеет подключение» — на скриншоте) убирали место под стрелку, и она наезжала на текст.
- **Журнал.** Новое окно «Журнал подключения» и `GET /api/setup/local-ha/journal`; секреты маскируются на сервере.
- Подробности: [RELEASE_0.30.md](RELEASE_0.30.md).

## v0.29.0 — дизайн «Liquid glass» (03.12.2026)

По просьбе пользователя: больше жидкого стекла и синего. Новый последний слой `style.css`: токены сине-пурпурной палитры, стекло с бликом и цветным краем, сфера-логотип, стеклянные кнопки. Попутно исправлен перенос «Стоп» в ряду управления и наложение декоративной сферы на текст карточки. axe — без serious/critical. Подробности: [RELEASE_0.29.md](RELEASE_0.29.md).

## v0.28.1 — «Home Assistant не ответил за 15 минут» (03.12.2026)

Сообщение пользователя после 0.28.0.
- Найдено на настоящем HA 2026.2.3: если при первом запуске не докачался интерфейс (`home-assistant-frontend`), HA переходит в режим восстановления на порту 8123. Vacuum ждал его на своём порту и через 15 минут сообщал ошибку.
- Исправлено:
  - пакеты первого запуска (`FIRST_START`) ставятся при установке, а уже существующие установки дополняются при следующем запуске;
  - журнал HA читается во время запуска (`start_signals`): занятый порт меняется сам, режим восстановления и ошибки установки показываются сразу;
  - в WSL HA слушает и внутренний адрес WSL (в NAT-режиме), а Vacuum переадресует на него 127.0.0.1, если Windows этого не делает.
- Подробности: [RELEASE_0.28.md](RELEASE_0.28.md#исправление-0281-home-assistant-не-ответил-за-15-минут).

## v0.28.0 — всё в фоне, прогресс-бар, дизайн Aurora glass (03.12.2026)

Причина: пользователь попросил, чтобы Docker запускался сам и в фоне, чтобы были видны загрузка и первый запуск HA и чтобы дизайн был как на присланном макете.

- `ha_local.py`: новый движок `wsl` (своя среда `VacuumHA` из Ubuntu base 24.04.5 с проверкой SHA-256, `uv` внутри, `hass` скрыто через `wsl.exe --exec`). Docker Desktop запускается без окна и выключается при выходе, если его запустил Vacuum. Порядок в Windows: запущенный Docker → WSL → Docker Desktop в фоне. Без обоих: `POST /api/setup/local-ha/enable-wsl` (одно окно UAC и перезагрузка).
- Прогресс: `phase`/`mark`/`progress_now`, разбор вывода `uv` и `docker pull`, поле `progress` в статусе.
- Найдено на настоящем HA 2026.2.3:
  - до первичной настройки `/auth/providers` отвечает 400 `onboarding_required`, а Vacuum считал HA мёртвым;
  - `lru-dict==1.3.0` без колёс для cp313 требовал компилятор;
  - в базовом образе нет tzdata.
  Всё исправлено и покрыто тестами.
- Интерфейс: общий `renderProgress`, новые токены и слой стилей, приветствие, тема по умолчанию тёмная.
- Тест-ловушка: проверка «Home Assistant готов» совпадала с подсказкой «Home Assistant готовит свои файлы». Проверка сделана строгой (только строка с отметкой «готово»).
- Подробности: [RELEASE_0.28.md](RELEASE_0.28.md).

## v0.27.0 — только вход аккаунтом ECOVACS (03.12.2026)

Причина: по просьбе пользователя убраны демо-режим и подключение по ключу Open API. От человека нужно минимум действий.

- Адаптер `Official` удалён. Старые `official` и `simulator` в `.env` дают понятное «больше не поддерживается», а не ошибку запуска.
- Мастер: «Вход → Проверка → Готово», вход открывается сам, после проверки сохраняет сам, пароль свёрнут, свой HA — ссылкой.
- Симулятор остался только для разработчиков (`VACUUM_DEV_SIMULATOR=1`).
- Исправлено попутно:
  - 502-ошибка мастера ещё упоминала «ключ»;
  - браузерные проверки могли бы скачивать настоящий Home Assistant, потому что мастер теперь сам готовит встроенный HA. `browser_run.py` для всех сценариев подставляет заглушку `hass`.
- Подробности: [RELEASE_0.27.md](RELEASE_0.27.md).

## v0.26.0 — один ярлык, фоновый запуск, встроенный Home Assistant (03.12.2026)

Причина: ключ ECOVACS Open API отклонялся. Основной путь теперь — аккаунт ECOVACS через Home Assistant, который Vacuum поднимает сам. Запуск — одним ярлыком «Запустить Vacuum».

- Код перенесён в `app/`, девять ярлыков START/CONFIGURE/DESKTOP заменены двумя (`.cmd` и `.command`).
- `launch.py --background`: отделённый рабочий процесс, страница прогресса, перенос старых данных, скрытие лишних файлов, журнал с ротацией.
- `vacuum/ha_local.py`: установка (uv или Docker), первичная настройка, токен, интеграция ECOVACS, наблюдение и перезапуск, остановка вместе с Vacuum, `/api/system/quit`.
- Мастер: способ «Аккаунт ECOVACS» по умолчанию, ремонт встроенного HA без вопросов про адрес и токен.
- Исправлено попутно:
  - 500 вместо понятной ошибки при сбое WebSocket HA;
  - порт 8000 был занят после перезапуска (TIME_WAIT);
  - после выбора другого способа встроенный HA продолжал запускаться;
  - «Не закрывайте это окно» писалось в журнал без окна;
  - тест порта зависел от TIME_WAIT.
- Не проверено: настоящий вход в ECOVACS, Docker, живые Windows и macOS (см. RELEASE_0.26.md).

## v0.25.0 — доделки v0.24 и мобильные версии (03.12.2026)

**Закрыты ограничения v0.24:**
- свёрнутые блоки запоминаются;
- на странице карты есть «Убрать весь дом»;
- график из одной точки заменён подсказкой.

**Просмотрены мобильные скриншоты всех 15 разделов.** Исправлено:
- длинный список ухода за станцией;
- пустые поля инспектора;
- жаргон «STOP» на «Пульте»;
- разная запись возраста данных.

Подробности — в [RELEASE_0.25.md](RELEASE_0.25.md).

## v0.24.0 — каждый раздел подсказывает следующий шаг (03.12.2026)

Третий проход по скриншотам всех 15 разделов. Описание 30 пунктов — в [RELEASE_0.24.md](RELEASE_0.24.md). Основное:
- **«Редактор карты» и «Миссии» перестроены в пошаговые формы.** Редкие инструменты свёрнуты. Цели экскурсии указывают на видимые элементы.
- **«Обзор»** показывает ближайшую уборку по расписанию.
- **«Настройки»** получили ярлыки перехода.
- **«Уход за станцией»** сортируется по срочности.
- **Пустые состояния** подсказывают следующий шаг.

Найденные на скриншотах дефекты, все исправлены:
- кнопка снимка дублировалась;
- ярлык вёл на скрытый блок;
- заголовки прилипали к кнопкам;
- возраст данных показывался как «1.3 с»;
- неактивные кнопки этапа при одном этапе;
- жаргон «пресеты» и «Симулятор».

## v0.23.0 — ещё 50 доработок понятности (03.12.2026)

Второй проход по скриншотам всех разделов. 50 пунктов с описанием — в [RELEASE_0.23.md](RELEASE_0.23.md). Основное:
- технические слова заменены обычными;
- необязательные поля и редкие блоки свёрнуты;
- кнопки «Применить» и «Сохранить интервал» появляются только после изменения;
- неработающие или неуместные элементы скрываются по состоянию робота.
