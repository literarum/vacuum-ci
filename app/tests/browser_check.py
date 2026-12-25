"""Run against a started simulator instance: python tests/browser_check.py."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch, wait_until

def unfold(details):
    """Open a folded block whatever its remembered state (clicking the summary would toggle it)."""
    details.evaluate("d=>{d.open=true}")
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8765")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    # Playwright >=1.5x evaluates wait_for_function strings with eval(); the app's
    # strict CSP (script-src 'self') rightly forbids that, so the harness bypasses CSP.
    context=browser.new_context(viewport={"width":1440,"height":1000},bypass_csp=True,accept_downloads=True)
    page=context.new_page()
    console_errors=[]
    page.on("console",lambda m:console_errors.append(m.text) if m.type=="error" else None)
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base)
    wait_until(page, "document.querySelector('#banner').textContent.includes('Связь доступна')")
    # The scenario expects a fresh simulator database; fail with a clear instruction otherwise.
    assert page.evaluate("fetch('/api/history',{headers:{'X-Vacuum-Client':'1'}}).then(r=>r.json()).then(d=>d.commands.length)")==0, "Start the server with an empty VACUUM_DB before running browser_check.py"
    # First launch: the onboarding wizard opens by itself and walks through three short steps.
    page.wait_for_selector("#guide-dialog[open]")
    titles=[]
    for _ in range(2):
        titles.append(page.locator("#guide-title").inner_text()); page.locator("#guide-next").click()
    titles.append(page.locator("#guide-title").inner_text())
    assert len(set(titles))==3, titles                       # v0.50: three short steps
    assert page.locator("#guide-dialog table.compare tbody tr").count()>=6   # folded in step 1
    assert page.locator("#guide-done").is_visible() and not page.locator("#guide-next").is_visible()
    page.keyboard.press("ArrowLeft"); assert page.locator("#guide-step-label").inner_text()=="Шаг 2 из 3"
    page.locator("#guide-close").click()
    wait_until(page, "!document.querySelector('#guide-dialog').open")
    # Checklist on the overview reflects the finished wizard.
    wait_until(page, "document.querySelector('#checklist-count').textContent.startsWith('1 из 6')")
    # Coach-mark tour from the help menu: spotlight + card, keyboard navigation, Esc closes.
    page.locator("#help-open").click(); page.locator("[data-help=interface]").click()
    wait_until(page, "!document.querySelector('#tour').hidden && document.querySelector('#tour-title').textContent==='Разделы'")
    page.locator("#tour-next").click(); wait_until(page, "document.querySelector('#tour-title').textContent==='Связь с роботом'")
    page.keyboard.press("ArrowRight"); wait_until(page, "document.querySelector('#tour-title').textContent==='Живая карта'")
    page.screenshot(path=str(out/"Vacuum-tour.png"))
    page.keyboard.press("Escape"); wait_until(page, "document.querySelector('#tour').hidden")
    wait_until(page, "document.querySelector('#checklist-count').textContent.startsWith('2 из 6')")
    # A first visit shows the short menu; one button reveals every section.
    assert page.locator("nav a[href='#missions']").is_hidden() and page.locator("nav a[href='#recipes']").is_visible()
    page.locator("#nav-more").click()
    assert page.locator("nav a[href='#missions']").is_visible() and page.locator("#nav-more").inner_text()=="Только основные разделы"
    page.locator("nav a[href='#dock']").click()
    page.locator("#station-care-more").click()                    # long care list: the rest on request
    page.locator("#station-maintenance").get_by_text("Проверить и очистить поддон").wait_for()
    page.locator("#dock").get_by_role("button",name="Промыть",exact=True).click()
    page.locator("#station-operation").get_by_text("Промывка · Наблюдается работа").wait_for()
    assert page.locator("#dock").get_by_role("button",name="Сушить",exact=True).is_disabled()
    # The dock report can arrive before telemetry. A stale idle snapshot must
    # never enable conflicting commands while the operation remains active.
    assert page.evaluate("""() => {
        const previous=current;
        try{
            current={...previous,station_pending:false,state:{...previous.state,status:"docked",station:"idle"}};
            updateControls();
            return document.querySelector('#dock [data-action="dry"]').disabled;
        }finally{current=previous;updateControls()}
    }"""), "Idle telemetry overrode an active dock operation"
    wait_until(page, "document.querySelector('#station-history').textContent.includes('Станция снова свободна')",timeout=20000)
    page.locator("nav a[href='#overview']").click()
    page.locator("#welcome-dismiss").click()
    assert not page.locator("#welcome-card").is_visible()
    wait_until(page, "!document.querySelector('#next-action').disabled",timeout=10000)
    assert page.locator(".workspace-panel").is_hidden()      # v0.49: no second menu on the overview
    page.locator("#notification-open").click()
    assert page.locator("#notification-dialog").is_visible()
    page.locator("#notification-close").click()
    page.locator("nav a[href='#automation']").click()
    page.locator("#rule-name").fill("Утренняя уборка")
    page.locator("#rule-preview").click()
    wait_until(page, "document.querySelector('#rule-feedback').textContent.length>0")
    page.locator("#rule-form button[type=submit]").click()
    page.get_by_text("Утренняя уборка",exact=True).wait_for()
    page.locator("#rule-list").get_by_role("button",name="Изменить").first.click()
    page.locator("#rule-name").fill("Вечерняя уборка")
    page.locator("#rule-save").click()
    page.get_by_text("Вечерняя уборка",exact=True).wait_for()
    page.locator("#rule-list").get_by_role("button",name="Копировать").first.click()
    page.get_by_text("Вечерняя уборка (копия)",exact=True).wait_for()
    page.locator("#rule-preview").click()
    page.locator("#rule-upcoming").get_by_text("Следующие возможные запуски",exact=False).wait_for()
    unfold(page.locator("#advanced-details"))          # power tool, folded by default
    page.locator("#advanced-name").fill("Глубокая уборка")
    page.locator("#advanced-wait").click()
    page.locator("#advanced-clean").click()
    page.locator("#advanced-preview").click()
    wait_until(page, "document.querySelector('#advanced-plan').children.length===3")
    page.locator("#advanced-repeat").click()
    page.locator("#advanced-preview").click()
    wait_until(page, "document.querySelector('#advanced-plan').children.length===4")
    page.locator("#advanced-form button[type=submit]").click()
    page.locator("#advanced-list strong").filter(has_text="Глубокая уборка").wait_for()
    page.screenshot(path=str(out/"Vacuum-automation.png"),full_page=True)
    page.locator("nav a[href='#overview']").click()
    page.screenshot(path=str(out/"Vacuum-desktop.png"),full_page=True)
    print("overview",page.locator("h1").inner_text(),page.locator("#battery").inner_text(),flush=True)
    recent=page.locator("#recent").inner_text()
    assert '{"' not in recent and "acknowledged" not in recent,recent
    # The previous step may still be settling (e.g. the robot returning): wait for "docked".
    wait_until(page, "current.state.status==='docked'")
    for action,expected in [("start","Уборка"),("pause","Пауза"),("resume","Уборка"),("stop","Ожидание")]:
        page.locator("#ov-clean" if action=="start" else f"#quickbar [data-action={action}]").click()
        wait_until(page, "document.querySelector('#status').textContent===arguments[0]" if False else "(s)=>document.querySelector('#status').textContent===s",arg=expected)
        print(action,expected,flush=True)
    page.locator("nav a[href='#map']").click()
    page.wait_for_selector(".room-check")
    page.locator("#rooms-all").click()
    assert page.locator("#rooms input:checked").count()==5
    page.locator("#rooms-none").click()
    assert page.locator("#rooms input:checked").count()==0
    # Stop leaves the robot away from the dock. The map must name the action it will run.
    assert page.locator("#clean-rooms").text_content()=="Убрать с места"
    assert page.locator("#room-mode").is_disabled()
    page.locator("#rooms .room-check").filter(has_text="Кухня").locator("input").check()
    assert page.locator("#clean-rooms").text_content()=="Убрать выбранные · 1"
    page.screenshot(path=str(out/"Vacuum-map.png"),full_page=True)
    assert page.locator("#clean-rooms").is_enabled()
    page.locator("#clean-rooms").click()
    wait_until(page, "document.querySelector('#status').textContent==='Уборка'")
    print("room cleaning",flush=True)
    page.locator("nav a[href='#schedule']").click()
    page.locator("#schedule-name").fill("Тест расписания")
    page.locator("#schedule-form button.primary").click()
    page.get_by_text("Тест расписания",exact=True).wait_for()
    page.locator("nav a[href='#maintenance']").click()
    page.locator("#note").fill("Фильтр заменён")
    page.locator("#note-form button").click()
    page.get_by_text("Фильтр заменён",exact=True).wait_for()
    # Notes can be removed; notices from one page do not leak onto the next.
    page.once("dialog",lambda d:d.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.locator("#notes").get_by_role("button",name="Удалить").first.click()
    page.locator("#notes").get_by_text("Записей пока нет").wait_for()
    page.locator("nav a[href='#analytics']").click()
    page.wait_for_selector("#chart svg")
    # The cleaning run above is reconstructed as a session from telemetry (SYS-04).
    wait_until(page, "document.querySelectorAll('#session-rows tr td').length>=5")
    assert page.locator("#charge-forecast").inner_text()!="—"
    assert page.locator("#notice").inner_text()=="",page.locator("#notice").inner_text()
    page.screenshot(path=str(out/"Vacuum-analytics.png"),full_page=True)
    page.locator("nav a[href='#studio']").click()
    page.locator("#preset-name").fill("Кухня")
    page.locator("#preset-form button").click()
    page.locator("#presets strong").filter(has_text="Кухня").wait_for()
    page.locator('#intent-examples [data-intent="на станцию"]').click()   # example chip fills the field
    assert page.locator("#intent").input_value()=="на станцию"
    page.locator("#intent-form button:not([type])").click()
    page.locator("#intent-confirm").click()
    wait_until(page, "['Возврат','На станции'].includes(document.querySelector('#status').textContent)")
    print("schedule, maintenance, analytics, preset, intent",flush=True)
    wait_until(page, "document.querySelector('#status').textContent==='На станции'")
    page.locator("nav a[href='#control']").click()
    wait_until(page, "!document.querySelector('[data-drive=forward]').disabled")
    page.locator("#drive-keyboard").check()
    page.locator("#drive-keyboard").blur()
    page.keyboard.down("w")
    wait_until(page, "document.querySelector('#drive-state').textContent.includes('Ручной сеанс')")
    page.wait_for_timeout(500)
    page.keyboard.up("w")
    wait_until(page, "!document.querySelector('#drive-state').textContent.includes('Ручной сеанс')")
    # Russian keyboard layout: physical W produces "ц" but the same code KeyW.
    # Check readiness and press in the same event turn. A live state event
    # between separate Playwright calls can disable the button again.
    with page.expect_response(lambda r:r.url.endswith("/api/drive/arm")) as armed:
        wait_until(page, """() => {
            if(document.querySelector('[data-drive=forward]').disabled)return false;
            document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'ц',code:'KeyW',bubbles:true}));
            return true;
        }""")
    assert armed.value.ok
    wait_until(page, "document.querySelector('#drive-state').textContent.includes('Ручной сеанс')")
    page.evaluate("document.body.dispatchEvent(new KeyboardEvent('keyup',{key:'ц',code:'KeyW',bubbles:true}))")
    wait_until(page, "!document.querySelector('#drive-state').textContent.includes('Ручной сеанс')")
    page.wait_for_selector("[data-extra-apply=volume]",state="attached")
    # v0.37: settings apply on change (no «Применить»), one row each.
    page.evaluate("const i=document.querySelector('[data-extra-apply=volume]');i.value='40';i.dispatchEvent(new Event('change'))")
    wait_until(page, "document.querySelector('[data-extra-apply=volume]')&&document.querySelector('[data-extra-apply=volume]').value==='40'")
    page.locator("#ctl-tab-clean").click()             # v0.47: the Pult in tabs
    telemetry=page.locator("#remote-telemetry").inner_text()
    assert "standard" not in telemetry and "Стандартная" in telemetry,telemetry
    assert page.locator("#power").input_value()=="standard"
    page.screenshot(path=str(out/"Vacuum-remote.png"),full_page=True)
    print("remote keyboard drive, release, controls",flush=True)
    # Floor washing quality: one choice sets water, passes, scrubbing and mop rinsing.
    page.locator("#ctl-tab-wash").click()
    page.wait_for_selector(".mop-profile input[value=max]",state="attached")
    page.locator(".mop-profile:has(input[value=max])").click()
    assert "2 раза + сушка" in page.locator("#mop-plan").inner_text() and "глубокое" in page.locator("#mop-plan").inner_text()
    wait_until(page, "!document.querySelector('#mop-apply').disabled")
    page.locator("#mop-apply").click()
    wait_until(page, "document.querySelector('#mop-status').textContent.startsWith('Применено 7 из 7')",timeout=15000)
    wait_until(page, "document.querySelector('#mop-care-current').textContent==='Применено: максимальное'")
    wait_until(page, "document.querySelector('#remote-telemetry').textContent.includes('Максимальная')",timeout=15000)
    print("floor washing quality: maximum profile applied in full",flush=True)
    page.locator("#quickbar [data-action=dock]").click()
    wait_until(page, "document.querySelector('#status').textContent==='На станции'")
    page.locator("nav a[href='#composer']").click()
    page.wait_for_selector("#workflow-steps .room-check")
    page.locator("#workflow-name").fill("Два этапа")
    page.locator("#workflow-steps .room-check").filter(has_text="Кухня").locator("input").check()
    page.locator("#workflow-add").click()
    page.locator("#workflow-steps fieldset").nth(1).locator(".room-check").filter(has_text="Спальня").locator("input").check()
    page.locator("#workflow-form button[type=submit]").click()
    page.locator("#workflows strong").filter(has_text="Два этапа").wait_for()
    page.screenshot(path=str(out/"Vacuum-composer.png"),full_page=True)
    page.locator("#workflows [data-workflow-start]").first.click()
    page.locator("#workflow-runs [data-cancel-run]").first.wait_for()
    page.on("dialog",lambda dialog:dialog.accept())
    page.add_init_script("window.__vacuumAsk=()=>true"); page.evaluate("window.__vacuumAsk=()=>true")   # v0.49: the app's own confirmation
    page.locator("#workflow-runs [data-cancel-run]").first.click()
    page.locator("#workflow-runs").get_by_text("Отменена",exact=False).wait_for()
    page.locator("nav a[href='#overview']").click()
    stop=page.locator("#quickbar [data-action=stop]")
    if stop.is_visible() and stop.is_enabled(): stop.click()   # v0.48: one «Стоп», in the quick actions
    print("composer create, launch, cancel",flush=True)
    page.locator("nav a[href='#mapstudio']").click()
    wait_until(page, "document.querySelector('#ms-status').textContent.includes('Новый план') || document.querySelector('#ms-status').textContent.includes('версия')")
    page.locator("#ms-help").click()
    assert page.locator("#map-help-dialog").is_visible()
    page.locator("#map-help-done").click()
    page.locator("#ms-focus").click()
    assert page.locator("#mapstudio").evaluate("(e)=>e.classList.contains('map-focus')")
    page.locator("#ms-focus-exit").click()
    page.locator("[data-ms-step=capture]").click()
    wait_until(page, "document.querySelector('#ms-features').querySelectorAll('input').length===5")
    wait_until(page, "document.querySelector('#ms-status').textContent.includes('Снимок сохранён')")  # setDoc finished: it would reset the scale
    page.locator("#ms-scale").fill("0.01")
    page.locator("#ms-apply-scale").click()
    wait_until(page, "document.querySelector('#ms-area').textContent.includes('м²')")
    page.locator("#ms-kind").select_option("furniture")
    unfold(page.locator("#ms-exact-box"))
    page.locator("#ms-x").fill("45")
    page.locator("#ms-y").fill("45")
    page.locator("#ms-w").fill("45")
    page.locator("#ms-h").fill("25")
    page.locator("#ms-exact").click()
    wait_until(page, "document.querySelector('#ms-features').querySelectorAll('input').length===6")
    page.locator("#ms-feature-name").fill("Диван")
    page.locator("#ms-apply").click()
    wait_until(page, "document.querySelector('#ms-features').textContent.includes('Диван')")
    page.locator("#ms-save").click()
    wait_until(page, "document.querySelector('#ms-status').textContent.includes('Сохранена версия 2')")
    page.screenshot(path=str(out/"Vacuum-map-studio.png"),full_page=True)
    print("map studio capture, calibrate, add, edit, save",flush=True)
    unfold(page.locator("#ms-pro"))                     # professional tools are folded by default
    page.locator("#sp-catalog").select_option("Стол")
    page.locator("#ms-x").fill("80")
    page.locator("#ms-y").fill("80")
    page.locator("#sp-furniture").click()
    wait_until(page, "document.querySelector('#ms-features').textContent.includes('Стол')")
    page.locator("#sp-3walls").uncheck()
    page.wait_for_selector("#sp-svg polygon")
    page.locator("#sp-azimuth").press("ArrowRight")
    page.locator("#sp-analyze").click()
    wait_until(page, "document.querySelector('#sp-analysis').textContent.includes('Свободно')")
    page.locator("#sp-trace").fill("[[[35,35],[65,35],[95,35]]]")
    page.locator("#sp-analyze").click()
    wait_until(page, "document.querySelector('#sp-analysis').textContent.includes('Расчётная полоса')")
    page.locator("#sp-layer").select_option("heat")
    page.screenshot(path=str(out/"Vacuum-spatial.png"),full_page=True)
    unfold(page.locator("details").filter(has=page.locator("#cp-build")))
    page.locator("#cp-build").click()
    wait_until(page, "document.querySelector('#cp-result').textContent.includes('Расчётное покрытие')")
    page.screenshot(path=str(out/"Vacuum-coverage-planner.png"),full_page=True)
    print("spatial furniture, 3D, coverage",flush=True)

    page.locator("nav a[href='#missions']").click()
    wait_until(page, "document.querySelectorAll('#mission-cards [role=radio]').length===11")
    assert page.locator("#mission-cards [aria-checked=true]").count()==1, "one task is chosen by default"
    wait_until(page, "document.querySelectorAll('#mission-preview-list li').length>2 && !document.querySelector('#mission-run').disabled")
    assert page.locator("#mission-summary").inner_text(), "the folded parameters are summarised in one line"
    # Finish a real preview after a newer edit but before the debounce fires.
    # The previous plan must never enable either launch action in this interval.
    assert page.evaluate("""async () => {
        const input=document.getElementById("mission-name"), original=input.value;
        const edit=name=>{input.value=name;input.dispatchEvent(new Event("input",{bubbles:true}))};
        const fetchReal=window.fetch;
        const checked=new Promise(resolve=>{
            window.fetch=async (...args)=>{
                const response=await fetchReal(...args);
                if(args[0]==="/api/missions/preview"){
                    window.fetch=fetchReal;
                    edit(original);
                    const json=response.json.bind(response);
                    response.json=async ()=>{
                        const data=await json();
                        setTimeout(()=>resolve(["mission-create","mission-run"].every(id=>document.getElementById(id).disabled)),0);
                        return data;
                    };
                }
                return response;
            };
        });
        edit("Проверка плана");
        return Promise.race([checked,new Promise(resolve=>setTimeout(()=>resolve(false),10000))]);
    }"""), "Stale mission preview enabled launch"
    wait_until(page, "!document.querySelector('#mission-run').disabled")
    unfold(page.locator(".mission-words"))
    page.locator("#mission-text").fill("Просканировать комнату и тщательно убрать в три прохода вдоль стен")
    page.locator("#mission-suggest").click()
    wait_until(page, "document.querySelector('#mission-scan').checked")
    # v0.39: rooms are chosen right in the form; without them «Запустить» explains why it waits.
    page.wait_for_selector("#mission-rooms input[type=checkbox]")
    assert page.locator("#mission-create").is_disabled()
    page.locator("#mission-rooms label").first.click()
    wait_until(page, "!document.querySelector('#mission-create').disabled")
    page.locator("#mission-create").click()
    wait_until(page, "document.querySelector('#mission-active').textContent.includes('Запомнить текущую карту')")
    page.locator("#mission-cancel").click()
    wait_until(page, "document.querySelector('#mission-active-sub').textContent.includes('Отменена')")
    # One-button rescan with the autopilot: the robot starts by itself and the stepper follows it.
    page.locator("#mission-cards [data-id=rescan]").click()
    wait_until(page, "!document.querySelector('#mission-run').disabled && document.querySelector('#mission-summary').textContent.includes('Весь дом')")
    page.locator("#mission-run").click()
    wait_until(page, "document.querySelector('#mission-auto').checked && document.querySelectorAll('#mission-active .is-done').length>=1 && !document.querySelector('#mission-auto-note').hidden")
    page.screenshot(path=str(out/"Vacuum-missions.png"),full_page=True)
    page.locator("#mission-auto").click()
    wait_until(page, "!document.querySelector('#mission-auto').checked")
    page.locator("#mission-cancel").click()
    wait_until(page, "document.querySelector('#mission-active-sub').textContent.includes('Отменена')")
    print("mission cards, live plan, save, cancel, rescan with autopilot",flush=True)

    page.locator("#palette-open").click()
    page.locator("#palette-query").fill("резервная копия")
    page.locator("#palette-query").press("Enter")
    wait_until(page, "location.hash==='#settings' && document.querySelector('#system-summary').textContent.includes('Версия')")
    page.evaluate("window.settingsTab('settings-connection')")
    page.locator("#device-discover").click()
    page.locator("#device-results").get_by_text("DEEBOT · симулятор",exact=True).wait_for()
    page.evaluate("window.settingsTab('settings-backup')")
    with page.expect_download() as download:
        page.locator("#system-backup").click()
    assert download.value.suggested_filename.endswith(".sqlite3")
    page.screenshot(path=str(out/"Vacuum-system.png"),full_page=True)
    print("command palette and backup download",flush=True)

    mobile_context=browser.new_context(viewport={"width":390,"height":844},is_mobile=True,device_scale_factor=1,has_touch=True,bypass_csp=True)
    # A returning user: onboarding already seen, so nothing covers the bottom navigation.
    mobile_context.add_init_script("localStorage.setItem('vacuum-onboarding',JSON.stringify({wizard:true,dismissed:true}))")
    mobile=mobile_context.new_page()
    mobile.on("pageerror",lambda e:errors.append(str(e)))
    mobile.goto(base)
    wait_until(mobile, "document.querySelector('#banner').textContent.includes('Связь доступна')")
    mobile.screenshot(path=str(out/"Vacuum-mobile.png"),full_page=True)
    assert mobile.evaluate("document.documentElement.scrollWidth<=innerWidth")
    mobile.locator("#section-tabs a[href='#map']").click()      # v0.54: five sections below, the pages of a section above
    wait_until(mobile, "document.querySelector('[data-bottom=home]').getAttribute('aria-current')==='page'")
    mobile.wait_for_selector(".room-check")
    assert mobile.evaluate("document.documentElement.scrollWidth<=innerWidth")
    mobile.locator("#menu-toggle").click()      # v0.49: one menu button on a phone
    mobile.locator("#nav-more").click()
    mobile.locator("nav a[href='#mapstudio']").click()
    mobile.wait_for_selector("#ms-svg .ms-shape")
    assert mobile.evaluate("document.documentElement.scrollWidth<=innerWidth")
    mobile.screenshot(path=str(out/"Vacuum-map-studio-mobile.png"),full_page=True)
    # A folded block opened once stays open after a reload (remembered in this browser).
    # The state is stored on the "toggle" event, which fires after the click (a task later):
    # wait for it, or a reload can outrun it (an occasional failure here before v0.33).
    saved="(want)=>Object.entries(JSON.parse(localStorage.getItem('vacuum-folds')||'{}')).some(([k,v])=>k.startsWith('mapstudio:')&&v===want)"
    mobile.locator("#ms-pro>summary").click()
    wait_until(mobile,"want=>document.getElementById('ms-pro').open===want",arg=True)     # Firefox opens it a moment later
    wait_until(mobile, saved,arg=True)
    mobile.reload(); mobile.wait_for_selector("#ms-svg .ms-shape")
    assert mobile.evaluate("document.getElementById('ms-pro').open")
    # The page above still grows right after a reload: click once the summary has stopped moving.
    where=None
    for _ in range(60):
        now=mobile.evaluate("scrollY+document.querySelector('#ms-pro>summary').getBoundingClientRect().top")
        if now==where: break
        where=now; mobile.wait_for_timeout(400)
    mobile.locator("#ms-pro>summary").click(); wait_until(mobile, saved,arg=False)
    mobile.reload(); mobile.wait_for_selector("#ms-svg .ms-shape")
    assert not mobile.evaluate("document.getElementById('ms-pro').open")
    print("folded blocks remember their state",flush=True)
    print("mobile overview + map studio: no horizontal overflow",flush=True)
    assert not errors,errors
    assert not console_errors,console_errors
    browser.close()
