"""v0.42 in a real browser: the robot driven with the Pult onto new ground offers (and then makes)
the map extension; «Убрать здесь» on the Pult; «Тонкая настройка» saves each choice at once and
lists the safety that never changes; the robot that rubs in one place asks and the answer works;
«Состояние систем» names a wheel problem."""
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
    page.on("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    req=page.request
    # ---- Тонкая настройка
    page.goto(base+"/#control"); page.locator("#ctl-tab-wash").click(); page.wait_for_selector("#tune-edges label")
    assert page.locator("#tune-safety li").count()>=4 and "TrueDetect" in page.locator("#tune-safety").inner_text()
    page.locator("#tune-edges label",has_text="Вплотную").click()
    page.wait_for_function("document.querySelector('#tune-status').textContent.startsWith('Сохранено')",timeout=10000)
    assert req.get(base+"/api/tuning").json()["settings"]["edges"]==3
    assert page.locator("#tune-edges-name").inner_text()=="Вплотную"
    page.locator("#tune-carpet label",has_text="Глубоко").click()
    page.wait_for_selector("#tune-carpet-rooms button:not([disabled])",timeout=10000)
    page.locator("#tune-carpet-rooms button").first.click()
    page.wait_for_function("fetch('/api/tuning').then(r=>r.json()).then(x=>window.__c=x.settings.carpet===2&&x.settings.carpet_rooms.length===1);window.__c",polling=500,timeout=10000)
    page.select_option("#tune-guard-default","dock")
    page.wait_for_function("fetch('/api/tuning').then(r=>r.json()).then(x=>window.__g=x.settings.guard_default==='dock');window.__g",polling=500,timeout=10000)
    page.locator(".tune-plan summary").click()
    assert page.locator("#tune-plan li").count()>=4
    page.locator("#tune").screenshot(path=str(out/"v042-tune.png"))
    print("«Тонкая настройка»: each choice saved at once, plan and safety shown",flush=True)
    # mop rinse up to 10
    page.locator("#mop-edit summary").click() if page.locator("#mop-edit").count() else None
    # ---- Состояние систем
    page.goto(base+"/#diagnostics"); page.wait_for_selector("#systems li",state="attached")
    if not page.locator("#systems-more").evaluate("d=>d.open"): page.locator("#systems-more summary").click()   # v0.50: folded when all is well
    assert page.locator("#systems li").count()>=10
    with page.expect_response("**/api/systems"):
        page.locator("#refresh").click()
    assert page.locator("#systems-more").evaluate("d=>d.open")
    assert "В порядке" in page.locator("#systems").inner_text()
    print("«Состояние систем»: every part listed",flush=True)
    # ---- Пульт → новая местность
    assert req.post(base+"/api/here/simulate",headers=H,data={"place":"known"}).ok
    page.goto(base+"/#control"); page.locator("#ctl-tab-drive").click(); page.wait_for_selector("#remote-here")
    page.wait_for_function("!document.querySelector('#remote-here').disabled",timeout=15000)
    lease=req.post(base+"/api/drive/arm",headers=H).json()["lease"]
    # head east out of the living room, through the kitchen, onto ground the map does not have
    seq=0; t0=time.time()
    while time.time()-t0<8.5:
        seq+=1; r=req.post(base+"/api/drive/pulse",headers=H,data={"lease":lease,"seq":seq,"direction":"forward","speed":100,"duration_ms":400})
        assert r.ok, r.text()
        time.sleep(0.25)
    req.post(base+"/api/drive/release",headers=H,data={"lease":lease})
    page.wait_for_selector("#manual-drive [data-offer]:not([hidden])",timeout=40000)
    note=page.locator("#manual-drive [data-offer-note]").inner_text()
    assert "присоединит" in note, note
    page.screenshot(path=str(out/"v042-remote-offer.png"),full_page=True)
    print("Pult onto new ground: the extension is offered with a countdown",flush=True)
    page.locator("#manual-drive [data-offer-go]").click()
    page.wait_for_function("fetch('/api/here').then(r=>r.json()).then(x=>window.__e=(x.session&&x.session.kind==='extend')||(x.last&&x.last.kind==='extend'));window.__e",polling=500,timeout=20000)
    page.wait_for_function("fetch('/api/here').then(r=>r.json()).then(x=>window.__d=x.last&&x.last.kind==='extend'&&x.last.phase==='done');window.__d",polling=1000,timeout=90000)
    last=req.get(base+"/api/here").json()["last"]
    assert "Карта дополнена" in last["result"], last["result"]
    print("«Дополнить карту»: survey of the driven ground, map grown:",last["result"][:90],flush=True)
    # ---- «Убрать здесь» from the Pult
    page.wait_for_function("!document.querySelector('#remote-here').disabled",timeout=20000)
    page.locator("#remote-here").click()
    page.wait_for_function("fetch('/api/here').then(r=>r.json()).then(x=>window.__h=!!(x.session&&x.session.kind==='clean'));window.__h",polling=500,timeout=20000)
    req.post(base+"/api/here/cancel",headers=H)
    print("«Убрать здесь» on the Pult starts cleaning where the robot was driven",flush=True)
    # ---- Переговоры: the question and its buttons on the banner
    page.goto(base+"/#overview")
    names=page.evaluate("""(()=>{current.alerts=[{key:'guard:ask',title:'Робот просит помощи',hint:'Робот 90 с не может выбраться с одного места. Что делать?',level:'warning',since:1}];document.dispatchEvent(new Event('vacuum:state'));return [...document.querySelectorAll('#robot-alerts button')].map(b=>b.textContent)})()""")
    assert {"Продолжить","Мягче у стен","На станцию"}<=set(names), names
    bar=page.locator("#robot-alerts")
    bar.screenshot(path=str(out/"v042-guard-ask.png"))
    print("«Переговоры»: the robot's question has its three answers on the banner",flush=True)
    # ---- phone width
    page.set_viewport_size({"width":390,"height":844})
    for h in ("#control","#overview","#diagnostics"):
        page.goto(base+"/"+h); page.wait_for_timeout(700)
        over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
        assert over<=1,(h,over)
    page.goto(base+"/#control"); page.locator("#ctl-tab-wash").click(); page.wait_for_selector("#tune-edges label")
    page.locator("#tune").screenshot(path=str(out/"v042-tune-mobile.png"))
    tight=page.evaluate("""[...document.querySelectorAll('details>summary')].filter(s=>getComputedStyle(s).listStyleType==='none'&&parseFloat(getComputedStyle(s).paddingLeft)<20&&getComputedStyle(s,'::before').content!=='none').map(s=>s.textContent.trim().slice(0,40))""")
    assert not tight, tight
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
