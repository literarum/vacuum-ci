"""v0.38 in a real browser: the thorough rescan records the robot's own track, finds the skipped
pocket, cleans it by itself, reports coverage before/after; a drawn frame cleans a chosen zone."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.goto(base+"/#missions"); page.wait_for_selector("#mission-cards [role=radio]")
    assert "Нет" not in page.locator("#cov-empty").inner_text() or page.locator("#cov-empty").is_visible()
    page.wait_for_selector("#mission-run:not([disabled])")
    kinds=page.locator("#mission-preview-list li").all_text_contents()
    assert any("Режим обследования" in k for k in kinds) and any("Доехать до каждого пропуска" in k for k in kinds), kinds
    assert not any("Ваше действие" in k for k in kinds), kinds
    page.locator("#mission-run").click()
    page.wait_for_function("document.querySelector('#mission-auto').checked")
    print("thorough rescan launched with the autopilot",flush=True)
    # The robot cleans the whole simulated home (about a minute), skips a pocket; the autopilot finds and fills it.
    page.wait_for_function("[...document.querySelectorAll('#mission-active .mx-note')].some(n=>n.textContent.includes('после дочистки'))",timeout=240000)
    note=[t for t in page.locator("#mission-active .mx-note").all_inner_texts() if "Покрытие" in t][0]
    assert "пропусков найдено 1" in note and "дочищено 1" in note, note
    page.wait_for_selector("#cov-map svg .cov-band")
    page.locator("#cov-run").select_option(index=page.locator("#cov-run option").count()-1)   # the main pass
    page.wait_for_selector("#cov-map svg .cov-gap")
    assert page.locator("#cov-stats .cov-tile").count()==4
    page.locator("#coverage-panel").screenshot(path=str(out/"v038-coverage.png"))
    page.screenshot(path=str(out/"v038-rescan.png"),full_page=True)
    print("coverage before/after shown; gap framed on the track:",note,flush=True)
    # «Обвести и убрать»: a frame on the track becomes a zone command.
    page.wait_for_function("document.querySelector('#mission-active-sub').textContent.includes('Завершена')",timeout=90000)
    assert "Покрытие" in page.locator(".mx-report").inner_text()
    page.locator("#cov-draw").click()
    box=page.locator("#cov-map svg").bounding_box()
    page.mouse.move(box["x"]+box["width"]*.3,box["y"]+box["height"]*.3); page.mouse.down()
    page.mouse.move(box["x"]+box["width"]*.5,box["y"]+box["height"]*.55,steps=5); page.mouse.up()
    page.wait_for_function("document.querySelector('#cov-note').textContent.includes('Команда')",timeout=20000)
    print("drawn frame → zone clean:",page.locator("#cov-note").inner_text(),flush=True)
    assert not errors, errors
    browser.close()
