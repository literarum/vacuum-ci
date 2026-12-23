"""v0.20 diagnostics and security UI in a real browser, against the demo server.

Per-step latency, connection history, redacted report download, keychain option shown on
this computer, sessions block hidden without a password."""
import json, os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch, wait_until
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True,accept_downloads=True)
    context.add_init_script("if(!localStorage.getItem('vacuum-onboarding'))localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#diagnostics"); wait_until(page, "document.querySelector('#status').textContent!=='—'")
    wait_until(page, "document.querySelectorAll('#uptime div').length===2")
    assert "За 24 часа" in page.locator("#uptime").inner_text()
    page.locator("#check-run").click()
    wait_until(page, "document.querySelectorAll('#check-layers li').length>=5")
    assert page.locator("#check-layers .latency").count()>=2 and "мс" in page.locator("#check-layers .latency").first.inner_text()
    focused=page.evaluate("document.activeElement.closest('#check-layers li')?.className||''")
    assert focused in ("warn","fail"), focused                      # focus moved to the first problem
    with page.expect_download() as d: page.locator("#report-download").click()
    path=d.value.path(); data=json.loads(Path(path).read_text(encoding="utf-8"))
    assert d.value.suggested_filename.startswith("vacuum-report-") and data["provider"]=="simulator" and data["check"]["layers"]
    page.locator("#diagnostics").screenshot(path=str(out/"v020-diagnostics.png"))
    print("diagnostics: latency per step, focus on first problem, history, report",flush=True)
    page.goto(base+"/#settings"); page.evaluate("localStorage.setItem('vacuum.settings.tab','sessions-group')"); page.reload(); page.wait_for_selector("#secret-group:not([hidden])")
    assert "Сейчас:" in page.locator("#secret-status").inner_text()
    assert page.locator("#sessions-box").is_hidden()            # demo without a password
    page.locator("#secret-group").screenshot(path=str(out/"v020-secrets.png"))
    print("settings: keychain option on this computer; sessions hidden without password",flush=True)
    # History filter (#35): only events of the chosen type, with counts in the list.
    page.goto(base+"/#history"); wait_until(page, "document.querySelectorAll('#event-kind option').length>2")
    page.locator("#event-kind").select_option(index=1)
    title=page.locator("#event-kind option:checked").inner_text().rsplit(" (",1)[0]
    wait_until(page, "t=>{const items=[...document.querySelectorAll('#event-history > *')];return items.length>0&&items.every(i=>i.textContent.includes(t))}",arg=title)
    print("history: filter by type ->",page.locator("#event-kind option:checked").inner_text(),flush=True)
    # Consumables (#48): demo values are labelled as demo.
    page.goto(base+"/#maintenance"); page.wait_for_selector("#consumables li meter")
    assert page.locator("#consumables li").count()==3 and "симулятор" in page.locator("#consumables-note").inner_text()
    assert page.locator("#consumables li.replace").count()==1
    page.locator("#maintenance").screenshot(path=str(out/"v020-consumables.png"))
    print("maintenance: consumables with levels",flush=True)
    # Update notice (#38): the server reports another version than the page was loaded with.
    page.goto(base+"/#overview")
    wait_until(page, "document.querySelector('#status').textContent!=='—' && !refreshing")
    # Hold the first real response until the next click. WebKit may report a
    # request before its route callback, so synchronise at the fetch boundary.
    page.evaluate("""() => {
        const original = window.fetch;
        const probe = window.refreshProbe = {reads: 0, held: false, original};
        window.fetch = async (...args) => {
            const response = await original(...args);
            if (new URL(response.url).pathname !== '/api/state') return response;
            if (++probe.reads === 1) {
                await new Promise(resolve => { probe.release = resolve; probe.held = true; });
                return response;
            }
            const data = await response.json();
            return new Response(JSON.stringify({...data, version: '99.0.0'}), {
                status: response.status, headers: {'Content-Type': 'application/json'}
            });
        };
    }""")
    try:
        page.locator("#refresh").click()
        wait_until(page, "window.refreshProbe.held")
        page.locator("#refresh").click()
        assert page.evaluate("window.refreshProbe.reads") == 1
        page.evaluate("window.refreshProbe.release()")
        page.wait_for_selector("#update-notice:not([hidden])",timeout=30000)
        assert page.evaluate("window.refreshProbe.reads") >= 2
        assert "99.0.0" in page.locator("#update-text").inner_text()
    finally:
        page.evaluate("() => {window.fetch=window.refreshProbe.original; delete window.refreshProbe}")
    print("update notice: shown when the server version changes",flush=True)
    # Restore (#49): a downloaded backup is checked, opened as a new database, automation off.
    page.goto(base+"/#settings"); page.evaluate("localStorage.setItem('vacuum.settings.tab','settings-backup')"); page.reload(); page.wait_for_selector("#restore-box:not([hidden])")
    with page.expect_download() as d: page.locator("#system-backup").click()
    backup=d.value.path()
    page.locator("#restore-file").set_input_files(str(backup))
    page.once("dialog",lambda dlg:dlg.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.locator("#restore-run").click()
    wait_until(page, "document.querySelector('#restore-status').textContent.startsWith('Готово')",timeout=30000)
    print("restore:",page.locator("#restore-status").inner_text(),flush=True)
    page.wait_for_load_state("load"); page.wait_for_timeout(3500)
    # Mobile (#33): the new blocks fit a 390 px screen without sideways scrolling.
    mobile=browser.new_context(viewport={"width":390,"height":844},is_mobile=True,has_touch=True,bypass_csp=True)
    mobile.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    m=mobile.new_page(); m.on("pageerror",lambda e:errors.append(str(e)))
    for hash_,ready in (("settings","#quiet-windows .quiet-window"),("diagnostics","#uptime div"),("history","#event-kind option"),("maintenance","#consumables li")):
        m.goto(base+"/#"+hash_); m.wait_for_selector(ready,state="attached")
        m.wait_for_timeout(400)
        over=m.evaluate("document.documentElement.scrollWidth-window.innerWidth")
        assert over<=1, (hash_,over)
        m.screenshot(path=str(out/f"v020-mobile-{hash_}.png"),full_page=True)
    print("mobile: settings, diagnostics, history, maintenance fit 390 px",flush=True)
    assert not errors, errors
    browser.close()
