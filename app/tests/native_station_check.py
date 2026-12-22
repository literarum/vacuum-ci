"""Optional native smoke test: xvfb-run -a python tests/native_station_check.py."""
import tempfile, os, sys, json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import ImageGrab
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop_setup, launch

def walk(w):
    yield w
    for child in w.winfo_children():yield from walk(child)
def button(root,text):
    return next(w for w in walk(root) if isinstance(w,ttk.Button) and w.cget("text")==text)
with tempfile.TemporaryDirectory() as temp:
    path=Path(temp)/".env"
    launch.save_config(path,{"VACUUM_PROVIDER":"home_assistant","VACUUM_TOKEN":"a"*16,"HA_URL":"http://ha.local:8123","HA_TOKEN":"test-secret","HA_ENTITY":"vacuum.deebot","HA_STATION_ENTITY":"sensor.deebot_station","HA_CONTROLS":'{"wash":"button.deebot_wash"}'})
    original=tk.Tk.mainloop;errors=[]
    def loop(self,*a,**k):
        def check():
            try:
                button(self,"Дополнительно: станция и датчики…").invoke()
                self.update_idletasks()
                win=next(w for w in walk(self) if isinstance(w,tk.Toplevel))
                assert len([w for w in walk(win) if isinstance(w,ttk.Entry)])==18
                notebook=next(w for w in walk(win) if isinstance(w,ttk.Notebook))
                assert len(notebook.tabs())==2
                if os.getenv("VACUUM_STATION_SCREENSHOT"):
                    self.update()
                    x,y=win.winfo_rootx(),win.winfo_rooty()
                    ImageGrab.grab(bbox=(x,y,x+win.winfo_width(),y+win.winfo_height())).save(os.environ["VACUUM_STATION_SCREENSHOT"])
                button(win,"Применить к настройкам подключения").invoke()
                button(self,"Сохранить и запустить").invoke()
            except BaseException as exc:
                errors.append(exc);self.destroy()
        self.after(250,check)
        return original(self,*a,**k)
    tk.Tk.mainloop=loop
    messagebox.showinfo=lambda *a,**k:None
    def error(*a,**k):errors.append(a);raise AssertionError(a)
    messagebox.showerror=error
    result=desktop_setup.show(path,launch.load_config,launch.save_config,launch.validate_ha_url,lambda:None)
    assert not errors,errors
    assert result==2
    conf={};launch.load_config(path,conf)
    assert conf["HA_TOKEN"]=="test-secret" and conf["HA_STATION_ENTITY"]=="sensor.deebot_station"
    assert json.loads(conf["HA_CONTROLS"])["wash"]=="button.deebot_wash"
    print("Native station setup PASS (synthetic configuration, no robot connection)")
