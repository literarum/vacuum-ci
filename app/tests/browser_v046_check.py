"""v0.46 in a real browser: «Колёса, щётка, мопы и проходимость» on the maintenance page shows the
four passability modes with the current one, switching sets fine tuning, a simulated clean adds
wheel mileage (carpet and mops too), care reminders save and «Обслужил» resets; phone fits."""
import os, time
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
    page.goto(base+"/#maintenance"); page.wait_for_selector("#pass-modes .pass-mode")
    assert page.locator("#pass-modes .pass-mode").count()==4
    assert "Обычный" in page.locator("#pass-modes .pass-mode.is-on").inner_text()
    assert "после уборки" in page.locator("#chassis-totals").inner_text()
    page.locator("#pass-modes .pass-mode",has_text="Вездеход").click()
    page.wait_for_selector("#pass-modes .pass-mode.is-on:has-text('Вездеход')",timeout=15000)
    s=page.request.get(base+"/api/tuning").json()["settings"]
    assert (s["guard"],s["reach"],s["carpet"])==(1,2,2), s
    print("four passability modes; «Вездеход» set fine tuning",flush=True)
    page.request.post(base+"/api/sensing/lidar",headers=H)            # the carpet layer for carpet mileage
    r=page.request.post(base+"/api/commands",headers=H,data={"action":"start","args":{},"key":"b046-clean-0001"})
    assert r.ok, r.text()
    end=time.time()+240
    while page.request.get(base+"/api/chassis").json()["totals"]["runs"]<1:
        assert time.time()<end, "no odometry after the clean"
        page.wait_for_timeout(3000)
    page.evaluate("location.hash='#overview'"); page.wait_for_timeout(300); page.evaluate("location.hash='#maintenance'")
    page.wait_for_function("document.querySelector('#chassis-totals').textContent.includes('Колёса проехали')",timeout=20000)
    tiles=page.locator("#chassis-totals").inner_text()
    assert "По коврам" in tiles and "С мопами" in tiles, tiles
    print("a clean added wheel mileage, carpet and mop distance",flush=True)
    page.fill("#care-wheels","0.0001"); page.locator("#care-wheels").dispatch_event("change")
    page.wait_for_function("document.body.textContent.includes('Напоминания сохранены')",timeout=10000)
    page.locator("#chassis-parts li",has_text="Колёса").locator("button").click()
    page.wait_for_function("document.body.textContent.includes('счётчик начат заново')",timeout=10000)
    assert "обслуживание ещё не отмечали" not in page.locator("#chassis-parts li",has_text="Колёса").inner_text()
    page.locator("#chassis").screenshot(path=str(out/"v046-chassis.png"))
    print("care reminder saved, «Обслужил» reset the counter",flush=True)
    page.set_viewport_size({"width":390,"height":844})
    page.goto(base+"/#maintenance"); page.wait_for_selector("#pass-modes .pass-mode"); page.wait_for_timeout(800)
    over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
    assert over<=1, over
    page.locator("#chassis").screenshot(path=str(out/"v046-chassis-mobile.png"))
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
