"""First launch with the ECOVACS account (v0.26, account-first since v0.27): Vacuum's built-in Home Assistant, end to end.

Started by tests/browser_run.py with VACUUM_HA_VENV=tests/fake_hass, so "installing" Home
Assistant is instant and the fake `hass` (tests/fake_ha.py in built-in mode) answers onboarding,
the token exchange and the ECOVACS config flow. Password "right-password" signs in.

Checks: with nothing else found the wizard opens the account sign-in by itself (no method
step, no demo, no API key); Home Assistant is started
in the background and reported ready; a wrong password is explained in plain words; the right
one finds the robot, the connection is tested and saved without a restart; the ECOVACS password
is never written to the settings file; Settings shows the built-in Home Assistant card."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_util import launch
base=os.getenv("VACUUM_TEST_URL","http://127.0.0.1:8767")
out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts"));out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=launch(pw)
    context=browser.new_context(viewport={"width":1280,"height":900},bypass_csp=True)
    page=context.new_page(); errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    # 422: the deliberate wrong password; 503: "still starting" while Home Assistant boots.
    page.on("console",lambda m:errors.append(m.text) if m.type=="error" and not any(c in m.text for c in ("422","503")) else None)
    page.goto(base)
    page.wait_for_selector("#setup-dialog[open]")
    page.wait_for_selector("[data-setup-step=details]:not([hidden])",timeout=30000)
    assert page.locator("#setup-title").inner_text()=="Вход в аккаунт ECOVACS" and page.locator("#setup-step-label").inner_text()=="Шаг 1 из 3"
    assert page.locator("#setup-account-form").is_visible() and page.locator("#setup-discover").is_hidden()
    assert page.locator("#setup-next").is_hidden() and page.locator("#setup-back").is_hidden(), "signing in is the only thing to do"
    assert page.locator("#setup-own-ha").is_visible() and not any(w in page.locator("#setup-dialog").inner_text() for w in ("Open API","Демо","демо"))
    assert page.evaluate("document.activeElement.id")=="setup-acc-user"
    page.screenshot(path=str(out/"account-1-sign-in.png"))
    assert page.locator("#setup-acc-country option").count()>20 and page.locator("#setup-acc-country").input_value()
    # v0.28: while Home Assistant starts, a real progress bar with a percentage is shown.
    page.wait_for_selector("#setup-local-progress[role=progressbar]:not([hidden])",timeout=20000)
    page.wait_for_function("+document.querySelector('#setup-local-progress').getAttribute('aria-valuenow')>0",timeout=20000)
    assert "%" in page.locator("#setup-local-progress").inner_text()
    page.screenshot(path=str(out/"account-1b-progress.png"))
    page.wait_for_function("[...document.querySelectorAll('#setup-local-steps li.ok')].some(li=>li.textContent.startsWith('Home Assistant готов'))",timeout=60000)
    page.wait_for_function("document.querySelector('#setup-local-progress').hidden",timeout=5000)   # the bar goes away once ready
    print("account: built-in Home Assistant started in the background",flush=True)
    page.locator("#setup-acc-user").fill("me@example.com")
    page.locator("#setup-acc-country").select_option("DE")
    page.locator("#setup-acc-pass").fill("wrong")
    page.locator("#setup-acc-go").click()
    page.wait_for_function("document.querySelector('#setup-local-steps').textContent.includes('не принял')",timeout=30000)
    assert page.locator("#setup-local-steps li.fail").count()==1
    assert page.locator("#setup-next").is_hidden()
    page.screenshot(path=str(out/"account-2-wrong-password.png"))
    page.locator("#setup-acc-pass").fill("right-password")
    page.locator("#setup-acc-pass").press("Enter")
    # v0.33: ECOVACS asks to confirm the new device with a code it e-mails (its answer 1013).
    page.wait_for_selector("#setup-acc-code-box:not([hidden])",timeout=30000)
    assert "m***@example.com" in page.locator("#setup-acc-code-text").inner_text()
    assert page.evaluate("document.activeElement.id")=="setup-acc-code"
    page.screenshot(path=str(out/"account-2b-code.png"))
    page.locator("#setup-acc-code").fill("111111"); page.locator("#setup-acc-code").press("Enter")
    page.wait_for_function("document.querySelector('#setup-local-steps').textContent.includes('Код не подошёл')",timeout=30000)
    assert page.locator("#setup-acc-code-box").is_visible(), "a wrong code keeps the code field"
    page.locator("#setup-acc-code").fill("246 810"); page.locator("#setup-acc-code-go").click()
    page.wait_for_function("document.querySelector('#setup-local-steps').textContent.includes('Найдено роботов: 1')",timeout=30000)
    assert page.locator("input[name=setup-device]").is_checked()
    assert page.locator("#setup-acc-pass").input_value()=="", "the password is cleared once used"
    assert page.locator("#setup-acc-code-box").is_hidden()
    page.screenshot(path=str(out/"account-3-signed-in.png"))
    print("account: wrong password explained, e-mailed code asked and checked, robot found",flush=True)
    # One robot: tested and saved without a single click.
    page.wait_for_selector("[data-setup-step=done]:not([hidden])",timeout=40000)
    assert not page.locator("#setup-checks li.fail").count() and "заряд 76%" in page.locator("#setup-checks").inner_text()
    assert page.locator("#setup-password").is_visible() and not page.locator("#setup-password-value").is_visible(), "the password is tucked away"
    saved=Path(os.environ["VACUUM_CONFIG_FILE"]).read_text()
    assert 'VACUUM_PROVIDER="home_assistant"' in saved and 'VACUUM_HA_MANAGED="1"' in saved and "HA_LOCAL_PASSWORD" in saved
    assert "right-password" not in saved and "me@example.com" not in saved, "the ECOVACS sign-in stays in Home Assistant"
    page.screenshot(path=str(out/"account-4-done.png"))
    page.locator("#setup-finish").click()
    page.wait_for_function("!document.querySelector('#setup-dialog').open")
    page.wait_for_function("document.querySelector('#banner-text').textContent.startsWith('Аккаунт ECOVACS')",timeout=15000)
    page.evaluate("window.settingsTab('settings-connection');location.hash='#settings'")
    page.wait_for_selector("#local-ha-card:not([hidden])",timeout=15000)
    assert "работает" in page.locator("#local-ha-state").inner_text().lower()
    page.locator("#local-ha-login").click()
    page.wait_for_selector("#local-ha-cred:not([hidden])")
    assert "vacuum" in page.locator("#local-ha-cred").inner_text()
    page.screenshot(path=str(out/"account-5-settings.png"))
    # The connection journal: every step of this run, the wrong password among them, no secrets.
    page.locator("#local-ha-card [data-journal]").click()
    page.wait_for_function("document.querySelector('#journal-list').textContent.includes('Home Assistant работает')",timeout=10000)
    text=page.locator("#journal-dialog").inner_text()
    assert "ECOVACS не принял" in text and "Вход в ECOVACS выполнен" in text and "Робот на связи" in text, text
    assert "right-password" not in text and "wrong-password" not in text and "me@example.com" not in text
    assert page.locator("#journal-pill").inner_text()=="Работает" and page.locator("#journal-retry").is_hidden()
    page.screenshot(path=str(out/"account-6-journal.png"))
    page.keyboard.press("Escape"); page.wait_for_function("!document.querySelector('#journal-dialog').open")
    print("account: the connection journal lists the steps without secrets",flush=True)
    print("account: saved without the ECOVACS password, settings show the built-in Home Assistant",flush=True)
    assert not errors, errors
    browser.close()
print("account check: ok")
