"""v0.52 in a real browser — the interface measured against Apple's Human Interface Guidelines.

For every page, all sections shown, on a phone (390 px, touch) and a desktop (1280 px, light and dark):
  * every visible control is at least 44x44 px on touch and 28 px with a mouse (HIG Accessibility, Buttons);
  * no text, map labels included (measured on screen), is smaller than 11 px (HIG Typography);
  * at most one prominent («primary») button in view (HIG Buttons);
  * no switch outside a list row (HIG Toggles).
Then: a tap on the current tab returns to the top (HIG Tab bars); the phone «Ещё» is a full-width
list with the tab bar still visible; a short window keeps «Завершить работу и выйти» in view
(HIG Sidebars); the theme follows the device; the analytics chart says its message (HIG Charts)."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
INIT="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))"
PROBE="""([n,minT])=>{const s=document.getElementById(n);
 const vis=e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&!e.closest('[hidden]')&&getComputedStyle(e).visibility!=='hidden'&&e.offsetParent!==null};
 const lab=e=>(e.innerText||e.getAttribute('aria-label')||e.id||e.tagName).trim().replace(/\\s+/g,' ').slice(0,40);
 const ctl=[...document.querySelectorAll('#'+n+' button, #'+n+' a[href], #'+n+' select, #'+n+' input:not([type=checkbox]):not([type=radio]), #'+n+' summary, #'+n+' label:has(input[type=checkbox]), #'+n+' label:has(input[type=radio]), .quickbar button, .bottom-nav a, .bottom-nav button')].filter(vis);
 const small=ctl.map(e=>{const r=e.getBoundingClientRect();return [lab(e),Math.round(r.width),Math.round(r.height)]}).filter(x=>x[1]<minT||x[2]<minT);
 const px=e=>{const f=parseFloat(getComputedStyle(e).fontSize);if(e instanceof SVGElement){const m=e.getScreenCTM();return m?f*Math.hypot(m.a,m.b):f}return f};
 const tiny=[...s.querySelectorAll('*')].filter(e=>(vis(e)||(e instanceof SVGTextElement&&e.getBoundingClientRect().width>0&&!e.closest('[hidden]')))&&[...e.childNodes].some(c=>c.nodeType===3&&c.textContent.trim()))
   .map(e=>[e.textContent.trim().slice(0,30),Math.round(px(e)*10)/10]).filter(x=>x[1]<10.95);
 const prim=[...s.querySelectorAll('button.primary,a.primary')].filter(vis).map(lab);
 const sw=[...s.querySelectorAll('[role=switch],input.switch')].filter(e=>e.getBoundingClientRect().width>0&&!e.closest('[hidden]')&&!e.closest('.set-row,.set-list,li')).map(e=>lab(e.closest('label')||e));
 return {small,tiny,prim,sw}}"""

with sync_playwright() as pw:
    browser=launch(pw); errors=[]; problems=[]
    for w,scheme in ((390,"light"),(1280,"light"),(1280,"dark")):
        touch={"has_touch":True,"is_mobile":True} if w<500 else {}
        ctx=browser.new_context(viewport={"width":w,"height":844 if w<500 else 900},color_scheme=scheme,bypass_csp=True,**touch)
        ctx.add_init_script(INIT); page=ctx.new_page(); page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
        assert page.evaluate("document.documentElement.dataset.theme")==scheme, "the theme follows the device"
        names=page.evaluate("[...document.querySelectorAll('section.page')].map(s=>s.id)")
        for n in names:
            page.goto(base+"/#"+n); page.wait_for_timeout(700)
            r=page.evaluate(PROBE,[n,44 if w<500 else 28])
            for k,limit in (("small",0),("tiny",0),("sw",0)):
                if len(r[k])>limit: problems.append((w,scheme,n,k,r[k][:6]))
            if len(r["prim"])>1: problems.append((w,scheme,n,"primary",r["prim"]))
        print(f"{w} {scheme}: {len(names)} pages measured",flush=True)
        ctx.close()
    assert not problems, "\n".join(map(str,problems))
    print("every page: targets ≥44 (touch) / ≥28 (mouse), text ≥11 px, one primary, switches only in lists",flush=True)

    # Tap on the current tab: back to the top, the title in view (was: a jump to the section anchor).
    for w in (1280,390):
        touch={"has_touch":True,"is_mobile":True} if w<500 else {}
        ctx=browser.new_context(viewport={"width":w,"height":844},bypass_csp=True,**touch); ctx.add_init_script(INIT)
        page=ctx.new_page(); page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
        page.evaluate("scrollTo(0,500)"); page.wait_for_timeout(100)
        page.locator("a[href='#overview']:visible").first.click(); page.wait_for_function("scrollY===0",timeout=3000)
        assert page.evaluate("location.hash")=="#overview" and page.locator("#page-title").is_visible()
        page.locator("a[href='#overview']:visible").first.click(); page.wait_for_timeout(400)
        assert page.evaluate("scrollY")==0, "a second tap does not jump to the anchor either"
        ctx.close()
    print("current tab: back to the top, the title stays in view",flush=True)

    # Phone «Ещё»: a full-width list, one column, the tab bar still there.
    ctx=browser.new_context(viewport={"width":390,"height":844},has_touch=True,is_mobile=True,bypass_csp=True); ctx.add_init_script(INIT.replace("expert","simple"))
    page=ctx.new_page(); page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
    page.tap("#bottom-more"); page.wait_for_selector("#sidebar.open")
    links=page.evaluate("[...document.querySelectorAll('#sidebar nav a')].filter(a=>a.offsetParent).map(a=>{const r=a.getBoundingClientRect();return [a.innerText.trim(),Math.round(r.left),Math.round(r.width),Math.round(r.height),a.scrollWidth<=a.clientWidth]})")
    assert len({l[1] for l in links})==1, "one column: "+str(links)
    assert all(l[2]>=300 and l[3]>=44 and l[4] for l in links), links
    nav=page.locator(".bottom-nav").bounding_box(); assert nav["y"]+nav["height"]<=845 and page.locator(".bottom-nav").is_visible()
    assert page.locator("#bottom-more").get_attribute("aria-expanded")=="true"
    page.screenshot(path=str(out/"v052-phone-more.png"))
    page.locator("#sidebar nav a[href='#schedule']").click(); page.wait_for_function("location.hash==='#schedule'")
    assert not page.locator("#sidebar").evaluate("s=>s.classList.contains('open')")
    assert page.locator("#bottom-more").get_attribute("aria-expanded")=="false"
    page.wait_for_selector("#schedule:not([hidden])")
    page.screenshot(path=str(out/"v052-phone-schedule.png"))
    ctx.close()
    print("phone «Ещё»: one column of full rows, the tab bar stays",flush=True)

    # A short window: «Завершить работу и выйти» stays in view with its words.
    for h in (900,720,600,480):
        ctx=browser.new_context(viewport={"width":1280,"height":h},bypass_csp=True); ctx.add_init_script(INIT)
        page=ctx.new_page(); page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
        b=page.locator("#side-quit").bounding_box()
        assert b["y"]>=0 and b["y"]+b["height"]<=h, (h,b)
        assert "Завершить работу" in page.locator("#side-quit").inner_text()
        assert page.locator("#side-quit").evaluate("e=>{const s=e.querySelector('span');return !s||s.getBoundingClientRect().width>40}")
        assert page.locator("#side-quit").evaluate("e=>e.scrollWidth<=e.clientWidth"), "the words are not cut"
        if h==720: assert page.evaluate("(()=>{const n=document.querySelector('#sidebar>nav');return n.scrollHeight-n.clientHeight})()")<=1, "every section fits at 720 px (v0.37)"
        if h==480:
            page.screenshot(path=str(out/"v052-short-window.png"))
            # Wide fallback fonts must wrap without clipping the button or its text.
            page.locator("#side-quit>span").evaluate("s=>s.style.fontSize='17px'")
            assert page.locator("#side-quit").evaluate("""e=>{
                const b=e.getBoundingClientRect(), s=e.querySelector("span").getBoundingClientRect();
                return b.bottom<=innerHeight && e.scrollWidth<=e.clientWidth &&
                    s.top>=b.top && s.bottom<=b.bottom && s.left>=b.left && s.right<=b.right
            }""")
        ctx.close()
    print("short window: the exit button stays in view, with its words",flush=True)

    # Analytics: the chart says its message in one line (the simulator records charge in the background).
    ctx=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True); ctx.add_init_script(INIT)
    page=ctx.new_page(); page.goto(base+"/#analytics")
    page.wait_for_selector("#chart .chart-summary, #chart .chart-empty",timeout=15000)
    if page.locator("#chart .chart-summary").count():
        text=page.locator("#chart .chart-summary").inner_text(); assert text.startswith("Сейчас ") and "%" in text, text
        assert page.locator("#chart svg").get_attribute("aria-label").startswith("График заряда. "+text+" С ")
        print("chart: «"+text+"»",flush=True)
    else: print("chart: not enough samples yet — the empty state says so",flush=True)
    page.locator("#analytics .panel").first.screenshot(path=str(out/"v052-analytics.png"))
    ctx.close()
    assert not errors, errors
    browser.close()
    print("v0.52 Apple pass: OK")
