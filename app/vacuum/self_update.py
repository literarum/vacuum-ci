"""Update Vacuum in place from GitHub (v0.36.0). Standard library only: the launcher uses it too.

Before: a new version meant deleting the folder, downloading a ZIP and starting it again.
Now: Settings → «Обновление» checks GitHub, downloads the new version into
app/.vacuum-runtime/update/staged, and restarts Vacuum. The launcher puts the new files in place
before the server starts (apply_staged), so nothing is replaced under a running server.

What is replaced: only Vacuum's own files — the two launchers, README and app/ program files
(the same list update_manager accepts). What is never touched: settings (.env), databases,
recovered copies, the Python environment (.venv) and .vacuum-runtime (built-in Home Assistant
with the ECOVACS sign-in, logs). The previous program files are kept in
.vacuum-runtime/update/previous; a failed copy is rolled back from there at once.

Sources, in order:
1. the latest stable GitHub release with Vacuum-vX.Y.Z.zip (checked against the SHA-256 GitHub
   publishes for the asset, when it does);
2. otherwise the default branch: its app/vacuum/__init__.py gives the version, the branch ZIP
   the files.
The repository is public and needs no token. One saved for the earlier private repository
(VACUUM_GITHUB_TOKEN) may be expired or made for that repository only: then the same is asked without it.
No downloaded code is executed here: files are only unpacked and copied."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__

REPO = "literarum/vacuum-ci"       # the public repository; literarum/Vacuum is private and legacy (docs/IMPORT_STATUS.md)
BRANCH = "main"
API = "https://api.github.com/repos/" + REPO
MAX = 128 * 1024 ** 2
HOSTS = {"api.github.com", "github.com", "codeload.github.com", "objects.githubusercontent.com",
         "release-assets.githubusercontent.com", "raw.githubusercontent.com"}
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
# The same file list update_manager accepts for a side-by-side update.
TOP = {"README.md", ".gitignore", ".gitattributes", "Запустить Vacuum.cmd", "Запустить Vacuum.command"}
FILES = {"README.md", "Dockerfile", "compose.yaml", "requirements.txt", "requirements-dev.txt",
         ".env.example", ".gitignore", ".gitattributes", ".dockerignore", "launch.py", "desktop_center.py",
         "desktop_setup.py", "recovery.py", "update_manager.py", "startup.py", "tray.py", "install_tray.py",
         "requirements-desktop.txt", "release_fetch.py", "lan_discovery.py", "native_window.py",
         "install_optional.py", "acceptance.py"}
DIRS = ("vacuum", "docs", "tests")
REQUIRED = ("app/launch.py", "app/requirements.txt", "app/vacuum/__init__.py", "app/vacuum/main.py",
            "app/vacuum/app.py", "Запустить Vacuum.cmd", "Запустить Vacuum.command")
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class UpdateError(ValueError):
    """Shown to the person as is."""


class RepositoryUnavailable(UpdateError):
    """The version file is missing or the repository is private."""


def parse(version):
    version = str(version).lstrip("v")
    if not VERSION.fullmatch(version):
        raise UpdateError("Неверный номер версии")
    return tuple(map(int, version.split(".")))


def managed(rel: PurePosixPath) -> bool:
    """A file of the program (relative to the install folder), not the person's data."""
    parts = rel.parts
    if not parts or any(p in ("__pycache__", ".env", ".git", ".venv", ".vacuum-runtime") for p in parts):
        return False
    if len(parts) == 1:
        return parts[0] in TOP
    if parts[0] != "app":
        return False
    if len(parts) == 2:
        return parts[1] in FILES
    return parts[1] in DIRS and all(not p.startswith(".") for p in parts[2:])


# ---- GitHub -------------------------------------------------------------------------------

class Restricted(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        p = urlsplit(newurl)
        if p.scheme != "https" or p.hostname not in HOSTS or p.username or p.password or p.port not in (None, 443):
            raise UpdateError("GitHub перенаправил загрузку на неожиданный адрес")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        # The token is for GitHub's API only; signed download links carry their own access.
        if new is not None and p.hostname != "api.github.com":
            new.remove_header("Authorization")
        return new


def opener():
    return build_opener(Restricted())


def headers(token, accept="application/vnd.github+json"):
    h = {"User-Agent": "Vacuum-Updater", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = "Bearer " + token
    return h


def fetch(client, url, token, accept="application/vnd.github+json", limit=1024 * 1024):
    try:
        with client.open(Request(url, headers=headers(token, accept)), timeout=15) as r:
            raw = r.read(limit + 1)
    except HTTPError as exc:
        if token and exc.code in (401, 403):
            return fetch(client, url, None, accept, limit)
        if exc.code == 404:
            raise LookupError(url) from None
        if exc.code in (401, 403):
            raise UpdateError("GitHub отклонил ключ доступа или ограничил запросы. Проверьте ключ в настройках обновления "
                              "или повторите через час.") from None
        raise UpdateError(f"GitHub ответил ошибкой {exc.code}") from None
    except (URLError, TimeoutError, OSError):
        raise UpdateError("Нет связи с GitHub. Проверьте интернет и повторите.") from None
    if len(raw) > limit:
        raise UpdateError("Слишком большой ответ GitHub")
    return raw


def release(client, token):
    try:
        data = json.loads(fetch(client, API + "/releases/latest", token))
    except LookupError:
        return None
    tag = data.get("tag_name", "")
    if not isinstance(tag, str) or not re.fullmatch(r"v" + VERSION.pattern, tag) or data.get("draft") or data.get("prerelease"):
        return None
    name = f"Vacuum-{tag}.zip"
    assets = [a for a in data.get("assets", []) if isinstance(a, dict) and a.get("name") == name]
    if len(assets) != 1 or type(assets[0].get("size")) is not int or not 0 < assets[0]["size"] <= MAX:
        return None
    digest = assets[0].get("digest") or ""
    digest = digest[7:] if isinstance(digest, str) and digest.startswith("sha256:") else ""
    return {"version": tag[1:], "source": "release", "url": assets[0].get("url") or "",
            "accept": "application/octet-stream", "size": assets[0]["size"],
            "sha256": digest if re.fullmatch(r"[0-9a-f]{64}", digest) else "",
            "notes": str(data.get("body") or "")[:4000], "link": str(data.get("html_url") or "")}


def branch(client, token):
    try:
        text = fetch(client, f"{API}/contents/app/vacuum/__init__.py?ref={BRANCH}", token,
                     accept="application/vnd.github.raw", limit=64 * 1024).decode("utf-8", "replace")
    except LookupError:
        raise RepositoryUnavailable("Репозиторий Vacuum на GitHub закрыт или недоступен. Добавьте ключ доступа GitHub "
                          "в настройках обновления (только чтение) или попросите владельца открыть репозиторий.") from None
    m = re.search(r'__version__\s*=\s*"(' + VERSION.pattern + ')"', text)
    if not m:
        raise UpdateError("В репозитории не найден номер версии")
    return {"version": m.group(1), "source": "branch", "url": f"{API}/zipball/{BRANCH}",
            "accept": "application/vnd.github+json", "size": None, "sha256": "", "notes": "",
            "link": f"https://github.com/{REPO}/commits/{BRANCH}"}


def check(token=None, client=None, current=__version__):
    """What GitHub has. {'current','latest','available','source','notes','link'}."""
    client = client or opener()
    found = release(client, token)
    newest = branch(client, token) if found is None else found
    if found is not None and parse(found["version"]) <= parse(current):
        # No newer release yet: a newer default branch still counts.
        with_branch = None
        try:
            with_branch = branch(client, token)
        except UpdateError:
            pass
        if with_branch and parse(with_branch["version"]) > parse(found["version"]):
            newest = with_branch
    return {"current": current, "latest": newest["version"], "available": parse(newest["version"]) > parse(current),
            "source": newest["source"], "notes": newest["notes"], "link": newest["link"], "_pick": newest}


# ---- download and stage -------------------------------------------------------------------

def update_dir(root):
    return Path(root).resolve() / ".vacuum-runtime" / "update"


def download(client, pick, token, dest: Path, deadline=300):
    h = hashlib.sha256()
    size = 0
    end = time.monotonic() + deadline
    req = Request(pick["url"], headers=headers(token, pick["accept"]))
    try:
        with client.open(req, timeout=30) as r, dest.open("xb") as out:
            while True:
                if time.monotonic() > end:
                    raise UpdateError("Загрузка заняла слишком много времени. Повторите позже.")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX or (pick["size"] and size > pick["size"]):
                    raise UpdateError("Архив обновления больше ожидаемого")
                h.update(chunk)
                out.write(chunk)
    except HTTPError as exc:
        if token and exc.code in (401, 403) and not size:
            return download(client, pick, None, dest, deadline)
        raise UpdateError(f"GitHub не отдал архив (ошибка {exc.code})") from None
    except (URLError, TimeoutError, ConnectionError):
        raise UpdateError("Связь с GitHub прервалась во время загрузки. Повторите.") from None
    if pick["size"] and size != pick["size"]:
        raise UpdateError("Архив скачан не полностью. Повторите.")
    if pick["sha256"] and h.hexdigest() != pick["sha256"]:
        raise UpdateError("Контрольная сумма архива не совпала с опубликованной на GitHub")
    return h.hexdigest()


def unpack(archive: Path, stage: Path):
    """Only Vacuum's own files, from a ZIP with one top folder (release or GitHub branch ZIP)."""
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > 5000 or sum(x.file_size for x in members) > MAX:
            raise UpdateError("Архив обновления превышает допустимые размеры")
        tops = {PurePosixPath(x.filename).parts[0] for x in members if x.filename.strip("/")}
        if len(tops) != 1:
            raise UpdateError("Архив обновления устроен неожиданно")
        seen = set()
        for x in members:
            raw = x.filename
            path = PurePosixPath(raw)
            if "\\" in raw or ":" in raw or path.is_absolute() or ".." in path.parts:
                raise UpdateError("Небезопасный путь в архиве обновления")
            if x.is_dir():
                continue
            rel = PurePosixPath(*path.parts[1:])
            if not managed(rel):
                continue            # repository extras (.github, release notes) are not installed
            if any(p.rstrip(" .") != p or p.split(".")[0].upper() in RESERVED for p in rel.parts):
                raise UpdateError("Небезопасное имя файла в архиве обновления")
            kind = stat.S_IFMT(x.external_attr >> 16)
            if kind not in (0, stat.S_IFREG) or str(rel).casefold() in seen:
                raise UpdateError("Небезопасный или повторяющийся элемент архива")
            seen.add(str(rel).casefold())
            dest = stage.joinpath(*rel.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(x) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
            if rel.suffix in (".sh", ".command") and os.name != "nt":
                dest.chmod(0o755)
    for required in REQUIRED:
        if not (stage / required).is_file():
            raise UpdateError("Архив обновления неполный")
    m = re.search(r'__version__\s*=\s*"(' + VERSION.pattern + ')"',
                  (stage / "app/vacuum/__init__.py").read_text(encoding="utf-8", errors="replace"))
    if not m:
        raise UpdateError("В архиве обновления нет номера версии")
    return m.group(1)


def stage(root, info, token=None, client=None):
    """Download and unpack; the launcher installs it on the next start. Returns the READY data."""
    client = client or opener()
    pick = info["_pick"]
    base = update_dir(root)
    base.mkdir(parents=True, exist_ok=True)
    staged = base / "staged"
    shutil.rmtree(staged, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix="download-", dir=base) as temp:
        archive = Path(temp) / "vacuum.zip"
        digest = download(client, pick, token, archive)
        new = Path(temp) / "new"
        new.mkdir()
        version = unpack(archive, new)
        if parse(version) <= parse(info["current"]):
            raise UpdateError(f"В архиве версия {version}, она не новее установленной")
        os.replace(new, staged)
    ready = {"version": version, "from": info["current"], "source": pick["source"], "sha256": digest,
             "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    tmp = base / "READY.tmp"
    tmp.write_text(json.dumps(ready, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, base / "READY")
    return ready


def pending(root):
    try:
        return json.loads((update_dir(root) / "READY").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def last_result(root):
    try:
        return json.loads((update_dir(root) / "RESULT").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---- install (the launcher, before the server starts) --------------------------------------

def program_files(install: Path):
    out = set()
    for name in TOP:
        if (install / name).is_file():
            out.add(PurePosixPath(name))
    app = install / "app"
    for name in FILES:
        if (app / name).is_file():
            out.add(PurePosixPath("app", name))
    for d in DIRS:
        base = app / d
        if base.is_dir():
            for p in base.rglob("*"):
                rel = PurePosixPath(p.relative_to(install).as_posix())
                if p.is_file() and not p.is_symlink() and managed(rel):
                    out.add(rel)
    return out


def apply_staged(root, step=lambda title, detail="": None):
    """Put a downloaded version in place. Returns the RESULT data, or None if nothing was waiting.
    All-or-nothing: on any error the previous files come back."""
    root = Path(root).resolve()
    install = root.parent if root.name == "app" else root
    base = update_dir(root)
    ready = pending(root)
    staged = base / "staged"
    if ready is None:
        return None
    (base / "READY").unlink(missing_ok=True)
    result = {"version": ready.get("version"), "from": ready.get("from"), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        if not staged.is_dir() or not all((staged / r).is_file() for r in REQUIRED):
            raise UpdateError("Скачанное обновление неполное — скачайте его заново")
        step("Устанавливаем обновление", f"Vacuum {ready.get('from')} → {ready.get('version')}. Настройки, карты и история сохраняются.")
        new = {PurePosixPath(p.relative_to(staged).as_posix()) for p in staged.rglob("*") if p.is_file()}
        old = program_files(install)
        previous = base / "previous"
        shutil.rmtree(previous, ignore_errors=True)
        previous.mkdir(parents=True)
        for rel in sorted(old):
            dst = previous.joinpath(*rel.parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(install.joinpath(*rel.parts), dst)
        done = []
        try:
            for rel in sorted(new):
                dst = install.joinpath(*rel.parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".vacuum-new")
                shutil.copy2(staged.joinpath(*rel.parts), tmp)
                os.replace(tmp, dst)
                done.append(rel)
            for rel in sorted(old - new):           # files the new version no longer has
                install.joinpath(*rel.parts).unlink(missing_ok=True)
        except BaseException:
            for rel in done:
                if rel not in old:
                    install.joinpath(*rel.parts).unlink(missing_ok=True)
            for rel in old:
                src = previous.joinpath(*rel.parts)
                dst = install.joinpath(*rel.parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            raise
        for p in install.joinpath("app", "vacuum").rglob("__pycache__"):
            shutil.rmtree(p, ignore_errors=True)
        result.update(status="installed", files=len(new), removed=len(old - new))
    except Exception as exc:
        result.update(status="failed", error=str(exc)[:300] if isinstance(exc, UpdateError) else f"{type(exc).__name__}: {str(exc)[:200]}")
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    tmp = base / "RESULT.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, base / "RESULT")
    return result


def previous_version(root):
    """The version kept in .vacuum-runtime/update/previous, if a rollback is possible."""
    init = update_dir(root) / "previous" / "app" / "vacuum" / "__init__.py"
    try:
        m = re.search(r'__version__\s*=\s*"(' + VERSION.pattern + ')"', init.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    base = update_dir(root) / "previous"
    if not m or not all((base / r).is_file() for r in REQUIRED):
        return None
    return m.group(1)


def stage_rollback(root, current=__version__):
    """Put the previous version up for installation on the next start (SYS-02: safe rollback)."""
    version = previous_version(root)
    if not version:
        raise UpdateError("Предыдущей версии нет: откат возможен после обновления через это окно")
    base = update_dir(root)
    staged = base / "staged"
    shutil.rmtree(staged, ignore_errors=True)
    tmp = base / "staged.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(base / "previous", tmp)
    os.replace(tmp, staged)
    ready = {"version": version, "from": current, "source": "rollback", "sha256": "", "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    t = base / "READY.tmp"
    t.write_text(json.dumps(ready, ensure_ascii=False), encoding="utf-8")
    os.replace(t, base / "READY")
    return ready
