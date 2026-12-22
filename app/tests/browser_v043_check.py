"""v0.43 in a real browser: «Скрытые возможности прошивки» asks the (simulated) robot, shows what
it supports and what is on, marks the setting its firmware refused; an ECOVACS app scenario
starts; the new tuning groups (carpet recognition, floor direction, «Плинтусный проход»,
«Дожим») save at once; phone width fits."""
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
    req=page.request
    page.goto(base+"/#control"); page.locator("#ctl-tab-fw").click(); page.wait_for_selector("#fw-rows li")
    assert "ещё не проверялся" in page.locator("#fw-channel").inner_text()
    page.locator("#fw-check").click()
    page.wait_for_function("document.querySelector('#fw-channel').textContent.startsWith('Последняя проверка')",timeout=30000)
    rows=page.locator("#fw-rows").inner_text()
    assert "Моп у плинтусов" in rows or "TruEdge" in rows
    assert page.locator("#fw-scenarios button").count()==2
    page.locator("#firmware").screenshot(path=str(out/"v043-firmware.png"))
    print("«Проверить робота»: values read, scenarios listed",flush=True)
    # a setting the firmware does not know: refused once, then marked
    r=req.post(base+"/api/commands",headers={"X-Vacuum-Client":"1"},data={"action":"extra","args":{"control":"cleaning_solution","value":True},"key":"b043-cf-0001"})
    assert r.json()["status"]=="rejected", r.text()
    page.goto(base+"/#overview"); page.goto(base+"/#control"); page.locator("#ctl-tab-fw").click(); page.wait_for_selector("#fw-rows li.is-refused",timeout=15000)
    assert "Прошивка не поддерживает" in page.locator("#fw-rows li.is-refused").first.inner_text()
    print("refused setting marked «Прошивка не поддерживает»",flush=True)
    # new tuning groups save at once
    page.locator("#ctl-tab-wash").click()
    page.locator("#tune-carpet-detect label",has_text="Чувствительное").click()
    page.wait_for_function("fetch('/api/tuning').then(r=>r.json()).then(x=>window.__d=x.settings.carpet_detect==='sensitive');window.__d",polling=500,timeout=10000)
    page.locator("#tune-floor label",has_text="Вдоль досок").click()
    page.locator("#tune-perimeter label",has_text="Один круг").click()
    page.wait_for_selector("#tune-perimeter-rooms button:not([disabled])",timeout=10000)
    page.locator("#tune-scrub label",has_text="Два прохода").click()
    page.wait_for_selector("#tune-scrub-rooms button:not([disabled])",timeout=10000)
    page.locator("#tune-scrub-rooms button",has_text="Кухня").click()
    page.wait_for_function("fetch('/api/tuning').then(r=>r.json()).then(x=>window.__s=x.settings.scrub===2&&x.settings.scrub_rooms.includes('kitchen')&&x.settings.perimeter===1&&x.settings.floor_direction==='on');window.__s",polling=500,timeout=10000)
    txt=page.locator("#tune-scrub-text").inner_text(); assert "Два таких прохода" in txt, (txt, page.locator("#tune-scrub-name").inner_text())
    page.wait_for_function("document.querySelector('#tune-status').textContent.startsWith('Сохранено')",timeout=20000)
    page.locator(".tune-plan summary").click()
    plan=page.locator("#tune-plan").inner_text().lower()
    assert "распознавание ковров" in plan and "вдоль досок" in plan, plan
    assert "плинтусный проход" in page.locator("#tune-follow").inner_text()
    page.locator("#tune").screenshot(path=str(out/"v043-tune.png"))
    print("new tuning groups save at once and show in the plan",flush=True)
    # scenario start
    page.locator("#ctl-tab-fw").click()
    page.locator("#fw-scenarios button").first.click()
    page.wait_for_function("fetch('/api/state').then(r=>r.json()).then(x=>window.__c=x.state.status==='cleaning');window.__c",polling=500,timeout=15000)
    print("ECOVACS scenario started from Vacuum",flush=True)
    page.set_viewport_size({"width":390,"height":844})
    page.goto(base+"/#control"); page.locator("#ctl-tab-fw").click(); page.wait_for_selector("#fw-rows li"); page.wait_for_timeout(700)
    over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
    assert over<=1, over
    page.locator("#firmware").screenshot(path=str(out/"v043-firmware-mobile.png"))
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
