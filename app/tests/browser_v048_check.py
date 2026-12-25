"""v0.48 in a real browser: every action lives in one place. The Pult's «Робот» tab has the robot's
settings and spot cleaning, no third room list and no pause/stop/dock; the Overview control bar keeps
only the start buttons; on the dock page the quick actions do not repeat the station buttons; a
cleaning program can be launched (no «simulator only»). Screenshots: desktop and phone."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)

def visible(page,sel):
    return page.evaluate("s=>[...document.querySelectorAll(s)].filter(b=>!b.hidden&&b.offsetParent).map(b=>b.dataset.action||b.id)",sel)

with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))

    # 1. Overview: only the start buttons; pause/stop/dock are the quick actions' job
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
    page.wait_for_function("document.querySelector('#qb-text').textContent.includes('%')",timeout=15000)
    acts=visible(page,"#overview [data-action]")
    assert not {"pause","resume","stop","dock","cancel_dock"}&set(acts), acts
    print("Overview: no pause/stop/dock of its own",flush=True)

    # 2. dock page: the quick actions do not repeat the station buttons
    assert not {"empty","wash","dry"}&set(visible(page,"#quickbar [data-action]"))   # v0.54: they live on «Станция» alone
    page.goto(base+"/#dock"); page.wait_for_timeout(600)
    qb=visible(page,"#quickbar [data-action]"); dock=visible(page,"#dock [data-action]")
    assert not {"empty","wash","dry"}&set(qb), qb
    assert {"empty","wash","dry"}<=set(dock), dock
    assert not {"dock","cancel_dock","stop"}&set(dock), dock
    assert page.locator("#station-refresh").is_hidden()          # one «Обновить», in the top bar
    with page.expect_request(lambda r:"/api/station" in r.url,timeout=10000): page.locator("#refresh").click()
    page.screenshot(path=str(out/"v048-dock.png"))
    print("dock page: station buttons once (on the page), not again in the quick actions",flush=True)

    # 3. Pult «Робот»: settings + spot, nothing that lives elsewhere
    page.goto(base+"/#control"); page.locator("#ctl-tab-clean").click()
    assert page.locator("#ctl-tab-clean").inner_text().strip()=="Робот"
    pane=visible(page,"#ctl-clean [data-action]")
    assert pane==["spot"], pane
    assert page.locator("#ctl-clean .room-check").count()==0
    for f in ("#power","#water","#mode"): assert page.locator(f).is_visible(), f
    assert not page.locator("#ctl-clean [data-setting]:not([hidden])").count()     # v0.49: no «Применить» at all
    with page.expect_request(lambda r:"/api/commands" in r.url and r.method=="POST" and '"water"' in (r.post_data or ""),timeout=10000):
        page.select_option("#water","3")                                          # the pick itself is sent
    assert page.locator("#ctl-clean [data-setting=water]").is_hidden()
    page.locator("#ctl-clean").screenshot(path=str(out/"v048-robot-tab.png"))
    print("Pult «Робот»: power, water, mode, spot; a pick is sent at once",flush=True)

    # 4. a cleaning program can be launched
    page.goto(base+"/#composer"); page.wait_for_timeout(800)
    body=page.locator("#composer").inner_text()
    assert "симулятор" not in body.lower(), body[:400]
    print("programs: no «simulator only»",flush=True)

    # 5. phone
    page.set_viewport_size({"width":390,"height":844})
    for h in ("control","dock"):
        page.goto(base+"/#"+h); page.wait_for_timeout(700)
        if h=="control": page.locator("#ctl-tab-clean").click()
        over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
        assert over<=1, (h,over)
        page.screenshot(path=str(out/f"v048-{h}-mobile.png"),full_page=True)
    assert not errors, errors
    print("phone width fits; no page errors",flush=True)
    browser.close()
