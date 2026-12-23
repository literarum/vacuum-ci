"""Ensure user choices reach the simulator through the normal UI."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":390,"height":844})
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    def run(button):
        with page.expect_response(lambda r:r.url.endswith('/api/commands') and r.request.method=="POST") as pending:
            page.click(button)
        response=pending.value
        assert response.ok,response.status
        return response.request.post_data_json
    page.goto(base+"/#map")
    page.wait_for_selector("#clean-rooms:enabled")
    assert page.inner_text("#clean-rooms")=="Убрать весь дом"
    page.select_option("#room-mode","2")
    post=run("#clean-rooms")
    assert post["action"]=="start" and post["args"]=={"mode":2},post["args"]
    assert page.request.get(base+"/api/state").json()["state"]["mode"]==2
    print("Whole home from map: explicit mop mode received",flush=True)
    run('#quickbar [data-action="stop"]')
    page.locator("#rooms input").first.check()
    page.select_option("#room-mode","0")
    page.goto(base+"/#overview")
    page.wait_for_selector("#ov-clean:enabled")
    assert "Пылесос + мытьё" in page.inner_text("#ov-mode-note")
    post=run("#ov-clean")
    assert post["action"]=="rooms" and post["args"]["mode"]==0 and len(post["args"]["rooms"])==1
    run('#quickbar [data-action="stop"]')
    print("Selected room from overview: combined mode received",flush=True)
    page.goto(base+"/#control")
    page.click("#ctl-tab-clean")
    page.wait_for_selector("#mode:enabled")
    with page.expect_response(lambda r:r.url.endswith("/api/commands")):
        page.select_option("#mode","1")
    page.wait_for_selector("#mode-feedback:has-text('Пылесос')")
    assert page.input_value("#mode")=="1"
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#ctl-clean").screenshot(path=str(out/"robot-settings.png"))
    # A direct service write is a request, not a device reading.
    snapshot=page.request.get(base+"/api/state").json()
    snapshot["state"].pop("mode",None)
    snapshot["state"].update(mode_options=[1,2],last_requested={"mode":2},water=0,status="docked")
    # Keep push and polling consistent during the failure injection.
    snapshot["workflow_failure"]={"id":"map-run","detail":"Карта изменилась. Проверьте комнаты перед повторным запуском."}
    stream="event: state\ndata: "+json.dumps(snapshot)+"\n\n"
    page.route("**/api/state/stream",lambda route:route.fulfill(content_type="text/event-stream",body=stream))
    page.route("**/api/state",lambda route:route.fulfill(json=snapshot))
    page.route("**/api/map",lambda route:route.fulfill(json={"kind":"none","revision":"missing","rooms":[]}))
    page.route("**/api/commands",lambda route:route.fulfill(json={"status":"rejected","detail":"Проверьте бак"}))
    page.reload()
    page.click("#ctl-tab-clean")
    page.wait_for_selector("#mode-feedback:has-text('Подтверждения нет')")
    assert page.input_value("#mode")==""
    assert page.locator('#mode option[value="0"]').is_disabled()
    assert "Без воды" in page.inner_text("#water-feedback")
    assert "Без воды" in page.inner_text("#remote-telemetry")
    assert page.locator('#room-mode option[value="0"]').is_disabled()
    page.goto(base+"/#overview")
    page.wait_for_selector("#program-reason:has-text('Карта изменилась')")
    page.click("#program-dismiss")
    assert page.is_hidden("#program-failure")
    # Save a program made for another set of capabilities.
    program = {"name":"Утро","min_battery":45,"steps":[{"rooms":[],"mode":0,"passes":2}]}
    created = page.request.post(base+"/api/workflows",headers={"X-Vacuum-Client":"1"},data=program)
    assert created.ok
    page.goto(base+"/#composer")
    saved = page.locator("#workflows [data-workflow-start]").first
    saved.wait_for()
    assert saved.is_disabled()
    assert page.locator('#workflow-mode-0 option[value="0"]').is_disabled()
    assert "Этап 1" in page.inner_text("#workflows")
    copy_button=page.locator("#workflows [data-workflow-copy]").first
    page.fill("#workflow-name","Мой черновик")
    copy_button.click()
    page.click("#workflow-keep")
    assert page.input_value("#workflow-name")=="Мой черновик"
    copy_button.click()
    page.click("#workflow-use-copy")
    assert page.input_value("#workflow-mode-0")=="0"
    assert page.input_value("#workflow-passes-0")=="2"
    assert page.input_value("#workflow-battery")=="45"
    submit = page.locator("#workflow-form button[type=submit]")
    assert submit.is_disabled()
    page.select_option("#workflow-mode-0","2")
    assert submit.is_enabled()
    with page.expect_response(lambda r:r.url.endswith("/api/workflows") and r.request.method=="POST"):
        submit.click()
    programs=page.request.get(base+"/api/workflows").json()
    assert len(programs)==2 and sorted(w["steps"][0]["mode"] for w in programs)==[0,2]
    assert all(w["min_battery"]==45 and w["steps"][0]["passes"]==2 for w in programs)
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#workflows [data-workflow-copy]").nth(1).wait_for()
    assert page.locator("#workflows").evaluate("""list => {
        const bounds = list.getBoundingClientRect();
        return [...list.querySelectorAll("button")].every(button => {
            const r = button.getBoundingClientRect();
            return r.left >= bounds.left - 1 && r.right <= bounds.right + 1;
        });
    }""")
    page.locator("#workflows").screenshot(path=str(out/"program-options.png"))
    print("Unavailable mode blocked, corrected copy saved, original unchanged",flush=True)
    page.goto(base+"/#map")
    build=page.locator("#map-view .map-empty button.primary")
    build.focus()
    build.press("Enter")
    page.wait_for_selector("#notice:has-text('Проверьте бак')")
    assert "Робот строит карту" not in page.inner_text("#notice")
    print("Unconfirmed settings, limited modes, zero flow and rejected mapping OK",flush=True)
    assert not errors,errors
    print("Control readback and mobile layout OK",flush=True)
    context.close()
    browser.close()
