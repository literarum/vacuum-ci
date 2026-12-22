"""v0.50: less text, more intuition (Apple HIG Writing: be brief, say what matters; Onboarding:
fast and optional; progressive disclosure: details in a fold). Budgets for every visible paragraph,
the tour and the welcome, no outdated facts in the copy."""
import re
from html.parser import HTMLParser
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "vacuum" / "static"
HTML = (STATIC / "index.html").read_text()
JS = {p.name: p.read_text() for p in STATIC.glob("*.js")}


class Paragraphs(HTMLParser):
    """Text of every <p> in the app, with whether it sits inside a folded <details>."""
    def __init__(self):
        super().__init__(); self.stack = []; self.cur = None; self.out = []
    def handle_starttag(self, tag, attrs):
        if tag in ("p", "details"): self.stack.append(tag)
        if tag == "p": self.cur = ["details" in self.stack[:-1], []]
    def handle_endtag(self, tag):
        if tag in ("p", "details") and self.stack:
            if self.stack.pop() == "p" and self.cur:
                self.out.append((self.cur[0], " ".join("".join(self.cur[1]).split()))); self.cur = None
    def handle_data(self, data):
        if self.cur: self.cur[1].append(data)


def test_every_visible_paragraph_is_short():
    main = HTML[HTML.index("<main"):HTML.index("</main>")]
    p = Paragraphs(); p.feed(main)
    long = [t for folded, t in p.out if not folded and len(t.split()) > 14]
    assert not long, long                      # longer explanations live under «Подробнее»


def test_the_tour_says_one_thing_per_step():
    bodies = re.findall(r'body:"([^"]*)"', JS["onboarding.js"])
    assert len(bodies) >= 40 and max(len(b.split()) for b in bodies) <= 16


def test_welcome_is_three_steps_with_the_comparison_folded():
    assert re.findall(r'data-ob-step="([a-z]+)"', HTML) == ["welcome", "safety", "start"]
    assert '<details class="ob-compare"><summary>Чем отличается от ECOVACS HOME</summary>' in HTML
    assert "ob-connection" not in JS["onboarding.js"] and "на шаге 5" not in JS["onboarding.js"]


def test_no_outdated_facts():
    # The Open API key connection was removed in v0.27; the Pult tab is «Робот» since v0.48.
    # setup.js keeps one notice for people who still had the old key configured.
    every = HTML + "".join(v for k, v in JS.items() if k != "setup.js")
    for old in ("open.ecovacs", "Open API", "Мытьё и настройки»", "Сменить робота, ключ"):
        assert old not in every, old


def test_empty_states_are_one_line():
    # Apple HIG Writing: «Provide clear next steps on any blank screens» — one line, one next step.
    for name, text in (("app.js", '"Расписаний пока нет — добавьте первое выше."'), ("composer.js", '"Запусков пока нет."'),
                       ("workspace.js", '"Правил пока нет — создайте первое выше."'), ("missions.js", '"Миссий пока нет — выберите задачу выше."')):
        assert text in JS[name], name


def test_diagnostics_lead_with_one_verdict():
    tune = JS["tune.js"]
    assert '"Всё в порядке"' in tune and '$("systems-more").open=bad>0' in tune
    assert '<details id="systems-more" class="systems-more"><summary>Все системы</summary>' in HTML
