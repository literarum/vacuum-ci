"""Shared launcher for the browser scripts: VACUUM_BROWSER=chromium|firefox|webkit (default chromium).

CHROMIUM_PATH points Chromium at a pre-installed binary; Firefox and WebKit use the browsers
installed by `playwright install firefox webkit` (CI matrix job)."""
import os

def launch(pw):
    name=os.getenv("VACUUM_BROWSER","chromium")
    if name not in ("chromium","firefox","webkit"): raise SystemExit("VACUUM_BROWSER must be chromium, firefox or webkit")
    if name=="chromium": return pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None,args=["--no-sandbox"])
    return getattr(pw,name).launch()
