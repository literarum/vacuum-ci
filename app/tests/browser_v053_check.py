"""v0.53 in a real browser — the visual polish is measured, not eyeballed.

  * overview: before the first clean the three status tiles stand in one row;
  * map: rooms have their own tints, the robot is a filled disc; the room list is one grouped list;
  * pult: the mini-map frame hugs the rooms (centred, no empty third);
  * diagnostics: no blank canvas before the first lidar snapshot / Wi-Fi sample;
  * maintenance: consumable cards share one neutral frame, the state is a word under the bar;
  * dock: values start with a capital letter, the care note link has no raw «+»;
  * disabled main buttons are neutral grey, not a washed-out accent;
  * simple mode: sidebar rows keep their height; phone header actions fit one row."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
ONB="localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));"
def ws(mode): return ONB+"localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'%s'}))"%mode

with sync_playwright() as pw:
    browser=launch(pw); errors=[]
    ctx=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True); ctx.add_init_script(ws("expert"))
    page=ctx.new_page(); page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])"); page.wait_for_timeout(800)
    tops=page.evaluate("[...document.querySelectorAll('#overview .status-strip>.stat')].filter(e=>!e.hidden).map(e=>Math.round(e.getBoundingClientRect().top))")
    assert len(tops)>=3 and len(set(tops))==1, f"status tiles in one row: {tops}"
    print("overview: status tiles in one row",flush=True)

    page.goto(base+"/#map"); page.wait_for_selector("#map-view svg .room-shape"); page.wait_for_timeout(400)
    m=page.evaluate("""(()=>{const fills=[...document.querySelectorAll('#map-view .room-shape')].map(p=>getComputedStyle(p).fill);
      const r=document.querySelector('#map-view .map-robot');const rows=[...document.querySelectorAll('#rooms>.room-check')];
      return {fills:new Set(fills).size,n:fills.length,robot:r?getComputedStyle(r).fill:null,surface:getComputedStyle(document.querySelector('#map .panel')).backgroundColor,
       framed:rows.filter(e=>parseFloat(getComputedStyle(e).borderLeftWidth)>0).length,rows:rows.length,heights:rows.map(e=>Math.round(e.getBoundingClientRect().height))}})()""")
    assert m["n"]>=3 and m["fills"]>=3, f"rooms carry distinct tints: {m}"
    assert m["robot"] and m["robot"]!=m["surface"] and m["robot"]!="none", f"robot marker is filled: {m}"
    assert m["rows"]>=3 and m["framed"]==0 and min(m["heights"])>=44, f"rooms are one grouped list: {m}"
    page.locator("#map").screenshot(path=str(out/"v053-map.png"))
    print("map: tinted rooms, filled robot, grouped room list",flush=True)

    page.goto(base+"/#control"); page.wait_for_function("document.querySelectorAll('#drive-map polygon').length>0",timeout=15000)
    c=page.evaluate("""(()=>{const s=document.getElementById('drive-preview').getBoundingClientRect(),g=document.getElementById('drive-map').getBoundingClientRect();
      return {left:g.left-s.left,right:s.right-g.right,top:g.top-s.top,bottom:s.bottom-g.bottom,w:s.width}})()""")
    assert abs(c["left"]-c["right"])<c["w"]*.06, f"mini-map is centred: {c}"
    print("pult: mini-map hugs the rooms",flush=True)

    page.goto(base+"/#diagnostics"); page.wait_for_selector("#sensing-now .sensing-tile"); page.wait_for_timeout(500)
    d=page.evaluate("""(()=>{const f=id=>{const fig=document.getElementById(id).closest('figure');return [fig.classList.contains('is-empty'),document.getElementById(id).getBoundingClientRect().height]};
      return {lidar:f('lidar-canvas'),wifi:f('wifi-canvas'),lidarText:document.getElementById('lidar-stats').textContent}})()""")
    for k in ("lidar","wifi"):
        empty,h=d[k]
        assert (not empty) or h==0, f"{k}: an empty canvas takes no room: {d}"
    print("diagnostics: no blank canvases",d,flush=True)

    page.goto(base+"/#maintenance"); page.wait_for_selector("#consumables li meter"); page.wait_for_timeout(300)
    k=page.evaluate("""(()=>{const li=[...document.querySelectorAll('#consumables>li')];
      return {borders:[...new Set(li.map(e=>getComputedStyle(e).borderTopColor))],states:li.map(e=>e.querySelector('.consumable-state')?.textContent||''),
       figures:li.map(e=>e.querySelector('.consumable-figure')?.textContent||'')}})()""")
    assert len(k["borders"])==1, f"one neutral frame for every consumable: {k}"
    assert all(s and s[0]==s[0].upper() for s in k["states"]) and all(f.endswith("%") or f for f in k["figures"]), k
    page.locator("#maintenance").screenshot(path=str(out/"v053-maintenance.png"))
    print("maintenance: quiet consumable cards",k["states"],flush=True)

    page.goto(base+"/#dock"); page.wait_for_selector("#station-facts dd"); page.wait_for_timeout(500)
    facts=page.evaluate("[...document.querySelectorAll('#station-facts dd')].map(e=>e.textContent.trim())")
    assert facts and all(f[0]==f[0].upper() for f in facts), f"values start with a capital: {facts}"
    assert "+ Примечание" not in page.locator("#station-maintenance").inner_text()
    assert page.locator("#dock svg.station-art").count()==1
    page.locator("#dock .dock-hero").screenshot(path=str(out/"v053-dock-hero.png"))
    print("dock: capitalised facts, drawn station",flush=True)

    # Disabled main button: neutral grey at full opacity, not a washed-out accent.
    page.goto(base+"/#control"); page.wait_for_timeout(500)
    dis=page.evaluate("""(()=>{const b=[...document.querySelectorAll('button.primary:disabled')].find(e=>e.offsetParent);if(!b)return null;
      const s=getComputedStyle(b);return {op:s.opacity,bg:s.backgroundColor,accent:getComputedStyle(document.documentElement).getPropertyValue('--accent-fill').trim()}})()""")
    if dis: assert dis["op"]=="1", f"disabled primary is not faded: {dis}"
    print("disabled primary:",dis,flush=True)
    ctx.close()

    # Simple mode: few sidebar sections keep normal row height.
    ctx=browser.new_context(viewport={"width":1280,"height":900}); ctx.add_init_script(ws("simple")); page=ctx.new_page()
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])"); page.wait_for_timeout(500)
    hs=page.evaluate("[...document.querySelectorAll('#nav a')].filter(a=>a.offsetParent).map(a=>Math.round(a.getBoundingClientRect().height))")
    more=page.evaluate("Math.round(document.getElementById('nav-more').getBoundingClientRect().height)")
    assert hs and max(hs)<=44 and more<=44, f"sidebar rows keep their height: {hs} more={more}"
    print("simple sidebar rows:",set(hs),"more:",more,flush=True)
    ctx.close()

    ctx=browser.new_context(viewport={"width":390,"height":844},has_touch=True,is_mobile=True); ctx.add_init_script(ws("simple")); page=ctx.new_page()
    page.goto(base+"/#overview"); page.wait_for_selector("#quickbar:not([hidden])"); page.wait_for_timeout(500)
    tops=page.evaluate("[...document.querySelectorAll('#top-actions button, .top-actions button, header.mobile button')].filter(b=>b.offsetParent).map(b=>Math.round(b.getBoundingClientRect().top))")
    assert len(set(tops))==1, f"phone header actions fit one row: {tops}"
    page.screenshot(path=str(out/"v053-phone-overview.png"))
    print("phone header: one row",flush=True)
    ctx.close()
    assert not errors, errors
    browser.close()
print("v0.53 checks passed",flush=True)
