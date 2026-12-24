"""Verify keyboard isolation and reverse arcs using real simulator requests."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch

base=os.environ["VACUUM_TEST_URL"]
out=Path(os.environ["VACUUM_SCREENSHOTS"])
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":390,"height":844})
    context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true,setup:true}));localStorage.setItem('vacuum-workspace',JSON.stringify({mode:'expert'}))")
    page=context.new_page()
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))

    page.goto(base+"/#control")
    page.wait_for_selector("#extra-controls input.switch",state="attached")
    assert page.locator('#extra-controls [data-extra-apply="work_mode"],#extra-controls [data-extra-apply="water_flow"]').count()==0
    page.wait_for_selector('[data-drive="forward"]:enabled')

    page.evaluate('''() => {
        const real=window.fetch;
        window.driveCalls=[];
        window.fetch=(path,options)=>{
            if(path.startsWith("/api/drive/"))driveCalls.push(path);
            return real(path,options);
        };
    }''')
    page.check("#drive-keyboard")
    page.click("#ctl-tab-clean")
    page.locator("#ctl-tab-clean").press("ArrowLeft")
    assert page.is_visible("#ctl-drive")
    assert page.evaluate("driveCalls.length")==0, "Changing tabs armed the robot"
    page.evaluate('''()=>{
        const d=document.createElement('dialog');
        d.id='test-question';
        d.innerHTML='<button>Далее</button>';
        document.body.append(d);d.showModal();
    }''')
    page.keyboard.press("w")
    page.keyboard.press("z")
    page.evaluate("document.querySelector('#test-question').remove()")
    page.focus("#drive-speed")
    page.keyboard.press("ArrowRight")
    assert page.evaluate("driveCalls.length")==0, "Dialog or slider armed the robot"
    assert page.locator(".remote-pad [data-drive]").count()==8
    page.locator(".remote-pad").evaluate("e=>e.scrollIntoView({block:'center',behavior:'instant'})")
    assert page.locator(".remote-pad button").evaluate_all("""buttons=>buttons.every(b=>{
        const r=b.getBoundingClientRect();
        return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    })""")
    page.screenshot(path=str(out/"eight-directions.png"))
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.uncheck("#drive-keyboard")
    page.locator("#drive-keyboard").blur()
    page.keyboard.press("z")
    assert page.evaluate("driveCalls.length")==0
    page.check("#drive-keyboard")
    page.locator("#drive-keyboard").blur()

    def motion(direction,start,stop):
        target='[data-drive="'+direction+'"]'
        page.wait_for_selector(target+":enabled")
        with page.expect_response(lambda r:r.url.endswith("/api/drive/pulse")) as pulse:
            start()
        assert pulse.value.ok and pulse.value.request.post_data_json["direction"]==direction
        with page.expect_response(lambda r:r.url.endswith("/api/drive/release")) as release:
            stop()
        assert release.value.json()["released"] is True
        assert not page.request.get(base+"/api/drive").json()["active"]
        page.wait_for_selector(target+":enabled")

    motion("backward_left",lambda:page.keyboard.down("z"),lambda:page.keyboard.up("z"))
    # Russian layout uses the same physical C key.
    motion("backward_right",
           lambda:page.evaluate("document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'с',code:'KeyC',bubbles:true}))"),
           lambda:page.evaluate("document.body.dispatchEvent(new KeyboardEvent('keyup',{key:'с',code:'KeyC',bubbles:true}))"))
    # A modal takes focus and closes before the next pulse. A held key must
    # still release the lease and cannot resume without a fresh press.
    motion("forward",lambda:page.keyboard.down("w"),lambda:page.evaluate("""()=>{
        const dialog=document.createElement("dialog");
        dialog.innerHTML="<button>Продолжить</button>";
        document.body.append(dialog);
        dialog.showModal();dialog.close();dialog.remove();
    }"""))
    page.keyboard.up("w")
    page.locator('[data-drive="backward_left"]').hover()
    motion("backward_left",page.mouse.down,page.mouse.up)
    page.evaluate("""()=>{
        window.pad={connected:true,mapping:"standard",buttons:[{},{},{},{},{pressed:false}],axes:[1,1]};
        Object.defineProperty(navigator,"getGamepads",{value:()=>[pad]});
    }""")
    page.click(".drive-more > summary")
    page.check("#drive-gamepad")
    page.wait_for_selector("#drive-gamepad-state:has-text('Готов')")
    motion("backward_right",lambda:page.evaluate("pad.buttons[4].pressed=true"),
           lambda:page.evaluate("pad.buttons[4].pressed=false"))
    assert page.evaluate("driveCalls.filter(p=>p==='/api/drive/arm').length")==5
    assert page.evaluate("driveCalls.filter(p=>p==='/api/drive/release').length")==5
    assert not errors,errors
    print("Tab/dialog/slider isolated, eight directions, Z/C, pointer, gamepad and release OK",flush=True)
    context.close()
    browser.close()
