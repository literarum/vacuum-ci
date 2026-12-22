"""v0.19 features in a real browser, against the developer simulator (VACUUM_PROVIDER=simulator, fresh DB).

Layered connection check, quiet hours (settings + schedule notice), the cleaning ETA note
and the offline shell (the page opens without the network and says the server is down)."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("if(!localStorage.getItem('vacuum-onboarding'))localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#diagnostics"); page.wait_for_function("document.querySelector('#status').textContent!=='—'")
    page.locator("#check-run").click()
    page.wait_for_function("document.querySelectorAll('#check-layers li').length>=5")
    text=page.locator("#check-layers").inner_text()
    assert "Сервер Vacuum — Готово" in text and "симулятор" in text and "Робот — Готово" in text, text
    assert "замечание" in page.locator("#check-summary").inner_text()
    page.screenshot(path=str(out/"v019-check.png"))
    print("diagnostics: layered check explains every link",flush=True)
    # Start from known settings even when an earlier run left windows behind.
    page.evaluate("fetch('/api/quiet-hours',{method:'PUT',headers:{'Content-Type':'application/json','X-Vacuum-Client':'1'},body:JSON.stringify({enabled:false,windows:[{start:'22:00',end:'08:00',weekdays:[0,1,2,3,4,5,6]}],defer:false,timezone:'UTC'})}).then(r=>r.status)")
    page.goto(base+"/#settings"); page.evaluate("localStorage.setItem('vacuum.settings.tab','quiet-group')"); page.reload(); page.wait_for_selector(".quiet-window")
    page.locator("#quiet-enabled").check()
    first=page.locator(".quiet-window").first
    first.locator(".q-start").fill(""); first.locator(".q-start").type("0000"); first.locator(".q-end").fill(""); first.locator(".q-end").type("0")
    first.locator(".q-end").blur()
    assert first.locator(".q-start").input_value()=="00:00" and first.locator(".q-end").input_value()=="00:00"   # 24 h, no AM/PM
    page.locator("#quiet-add").click()
    second=page.locator(".quiet-window").nth(1)
    second.locator(".q-start").fill("13:00"); second.locator(".q-end").fill("15:00")
    page.locator("#quiet-defer").check()
    page.locator("#quiet-save").click()
    page.wait_for_function("document.querySelector('#quiet-status').textContent.includes('Сейчас тихие часы')")
    page.locator("#quiet-group").screenshot(path=str(out/"v019-quiet.png"))
    page.reload(); page.wait_for_function("document.querySelector('#quiet-enabled').checked&&document.querySelectorAll('.quiet-window').length===2")
    assert page.locator("#quiet-defer").is_checked()
    page.goto(base+"/#schedule"); page.wait_for_selector("#schedule-quiet:not([hidden])")
    assert "00:00–00:00" in page.locator("#schedule-quiet").inner_text() and "переносятся" in page.locator("#schedule-quiet").inner_text()
    page.locator("#schedule-name").fill("Проверка тихих часов"); page.locator("#schedule-at").fill(""); page.locator("#schedule-at").type("1730")
    assert page.locator("#schedule-at").input_value()=="17:30"
    page.locator("#schedule-form button[type=submit], #schedule-form .primary").first.click()
    page.wait_for_selector("#schedules .quiet-warn")
    assert "тихие часы" in page.locator("#schedules .quiet-warn").first.inner_text()
    page.once("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.locator("#schedules .item",has_text="Проверка тихих часов").locator("button",has_text="Удалить").click()
    page.wait_for_function("![...document.querySelectorAll('#schedules .item')].some(i=>i.textContent.includes('Проверка тихих часов'))")
    page.goto(base+"/#settings"); page.evaluate("localStorage.setItem('vacuum.settings.tab','quiet-group')"); page.reload(); page.wait_for_selector(".quiet-window")   # hash-only navigation would race the re-render
    page.locator("#quiet-enabled").uncheck(); page.locator("#quiet-save").click()
    page.wait_for_function("document.querySelector('#quiet-status').textContent.includes('Выключены')")
    print("quiet hours: 24 h fields, two windows, defer, persisted, schedule conflict shown, switched off",flush=True)
    page.goto(base+"/#overview"); page.wait_for_function("document.querySelector('#status').textContent!=='—'")
    if page.locator("#status").inner_text()!="Уборка":
        page.wait_for_function("!document.querySelector('#ov-clean').disabled"); page.locator("#ov-clean").click()
    page.wait_for_function("document.querySelector('#duration-note').textContent.includes('Оценка окончания')||document.querySelector('#duration-note').textContent.includes('оценка')",timeout=20000)
    print("overview: ETA note honest without history ->",page.locator("#duration-note").inner_text(),flush=True)
    # Offline shell: the worker is registered on a secure origin (localhost), then the network goes away.
    page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
    page.reload(); page.wait_for_function("navigator.serviceWorker.controller!==null")
    context.set_offline(True)
    page.reload(); page.wait_for_function("document.querySelector('#banner-text').textContent.includes('Сервер Vacuum недоступен')",timeout=15000)
    assert page.locator("#nav").is_visible()
    page.screenshot(path=str(out/"v019-offline.png"))
    context.set_offline(False)
    print("offline shell: interface opens and says the server is unavailable",flush=True)
    assert not errors, errors
    browser.close()
