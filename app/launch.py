"""One-click local launcher. Standard library only until the venv is ready.

Double-clicking «Запустить Vacuum» runs `launch.py --background`: this returns at once and leaves
a detached worker that shows a progress page in the browser, prepares the Python environment on
the first run, starts the Vacuum server in the background (which in turn starts the built-in
Home Assistant if it is used) and then moves the page to Vacuum itself. A second double-click
just opens the running Vacuum. Output goes to app/.vacuum-runtime/vacuum.log, not a console."""
import argparse
import contextlib
import hashlib
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from urllib.parse import urlsplit
import venv
import webbrowser

ROOT = Path(__file__).resolve().parent
INSTALL = ROOT.parent                     # the folder the person sees: one launcher and "app"
RUNTIME = ROOT / ".vacuum-runtime"
LOG = RUNTIME / "vacuum.log"
LAUNCHERS = {"win32": "Запустить Vacuum.cmd", "darwin": "Запустить Vacuum.command", "linux": "Запустить Vacuum.command"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # Windows: no console flashes for pip
VENV = ROOT / ".venv"
STATE = RUNTIME / "server.json"
REQUIREMENTS = ROOT / "requirements.txt"
SUPPORTED = (3, 11) <= sys.version_info[:2] <= (3, 13)
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Locked(Exception):
    pass


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        if f.tell() == 0:
            f.write(b"\0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise Locked from e
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


# Shared with the in-app setup (vacuum/setup.py); standard library only.
from vacuum.config import load_config, save_config  # noqa: E402


def validate_ha_url(value):
    p = urlsplit(value)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError("Адрес Home Assistant должен начинаться с http(s) и не содержать логина, пароля, параметров или #")
    # Accessing port also validates an explicit port.
    _ = p.port
    return value.rstrip("/")


def configure():
    path = ROOT / ".env"
    config = {}
    load_config(path, config)
    old = config.get("VACUUM_PROVIDER", "none")
    print("НАСТРОЙКА ПОДКЛЮЧЕНИЯ VACUUM (запасной путь)\n"
          "Проще всего: дважды щёлкните «Запустить Vacuum» и войдите аккаунтом ECOVACS в окне браузера.\n"
          "Здесь можно указать только свой Home Assistant.")
    if input("Продолжить? [д/N] ").strip().lower() not in ("y", "yes", "д", "да"):
        return 0
    provider = "home_assistant"
    def ask(key, title, default="", secret=False):
        previous = config.get(key, default)
        hint = " [Enter — оставить прежнее]" if previous and secret else f" [{previous}]" if previous else ""
        value = (getpass.getpass if secret else input)(title + hint + ": ")
        value = value or previous
        if not value:
            raise ValueError(f"{key}: значение не может быть пустым")
        config[key] = value
        return value
    # The user chooses a local password; do not display or log it.
    token = ask("VACUUM_TOKEN", "Локальный пароль Vacuum (от 16 символов)", secret=True)
    if len(token) < 16 or len(token) > 512:
        raise ValueError("Локальный пароль должен содержать от 16 до 512 символов")
    if provider == "home_assistant":
        config["HA_URL"] = validate_ha_url(ask("HA_URL", "Адрес Home Assistant", "http://homeassistant.local:8123"))
        ask("HA_TOKEN", "Долгоживущий токен Home Assistant", secret=True)
        if not re.fullmatch(r"vacuum\.[a-z0-9_]+", ask("HA_ENTITY", "Идентификатор робота", "vacuum.deebot")):
            raise ValueError("Ожидается идентификатор вида vacuum.deebot")
    if provider != old and config.get("VACUUM_DB"):
        print("Способ подключения изменён. Путь к базе будет сброшен; прежний файл базы НЕ удаляется.")
        config.pop("VACUUM_DB", None)
    for key in ("ECOVACS_AK", "ECOVACS_NICK", "ECOVACS_REGION"):   # retired Open API settings
        config.pop(key, None)
    config["VACUUM_PROVIDER"] = provider
    print("Настройки сохраняются локально в .env. Команды роботу не отправляются.")
    print("Переменные окружения оболочки могут переопределять эти настройки. Перезапустите Vacuum для применения.")
    if input("Сохранить настройки? [д/N] ").strip().lower() not in ("y","yes","д","да"):
        print("Отменено; изменений нет.")
        return 0
    save_config(path, config)
    print("Сохранено. Выключите Vacuum (кнопка «Завершить работу и выйти» внизу боковой панели) и снова дважды щёлкните «Запустить Vacuum».")
    return 0


def fingerprint():
    return hashlib.sha256(REQUIREMENTS.read_bytes() +
                          f"\n{sys.version_info.major}.{sys.version_info.minor}".encode()).hexdigest()


def venv_python():
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def call(args):
    subprocess.run([str(x) for x in args], cwd=ROOT, check=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)


def prepare(step=lambda title, detail="": None):
    py = venv_python()
    marker = VENV / ".vacuum-requirements"
    if not py.exists():
        step("Готовим Vacuum к первому запуску", "Создаём отдельное окружение Python. Это делается один раз.")
        print("Создаётся изолированное окружение Python...", flush=True)
        venv.EnvBuilder(with_pip=True).create(VENV)
    # A relocated or damaged venv must fail visibly; never delete user files.
    call([py, "-c", "import sys; assert (3,11)<=sys.version_info[:2]<=(3,13)"])
    expected = fingerprint()
    if not marker.exists() or marker.read_text().strip() != expected:
        step("Устанавливаем компоненты Vacuum", "Один раз после установки или обновления — от одной до трёх минут, нужен интернет.")
        print("Устанавливаются зависимости приложения (при первом запуске нужен интернет)...", flush=True)
        call([py, "-m", "pip", "install", "--disable-pip-version-check", "-r", REQUIREMENTS])
        call([py, "-m", "pip", "check"])
        call([py, "-c", "import vacuum.main"])
        marker.write_text(expected)
    else:
        try:
            call([py, "-c", "import vacuum.main"])
        except subprocess.CalledProcessError:
            marker.unlink(missing_ok=True)
            raise RuntimeError("Окружение неполное. Запустите Vacuum ещё раз, чтобы восстановить зависимости.")
    return py


def read_url():
    try:
        state = json.loads(STATE.read_text())
        port, nonce = state["port"], state["nonce"]
        if type(port) is not int or not 1024 <= port <= 65535 or not re.fullmatch(r"[0-9a-f]{32}", nonce):
            return None
        url = f"http://127.0.0.1:{port}"
        with HTTP.open(url + "/api/health", timeout=.7) as response:
            data = json.loads(response.read(4096))
        if data.get("instance") == nonce and data.get("ok") is True:
            return url
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def watch_server(on_gone, interval=1.0, misses=3, seen=None, stop=None):
    """«Завершить работу и выйти» (v0.34.1): the desktop window and the tray icon close themselves
    once the server they belong to is gone. Calls on_gone() after the server answered at least once
    and then stopped answering `misses` times in a row. Runs in a daemon thread."""
    def run():
        up, missed = bool(seen), 0
        while not (stop and stop.is_set()):
            if read_url():
                up, missed = True, 0
            elif up:
                missed += 1
                if missed >= misses:
                    try:
                        on_gone()
                    finally:
                        return
            time.sleep(interval)
    t = threading.Thread(target=run, daemon=True, name="vacuum-watch-server")
    t.start()
    return t


def wait_url(seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        url = read_url()
        if url:
            return url
        time.sleep(.2)
    return None


def show_url(url, browser):
    interactive = sys.stdout is not None and sys.stdout.isatty()
    print(f"Vacuum: {url}" + ("\nНе закрывайте это окно; Ctrl+C останавливает локальный сервер." if interactive else ""), flush=True)
    if browser:
        try:
            if not webbrowser.open(url):
                print("Откройте адрес выше в браузере.", flush=True)
        except Exception:
            print("Откройте адрес выше в браузере.", flush=True)


def reserve():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            # Reuse 8000 right after a restart (TIME_WAIT); Windows' flag would allow hijacking instead.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", 8000))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        return sock
    except BaseException:
        sock.close()
        raise


def serve(browser):
    import uvicorn
    from vacuum.app import create_app
    with lock(RUNTIME / "server.lock"):
        sock = reserve()
        nonce = secrets.token_hex(16)
        os.environ["VACUUM_LAUNCH_INSTANCE"] = nonce
        # The in-app connection setup saves to the same file this launcher reads.
        os.environ["VACUUM_CONFIG_FILE"] = str(ROOT / ".env")
        temp = STATE.with_suffix(".tmp")
        temp.write_text(json.dumps({"port": sock.getsockname()[1], "nonce": nonce}))
        temp.replace(STATE)
        application = create_app()
        server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=sock.getsockname()[1],
                                               log_level="info", access_log=False,
                                               timeout_graceful_shutdown=10))
        application.state.uvicorn_server = server   # "Turn off Vacuum" in the app stops this server
        def ready():
            url = wait_url()
            if url and not server.should_exit:
                show_url(url, browser)
        threading.Thread(target=ready, daemon=True).start()
        def last_resort():
            # «Завершить работу и выйти»: a process without a window must not linger if the
            # shutdown hangs (a stuck Home Assistant stop, a client that never disconnects).
            while not server.should_exit:
                time.sleep(0.5)
            time.sleep(120)
            os._exit(0)
        threading.Thread(target=last_resort, daemon=True).start()
        try:
            server.run(sockets=[sock])
            return 0 if server.started else 1
        finally:
            sock.close()
            STATE.unlink(missing_ok=True)


# ---- one double-click: background start --------------------------------------------------

def migrate_old_layout(install=None, root=None):
    """Up to v0.25 everything lived next to the launcher. Move the person's own data (settings,
    databases, recovered copies) into app/ once; nothing is deleted, nothing is overwritten."""
    install, root = Path(install or INSTALL), Path(root or ROOT)
    if root.parent != install or root.name != "app":
        return []
    moved = []
    names = [".env", "recovered", *(p.name for p in install.glob("*.sqlite3*"))]
    for name in names:
        src, dst = install / name, root / name
        if src.exists() and not src.is_symlink() and not dst.exists():
            os.replace(src, dst)
            moved.append(name)
    return moved


def tidy_folder(install=None, platform=None, marker=None):
    """Leave one thing to double-click: hide everything else in the folder, once. Hidden, not
    removed: «Показать скрытые файлы» brings it all back, and git and updates do not care."""
    install, platform = Path(install or INSTALL), platform or sys.platform
    marker = Path(marker or RUNTIME / "folder-tidied")
    mine = LAUNCHERS.get("linux" if platform.startswith("linux") else platform)
    if marker.exists() or not mine or not (install / mine).exists():
        return []
    hide = sorted(p.name for p in install.iterdir() if p.name != mine and p.name not in (".", ".."))
    if platform == "win32":
        import ctypes
        for name in hide:
            path = str(install / name)
            attrs = ctypes.windll.kernel32.GetFileAttributesW(path)
            if attrs != -1 and attrs != 0xFFFFFFFF:
                ctypes.windll.kernel32.SetFileAttributesW(path, attrs | 0x2)   # FILE_ATTRIBUTE_HIDDEN
    elif platform == "darwin":
        import stat
        for name in hide:
            path = install / name
            with contextlib.suppress(OSError, AttributeError):
                os.chflags(path, os.lstat(path).st_flags | stat.UF_HIDDEN)
    else:
        # GNOME Files, Dolphin, Nemo and others read ".hidden" (one name per line).
        listed = install / ".hidden"
        old = set(listed.read_text(encoding="utf-8").split("\n")) if listed.exists() else set()
        listed.write_text("\n".join(sorted((old | {n for n in hide if not n.startswith(".")}) - {""})) + "\n", encoding="utf-8")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("hidden: " + ", ".join(hide) + "\n", encoding="utf-8")
    return hide


def log_tail(lines=25, path=None):
    try:
        text = Path(path or LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    # Never echo anything that looks like a secret assignment.
    out = [x for x in text.splitlines()[-lines:] if not re.search(r"(TOKEN|PASSWORD|_AK)\s*=", x)]
    return "\n".join(out)


PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Vacuum запускается</title><meta name="color-scheme" content="dark light"><style>
/* The calm design of the app itself (style.css v5): graphite or off-white, one flat card, one accent. */
:root{--bg:#0e0f13;--card:#16171c;--ink:#ececf1;--muted:#9a9ba6;--line:#26272e;--track:#22232a;--accent:#8f8af0;--fill:#5a54c4;--ok:#5fc59a;--bad:#f08a9c;--bad-bg:#2a1a1f}
@media (prefers-color-scheme:light){:root{--bg:#f4f4f6;--card:#fff;--ink:#17181c;--muted:#5d5e69;--line:#e3e3e8;--track:#ececf0;--accent:#4f48c4;--fill:#4f48c4;--ok:#1f7a55;--bad:#b3243f;--bad-bg:#fcecef}}
*{box-sizing:border-box}html{background:var(--bg)}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;color:var(--ink);background:var(--bg);
font:15px/1.5 Inter,"Segoe UI Variable","Segoe UI",-apple-system,BlinkMacSystemFont,Roboto,sans-serif}
main{width:min(460px,100%);padding:28px 28px 22px;border-radius:16px;background:var(--card);border:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;margin-bottom:22px}
.logo{width:28px;height:28px;border-radius:8px;flex:none;display:grid;place-items:center;background:var(--fill)}
.logo::after{content:"";width:10px;height:10px;border-radius:50%;border:2px solid #fff}
.brand b{font-size:15px;font-weight:620}.brand span{font-size:13px;color:var(--muted);margin-left:6px}
h1{font-size:20px;line-height:1.3;margin:0 0 4px;font-weight:640;letter-spacing:-.01em}p{margin:0;color:var(--muted)}
.bar{height:4px;border-radius:99px;background:var(--track);margin:20px 0 18px;overflow:hidden}
.bar i{display:block;height:100%;width:34%;border-radius:inherit;background:var(--fill);transition:width .6s ease}
.busy .bar i{animation:w 2.4s ease-in-out infinite}@keyframes w{50%{opacity:.6}}
ol{list-style:none;margin:0;padding:0;display:grid;gap:8px}li{display:flex;align-items:center;gap:10px;color:var(--muted);font-size:14px}
li::before{content:"";width:16px;height:16px;border-radius:50%;flex:none;border:1.5px solid var(--line)}
li.now{color:var(--ink);font-weight:600}li.now::before{border:2px solid var(--track);border-top-color:var(--accent);animation:s 1s linear infinite}
li.done{color:var(--ink)}li.done::before{border:0;background:var(--ok);-webkit-mask:radial-gradient(circle,#000 0 58%,transparent 60%);mask:radial-gradient(circle,#000 0 58%,transparent 60%)}
@keyframes s{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){li.now::before,.busy .bar i{animation:none}li.now::before{border-color:var(--accent)}}
.problem{display:none;margin-top:18px;padding:12px 14px;border-radius:10px;background:var(--bad-bg);border:1px solid var(--line)}
.bad .problem{display:block}.bad small{display:none}.bad h1{color:var(--bad)}.bad ol,.bad .bar{display:none}.problem p{color:var(--ink)}
button{margin-top:12px;font:inherit;font-size:14px;font-weight:600;color:#fff;border:0;border-radius:8px;padding:8px 16px;background:var(--fill);cursor:pointer}
button:hover{filter:brightness(1.08)}button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
details{margin-top:12px}summary{cursor:pointer;color:var(--muted);font-size:13px}
pre{white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Consolas,monospace;max-height:240px;overflow:auto;background:var(--track);padding:10px;border-radius:8px}
small{display:block;margin-top:20px;padding-top:14px;border-top:1px solid var(--line);color:var(--muted);font-size:12.5px}
@media (max-width:420px){main{padding:22px 18px 18px}h1{font-size:18px}}</style></head>
<body class="busy"><main id="m" aria-live="polite"><div class="brand"><div class="logo" aria-hidden="true"></div><div><b>Vacuum</b><span>центр управления роботом</span></div></div>
<h1 id="t">Запускаем Vacuum</h1><p id="d">Секунду…</p>
<div class="bar" role="progressbar" aria-label="Ход запуска" aria-valuemin="0" aria-valuemax="3" aria-valuenow="0"><i id="b"></i></div>
<ol id="s"><li>Окружение Python</li><li>Компоненты Vacuum</li><li>Запуск центра управления</li></ol>
<div class="problem" id="x"><p id="e"></p><button id="r" type="button">Попробовать снова</button>
<details><summary>Подробности для поддержки</summary><pre id="l"></pre></details></div>
<small>Это окно само откроет Vacuum, когда всё будет готово.</small></main>
<script>
const $=id=>document.getElementById(id);
function show(s){const st=s.url?3:(s.stage||0),li=[...$("s").children];
li.forEach((x,i)=>{x.className=i<st?"done":i===st?"now":"";x.setAttribute("aria-current",i===st?"step":"false")});
$("b").style.width=Math.max(8,Math.round((st+(s.url?0:.5))/3*100))+"%";$("b").parentNode.setAttribute("aria-valuenow",st);
const bad=!!s.error;$("m").classList.toggle("bad",bad);document.body.classList.toggle("busy",!bad&&!s.url);
$("t").textContent=s.url?"Vacuum готов":bad?"Vacuum не запустился":s.title;$("d").textContent=s.url?"Открываем центр управления…":bad?"":(s.detail||"");
$("e").textContent=s.error||"";$("l").textContent=s.log||"";document.title=bad?"Vacuum: ошибка запуска":s.url?"Vacuum готов":"Vacuum запускается"}
async function tick(){try{const s=await (await fetch("/status",{cache:"no-store"})).json();show(s);if(s.url){location.replace(s.url);return}}
catch(e){$("d").textContent="Ждём ответа…"}setTimeout(tick,1000)}
$("r").onclick=()=>fetch("/retry",{method:"POST",headers:{"x-vacuum-client":"1"}}).then(()=>show({title:"Пробуем ещё раз",stage:0}));
tick();</script></body></html>"""

# Which of the three steps on the page a launcher message belongs to.
STAGES = {"Готовим Vacuum к первому запуску": 0, "Устанавливаем компоненты Vacuum": 1, "Vacuum уже готовится": 1,
          "Запускаем Vacuum": 2, "Пробуем ещё раз": 0, "Устанавливаем обновление": 1}


class Progress:
    """A tiny local page that keeps the person informed while nothing else can be shown yet."""

    def __init__(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.state = {"title": "Запускаем Vacuum", "detail": "Секунду…", "error": None, "url": None, "log": "", "stage": 0}
        self.retry = threading.Event()
        progress = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body, ctype):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/":
                    return self.send(200, PAGE, "text/html; charset=utf-8")
                if self.path == "/status":
                    return self.send(200, json.dumps(progress.state, ensure_ascii=False), "application/json")
                self.send(404, "{}", "application/json")

            def do_POST(self):
                # The custom header cannot be sent cross-site without a CORS preflight we never allow.
                if self.path == "/retry" and self.headers.get("x-vacuum-client") == "1":
                    progress.retry.set()
                    return self.send(200, "{}", "application/json")
                self.send(403, "{}", "application/json")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def step(self, title, detail=""):
        stage = STAGES.get(title, self.state.get("stage", 0))
        self.state.update(title=title, detail=detail, error=None, stage=stage)
        print("•", title, flush=True)

    def fail(self, message):
        self.state.update(error=message, log=log_tail())

    def done(self, url):
        self.state.update(url=url, error=None)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def detached():
    """Popen options for a process that outlives the launcher and its window."""
    if os.name == "nt":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | NO_WINDOW}
    return {"start_new_session": True}


def quiet_python(python):
    """pythonw.exe on Windows: the same Python without a console window."""
    path = Path(python)
    if os.name == "nt" and path.name.lower() == "python.exe" and path.with_name("pythonw.exe").exists():
        return path.with_name("pythonw.exe")
    return path


def open_log():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if LOG.stat().st_size > 2 * 1024 * 1024:
            os.replace(LOG, LOG.with_suffix(".log.1"))
    return LOG.open("a", encoding="utf-8", errors="backslashreplace")


def open_browser(url):
    with contextlib.suppress(Exception):
        webbrowser.open(url)


def background(browser=True, popen=subprocess.Popen):
    """What the double-click runs: open the running Vacuum, or start it detached and return."""
    url = read_url()
    if url:
        if browser:
            open_browser(url)
        return 0
    with open_log() as log:
        log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} Vacuum is starting\n")
        log.flush()
        argv = [str(quiet_python(sys.executable)), str(Path(__file__).resolve()), "--worker"]
        if not browser:
            argv.append("--no-browser")
        popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **detached())
    return 0


def bring_up(progress):
    """Prepare the environment if needed, start the server detached and wait until it answers."""
    url = read_url()
    if url:
        return url
    try:
        with lock(RUNTIME / "setup.lock"):
            try:
                with lock(RUNTIME / "server.lock"):
                    py = prepare(progress.step)
            except Locked:
                url = wait_url(60)
                if url:
                    return url
                raise RuntimeError("Vacuum уже запущен, но не отвечает. Выключите его в Диспетчере задач или Мониторинге системы и попробуйте снова.")
    except Locked:
        progress.step("Vacuum уже готовится", "Другой запуск ещё устанавливает компоненты — ждём его.")
        url = wait_url(900)
        if url:
            return url
        raise RuntimeError("Другой запуск Vacuum так и не завершился.")
    progress.step("Запускаем Vacuum", "Ещё несколько секунд. Встроенный Home Assistant, если он используется, поднимется следом в фоне.")
    with open_log() as log:
        child = subprocess.Popen([str(quiet_python(py)), str(Path(__file__).resolve()), "--serve", "--no-browser"],
                                 cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **detached())
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        url = read_url()
        if url:
            return url
        if child.poll() is not None:
            url = wait_url(3)          # lost a race with another launch that won: use it
            if url:
                return url
            raise RuntimeError("Сервер Vacuum остановился сразу после запуска.")
        time.sleep(.3)
    raise RuntimeError("Vacuum не ответил за две минуты.")


def install_update(step=lambda title, detail="": None):
    """A version downloaded in Settings → «Обновление» goes in place before the server starts."""
    try:
        from vacuum.self_update import apply_staged
        result = apply_staged(ROOT, step)
    except Exception as exc:          # never block the start: the old version still works
        print("Update not installed:", type(exc).__name__, exc, flush=True)
        return None
    if result:
        print("Update:", json.dumps(result, ensure_ascii=False), flush=True)
    return result


def after_update(browser=True, seconds=180):
    """Started by the server that downloaded an update: wait until it has stopped, then start."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not read_url():
            try:
                with lock(RUNTIME / "server.lock"):
                    break
            except Locked:
                pass
        time.sleep(0.5)
    return worker(browser)


def worker(browser=True):
    """The detached part of a double-click; the progress page is its only face."""
    with contextlib.suppress(OSError):
        moved = migrate_old_layout()
        if moved:
            print("Moved into app/:", ", ".join(moved), flush=True)
    with contextlib.suppress(Exception):
        tidy_folder()
    progress = Progress()
    if browser:
        open_browser(progress.url)
    try:
        install_update(progress.step)
        while True:
            try:
                url = bring_up(progress)
                progress.done(url)
                if not browser:
                    return 0
                time.sleep(6)          # let the page pick up the address and move on
                return 0
            except Exception as exc:   # shown to the person; details stay in the log
                print("Start failed:", type(exc).__name__, exc, flush=True)
                message = str(exc) if isinstance(exc, RuntimeError) else (
                    "Не удалось установить компоненты. Проверьте интернет и нажмите «Попробовать снова»."
                    if isinstance(exc, subprocess.CalledProcessError) else f"{type(exc).__name__}: {exc}")
                progress.fail(message)
                if not browser or not progress.retry.wait(1800):
                    return 1
                progress.retry.clear()
                progress.step("Пробуем ещё раз", "")
    finally:
        progress.close()


def safe_console():
    """Never crash on Cyrillic output to a legacy-codepage pipe (e.g. Windows CI logs)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


def main():
    safe_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--tray", action="store_true", help="Open optional native tray (desktop extras required)")
    parser.add_argument("--desktop", action="store_true", help="Open native launch center")
    parser.add_argument("--check", action="store_true", help="Prepare environment, do not start server")
    parser.add_argument("--configure", action="store_true", help="Configure connection locally, without starting robot")
    parser.add_argument("--cli-configure", action="store_true", help="Use terminal configuration")
    parser.add_argument("--background", action="store_true", help="Start detached with a progress page (the double-click)")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.chdir(ROOT)
    if not SUPPORTED:
        raise RuntimeError("Нужен Python 3.11, 3.12 или 3.13")
    if args.background:
        return background(not args.no_browser)
    if args.worker:
        return worker(not args.no_browser)
    if args.after_update:
        return after_update(not args.no_browser)
    if args.tray:
        from tray import show
        with lock(RUNTIME/"tray.lock"):
            return show(ROOT,read_url)
    if args.desktop:
        try:
            from desktop_center import show
            return show(ROOT,read_url,load_config,save_config,lock,RUNTIME)
        except ImportError:
            print("Tk не установлен; запускается обычный режим.",flush=True)
        except Exception as exc:
            if type(exc).__name__!="TclError": raise
            print("Графический режим недоступен; запускается обычный режим.",flush=True)
    if args.configure and not args.cli_configure:
        from desktop_setup import show
        result = show(ROOT / ".env", load_config, save_config, validate_ha_url, read_url)
        if result is None:
            return configure()
        if result != 2:
            return result
    elif args.cli_configure:
        return configure()
    load_config(ROOT / ".env", os.environ)
    if args.serve:
        try:
            return serve(not args.no_browser)
        except Locked:
            url = wait_url()
            if not url:
                raise RuntimeError("Другой сервер запускается или недоступен.")
            show_url(url, not args.no_browser)
            return 0
    if not args.check and not read_url():
        install_update()
    # Serialize installation; do not modify a running environment.
    try:
        with lock(RUNTIME / "setup.lock"):
            try:
                with lock(RUNTIME / "server.lock"):
                    py = prepare()
            except Locked:
                url = wait_url()
                if not url:
                    raise RuntimeError("Запущенный сервер недоступен.")
                if not args.check:
                    show_url(url, not args.no_browser)
                return 0
    except Locked:
        url = wait_url(60)
        if url:
            if not args.check:
                show_url(url, not args.no_browser)
            return 0
        raise RuntimeError("Уже идёт установка. Дождитесь её окна и повторите.")
    if args.check:
        print("Окружение готово.", flush=True)
        return 0
    argv = [str(py), str(Path(__file__).resolve()), "--serve"]
    if args.no_browser:
        argv.append("--no-browser")
    if os.name != "nt":
        os.execv(str(py), argv)
    try:
        return subprocess.call(argv, cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as exc:
        # Configuration secrets are never printed.
        print(f"Не удалось запустить Vacuum: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
