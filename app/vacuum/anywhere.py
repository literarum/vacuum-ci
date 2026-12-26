"""v0.41 «Уборка с места»: the robot starts cleaning wherever a person put it — on the dock, in
another room, in a part of the home its map does not have yet, or somewhere it has never been —
and never wanders off looking for a station it cannot reach.

What the robot itself does (nothing here is invented; sources are in docs/ANYWHERE.md):
- moved off the dock, a DEEBOT first relocalises against its saved map. If that fails, ECOVACS
  reports «Failed to find position» (1088), «Failed to find position, returning to charge» (1068)
  or «Unable to locate, starting new map» (1062); «Robot is lost» (410), «Off map» (420). At the end
  of a run without a known station it reports «Unable to find the charging dock, returning to
  starting position» (1027). (deebot-client const.ERROR_CODES, ecovacs-deebot.js errorCodes.json.)
- a temporary map made in an unknown place does not replace the saved one: ECOVACS restores the
  saved map once the robot is back on its station (ECOVACS help, «Why is the map lost»).
- relocalisation on request: setRelocationState {"mode":"manu"} (Home Assistant button «Relocate»).
- there is no open command to build or extend a map; the robot extends its saved map by itself
  with the connected ground it explores while it knows where it is.

What Vacuum does about it:
1. where am I: on the dock; off the dock inside the map; localised but outside the map's rooms
   (new ground the map can grow by); unknown (no valid position). An unknown place gets one
   relocalisation request first, if this connection has the button.
2. new ground next to the map and «дополнять карту» on: a detailed survey first (the survey profile:
   minimum suction, mops not used, Vacuum records the track twice as often), then the map is
   compared with the one before: rooms added or the area grown, saved as a new plan version;
   a new frame means the robot made a separate map — said so.
3. cleaning with the chosen settings (mode, power, water, passes).
4. return guard: while the session runs, a robot that turns to «returning» (or reports 1068, 1088,
   1027, 410, 420) is stopped unless that is wanted — low battery with a known station, or the end
   of the job with «вернуться на станцию». Lost at the start: start again (the firmware then makes
   a temporary map, 1062); lost again: clean a square around the robot (customArea, if this
   connection has zone cleaning); after that the session stops and says why.
5. finish: back to the station when the robot knows where it is (or when asked), otherwise it stays
   where it finished. Settings are put back. A stop or «на станцию» pressed by the person ends
   the session at once — the guard never fights the person.
"""
import json
import time
import uuid
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon
from . import autotune, survey
from .commands import Command
from .providers import ProviderError, stamp

router = APIRouter(prefix="/api/here")

LOST = {"1068", "1088", "410", "420"}      # the robot does not know where it is
NO_DOCK = {"1027"}                         # it knows it has no station here
START_GRACE = 180                          # a dispatched start must show up as «cleaning»
EARLY = 120                                # «returning» this soon after the start = it gave up, not done
LOCATE_WAIT = 60                           # wait for a relocalisation request to work
STOP_WAIT = 60                             # wait for the robot to stand still after a stop
RUN_LIMIT = 4 * 3600
DOCK_WAIT = 15 * 60
LOW = 20                                   # battery at which going home is right, if home is known
MAX_TRIES = 2
PLACES = {"dock": "на станции", "known": "вне станции, на известной карте", "outside": "рядом с картой, на новой местности",
          "unknown": "в незнакомом месте"}
PHASES = {"prepare": "Подготовка", "locate": "Определяю, где робот", "scan": "Обследую и дополняю карту", "clean": "Уборка",
          "finish": "Завершение", "done": "Готово", "failed": "Не получилось", "cancelled": "Остановлено"}
MODES = {1: "только пылесос", 0: "пылесос + мытьё", 2: "только мытьё"}


WHY = {"Robot or station is not idle": "робот или станция заняты", "Previous start has not been reconciled": "предыдущий запуск ещё не подтверждён",
       "Capability not supported by selected adapter": "этой функции нет у подключения", "Battery below required minimum": "мало заряда",
       "Robot state unavailable; command not sent": "нет связи с роботом", "Manual control owns the robot": "роботом управляют с пульта",
       "Provider error; inspect state before retrying": "ошибка подключения — проверьте робота",
       "Provider accepted; physical result not proven": "принята", "Interrupted before outcome was recorded": "прервано до записи результата",
       "Control validation failed before dispatch": "значение не прошло проверку"}


def why(text):
    return WHY.get(str(text), str(text))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal[0, 1, 2] = 1
    power: Literal["quiet", "standard", "strong", "max"] = "standard"
    water: int = Field(default=2, ge=1, le=4, strict=True)
    passes: int = Field(default=1, ge=1, le=10, strict=True)       # v0.47: up to 10 (each pass is one run)
    extend: bool = True
    finish: Literal["auto", "stay", "dock"] = "auto"
    area_m: int = Field(default=4, ge=2, le=8, strict=True)
    # v0.42: ground driven with the Pult is surveyed and joined to the map (remote.py):
    # «auto» by itself after a countdown, «ask» with a question, «off» only the track is kept.
    remote_extend: Literal["auto", "ask", "off"] = "auto"


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: Settings | None = None
    takeover: bool = False


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place: Literal["dock", "known", "outside", "lost"]


def digits(error):
    raw = str(error or "").strip()
    return "".join(ch for ch in raw.split()[0] if ch.isdigit()) if raw else ""


def rooms_area(m):
    total = 0.0
    for r in (m or {}).get("rooms") or []:
        try:
            g = Polygon(r["polygon"])
            if g.is_valid: total += g.area
        except (KeyError, TypeError, ValueError):
            continue
    return total


def snapshot(m):
    return {"frame": (m or {}).get("source_frame") or "main", "revision": (m or {}).get("revision"),
            "rooms": {str(r["id"]): str(r.get("name") or r["id"]) for r in (m or {}).get("rooms") or [] if isinstance(r, dict) and "id" in r},
            "area": rooms_area(m)}


async def save_grown(e, name, plan_id, s):
    """A map the robot grew is kept as a new plan version (also used by «Разведка», explore.py)."""
    from . import mapstudio
    floor = "1"
    try:
        row = e.db.db.execute("SELECT data FROM map_plans ORDER BY updated_at DESC LIMIT 1").fetchone()
        if row: floor = mapstudio.Plan.model_validate_json(row[0]).floor
        saved = await mapstudio.capture_locked(e, e.db.db, mapstudio.Capture(name=name, floor=floor), id=plan_id)
        s["plan_id"] = saved["id"]
        return " Сохранена новая версия плана «" + name + "» — её можно открыть в Редакторе карты."
    except (HTTPException, ValueError) as exc:
        return " Новую версию плана сохранить не удалось: " + str(getattr(exc, "detail", exc)) + "."


def where(pose, m):
    """«known» / «outside» / «unknown» for a robot that is not on its station."""
    if not pose or pose.get("invalid") or pose.get("x") is None: return "unknown"
    sc = survey.scale_for(pose.get("frame"), m or {}); rooms = survey.rooms_of(m or {})
    if not sc or not rooms:
        return "known"        # localised (a valid position) but the map cannot be compared: not new ground
    mm = sc[0]
    return "known" if survey.room_at(rooms, pose["x"] / mm, pose["y"] / mm, 300 / mm) else "outside"


def compare(before, after):
    """What the survey did to the map: (extended, text)."""
    if not after["rooms"]:
        return False, "Карта робота после обследования недоступна — сравнить нельзя (НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА)."
    if before["frame"] != after["frame"]:
        return False, ("Робот построил отдельную карту: это место не соединено с известной. Сохранённая карта не изменилась; "
                       "ECOVACS вернёт её, когда робот снова окажется на станции.")
    added = [after["rooms"][k] for k in after["rooms"] if k not in before["rooms"]]
    grown = before["area"] > 0 and after["area"] > before["area"] * 1.03
    if added or grown:
        parts = (["новые комнаты: " + ", ".join(added)] if added else []) + (
            ["площадь карты +" + str(round((after["area"] / before["area"] - 1) * 100)) + "%"] if grown else [])
        return True, "Карта дополнена: " + "; ".join(parts) + "."
    return False, ("Карта не выросла: прошивка ECOVACS не добавила новую местность. Обычно так бывает, когда новая часть "
                   "не соединена проездом с известной или робот так и не узнал место.")


class Here:
    """One session at a time, kept in the database so a restart of Vacuum picks it up."""

    def __init__(self, engine):
        self.e = engine

    # ---- storage ------------------------------------------------------------------------------
    def _get(self, key):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key=?", (key,))
        try: return json.loads(rows[0]["value"]) if rows else None
        except (ValueError, TypeError): return None

    def _put(self, key, value):
        if value is None: self.e.db.write("DELETE FROM metadata WHERE key=?", (key,))
        else: self.e.db.write("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    def settings(self):
        try: return Settings.model_validate(self._get("here_settings") or {})
        except ValueError: return Settings()

    def session(self): return self._get("here_session")

    def active(self):
        s = self.session()
        return bool(s and s.get("phase") not in ("done", "failed", "cancelled"))

    def summary(self):
        s = self.session()
        if not s: return None
        return {"id": s["id"], "active": s["phase"] not in ("done", "failed", "cancelled"), "phase": s["phase"], "title": PHASES.get(s["phase"], s["phase"]), "place": s.get("place"),
                "place_text": PLACES.get(s.get("place"), "определяю…"), "note": s.get("note") or "", "pass": s.get("pass", 0),
                "passes": s["settings"]["passes"]}

    def save(self, s): self._put("here_session", s)

    def log(self, s, text, event=True):
        s.setdefault("log", []).append({"at": stamp(), "text": text}); s["log"] = s["log"][-40:]; s["note"] = text
        if event: self.e.db.event("here", {"id": s["id"], "phase": s["phase"], "text": text})

    def end(self, s, phase, text):
        s["phase"] = phase; s["ended"] = time.time(); s["result"] = text
        self.log(s, text)
        self._put("here_last", s); self._put("here_session", None)
        if phase == "failed" and hasattr(self.e, "alerts"):
            self.e.alerts.raise_("here:failed", "Уборка с места не получилась", text, level="warning")
        return s

    # ---- robot ----------------------------------------------------------------------------------
    def can(self, action):
        return (self.e.caps or {}).get(action) in ("declared", "verified", "simulated", "experimental")

    async def send(self, s, action, args=None, tag=""):
        key = f"here-{s['id']}-{tag or action}"
        try:
            row = await self.e.run_locked(Command(action=action, args=args or {}, key=key))
        except HTTPException as exc:
            return False, why(exc.detail)
        return row["status"] in ("acknowledged", "verified"), why(row.get("detail") or row["status"])

    async def pose(self):
        if not hasattr(self.e.p, "pose"): return None
        try: return await self.e.p.pose()
        except (ProviderError, ValueError, TypeError, KeyError, AttributeError): return None

    async def classify(self, s):
        if (self.e.state or {}).get("status") == "docked":
            s["place"] = "dock"; s["dock_known"] = True; return
        channel = hasattr(self.e.p, "pose")
        try: pose = await self.e.p.pose() if channel else None
        except (ProviderError, ValueError, TypeError, KeyError, AttributeError): pose = None; channel = False
        m = await self.e.refresh_map()
        s["place"] = where(pose, m if not m.get("stale") else {})
        s["pose_channel"] = channel
        # Without a position channel Vacuum cannot tell; the firmware's own way home is then left alone
        # unless the robot itself says it is lost or has no station (codes), see finish()/low_battery().
        s["dock_known"] = True if s["place"] in ("known", "outside") else (None if not channel or pose is None else False)
        s["pose"] = {k: pose.get(k) for k in ("x", "y", "frame")} if pose and not pose.get("invalid") else None

    # ---- the session ----------------------------------------------------------------------------
    async def start_locked(self, settings, takeover=False, kind="clean", rect=None):
        e = self.e
        await e.refresh(force=True)
        if not e.online: raise HTTPException(503, "Нет связи с роботом: команда не отправлена")
        if time.monotonic()<e.pending_start_until:
            raise HTTPException(409, "Предыдущий запуск ещё не подтверждён. Проверьте состояние робота.")
        if self.active(): raise HTTPException(409, "Уборка с места уже идёт")
        if e.drive.active(): raise HTTPException(409, "Роботом управляют вручную с пульта")
        if e.workflows.active(): raise HTTPException(409, "Выполняется программа уборки")
        if e.station.pending(): raise HTTPException(409, "Станция ещё выполняет операцию")
        if getattr(e, "trials", None) and e.trials.owns(): raise HTTPException(409, "Идёт полная проверка робота — остановите её или дождитесь окончания")
        if getattr(e, "explore", None) and e.explore.active(): raise HTTPException(409, "Идёт разведка территории — остановите её или дождитесь окончания")
        from .missions import public
        for row in e.db.rows("SELECT * FROM missions WHERE status='ready'"):
            o = public(row)
            if not o["context"].get("auto"): continue
            if not takeover:
                raise HTTPException(409, {"code": "autopilot_busy", "id": o["id"], "name": o["spec"]["name"],
                                          "message": "Автопилот сейчас ведёт миссию «" + o["spec"]["name"] + "». Остановить её и убрать с места?"})
            o["context"]["auto"] = False; o["context"]["auto_note"] = "Автопилот остановлен: запущена уборка с места."
            e.db.write("UPDATE missions SET context=?,status='cancelled',updated_at=? WHERE id=?", (json.dumps(o["context"], ensure_ascii=False), stamp(), o["id"]))
            e.db.event("mission", {"id": o["id"], "name": o["spec"]["name"], "autopilot": "stopped", "detail": "Запущена уборка с места"})
        st = e.state or {}
        if st.get("status") in ("cleaning", "paused"): raise HTTPException(409, "Робот уже убирает — сначала остановите текущую уборку")
        if (st.get("battery") or 0) < LOW:
            raise HTTPException(409, "Заряд " + str(st.get("battery")) + "%: меньше " + str(LOW) + "%, уборку не начинаю. Поставьте робота на станцию.")
        if "start" not in (e.caps or {}): raise HTTPException(409, "Это подключение не умеет запускать уборку")
        if kind == "extend":
            if st.get("status") != "idle": raise HTTPException(409, "Дополнить карту можно, когда робот стоит вне станции")
            if not self.can("zone"): raise HTTPException(409, "У этого подключения нет зональной уборки: обследовать только пройденный участок нельзя")
        s = {"id": uuid.uuid4().hex[:12], "started": time.time(), "settings": settings.model_dump(), "phase": "prepare",
             "pass": 0, "tries": 0, "memory": {}, "log": [], "kind": kind}
        e.alerts.clear("here:failed")
        offer = e.remote.offer() if hasattr(e, "remote") else None
        if kind == "extend":
            s["zone_scan"] = rect; s["settings"]["finish"] = "stay"
            self.log(s, "Дополняю карту участком, по которому робота провели пультом: подробное обследование, затем сравнение карты.")
        else:
            if offer and settings.extend and self.can("zone"):
                # Driven here with the Pult over new ground: survey exactly that ground first.
                s["zone_scan"] = offer["rect"]; e.remote.put(None)
            self.log(s, "Запуск уборки с места: " + MODES[settings.mode] + ", проходов " + str(settings.passes) + "." +
                     (" Сначала обследую местность, по которой робота провели пультом (" + str(offer["new_m"]) + " м новой), чтобы присоединить её к карте." if s.get("zone_scan") else ""))
        self.save(s)
        return await self.step(s)

    async def cancel_locked(self, by="person"):
        s = self.session()
        if not s or not self.active(): raise HTTPException(409, "Уборка с места не идёт")
        if (self.e.state or {}).get("status") in ("cleaning", "paused", "returning") and s.get("run"):
            await self.send(s, "stop", tag="cancel")
        await self.finish_settings(s)
        return self.end(s, "cancelled", "Уборка с места остановлена вами." if by == "person" else by)

    def overridden(self, action):
        """The person pressed stop or «на станцию» somewhere else: the session gives way at once."""
        s = self.session()
        if not s or not self.active(): return
        s["overridden"] = action; self.save(s)

    async def tick_locked(self):
        s = self.session()
        if not s or s.get("phase") in ("done", "failed", "cancelled"): return
        await self.step(s)

    async def step(self, s):
        e = self.e; st = e.state or {}; status = st.get("status"); now = time.time()
        if s.get("overridden"):
            await self.finish_settings(s)
            return self.end(s, "cancelled", "Остановлено вами: " + ("робот отправлен на станцию." if s["overridden"] == "dock" else "уборка прервана."))
        if e.drive.active():
            return self.end(s, "cancelled", "Остановлено: роботом стали управлять с пульта.")
        if not e.online:
            since = s.setdefault("offline_since", now)
            if now - since > 600: return self.end(s, "failed", "Нет связи с роботом больше 10 минут.")
            self.save(s); return s
        s.pop("offline_since", None)
        handler = {"prepare": self.prepare, "locate": self.locate, "scan": self.running, "clean": self.running, "finish": self.finish}[s["phase"]]
        out = await handler(s, status, now)
        if out is not None and out.get("phase") not in ("done", "failed", "cancelled"): self.save(out)
        return out

    async def prepare(self, s, status, now):
        code = digits((self.e.state or {}).get("error"))
        if status == "error" and code not in LOST | NO_DOCK:
            from .alerts import describe
            d = describe((self.e.state or {}).get("error"))
            if d and d[3] == "danger":
                return self.end(s, "failed", "Робот сообщает о неисправности: " + d[1] + ". " + d[2] + " Затем запустите уборку снова.")
        if status in ("returning", "error") or (code in LOST | NO_DOCK and status not in ("idle", "docked")):
            # Searching for a station or stuck in «lost»: stand still first.
            if not s.get("stopped_at"):
                ok, reason = await self.send(s, "stop", tag="prepare-stop")
                s["stopped_at"] = now
                self.log(s, "Робот искал станцию или потерял положение — остановил его на месте." if ok else "Не удалось остановить робота: " + reason)
                return s
            if now - s["stopped_at"] > STOP_WAIT: return self.end(s, "failed", "Робот не остановился за минуту — проверьте его.")
            return s
        if status not in ("idle", "docked"):
            return self.end(s, "failed", "Робот занят (" + str(status) + ") — уборку с места не начинаю.")
        await self.classify(s)
        before = await self.e.refresh_map()
        s["map_before"] = snapshot(before) if not before.get("stale") else None
        self.log(s, "Робот " + PLACES[s["place"]] + ".")
        if s["place"] == "unknown" and "relocate" in await self.controls():
            ok, reason = await self.send(s, "extra", {"control": "relocate"}, tag="relocate")
            s["phase"] = "locate"; s["locate_at"] = now
            self.log(s, "Прошу робота уточнить положение (перелокализация)…" if ok else "Перелокализация не принята: " + reason)
            return s
        return await self.next_phase(s, now)

    async def controls(self):
        try:
            from .mopcare import controls
            return await controls(self.e)
        except Exception:
            return {}

    async def locate(self, s, status, now):
        pose = await self.pose()
        if pose and not pose.get("invalid"):
            await self.classify(s)
            self.log(s, "Положение найдено: робот " + PLACES[s["place"]] + ".")
            return await self.next_phase(s, now)
        if now - s.get("locate_at", now) < LOCATE_WAIT: return s
        self.log(s, "Робот не узнал место. Начинаю уборку всё равно: ECOVACS построит временную карту, сохранённая не пострадает.")
        return await self.next_phase(s, now)

    async def next_phase(self, s, now):
        cfg = s["settings"]
        if s.get("zone_scan") and not s.get("scanned") and s["place"] != "unknown":
            s["phase"] = "scan"
            done, skipped = await autotune.apply(self.e, {"survey": True}, f"here-{s['id']}-survey", s["memory"])
            self.log(s, "Обследую участок, пройденный с пульта. " + autotune.text(done, skipped))
            self.e.coverage.fast(seconds=2 * 3600, purpose="scan")
            return await self.dispatch(s, now, "zone", {"rect": s["zone_scan"], "count": 1}, "scan-zone")
        if s.get("kind") == "extend":
            await self.finish_settings(s)
            return self.end(s, "failed", "Робот не знает, где он сейчас, поэтому присоединить пройденный участок к карте нельзя. "
                            "Проведите его пультом от известной части дома или поставьте на станцию.")
        if s["place"] == "outside" and cfg["extend"] and not s.get("scanned"):
            s["phase"] = "scan"
            done, skipped = await autotune.apply(self.e, {"survey": True}, f"here-{s['id']}-survey", s["memory"])
            self.log(s, "Робот на новой местности рядом с картой — сначала подробное обследование, чтобы дополнить карту. " + autotune.text(done, skipped))
            self.e.coverage.fast(seconds=2 * 3600, purpose="scan")
            return await self.dispatch(s, now, "start", {}, "scan")
        if s["place"] == "unknown" and cfg["extend"] and not s.get("told_extend"):
            s["told_extend"] = True
            self.log(s, "Дополнить известную карту отсюда нельзя: " + ("робот не узнал место." if s.get("pose_channel") else
                        "это подключение не сообщает положение робота, понять, новая ли это местность, нельзя.") + " Уберу без обследования.")
        s["phase"] = "clean"
        return await self.next_pass(s, now)

    async def next_pass(self, s, now):
        cfg = s["settings"]; s["pass"] = s.get("pass", 0) + 1
        want = {"mode": cfg["mode"], "power": cfg["power"]}
        if cfg["mode"] != 1: want["water"] = cfg["water"]
        if s["pass"] == 1 and not s.get("tuned"):
            s["tuned"] = True
            done, skipped = await autotune.apply(self.e, want, f"here-{s['id']}-tune", s["memory"])
            self.log(s, "Настройки уборки. " + autotune.text(done, skipped), event=False)
        # Every attempt has its own key: a restart after a lost position must not be taken for a replay.
        return await self.dispatch(s, now, "start", {}, "clean-" + str(s["pass"]) + "-t" + str(s.get("tries", 0)))

    async def dispatch(self, s, now, action, args, tag):
        ok, reason = await self.send(s, action, args, tag=tag)
        if not ok:
            return self.end(s, "failed", "Робот не принял команду запуска: " + reason)
        s["run"] = {"at": now, "seen": None, "action": action, "code0": digits((self.e.state or {}).get("error"))}
        what = {"start": "Робот начал проход " + str(s.get("pass")) + " из " + str(s["settings"]["passes"]) if s["phase"] == "clean" else "Робот начал обследование",
                "zone": "Робот обследует пройденный участок" if s["phase"] == "scan" else "Убираю участок вокруг робота"}[action]
        self.log(s, what + ".")
        return s

    async def running(self, s, status, now):
        run = s.get("run"); st = self.e.state or {}; code = digits(st.get("error"))
        if s.get("next"):
            return await self.retry(s, status, now)
        if not run: return await self.next_phase(s, now) if s["phase"] == "scan" else await self.next_pass(s, now)
        fresh = code if code and code != run.get("code0") else ""     # an old error left over from before the start does not count
        if (status in ("cleaning", "servicing") or self.e.ran_at > run["at"]) and not run["seen"]: run["seen"] = now
        if not run["seen"]:
            if status == "returning" and fresh not in LOST and (st.get("completion") == "workComplete" or fresh in NO_DOCK):
                return await self.run_ended(s, now, returning=True)     # a short run (a small square) ended between two reads
            if fresh in LOST or status == "returning": return await self.lost(s, now, fresh)
            if now - run["at"] > START_GRACE: return self.end(s, "failed", "Робот не начал уборку за 3 минуты после команды.")
            return s
        if now - run["seen"] > RUN_LIMIT: return self.end(s, "failed", "Проход идёт дольше 4 часов — проверьте робота.")
        battery = st.get("battery")
        if fresh in LOST and status != "paused":
            return await self.lost(s, now, fresh)
        if status == "returning" or (fresh in NO_DOCK and status not in ("cleaning", "paused")):
            if battery is not None and battery <= LOW and fresh not in NO_DOCK and st.get("completion") != "workComplete":
                return await self.low_battery(s, now, battery)
            done = st.get("completion") == "workComplete" or fresh in NO_DOCK
            if not done and now - run["seen"] < EARLY:
                # Turned home right after the start: the firmware gave up on its position.
                return await self.lost(s, now, fresh)
            return await self.run_ended(s, now, returning=True)
        if status in ("idle", "docked"):
            return await self.run_ended(s, now, returning=False)
        if status == "error":
            return self.end(s, "failed", "Робот сообщил об ошибке (" + str(st.get("error")) + ") — подробности в оповещении.")
        return s

    async def lost(self, s, now, code):
        s["tries"] = s.get("tries", 0) + 1
        s["dock_known"] = False; s["place"] = "unknown"
        ok, _ = await self.send(s, "stop", tag="guard-" + str(s["tries"]))
        what = {"1068": "не определил положение и поехал искать станцию (ECOVACS 1068)", "1088": "не определил положение (1088)",
               "410": "потерялся (410)", "420": "оказался вне карты (420)"}.get(code, "не узнал место и поехал искать станцию")
        if s["tries"] > MAX_TRIES:
            return self.end(s, "failed", "Робот " + what + " и после повторных попыток. Остановил его, чтобы он не крутился в поисках станции. "
                            "Поставьте его на станцию или ближе к известной части дома и запустите снова.")
        s["next"] = {"do": "start" if s["tries"] == 1 else "zone", "at": now}; s["run"] = None
        self.log(s, "Робот " + what + " — остановил его" + (" и запускаю уборку заново: прошивка начнёт временную карту этого места." if s["tries"] == 1
                                                         else ". Уберу участок вокруг него." ))
        return s

    async def retry(self, s, status, now):
        nxt = s["next"]
        if status not in ("idle", "docked"):
            if now - nxt["at"] > STOP_WAIT: return self.end(s, "failed", "Робот не остановился после поиска станции — проверьте его.")
            return s
        s.pop("next", None)
        if nxt["do"] == "pass":
            return await self.next_pass(s, now)
        if nxt["do"] == "start":
            if s["phase"] == "scan":
                # A survey that lost its place cannot extend the map: clean instead.
                s["phase"] = "clean"; s["scanned"] = True
                self.log(s, "Дополнить карту не получится: робот потерял положение. Перехожу к уборке.", event=False)
                return await self.next_pass(s, now)
            s["pass"] = max(0, s.get("pass", 1) - 1)
            return await self.next_pass(s, now)
        pose = await self.pose()
        if not self.can("zone") or not pose or pose.get("invalid"):
            return self.end(s, "failed", "Робот не может начать уборку здесь: он не знает своего положения, а убрать участок вокруг него "
                            "нельзя (" + ("нет зональной уборки у этого подключения" if not self.can("zone") else "нет координат робота") + "). "
                            "Поставьте его на станцию или туда, где он уже убирал.")
        half = s["settings"]["area_m"] * 500
        x, y = round(pose["x"]), round(pose["y"])
        return await self.dispatch(s, now, "zone", {"rect": [x - half, y - half, x + half, y + half], "count": 1}, "zone-" + str(s["tries"]))

    async def low_battery(self, s, now, battery):
        if s.get("dock_known") is not False:
            s["phase"] = "finish"; s["finish"] = "dock"; s["finish_at"] = now; s["run"] = None
            self.log(s, "Заряд " + str(battery) + "% — робот едет на станцию; с включённым «продолжением после зарядки» он доубирает сам.")
            return s
        await self.send(s, "stop", tag="lowbat")
        await self.finish_settings(s)
        return self.end(s, "failed", "Заряд " + str(battery) + "%, а станции рядом нет: остановил робота на месте, чтобы он не разрядился в её поисках. "
                        "Отнесите его на станцию.")

    async def run_ended(self, s, now, returning):
        cfg = s["settings"]; s["run"] = None
        if s["phase"] == "scan":
            if returning: await self.send(s, "stop", tag="scan-end")
            s["scanned"] = True
            await self.after_scan(s)
            if s.get("kind") == "extend":
                s["phase"] = "finish"; s["finish"] = "stay"; s["finish_at"] = now
                self.log(s, "Обследование закончено — робот останется там, где его закончил.", event=False)
                return await self.finish(s, (self.e.state or {}).get("status"), now)
            s["phase"] = "clean"
            if returning: s["next"] = {"do": "pass", "at": now}; return s
            return await self.next_pass(s, now)
        if s["pass"] < cfg["passes"]:
            if returning:
                await self.send(s, "stop", tag="pass-end-" + str(s["pass"]))
                s["next"] = {"do": "pass", "at": now}; return s
            return await self.next_pass(s, now)
        s["phase"] = "finish"; s["finish_at"] = now
        s["finish"] = "dock" if cfg["finish"] == "dock" or (cfg["finish"] == "auto" and s.get("dock_known") is not False) else "stay"
        self.log(s, "Уборка закончена. " + ("Робот возвращается на станцию." if s["finish"] == "dock" else
                                            "Станции рядом нет — робот останется там, где закончил."))
        return await self.finish(s, (self.e.state or {}).get("status"), now)

    async def finish(self, s, status, now):
        code = digits((self.e.state or {}).get("error"))
        if s["finish"] == "stay":
            if status == "returning" or code in NO_DOCK and status not in ("idle", "docked"):
                if not s.get("stay_stop"):
                    s["stay_stop"] = now
                    await self.send(s, "stop", tag="stay")
                    self.log(s, "Робот поехал искать станцию — остановил его на месте.", event=False)
                elif now - s["stay_stop"] > STOP_WAIT:
                    return self.end(s, "failed", "Робот не остановился — проверьте его.")
                return s
            if status in ("idle", "docked", "paused"):
                await self.finish_settings(s)
                return self.end(s, "done", self.result(s, "Робот остался там, где закончил уборку."))
            return s
        if status == "docked":
            await self.finish_settings(s)
            return self.end(s, "done", self.result(s, "Робот на станции."))
        if status == "idle" and not s.get("dock_sent"):
            s["dock_sent"] = True
            ok, reason = await self.send(s, "dock", tag="dock")
            if not ok:
                await self.finish_settings(s)
                return self.end(s, "done", self.result(s, "Вернуть на станцию не удалось: " + reason + "."))
            return s
        if code in NO_DOCK or (status == "idle" and s.get("dock_sent") and now - s["finish_at"] > 120):
            await self.finish_settings(s)
            return self.end(s, "done", self.result(s, "Станцию робот не нашёл и остался на месте."))
        if now - s["finish_at"] > DOCK_WAIT:
            await self.send(s, "stop", tag="dock-timeout")
            await self.finish_settings(s)
            return self.end(s, "done", self.result(s, "Робот не доехал до станции за 15 минут — остановил его."))
        return s

    def result(self, s, tail):
        bits = ["Карта дополнена по пути пульта." if s.get("kind") == "extend" and s.get("extended") else
                "Обследование пути пульта завершено." if s.get("kind") == "extend" else
                "Уборка с места завершена: проходов " + str(s.get("pass", 0)) + "."]
        if s.get("extend_text"): bits.append(s["extend_text"])
        if s.get("tries"): bits.append("Робот терял положение: " + str(s["tries"]) + " раз(а); Vacuum останавливал поиск станции.")
        if s.get("restore_text"): bits.append(s["restore_text"])
        bits.append(tail)
        return " ".join(bits)

    async def finish_settings(self, s):
        if not s.get("memory"): return
        done, skipped = await autotune.restore(self.e, s["memory"], f"here-{s['id']}-restore")
        s["memory"] = {}
        if done or skipped: s["restore_text"] = autotune.text(done, skipped, "Настройки возвращены")

    async def after_scan(self, s):
        """Did the survey grow the map? Save the grown map as a new plan version."""
        await self.e.coverage.finish()
        after = await self.e.refresh_map()
        if after.get("stale") or not s.get("map_before"):
            s["extend_text"] = "Сравнить карту до и после обследования нельзя: карта недоступна (НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА)."
            self.log(s, s["extend_text"]); return
        grew, text = compare(s["map_before"], snapshot(after))
        if grew: text += await save_grown(self.e, "Карта, дополненная с места", "here-" + s["id"], s)
        s["extend_text"] = text; s["extended"] = grew
        self.log(s, text)


def engine(req): return req.app.state.engine


def public(s):
    if not s: return None
    return {k: v for k, v in s.items() if k not in ("memory",)} | {"title": PHASES.get(s.get("phase"), s.get("phase")),
                                                                  "place_text": PLACES.get(s.get("place"), "определяю…")}


@router.get("")
async def read(req: Request):
    h = engine(req).here
    e = engine(req)
    return {"settings": h.settings().model_dump(), "session": public(h.session()), "last": public(h._get("here_last")),
            "places": PLACES, "remote": e.remote.public() if hasattr(e, "remote") else None}


@router.put("/settings")
async def put_settings(body: Settings, req: Request):
    h = engine(req).here; h._put("here_settings", body.model_dump())
    return {"settings": body.model_dump()}


@router.post("/start")
async def start(body: Start, req: Request):
    e = engine(req)
    async with e.lock:
        cfg = body.settings or e.here.settings()
        if body.settings: e.here._put("here_settings", cfg.model_dump())
        return public(await e.here.start_locked(cfg, body.takeover))


@router.post("/cancel")
async def cancel(req: Request):
    e = engine(req)
    async with e.lock:
        return public(await e.here.cancel_locked())


@router.post("/extend")
async def extend(req: Request):
    """Join the ground driven with the Pult to the map now (survey of that ground)."""
    e = engine(req)
    async with e.lock:
        if not e.remote.offer(): raise HTTPException(409, "Нет пройденной с пульта новой местности")
        return public(await e.remote.extend_locked())


@router.post("/extend/dismiss")
async def extend_dismiss(req: Request):
    e = engine(req)
    async with e.lock:
        e.remote.drop("Дополнение карты по пути пульта отменено вами. Путь сохранён в истории треков.")
        return {"remote": None}


@router.post("/simulate")
async def simulate(body: Place, req: Request):
    """Developer simulator only: carry the robot somewhere to try «Уборка с места»."""
    e = engine(req)
    if e.p.name != "simulator": raise HTTPException(404, "Доступно только в тестовом симуляторе")
    async with e.lock:
        e.p.place(body.place); await e.refresh(force=True)
        return {"state": e.state}
