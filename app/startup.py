"""Opt-in per-user login launcher. Never modifies system-wide settings."""
import os, sys, hashlib, plistlib
from pathlib import Path

def startup_entry(root,python=None,platform=None,home=None,environ=None):
    root=Path(root).resolve(); python=Path(python or sys.executable).resolve()
    platform=platform or sys.platform; home=Path(home or Path.home()); env=os.environ if environ is None else environ
    args=[str(python),str(root/"launch.py"),"--background","--no-browser"]   # quietly, no browser tab at login
    # Per-install identifier avoids clobbering unrelated application entries.
    ident="local.vacuum."+hashlib.sha256(str(root).encode()).hexdigest()[:12]
    if any(any(ord(c)<32 for c in a) for a in args): raise ValueError("Путь содержит недопустимые управляющие символы")
    if platform=="win32":
        if not env.get("APPDATA"): raise ValueError("Не найдена папка APPDATA")
        folder=Path(env["APPDATA"])/"Microsoft/Windows/Start Menu/Programs/Startup"
        # Use WSH, not a shell batch with percent expansion.
        # WScript.Shell.Run expands %VAR%; reject percent paths.
        if any("%" in x for x in args): raise ValueError("Символ % в пути не поддерживается автозапуском Windows")
        import subprocess
        cmd=subprocess.list2cmdline(args)
        content='Set shell = CreateObject("WScript.Shell")\r\nshell.Run "'+cmd.replace('"','""')+'", 0, False\r\n'
        return folder/(ident+".vbs"),content.encode("utf-16")
    if platform=="darwin":
        data=plistlib.dumps({"Label":ident,"ProgramArguments":args,"RunAtLoad":True})
        return home/"Library/LaunchAgents"/(ident+".plist"),data
    if platform.startswith("linux"):
        # Two escape layers: desktop entry string and Exec quoting. %% is a literal percent.
        def quote(a):
            a=a.replace("%","%%")
            a="".join("\\"+c if c in '\\"$`' else c for c in a)
            return '"'+a.replace("\\","\\\\")+'"'
        folder=Path(env.get("XDG_CONFIG_HOME") or home/".config")/"autostart"
        data=("[Desktop Entry]\nType=Application\nName=Vacuum Desktop Center\nExec="+" ".join(map(quote,args))+"\nTerminal=false\n").encode()
        return folder/(ident+".desktop"),data
    raise ValueError("Автозапуск не поддерживается на этой платформе")

def set_startup(root,enabled,**kwargs):
    path,data=startup_entry(root,**kwargs)
    # Only remove a file that matches our own generated entry.
    if path.is_symlink(): raise ValueError("Запись автозапуска является символической ссылкой; изменение отклонено")
    if path.exists() and path.read_bytes()!=data: raise ValueError("Существующая запись автозапуска отличается; удалите её вручную")
    if not enabled:
        path.unlink(missing_ok=True);return path
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        with path.open("xb") as f: f.write(data)
    return path
