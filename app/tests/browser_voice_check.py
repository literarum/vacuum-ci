"""UX-07. Real UI and simulator, deterministic browser speech events, no microphone."""
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright
from browser_util import launch

base = os.environ["VACUUM_TEST_URL"]
out = Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    # Chromium's stripped headless shell crashes on SpeechRecognition.available.
    # Use full Chromium in headless mode for this scenario, keeping CI browser selection.
    if os.getenv("VACUUM_BROWSER","chromium")=="chromium" and not os.getenv("CHROMIUM_PATH"):
        browser = pw.chromium.launch(channel="chromium")
    else:
        browser = launch(pw)
    context = browser.new_context(viewport={"width":390,"height":844})
    context.add_init_script("""
        localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));
        localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}));
    """)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base+"/#studio")
    page.wait_for_selector("#banner:has-text('Связь доступна')", state="attached")   # v0.54: a phone shows the banner only when something is wrong
    field = page.locator("#intent")
    confirm = page.locator("#intent-confirm")
    def parse(text):
        field.fill(text)
        field.press("Enter")
    def history():
        return page.request.get(base+"/api/history").json()["commands"]

    parse("начать уборку")
    assert confirm.is_enabled()
    page.click('[data-intent="пауза"]')
    assert confirm.is_disabled(), "example left a previous command armed"
    parse("constructor")
    assert confirm.is_disabled()
    parse("убери кухню влажно")
    page.wait_for_selector("#intent-result:has-text('Кухня')",timeout=5000)
    assert "Мытьё" in page.inner_text("#intent-result") and confirm.is_enabled()
    page.goto(base+"/#analytics")
    page.wait_for_selector("#analytics")
    page.goto(base+"/#studio")
    page.wait_for_selector("#studio")
    assert confirm.is_disabled() and not history()
    print("Text, room, example and navigation OK",flush=True)
    # Inspect support without opening a real microphone or downloading a language pack.
    print("Native ru-RU availability:",page.evaluate("""async()=>{
        const R=window.SpeechRecognition||window.webkitSpeechRecognition;
        return R?.available ? await R.available({langs:['ru-RU'],processLocally:true}) : 'unsupported';
    }"""),flush=True)
    real_map = page.request.get(base+"/api/map").json()
    for extra,word in [({"stale":True},"устарела"),
                       ({"rooms":[{"id":"a","name":"Кухня"},{"id":"b","name":"Кухня"}]},"несколько"),
                       ({"rooms":[]},"не найдена")]:
        page.route("**/api/map", lambda r:r.fulfill(json={**real_map,**extra}))
        parse("убери кухню влажно")
        page.get_by_text(word,exact=False).and_(page.locator("#intent-result")).wait_for(timeout=5000)
        assert confirm.is_disabled()
        page.unroute("**/api/map")
    print("Stale, duplicate and missing rooms rejected",flush=True)
    page.evaluate("""()=>{
      window.SpeechRecognition=class {
        static async available(opts){
          window.probe=opts;
          return window.pack||'unavailable';
        }
        static async install(opts){
          window.installed=opts;
          window.pack='available';
          return true;
        }
        processLocally=false;
        start(){window.mic=this}
        abort(){window.aborted=true}
      };
    }""")
    voice = page.locator("#intent-voice")
    voice.click()
    page.wait_for_selector("#voice-info:has-text('недоступно')")
    assert page.evaluate("!window.mic && probe.processLocally && probe.langs[0]==='ru-RU'")
    page.evaluate("window.pack='downloadable'")
    voice.click()
    page.wait_for_selector("#voice-install:visible",timeout=3000)
    assert page.evaluate("!window.installed && !window.mic")
    page.click("#voice-install")
    page.wait_for_selector("#voice-info:has-text('установлен')")
    assert page.evaluate("installed.processLocally && installed.langs[0]==='ru-RU' && !window.mic")
    print("Download requires a separate click and does not start recording (stub)",flush=True)
    voice.click()
    page.wait_for_selector("#intent-voice:has-text('Отменить')")
    field.fill("на станцию")
    page.evaluate("mic.onresult({results:[Object.assign([{transcript:'старт'}],{isFinal:true})]})")
    assert field.input_value()=="на станцию" and confirm.is_disabled()
    page.evaluate("window.aborted=false")
    voice.click()
    page.wait_for_selector("#intent-voice:has-text('Отменить')")
    assert page.evaluate("mic.processLocally && mic.lang==='ru-RU'")
    voice.click()
    page.evaluate("mic.onresult({results:[[{transcript:'старт'}]]})")
    assert page.evaluate("aborted") and confirm.is_disabled()
    voice.click()
    page.wait_for_selector("#intent-voice:has-text('Отменить')")
    page.evaluate("mic.onerror({error:'not-allowed'})")
    page.wait_for_selector("#voice-info:has-text('микрофону')")
    assert confirm.is_disabled()
    voice.click()
    page.wait_for_selector("#intent-voice:has-text('Отменить')")
    page.evaluate("mic.onresult({results:[Object.assign([{transcript:'Убери кухню влажно.'}],{isFinal:true})]})")
    page.wait_for_selector("#intent-confirm:enabled")
    assert not history()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#intent-form").locator("..").screenshot(path=str(out/"voice.png"))
    confirm.click()
    page.wait_for_selector("#status:has-text('Уборка')",state="attached")
    commands = history()
    assert len(commands)==1 and commands[0]["action"]=="rooms"
    assert json.loads(commands[0]["args"])=={"rooms":["kitchen"],"revision":real_map["revision"],"mode":2}
    assert not errors,errors
    print("Local-only API stub, cancellation, denial, mobile and confirmed simulator command OK",flush=True)
    context.close()
    browser.close()
