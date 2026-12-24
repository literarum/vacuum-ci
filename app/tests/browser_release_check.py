"""Exercise uncertain manual release. State updates and robot commands still use the live test server."""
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
    forward=page.locator('[data-drive="forward"]')
    page.wait_for_selector('[data-drive="forward"]:enabled')
    # Vary only telemetry in the rendered remote, then restore the live state.
    checks=page.evaluate("""() => {
        const original=current;
        try{
            return [{battery:19},{battery:20},{battery:null},{station:"washing"}].map(patch=>{
                current={...original,state:{...original.state,...patch}};
                remoteControl.update();
                return [document.querySelector('[data-drive="forward"]').disabled,
                        document.getElementById('drive-hint').textContent,
                        document.getElementById('remote-stop').disabled];
            });
        }finally{current=original;remoteControl.update()}
    }""")
    assert checks[0][0] and "20%" in checks[0][1]
    assert not checks[1][0] and "Отпустите" in checks[1][1]
    assert checks[2][0] and "Нет данных о заряде" in checks[2][1]
    assert checks[3][0] and "станция" in checks[3][1]
    assert not any(row[2] for row in checks)
    print("Remote hints: 19%, 20%, unknown battery, busy dock, Stop available",flush=True)
    page.evaluate('''() => {
        const original=window.fetch;
        window.arms=0;
        window.pulses=0;
        window.fetch=async (...args)=>{
            const path=args[0];
            if(path==="/api/drive/arm")window.arms++;
            if(path==="/api/drive/pulse")window.pulses++;
            const reply=await original(...args);
            if(path==="/api/drive/pulse" && window.mode==="late-pulse"){
                window.motionSignal=args[1].signal;
                document.body.dataset.pulsing="1";
                await new Promise(resolve=>window.finishPulse=resolve);
            }
            if(path==="/api/drive/arm" && window.mode==="slow-arm"){
                document.body.dataset.arming="1";
                await new Promise(resolve=>window.finishArm=resolve);
            }
            if(path!=="/api/drive/release")return reply;
            document.body.dataset.releasing="1";
            await new Promise(resolve=>window.finishRelease=resolve);
            delete document.body.dataset.releasing;
            if(window.mode==="error")return new Response("{}",{status:503});
            if(window.mode==="active")return new Response('{"released":false}');
            return reply;
        };
    }''')
    for n,mode in enumerate(("error","active","success"),1):
        page.evaluate("m=>window.mode=m",mode)
        forward.focus()
        page.keyboard.down("Enter")
        page.wait_for_selector("#drive-state:has-text('Ручной сеанс')")
        page.keyboard.up("Enter")
        page.wait_for_selector("body[data-releasing]")
        assert not page.request.get(base+"/api/drive").json()["active"]
        assert forward.is_disabled(), "Movement unlocked before release confirmation"
        assert page.is_enabled("#remote-stop")
        page.wait_for_selector("#drive-release-status:has-text('Завершаем')")
        count=page.evaluate("window.pulses")
        page.evaluate("window.finishRelease()")
        if mode!="success":
            page.wait_for_selector("#drive-recheck:enabled")
            assert "кнопку на корпусе" in page.inner_text("#drive-release-status")
            assert forward.is_disabled() and page.is_enabled("#remote-stop")
            assert "Проверьте пульт" in page.inner_text("#qb-text")
            quick_stop=page.locator('#quickbar [data-action="stop"]')
            assert quick_stop.is_visible() and quick_stop.is_enabled()
            assert page.is_disabled("#ov-clean")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            if n==1:
                page.locator("#drive-recheck").scroll_into_view_if_needed()
                page.screenshot(path=str(out/"release-warning.png"))
            page.locator("#drive-recheck").press("Enter")
        page.wait_for_selector('[data-drive="forward"]:enabled')
        assert page.is_hidden("#drive-recheck")
        assert page.evaluate("window.arms")==n and page.evaluate("window.pulses")==count
    page.evaluate("window.mode='slow-arm'")
    forward.focus()
    page.keyboard.down("Enter")
    page.wait_for_selector("body[data-arming]")
    page.keyboard.up("Enter")
    page.wait_for_selector("#drive-release-status:has-text('Завершаем')")
    assert forward.is_disabled()
    page.evaluate("window.finishArm()")
    page.wait_for_selector("body[data-releasing]")
    page.evaluate("window.finishRelease()")
    page.wait_for_selector('[data-drive="forward"]:enabled')
    assert not page.request.get(base+"/api/drive").json()["active"]
    assert page.evaluate("window.arms")==4 and page.evaluate("window.pulses")==count
    page.evaluate("window.mode='late-pulse'")
    forward.focus()
    page.keyboard.down("Enter")
    page.wait_for_selector("body[data-pulsing]")
    page.keyboard.up("Enter")
    page.wait_for_selector("body[data-releasing]")
    assert page.evaluate("window.motionSignal?.aborted===true"), "Motion request still live after key release"
    page.evaluate("()=>{finishPulse();finishRelease()}")
    page.wait_for_selector('[data-drive="forward"]:enabled')
    assert page.evaluate("window.arms")==5 and page.evaluate("window.pulses")==count+1
    assert not errors,errors
    print("Release delay, HTTP 503, released=false, recheck, success, no replay OK",flush=True)
    context.close()
    browser.close()
