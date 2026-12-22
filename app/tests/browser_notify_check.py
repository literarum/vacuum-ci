"""Real settings and delivery to a local, disposable MQTT peer. No external sends."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
from mqtt_peer import broker

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":390,"height":844})
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.goto(base+"/#settings")
    page.click('[data-jump="settings-connection"]')
    page.wait_for_selector("#notify-mqtt summary",timeout=6000)
    page.click("#notify-mqtt summary")
    assert page.is_checked("#mqtt-tls")
    with broker() as (port,event):
        page.fill("#mqtt-host","127.0.0.1")
        page.fill("#mqtt-port",str(port))
        page.uncheck("#mqtt-tls")
        page.fill("#mqtt-topic","vacuum/#")
        page.click("#mqtt-save")
        page.wait_for_selector("#mqtt-state:has-text('Проверьте')")
        page.fill("#mqtt-topic","kitchen/test")
        page.locator("#mqtt-topic").press("Enter")
        page.wait_for_selector("#mqtt-test")
        page.click("#mqtt-test")
        page.wait_for_selector("#mqtt-state:has-text('подтверждено')")
        topic,data=event.result(timeout=5)
        assert topic=="kitchen/test" and data["kind"]=="test"
        print("Real local MQTT delivery via UI OK",flush=True)
    page.reload()
    page.click('[data-jump="settings-connection"]')
    page.locator("#notify-mqtt").evaluate("d=>d.open=true")
    page.wait_for_selector("#mqtt-test")
    assert page.input_value("#mqtt-host")==""
    page.click("#mqtt-test")
    page.wait_for_selector("#mqtt-state:has-text('Нет подтверждения')")
    page.click("#mqtt-clear")
    page.wait_for_selector("#mqtt-state:has-text('Выключено')")
    assert not page.is_visible("#mqtt-test")
    page.click("#notify-telegram summary")
    assert page.get_attribute("#telegram-token","type")=="password"
    assert not page.is_visible("#telegram-test")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#notify-telegram").screenshot(path=str(out/"notifications.png"))
    assert not errors,errors
    print("Invalid topic, reload, unavailable broker, removal and mobile layout OK",flush=True)
    context.close()
    browser.close()
