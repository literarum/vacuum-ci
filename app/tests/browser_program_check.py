"""Cancel future passes from the overview without stopping the current job."""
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
    page.goto(base+"/#overview")
    page.wait_for_selector("#ov-clean:enabled")
    assert page.is_hidden("#program-now")

    def post(path, data):
        response=page.request.post(base+path,headers={"X-Vacuum-Client":"1"},data=data)
        assert response.ok,response.status
        return response.json()

    spec={"name":"Утро <тест>","steps":[{"passes":3,"mode":0}]}
    program=post("/api/workflows",spec)
    post("/api/workflows/"+program["id"]+"/start",{"key":"browser-program-001"})
    page.wait_for_selector("#program-step:has-text('Идёт уборка')")
    assert page.inner_text("#program-name")==spec["name"]
    assert "Шаг 1 из 3" in page.inner_text("#program-step")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#program-now").screenshot(path=str(out/"program.png"))
    cancel=page.locator("#program-cancel")
    cancel.press("Enter")
    page.wait_for_selector("#ask-dialog[open]")
    page.keyboard.press("Escape")
    assert page.request.get(base+"/api/state").json()["workflow_active"]
    cancel.click()
    page.click("#ask-yes")
    page.wait_for_selector("#program-now",state="hidden")
    state=page.request.get(base+"/api/state").json()
    assert state["state"]["status"]=="cleaning" and not state["workflow_active"]
    assert page.request.get(base+"/api/workflow-runs").json()[0]["status"]=="cancelled"
    stop=page.locator('#quickbar [data-action="stop"]')
    assert stop.is_visible() and stop.is_enabled()
    with page.expect_response(lambda r:r.url.endswith("/api/commands") and r.request.method=="POST") as sent:
        stop.click()
    assert sent.value.request.post_data_json["action"]=="stop"
    assert not errors,errors
    print("Program visible; Escape keeps it; cancellation leaves cleaning active; separate Stop sent",flush=True)
    context.close()
    browser.close()
