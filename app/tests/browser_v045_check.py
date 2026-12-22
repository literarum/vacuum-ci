"""v0.45 in a real browser: «Датчики и лидар» on the diagnostics page shows the robot's Wi-Fi level
and mops, reads every layer of the (simulated) lidar map — carpet in the living room, possible
obstacles — draws them, marks carpet rooms for fine tuning, fills the Wi-Fi map during a clean,
lists every sensor; phone width fits; no page errors."""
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
    page.goto(base+"/#diagnostics"); page.wait_for_selector("#sensing")
    page.wait_for_function("document.querySelector('#sensing-now').textContent.includes('дБм')",timeout=20000)
    now=page.locator("#sensing-now").inner_text()
    assert "установлены" in now.lower() and "сигнал" in now.lower(), now  # v0.53: values start with a capital
    assert page.locator("#sensing-bind").is_hidden()          # the simulator has no Home Assistant
    page.locator("#lidar-read").click()
    page.wait_for_function("document.querySelector('#lidar-stats').textContent.includes('Ковры')",timeout=20000)
    items=page.locator("#lidar-items").inner_text()
    assert "Ковёр · Гостиная" in items and "Возможное препятствие · Кухня" in items, items
    assert "первый снимок" in page.locator("#lidar-stats").inner_text()
    purple=page.evaluate("""(()=>{const c=document.querySelector('#lidar-canvas'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
      let n=0;for(let i=0;i<d.length;i+=4)if(d[i]>90&&d[i]<130&&d[i+1]>55&&d[i+1]<90&&d[i+2]>210)n++;return n})()""")
    assert purple>50, purple                                  # the carpet layer is drawn
    print("lidar layers read and drawn: carpet in the living room, possible obstacles",flush=True)
    page.locator("#lidar-read").click()
    page.wait_for_function("document.querySelector('#lidar-stats').textContent.includes('ничего не изменилось')",timeout=20000)
    page.locator("#lidar-carpets").click()
    page.wait_for_function("document.body.textContent.includes('Комнаты с коврами отмечены')",timeout=10000)
    tuning=page.request.get(base+"/api/tuning").json()
    assert "living" in tuning["settings"]["carpet_rooms"], tuning["settings"]
    print("a second snapshot sees no change; carpet rooms went to fine tuning",flush=True)
    page.locator("#sensing").screenshot(path=str(out/"v045-sensing.png"))
    r=page.request.post(base+"/api/commands",headers=H,data={"action":"start","args":{},"key":"b045-wifi-0001"})
    assert r.ok, r.text()
    import time
    end=time.time()+180
    while page.request.get(base+"/api/sensing/wifi").json()["samples"]<2:
        assert time.time()<end, "no Wi-Fi readings during the clean"
        page.wait_for_timeout(3000)
    page.evaluate("location.hash='#overview'"); page.wait_for_timeout(300); page.evaluate("location.hash='#diagnostics'")
    page.wait_for_function("document.querySelector('#wifi-stats').textContent.includes('Замеров:')",timeout=20000)
    assert page.locator("#wifi-rooms li").count()>=1
    page.locator("#sensing summary").first.click()
    assert page.locator("#sensing-inventory tr").count()>=8
    assert "Карта Wi-Fi" in page.locator("#sensing-inventory").inner_text()
    page.locator("#sensing").screenshot(path=str(out/"v045-sensing-wifi.png"))
    print("Wi-Fi map filled during a clean; every sensor listed",flush=True)
    page.set_viewport_size({"width":390,"height":844})
    page.goto(base+"/#diagnostics"); page.wait_for_selector("#sensing"); page.wait_for_timeout(800)
    over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
    assert over<=1, over
    page.locator("#sensing").screenshot(path=str(out/"v045-sensing-mobile.png"))
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
