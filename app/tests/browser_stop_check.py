"""Delay replies after dispatch. State updates and robot commands still use the live test server."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":390,"height":844})
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#overview")
    page.wait_for_selector("#ov-clean:enabled")
    page.evaluate("""() => {
        const original = window.fetch;
        const held = window.held = {};
        window.fetch = async (...args) => {
            const response = await original(...args);
            if (args[0] !== "/api/commands") return response;
            const action = JSON.parse(args[1].body).action;
            if (action === "start" || action === "stop") {
                document.body.setAttribute("data-held-"+action, "1");
                await new Promise(resolve => held[action] = resolve);
                delete held[action];
                document.body.removeAttribute("data-held-"+action);
            }
            return response;
        };
    }""")
    stop=page.locator('#quickbar [data-action="stop"]')
    for release_start_first in (True, False):
        page.click("#ov-clean")
        page.wait_for_selector("body[data-held-start]")
        page.wait_for_selector("#qb-text:has-text('Уборка')")
        assert stop.is_visible() and stop.is_enabled(), "Stop blocked while waiting for the start reply"
        assert page.locator('#quickbar [data-action="pause"]').is_disabled()
        if release_start_first:
            stop.press("Enter")
        else:
            page.locator("[data-bottom=control]").click()
            page.wait_for_selector("#remote-stop:enabled")
            # Stop is available before the drive capability read completes.
            page.wait_for_selector("#drive-state:has-text('Только в симуляторе')")
            assert page.is_disabled('[data-drive="forward"]')
            assert "Робот занят" in page.inner_text("#drive-hint")
            page.locator("#remote-stop").press("Enter")
        page.wait_for_selector("body[data-held-stop]")
        assert page.request.get(base+"/api/state").json()["state"]["status"]=="idle"
        assert stop.is_disabled()
        assert page.is_disabled("#remote-stop"), "Stop can be repeated from remote control"
        page.wait_for_selector("#qb-text:has-text('Ждём подтверждения остановки')")
        assert "Остановка запрошена" in page.inner_text("#next-action-title")
        assert page.locator("#qb-text").evaluate("""e=>{
            const r=e.getBoundingClientRect();
            return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight;
        }""")
        if release_start_first:
            page.evaluate("held.start()")
            page.wait_for_selector("body[data-held-start]",state="detached")
            page.wait_for_selector("#robot-reply:has-text('остановки')")
            page.wait_for_selector("#ov-clean:has-text('Начать уборку здесь')")
            assert page.is_disabled("#ov-clean") and stop.is_disabled()
            page.screenshot(path=str(out/"waiting-for-stop.png"))
        page.evaluate("held.stop()")
        page.wait_for_selector("#notice:has-text('Робот остановлен')")
        if not release_start_first:
            page.evaluate("held.start()")
            page.wait_for_selector("body[data-held-start]",state="detached")
            assert "Робот остановлен" in page.inner_text("#notice")
            page.wait_for_selector("#remote-stop:enabled")
            assert stop.is_disabled()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if release_start_first:
            page.click('#quickbar [data-action="dock"]')
            page.wait_for_selector("#qb-text:has-text('На станции')")
            page.wait_for_selector("#ov-clean:enabled")
    actions=[r["action"] for r in page.request.get(base+"/api/history").json()["commands"]]
    assert actions.count("start")==2 and actions.count("stop")==2,actions
    assert not errors,errors
    print("Stop while start reply delayed: both orders, no duplicates, mobile layout OK",flush=True)
    context.close()
    browser.close()
