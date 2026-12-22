"""v0.44 in a real browser: «Разведка территории» on the map page finds the open edges of the
(simulated) robot's map without moving it, draws what it sees, sends the robot wave after wave,
shows each edge's state, ends with the grown map; phone width fits."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#map"); page.wait_for_selector("#explore")
    page.wait_for_function("document.querySelector('#explore-stats').textContent.includes('Неизвестных мест: 1')",timeout=20000)
    stats=page.locator("#explore-stats").inner_text()
    assert "Слишком узко: 1" in stats, stats
    lit=page.evaluate("""(()=>{const c=document.querySelector('#explore-canvas'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
      let orange=0;for(let i=0;i<d.length;i+=4)if(d[i]>220&&d[i+1]>120&&d[i+1]<160&&d[i+2]<40)orange++;return orange})()""")
    assert lit>20, lit                                   # the edge to explore is drawn
    state=page.request.get(base+"/api/state").json()
    assert state["state"]["status"]=="docked"            # looking never moves the robot
    page.locator("#explore").screenshot(path=str(out/"v044-explore.png"))
    print("edges found and drawn, the robot did not move",flush=True)
    page.on("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.locator("#explore-start").click()
    page.wait_for_selector("#explore-live:not([hidden])",timeout=15000)
    assert page.locator("#explore-cancel").is_visible()
    page.wait_for_selector("#explore-targets li",timeout=15000)
    print("exploration running: live state and edge list shown",flush=True)
    # the simulated robot cleans fast: wait for the result (wave 2 behind the pantry included)
    page.wait_for_selector("#explore-last:not([hidden])",timeout=240000)
    last=page.locator("#explore-last").inner_text()
    assert "Разведка завершена" in last and "Кладовая" in last and "Лоджия" in last, last
    assert page.locator("#explore-targets li.is-done").count()==2
    page.wait_for_function("document.querySelector('#explore-stats').textContent.includes('Карта полная')",timeout=20000)
    assert "," in last.split("Пол на карте:")[1][:20], last                 # 32,9 → 36,6: Russian decimals
    page.locator("#explore").screenshot(path=str(out/"v044-explore-done.png"))
    print("two waves explored, the map grew, result shown",flush=True)
    page.set_viewport_size({"width":390,"height":844})
    page.goto(base+"/#map"); page.wait_for_selector("#explore"); page.wait_for_timeout(800)
    over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
    assert over<=1, over
    page.locator("#explore").screenshot(path=str(out/"v044-explore-mobile.png"))
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
