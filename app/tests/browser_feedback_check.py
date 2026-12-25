"""Simulator with one explicit refusal and one accepted command without motion."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":390,"height":844},accept_downloads=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.goto(base+"/#overview")
    page.wait_for_selector("#ov-clean:enabled")
    page.click("#ov-clean")
    page.wait_for_selector("#notice:has-text('Проверьте бак')",timeout=5000)
    page.wait_for_selector("#ov-clean:enabled")
    page.click("#ov-clean")
    page.wait_for_selector("#robot-reply:has-text('Ждём')",timeout=6000)
    assert page.is_disabled("#ov-clean")
    stop=page.locator('#quickbar [data-action="stop"]')
    assert stop.is_visible() and stop.is_enabled()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert stop.evaluate("""button=>{
        const r=button.getBoundingClientRect();
        return button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
    }""")
    page.screenshot(path=str(out/"waiting.png"))
    page.reload()
    page.wait_for_selector("#robot-reply:has-text('Запуск не подтверждён')",timeout=18000)
    assert page.is_disabled("#ov-clean")
    assert "сек" in page.inner_text("#start-wait")
    assert page.locator("#robot-reply").bounding_box()["height"]<265
    page.screenshot(path=str(out/"unconfirmed.png"))
    page.locator("#section-tabs a[href='#control']").click()
    page.wait_for_selector("#drive-panel:visible")
    page.wait_for_selector("#drive-state:has-text('Только в симуляторе')")
    assert page.is_disabled('[data-drive="forward"]'), "Manual drive available while cleaning start unresolved"
    assert "Запуск уборки не подтверждён" in page.inner_text("#drive-hint")
    assert page.is_enabled("#remote-stop") and stop.is_enabled()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.screenshot(path=str(out/"drive-pending.png"))
    page.locator("[data-bottom=home]").click()
    page.wait_for_selector("#ov-clean:visible")
    # The pending label appears immediately, before the server records the command.
    with page.expect_response(lambda r:r.url.endswith("/api/commands") and r.request.method=="POST") as reply:
        stop.click()
    assert reply.value.ok and reply.value.request.post_data_json["action"]=="stop"
    page.wait_for_selector("#robot-reply:has-text('останов')",timeout=6000)
    actions=[x["action"] for x in page.request.get(base+"/api/history").json()["commands"]]
    assert actions.count("start")==2 and actions.count("stop")==1,actions
    print("Refusal, no duplicate, pending after reload, stop reachable on mobile OK",flush=True)
    page.goto(base+"/#schedule")
    page.fill("#schedule-name","Утренняя уборка")
    page.click("#schedule-form button.primary")
    page.get_by_text("Утренняя уборка",exact=True).wait_for()
    with page.expect_download() as download:
        page.click("#calendar-export")
    content=download.value.path().read_bytes()
    assert "Утренняя уборка".encode() in content and b"BEGIN:VEVENT" in content
    print("Calendar download OK",flush=True)
    page.goto(base+"/#overview")
    page.wait_for_selector("#quickbar")
    page.evaluate("""async ()=>{
        syncLive();
        window.lastGood=await (await fetch('/api/state')).text();
    }""")
    context.set_offline(True)
    page.click("#refresh")
    page.wait_for_selector("#qb-text:has-text('Нет связи')",timeout=8000)
    assert page.is_disabled("#ov-clean")
    assert "Последние данные" in page.inner_text("#observed")
    # A buffered state event cannot confirm that HTTP commands work again.
    page.evaluate("""()=>liveStream.dispatchEvent(new MessageEvent("state",{data:window.lastGood}))""")
    assert page.is_visible("#connection-retry"), "Buffered state hid the reconnect action"
    assert page.is_disabled("#ov-clean")
    # Retry is only visible during the outage. Reconnection itself refreshes state.
    with page.expect_event("requestfailed",predicate=lambda r:r.url.endswith("/api/state"),timeout=8000):
        page.click("#connection-retry")
    assert page.is_disabled("#ov-clean")
    with page.expect_response(lambda r:r.url.endswith("/api/state") and r.ok,timeout=10000):
        context.set_offline(False)
    page.wait_for_selector("#connection-retry",state="hidden")
    page.wait_for_selector("#qb-text:has-text('На станции')",timeout=10000)
    assert len(page.request.get(base+"/api/history").json()["commands"])==3
    print("Offline state identified, controls blocked, no replay on reconnect",flush=True)
    assert not errors,errors
    context.close()
    browser.close()
