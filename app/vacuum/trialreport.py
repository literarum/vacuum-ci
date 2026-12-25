"""The report and the archive of «Полная проверка» (v0.57).

The archive is meant to be handed to somebody who was not there: what was asked of the robot, what it
answered, what it then did, and everything around it. Every file is text or a picture anybody can open.
What could name a person or open a door is masked in every file: tokens, passwords, addresses, e-mail,
the robot's own name and its entity ids, serial numbers, the Wi-Fi network, names of people."""
import csv
import io
import json
import os
import platform
import re
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path

from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from . import __version__
from .health import MASK, redact, secrets_in_env, settings_view, summary as uptime

ORDER = ("failed", "partial", "unproven", "passed", "absent", "skipped")
TABLES = ("commands", "events", "telemetry", "schedules", "schedule_options", "presets", "workflows", "workflow_runs", "recipes", "plans", "plan_runs", "local_rules", "rule_runs", "advanced_programs", "missions",
          "station_operations", "station_maintenance", "station_maintenance_log", "notes", "room_visits", "map_versions", "pose_runs", "pose_track", "wifi_samples", "chassis_runs", "chassis_trouble", "consumable_readings", "uptime", "metadata")
CLOSED = re.compile(r"token|secret|hash|session|password|webhook|telegram|mqtt|login", re.I)
QUOTE = r'(?:\\*"{1,2}|&quot;|&#34;)'         # as JSON writes it, inside a string, inside a CSV cell and in HTML
FIELDS = re.compile("(" + QUOTE + r"(?:did|resource|mac|wifi_?mac|bssid|ssid|ip|sn|serial|uid|user_?id|username|access_token|token|password|address|nick|nickName|deviceName_?user|context|parent_id)" + QUOTE + r"\s*:\s*" + QUOTE + r")(.*?)(?=" + QUOTE + ")", re.I)
MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"); MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
HOME = re.compile(r"((?:[A-Za-z]:)?[\\/]+(?:Users|home)[\\/]+)([^\\/\s\"']+)"); PEOPLE = re.compile(r"\b(person|device_tracker)\.[a-z0-9_]+")


async def private(req, t):
    """Everything on this computer that must not leave it, longest first."""
    p = t.e.p; out = set(secrets_in_env()); entity = getattr(p, "entity", "") or ""
    if "." in entity: out |= {entity, entity.split(".", 1)[1]}
    try:
        d = await p.device_info() if hasattr(p, "device_info") else {}
        if d.get("name") and d["name"] != d.get("model"): out.add(d["name"])
    except Exception: pass
    try: out.add(str(((await p.sensors()).get("ssid") or {}).get("state") or "") if hasattr(p, "sensors") else "")
    except Exception: pass
    return sorted((x for x in out if len(x) >= 3 and x not in ("unknown", "unavailable")), key=len, reverse=True)


def mask(text, values):
    text = redact(text, values)
    for v in values:                      # the name also stands capitalised, in friendly names
        if re.fullmatch(r"[a-z0-9_]+", v): text = re.sub(re.escape(v).replace("_", "[_ ]"), MASK, text, flags=re.I)
    text = FIELDS.sub(lambda m: m.group(1) + MASK, text); text = MAIL.sub("‹почта›", text); text = MAC.sub("‹адрес›", text)
    return PEOPLE.sub(r"\1.‹имя›", HOME.sub(r"\1‹имя›", text))


def table(rows, columns):
    f = io.StringIO(); w = csv.writer(f, delimiter=";"); w.writerow([c[1] for c in columns])
    for r in rows:
        w.writerow(["'" + str(v) if isinstance(v := r.get(k), str) and v[:1] in "=+-@" else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else "" if v is None else v for k, _ in columns])
    return "\ufeff" + f.getvalue()          # Excel reads UTF-8 only with the mark


def when(ts): return datetime.fromtimestamp(ts).astimezone().strftime("%d.%m.%Y %H:%M:%S") if ts else "—"


def number(v): return str(v).replace(".", ",")

# -------------------------------------------------------------------------------------- what it means


def commands_of(r):
    return [{"test": t["id"], "title": t["title"], **c, "code": (c.get("answer") or {}).get("code") if isinstance(c.get("answer"), dict) else None, "at": when(t["began"] + (c.get("t") or 0))} for t in r["tests"] for c in t["commands"]]


def findings(trials, r):
    """What the run says about the whole, not about one function. Only what the record shows."""
    from .trials import plain
    out = []; add = lambda level, title, text, advice="": out.append({"level": level, "title": title, "text": text, "advice": advice})
    rows = trials.e.trace.rows(since=r["began"], until=r.get("finished_at") or time.time()); tests = {t["id"]: t for t in r["tests"]}
    pairs = {}
    for x in rows:
        if x["kind"] == "mismatch": pairs[(x["home_assistant"], x["robot"])] = pairs.get((x["home_assistant"], x["robot"]), 0) + 1
    if pairs:
        add("warning", "Home Assistant показывал не то, что делал робот", plain("; ".join("«" + str(a) + "» вместо «" + str(b) + "» — " + str(n) + " раз" for (a, b), n in pairs.items()) + "."), "Vacuum поправил состояние по ответу самого робота. До версии 0.57 из-за этого команды отклонялись.")
    sent = [c for c in commands_of(r) if c["status"] != "asked"]; refused = [c for c in sent if c["status"] == "rejected"]; lost = [c for c in sent if c["status"] == "uncertain"]; mute = [c for c in sent if c["status"] in ("acknowledged", "verified") and isinstance(c.get("answer"), dict) and c["code"] is None]
    if refused: add("warning", "Робот отклонил команд: " + str(len(refused)), "; ".join(sorted({c["title"] + " — " + c["detail"] for c in refused}))[:900])
    if lost: add("bad", "Команды с неизвестной судьбой: " + str(len(lost)), "; ".join(sorted({c["title"] for c in lost}))[:600], "Home Assistant не ответил на них. Частая причина — слабый Wi-Fi у робота или перегрузка компьютера с Home Assistant.")
    if mute: add("warning", "Робот промолчал в ответ на команд: " + str(len(mute)), "; ".join(sorted({c["title"] for c in mute}))[:600], "Команда ушла, но облако ECOVACS не вернуло ответа.")
    times = sorted(c["ms"] for c in sent if c.get("ms"))
    if times:
        mid = times[len(times) // 2]; add("bad" if mid > 6000 else "warning" if mid > 3000 else "good", "Скорость ответа на команду", "Половина команд — быстрее " + str(mid) + " мс, самая долгая — " + str(times[-1]) + " мс, всего " + str(len(times)) + ".")
    problems = [x for x in rows if x["kind"] == "exchange" and x.get("problem")]
    if problems: add("warning", "Home Assistant не выполнил запросов: " + str(len(problems)), "; ".join(sorted({x["path"] + " — " + str(x["status"] or x["problem"]) for x in problems}))[:700])
    link = tests.get("link.bridge", {}); wrong = [x["name"] for x in link.get("checks", []) if x["ok"] is False]
    if any(x.startswith("Мост") for x in wrong): add("bad", "Ответы робота видны не полностью", link["note"], "Закройте Vacuum через его меню и запустите снова: он перезапустит встроенный Home Assistant с новым мостом.")
    elif wrong: add("warning", "Новости от робота приходят с опозданием", link["note"], "Vacuum узнаёт о переменах опросом, а не сразу. Перезапустите Vacuum; если не помогло, проверьте адрес Home Assistant в «Настройки» → «Подключение».")
    bad = [t for t in r["tests"] if t["verdict"] == "failed"]
    move = [t for t in bad if t["group"] in ("motion", "series", "work")]
    if move and all("начал" in t["note"].lower() for t in move[:3]): add("bad", "Робот не начинает движение", move[0]["note"], "Проверьте, поднимаются ли мопы, нет ли неполадки на самом роботе и начинает ли он уборку из приложения ECOVACS HOME.")
    if r.get("restored") and not all(x["ok"] for x in r["restored"]): add("bad", "Не все настройки удалось вернуть", "; ".join(x["setting"] + " = " + str(x["value"]) for x in r["restored"] if not x["ok"]), "Поставьте эти значения сами в «Пульт» → «Мытьё и настройки».")
    if (r.get("home") or {}).get("ok") is False: add("bad", "Робот не вернулся на станцию", "За 7 минут не доехал.", "Посмотрите, где он стоит, и отправьте его на станцию.")
    if not bad and not r.get("ended_by"): add("good", "Неработающих функций не найдено", "Проверено функций: " + str(sum(t["verdict"] in ("passed", "partial", "unproven") for t in r["tests"])) + ".")
    return sorted(out, key=lambda f: ("bad", "warning", "good").index(f["level"]))

# ----------------------------------------------------------------------------------------- the report
STYLE = """:root{color-scheme:light dark;--b:#fff;--c:#f5f5f7;--t:#1d1d1f;--m:#6e6e73;--l:#d2d2d7;--ok:#1a7f37;--bad:#c3271b;--warn:#9a5b00}
@media(prefers-color-scheme:dark){:root{--b:#161617;--c:#232326;--t:#f5f5f7;--m:#a1a1a6;--l:#3a3a3d;--ok:#4cc26a;--bad:#ff7a70;--warn:#f0b354}}
*{box-sizing:border-box}body{margin:0;background:var(--b);color:var(--t);font:15px/1.5 -apple-system,"Segoe UI",system-ui,sans-serif}main{max-width:980px;margin:0 auto;padding:40px 20px 80px}
h1{font-size:30px;line-height:1.2;margin:0 0 6px}h2{font-size:21px;margin:40px 0 12px}p{margin:0 0 10px}.m{color:var(--m)}.k{display:flex;flex-wrap:wrap;gap:8px 24px;margin:20px 0;padding:16px 20px;background:var(--c);border-radius:14px}
.k b{font-size:24px;display:block;font-variant-numeric:tabular-nums}.f{padding:12px 0;border-top:1px solid var(--l)}details{border-top:1px solid var(--l)}summary{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 16px;padding:10px 0;cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}summary i{grid-column:1/-1;font-style:normal;color:var(--m);font-size:13px;overflow-wrap:anywhere}.passed,.good{color:var(--ok)}.failed,.bad{color:var(--bad)}.partial,.unproven,.warning{color:var(--warn)}.absent,.skipped{color:var(--m)}
.w{overflow-x:auto;margin:0 0 14px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:left;vertical-align:top;padding:5px 10px 5px 0;border-bottom:1px solid var(--l);overflow-wrap:anywhere}th{color:var(--m);font-weight:500}@media print{details>*{display:block}}"""


def grid(head, rows):
    return '<div class="w"><table><tr>' + "".join("<th>" + escape(h) + "</th>" for h in head) + "</tr>" + "".join("<tr>" + "".join("<td>" + (x[1] if isinstance(x, tuple) else escape("" if x is None else str(x))) + "</td>" for x in r) + "</tr>" for r in rows) + "</table></div>"


def html(trials, r):
    from .trials import GROUPS, VERDICTS, counts
    n = counts(r["tests"]); o = ['<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Полная проверка робота</title><style>' + STYLE + "</style><main>"]
    spent = round(((r.get("finished_at") or time.time()) - r["began"]) / 60, 1)
    o.append("<h1>Полная проверка робота</h1><p class=m>" + escape(when(r["began"])) + " · " + number(spent) + " мин · Vacuum " + escape(r["version"]) + "</p>")
    if r.get("ended_by"): o.append("<p class=bad>Проверка не доведена до конца: " + escape(r["ended_by"]) + ".</p>")
    o.append("<div class=k>" + "".join('<div><b class="' + k + '">' + str(n[k]) + "</b>" + VERDICTS[k].lower() + "</div>" for k in ORDER) + "</div>")
    o.append("<h2>Главное</h2>" + "".join('<div class=f><b class="' + f["level"] + '">' + escape(f["title"]) + "</b><p>" + escape(f["text"]) + "</p>" + ("<p class=m>" + escape(f["advice"]) + "</p>" if f["advice"] else "") + "</div>" for f in r.get("findings") or []))
    for gid, title, what, _ in GROUPS:
        tests = [t for t in r["tests"] if t["group"] == gid]
        if not tests: continue
        o.append("<h2>" + escape(title) + "</h2><p class=m>" + escape(what) + "</p>")
        for t in sorted(tests, key=lambda t: ORDER.index(t["verdict"])):
            o.append("<details" + (" open" if t["verdict"] == "failed" else "") + "><summary><span>" + escape(t["title"]) + '</span><b class="' + t["verdict"] + '">' + VERDICTS[t["verdict"]] + "</b><i>" + escape(t["note"]) + "</i></summary>")
            if t["checks"]: o.append(grid(("Что проверялось", "Итог", "Подробности"), [(c["name"], {True: "да", False: "нет", None: "не доказано"}[c["ok"]], c["detail"]) for c in t["checks"]]))
            if t["commands"]: o.append(grid(("Секунда", "Команда", "Параметры", "Итог", "Код робота", "мс"), [(number(c.get("t")), c["action"], json.dumps(c["args"], ensure_ascii=False)[:200], c["status"] + (" — " + c["detail"] if c["detail"] else ""), (c.get("answer") or {}).get("code") if isinstance(c.get("answer"), dict) else None, c.get("ms")) for c in t["commands"][:60]]))
            if len(t["states"]) > 1: o.append(grid(("Секунда", "Состояние", "Home Assistant", "Станция", "Заряд"), [(number(s["t"]), s["status"], s.get("ha_status") or "то же", s["station"], s["battery"]) for s in t["states"][:60]]))
            if t["facts"]: o.append(grid(("Данные", ""), [(k, json.dumps(v, ensure_ascii=False)[:600]) for k, v in t["facts"].items()]))
            o.append("</details>")
    o.append("<h2>Все команды</h2>" + grid(("Время", "Проверка", "Команда", "Итог", "Код", "мс"), [(c["at"], c["title"], c["action"], c["status"], c["code"], c["ms"]) for c in commands_of(r) if c["status"] != "asked"]))
    if r.get("restored"): o.append("<h2>Возвращённые настройки</h2>" + grid(("Настройка", "Значение", "Итог"), [(x["setting"], x["value"], "возвращено" if x["ok"] else x["detail"]) for x in r["restored"]]))
    return "".join(o) + "</main></html>"

# ---------------------------------------------------------------------------------------- the archive
README = """АРХИВ ПРОВЕРКИ VACUUM
Собран {at}, Vacuum {version}.

report.html              отчёт для чтения в браузере{norun}
summary.csv              одна строка на каждую проверку: итог, почему, секунды
commands.csv             каждая команда роботу: когда, с чем, что ответил, за сколько
run.json, tests/         то же без сокращений: проверки, команды, состояния, положения, ответы прошивки
trace.jsonl              «чёрный ящик»: обмен с Home Assistant и роботом, сообщения робота, смены состояния
trace.csv                то же таблицей
before/, after/          состояние, карта, настройки и датчики робота до и после проверки
now/                     состояние, карта, прошивка, проверка связи на момент сборки архива
app/endpoints.csv        все разделы приложения: какие вызывались, что ответили; не вызванные — с причиной
app/exchanges.csv        запросы к Home Assistant: сколько, сколько неудачных, время
app/settings.json        настройки Vacuum (секреты только «задано» или «пусто»)
history/                 таблицы Vacuum: команды, события, состояния, уборки, планы, следы уборок
home-assistant/          состояние и журнал встроенного Home Assistant
vacuum.log               журнал самого Vacuum
problems.txt             чего собрать не удалось и почему (если такое было)

ЧТО СКРЫТО: ключи и пароли, почта, адреса в сети, имя робота и его номера, имя сети Wi-Fi, имена людей.
ЧТО НЕ СКРЫТО: карта квартиры, названия комнат, время уборок. Отправляйте архив только тому, кому доверяете.
Таблицы .csv открываются в Excel, .jsonl — по одной записи на строку.
"""


async def archive(req, t, id):
    e = t.e; r = t.load(id) if id else None; hide = await private(req, t); files = {}; problems = []

    async def put(name, make):
        try:
            v = make(); v = await v if hasattr(v, "__await__") else v
            if v is not None: files[name] = v if isinstance(v, (str, bytes)) else json.dumps(v, ensure_ascii=False, indent=1, default=str)
        except Exception as exc: problems.append(name + ": " + type(exc).__name__ + " " + str(exc)[:160])
    lines = lambda rows: "\n".join(json.dumps(x, ensure_ascii=False, default=str) for x in rows)
    trace = e.trace.rows(since=r["began"] - 60, until=(r.get("finished_at") or time.time()) + 60) if r else e.trace.rows()
    await put("trace.jsonl", lambda: lines({**x, "at": when(x["at"]), "ts": round(x["at"], 3)} for x in trace))
    await put("trace.csv", lambda: table([{"at": when(x["at"]), "kind": x["kind"], "what": x.get("action") or x.get("command") or x.get("path") or "", "status": x.get("status") if not isinstance(x.get("status"), list) else " → ".join(map(str, x["status"])), "ms": x.get("ms"), "data": {k: v for k, v in x.items() if k not in ("at", "kind")}} for x in trace],
                                         (("at", "Время"), ("kind", "Вид"), ("what", "Что"), ("status", "Итог"), ("ms", "мс"), ("data", "Подробности"))))
    if r:
        from .trials import GROUPS, VERDICTS
        group = {g[0]: g[1] for g in GROUPS}
        await put("report.html", lambda: html(t, r)); await put("run.json", lambda: {k: v for k, v in r.items() if k != "tests"})
        await put("summary.csv", lambda: table([{**x, "group": group.get(x["group"]), "verdict": VERDICTS[x["verdict"]]} for x in r["tests"]], (("group", "Раздел"), ("title", "Проверка"), ("verdict", "Итог"), ("note", "Почему"), ("seconds", "Секунд"), ("id", "Код"))))
        await put("commands.csv", lambda: table(commands_of(r), (("at", "Время"), ("title", "Проверка"), ("action", "Команда"), ("args", "Параметры"), ("status", "Итог"), ("detail", "Пояснение"), ("code", "Код робота"), ("ms", "мс"), ("answer", "Ответ робота"), ("key", "Ключ"))))
        for i, x in enumerate(r["tests"], 1): await put("tests/%03d-%s.json" % (i, re.sub(r"[^\w.-]+", "_", x["id"]).strip("_")), lambda x=x: x)
        for name, data in t.files(id).items(): files[name] = data
    await put("app/endpoints.csv", lambda: table(coverage(req.app, r), (("method", "Метод"), ("path", "Раздел"), ("calls", "Вызовов"), ("status", "Ответ"), ("ms", "мс"), ("why", "Почему не вызывался"))))
    await put("app/exchanges.csv", lambda: table(e.trace.exchanges(), (("call", "Запрос"), ("count", "Всего"), ("failed", "Неудачных"), ("average_ms", "В среднем, мс"), ("max_ms", "Дольше всего, мс"))))
    await put("app/settings.json", settings_view)
    await put("app/system.json", lambda: {"version": __version__, "python": sys.version, "platform": platform.platform(), "provider": e.p.name, "uptime_day": uptime(e.db, 24), "uptime_week": uptime(e.db, 168)})
    await put("now/state.json", lambda: {"online": e.online, "error": e.error, "state": e.state, "capabilities": e.caps, "map": e.map_data, "alerts": e.alerts.list(), "blocked": t.blocked(True)})
    await put("now/firmware.json", lambda: {"known": e.firmware.state, "text": e.firmware.public()})

    async def check():
        from .check import checked
        return await checked(e)
    await put("now/check.json", check)

    async def device(): return await e.p.device_info() if hasattr(e.p, "device_info") else None
    await put("now/device.json", device)
    if hasattr(e.p, "map_image"):
        async def picture(): return await e.p.map_image()
        try:
            content, mime = await picture(); files["now/map." + {"image/svg+xml": "svg", "image/png": "png", "image/jpeg": "jpg"}.get(mime, "bin")] = content
        except Exception as exc: problems.append("now/map: " + type(exc).__name__)
    have = {x["name"] for x in e.db.rows("SELECT name FROM sqlite_master WHERE type='table'")}
    for name in TABLES:
        if name in have: await put("history/" + name + ".jsonl", lambda name=name: lines(x for x in e.db.rows("SELECT * FROM " + name + " ORDER BY rowid DESC LIMIT 20000") if not (name == "metadata" and CLOSED.search(str(x.get("key"))))))
    m = getattr(req.app.state, "local_ha", None)
    if m is not None:
        await put("home-assistant/status.json", m.status); await put("home-assistant/journal.jsonl", lambda: lines(m.entries()))
        if os.getenv("VACUUM_HA_ENGINE"): await put("home-assistant/log.txt", lambda: m.log_tail(4000))
    from .backup import db_file
    base = Path(db_file(e.db.db) or ".").resolve().parent
    for place in (os.getenv("VACUUM_LOG", ""), Path(__file__).resolve().parent.parent / ".vacuum-runtime" / "vacuum.log", base / ".vacuum-runtime" / "vacuum.log", base / "vacuum.log"):
        if place and Path(place).is_file():
            await put("vacuum.log", lambda: Path(place).read_bytes()[-2_000_000:].decode("utf-8", "replace")); break
    else: problems.append("vacuum.log: файл журнала не найден — Vacuum запущен не через свой ярлык")
    if problems: files["problems.txt"] = "\n".join(problems)
    files["README.txt"] = README.format(at=when(time.time()), version=__version__, norun="" if r else " (нет: архив собран без проверки)")

    def pack():
        fd, name = tempfile.mkstemp(prefix="vacuum-check-", suffix=".zip"); os.close(fd)
        with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as z:
            for path, data in sorted(files.items()):
                if isinstance(data, bytes) and path.rsplit(".", 1)[-1] not in ("png", "jpg", "bin"): data = data.decode("utf-8", "replace")
                z.writestr(path, mask(data, hide) if isinstance(data, str) else data)
        return name
    name = await run_in_threadpool(pack)
    return FileResponse(name, media_type="application/zip", filename="vacuum-check-" + datetime.now().strftime("%Y%m%d-%H%M") + ".zip", background=BackgroundTask(Path(name).unlink, missing_ok=True))


def coverage(app, r):
    """Every section of the API: was it called by the check, with what result, and if not — why."""
    from .trial_tests import NOT_READ, NOT_WRITTEN, routes
    called = {}
    for t in (r or {}).get("tests", []):
        for q in t["requests"]: called.setdefault(q["method"], []).append(q)
    out = []
    for method, path in routes(app):
        shape = re.compile("^" + re.sub(r"\\\{[^}]+\\\}|\{[^}]+\}", "[^/]+", path) + "$"); hits = [q for q in called.get(method, []) if shape.match(q["path"]) and ("{" in path or q["path"] == path)]
        why = "" if hits else "проверка не запускалась" if not r else NOT_READ.get(path) or NOT_WRITTEN.get(path) or ("команды роботу проверяются напрямую, тем же путём" if path == "/api/commands" else "группа не выбрана или вызывается только вместе с вашим действием на странице")
        out.append({"method": method, "path": path, "calls": len(hits), "status": ", ".join(sorted({str(q["status"]) for q in hits})), "ms": max((q["ms"] or 0 for q in hits), default=None), "why": why})
    return out
