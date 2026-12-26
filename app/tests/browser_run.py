"""Run every browser script against its own fresh server (#41): new temporary database and
settings file per script, free ports, the server stopped afterwards. No script depends on
what an earlier one left behind.

  python tests/browser_run.py                      # all scripts, Chromium
  VACUUM_BROWSER=firefox python tests/browser_run.py browser_check.py
Exit code is the number of failed scripts."""
import os, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent.parent
# script → (provider, fake Home Assistant: False | True (on the network) | "built-in" |
# "robot": a whole emulated home, tests/emulator.py)
SCRIPTS={"browser_v054_check.py":("simulator",False),"browser_release_check.py":("simulator",False),"browser_stop_check.py":("simulator",False),"browser_program_check.py":("simulator",False),"browser_modes_check.py":("simulator",False),"browser_feedback_check.py":("simulator",False),"browser_notify_check.py":("simulator",False),"browser_voice_check.py":("simulator",False),"browser_resources_check.py":("simulator",False),"browser_check.py":("simulator",False),"browser_v019_check.py":("simulator",False),"browser_v020_check.py":("simulator",False),"browser_a11y_check.py":("simulator",False),
         "browser_none_check.py":("",False),"browser_setup_check.py":("",True),
         "browser_account_check.py":("","built-in"),"browser_devices_check.py":("simulator",False),
         "browser_quit_check.py":("simulator",False),"browser_v037_check.py":("simulator",False),"browser_v038_check.py":("simulator",False),"browser_v040_check.py":("simulator",False),
         "browser_v041_check.py":("simulator",False),
         "browser_v042_check.py":("simulator",False),
         "browser_v043_check.py":("simulator",False),
         "browser_v044_check.py":("simulator",False),
         "browser_v045_check.py":("simulator",False),
         "browser_v046_check.py":("simulator",False),
         "browser_v047_check.py":("simulator",False),
         "browser_v048_check.py":("simulator",False),
         "browser_v049_check.py":("simulator",False),
         "browser_v050_check.py":("simulator",False),
         "browser_v052_check.py":("simulator",False),
         "browser_v053_check.py":("simulator",False),
         "browser_v056_check.py":("simulator",False),
         "browser_v057_check.py":("home_assistant","robot")}

def free_port():
    with socket.socket() as s: s.bind(("127.0.0.1",0)); return s.getsockname()[1]

def wait(url,proc,seconds=40):
    end=time.time()+seconds
    while time.time()<end:
        if proc.poll() is not None: raise RuntimeError("server exited early")
        try:
            with urllib.request.urlopen(url,timeout=2): return
        except OSError: time.sleep(0.4)
    raise RuntimeError("server did not start: "+url)

def wait_port(port,proc,seconds=20):
    end=time.time()+seconds
    while time.time()<end:
        if proc.poll() is not None: raise RuntimeError("fake Home Assistant exited early")
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=1): return
        except OSError: time.sleep(0.3)
    raise RuntimeError("fake Home Assistant did not start")

def start_server(args,procs,**kwargs):
    # On Windows terminate() can stop only the venv launcher, leaving Python
    # and its SQLite handles alive. Own the full test process tree instead.
    proc=subprocess.Popen(args,**kwargs)
    procs.append(proc)
    if os.name=="nt":
        import uuid, win32job
        job=win32job.CreateJobObject(None,"VacuumTest-"+uuid.uuid4().hex)
        info=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,info)
        win32job.AssignProcessToJobObject(job,int(proc._handle))
        proc.test_job=job
    return proc

@contextmanager
def isolated_directory():
    directory=tempfile.TemporaryDirectory(prefix="vacuum-browser-")
    try:
        yield directory.name
    finally:
        # Windows may hold SQLite files briefly even after the process tree exits.
        deadline=time.monotonic()+10
        while True:
            try:
                directory.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc,"winerror",None)!=32 or time.monotonic()>=deadline: raise
                time.sleep(.2)


def run(script,out):
    provider,needs_ha=SCRIPTS[script]
    with isolated_directory() as tmp:
        port=free_port(); procs=[]
        env={k:v for k,v in os.environ.items() if not k.startswith(("VACUUM_","ECOVACS_","HA_"))}
        env.update({"VACUUM_DB":str(Path(tmp)/"vacuum.sqlite3"),"VACUUM_CONFIG_FILE":str(Path(tmp)/".env"),"HA_EVENTS":"0","PYTHONUNBUFFERED":"1"})
        if provider: env["VACUUM_PROVIDER"]=provider
        if provider=="simulator": env["VACUUM_DEV_SIMULATOR"]="1"   # v0.27: the test double is for developers only
        if script=="browser_devices_check.py": env["VACUUM_LAN_BIND"]="127.0.0.1"   # «other devices», kept on this machine
        # The wizard prepares the built-in Home Assistant by itself: play it with the fake `hass`,
        # so no script ever downloads the real one.
        env.update({"VACUUM_HA_VENV":str(ROOT/"tests/fake_hass"),"VACUUM_HA_DIR":str(Path(tmp)/"ha"),"PYTHON":sys.executable})
        logs=open(Path(out)/(script+".server.log"),"w")
        try:
            if needs_ha=="built-in":
                # Vacuum's own Home Assistant, played by tests/fake_hass/bin/hass (no download).
                env["VACUUM_HA_CANDIDATES"]=f"http://127.0.0.1:{free_port()}"
                env["FAKE_HA_START_DELAY"]="6"
            elif needs_ha=="robot":
                sys.path[:0]=[str(ROOT),str(ROOT/"tests")]; from emulator import Home
                ha_port=free_port()
                start_server([sys.executable,str(ROOT/"tests/emulator.py"),str(ha_port),"20"],procs,cwd=ROOT,env={**env,"PYTHONPATH":str(ROOT)},stdout=logs,stderr=subprocess.STDOUT)
                wait_port(ha_port,procs[0]); env.update({**Home.ENV,"HA_URL":f"http://127.0.0.1:{ha_port}","VACUUM_LOCAL_HA":"0","VACUUM_TOKEN":"browser-test-password"})
            elif needs_ha:
                ha_port=free_port()
                start_server([sys.executable,str(ROOT/"tests/fake_ha.py"),str(ha_port)],procs,cwd=ROOT,stdout=logs,stderr=subprocess.STDOUT)
                env["FAKE_HA_URL"]=f"http://127.0.0.1:{ha_port}"
                env["VACUUM_HA_CANDIDATES"]=env["FAKE_HA_URL"]   # the wizard "finds" it on the network
            env.setdefault("VACUUM_HA_CANDIDATES","http://127.0.0.1:1")
            target=["vacuum.main:app"] if provider else ["--app-dir","tests","browser_server:app"]
            if script=="browser_feedback_check.py": target=["--app-dir","tests","feedback_server:app"]
            server=start_server([sys.executable,"-m","uvicorn",*target,"--host","127.0.0.1","--port",str(port)],procs,cwd=ROOT,env=env,stdout=logs,stderr=subprocess.STDOUT)
            wait(f"http://127.0.0.1:{port}/api/health",server)
            if needs_ha is True: wait_port(ha_port,procs[0])
            test_env={**env,"VACUUM_TEST_URL":f"http://127.0.0.1:{port}","VACUUM_SCREENSHOTS":str(out)}
            for k in ("CHROMIUM_PATH","VACUUM_BROWSER","AXE_PATH"):
                if os.getenv(k): test_env[k]=os.environ[k]
            r=subprocess.run([sys.executable,str(ROOT/"tests"/script)],cwd=ROOT,env=test_env,timeout=600)
            return r.returncode
        finally:
            for p in reversed(procs):
                if hasattr(p,"test_job"):
                    import win32job
                    job=p.test_job
                    win32job.TerminateJobObject(job,1)
                    deadline=time.monotonic()+10
                    while win32job.QueryInformationJobObject(job,win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                        if time.monotonic()>deadline: raise RuntimeError("Browser server still running")
                        time.sleep(.05)
                    job.Close()
                else: p.terminate()
                try: p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
            logs.close()

def main(names):
    out=Path(os.getenv("VACUUM_SCREENSHOTS","artifacts")).resolve(); out.mkdir(parents=True,exist_ok=True)
    failed=[]
    for script in names or list(SCRIPTS):
        if script not in SCRIPTS: raise SystemExit("unknown script: "+script)
        print(f"== {script} ({os.getenv('VACUUM_BROWSER','chromium')})",flush=True)
        try: code=run(script,out)
        except (RuntimeError,subprocess.TimeoutExpired) as exc: print("   ",exc,flush=True); code=1
        print(f"== {script}: {'ok' if code==0 else 'FAILED'}",flush=True)
        if code: failed.append(script)
    if failed: print("failed:",", ".join(failed))
    return len(failed)

if __name__=="__main__":
    raise SystemExit(main(sys.argv[1:]))
