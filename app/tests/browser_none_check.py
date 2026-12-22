"""Run against an unconfigured instance (no VACUUM_PROVIDER): python tests/browser_none_check.py.

Checks that nothing is invented when no robot is connected and that the UI leads to the
connection steps; also exercises the custom select picker and the theme that follows the device."""
import os
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8766")
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("if(!localStorage.getItem('vacuum-onboarding'))localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("console",lambda m:errors.append(m.text) if m.type=="error" else None)
    page.goto(base)
    # First visit without a robot: the connection setup opens by itself, the tour waits.
    page.wait_for_selector("#setup-dialog[open]")
    page.keyboard.press("Escape"); page.wait_for_selector("#setup-dialog:not([open])",state="attached")
    page.wait_for_function("document.querySelector('#banner-text').textContent==='Робот не подключён'")
    assert page.locator("#robot-title").inner_text()=="Робот не подключён"
    assert page.locator("#battery").inner_text()=="—" and page.locator("#overview-rooms button").count()==0
    page.wait_for_function("document.querySelector('#overview-map').textContent.includes('после подключения')")
    assert page.locator("#ov-clean").is_disabled()
    # Both calls to action open the connection step of the wizard.
    for trigger in ("#connection-connect","#next-action"):
        page.locator(trigger).click()
        page.wait_for_selector("#setup-dialog[open]")
        page.wait_for_selector("#setup-account-form:visible")   # straight to the ECOVACS sign-in
        page.keyboard.press("Escape"); page.wait_for_selector("#setup-dialog:not([open])",state="attached")
    page.reload(); page.wait_for_timeout(1500)
    assert not page.locator("#setup-dialog").evaluate("d=>d.open"), "auto-open happens only once"
    page.goto(base+"/#diagnostics"); page.locator("#check-run").click()
    page.wait_for_selector("#check-layers .check-fix")
    assert "Подключение — Ошибка" in page.locator("#check-layers").inner_text()
    page.locator("#check-layers .check-fix").click(); page.wait_for_selector("#setup-dialog[open]")
    page.keyboard.press("Escape"); page.wait_for_selector("#setup-dialog:not([open])",state="attached")
    print("not connected: honest overview, connect buttons open the setup; connection check leads to the setup")
    page.goto(base+"#analytics")
    page.wait_for_function("document.querySelector('#session-rows').textContent.includes('после подключения')")
    assert "Нет наблюдений" in page.locator("#charge-forecast").inner_text()
    page.goto(base+"#dock"); page.wait_for_function("document.querySelector('#station-stats').textContent.length>0")
    assert page.locator("#station-source").inner_text()=="Робот не подключён"
    assert "ещё не было" in page.locator("#station-stats").text_content()
    print("analytics/station: empty states without invented values")
    page.goto(base+"#automation"); page.wait_for_timeout(500)
    assert page.locator("#rule-name").input_value()=="" and page.locator("#advanced-name").input_value()==""
    select=page.locator("#rule-condition")
    if page.evaluate("CSS.supports('appearance','base-select')"):
        select.click(); page.wait_for_function("document.querySelector('#rule-condition').matches(':open')")
        page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
        page.wait_for_function("!document.querySelector('#rule-condition').matches(':open')")
        assert select.input_value()!="idle_or_docked"
    print("custom select: keyboard picker works")
    # v0.52 (Apple HIG: Dark Mode): no theme picker in the app; the theme follows the device, live.
    page.goto(base+"#settings"); page.wait_for_timeout(500); page.evaluate("window.settingsTab('view-group')")
    assert page.locator("#theme2").count()==0 and page.locator("input[name=theme-mode]").count()==0
    page.emulate_media(color_scheme="dark"); page.wait_for_function("document.documentElement.dataset.theme==='dark'")
    page.emulate_media(color_scheme="light"); page.wait_for_function("document.documentElement.dataset.theme==='light'")
    print("theme: follows the device, no picker in the app")
    assert not errors, errors
    browser.close()
