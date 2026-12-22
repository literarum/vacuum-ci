"""Install explicit optional desktop features in the stopped app environment."""
import subprocess,sys
from launch import ROOT,RUNTIME,lock,venv_python
PACKAGES={"window":"pywebview>=5,<7","discovery":"zeroconf>=0.132,<1","keyring":"keyring>=24,<26"}

def main(feature):
    if feature not in PACKAGES:raise ValueError("Неизвестный дополнительный компонент")
    py=venv_python()
    with lock(RUNTIME/"setup.lock"),lock(RUNTIME/"server.lock"):
        subprocess.check_call([str(py),"-m","pip","install",PACKAGES[feature]],cwd=ROOT)
        subprocess.check_call([str(py),"-m","pip","check"],cwd=ROOT)
    return 0

if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
