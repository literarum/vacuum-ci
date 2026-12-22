"""Optional system WebView for the local app, no privileged JS bridge."""
import re, subprocess, sys, webbrowser
from launch import ROOT,RUNTIME,read_url,wait_url,lock,watch_server

def show():
    import webview
    with lock(RUNTIME/"native-window.lock"):
        url=read_url()
        if not url:
            subprocess.Popen([sys.executable,str(ROOT/"launch.py"),"--no-browser"],cwd=ROOT)
            url=wait_url(60)
        if not url or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}",url):
            raise RuntimeError("Локальный сервер Vacuum не готов")
        try:
            window=webview.create_window("Vacuum",url=url,width=1250,height=850,min_size=(380,500),confirm_close=True)
            # «Завершить работу и выйти» stops the server: the window closes with it (no question asked).
            webview.start(lambda:watch_server(window.destroy,seen=True),debug=False)
        except Exception:
            webbrowser.open(url)
            raise
    return 0

if __name__=="__main__":
    raise SystemExit(show())
