"""v0.50 in a real browser — less text, more intuition (Apple HIG Writing and Onboarding).
Checks: the welcome has three short steps and the ECOVACS HOME comparison is folded; Diagnostics
leads with one verdict and opens the system list only on request; the map, schedule and dock pages
show no paragraph longer than 14 words outside a fold; the phone fits. Screenshots of each."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
INIT="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))"
LONG="""n=>[...document.getElementById(n).querySelectorAll('p')].filter(p=>p.offsetParent&&!p.closest('details:not([open])')&&!p.closest('details'))
  .map(p=>p.innerText.trim()).filter(t=>t.split(/\\s+/).length>14)"""

with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script(INIT)
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))

    # 1. welcome: three steps, comparison folded
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
    page.evaluate("window.onboarding.openWizard()"); page.wait_for_selector("#guide-dialog[open]")
    assert page.locator("#guide-step-label").inner_text()=="Шаг 1 из 3"
    assert page.locator("#guide-dialog table.compare").is_hidden()
    page.locator("#guide-dialog details.ob-compare summary").click()
    assert page.locator("#guide-dialog table.compare").is_visible()
    page.locator("#guide-dialog details.ob-compare summary").click()
    page.locator("#guide-dialog").screenshot(path=str(out/"v050-welcome.png"))
    page.locator("#guide-close").click(); page.wait_for_function("!document.querySelector('#guide-dialog').open")
    print("welcome: three steps, the comparison folded",flush=True)

    # 2. diagnostics: one verdict, the list on request
    page.goto(base+"/#diagnostics"); page.wait_for_function("document.querySelector('#systems-channel').textContent==='Всё в порядке'",timeout=15000)
    assert not page.locator("#systems-more").evaluate("d=>d.open") and page.locator("#systems li").first.is_hidden()
    page.locator("#systems-more summary").click(); assert page.locator("#systems li").first.is_visible()
    page.locator("#systems-panel").screenshot(path=str(out/"v050-diagnostics.png"))
    print("diagnostics: «Всё в порядке», the list folds",flush=True)

    # 3. short copy on everyday pages
    for name in ("overview","map","control","dock","schedule","history","maintenance","diagnostics","settings"):
        page.goto(base+"/#"+name); page.wait_for_timeout(700)
        long=page.evaluate(LONG,name)
        assert not long,(name,long)
    page.goto(base+"/#map"); page.wait_for_timeout(500)
    page.screenshot(path=str(out/"v050-map.png"))
    print("everyday pages: no paragraph over 14 words outside a fold",flush=True)

    # 4. phone
    page.set_viewport_size({"width":390,"height":844})
    for name in ("overview","dock","diagnostics"):
        page.goto(base+"/#"+name); page.wait_for_timeout(600)
        assert page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")<=1, name
    page.screenshot(path=str(out/"v050-phone-diagnostics.png"))
    assert not errors, errors
    print("phone fits; no page errors",flush=True)
    browser.close()
