"""Optional GUI smoke check. Run with a display, e.g. xvfb-run -a python tests/native_wizard_check.py."""
import tempfile
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import ImageGrab
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop_setup
import launch
import os

def walk(w):
    yield w
    for child in w.winfo_children():
        yield from walk(child)

with tempfile.TemporaryDirectory() as temp:
    path=Path(temp)/".env"
    launch.save_config(path,{"VACUUM_PROVIDER":"home_assistant","VACUUM_TOKEN":"a"*16,"HA_URL":"http://ha.local:8123","HA_TOKEN":"test-secret","HA_ENTITY":"vacuum.t30c"})
    original=tk.Tk.mainloop
    errors=[]
    def loop(self,*a,**k):
        def check():
            try:
                self.update_idletasks()
                widgets=list(walk(self))
                assert len([w for w in widgets if isinstance(w,ttk.Entry)])>=4
                assert len([w for w in widgets if isinstance(w,ttk.Entry) and w.cget("show")=="*"])==2
                if os.getenv("VACUUM_WIZARD_SCREENSHOT"):
                    x,y=self.winfo_rootx(),self.winfo_rooty()
                    ImageGrab.grab(bbox=(x,y,x+self.winfo_width(),y+self.winfo_height())).save(os.environ["VACUUM_WIZARD_SCREENSHOT"])
                next(w for w in widgets if isinstance(w,ttk.Button) and w.cget("text")=="Сохранить и запустить").invoke()
            except BaseException as exc:
                errors.append(exc)
                self.destroy()
        self.after(200,check)
        return original(self,*a,**k)
    tk.Tk.mainloop=loop
    messagebox.showinfo=lambda *a,**k:None
    def error(*a,**k):
        errors.append(a)
        raise AssertionError(a)
    messagebox.showerror=error
    result=desktop_setup.show(path,launch.load_config,launch.save_config,launch.validate_ha_url,lambda:None)
    assert not errors,errors
    assert result==2
    conf={};launch.load_config(path,conf)
    assert conf["HA_TOKEN"]=="test-secret" and conf["VACUUM_PROVIDER"]=="home_assistant"
    print("Native wizard smoke: PASS (test config; no server launch)")
