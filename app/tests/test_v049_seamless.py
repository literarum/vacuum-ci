"""v0.49: Apple-style seamless use, checked in the shipped interface (Human Interface Guidelines:
no alerts for common actions that «Стоп» undoes, the app's own alert with the action on the button
for the rest, settings take effect at once, the device's appearance by default, one way to each
place)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "vacuum" / "static"
JS = {p.name: p.read_text() for p in STATIC.glob("*.js")}
HTML = (STATIC / "index.html").read_text()


def test_no_browser_alerts_except_the_unsaved_plan_guard():
    left = [(n, l) for n, s in JS.items() for l in s.splitlines() if re.search(r"(?<![\w.])confirm\(", l)]
    assert len(left) == 1 and left[0][0] == "mapstudio.js" and left[0][1].startswith("function leave()"), left


def test_starting_and_cancelling_never_asks():
    # Robot starts are stopped with «Стоп» at any moment: no «Вы уверены?» before them.
    for name in ("explore.js", "coverage.js", "remote.js", "composer.js"):
        assert "ask(" not in JS[name], name
    here, repeat = JS["here.js"], JS["repeat.js"]
    assert here.count("ask(") == 1 and 'e.code!=="autopilot_busy"||!await ask(' in here     # only taking over another mission
    assert repeat.count("ask(") == 1 and 'e.code!=="autopilot_busy"||!await ask(' in repeat
    assert 'Запустить программу «' not in JS["advanced.js"]
    assert "Начать?" not in JS["app.js"] and "Пересканировать квартиру?" not in JS["missions.js"]


def test_the_apps_own_alert_names_the_action_and_cancel_is_the_default():
    assert '<dialog id="ask-dialog"' in HTML
    d = HTML[HTML.index('<dialog id="ask-dialog"'):]
    assert d.index('id="ask-no"') < d.index('id="ask-yes"') and ">Отмена<" in d
    app = JS["app.js"]
    assert "n.focus()" in app and 'y.className=harmful?"danger":"primary"' in app
    assert "Удалить «" in app and "Вернуть не получится" in app


def test_settings_take_effect_when_picked():
    app, st = JS["app.js"], JS["station.js"]
    assert 'for(const id of ["power","water","mode"])$(id).addEventListener("change",async()=>' in app
    assert 'if(input)input.addEventListener("change",go)' in st and '"Применить"' not in st


def test_one_way_to_each_place():
    # Theme lives in Settings → View and follows the device by default; «other devices» in
    # Settings → Connection; the phone has one menu button; no pinned copy of the menu.
    # v0.52: the theme always follows the device; the picker in Settings is gone too (Apple HIG: Dark Mode).
    assert 'id="theme"' not in HTML and 'id="devices-open"' not in HTML and 'name="theme-mode"' not in HTML
    assert 'dataset.theme=systemTheme.matches?"light":"dark"' in JS["app.js"]
    assert HTML.count("data-devices") == 1
    assert '<article class="panel workspace-panel" hidden>' in HTML
    assert "#menu-toggle{display:none!important}" in (STATIC / "style.css").read_text()
    assert '"map-refresh","station-refresh"' in JS["app.js"]


def test_overview_has_no_placeholder_cards_and_no_instruction_repeating_the_button():
    app, ex = JS["app.js"], JS["experience.js"]
    assert '$(id).closest(".stat").hidden=nothingYet&&!live' in app
    assert "Нажмите «Убрать весь дом» под картой или выберите комнаты" not in ex
