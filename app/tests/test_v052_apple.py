"""v0.52: the interface measured against Apple's Human Interface Guidelines.

Static contracts for what the browser check (browser_v052_check.py) measures on screen:
the theme follows the device (HIG Dark Mode), switches only in list rows (HIG Toggles), one
prominent button per view (HIG Buttons), 44 pt touch targets and 11 pt text (HIG Accessibility,
Typography), a tap on the current tab returns to the top (HIG Tab bars), a chart says its message
(HIG Charts), the sidebar keeps «Завершить работу и выйти» in view (HIG Sidebars)."""
import re
from pathlib import Path

from vacuum import __version__

STATIC = Path(__file__).resolve().parent.parent / "vacuum" / "static"
HTML = (STATIC / "index.html").read_text()
CSS = (STATIC / "style.css").read_text()
JS = {p.name: p.read_text() for p in STATIC.glob("*.js")}


def section(name):
    i = HTML.index(f'<section id="{name}"'); return HTML[i:HTML.index("</section>", i)]


def test_version_and_cache():
    # Bumped by later releases; v0.52 needs at least 0.52 and cache v44.
    assert tuple(map(int, __version__.split("."))) >= (0, 52, 0)
    assert int(JS["sw.js"].split('const CACHE="vacuum-shell-v')[1].split('"')[0]) >= 44


def test_theme_follows_the_device_only():
    assert 'name="theme-mode"' not in HTML and 'id="theme2"' not in HTML
    assert 'dataset.theme=systemTheme.matches?"light":"dark"' in JS["app.js"]
    assert 'stored("vacuum-theme")' not in JS["app.js"]
    # the browser chrome matches both appearances
    assert 'name="theme-color" content="#f4f4f6" media="(prefers-color-scheme: light)"' in HTML
    assert 'name="theme-color" content="#0e0f13" media="(prefers-color-scheme: dark)"' in HTML
    # TZ UX-05 still holds: large text and reduced motion stay as options, the system setting counts too
    assert 'id="workspace-large"' in HTML and 'id="workspace-motion"' in HTML and "Уменьшение движения" in HTML
    assert "@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;animation:none!important" in CSS
    assert 'data-jump="view-group" aria-current="true">Основные</button>' in HTML


def test_switches_only_in_list_rows():
    # «Автопилот» sits in a panel head: a toggle button, the same check box underneath
    assert '<label class="mx-auto toggle-button"><input id="mission-auto" type="checkbox" disabled><span>Автопилот</span></label>' in HTML
    assert "role=\"switch\"" not in section("missions")
    for sid in ("drive-keyboard", "drive-gamepad"):
        assert re.search(r'<label class="set-row" for="%s">.*?<input id="%s" type="checkbox" class="switch">' % (sid, sid), HTML)
    assert ".toggle-button>input{position:absolute;inset:0" in CSS


def test_one_prominent_button_per_view():
    for bid in ("next-action", "explore-start", "ms-rescan", "cp-build", "lidar-read"):
        tag = re.search(r'<button id="%s"[^>]*>' % bid, HTML).group(0)
        assert "primary" not in tag, tag
    assert '<button class="primary">Сохранить текущий выбор' not in HTML
    assert '<button type="submit" class="primary">Сохранить программу' not in section("automation")
    # the main action of each of those views stays prominent
    for bid in ("ov-clean", "clean-rooms", "ms-save", "check-run", "rule-save", "intent-confirm"):
        assert re.search(r'<button[^>]*id="%s"[^>]*class="primary' % bid, HTML) or re.search(r'<button[^>]*class="primary"[^>]*id="%s"' % bid, HTML), bid


def test_touch_targets_and_text_size_rules():
    v52 = CSS[CSS.index("v0.52 Apple pass"):]
    assert "@media(pointer:coarse){" in v52
    for needle in (".quickbar .qb-locate{min-width:44px", "details>summary{--pt:12px!important",
                   "label.room-check,#remote-rooms .room-check,label.here-check", "input[type=range]{height:44px}",
                   ".room-chip,.settings-tabs button,.note-quick button,.ctl-tabs button{min-height:44px!important}",
                   "grid-template-columns:repeat(4,minmax(0,1fr))!important", "small{font-size:max(11px,.85em)}",
                   "#control .remote-pad .pad-btn kbd{font-size:11px}"):
        assert needle in v52, needle
    # map labels are drawn in map units: a minimum of 11 px on screen whatever the scale
    assert "const MIN_LABEL=11" in JS["experience.js"] and "getScreenCTM" in JS["experience.js"]


def test_current_tab_returns_to_top():
    js = JS["experience.js"]
    assert 'a[href^="#"]' in js and "id!==page" in js and "window.scrollTo({top:0" in js
    assert 'prefers-reduced-motion: reduce' in js


def test_sidebar_scrolls_and_phone_menu_is_a_list():
    assert "#sidebar>nav{flex:1 1 auto;min-height:0;overflow-y:auto" in CSS
    assert "#sidebar>nav.more-below" in CSS and 'classList.toggle("more-below"' in JS["experience.js"]
    assert "#sidebar.open{position:fixed;inset:0;width:auto" in CSS
    assert "#sidebar.open .nav-group{grid-template-columns:1fr" in CSS
    # v0.54: closing the program is a rare action — it lives in «Настройки», not next to the pages
    assert 'id="side-quit"' not in HTML and 'id="vacuum-quit"' in HTML


def test_chart_states_its_message():
    js = JS["history.js"]
    assert 'el("p",summary,"chart-summary")' in js and '"aria-label":"График заряда. "+summary+' in js


def test_custom_controls_have_a_press_state():
    assert "label.room-check:active,#schedule-days>label:active" in CSS and "button:active:not(:disabled)" in CSS
    assert ".toggle-button:active:not(:has(input:disabled))" in CSS
