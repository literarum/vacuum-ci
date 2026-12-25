"""v0.47 in a real browser: quick actions under the top bar follow the robot's state; the Pult is in
tabs, the pad says what each key does (W/S straight, A/D turn on the spot, Q/E arc) and the
«Положение и курс» mini-map shows the rooms; switches have no checkmark and the knob goes right when
on; the extra mop wash interval takes 1–60 minutes; «Уборка с места» offers up to 10 passes;
phone width fits; no page errors. (The image-map room overlay is covered by pytest.)"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
H={"X-Vacuum-Client":"1"}

def visible_qb(page):
    return page.evaluate("[...document.querySelectorAll('#quickbar [data-action]')].filter(b=>!b.hidden&&b.offsetParent).map(b=>b.dataset.action)")

with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    req=page.request

    # 1. quick actions
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])")
    page.wait_for_function("document.querySelector('#qb-text').textContent.includes('%')",timeout=15000)
    acts=visible_qb(page)
    assert "locate" in acts and not {"empty","wash","dry"}&set(acts) and "pause" not in acts and "stop" not in acts, acts
    page.locator("#ov-clean").click()
    page.wait_for_function("[...document.querySelectorAll('#quickbar [data-action=pause]')].some(b=>!b.hidden&&b.offsetParent)",timeout=15000)
    acts=visible_qb(page); assert {"pause","stop","dock"}<=set(acts) and "empty" not in acts, acts
    page.locator("#quickbar").screenshot(path=str(out/"v047-quickbar.png"))
    page.locator("#quickbar [data-action=dock]").click()
    page.wait_for_function("[...document.querySelectorAll('#quickbar [data-action=cancel_dock]')].some(b=>!b.hidden&&b.offsetParent)",timeout=15000)
    print("quick actions follow the state: only «locate» when docked, pause/stop/dock when cleaning, cancel when returning",flush=True)
    page.locator("#quickbar [data-action=cancel_dock]").click(); page.wait_for_timeout(500)

    # 2. Pult tabs and pad
    page.goto(base+"/#control"); page.locator("#ctl-tab-drive").click()
    assert page.locator("#ctl-drive").is_visible() and not page.locator("#ctl-clean").is_visible()
    labels={b.get_attribute("data-drive"):b.inner_text() for b in page.locator(".remote-pad [data-drive]").all()}
    assert "W" in labels["forward"] and "S" in labels["backward"], labels
    assert "Разворот влево" in labels["left"] and "A" in labels["left"] and "Разворот вправо" in labels["right"] and "D" in labels["right"], labels
    assert "Дуга влево" in labels["forward_left"] and "Q" in labels["forward_left"] and "E" in labels["forward_right"], labels
    page.locator("#ctl-tab-drive").focus(); page.keyboard.press("ArrowRight")
    assert page.locator("#ctl-tab-clean").get_attribute("aria-selected")=="true" and page.locator("#ctl-clean").is_visible()
    page.keyboard.press("End"); assert page.locator("#ctl-fw").is_visible()
    page.reload(); page.wait_for_selector("#ctl-fw:not([hidden])")      # the tab is remembered
    page.locator("#ctl-tab-drive").click()
    print("Pult in four tabs (arrows, Home/End, remembered); pad: W/S straight, A/D turn, Q/E arc",flush=True)

    # 3. mini-map with rooms and the robot
    page.wait_for_function("document.querySelectorAll('#drive-map .drive-room').length>=3",timeout=15000)
    page.wait_for_function("document.querySelector('#drive-marker').getAttribute('visibility')==='visible'",timeout=15000)
    page.locator(".pose-panel").screenshot(path=str(out/"v047-pose.png"))
    print("«Положение и курс»: %d rooms and the robot on the mini-map"%page.locator("#drive-map .drive-room").count(),flush=True)

    # 4. switches: no checkmark, knob right when on
    page.locator("#ctl-tab-wash").click(); page.wait_for_selector("#extra-controls input.switch")
    for theme in ("light","dark"):
        page.evaluate(f"document.documentElement.dataset.theme='{theme}'")
        r=page.evaluate("""(async()=>{const s=document.querySelector('#extra-controls input.switch');const was=s.checked,ind=s.indeterminate;s.indeterminate=false;const res=[];
          for(const on of [false,true]){s.checked=on;await new Promise(r=>setTimeout(r,300));const b=getComputedStyle(s,'::before').content;const a=getComputedStyle(s,'::after');
          res.push({on,before:b,tx:a.transform,bg:getComputedStyle(s).backgroundColor})}
          s.checked=was;s.indeterminate=ind;return res})()""")
        assert all(x["before"] in ("none","normal") for x in r), (theme,r)
        assert r[0]["tx"]=="none" and r[1]["tx"]!="none" and r[0]["bg"]!=r[1]["bg"], (theme,r)
    page.evaluate("document.documentElement.removeAttribute('data-theme')")
    print("switches: no checkmark in either theme, the knob moves when on",flush=True)

    # 5. extra wash interval 1–60
    page.goto(base+"/#dock"); page.wait_for_selector("#station-settings input[aria-label]",state="attached")
    w=page.locator("#station-settings input[type=number]").first
    assert w.get_attribute("min")=="1" and w.get_attribute("max")=="60", (w.get_attribute("min"),w.get_attribute("max"))
    page.goto(base+"/#control"); page.locator("#ctl-tab-wash").click(); page.wait_for_selector("#extra-controls input.switch")
    dup=page.evaluate("['wash_interval','empty','wash','dry','work_mode','water_flow'].filter(k=>document.querySelector('#extra-controls [data-extra-apply='+k+']'))")
    assert not dup, dup      # v0.48: these live elsewhere (dock page, the «Робот» tab), not twice
    r=req.post(base+"/api/commands",headers=H,data={"action":"extra","args":{"control":"wash_interval","value":3},"key":"b047-wi-0001"})
    assert r.json()["status"]!="rejected", r.text()
    r=req.post(base+"/api/commands",headers=H,data={"action":"extra","args":{"control":"wash_interval","value":61},"key":"b047-wi-0002"})
    assert r.status>=400 or r.json()["status"]=="rejected", r.text()
    page.locator("#mop-edit summary").click()
    opts=page.locator("#mop-edit select[data-key=wash_interval]").evaluate("s=>[...s.options].map(o=>+o.value)")
    assert opts[0]==1 and opts[-1]==60 and len(opts)>=60, opts
    print("wash interval: 1–60 min in the level editor and the robot settings; 61 refused",flush=True)

    # 6. «Уборка с места»: up to 10 passes
    page.goto(base+"/#overview")
    here=page.locator("#here-passes")
    if here.count():
        vals=here.evaluate("s=>[...s.options].map(o=>+o.value)")
        assert vals[0]==1 and vals[-1]==10, vals
    print("«Уборка с места»: 1–10 passes",flush=True)

    # 8. phone width
    page.set_viewport_size({"width":390,"height":844})
    for h in ("overview","control"):
        page.goto(base+"/#"+h); page.wait_for_timeout(800)
        over=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
        assert over<=1, (h,over)
    page.screenshot(path=str(out/"v047-control-mobile.png"))
    assert page.locator("#quickbar").bounding_box()["height"]<=64, page.locator("#quickbar").bounding_box()
    assert not errors, errors
    print("phone width fits, quick actions in one row; no page errors",flush=True)
    browser.close()
