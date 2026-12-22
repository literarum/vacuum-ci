"""CI smoke test of the double-click path: `launch.py --background --no-browser` must return at
once, the detached worker must prepare the environment and start the server, and «Выключить
Vacuum» must stop it again.  python tests/launcher_smoke.py  (run from app/)"""
import json, subprocess, sys, time, urllib.request
from pathlib import Path

APP=Path(__file__).resolve().parents[1]
STATE=APP/".vacuum-runtime/server.json"
LOG=APP/".vacuum-runtime/vacuum.log"
HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def health(url):
    try:
        with HTTP.open(url+"/api/health",timeout=2) as r: return json.loads(r.read()).get("ok") is True
    except OSError: return False

def main():
    start=time.monotonic()
    subprocess.run([sys.executable,str(APP/"launch.py"),"--background","--no-browser"],cwd=APP,check=True,timeout=60)
    returned=time.monotonic()-start
    print(f"launcher returned after {returned:.1f}s",flush=True)
    assert returned<30, "the double-click must not wait for installation"
    url=None
    while time.monotonic()-start<900:
        try:
            s=json.loads(STATE.read_text()); url=f"http://127.0.0.1:{s['port']}"
            if health(url): break
        except (OSError,ValueError,KeyError): pass
        time.sleep(2)
    else:
        print(LOG.read_text(errors="replace")[-4000:] if LOG.exists() else "no log"); raise SystemExit("server did not come up")
    print(f"server up at {url} after {time.monotonic()-start:.0f}s",flush=True)
    req=urllib.request.Request(url+"/api/system/quit",data=b"",method="POST",headers={"x-vacuum-client":"1"})
    print(HTTP.open(req,timeout=10).read().decode(),flush=True)
    end=time.monotonic()+30
    while time.monotonic()<end and health(url): time.sleep(1)
    assert not health(url), "«Завершить работу и выйти» stops the background server"
    print("stopped; log tail:\n"+LOG.read_text(errors="replace")[-600:])

if __name__=="__main__":
    main()
