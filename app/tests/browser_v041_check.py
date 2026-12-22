"""v0.41 in a real browser: off the station the Overview's main button becomes «Начать уборку
здесь»; the robot surveys new ground first, the live line shows what happens, «Остановить» ends it;
the settings persist; a lost robot is stopped instead of searching for its station."""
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
    assert page.locator("#ov-clean").inner_text()=="Убрать весь дом"        # on the station: the usual start
    # Settings: open, change, they are saved on the server.
    page.locator("#here-settings summary").click()
    page.select_option("#here-passes","2"); page.select_option("#here-finish","stay")
    page.wait_for_function("fetch('/api/here').then(r=>r.json()).then(x=>window.__s=x.settings.passes===2&&x.settings.finish==='stay');window.__s",polling=500)
    assert page.locator("#here-water").is_disabled()                          # «только пылесос»: no water
    page.select_option("#here-mode","0"); assert page.locator("#here-water").is_enabled()
    page.select_option("#here-mode","1")
    # Carry the robot to new ground next to its map.
    assert page.request.post(base+"/api/here/simulate",headers=H,data={"place":"outside"}).ok
    page.wait_for_function("document.querySelector('#ov-clean').textContent==='Начать уборку здесь'",timeout=15000)
    assert page.locator("#ov-clean").is_enabled()
    page.wait_for_function("document.querySelector('#next-action').textContent==='Начать уборку здесь'")
    assert page.locator("#next-action-title").inner_text()=="Робот не на станции"
    page.screenshot(path=str(out/"v041-here-ready.png"),full_page=True)
    page.locator("#ov-clean").click()
    page.wait_for_selector("#here-live:not([hidden])",timeout=15000)
    page.wait_for_function("document.querySelector('#here-title').textContent.includes('Обследую')",timeout=15000)
    assert "новой местности" in page.locator("#here-note").inner_text()
    page.screenshot(path=str(out/"v041-here-survey.png"),full_page=True)
    print("off the station: «Начать уборку здесь», survey of new ground first",flush=True)
    page.locator("#here-stop").click()
    page.wait_for_selector("#here-live",state="hidden",timeout=15000)
    page.wait_for_function("document.querySelector('#here-last').textContent.includes('остановлена')",timeout=15000)
    print("«Остановить» ends it; the last result is shown",flush=True)
    # A lost robot that drove off to look for its station: the button stops it and starts here.
    assert page.request.post(base+"/api/here/simulate",headers=H,data={"place":"lost"}).ok
    page.wait_for_function("document.querySelector('#ov-clean').textContent==='Начать уборку здесь'",timeout=15000)
    page.locator("#ov-clean").click()
    page.wait_for_function("document.querySelector('#here-title').textContent.includes('Определяю')",timeout=15000)
    assert "незнакомом" in page.locator("#here-note").inner_text()
    page.locator("#here-stop").click(); page.wait_for_selector("#here-live",state="hidden",timeout=15000)
    print("a lost robot: relocalisation first, live status, stop",flush=True)
    # Phone width: the panel fits.
    page.set_viewport_size({"width":390,"height":844}); page.goto(base+"/#overview")
    page.locator("#here-settings summary").click()
    over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
    assert over<=1, over
    page.screenshot(path=str(out/"v041-here-mobile.png"),full_page=True)
    # Every disclosure keeps room for its chevron: the arrow never sits on the first letter.
    tight=page.evaluate("""[...document.querySelectorAll('details>summary')].filter(s=>getComputedStyle(s).listStyleType==='none'&&parseFloat(getComputedStyle(s).paddingLeft)<20&&getComputedStyle(s,'::before').content!=='none').map(s=>s.textContent.trim().slice(0,40))""")
    assert not tight, tight
    assert not errors, errors
    browser.close()
