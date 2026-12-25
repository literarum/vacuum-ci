"""«На телефоне» (v0.34): Vacuum on another device in the same network, end to end.

Started by tests/browser_run.py with VACUUM_LAN_BIND=127.0.0.1, so the «other devices» listener
is real but stays on this machine. The computer turns access on and sees the address, a QR code
and a code; a phone opens the listener's address, is asked for the code (no password exists),
a wrong code is explained, the right one signs it in; the link from the QR code signs another
phone in without typing; turning access off signs them out. Rounded windows: no scrollbar may
stick out of a dialog (v0.34 scrollbar fix)."""
import os, re
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8767")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
CLOSE="document.querySelectorAll('dialog[open]').forEach(d=>d.close())"
with sync_playwright() as pw:
    browser=launch(pw)
    pc=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True).new_page(); errors=[]
    pc.on("pageerror",lambda e:errors.append(str(e)))
    pc.goto(base); pc.wait_for_timeout(800); pc.evaluate(CLOSE)
    pc.goto(base+"#settings"); pc.wait_for_timeout(500); pc.evaluate("window.settingsTab('settings-connection')")   # v0.49: one place, Settings → Connection
    pc.locator("[data-devices]").last.click()
    pc.wait_for_selector("#devices-dialog[open]")
    pc.wait_for_function("document.querySelector('#devices-status').textContent.trim()")
    assert "Выключено" in pc.locator("#devices-status").inner_text() and pc.locator("#devices-on").is_hidden()
    pc.click("#devices-enabled")
    pc.wait_for_selector("#devices-on:not([hidden])",timeout=10000)
    code=re.sub(r"\D","",pc.locator("#devices-code").inner_text()); assert len(code)==6
    url=pc.locator("#devices-url").inner_text(); assert re.fullmatch(r"http://[\d.]+:\d+/",url),url
    assert pc.locator("#devices-qr path").get_attribute("d").startswith("M")
    assert pc.locator("#devices-left").inner_text().startswith("Действует ещё")
    pc.screenshot(path=str(out/"devices-1-computer.png"))
    port=pc.evaluate("fetch('/api/lan').then(r=>r.json()).then(d=>d.port)")
    lan=f"http://127.0.0.1:{port}/"       # the listener; on a real network the address shown above
    print("computer: access on, address, QR code and code shown")

    def phone_page():
        ctx=browser.new_context(**pw.devices["iPhone 13"],bypass_csp=True); p=ctx.new_page()
        p.on("pageerror",lambda e:errors.append(str(e))); return p
    phone=phone_page()
    phone.goto(lan)
    phone.wait_for_selector("#login[open]")
    assert phone.locator("#pair-box").is_visible() and phone.locator("#password-box").is_hidden(), "no password exists: the code is the way in"
    assert phone.locator("#reset-box").is_hidden()
    phone.screenshot(path=str(out/"devices-2-phone-code.png"))
    wrong=f"{(int(code)+1)%10**6:06d}"
    phone.fill("#pair-code",wrong)
    phone.wait_for_function("document.getElementById('login-error').textContent.includes('Код не подошёл')")
    phone.fill("#pair-code","")
    phone.locator("#pair-code").press_sequentially(code)       # six digits submit by themselves
    phone.wait_for_function("!document.getElementById('login').open",timeout=10000)
    phone.wait_for_function("document.getElementById('banner-text').textContent.length>0")
    assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth"), "no horizontal scrolling on a phone"
    assert phone.locator("#side-quit").count()==0, "turning Vacuum off stays on the computer"
    phone.evaluate(CLOSE); phone.evaluate("window.vacuumDevices.open()")
    phone.wait_for_selector("#devices-remote:not([hidden])")
    assert phone.locator("#devices-local").is_hidden() and "главном экране" in phone.locator("#devices-remote").inner_text()
    phone.screenshot(path=str(out/"devices-3-phone-signed-in.png"))
    print("phone: asked for the code, wrong code explained, right code signs in")

    # The QR code's link: signed in without typing, the code does not stay in the address bar.
    second=phone_page()
    second.goto(lan+"#pair="+code)
    second.wait_for_function("document.getElementById('banner-text').textContent.length>0")
    second.wait_for_timeout(500)
    assert not second.locator("#login").evaluate("d=>d.open") and "pair" not in second.url
    print("QR link: signed in without typing")

    # v0.56: a code «только уборку»: the family's phone has two sections and is never refused anything it shows.
    pc.select_option("#devices-role","home"); pc.wait_for_function("c=>document.getElementById('devices-code').textContent.replace(/\\D/g,'')!==c",arg=code)
    third=phone_page(); refused=[]; third.on("response",lambda r:refused.append(r.url) if r.status==403 else None)
    third.goto(lan+"#pair="+re.sub(r"\D","",pc.locator("#devices-code").inner_text())); third.wait_for_selector("html.family-device"); third.wait_for_timeout(1500); third.evaluate(CLOSE)
    assert third.locator(".bottom-nav a:visible").all_inner_texts()==["Дом","Уборки"]
    third.screenshot(path=str(out/"devices-4-family.png"))
    third.locator(".bottom-nav a:visible").nth(1).click(); third.wait_for_selector("#recipes:not([hidden]) [data-recipe-start]"); assert third.locator("#recipe-new").is_hidden() and third.get_by_role("button",name="Запланировать").count()==0
    leads="[...document.querySelectorAll('main a[href^=\"#\"]')].filter(a=>a.offsetParent&&!['#overview','#recipes'].includes(a.hash)).map(a=>a.hash)"
    assert not third.evaluate(leads),third.evaluate(leads)
    third.locator(".bottom-nav a:visible").first.click(); third.locator("#overview .room-chips button, #overview-rooms button").first.click()
    for hidden in ("#here-settings","#home-save","#recent","#ov-repeat"): assert third.locator(hidden).is_hidden(),hidden
    third.click("#ov-clean"); third.wait_for_function("current.state.status==='cleaning'"); third.locator('#quickbar [data-action="stop"]').click(); third.wait_for_function("current.state.status!=='cleaning'")
    third.goto(lan+"#settings"); third.wait_for_timeout(600); assert third.locator("#settings").is_hidden() and third.locator("#overview").is_visible() and not third.evaluate(leads),third.evaluate(leads)
    third.wait_for_timeout(5000); assert not refused,refused
    third.click("#menu-toggle"); assert third.locator("#nav a:visible").count()==2; third.click("#family-logout"); third.wait_for_selector("#login[open]")
    print("family phone: cleaning only")

    # The computer lists the phones; turning access off signs them out.
    pc.evaluate(CLOSE); pc.goto(base+"#settings"); pc.wait_for_timeout(600); pc.evaluate("window.settingsTab('sessions-group')")
    pc.click("#refresh"); pc.wait_for_timeout(800)      # v0.48: the top-bar button reloads the page's panels
    assert pc.locator("#sessions-list li").count()>=2
    pc.evaluate("window.settingsTab('settings-connection')")
    pc.locator("[data-devices]").last.click(); pc.wait_for_selector("#devices-dialog[open]")
    pc.click("#devices-enabled"); pc.wait_for_selector("#devices-on[hidden]",state="attached",timeout=10000)
    try:
        second.evaluate("fetch('/api/state')"); ok=False
    except Exception: ok=True
    assert ok, "the listener is gone"
    print("off: the phones are signed out and the address no longer answers")

    # Rounded windows: a scrollbar stays inside the window's corners (no arrows at its edges).
    pc.set_viewport_size({"width":1100,"height":520}); pc.evaluate(CLOSE); pc.evaluate("window.vacuumDevices.open()"); pc.wait_for_timeout(400)
    style=pc.evaluate("""()=>{const d=document.getElementById('devices-dialog');
      return {scrolls:d.scrollHeight>d.clientHeight,margin:getComputedStyle(d,'::-webkit-scrollbar-track').marginTop,
              button:getComputedStyle(d,'::-webkit-scrollbar-button').display}}""")
    assert style["scrolls"] and style["margin"]=="26px" and style["button"]=="none",style
    pc.screenshot(path=str(out/"devices-4-scrollbar.png"))
    print("dialog scrollbar inside the rounded corners")
    assert not errors,errors
    browser.close()
