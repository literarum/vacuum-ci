"""v0.53: visual polish — the elements that looked unfinished on screenshots are fixed in code.

Static checks; the rendered result is measured by tests/browser_v053_check.py.
"""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "vacuum" / "static"
CSS = (STATIC / "style.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def js(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_version_and_cache():
    from vacuum import __version__
    assert __version__ == "0.53.0"
    assert 'id="voice-install" hidden' in HTML
    sw = js("sw.js")
    assert 'const CACHE="vacuum-shell-v52"' in sw
    for asset in ("depth.js", "metering.js", "intent.js", "webhook.js"):
        assert f'"/static/{asset}"' in sw
        assert f'src="/static/{asset}"' in HTML


def test_overview_tiles_share_one_row_before_first_clean():
    assert "@container (min-width:561px){.status-strip:has(>.stat[hidden])>.stat{grid-column:span 1}}" in CSS
    # Solid accent icon square instead of a pale wash.
    assert ".status-strip .stat::before{background:var(--accent-fill)}" in CSS


def test_map_rooms_are_tinted_and_markers_are_filled():
    app = js("app.js")
    assert 'class:"room-shape tint-"+(rooms.indexOf(r)%6)' in app
    assert 'class:"map-robot-halo"' in app and 'class:"map-robot"' in app
    assert ".room-shape[class*=tint-]{fill:color-mix(in srgb,var(--rt) 15%,transparent)" in CSS
    assert ".map-robot{fill:var(--accent-fill);stroke:#fff;stroke-width:3}" in CSS
    # The room list on the map page is one grouped list with the room's swatch.
    assert '"room-check tint-"+(rooms.indexOf(r)%6)' in app
    assert "#rooms>.room-check+.room-check{border-top:1px solid var(--line)}" in CSS


def test_pult_minimap_hugs_the_rooms():
    remote = js("remote.js")
    assert "const pts=m.rooms.flatMap(r=>r.polygon||[]),pad=16;" in remote
    assert 'class:"drive-room room-shape tint-"+(i%6)' in remote


def test_station_is_drawn_not_sketched():
    assert '<svg class="station-art"' in HTML
    for part in ("st-body", "st-tank st-clean", "st-level st-dirty", "st-bay", "st-ramp", "st-robot"):
        assert part in HTML
    assert 'stroke="var(--muted)"' not in HTML.split('<svg class="station-art"')[1].split("</svg>")[0]


def test_values_start_with_a_capital_and_no_raw_plus_glyph():
    station = js("station.js")
    assert '"Ещё не было"' in station and '"Всё в срок"' in station and '"ещё не было"' not in station.split("station-facts")[1].split(";")[0]
    assert '"+ Примечание"' not in station
    assert '"Установлены"' in js("sensing.js")
    assert '"Обслуживание ещё не отмечали"' in js("chassis.js")
    # Tile notes are capitalised in one place for both diagnostics and maintenance.
    for name in ("sensing.js", "chassis.js"):
        assert "note[0].toUpperCase()+note.slice(1)" in js(name)


def test_consumables_are_quiet_cards():
    hist = js("history.js")
    assert '"consumable-figure"' in hist and '"consumable-state"' in hist
    assert ".consumable,.consumable.replace,.consumable.soon{border:1px solid var(--line)" in CSS
    assert ".consumable meter::-webkit-meter-optimum-value{background:var(--ok)" in CSS


def test_empty_diagnostic_canvases_collapse():
    sensing = js("sensing.js")
    assert 'lc.closest("figure").classList.toggle("is-empty",!r)' in sensing
    assert 'wc.closest("figure").classList.toggle("is-empty",!wifi?.samples)' in sensing
    assert ".explore-figure.is-empty{display:none}" in CSS


def test_schedule_days_without_fieldset_box_and_solid_selection():
    assert "fieldset.schedule-days{border:0;padding:0" in CSS
    assert ":root #schedule-days>label:has(input:checked)" in CSS


def test_disabled_buttons_are_neutral():
    assert "button.primary:disabled,.panel button.primary:disabled" in CSS
    assert "#control .remote-pad .pad-btn:disabled{opacity:1;color:var(--faint);background:var(--surface2)}" in CSS


def test_sidebar_rows_do_not_stretch_and_phone_header_is_text_buttons():
    assert "#sidebar>nav{align-content:start}" in CSS
    assert ".top-actions{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between" in CSS
