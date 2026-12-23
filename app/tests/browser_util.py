"""Shared launcher for the browser scripts: VACUUM_BROWSER=chromium|firefox|webkit (default chromium).

CHROMIUM_PATH points Chromium at a pre-installed binary; Firefox and WebKit use the browsers
installed by `playwright install firefox webkit` (CI matrix job)."""
import os

def launch(pw):
    name=os.getenv("VACUUM_BROWSER","chromium")
    if name not in ("chromium","firefox","webkit"): raise SystemExit("VACUUM_BROWSER must be chromium, firefox or webkit")
    if name=="chromium": return pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None,args=["--no-sandbox"])
    return getattr(pw,name).launch()


def wait_until(page, expression, *, arg=None, timeout=30000):
    """WebKit blocks the string eval used by Playwright wait_for_function under CSP."""
    if page.context.browser.browser_type.name != "webkit":
        return page.wait_for_function(expression, arg=arg, timeout=timeout)
    import time
    deadline = time.monotonic() + timeout / 1000
    while True:
        value = page.evaluate(expression, arg)
        if value:
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Condition not met within {timeout} ms: {expression}")
        page.wait_for_timeout(100)
