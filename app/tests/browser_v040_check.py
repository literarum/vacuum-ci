"""v0.40 in a real browser: «Повторить» on the Overview repeats the last finished mission; the map
editor turns the view and marks a door sill; a danger alert offers sound, a map change «Понятно»."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
H={"X-Vacuum-Client":"1"}
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.goto(base+"/#overview"); page.wait_for_selector("#ov-clean:not([disabled])")
    assert page.locator("#ov-repeat").is_hidden()
    # A mission that finishes on its own (the simulator cleans the whole home in about a minute).
    m=page.request.post(base+"/api/missions",headers=H,data={"name":"Весь дом, сухая","scope":"all","strategy":"dry","passes":1,"dock":False}).json()
    assert page.request.post(base+f"/api/missions/{m['id']}/autopilot",headers=H,data={"on":True}).ok
    page.wait_for_function(f"fetch('/api/missions/{m['id']}').then(r=>r.json()).then(x=>window.__done=x.status==='completed');window.__done",timeout=240000,polling=2000)
    page.goto(base+"/#map"); page.goto(base+"/#overview")
    page.wait_for_selector("#ov-repeat:not([hidden]):not([disabled])",timeout=30000)
    assert "Весь дом, сухая" in page.locator("#ov-repeat").inner_text()
    page.locator(".home-panel .control-bar").screenshot(path=str(out/"v040-repeat.png"))
    page.locator("#ov-repeat").click()
    page.wait_for_url("**/#missions")
    page.wait_for_function("document.querySelector('#mission-auto')?.checked")
    print("overview «Повторить» started the same mission again with the autopilot",flush=True)
    # Map editor: view rotation and the door sill line.
    page.goto(base+"/#mapstudio"); page.wait_for_selector("#ms-rotate")
    page.locator("#ms-rotate").click()
    page.wait_for_selector("#mapstudio svg #ms-rot")
    assert page.locator("#mapstudio svg #ms-rot").get_attribute("transform")=="rotate(90)"
    page.locator("[data-ms-quick=threshold]").click()
    assert page.locator("#ms-kind").input_value()=="threshold"
    page.locator("#ms-rotate").click();page.locator("#ms-rotate").click();page.locator("#ms-rotate").click()
    assert page.locator("#mapstudio svg #ms-rot").count()==0
    print("map editor: view turns by 90° and back; «Порог» picks the line tool",flush=True)
    # Alerts: a danger alert has a sound switch; a map change is acknowledged with «Понятно».
    page.goto(base+"/#overview")
    # The page polls the server every few seconds; the injected list is kept for this check.
    page.evaluate("""()=>{const fake=[{key:'error:102',title:'Колёса не касаются пола',hint:'Поставьте робота на пол.',level:'danger',since:1},
                                       {key:'map:changed',title:'Комнаты на карте робота изменились',hint:'Появились: Детская.',level:'warning',since:2}];
                          window.__fake=fake;current.alerts=fake;document.addEventListener('vacuum:state',()=>{current.alerts=window.__fake},{capture:true});
                          document.dispatchEvent(new Event('vacuum:state'))}""")
    sound=page.locator("#robot-alerts .is-danger button",has_text="Звук")
    assert sound.inner_text()=="Звук: выкл"; sound.click()
    assert page.locator("#robot-alerts .is-danger button",has_text="Звук").inner_text()=="Звук: вкл"
    assert page.evaluate("localStorage.getItem('vacuum-alert-sound')")=="on"
    assert page.locator("#robot-alerts .is-warning button",has_text="Понятно").count()==1
    page.locator("#robot-alerts").screenshot(path=str(out/"v040-alerts.png"))
    print("alerts: sound switch for danger, «Понятно» for a map change",flush=True)
    assert not errors, errors
    browser.close()
