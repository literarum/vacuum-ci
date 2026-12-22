"""User-facing checks of measured resources and read-only views of saved plans."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
headers={"X-Vacuum-Client":"1"}
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    # app.js is deferred too. Its readyState may be interactive before history.js arrives.
    import time
    def slow_history(route):
        time.sleep(1)
        route.continue_()
    page.route("**/static/history.js",slow_history)
    page.goto(base+"/#analytics")
    page.wait_for_selector("#session-summary article")
    assert "not defined" not in page.inner_text("#notice")
    page.unroute("**/static/history.js")
    page.wait_for_selector("#meter-result:has-text('Измерений пока нет')")
    for n,value in enumerate([100,200,300],1):
        page.fill("[name=water_ml]",str(value))
        page.fill("[name=remaining_ml]","1000")
        page.click("#meter-form button")
        page.wait_for_selector("#meter-result:has-text('Всего за "+str(n)+" ')")
    assert "5 полных" in page.inner_text("#meter-estimate")
    page.reload()
    page.wait_for_selector("#meter-result:has-text('600 мл')")
    with page.expect_download() as export:
        page.click("#meter-export")
    data=json.loads(export.value.path().read_text(encoding="utf-8"))
    assert data["cycles_left"]==5 and data["totals"]["energy_wh"] is None
    page.click("#metering summary:has-text('Расширения аналитики')")
    with page.expect_download() as example:
        page.click("#meter-example")
    page.set_input_files("#meter-plugin",example.value.path())
    page.wait_for_selector("#meter-output:has-text('200 мл')")
    assert "измерений: 3" in page.inner_text("#meter-output")
    page.set_viewport_size({"width":390,"height":844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#metering").screenshot(path=str(out/"meters.png"))
    print("Metering persisted, forecast, download and mobile OK",flush=True)
    page.set_viewport_size({"width":1280,"height":900})
    url=base+"/api/map-studio/plans"
    plan={"name":"Home","floor":"1","meters_per_unit":.01,"features":[{"id":"room","kind":"room","name":"Room","points":[[0,0],[400,0],[400,300],[0,300]]}]}
    r=page.request.post(url,headers=headers,data=plan)
    assert r.ok,r.status
    key=r.json()["id"]
    plan["features"][0]["points"][1][0]=500
    assert page.request.put(url+"/"+key,headers=headers,data={"revision":1,"plan":plan}).ok
    page.goto(base+"/#mapstudio")
    # Opening the studio loads the first plan. Wait for that load before previewing.
    page.wait_for_function("id=>document.querySelector('#ms-plans').value===id && document.querySelector('#ms-time').max==='1'",arg=key)
    page.evaluate("document.querySelectorAll('#mapstudio details').forEach(x=>x.open=true)")
    page.select_option("#ms-versions","1")
    page.wait_for_selector("#ms-preview polygon")
    assert "400,0" in page.get_attribute("#ms-preview polygon","points")
    page.locator("#ms-time").press("ArrowRight")
    page.wait_for_function("document.querySelector('#ms-preview polygon')?.getAttribute('points').includes('500,0')")
    assert page.request.get(url+"/"+key).json()["revision"]==2
    page.click("#sp-depth")
    if page.is_visible("#sp-gl"):
        assert page.evaluate("""()=>{const c=document.querySelector('#sp-gl'),g=c.getContext('webgl'),buf=new Uint8Array(c.width*c.height*4);
        g.readPixels(0,0,c.width,c.height,g.RGBA,g.UNSIGNED_BYTE,buf);return buf.filter((v,i)=>i%4===3&&v>0).length>1000}""")
        page.locator("#sp-gl").screenshot(path=str(out/"depth.png"))
        print("WebGL pixels checked",flush=True)
    else:
        assert "WebGL недоступен" in page.inner_text("#sp-volume") and page.is_visible("#sp-svg")
        print("SVG fallback only",flush=True)
    assert not errors,errors
    context.close()
    browser.close()
