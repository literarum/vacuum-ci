"""First launch end to end, against an unconfigured Vacuum and tests/fake_ha.py.

  python tests/fake_ha.py 8799 &
  VACUUM_CONFIG_FILE=/tmp/x.env VACUUM_DB=/tmp/x.sqlite3 uvicorn vacuum.main:app --port 8767 &
  python tests/browser_setup_check.py

Checks: the setup dialog opens by itself; the robot is found in Home Assistant; the
connection is tested before saving; it is applied without a restart; this browser stays
signed in; the first-run checklist, the "find robot" signal and the first cleaning work."""
import json, os, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8767")
ha=os.getenv("FAKE_HA_URL","http://127.0.0.1:8799")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
def calls():
    req=urllib.request.Request(ha+"/calls",headers={"Authorization":"Bearer fake-ha-token"})
    return json.loads(urllib.request.urlopen(req,timeout=5).read())
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("console",lambda m:errors.append(m.text) if m.type=="error" and not any(c in m.text for c in ("422","502")) else None)  # 422/502: deliberate wrong-token step
    page.goto(base)
    page.wait_for_selector("#setup-dialog[open]")
    assert not page.locator("#guide-dialog").evaluate("d=>d.open"), "the tour must wait until a robot is connected"
    # It looks around by itself: the fake HA is "on the network" (VACUUM_HA_CANDIDATES), so the
    # wizard goes straight to the person's own Home Assistant, with a way back to the account.
    page.wait_for_selector("[data-setup-step=details]:not([hidden])",timeout=30000)
    assert page.locator("#setup-title").inner_text()=="Свой Home Assistant" and page.locator("#setup-to-account").is_visible()
    page.screenshot(path=str(out/"setup-1-own-ha.png"))
    assert page.locator("#setup-ha-url").input_value()==ha, "the found address is filled in"
    assert page.evaluate("document.activeElement.id")=="setup-ha-login", "the one missing thing is focused"
    assert page.locator("#setup-next").is_disabled()          # nothing to test yet
    page.locator("#setup-ha-token").fill("wrong-token")
    page.locator("#setup-discover").click()
    page.wait_for_function("document.querySelector('#setup-error').textContent.includes('отклонил токен')")
    page.locator("#setup-ha-token").fill("fake-ha-token")
    page.locator("#setup-ha-token").press("Enter")
    page.wait_for_function("document.querySelector('#setup-discover-status').textContent.includes('Найдено роботов: 1')")
    assert page.locator("input[name=setup-device]").is_checked()   # single robot is preselected
    assert page.locator("#setup-map").input_value()=="image.deebot_t30c_map"
    page.screenshot(path=str(out/"setup-2-details.png"))
    print("setup: HA found on the network, wrong token explained, robot found",flush=True)
    # One robot, nothing to choose: the wizard moves to the connection test by itself.
    # The check passes and the wizard saves by itself: nothing left to decide.
    page.wait_for_selector("[data-setup-step=done]:not([hidden])",timeout=30000)
    assert page.locator("#setup-checks li.ok").count()>=2 and not page.locator("#setup-checks li.fail").count()
    assert "заряд 76%" in page.locator("#setup-checks").inner_text()
    assert len(page.locator("#setup-password-value").input_value())>=16
    saved=Path(os.environ["VACUUM_CONFIG_FILE"]).read_text()
    assert 'VACUUM_PROVIDER="home_assistant"' in saved and 'HA_ENTITY="vacuum.deebot_t30c"' in saved
    page.wait_for_function("document.querySelector('#banner-text').textContent.includes('Связь доступна')")
    page.wait_for_function("document.querySelectorAll('#setup-ready li.ok').length>=3")
    page.screenshot(path=str(out/"setup-4-done.png"))
    print("setup: tested, saved, applied live with a generated password; browser stays signed in",flush=True)
    page.locator("#setup-locate").click()
    page.wait_for_function("document.querySelector('#setup-locate-result').textContent.length>0")
    assert "locate" in calls()
    page.locator("#setup-first-clean").click()
    page.wait_for_selector("#setup-dialog:not([open])",state="attached")
    page.wait_for_function("location.hash==='#overview'&&!document.querySelector('#ov-clean').disabled")
    page.locator("#ov-clean").click()
    page.wait_for_function("document.querySelector('#status').textContent==='Уборка'")
    assert "start" in calls()
    print("first run: find-robot signal and first cleaning reach the robot",flush=True)
    # Verify the real HA adapter from the toolbar down to service names and telemetry.
    for action,service,status in [
        ("pause","pause","paused"),("resume","start","cleaning"),("stop","stop","idle"),
        ("dock","return_to_base","returning"),("cancel_dock","stop","idle")
    ]:
        before=calls().count(service)
        with page.expect_response(lambda r:r.url.endswith("/api/commands") and r.request.method=="POST") as sent:
            page.locator('#quickbar [data-action="'+action+'"]').click()
        row=sent.value.json()
        assert row["action"]==action and calls().count(service)==before+1
        assert page.request.get(base+"/api/commands/"+row["key"]).json()["status"]=="verified"
        assert page.request.get(base+"/api/state").json()["state"]["status"]==status
    print("HA toolbar: pause, resume, stop, return and cancel confirmed by device fixture",flush=True)
    # Later the robot drops out of Home Assistant: the wizard recognises it and goes to the fix.
    def unavailable(on):
        urllib.request.urlopen(urllib.request.Request(ha+"/fake/unavailable",data=json.dumps({"on":on}).encode(),method="POST"),timeout=5)
    unavailable(True); page.wait_for_timeout(5500)                 # older check results are reused for 5 s
    page.evaluate("window.vacuumSetup.open()")
    page.wait_for_function("document.querySelector('#setup-next').textContent==='Исправить'")
    assert page.locator("#setup-title").inner_text()=="Восстановление связи"
    assert "Интеграция не видит робота" in page.locator("#setup-scan").inner_text()
    page.screenshot(path=str(out/"setup-5-repair.png"))
    page.locator("#setup-next").click()
    page.wait_for_selector("[data-setup-step=check]:not([hidden])")
    page.wait_for_function("document.querySelector('#setup-checks li.fail')")
    unavailable(False)
    page.locator("#setup-close").click()
    print("repair: robot unavailable in HA recognised and sent to the connection test",flush=True)
    # Once connected, the welcome tour is offered on the next visit.
    page.reload(); page.wait_for_selector("#guide-dialog[open]")
    assert not errors, errors
    browser.close()
