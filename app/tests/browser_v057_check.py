"""v0.57 in a real browser: the full check on an emulated robot from choosing to the archive, a question
answered by a person, a run that is stopped; and the layout faults found by the screenshot audit."""
import io
import os
import zipfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from browser_util import launch

base = os.getenv("VACUUM_TEST_URL", "http://127.0.0.1:8765")
out = Path(os.getenv("VACUUM_SCREENSHOTS", "artifacts")); out.mkdir(exist_ok=True, parents=True)
INIT = "localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true,toured:true}))"
FITS = "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1"
ONLY = "document.querySelectorAll('[data-trial-group]').forEach(x=>{if(x.checked!==%s.includes(x.value))x.click()})"


def sign_in(page, path):
    page.goto(base + "/" + path)
    if not page.evaluate("fetch('/api/state').then(r=>r.ok)"):
        for _ in range(4):
            if page.request.post(base + "/api/login", data={"token": os.environ["VACUUM_TOKEN"]}, headers={"X-Vacuum-Client": "1"}).ok: break
            page.wait_for_timeout(1100)
        page.reload()


# A caption that is wider than its own button lies over the neighbours.
SPILL = """()=>[...document.querySelectorAll('main .page:not([hidden]) button')].filter(n=>n.offsetParent&&getComputedStyle(n).overflow!=='hidden').filter(n=>{
 const r=document.createRange();r.selectNodeContents(n);const a=r.getBoundingClientRect(),b=n.getBoundingClientRect();return a.width>b.width+1&&!n.classList.contains('qb-locate')}).map(n=>n.textContent.slice(0,40))"""
PAGES = "overview map control mapstudio recipes plans composer missions studio automation schedule dock maintenance history analytics settings robot diagnostics trials".split()

with sync_playwright() as pw:
    browser = launch(pw); errors = []
    page = browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 900}).new_page()
    page.set_default_timeout(10000); page.on("pageerror", lambda e: errors.append(str(e))); page.add_init_script(INIT)
    sign_in(page, "#trials"); page.wait_for_selector("#trials-groups .set-row")
    # Driving needs a word from the person; a check without driving does not.
    expect(page.locator("#trials-start")).to_be_disabled(); expect(page.locator("#trials-why")).to_contain_text("пол свободен")
    page.click("[data-trial-profile=still]"); assert page.locator("#trials-consent-row").is_hidden()
    expect(page.locator("#trials-sum")).to_contain_text("Робот не поедет"); expect(page.locator("#trials-start")).to_be_enabled()
    # One small run with a question.
    page.evaluate(ONLY % '["link","feedback"]'); page.check("#trials-beside"); page.click("#trials-start")
    page.wait_for_selector("#trials-question:not([hidden])", timeout=45000); assert page.locator("#trials-setup").is_hidden()
    page.screenshot(path=str(out / "v057-live.png")); page.click("#trials-yes")
    page.wait_for_selector("#trials-result:not([hidden])", timeout=45000)
    expect(page.locator("#trials-result-title")).to_have_text("Итог проверки"); assert page.locator(".trials-verdict").count() == 6
    page.locator(".trials-verdict:has(.v-passed)").click(); page.locator(".trials-test summary").first.click()
    page.wait_for_selector(".trials-more table"); page.screenshot(path=str(out / "v057-report.png"), full_page=True)
    r = page.request.get(base + page.get_attribute("#trials-archive", "href")); assert r.ok
    names = zipfile.ZipFile(io.BytesIO(r.body())).namelist(); assert any(n.endswith("report.html") for n in names) and len(names) > 40, names[:9]
    assert page.request.get(base + page.get_attribute("#trials-report", "href")).ok
    # A run with driving is stopped half-way: the robot is sent home and the run says it is not complete.
    page.evaluate(ONLY % '["motion"]'); page.check("#trials-consent"); page.click("#trials-start")
    page.wait_for_selector("#trials-live:not([hidden])"); page.click("#trials-stop")
    page.wait_for_selector("#trials-result:not([hidden])", timeout=45000); expect(page.locator("#trials-result-title")).to_have_text("Проверка не доведена до конца")
    assert page.locator("#trials-runs .item").count() == 2
    page.locator("#trials-runs .danger").first.click(); page.click("#ask-yes"); expect(page.locator("#trials-runs .item")).to_have_count(1)
    # A zone is drawn on the robot's own picture.
    page.goto(base + "/#map"); page.wait_for_selector("#rz-add"); page.wait_for_function("mapData.kind==='image'"); page.click("#rz-add")
    box = page.locator("#rect-map svg").bounding_box(); x, y, w, h = (box[k] for k in ("x", "y", "width", "height"))
    page.mouse.move(x + w * .45, y + h * .4); page.mouse.down(); page.mouse.move(x + w * .55, y + h * .6, steps=4); page.mouse.up()
    v = [int(page.input_value("#" + i)) for i in ("rect-x1", "rect-y1", "rect-x2", "rect-y2")]; assert v[2] - v[0] > 200 and v[3] - v[1] > 200, v
    page.keyboard.press("Escape")
    # A map that never arrives must not hold back what the robot does (it froze the page for 30 seconds).
    before = page.locator("#status").text_content(); page.route("**/api/map", lambda route: None); page.evaluate("()=>{const t=setInterval(()=>{if(refreshing)clearInterval(t);else refresh()},50)}"); page.wait_for_function("refreshing&&mapLoading")
    assert page.evaluate("api('/api/commands','POST',{action:'start',args:{},key:'browser-v057-slow-map'}).then(r=>r.status)") in ("acknowledged", "verified")
    page.wait_for_function("was=>refreshing&&document.querySelector('#status').textContent!==was&&['cleaning','servicing'].includes(current.state.status)", arg=before)
    page.evaluate("api('/api/commands','POST',{action:'dock',args:{},key:'browser-v057-slow-home'})"); page.unroute("**/api/map"); page.context.close()

    page = browser.new_context(bypass_csp=True, viewport={"width": 360, "height": 740}).new_page()
    page.set_default_timeout(8000); page.on("pageerror", lambda e: errors.append(str(e))); page.add_init_script(INIT)
    sign_in(page, "#overview"); page.wait_for_function("current.online")
    page.add_style_tag(content="button{letter-spacing:.05em!important}")          # fonts differ by machine: a caption must have room to spare
    for name in PAGES:
        page.evaluate("p=>{location.hash='#'+p}", name); page.wait_for_selector(f"#{name}:not([hidden])"); page.wait_for_timeout(450)
        assert page.evaluate(FITS), name + " is wider than the phone"
        page.evaluate("document.querySelectorAll('main .page:not([hidden]) details').forEach(d=>d.open=true)"); page.wait_for_timeout(150)
        spill = page.evaluate(SPILL); assert page.evaluate(FITS), name + " with everything unfolded is wider than the phone"
        if spill: errors.append(name + ": " + ", ".join(spill))
        if name == "plans": assert page.locator(".week-day").first.bounding_box()["height"] < 120, "an empty day fills the screen"
        if name == "trials": page.screenshot(path=str(out / "v057-phone.png"), full_page=True)
    page.context.close(); browser.close(); assert not errors, errors
print("v0.57 browser checks: ok")
