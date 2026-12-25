"""v0.20 items 33–50 on the server side: event codes and history filter, consumables from HA
lifespan sensors, restore from the browser, autostart toggle, version in state, PWA icons."""
import json, sqlite3
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from vacuum import __version__
from vacuum.app import create_app
from vacuum.consumables import from_states, level
from vacuum.eventcodes import code
from vacuum.providers import Simulator

H={"X-Vacuum-Client":"1"}
STATIC=Path(__file__).resolve().parent.parent/"vacuum/static"

@pytest.fixture
def env(tmp_path,monkeypatch):
    for k in ("VACUUM_PROVIDER","VACUUM_TOKEN","VACUUM_DB","VACUUM_SETUP","VACUUM_TRUSTED_PROXIES"): monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    return tmp_path

def test_event_codes_are_stable_and_never_guess():
    assert code("schedule",{"name":"x","result":"Пропущено: тихие часы"})=="schedule.skipped.quiet_hours"
    assert code("schedule",'{"result":"Отложено: тихие часы, запуск после их окончания"}')=="schedule.deferred.quiet_hours"
    assert code("schedule",{"result":"ok"})=="schedule.started"
    assert code("login",{"result":"Адрес заблокирован на 15 минут"})=="login.locked"
    assert code("connection",{"status":"offline"})=="connection.offline"
    assert code("command",{"action":"start","status":"uncertain"})=="command.uncertain"
    assert code("command",{"status":"<script>"})=="command.other"
    assert code("mystery",{"result":"что-то"})=="mystery.other" and code("schedule","not json")=="schedule.other"

def test_history_filters_by_kind_and_reports_counts(env):
    with TestClient(create_app(Simulator(),str(env/"h.db"),token="",background=False)) as c:
        db=c.app.state.engine.db
        c.portal.call(lambda:[db.event("login",{"result":"Вход выполнен"}) for _ in range(3)])
        c.portal.call(lambda:db.event("schedule",{"name":"Утро","result":"Пропущено: тихие часы"}))
        d=c.get("/api/history?kind=login").json()
        assert d["kind"]=="login" and len(d["events"])==3 and all(e["code"]=="login.ok" for e in d["events"])
        assert d["kinds"]["login"]==3 and d["kinds"]["schedule"]==1
        assert c.get("/api/history").json()["events"][0]["code"]=="schedule.skipped.quiet_hours"
        assert c.get("/api/history?kind=1;drop").status_code==422

def test_consumables_from_lifespan_sensors_of_this_robot_only():
    states=[{"entity_id":"sensor.deebot_t30c_main_brush_lifespan","state":"64","attributes":{"unit_of_measurement":"%"}},
            {"entity_id":"sensor.deebot_t30c_lifespan_side_brush","state":"9","attributes":{"unit_of_measurement":"%"}},
            {"entity_id":"sensor.deebot_t30c_filter_lifespan","state":"30","attributes":{"unit_of_measurement":"h"}},
            {"entity_id":"sensor.other_robot_main_brush_lifespan","state":"1","attributes":{"unit_of_measurement":"%"}},
            {"entity_id":"sensor.deebot_t30c_mop_lifespan","state":"unavailable","attributes":{"unit_of_measurement":"%"}},
            {"entity_id":"sensor.deebot_t30c_battery","state":"80","attributes":{"unit_of_measurement":"%"}}]
    items={i["key"]:i for i in from_states(states,"vacuum.deebot_t30c")}
    assert set(items)=={"main_brush","side_brush","filter"}
    assert items["main_brush"]["percent"]==64 and items["side_brush"]["percent"]==9 and items["filter"]["remaining"]==30
    assert level(items["side_brush"])=="replace" and level(items["main_brush"])=="ok" and level(items["filter"]) is None

def test_consumables_endpoint_is_honest_per_connection(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        d=c.get("/api/maintenance/consumables").json(); assert not d["available"] and not d["items"]
    with TestClient(create_app(Simulator(),str(env/"s.db"),token="",background=False)) as c:
        d=c.get("/api/maintenance/consumables").json(); assert d["source"]=="simulator" and "симулятор" in d["reason"]

def test_restore_switches_to_a_checked_copy_and_keeps_the_old_database(env):
    db_path=env/"live.sqlite3"
    with TestClient(create_app(Simulator(),str(db_path),token="",background=False)) as c:
        assert c.post("/api/schedules",headers=H,json={"name":"Утро","at":"09:00"}).status_code==200
        backup=c.get("/api/system/backup").content
        assert c.post("/api/system/restore",headers={**H,"Content-Type":"application/octet-stream"},content=b"not a database"*100).status_code==422
        r=c.post("/api/system/restore",headers={**H,"Content-Type":"application/octet-stream"},content=backup)
        assert r.status_code==200, r.text
        d=r.json(); new=env/"recovered"/d["database"]
        assert new.exists() and d["previous"]=="live.sqlite3" and d["remembered"]
        s=c.get("/api/schedules").json()
        assert s and not s[0]["enabled"]                                    # automation switched off in the copy
        assert "VACUUM_DB" in (env/".env").read_text()
    with sqlite3.connect(db_path) as old: assert old.execute("SELECT enabled FROM schedules").fetchone()[0]==1   # untouched

def test_restore_and_autostart_only_from_this_computer(env):
    with TestClient(create_app(Simulator(),str(env/"r.db"),token="",background=False),client=("203.0.113.9",5000)) as c:
        assert c.post("/api/system/restore",headers=H,content=b"x").status_code==403
        assert c.get("/api/system/autostart").status_code==403

def test_autostart_toggle_writes_own_entry(env,monkeypatch):
    import vacuum.localops as lo, sys
    monkeypatch.setattr(lo,"_startup_supported",lambda:(True,None))
    monkeypatch.setenv("XDG_CONFIG_HOME",str(env/"cfg")); monkeypatch.setenv("HOME",str(env))
    if not sys.platform.startswith("linux"): pytest.skip("entry location differs; covered by test_update_startup")
    with TestClient(create_app(Simulator(),str(env/"a.db"),token="",background=False)) as c:
        assert c.get("/api/system/autostart").json()["enabled"] is False
        on=c.post("/api/system/autostart",headers=H,json={"enabled":True}).json()
        assert on["enabled"] and list((env/"cfg/autostart").glob("local.vacuum.*.desktop"))
        assert c.post("/api/system/autostart",headers=H,json={"enabled":False}).json()["enabled"] is False

def test_state_carries_version_for_update_notice(env):
    with TestClient(create_app(Simulator(),str(env/"v.db"),token="",background=False)) as c:
        assert c.get("/api/state").json()["version"]==__version__

def test_pwa_icons_and_manifest():
    m=json.loads((STATIC/"manifest.json").read_text())
    pngs={i["src"]:i for i in m["icons"] if i["type"]=="image/png"}
    assert {"/static/icon-192.png","/static/icon-512.png","/static/icon-maskable-512.png"}<=set(pngs)
    assert pngs["/static/icon-maskable-512.png"]["purpose"]=="maskable"
    for name,size in (("icon-192.png",192),("icon-512.png",512),("icon-180.png",180),("icon-maskable-512.png",512)):
        b=(STATIC/name).read_bytes(); assert b[:8]==b"\x89PNG\r\n\x1a\n" and int.from_bytes(b[16:20],"big")==size
    assert 'rel="apple-touch-icon" href="/static/icon-180.png"' in (STATIC/"index.html").read_text()

def test_tour_covers_connection_check_quiet_hours_and_setup():
    tour=(STATIC/"onboarding.js").read_text()
    html=(STATIC/"index.html").read_text()
    for target in ("#check-run","#quiet-group","#setup-guide"):
        assert 'target:"'+target+'"' in tour and 'id="'+target[1:]+'"' in html, target

def test_short_menu_hides_power_tools_but_keeps_everyday_sections():
    html=(STATIC/"index.html").read_text(); ws=(STATIC/"workspace.js").read_text()
    for h in ("missions","composer","studio","automation","schedule","mapstudio","analytics"):
        assert f'<a href="#{h}" data-advanced>' in html, h
    for h in ("overview","recipes","dock","history","settings"):
        assert f'<a href="#{h}"><svg' in html, h
    for h in ("map","control","plans","maintenance","robot","diagnostics"):
        assert f'<a href="#{h}">' in html, h
    assert 'id="nav-more"' in html and 'data-bottom="clean"' in html and 'data-bottom="missions"' not in html
    assert 'stored("vacuum-workspace")===null?{mode:"simple"}' in ws      # only first visits start short
    assert "Сохранить выключенным" not in html and "актуальных ID" not in html and "не LLM" not in html

def test_plain_language_and_folded_power_tools_v023():
    html=(STATIC/"index.html").read_text(); app=(STATIC/"app.js").read_text(); st=(STATIC/"station.js").read_text()
    # Optional names get a sensible default instead of a validation error.
    assert 'id="schedule-name" maxlength="80"' in html and '"Уборка в "+$("schedule-at").value' in app
    assert '<input id="rule-name" maxlength="80"' in html
    # Time zone and power tools are folded; their summary says what is in use.
    assert 'id="schedule-zone-label"' in html and 'id="rule-zone-label"' in html and 'id="advanced-details"' in html and 'id="caps-details"' in html
    # Apply buttons only after a change (maintenance interval); station settings apply as soon as
    # they are picked (v0.49), so they have no apply button at all.
    assert 'keep.hidden=true' in st and 'if(input)input.addEventListener("change",go)' in st and 'button(input?"Применить"' not in st
    for old in ("STOP робота","Телеметрия CSV","История телеметрии","Матрица возможностей","<dt>Адаптер</dt>","Обнаружение устройств","Физический износ","не предоставлены этим адаптером"):
        assert old not in html and old not in st, old

def test_every_section_guides_the_next_step_v024():
    html=(STATIC/"index.html").read_text(); js={n:(STATIC/(n+".js")).read_text() for n in ("app","experience","mapstudio","missions","station","system","composer","onboarding")}
    # Map editor: three numbered steps that mark themselves done; one capture button on screen.
    assert 'class="ms-steps"' in html and html.count("data-ms-step=")==3 and '<button id="ms-capture" hidden>' in html
    assert "function steps()" in js["mapstudio"] and 'id="ms-pro"' in html
    # Missions: template first, own words folded, one-line summary of what will happen.
    assert html.index('id="mission-cards"')<html.index('id="mission-text"') and 'class="ms-more mission-words"' in html
    assert 'id="mission-summary"' in html and "function summarize()" in js["missions"]
    # Tour steps point at things that are visible with folded blocks.
    assert 'target:"[data-ms-step=capture]"' in js["onboarding"] and 'target:".mission-words>summary"' in js["onboarding"]
    # Overview names the next scheduled clean.
    assert "function noteNextSchedule(rows)" in js["app"] and "Следующая уборка по расписанию" in js["experience"]
    # Settings jump chips; the sign-in chip hides with its block.
    assert 'class="settings-jump settings-tabs"' in html and 'data-jump="sessions-group"' in html and '$("sessions-box").hidden=!shown' in js["system"]
    # Station care: overdue first, note behind a link.
    assert "button(\"Примечание\"" in js["station"] and "link-button" in js["station"]  # v0.53: no raw "+" glyph
    # Composer: no reorder/remove clutter for a single stage; plain empty states and examples.
    assert "controls.hidden=workflowSteps.length===1" in js["composer"] and 'id="intent-examples"' in html
    for old in ('"Нет пресетов"','"Нет расписаний"','"Данные "+current.observation_age_seconds+" с назад"'):
        assert old not in js["app"], old
    assert '<span class="tag">Симулятор</span>' not in html

def test_remembered_folds_and_whole_home_v025():
    html=(STATIC/"index.html").read_text(); app=(STATIC/"app.js").read_text(); hist=(STATIC/"history.js").read_text()
    st=(STATIC/"station.js").read_text(); ms=(STATIC/"mapstudio.js").read_text(); remote=(STATIC/"remote.js").read_text()
    # Opened folds are remembered per page in this browser.
    assert 'const key="vacuum-folds"' in app and 'section.page details' in app
    # Map page: with nothing selected the button cleans the whole home.
    assert '<button class="primary" id="clean-rooms">Убрать весь дом</button>' in html
    for button in ("clean-rooms", "ov-clean"):
        assert f'$("{button}").addEventListener("click",startSelection)' in app
    selection = app.split("function startSelection(){", 1)[1].split("\n}", 1)[0]
    assert 'if(!selected.size&&window.here?.away())return window.here.start()' in selection
    assert 'args=mode===null?{}:{mode}' in selection
    assert 'return selected.size?send("rooms",{...args,rooms:[...selected],revision:mapData.revision}):send("start",args)' in selection
    # One sample is not drawn as a chart; data age has one wording everywhere.
    assert "values.length<2" in hist and "function ageText(sec)" in app and app.count("ageText(current.observation_age_seconds)")==2
    # Long station care list folds; inspector shows a hint until an object is selected.
    assert 'more.id="station-care-more"' in st and '$("ms-feature-form").hidden=!f' in ms and 'id="ms-exact-box"' in html
    for old in ("Запросить STOP","Готов к симуляции","Недоступно для адаптера","STOP принят"):
        assert old not in html and old not in remote, old
