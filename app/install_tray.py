"""Explicit optional tray setup; does not modify a running environment."""
import subprocess
from launch import ROOT, RUNTIME, lock, venv_python

def main():
    py=venv_python()
    with lock(RUNTIME/"setup.lock"),lock(RUNTIME/"server.lock"):
        subprocess.check_call([str(py),"-m","pip","install","-r",str(ROOT/"requirements-desktop.txt")])
    return subprocess.call([str(py),str(ROOT/"launch.py"),"--tray"],cwd=ROOT)

if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        print("Системный трей недоступен:",type(exc).__name__,str(exc)[:200])
        raise SystemExit(1)
