"""Optional native system tray. Requires explicitly installed desktop extras."""
import subprocess, sys, webbrowser
from pathlib import Path

def show(root,read_url):
    import pystray
    from PIL import Image, ImageDraw
    root=Path(root)
    if not pystray.Icon.HAS_MENU:
        raise RuntimeError("Эта графическая среда не поддерживает меню в системном трее")
    image=Image.new("RGBA",(64,64),(0,0,0,0));d=ImageDraw.Draw(image)
    d.rounded_rectangle((4,4,60,60),radius=14,fill="#145b50")
    d.ellipse((13,13,51,51),fill="#f0faf5",outline="#b8d8c7",width=2)
    d.ellipse((25,17,39,31),fill="#145b50")
    child=None
    def open_app(icon,item):
        nonlocal child
        url=read_url()
        if url: webbrowser.open(url)
        elif child is None or child.poll() is not None:
            child=subprocess.Popen([sys.executable,str(root/"launch.py")],cwd=root)
    def center(icon,item):
        subprocess.Popen([sys.executable,str(root/"launch.py"),"--desktop"],cwd=root)
    def status(icon,item):
        if icon.HAS_NOTIFICATION:
            icon.notify("Локальный сервер доступен" if read_url() else "Локальный сервер не запущен","Vacuum")
        else: center(icon,item)
    def close(icon,item): icon.stop()
    icon=pystray.Icon("vacuum",image,"Vacuum",menu=pystray.Menu(
        pystray.MenuItem("Открыть Vacuum",open_app,default=True),
        pystray.MenuItem("Центр запуска",center),
        pystray.MenuItem("Состояние приложения",status),
        pystray.MenuItem("Закрыть значок (сервер продолжит работу)",close)))
    # «Завершить работу и выйти» in the app stops the server: the icon goes away with it.
    from launch import watch_server
    watch_server(icon.stop)
    icon.run()
    return 0
