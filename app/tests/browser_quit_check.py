"""«Завершить работу и выйти» (v0.34.1), end to end against a real server.

The button sits at the bottom of the sidebar (an icon in the narrow rail) and in Settings; it asks
once in a styled window, explains a running program (second confirmation), then stops the server
for real: the page waits until the server no longer answers and shows the last page. On a device
signed in over the network the button does not exist (quitting stays on the computer)."""
import os, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8767")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
CLOSE="document.querySelectorAll('dialog[open]').forEach(d=>d.close())"
def alive():
    try:
        with urllib.request.urlopen(base+"/api/health",timeout=2) as r: return r.status==200
    except OSError: return False
with sync_playwright() as pw:
    browser=launch(pw); errors=[]
    page=browser.new_context(viewport={"width":1440,"height":900},bypass_csp=True).new_page()
    page.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))")
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base); page.wait_for_timeout(800); page.evaluate(CLOSE)
    b=page.locator("#side-quit")
    assert b.is_visible() and "Завершить работу и выйти" in b.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert b.evaluate("e=>e.scrollWidth<=e.clientWidth"), "the whole label fits in the sidebar"
    # The narrow rail keeps the button as an icon with its name for screen readers.
    page.set_viewport_size({"width":1100,"height":800}); page.wait_for_timeout(200)
    box=b.bounding_box(); assert b.is_visible() and box["width"]<=56, box
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.set_viewport_size({"width":1440,"height":900})
    # Settings has the same button.
    page.goto(base+"#settings"); page.wait_for_timeout(500); page.evaluate("window.settingsTab('settings-update')")
    assert page.locator("#vacuum-quit").inner_text()=="Завершить и выйти"
    # Cancel changes nothing.
    page.click("#side-quit"); page.wait_for_selector("#quit-dialog[open]")
    page.screenshot(path=str(out/"quit-1-confirm.png"))
    page.click("#quit-cancel"); page.wait_for_timeout(200)
    assert not page.locator("#quit-dialog").evaluate("d=>d.open") and alive()
    # A running program: explained, and the button asks once more.
    page.route("**/api/system/quit",lambda r:r.fulfill(status=409,content_type="application/json",
               body='{"detail":"A program or manual drive is running: finish it or quit anyway"}'))
    page.click("#vacuum-quit"); page.wait_for_selector("#quit-dialog[open]")
    page.click("#quit-go"); page.wait_for_selector("#quit-busy:not([hidden])")
    assert page.locator("#quit-go").inner_text()=="Завершить всё равно" and "Начатая уборка продолжится" in page.locator("#quit-busy").inner_text()
    page.screenshot(path=str(out/"quit-2-busy.png"))
    page.unroute("**/api/system/quit")
    sent=[]
    page.on("request",lambda r:sent.append(r.post_data) if r.url.endswith("/api/system/quit") else None)
    page.click("#quit-go")
    page.wait_for_selector(".quit-page",timeout=60000)
    assert sent and '"force":true' in sent[0], sent
    assert "Vacuum выключен" in page.locator(".quit-page h1").inner_text()
    assert not alive(), "the server really stopped"
    page.screenshot(path=str(out/"quit-3-done.png"))
    page.click("#quit-close"); page.wait_for_timeout(500)
    assert "закройте её" in page.locator("#quit-hint").inner_text() or page.is_closed()
    print("quit: confirm, program warning, server stopped, last page")
    assert not errors,errors
    browser.close()
