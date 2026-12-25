"""v0.49 in a real browser — Apple-style seamless use (Human Interface Guidelines: alerts only for
actions that cannot be undone, settings take effect at once, the system appearance by default, one
way to each place). Checks: the top bar has four tools (no theme switch, no «На телефоне»); the theme
follows the device; before the first clean the overview shows no empty «—» cards and no second menu;
a delete asks in the app's own dialog with «Удалить» on the button, Esc cancels; a station setting is
sent as soon as it changes; on a phone there is one menu button, the header tools fit one row and the
quick actions stick below the app bar; no browser alert anywhere on the way."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
H={"X-Vacuum-Client":"1"}
INIT="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))"

with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},color_scheme="dark",bypass_csp=True)
    context.add_init_script(INIT)
    page=context.new_page(); errors=[]; alerts=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("dialog",lambda d:(alerts.append(d.message),d.dismiss()))

    # 1. top bar and system appearance
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
    assert page.locator("#theme").count()==0 and page.locator("#devices-open").count()==0
    tools=page.evaluate("[...document.querySelectorAll('.top-actions>button')].filter(b=>b.offsetParent).map(b=>b.id)")
    assert tools==["notification-open","palette-open","refresh","help-open"], tools
    assert page.evaluate("document.documentElement.dataset.theme")=="dark"
    page.emulate_media(color_scheme="light"); page.wait_for_timeout(200)
    assert page.evaluate("document.documentElement.dataset.theme")=="light"
    print("top bar: 4 tools; the theme follows the device",flush=True)

    # 2. overview before the first clean
    page.wait_for_function("document.querySelector('#status').textContent!=='—'",timeout=15000)
    assert page.locator("#area").is_hidden() and page.locator("#duration").is_hidden()
    assert page.locator(".workspace-panel").is_hidden()
    page.screenshot(path=str(out/"v049-overview.png"))
    print("overview: no empty cards, no second menu",flush=True)

    # 3. the app's own confirmation for a delete
    r=page.request.post(base+"/api/schedules",headers=H,data={"name":"Проверка v049","at":"07:15","weekdays":[0],"min_battery":40,"timezone":"UTC"})
    assert r.ok, r.text()
    page.goto(base+"/#schedule"); page.locator("#schedules").get_by_text("Проверка v049").wait_for()
    row=page.locator("#schedules .danger").first
    row.click(); page.wait_for_selector("#ask-dialog[open]")
    assert page.locator("#ask-yes").inner_text()=="Удалить" and "danger" in page.locator("#ask-yes").get_attribute("class")
    assert "Проверка v049" in page.locator("#ask-text").inner_text()
    assert page.evaluate("document.activeElement.id")=="ask-no"           # «Отмена» is the default
    page.locator("#ask-dialog").screenshot(path=str(out/"v049-ask.png"))
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    assert not page.locator("#ask-dialog").evaluate("d=>d.open") and page.locator("#schedules").get_by_text("Проверка v049").count()
    row.click(); page.locator("#ask-yes").click()
    page.wait_for_function("!document.querySelector('#schedules').innerText.includes('Проверка v049')",timeout=10000)
    print("delete: own dialog, «Удалить» on the button, Esc cancels",flush=True)

    # 4. station setting applies on change
    page.goto(base+"/#dock"); page.wait_for_selector("#station-settings input[type=number]")
    box=page.locator("#station-settings input[type=number]").first
    new="20" if box.input_value()!="20" else "25"
    with page.expect_request(lambda q:"/api/commands" in q.url and q.method=="POST",timeout=10000):
        box.fill(new); box.press("Enter")
    assert page.locator("#station-settings button:has-text('Применить')").count()==0
    print("station settings: sent on change, no «Применить»",flush=True)

    # 5. phone
    phone=browser.new_context(viewport={"width":390,"height":844},has_touch=True,is_mobile=True)
    phone.add_init_script(INIT); p=phone.new_page(); p.on("pageerror",lambda e:errors.append(str(e)))
    p.on("dialog",lambda d:(alerts.append(d.message),d.dismiss()))
    p.goto(base+"/#overview"); p.wait_for_selector("#quickbar:not([hidden])"); p.wait_for_timeout(800)
    assert p.locator("#menu-toggle").is_visible() and p.locator("#bottom-more").count()==0
    tops=p.evaluate("[...document.querySelectorAll('.top-actions button, header.mobile button')].filter(b=>b.offsetParent).map(b=>Math.round(b.getBoundingClientRect().top))")
    assert len(set(tops))==1, tops                                          # one row
    p.evaluate("window.scrollTo(0,900)"); p.wait_for_timeout(300)
    bar=p.locator("header.mobile").bounding_box(); qb=p.locator("#quickbar").bounding_box()
    assert qb["y"]>=bar["y"]+bar["height"]-1, (bar,qb)                     # below the app bar, not under it
    assert p.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")<=1
    p.screenshot(path=str(out/"v049-phone.png"))
    p.locator("#menu-toggle").click(); assert p.locator("#sidebar").evaluate("s=>s.classList.contains('open')")
    print("phone: one menu button, tools in one row, quick actions below the app bar",flush=True)

    assert not alerts, alerts
    assert not errors, errors
    print("no browser alerts, no page errors",flush=True)
    browser.close()
