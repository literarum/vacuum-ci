"""v0.37 in a real browser: one icon set, sidebar without a scrollbar, every disabled control
explains itself, the map editor starts a whole-home rescan that the mission page follows."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":720},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.goto(base+"/#overview"); page.wait_for_function("document.querySelector('#status').textContent!=='—'")
    # Icons: every placeholder is drawn, no text glyph is left in a button.
    empty=page.evaluate("[...document.querySelectorAll('svg[data-icon]')].filter(s=>!s.firstChild).map(s=>s.dataset.icon)")
    assert not empty, empty
    glyphs=page.evaluate("[...document.querySelectorAll('button')].map(b=>b.textContent).filter(t=>/[◉☰↻⌂■↖↗↘↙↶↷]/.test(t))")
    assert not glyphs, glyphs
    assert page.locator("#nav svg.nav-icon path").count()>=15
    # Sidebar: all sections fit at 720 px height, no vertical scrollbar.
    over=page.evaluate("(()=>{const s=document.querySelector('#sidebar')||document.querySelector('aside');const n=s.querySelector('nav')||s;return [s.scrollHeight-s.clientHeight,n.scrollHeight-n.clientHeight]})()")
    assert max(over)<=1, over
    print("icons drawn, no glyphs, sidebar fits without a scrollbar",flush=True)
    # «Почему недоступно»: hover a disabled control → a bubble with the reason.
    page.goto(base+"/#mapstudio"); page.wait_for_selector("#ms-rescan:not([disabled])")
    page.wait_for_selector("#ms-undo:disabled")
    page.locator("#ms-undo").hover(force=True); page.wait_for_selector("#why-tip:not([hidden])",timeout=3000)
    assert len(page.locator("#why-tip").inner_text())>10
    page.mouse.move(5,5); page.wait_for_selector("#why-tip",state="hidden")
    print("disabled control explains itself on hover",flush=True)
    # Whole-home rescan from the map editor → the mission page with the autopilot on.
    page.locator("#ms-rescan").click()
    page.wait_for_function("location.hash==='#missions'")
    page.wait_for_function("document.querySelector('#mission-auto').checked && document.querySelector('#mission-active-title').textContent.includes('пересканирование')")
    # v0.38: the thorough plan is longer, the button sits below the fold; scrolling hides the tip by design.
    # v0.39: while the autopilot does a step there is no manual «Готово» button at all.
    page.wait_for_function("document.querySelector('#mission-advance').hidden")
    page.screenshot(path=str(out/"v037-rescan.png"),full_page=True)
    page.goto(base+"/#mapstudio"); page.wait_for_selector("#ms-rescan-state:not([hidden])")
    assert page.locator("#ms-rescan").is_disabled() and "Идёт" in page.locator("#ms-rescan-state").inner_text()
    page.goto(base+"/#missions"); page.wait_for_function("document.querySelector('#mission-auto').checked")
    page.locator("#mission-cancel").click()
    page.wait_for_function("document.querySelector('#mission-active-sub').textContent.includes('Отменена')")
    print("map editor rescan: mission with autopilot, progress shown in both places, cancel",flush=True)
    assert not errors, errors
    browser.close()
