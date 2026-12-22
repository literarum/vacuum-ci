"""Automated accessibility check (#37) with axe-core on every section, demo server.

This is not a screen-reader test: axe finds missing names, roles, labels, contrast and
ARIA misuse, which covers much of what NVDA/VoiceOver users trip over, but real screen
readers were not run. Serious and critical findings fail the check; moderate and minor ones
are printed. axe-core comes from npm (AXE_PATH=.../axe.min.js, CI: npm install axe-core@4)."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
axe=Path(os.getenv("AXE_PATH","node_modules/axe-core/axe.min.js")).read_text(encoding="utf-8")
PAGES=["overview","map","control","dock","missions","composer","studio","automation","schedule","mapstudio","analytics","history","maintenance","diagnostics","settings"]
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    page=context.new_page(); failures=[]
    for name in PAGES:
        page.goto(base+"/#"+name); page.wait_for_function("document.querySelector('#status').textContent!=='—'"); page.wait_for_timeout(700)
        if not page.evaluate("typeof axe!=='undefined'"): page.add_script_tag(content=axe)
        r=page.evaluate("""async n=>{const r=await axe.run(document.getElementById(n),{resultTypes:['violations']});
            return r.violations.map(v=>({id:v.id,impact:v.impact,help:v.help,nodes:v.nodes.slice(0,3).map(x=>x.target.join(' '))}))}""",name)
        bad=[v for v in r if v["impact"] in ("serious","critical")]
        for v in r: print(f"{name}: [{v['impact']}] {v['id']} — {v['help']} → {v['nodes']}",flush=True)
        failures+=[(name,v["id"]) for v in bad]
    # The shell around the sections (navigation, banner, dialogs closed).
    r=page.evaluate("async()=>(await axe.run({exclude:[['main .page']]},{resultTypes:['violations']})).violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.slice(0,3).map(x=>x.target.join(' '))}))")
    for v in r: print(f"shell: [{v['impact']}] {v['id']} → {v['nodes']}",flush=True)
    failures+=[("shell",v["id"]) for v in r if v["impact"] in ("serious","critical")]
    # The connection wizard, step 1 (demo scenario: findings and a recommendation).
    page.evaluate("window.vacuumSetup.open()")
    page.wait_for_function("!document.querySelector('#setup-reco').hidden")
    r=page.evaluate("async()=>(await axe.run(document.getElementById('setup-dialog'),{resultTypes:['violations']})).violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.slice(0,3).map(x=>x.target.join(' '))}))")
    for v in r: print(f"setup: [{v['impact']}] {v['id']} → {v['nodes']}",flush=True)
    failures+=[("setup",v["id"]) for v in r if v["impact"] in ("serious","critical")]
    print("serious/critical:",failures or "none",flush=True)
    browser.close()
    raise SystemExit(1 if failures else 0)
