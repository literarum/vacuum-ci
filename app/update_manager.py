"""Offline, hash-checked side-by-side update. No downloaded code is executed."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile

# Reject runtime data and unexpected top-level archive members.
FILES={"README.md","Dockerfile","compose.yaml","requirements.txt","requirements-dev.txt",
       ".env.example",".gitignore",".gitattributes",".dockerignore","launch.py","desktop_center.py",
       "desktop_setup.py","recovery.py","update_manager.py","startup.py","tray.py","install_tray.py","requirements-desktop.txt","release_fetch.py","lan_discovery.py","native_window.py","install_optional.py","acceptance.py"}
DIRS={"vacuum","docs","tests",".github"}
# v0.26 layout: the folder holds one launcher per system and "app" with everything else.
TOP={"README.md",".gitignore",".gitattributes","Запустить Vacuum.cmd","Запустить Vacuum.command"}
def allowed_app(rel):
    return (len(rel.parts)==1 and rel.name in FILES) or (len(rel.parts)>1 and rel.parts[0] in DIRS-{".github"} and all(not p.startswith(".") for p in rel.parts))
def allowed(rel):
    if len(rel.parts)==1: return rel.name in TOP
    if rel.parts[0]==".github": return all(not p.startswith(".") for p in rel.parts[1:])
    return rel.parts[0]=="app" and allowed_app(PurePosixPath(*rel.parts[1:]))

def install_folder(root):
    """The folder the person sees: the parent of app/ (older layouts: the root itself)."""
    root=Path(root).resolve()
    return root.parent if root.name=="app" else root

def prepare_update(root,archive,expected_sha256,copy_data=False):
    from launch import load_config,save_config,lock
    from recovery import restore_copy
    root=Path(root).resolve()
    archive=Path(archive).resolve()
    if not re.fullmatch(r"[a-fA-F0-9]{64}",expected_sha256): raise ValueError("Нужна SHA-256 из независимого доверенного источника")
    if not archive.is_file() or archive.stat().st_size>128*1024**2: raise ValueError("Выберите ZIP-архив обновления до 128 МиБ")
    # Keep old installation untouched. Destination is unique; no overlay or execution.
    with lock(root/".vacuum-runtime/setup.lock"),lock(root/".vacuum-runtime/server.lock"):
        stage=Path(tempfile.mkdtemp(prefix="Vacuum-update-",dir=install_folder(root).parent))
        try:
            with archive.open("rb") as stream:
                digest=hashlib.sha256()
                for chunk in iter(lambda:stream.read(1024*1024),b""): digest.update(chunk)
                if digest.hexdigest()!=expected_sha256.lower(): raise ValueError("SHA-256 архива не совпадает")
                stream.seek(0)
                with zipfile.ZipFile(stream) as z:
                    members=z.infolist()
                    if len(members)>2000 or sum(x.file_size for x in members)>128*1024**2: raise ValueError("Архив превышает допустимые размеры")
                    seen=set()
                    for x in members:
                        raw=x.filename
                        path=PurePosixPath(raw)
                        if "\\" in raw or ":" in raw or path.is_absolute() or ".." in path.parts or path.parts[:1]!=("Vacuum",):
                            raise ValueError("Небезопасный путь в архиве")
                        if x.is_dir(): continue
                        rel=PurePosixPath(*path.parts[1:])
                        if not rel.parts or not allowed(rel) or any(p in ("__pycache__",".env",".git",".venv") for p in rel.parts):
                            raise ValueError("Неожиданный файл в архиве")
                        # Windows reserved names / alternate aliases and symlinks.
                        if any(p.rstrip(" .")!=p or p.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*[f"COM{i}" for i in range(1,10)],*[f"LPT{i}" for i in range(1,10)]} for p in rel.parts):
                            raise ValueError("Небезопасное имя файла в архиве")
                        kind=stat.S_IFMT(x.external_attr>>16)
                        if kind not in (0,stat.S_IFREG) or str(rel).casefold() in seen: raise ValueError("Небезопасный или повторяющийся элемент архива")
                        seen.add(str(rel).casefold())
                        dest=stage.joinpath(*rel.parts)
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        with z.open(x) as src,dest.open("xb") as out: shutil.copyfileobj(src,out)
                        if rel.suffix in (".sh",".command") and os.name!="nt": dest.chmod(0o755)
            for required in ("app/launch.py","app/requirements.txt","app/vacuum/main.py","app/vacuum/app.py","Запустить Vacuum.cmd","Запустить Vacuum.command"):
                if not (stage/required).is_file(): raise ValueError("Архив Vacuum неполный")
            app=stage/"app"
            if copy_data:
                cfg={};load_config(root/".env",cfg)
                provider=cfg.get("VACUUM_PROVIDER","simulator")
                if provider not in ("simulator","official","home_assistant"): raise ValueError("Неизвестный способ подключения")
                source=Path(cfg.get("VACUUM_DB",f"vacuum-{provider}.sqlite3"))
                if not source.is_absolute(): source=root/source
                if source.exists():
                    recovered=restore_copy(source,app/"recovered",provider)
                    cfg["VACUUM_DB"]=str(recovered)
                else: cfg.pop("VACUUM_DB",None)
                # The built-in Home Assistant keeps the ECOVACS sign-in and its own users in its
                # configuration: carry it over, without its history database, logs and venv.
                ha=root/".vacuum-runtime/homeassistant/config"
                if cfg.get("VACUUM_HA_MANAGED")=="1" and ha.is_dir() and not ha.is_symlink():
                    shutil.copytree(ha,app/".vacuum-runtime/homeassistant/config",symlinks=False,
                                    ignore=shutil.ignore_patterns("home-assistant_v2.db*","*.log","*.log.*","backups","tts","deps"))
                save_config(app/".env",cfg)
            return stage
        except BaseException:
            shutil.rmtree(stage)
            raise
