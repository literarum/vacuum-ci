"""v0.56 in a real browser: an address is made in the settings, shown once, called from outside,
switched off and removed. Simulator only; no robot is involved."""
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright
from browser_util import launch

base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
INIT="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}))"
FITS="document.documentElement.scrollWidth<=document.documentElement.clientWidth+1"


def call(url):
    """As another program does it: a bare POST without the page's header or cookie."""
    try:
        with urlopen(Request(url,data=b"",method="POST"),timeout=10) as r: return r.status,json.load(r)
    except HTTPError as e: return e.code,json.load(e)


with sync_playwright() as pw:
    browser=launch(pw); errors=[]
    for w,h,name in ((1280,900,"desktop"),(360,740,"phone")):
        page=browser.new_context(bypass_csp=True,viewport={"width":w,"height":h}).new_page()
        page.set_default_timeout(8000); page.on("pageerror",lambda e:errors.append(str(e))); page.add_init_script(INIT)
        page.goto(base+"/#settings"); page.locator('[data-jump="settings-connection"]').click()
        page.wait_for_selector("#hooks-section:not([hidden])"); page.wait_for_selector("text=Адресов пока нет")
        page.select_option("#hook-action","dock"); assert page.locator("#hook-recipe-row").is_hidden()
        page.select_option("#hook-action","clean"); assert page.locator("#hook-recipe-row").is_visible()
        page.select_option("#hook-action","away"); page.fill("#hook-name","NFC у двери"); page.click("#hook-form button[type=submit]")
        page.wait_for_selector("#hook-new:not([hidden])"); url=page.input_value("#hook-url"); assert "/hook/" in url
        assert page.evaluate(FITS),"the page is wider than the screen"
        page.locator("#hook-new").scroll_into_view_if_needed(); page.screenshot(path=str(out/f"v056-hooks-{name}.png"))
        assert call(url)==(200,{"ok":True,"text":"Отмечено: все ушли"})
        page.click("#hook-hide"); assert page.input_value("#hook-url")==""
        page.reload(); page.locator('[data-jump="settings-connection"]').click()
        row=page.locator("#hooks-list .set-row"); expect(row).to_contain_text("Отмечено: все ушли"); assert url.rsplit("/",1)[1] not in page.content()
        with page.expect_response(lambda r:"/api/hooks/" in r.url and r.request.method=="PUT"): row.locator("input").click()
        assert call(url)[0]==403
        row.get_by_role("button").click(); page.click("#ask-yes")
        page.wait_for_selector("text=Адресов пока нет"); assert call(url)[0]==404; page.context.close()
    # «Дом по дням»: three past days of cleans and two versions of the map, given as the server gives them.
    import time
    now=time.time(); room=lambda id,name,x:{"id":id,"name":name,"polygon":[[x,0],[x+100,0],[x+100,90],[x,90]]}
    visit=lambda days,name:{"at":now-days*86400,"room":"9","name":name,"passes":1}
    body={"frame":"a","maps":[{"at":now-6*86400,"frame":"a","rooms":[room("1","Кухня",0),room("2","Зал",100)],"changes":[]},
          {"at":now,"frame":"a","rooms":[room("1","Кухня",0),room("2","Зал",100),room("3","Детская",200)],"changes":["Появилась комната «Детская»"]}],
          "visits":[visit(10,"Зал"),visit(5,"Кухня"),visit(0,"Кухня")]}
    for w,theme in ((1280,"light"),(360,"dark")):
        page=browser.new_context(bypass_csp=True,viewport={"width":w,"height":800},color_scheme=theme,timezone_id="Europe/Moscow").new_page()
        page.set_default_timeout(8000); page.on("pageerror",lambda e:errors.append(str(e))); page.add_init_script(INIT)
        page.route("**/api/timeline",lambda r:r.fulfill(json=body)); page.goto(base+"/#history"); page.wait_for_selector("#days-map svg")
        li=page.locator("#days-rooms li"); assert [x.split("\n")[-1] for x in li.all_inner_texts()]==["в этот день","10 дней назад","нет данных"],li.all_inner_texts()
        assert "Появилась комната «Детская»" in page.inner_text("#days-note") and page.inner_text("#days-summary")=="Дней с уборкой: 3 из 11."
        assert page.evaluate(FITS); page.locator("#days-panel").scroll_into_view_if_needed(); page.screenshot(path=str(out/f"v056-days-{theme}.png"))
        page.click("#days-back"); assert li.count()==2 and "4 дня назад" in li.first.inner_text() and page.inner_text("#days-note")==""
        page.locator("#days-slider").press("Home"); assert "самая ранняя" in page.inner_text("#days-note") and "в этот день" in li.nth(1).inner_text(); assert page.locator("#days-back").is_disabled()
        page.context.close()
    assert not errors,errors; browser.close(); print("v0.56 browser check ok")
