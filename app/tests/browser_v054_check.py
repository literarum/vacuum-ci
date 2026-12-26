"""v0.54 in a real browser: rooms in order with their own settings, saved cleans, plans, the robot's
own zones, the check-up of the robot, the five-section menu. Simulator only; no robot is involved."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
INIT="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))"
IN_VIEW="e=>{const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return r.top>=0&&r.bottom<=innerHeight&&(e===t||e.contains(t)||t.closest('[data-room]')===e)}"
FITS="document.documentElement.scrollWidth<=document.documentElement.clientWidth+1"
rows="#home-table .rt-row"


with sync_playwright() as pw:
    browser=launch(pw); errors=[]
    def open_(w,h,phone=False):
        page=browser.new_context(bypass_csp=True,viewport={"width":w,"height":h},**({"has_touch":True,"is_mobile":True} if phone else {})).new_page()
        page.set_default_timeout(8000); page.on("pageerror",lambda e:errors.append(str(e))); page.add_init_script(INIT)
        page.goto(base+"/#overview"); page.wait_for_selector("#overview-map [data-room]"); page.wait_for_function("!document.querySelector('#ov-clean').disabled")
        return page

    # 1. A phone: one room is cleaned with two taps, nothing is scrolled.
    phone=open_(390,844,True)
    room=phone.locator("#overview-map [data-room]").first
    assert room.evaluate(IN_VIEW), "a room is on the first screen"
    room.tap(); assert phone.locator("#ov-clean").evaluate(IN_VIEW), "the start button is on the first screen"
    assert "1" in phone.locator("#ov-clean").inner_text()
    phone.locator("#ov-clean").tap()
    phone.wait_for_selector("#run-now:not([hidden])"); phone.wait_for_function("document.querySelector('#run-now').textContent.includes('Убирает')")
    assert phone.evaluate("scrollY")==0 and phone.evaluate(FITS)
    stop=phone.locator("#quickbar [data-action=stop]"); assert stop.evaluate(IN_VIEW), "«Стоп» is on the first screen"
    assert phone.locator("#quickbar [data-action=dock]").evaluate(IN_VIEW) and phone.evaluate("(b=>b.scrollWidth<=b.clientWidth)(document.querySelector('#quickbar'))"), "the whole bar fits while cleaning"
    assert phone.get_by_role("button",name="На станцию").count()>=1 and phone.get_by_role("button",name="Пауза").count()>=1
    phone.screenshot(path=str(out/"v054-phone-run.png"))
    phone.locator("#quickbar [data-action=pause]").tap(); phone.wait_for_selector("#quickbar [data-action=resume]:not([hidden])")
    wide=phone.evaluate("(b=>[b.scrollWidth,b.clientWidth])(document.querySelector('#quickbar'))"); phone.screenshot(path=str(out/"v054-phone-pause.png"))
    assert wide[0]<=wide[1] and phone.locator("#quickbar .qb-locate").evaluate(IN_VIEW), f"paused: the whole bar fits, the robot can be found: {wide}"
    for width in (360,320):          # narrower phones and wider system fonts: the bar may take two rows, never cut a button
        phone.set_viewport_size({"width":width,"height":780})
        cut=phone.evaluate("(()=>{const q=document.querySelector('#quickbar').getBoundingClientRect();return [...document.querySelectorAll('#quickbar button')].filter(b=>b.offsetParent).filter(b=>{const r=b.getBoundingClientRect();return r.left<q.left||r.right>q.right||r.bottom>q.bottom}).map(b=>b.dataset.action)})()")
        assert not cut and phone.evaluate(FITS), f"{width}px: {cut}"
    phone.screenshot(path=str(out/"v054-phone-320.png")); phone.set_viewport_size({"width":390,"height":844})
    stop.tap(); phone.wait_for_function("!['cleaning','servicing','paused'].includes(current.state.status)")
    print("phone: a room starts with two taps, no scrolling; «Стоп» in reach",flush=True)

    # 2. Order and settings of each room.
    page=open_(1280,900)
    for i in (0,4,1): page.locator("#overview-map [data-room]").nth(i).click()
    assert page.locator("#overview-map .map-order text").all_text_contents()==["1","2","3"]
    page.locator("#home-setup>summary").click()
    names=page.locator(rows+" strong").all_inner_texts(); assert len(names)==3
    page.locator(rows).nth(1).locator(".rt-up").click()
    moved=page.locator(rows+" strong").all_inner_texts(); assert moved==[names[1],names[0],names[2]],(names,moved)
    page.locator(".rt-more").first.click(); page.locator(rows).first.locator("select[data-how=passes]").select_option("2")
    page.click("#home-save"); page.wait_for_selector("#recipe-dialog[open]"); page.fill("#recipe-name","После ужина"); page.click("#recipe-form button.primary")
    page.wait_for_function("location.hash==='#recipes'||!document.querySelector('#recipe-dialog').open")
    page.goto(base+"/#recipes"); card=page.locator("#recipes-list>*",has_text="После ужина"); card.wait_for()
    assert moved[0]+" (×2)" in card.inner_text(), card.inner_text()
    page.screenshot(path=str(out/"v054-recipes.png"))
    page.wait_for_function("['docked','idle'].includes(current.state.status)",timeout=30000)
    card.locator("[data-recipe-start]").click(); page.wait_for_selector("#run-now:not([hidden])")
    page.wait_for_function("document.querySelector('#run-now').textContent.includes('После ужина')")
    text=page.locator("#run-now").inner_text(); assert moved[0] in text and "×2" in text, text
    page.locator("#quickbar [data-action=stop]").click(); page.wait_for_function("!['cleaning','servicing'].includes(current.state.status)")
    print("rooms: numbered, reordered, own passes; saved, started and shown step by step",flush=True)

    # 3. A plan for any clean; the week and the reasons.
    page.goto(base+"/#plans"); page.wait_for_selector("#plan-new"); page.click("[data-presence=home]")
    page.click("#plan-new"); page.select_option("#plan-kind","time"); page.fill("#plan-at","10:00"); page.select_option("#plan-recipe",label="После ужина")
    page.click("#plan-form button.primary"); page.wait_for_function("!document.querySelector('#plan-dialog').open")
    page.wait_for_function("document.querySelector('#plans-week').textContent.includes('После ужина')")
    page.click("#plan-new"); page.select_option("#plan-kind","away"); page.fill("#plan-since","00:00"); page.fill("#plan-until","23:59")     # any hour the test runs at
    page.click("#plan-form button.primary")
    page.wait_for_function("!document.querySelector('#plan-dialog').open"); page.wait_for_function("document.querySelector('#plans').textContent.includes('Когда все ушли')")
    # v0.55: how often an event plan may start is chosen, and every plan says why it does not start now.
    card=page.locator("#plans-list article",has_text="Когда все ушли").first; card.get_by_role("button",name="Изменить").click(); page.wait_for_selector("#plan-dialog[open]")
    assert page.locator("#plan-perday").is_visible(); page.fill("#plan-perday","2"); page.locator("#plan-form button.primary").click(); page.wait_for_function("!document.querySelector('#plan-dialog').open")
    assert page.evaluate("fetch('/api/plans').then(r=>r.json()).then(d=>d.plans.some(p=>p.per_day===2))")
    page.evaluate("window.__saved=window.__vacuumAsk;window.__vacuumAsk=undefined")
    card.get_by_role("button",name="Почему не сейчас?").click(); page.wait_for_selector("#ask-dialog[open]"); said=page.locator("#ask-text").inner_text(); assert "Дома кто-то есть" in said,said
    assert not page.locator("#ask-no").is_visible()
    page.screenshot(path=str(out/"v055-why.png")); page.click("#ask-yes"); page.wait_for_function("!document.querySelector('#ask-dialog').open"); page.evaluate("window.__vacuumAsk=window.__saved")
    page.screenshot(path=str(out/"v054-plans.png")); print("plans: by time with a saved clean, when everyone left; the week shows them",flush=True)

    # 4. The robot's own zones: drawn on the map, read back, removed.
    page.goto(base+"/#map"); page.wait_for_function("!document.querySelector('#rz-add').disabled"); before=page.locator("#rz-list>*").count()
    page.click("#rz-add"); page.wait_for_selector("#rect-dialog[open]"); box=page.locator("#rect-map svg").bounding_box()
    page.mouse.move(box["x"]+box["width"]*.3,box["y"]+box["height"]*.3); page.mouse.down(); page.mouse.move(box["x"]+box["width"]*.45,box["y"]+box["height"]*.45,steps=4); page.mouse.up()
    page.click("#rect-form button.primary"); page.wait_for_function("n=>document.querySelectorAll('#rz-list>*').length===n+1",arg=before)
    assert page.locator("#map-view .robot-zones .robot-zone").count()==before+1
    page.screenshot(path=str(out/"v054-map.png"),full_page=True)
    page.locator("#rz-list button").last.click(); page.wait_for_selector("dialog[open]"); page.locator("dialog[open] button:has-text('Удалить')").click()
    page.wait_for_function("n=>document.querySelectorAll('#rz-list>*').length===n",arg=before)
    page.wait_for_selector("#things-list button"); assert "Кровать" in page.locator("#things-list").inner_text() and page.locator("#map-view .robot-thing").count()==2
    print("robot zones: drawn by hand, read back from the robot, shown on the map, deleted",flush=True)

    # 5. The check-up: nothing starts until the person says they are beside the robot.
    page.goto(base+"/#robot"); page.wait_for_selector("#pass-go"); assert page.locator("#pass-go").is_disabled()
    page.locator("#pass-step input[type=checkbox]").check(); page.wait_for_function("!document.querySelector('#pass-go').disabled")
    with page.expect_response(lambda r:r.url.endswith('/check/answers')) as answer: page.click("#pass-go")
    first=answer.value.json()["checks"][0]; assert first["status"]=="verified",first
    page.wait_for_function("/Проверено [1-9]/.test(document.querySelector('#pass-count').textContent)")
    assert "не проверено" in page.locator("#pass-list").inner_text().lower()
    print("robot check-up: waits for the person, records the answer",flush=True)

    # 6. The menu, and no page wider than the phone.
    page=phone
    assert page.locator(".bottom-nav a:visible").count()==5
    for n in page.evaluate("[...document.querySelectorAll('section.page')].map(s=>s.id)"):
        page.goto(base+"/#"+n); page.wait_for_timeout(350)
        assert page.evaluate(FITS), n+" is wider than the phone"
    page.goto(base+"/#mapstudio"); page.wait_for_selector("#ms-svg .ms-shape"); page.evaluate("scrollTo(0,0)")
    top=page.locator("#ms-svg").bounding_box()["y"]; assert top<500, f"the plan is on the first screen: {top}"
    page.screenshot(path=str(out/"v054-phone-editor.png"))
    print("menu: five sections, every page fits a phone",flush=True)
    assert not errors,errors
    browser.close()
print("v0.54 checks passed")
