# Исследование: что люди хотят от приложения робота-пылесоса (05.12.2026)

Метод: каскадный поиск (около 30 запросов: англоязычные и русскоязычные источники, официальные справки, форумы производителей, форумы Home Assistant, сообщества незрячих пользователей, исследования, авиационные нормы по оповещениям). После каждого шага пробелы закрывались новыми запросами.

Каждое утверждение ниже опирается на источник. Где данных нет, так и написано: **НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА**.

Ограничения метода:
- Reddit закрыт для используемого поискового агента, поэтому его треды не прочитаны напрямую.
- Форумные мнения — это анекдоты, а не репрезентативные выборки.

## 1. Главные выводы (по силе доказательств)

| # | Вывод | Сила | Источники |
|---|---|---|---|
| 1 | Приложения перегружены. Обозреватели прямо просят большую кнопку «Просто убери» и спрятанные настройки | Сильная: несколько независимых обозревателей | [TechRadar: 7 upgrades 2026](https://www.techradar.com/home/robot-vacuums/7-robot-vacuum-upgrades-i-want-to-see-in-2026), [Gizmodo: Dreame X60](https://gizmodo.com/dreame-x60-max-ultra-complete-review-1700-worth-of-robot-vacuum-problems-2000727160), [Gizmodo: Aqua10](https://gizmodo.com/dreame-aqua10-ultra-roller-review-just-buy-a-mop-2000662970), [Хабр: Dreame L40s](https://habr.com/ru/companies/ru_mts/articles/995474/) |
| 2 | Уведомления «всё или ничего» раздражают. Люди хотят знать **только о проблемах** («застрял», «полон») и не получать «уборка завершена» ночью | Сильная: повторяется у Roborock, Wyze, iRobot | [Roborock forum](https://forum.roborock.com/discussion/comment/1450), [Wyze forum](https://forums.wyze.com/t/wyze-vacuum-more-control-over-the-types-of-notifications/198091), [ctrl.blog: Roomba](https://www.ctrl.blog/entry/roomba-notifications) |
| 3 | Самое важное оповещение — «застрял». Его часто пропускают или узнают, только открыв приложение | Средняя | [Wyze forum](https://forums.wyze.com/t/wyze-vacuum-app-notifications/154544) |
| 4 | Ecovacs HOME — самое глубокое по настройкам, но наименее интуитивное из трёх лидеров. Roborock — эталон полировки | Средняя: обзорные сайты, частично партнёрские | [TheSmartHomeHookup](https://www.thesmarthomehookup.com/mid-2025-ultimate-robot-vacuum-and-mop-comparison/), [HomeTechTested](https://www.hometechtested.com/blog/ecovacs-vs-roborock-vs-dreame-2026/) |
| 5 | Карты теряются или «склеиваются» после сбоев и обновлений. Причина у Ecovacs официально — неудачное перепозиционирование | Сильная: официальная справка | [ECOVACS: mapping issues](https://help.ecovacs.com/au/support/app-wifi-connection/deebot-mapping-common-issues), [4PDA тема Deebot](https://4pda.to/forum/index.php?showtopic=970247&st=5480) |
| 6 | Многие сбои связаны с облаком (таймауты, «не грузит карту», регион аккаунта). Люди просят **локальное управление** | Средняя | [4PDA](https://4pda.to/forum/index.php?showtopic=970247&st=5480), [Roborock forum: local](https://forum-us.roborock.com/discussion/10095/allow-the-roborock-app-to-still-work-while-locally-connected), [Valetudo: Why](https://valetudo.cloud/pages/general/why-valetudo/) |
| 7 | Пользователи хотят видеть, **что робот делает и где уже убрано**, — с исследования Roomba до наших дней | Средняя | [Lessons learned from robotic vacuum cleaners](https://valencia.unm.edu/library/handouts/robotarticle2.pdf), [отзывы iRobot Home](https://apps.apple.com/gb/app/irobot-home/id1012014442) |
| 8 | Карта и выбор комнат недоступны незрячим: VoiceOver не читает карту, кнопки без подписей | Средняя: AppleVis, 2021–2026 | [AppleVis: Roborock](https://applevis.com/forum/ios-ipados/accessibility-issues-roborock-s8-pro-voiceover-ios), [AppleVis: overview](https://applevis.com/forum/smart-home-tech-gadgets/robot-vacuum-apps-good-voiceover-accessibility-ios) |
| 9 | Хорошее приложение позволяет менять настройки **во время** уборки. Плохое показывает кнопки функций, которых у модели нет | Средняя | [CHOICE: 4 factors](https://sit-wp.choice.com.au/home-and-living/laundry-and-cleaning/vacuum-cleaners/articles/robot-vacuum-apps-the-4-factors-that-can-make-or-break-your-bot) |
| 10 | Пороги: робот застревает, крутится у порога. Распространённые решения — запретная зона или физическая накладка, а не настройка | Средняя | [TP-Link community](https://community.tp-link.com/en/home/forum/topic/862290), [ECOVACS blog](https://www.ecovacs.com/us/blog/robot-vacuums-for-going-over-thresholds) |

## 2. Что умеют лидеры (и что из этого есть в Vacuum)

| Функция | У кого | Vacuum |
|---|---|---|
| Автоматический «умный» режим | Dreame CleanGenius (его можно донастроить), Roborock SmartPlan ([TechRadar](https://www.techradar.com/home/robot-vacuums/dreame-aqua10-ultra-review), [Vacubots](https://www.vacubots.com/guides/roborock/roborock-cleaning-settings-suction-mopping-and-cleaning-passes/)) | Миссии с автопилотом, настраиваемые уровни мытья (0.39) |
| Сценарии по комнатам и мебели, очередь комнат | ECOVACS «Customized Scenario Cleaning». Порядок комнат приходится задавать каждый раз ([ECOVACS FAQ](https://ecovacs.zendesk.com/hc/en-us/articles/16206102772247-How-do-I-use-the-customized-scenario-cleaning-cleaning-sequence-functions)) | Комнаты в миссии сохраняются вместе с ней |
| Не беспокоить | ECOVACS: продолжение после зарядки не запускается в DND ([там же](https://ecovacs.zendesk.com/hc/en-us/articles/16206102772247-How-do-I-use-the-customized-scenario-cleaning-cleaning-sequence-functions)) | Тихие часы, отложенный запуск |
| Запретные зоны, зоны «без мытья», зоны уборки | iRobot, ECOVACS, Roborock ([iRobot Home](https://apps.apple.com/gb/app/irobot-home/id1012014442)) | Запретные зоны в плане; автопилот их соблюдает. В робота не записываются (не проверено на T30C) |
| Приоритет грязных комнат | iRobot Dirt Detective ([iRobot Home](https://apps.apple.com/gb/app/irobot-home/id1012014442)) | НЕТ ДАННЫХ о грязи с T30C через открытый протокол — нельзя честно повторить |
| Несколько этажей | Roborock — до 4 карт ([App Store](https://apps.apple.com/at/app/roborock/id1462875428?l=en)) | Версии плана есть; переключение этажей робота не проверено |
| Проход картографирования | Valetudo MappingPass ([capabilities](https://valetudo.cloud/pages/usage/capabilities-overview/)) | Обследование с минимальной тягой. Чистого «проезда без уборки» в открытом протоколе ECOVACS нет |
| Снимки карты и откат | Valetudo map snapshots (там же) | Версии плана и сравнение |
| Ограничение заряда до 85 % | Запрос на форуме Roborock ([forum](https://forum.roborock.com/discussion/5802/feature-request-limit-charging-of-battery-to-85-for-vacuum-cleaners)) | НЕТ ДАННЫХ, что T30C это позволяет |
| Поворот карты | Запрос на форуме Roborock ([forum](https://forum.roborock.com/discussion/3955/roborock-app-map-rotation-feature)) | Поворот вида плана на 90° (0.40) |
| Линия у порога «проезжай, но не убирай ±20 см» | Запрос на форуме Roborock ([forum](https://forum-us.roborock.com/discussion/2400/my-top-two/p1)) | Линия «Порог»: дочистка Vacuum не ближе 20 см (0.40); сам робот у порога убирает как обычно |

## 3. Принципы проектирования: «мощь авиалайнера, простота кнопки»

1. **«Тёмная кабина».** Это принцип авиационных систем оповещения (FAA AC 25.1322-1, EICAS): в норме панель «тёмная», показывается только отклонение. Уровни: warning (красный) > caution (жёлтый) > advisory. У каждого уровня свой цвет и звук, и он находится в основном поле зрения ([FAA AC 25.1322-1](https://www.faa.gov/documentLibrary/media/Advisory_Circular/AC_25.1322-1.pdf), [FAA HF guidance](https://hfcc.dot.gov/publications/docs/GeneralGuidance/zz_FAA_GeneralGuidanceDoc_Chapter_04_Section_01.html), [AOPA](https://www.aopa.org/news-and-media/all-news/1997/april/pilot/cockpit-warning-systems)).
   - **В Vacuum:** полоса оповещений видна только при неполадке. Уровни «опасно / внимание / решено».
2. **Постепенное раскрытие.** Основное показывается сразу, редкое — на втором и третьем уровне. Пошаговые сценарии подходят для задач с порядком действий ([NN/g](https://www.nngroup.com/articles/progressive-disclosure/)).
   - **В Vacuum:** карточка «Запустить» сверху, подробности миссии — ниже.
3. **Возможность реализуется целиком или не показывается.** Это принцип Valetudo ([core concepts](https://valetudo.cloud/pages/development/valetudo-core-concepts/)), он же критика CHOICE в адрес кнопок для несуществующих функций.
   - **В Vacuum:** настройка, которой нет у подключения, пропускается с причиной, а не изображается.
4. **Язык намерения, а не машины.** Этот вывод сделан на кейсе iRobot ([Lowin Designs](https://www.lowindesigns.com/portfolio/irobot-air-purifier-app)): «Робот приподнят», а не `HostHang`.
5. **Доступность.** Каждая кнопка подписана; состояние читается текстом, а не только цветом; выбор комнат — флажками со словами, а не только касанием карты. Именно этого не хватает Roborock и Dreame по AppleVis.

## 4. Что внедрено по итогам исследования (в этом же PR)

- **Таблица кодов ошибок сверена с первоисточником** ([ecovacs-deebot.js errorCodes.json](https://github.com/mrbungle64/ecovacs-deebot.js/blob/master/library/errorCodes.json)).
  - Исправлены ошибки из прежней версии по памяти: 312 — это «мешок для пыли полон», а не «не найдена станция»; кода 3000 в таблице нет.
  - Добавлены коды станции (301–319), мопов (121, 125–129), D-ToF (209) и событий (1007, 1027, 1052, 1068, 1088).
  - Отчёты 1021 «уборка завершена», 1024 и 1071 больше не считаются неполадками.
  - Протокольная документация предупреждает, что коды могут отличаться по моделям ([sucks protocol](https://github.com/wpietri/sucks/blob/master/protocol.md)). На T30C коды не проверены.
- **У каждой неполадки свой уровень:**
  - «опасно» — робот не может продолжать без человека;
  - «внимание» — может, но требует ухода.
- **Уведомления «Только о проблемах»** (Настройки → Уведомления в другие сервисы):
  - сообщения приходят, когда робот застрял, при ошибке, без связи, при сбое миссии, станции или команды;
  - сообщения «проблема ушла» тоже приходят;
  - сообщений «уборка закончена» нет.

## 5. Кандидаты на следующие версии

**Обновление v0.40:** пункты 1, 2, 4, 5, 6 реализованы, пункт 3 — частично: линия «Порог» соблюдается автопилотом Vacuum, в самого робота не записывается. Подробно: `RELEASE_0.40.md`.

1. **Режим «Просто убрать»** — одна большая кнопка на «Обзоре» с последней удачной программой ([TechRadar](https://www.techradar.com/home/robot-vacuums/7-robot-vacuum-upgrades-i-want-to-see-in-2026)).
2. **Поворот плана** в редакторе карты.
3. **Линия порога:** проезжать, но не останавливаться и не убирать вплотную. Запретные полосы у порога — как временная замена.
4. **Тихие часы для уведомлений** «внимание» (а «опасно» — всегда).
5. **Проверка карты на целостность** после обновления прошивки: сравнение с сохранённой версией и предупреждение «комнаты изменились».
6. **Звуковой сигнал для «опасно»** в открытой вкладке. По авиационному принципу «два канала восприятия» это делать можно, но звук нужно включать явно.

## 6. Где данных нет

- Количественные опросы «какими функциями пользуются чаще всего»: **НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА**. В открытых источниках найдены только наблюдения отдельных авторов ([robovacguide](https://robovacguide.com/robot-vacuum-no-go-zones-guide/)).
- Контролируемые юзабилити-тесты карт пылесосов (успешность задач, SUS): **НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА**. Найдены только описательные статьи ([ResearchGate](https://www.researchgate.net/publication/391833078_Implementation_of_a_User-Centric_Mobile_Application_for_Real-Time_Control_and_Monitoring_of_Floor_Cleaning_Robots)) и наградные описания ([UX Design Awards: Roborock](https://ux-design-awards.com/winners/2025-2-roborock-app)).
- Поддержка T30C в deebot-client (комнаты, вода, станция): **НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА** по самой модели. Для новых моделей поддержка неполная ([HA community: T50](https://community.home-assistant.io/t/support-for-ecovacs-deebot-t50-omni/869842?page=2)).
- Закрыты ли уязвимости DEF CON 32 на T30C: **НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА**. Известно, что исправления выходили по моделям во второй половине 2024 года ([TechCrunch](https://techcrunch.com/2024/08/22/ecovacs-says-it-will-fix-bugs-that-can-be-abused-to-spy-on-robot-owners)).
- Прямые треды Reddit: **не прочитаны** (недоступны для поискового агента).
