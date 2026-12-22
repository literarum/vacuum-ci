"""GUI smoke test for the launcher center; no robot/network side effects."""
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import tempfile
import os
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop_center,launch

def walk(w):
    yield w
    for c in w.winfo_children(): yield from walk(c)
original=tk.Tk.mainloop
errors=[]
def loop(self,*a,**kw):
    def check():
        try:
            self.update_idletasks()
            buttons=[w for w in walk(self) if isinstance(w,ttk.Button)]
            assert len(buttons)==10
            if os.getenv("VACUUM_CENTER_SCREENSHOT"):
                from PIL import ImageGrab
                x,y=self.winfo_rootx(),self.winfo_rooty()
                ImageGrab.grab(bbox=(x,y,x+self.winfo_width(),y+self.winfo_height())).save(os.environ["VACUUM_CENTER_SCREENSHOT"])
            next(w for w in buttons if w.cget("text")=="Закрыть центр запуска").invoke()
        except BaseException as exc:
            errors.append(exc);self.destroy()
    self.after(200,check)
    return original(self,*a,**kw)
tk.Tk.mainloop=loop
with tempfile.TemporaryDirectory() as tmp:
    assert desktop_center.show(Path(tmp),lambda:None,launch.load_config,launch.save_config,launch.lock,Path(tmp)/"runtime")==0
assert not errors,errors
print("Native launcher smoke PASS")
