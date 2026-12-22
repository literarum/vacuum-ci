# Скиллы Claude Code для качественного UX/UI

Это подборка из исследования для версии 0.37. Здесь собраны скиллы, по правилам которых переработаны «Миссии», «Редактор карты», иконки и подсказки к недоступным элементам. Скилл — это папка с `SKILL.md`. Claude Code подхватывает её из `~/.claude/skills/` (для всех проектов) или из `.claude/skills/` (только для этого проекта).

## Самые полезные

| Скилл | Что даёт | Что взято в Vacuum |
|---|---|---|
| [anthropics/skills → frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design) | Официальный скилл Anthropic: продуманная эстетика без «шаблонного» вида, один акцент, иерархия через типографику и пространство | Спокойный стиль v0.36, без надписей капсом |
| [vercel-labs/agent-skills → web-design-guidelines](https://github.com/vercel-labs/agent-skills) | Проверка интерфейса по Web Interface Guidelines Vercel | `aria-label` у кнопок-иконок; видимый фокус; `tabular-nums` у цифр; у каждого состояния есть вид; сообщение об ошибке подсказывает следующий шаг; подтверждение опасных действий |
| [Dammyjay93/interface-design](https://github.com/Dammyjay93/interface-design) | Дисциплина продуктового интерфейса | Один фокус на экране; цвет 60/30/10; иерархия пространством, а не линиями; область нажатия 44 px; симметричные отступы; один способ показывать глубину |
| [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | Большая база стилей, палитр и проверок UX | Проверка контраста и состояний |
| [raintree-technology/apple-hig-skills](https://github.com/raintree-technology/apple-hig-skills) | Правила Apple Human Interface Guidelines | Единый набор линейных иконок; переключатель вместо флажка; прогресс по шагам |
| [ehmo/platform-design-skills](https://github.com/ehmo/platform-design-skills) | HIG, Material и правила веба в одном наборе | Сверка мобильной вёрстки |
| [dickwu/apple-design-skill](https://github.com/dickwu/apple-design-skill) | Визуальный язык Apple: глубина, материалы, движение | Сдержанное движение, `prefers-reduced-motion` |
| [Laith0003/ux-skill](https://github.com/Laith0003/ux-skill) | Аудит UX по эвристикам | Пункт «почему элемент недоступен» |

## Как установить

Пример для официального скилла Anthropic (git нужен один раз):

```bash
git clone https://github.com/anthropics/skills ~/claude-skills-src
mkdir -p ~/.claude/skills
cp -r ~/claude-skills-src/skills/frontend-design ~/.claude/skills/
```

Остальные ставятся так же: скопируйте папку со `SKILL.md` в `~/.claude/skills/`. Если у репозитория есть свой установщик или плагин, используйте его по README репозитория.

Каталоги, где удобно искать новые скиллы:

- [skills.sh](https://skills.sh/dammyjay93/interface-design/interface-design)
- [claudskills.com](https://claudskills.com/skills/apple-hig-expert/)

## Что из этого реализовано в 0.37

- **Миссии.**
  - Карточки задач вместо выпадающего списка.
  - План строится сам при каждом изменении.
  - Одна главная кнопка «Запустить».
  - Справа живой ход выполнения: шаги, кто их делает (автоматически или вы), журнал.
- **Подсказки к недоступным элементам.** Если навести мышь или нажать на недоступную кнопку, список или переключатель, появляется пузырёк: почему элемент недоступен и что сделать.
- **Иконки.**
  - Один набор, одна толщина линии 1,75, скруглённые концы.
  - Текстовые символы (◉ ☰ ↻ ⌂ ■ ↖ ↶) заменены иконками.
- **Боковое меню.** Без полосы прокрутки. На низких окнах ряды становятся плотнее, нижний блок складывается в одну строку.
