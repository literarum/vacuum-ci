"""Guided, durable missions. Free text is a draft, never a command.

Physical mapping, perimeter routing and scrub force are not invented capabilities.
All dispatches use the existing command engine. Acknowledgement != completion.
"""
import json
import re
import time
import uuid
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from .commands import Command
from .providers import stamp
from .workflows import WorkflowSpec
from .station import busy as station_busy
from . import mapstudio, autotune
from .spatial import Align, registration
from shapely.geometry import Polygon
from shapely.ops import nearest_points

router = APIRouter(prefix="/api/missions")
POWER_LABELS={"quiet":"тихая","standard":"стандартная","strong":"сильная","max":"максимальная"}
WATER_LABELS={1:"низкая",2:"средняя",3:"высокая",4:"максимальная"}
STATUS_LABELS={"acknowledged":"Принята","verified":"Выполнена","no_effect":"Робот не отреагировал","rejected":"Отклонена","uncertain":"Результат не определён","dispatching":"Отправляется"}
COMMAND_DETAILS={"Provider accepted; physical result not proven":"адаптер принял команду, физическое выполнение не подтверждено",
                 "Control validation failed before dispatch":"не прошла проверку до отправки",
                 "Provider error; inspect state before retrying":"ошибка адаптера, проверьте состояние перед повтором",
                 "Interrupted before outcome was recorded":"прервано до записи результата"}
def outcome(row):
    """Human-readable command outcome for the mission journal."""
    return STATUS_LABELS.get(row["status"],row["status"])+": "+COMMAND_DETAILS.get(row["detail"],row["detail"])

class MissionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1,max_length=80)
    request: str = Field(default="",max_length=2000)
    scope: Literal["selected","all"] = "selected"
    floor: str = Field(default="1",min_length=1,max_length=40)
    passes: int = Field(default=3,ge=1,le=10,strict=True)
    strategy: Literal["dry_then_wet","both","dry","wet","none"] = "dry_then_wet"
    scan: bool = False
    objects: bool = False
    merge: bool = False
    edge: bool = False
    scrub: bool = False
    coverage: bool = False
    dock: bool = True
    power: Literal["quiet","standard","strong","max"] | None = None
    water: int | None = Field(default=None,ge=1,le=4,strict=True)
    min_battery: int = Field(default=30,ge=20,le=100,strict=True)
    rescan: bool = False
    gaps_from: str | None = Field(default=None,max_length=80,pattern=r"^run-[0-9-]+$")
    # v0.39: rooms are chosen when the mission is launched, so the autopilot never stops to ask.
    rooms: list[str] = Field(default_factory=list,max_length=30)

class Advance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step: int = Field(ge=0,le=100,strict=True)
    confirm: Literal[True]
    rooms: list[str] = Field(default_factory=list,max_length=30)
    revision: str | None = Field(default=None,max_length=160)
    plan_id: str | None = Field(default=None,max_length=80)
    plan_revision: int | None = Field(default=None,ge=1,strict=True)

class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1,max_length=2000)

def templates():
    base = dict(scope="selected", passes=3, strategy="dry_then_wet",power="max",water=2)
    data = [
      ("rescan","Полное пересканирование квартиры",dict(rescan=True,scope="all",strategy="none",passes=1,merge=True,dock=True)),
      ("survey_clean","Обследовать, соединить карты и тщательно убрать",dict(base,scan=True,objects=True,merge=True,edge=True,scrub=True,coverage=True)),
      ("deep","Глубокая уборка: сухая + два влажных прохода",dict(base,edge=True,scrub=True,coverage=True)),
      ("survey","Обследовать новое пространство",dict(scan=True,objects=True,merge=True,strategy="none",dock=False)),
      ("edge","Уборка с вниманием к периметру",dict(base,edge=True,coverage=True,strategy="both",passes=2)),
      ("wet","Двойное мытьё пола",dict(strategy="wet",passes=2,water=2,scrub=True,coverage=True)),
      ("dry","Сухая уборка от пыли и шерсти",dict(strategy="dry",passes=2,power="max")),
      ("quiet","Тихая сухая уборка",dict(strategy="dry",passes=1,power="quiet")),
      ("audit","Проверить пропущенные участки",dict(strategy="none",coverage=True,dock=False)),
      ("new_room","Добавить новую комнату в существующую карту",dict(scan=True,objects=True,merge=True,strategy="none",dock=False)),
      ("mixed","Три комбинированных прохода",dict(base,strategy="both",coverage=True)),
    ]
    return [dict(id=id,spec=MissionSpec(name=name,**args).model_dump()) for id,name,args in data]

def suggest(text):
    """Conservative lexical hints only; negation/scope not reliably understood."""
    t=text.casefold().replace("ё","е")
    scan=bool(re.search(r"скан|обслед|картограф|постро[ий].{0,15}карт",t))
    clean=bool(re.search(r"убор|убр|убира|мой|мыть|мыт|вымой|вымы|пылесос|три пол|протри",t))
    whole=bool(re.search(r"пересканир|заново.{0,25}карт|обнов.{0,15}карт|(?:всю|всей|целую|целой)\s+квартир|весь дом|всего дома",t))
    key="rescan" if (scan or "пересканир" in t or re.search(r"заново.{0,25}карт|обнов.{0,15}карт",t)) and whole else "survey_clean" if scan and clean else "survey" if scan else "deep" if clean else "audit"
    spec=next(x["spec"].copy() for x in templates() if x["id"]==key)
    spec["request"]=text
    if re.search(r"(?:\b3\b|три|трех)\s*(?:проход|раз)",t): spec["passes"]=3
    elif re.search(r"(?:\b2\b|два|двух)\s*(?:проход|раз)",t): spec["passes"]=2
    elif re.search(r"(?:\b1\b|один)\s*(?:проход|раз)",t): spec["passes"]=1
    if re.search(r"периметр|плинтус|вдоль стен|у стен",t): spec["edge"]=True
    if re.search(r"три пол|оттир|усерд|тщательн.{0,25}мы",t): spec["scrub"]=True
    return {"spec":spec,"warning":"Это словарная подсказка, не AI и не исполнение. Проверьте все параметры и область: отрицания, условия, названия комнат и произвольные требования не интерпретируются."}

MODE_TITLES={0:"пылесос + мытьё",1:"сухая уборка",2:"влажная уборка"}

def plan(spec, provider, caps):
    """v0.39: every stage is done by the autopilot. A stage the person must do by hand appears only
    when this connection really cannot do it (no start command, no room cleaning) and says so."""
    stages=[]
    def add(kind,title,detail,**kw): stages.append(dict(kind=kind,title=title,detail=detail,**kw))
    def manual(title,detail,link=None): add("manual",title,detail,link=link)
    def command(title,detail,action,args=None,**kw): add("command",title,detail,action=action,args=args or {},**kw)
    can=lambda x: caps.get(x) in ("declared","verified","simulated")
    tunable=can("power") or can("water") or caps.get("extra") in ("declared","verified","simulated","experimental")
    gapfill=caps.get("zone") in ("declared","verified","simulated","experimental")
    mode_args=lambda m: {"mode":m} if can("mode") else {}
    add("check","Проверить готовность","Автопилот сам проверяет связь, ошибки робота, станцию и заряд. Если робот занят другой уборкой, миссия ждёт до 30 минут и затем останавливается с причиной.")
    def coverage_stages(first_title):
        add("coverage",first_title,"Vacuum строит собственный трек робота (его координаты getPos каждые 2–5 с), расширяет его на ширину уборки 30 см и ищет места, где робот не проехал: углы, закутки за мебелью, полосы между проходами. Если канала положения нет — шаг пропускается с пояснением.")
        if gapfill:
            add("gapfill","Доехать до каждого пропуска","Робот по очереди проезжает прямоугольник вокруг каждого найденного пропуска своей зональной командой (ECOVACS customArea, в его же координатах). Автопилот ждёт окончания каждой зоны."+(" Экспериментально: на живом T30C не проверено." if caps.get("zone")=="experimental" else ""))
            add("coverage","Проверить покрытие после дочистки","Трек основного прохода и всех дочисток сводится в один. То, что осталось непокрытым после повторного захода, почти наверняка недоступно роботу (мебель, ножки, проём уже 30 см).",after=True)
    if spec.gaps_from:
        coverage_stages("Найти пропуски в выбранной уборке")
        add("report","Итог","Автопилот сам соберёт отчёт: сколько пропусков найдено и дочищено, покрытие до и после.")
        return stages
    mapping=spec.rescan or spec.scan
    if mapping or spec.merge:
        add("baseline","Запомнить текущую карту","Vacuum сам возьмёт последнюю сохранённую версию плана этого этажа, чтобы потом сравнить. Если карт ещё нет — шаг пропускается.")
    if mapping:
        # ECOVACS has no open «drive and map without cleaning» command (deebot-client, ecovacs-deebot.js);
        # the survey profile is the nearest honest thing: minimum suction, vacuum-only mode, water 0.
        if tunable:
            add("tune","Режим обследования: только езда и карта","Минимальная тяга, мопы не используются (режим «только пылесос», подача воды 0), без усиления на коврах, с продолжением после зарядки. Полностью выключить всасывание открытым протоколом ECOVACS нельзя — это ближайший режим. Прежние настройки автопилот вернёт сам.",settings={"survey":True})
        if can("start"):
            command("Объехать всю квартиру","Робот проходит весь дом и по пути строит и обновляет свою карту; Vacuum записывает его трек вдвое чаще обычного. Отдельной команды «построить карту заново» в открытых протоколах ECOVACS нет.","start",mode_args(1),purpose="scan")
            add("verify","Дождаться окончания объезда","Автопилот следит за состоянием: объезд начался, закончился, робот свободен. Ошибка, застревание или долгий простой останавливают его с причиной.")
        else:
            manual("Объехать всю квартиру","Это подключение не умеет запускать уборку. Запустите уборку всего дома в приложении ECOVACS — автопилот увидит окончание сам.")
            add("verify","Дождаться окончания объезда","Автопилот ждёт, когда робот начнёт и закончит объезд.")
        coverage_stages("Найти места, куда робот не доехал")
        add("rooms_check","Проверить, во все ли комнаты заехал робот","По треку и комнатам карты робота автопилот находит комнаты, куда робот не заезжал (обычно закрыта дверь), и проезды между комнатами (двери и проёмы). Если комната закрыта — пришлёт оповещение «откройте дверь» и сам доснимет её.")
        if tunable:
            add("restore","Вернуть прежние настройки","Мощность, вода и режим возвращаются к тем, что были до миссии.")
        add("capture","Сохранить новую карту","Карта робота после объезда сохраняется отдельной версией. Старая не меняется.")
        add("analyze","Разобрать карту: комнаты, двери, препятствия","Комнаты — из карты робота; двери и проёмы — места, где трек переходит из комнаты в комнату; препятствия и мебель — места, куда робот не смог заехать даже при повторном заходе. Всё сохраняется в план как отдельные слои, их можно поправить в Редакторе карты.")
    elif spec.merge:
        add("capture","Получить свежий снимок","Сохранить отдельный снимок карты робота. Это чтение карты, не физическое сканирование.")
    if mapping or spec.merge:
        add("align","Сравнить со старой картой","Совмещение по общим комнатам: что добавилось и что сдвинулось. Если сравнивать не с чем — шаг пропускается с пояснением.")
    if spec.strategy!="none":
        action="rooms" if spec.scope=="selected" else "start"
        if spec.scope=="selected":
            if can("rooms"):
                add("scope","Сверить комнаты с картой","Комнаты выбраны при запуске; автопилот сверяет их с текущей картой робота и пропускает те, которых в ней больше нет.")
            else:
                manual("Выбрать область в приложении ECOVACS","Это подключение не умеет убирать отдельные комнаты. Запустите уборку нужных комнат в приложении ECOVACS — автопилот увидит окончание сам. Уборка всего дома вместо выбранной области не запускается.")
        modes={"dry":1,"wet":2,"both":0}
        sequence=[(1 if i==0 else 2) if spec.strategy=="dry_then_wet" else modes[spec.strategy] for i in range(spec.passes)]
        n=len(sequence)
        for i,mode in enumerate(sequence,1):
            if tunable and (i==1 or mode!=sequence[i-2]):
                s={"mode":mode}
                if i==1:
                    s.update({k:v for k,v in (("power",spec.power),("edge",spec.edge),("continuous",True)) if v})
                    if spec.scrub and mode!=1: s["scrub"]=True
                if spec.water and mode!=1: s["water"]=spec.water
                parts=[MODE_TITLES[mode]]+(["мощность "+POWER_LABELS[spec.power]] if spec.power and i==1 else [])+(["вода "+WATER_LABELS[spec.water]] if spec.water and mode!=1 else [])+(["края"] if spec.edge and i==1 else [])+(["оттирание"] if spec.scrub and mode!=1 and i==1 else [])
                add("tune","Настроить робота: "+MODE_TITLES[mode],"Автопилот сам отправит: "+", ".join(parts)+". Настройки, которых нет у этого подключения, пропускаются с пояснением.",settings=s)
            if can(action) or (action=="start" and provider=="home_assistant" and can("start")):
                command(f"Проход {i} из {n}: {MODE_TITLES[mode]}","Автопилот запускает проход, когда робот и станция свободны и заряд не ниже минимума миссии.",action,mode_args(mode),purpose="clean")
            elif spec.scope=="selected":
                pass   # the person starts it in ECOVACS HOME (stage above); verify still watches
            else:
                manual(f"Проход {i} из {n}: {MODE_TITLES[mode]}","Это подключение не умеет запускать уборку. Запустите её в приложении ECOVACS — автопилот увидит окончание сам.")
            add("verify",f"Дождаться окончания прохода {i}","Автопилот видит, что робот начал, закончил и свободен. Качество уборки по состоянию робота не измеряется — для этого покрытие по треку.")
        if spec.coverage: coverage_stages("Проверить покрытие уборки")
        if tunable: add("restore","Вернуть прежние настройки","Мощность, вода и режим возвращаются к тем, что были до миссии.")
    elif spec.coverage and not mapping:
        coverage_stages("Проверить покрытие последней уборки")
    if spec.dock and (spec.strategy!="none" or mapping) and can("dock"):
        command("Вернуть на станцию","Если робот уже на станции, команда не отправляется.","dock")
        add("verify_dock","Дождаться станции","Автопилот ждёт, когда робот встанет на станцию.")
    add("report","Итог миссии","Автопилот сам соберёт отчёт: что сделано, покрытие, найденные комнаты и двери, что не получилось и почему. Карту можно посмотреть в Редакторе карты.")
    return stages

def join_candidates(base,additions):
    """Nearest boundary pair is a geometric hint, never a detected door or historical pose."""
    old=[(f,Polygon(f.points)) for f in base.features if f.kind=="room"]
    hints=[]
    for f in additions:
        g=Polygon(f["points"])
        if not old: continue
        match,poly=min(old,key=lambda x:g.boundary.distance(x[1].boundary))
        a,b=nearest_points(g.boundary,poly.boundary)
        hints.append({"new_room":f["name"],"old_room":match.name,"distance_m":a.distance(b)*base.meters_per_unit,
                      "new_point":[a.x,a.y],"old_point":[b.x,b.y],
                      "status":"geometric_hint_not_verified_connection"})
    return hints

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS missions (
      id TEXT PRIMARY KEY, spec TEXT NOT NULL, stages TEXT NOT NULL,
      step INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, context TEXT NOT NULL,
      history TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS missions_created ON missions(created_at)")
    db.commit()

def get(e,id):
    r=e.db.rows("SELECT * FROM missions WHERE id=?",(id,))
    if not r: raise HTTPException(404,"Mission not found")
    return r[0]

def public(row):
    return {**row,**{k:json.loads(row[k]) for k in ("spec","stages","context","history")}}

def save_progress(e,r,context,history,step,status):
    e.db.write("UPDATE missions SET context=?,history=?,step=?,status=?,updated_at=? WHERE id=?",
               (json.dumps(context,ensure_ascii=False),json.dumps(history,ensure_ascii=False),step,status,stamp(),r["id"]))
    return public(get(e,r["id"]))

def chosen_plan(e,body,floor):
    if not body.plan_id or body.plan_revision is None:
        raise HTTPException(422,"Выберите сохранённый план и его ревизию")
    r=mapstudio.get(e.db.db,body.plan_id)
    if r["revision"]!=body.plan_revision: raise HTTPException(409,"План изменился; обновите выбор")
    p=mapstudio.Plan.model_validate_json(r["data"])
    if p.floor!=floor: raise HTTPException(409,"План относится к другому этажу")
    return r,p

def pinned_plan(e,id,rev):
    row=e.db.db.execute("SELECT data FROM map_plan_versions WHERE plan_id=? AND revision=?",(id,rev)).fetchone()
    if not row: raise HTTPException(409,"Исходная версия плана недоступна")
    return mapstudio.Plan.model_validate_json(row[0])

def ensure_online(e):
    if not e.online: raise HTTPException(503,"Нет актуального состояния робота")

async def scope_map(e):
    m=await e.refresh_map()
    if m.get("stale") or not m.get("revision") or m["revision"]=="unknown":
        raise HTTPException(409,"Нужна актуальная карта с ревизией")
    return m

def validate_scope(m,rooms,revision):
    allowed={r["id"] for r in m.get("rooms",[]) if r.get("cleanable") is not False}
    if not rooms or len(rooms)!=len(set(rooms)) or not set(rooms)<=allowed or revision!=m["revision"]:
        raise HTTPException(409,"Выберите комнаты из актуальной карты; карта изменилась или область недоступна")

@router.get("/templates")
async def catalog(): return templates()

@router.post("/draft")
async def draft(body:Draft): return suggest(body.text)

@router.post("/preview")
async def preview(body:MissionSpec,req:Request):
    e=req.app.state.engine
    async with e.lock:
        await e.refresh(force=True)
        return {"provider":e.p.name,"online":e.online,"stages":plan(body,e.p.name,e.caps)}

@router.post("")
async def create(body:MissionSpec,req:Request):
    e=req.app.state.engine
    async with e.lock:
        await e.refresh(force=True)
        id=uuid.uuid4().hex; now=stamp()
        e.db.write("INSERT INTO missions VALUES(?,?,?,0,'ready','{}','[]',?,?)",
                   (id,body.model_dump_json(),json.dumps(plan(body,e.p.name,e.caps),ensure_ascii=False),now,now))
        return public(get(e,id))

@router.get("")
async def listing(req:Request):
    e=req.app.state.engine
    return [public(r) for r in e.db.rows("SELECT * FROM missions ORDER BY created_at DESC LIMIT 50")]

@router.get("/last-good")
async def last_good(req:Request):
    """v0.40 «Просто убрать»: the latest mission that finished on its own, to repeat with one button."""
    e=req.app.state.engine
    for row in e.db.rows("SELECT * FROM missions WHERE status='completed' ORDER BY updated_at DESC LIMIT 20"):
        r=public(row)
        if r["spec"].get("gaps_from"): continue        # tied to one old run: repeating it means nothing
        return {"id":r["id"],"name":r["spec"]["name"],"finished_at":r.get("updated_at"),"rooms":len(r["spec"].get("rooms") or [])}
    return {"id":None}

@router.get("/{id}")
async def read(id:str,req:Request): return public(get(req.app.state.engine,id))

@router.post("/{id}/cancel")
async def cancel(id:str,req:Request):
    e=req.app.state.engine
    async with e.lock:
        r=public(get(e,id))
        if r["status"] in ("ready","blocked"):
            # A guided cancellation does not stop the current physical job.
            wf=r["context"].get("workflow") or "ms-"+id
            if e.db.rows("SELECT id FROM workflow_runs WHERE id=?",(wf,)):
                e.workflows.cancel(wf)
            return save_progress(e,r,r["context"],r["history"],r["step"],"cancelled")
        return r

@router.post("/{id}/advance")
async def advance(id:str,body:Advance,req:Request):
    e=req.app.state.engine
    async with e.lock:
        return await step_locked(e,id,body)

async def step_locked(e,id,body,by="user"):
        r=public(get(e,id))
        if r["status"]!="ready" or r["step"]!=body.step:
            raise HTTPException(409,"Миссия изменилась или остановлена; обновите экран")
        st=r["stages"][r["step"]]; context=r["context"]; history=r["history"]
        spec=MissionSpec.model_validate(r["spec"]); kind=st["kind"]
        detail="Подтверждено пользователем, не автоматическая проверка" if by=="user" else "Подтверждено при запуске автопилота"
        if kind=="baseline" and by=="auto" and not body.plan_id:
            context.update(base_id=None,base_revision=None)
            detail="Сохранённых карт этого этажа нет: новая карта станет первой"
        elif kind=="baseline":
            row,p=chosen_plan(e,body,spec.floor)
            context.update(base_id=row["id"],base_revision=row["revision"])
            detail="Предыдущий план зафиксирован: "+p.name+" · версия "+str(row["revision"])
        elif kind=="capture":
            if body.plan_id:
                row,p=chosen_plan(e,body,spec.floor)
                if row["id"]==context.get("base_id"): raise HTTPException(409,"Новый снимок должен быть отдельным от исходного плана")
                context.update(scan_id=row["id"],scan_revision=row["revision"])
                detail="Выбран пользователем отдельный новый снимок: "+p.name
            else:
                saved=await mapstudio.capture_locked(e,e.db.db,mapstudio.Capture(name=("Снимок · "+spec.name)[:80],floor=spec.floor),id="ms-scan-"+id)
                context.update(scan_id=saved["id"],scan_revision=saved["revision"])
                detail="Сохранён снимок доступной карты; физическое сканирование не проверялось"
        elif kind=="align" and not body.plan_id and not context.get("base_id"):
            detail="Сравнивать не с чем: это первая сохранённая карта этажа"
        elif kind=="align":
            if body.plan_id:
                row,p=chosen_plan(e,body,spec.floor)
                if row["id"] in (context.get("base_id"),context.get("scan_id")):
                    raise HTTPException(409,"Выберите отдельный сохранённый объединённый план")
                context.update(merged_id=row["id"],merged_revision=row["revision"],registration={"mode":"user_confirmed"})
                detail="Выбран вручную подготовленный вариант; автоматическое совпадение не доказано"
            else:
                base=pinned_plan(e,context.get("base_id"),context.get("base_revision"))
                scanrow=mapstudio.get(e.db.db,context.get("scan_id"))
                scan=mapstudio.Plan.model_validate_json(scanrow["data"])
                if scan.floor!=spec.floor: raise HTTPException(409,"Снимок относится к другому этажу")
                pid="ms-merged-"+id
                existing=e.db.db.execute("SELECT id FROM map_plans WHERE id=?",(pid,)).fetchone()
                if existing:
                    # A previous attempt saved the candidate, but may not have committed mission progress.
                    raise HTTPException(409,"Предложение уже сохранено в Редакторе карты. Выберите его вручную для подтверждения.")
                try:
                    # v0.54: a scan carries the robot's own scale. A base measured by hand keeps its
                    # measure; the two are matched by shape, as they were before scans had a scale.
                    match=registration(Align(base=base,scan=scan.model_copy(update={"meters_per_unit":None})))
                    merged=mapstudio.Plan.model_validate({**base.model_dump(),"name":("Предложение · "+spec.name)[:80],"features":[*[f.model_dump() for f in base.features],*match["additions"]],"source_frame":None,"source_revision":None})
                except (ValueError,HTTPException) as exc:
                    if isinstance(exc,HTTPException) and not spec.rescan: raise
                    if not spec.rescan: raise HTTPException(422,"Недостаточно надёжной геометрии; подготовьте соединение вручную в Редакторе карты") from exc
                    # A rescan already reached its goal (the new map is saved); a failed comparison is reported, not fatal.
                    history.append(dict(step=body.step,at=stamp(),detail="Автоматически совместить карты не удалось: мало общих ориентиров или нет масштаба. Новая карта сохранена отдельно, сравните её в Редакторе карты."))
                    step=body.step+1
                    return save_progress(e,r,context,history,step,"completed" if step==len(r["stages"]) else "ready")
                saved=mapstudio.save(e.db.db,pid,merged,reason="mission-registration-candidate")
                context.update(merged_id=pid,merged_revision=saved["revision"],registration={k:match[k] for k in ("mode","anchor_count","rms_m","max_error_m","rotation_deg","scale_ratio","translation","changes","unmatched_base")})
                context["registration"]["new_rooms"]=len(match["additions"])
                context["registration"]["join_candidates"]=join_candidates(base,match["additions"])
                context["registration"]["scan_revision"]=scanrow["revision"]
                detail=f"Сохранено предложение: {len(match['additions'])} новых комнат; RMS {match['rms_m']:.3f} м. Требуется визуальная проверка."
        elif kind=="check":
            await e.refresh(force=True);ensure_online(e)
            if e.state.get("error") and e.state.get("status") not in ("idle","docked"):
                raise HTTPException(409,"Робот сообщает об ошибке: "+str(e.state.get("error")))
            detail="Робот на связи, ошибок нет; заряд "+str(e.state.get("battery") if e.state.get("battery") is not None else "—")+"%"
        elif kind=="tune" and "settings" in st:
            memory=context.setdefault("tune_memory",{})
            done,skipped=await autotune.apply(e,st["settings"],f"ms-{id}-{body.step}",memory)
            detail=autotune.text(done,skipped)
        elif kind=="tune":
            detail=await tune_locked(e,id,body.step)
        elif kind=="restore":
            done,skipped=await autotune.restore(e,context.get("tune_memory") or {},f"ms-{id}-{body.step}")
            context["tune_memory"]={}
            detail=autotune.text(done,skipped,"Возвращено") if done or skipped else "Возвращать нечего: настройки не менялись или робот их не сообщает"
        elif kind=="rooms_check":
            detail=await rooms_check_locked(e,r,spec,by)
        elif kind=="analyze":
            detail=analyze_locked(e,r,spec)
        elif kind=="report":
            detail=report_text(r)
            context["report"]=detail
        elif kind=="coverage":
            if e.coverage.run and (e.coverage.mission==id or spec.gaps_from): await e.coverage.finish()
            detail=coverage_locked(e,r,spec,st.get("after",False))
        elif kind=="gapfill":
            done=context.get("gap_i",0); total=len((context.get("coverage") or {}).get("gaps") or [])
            context.pop("zone_run",None)
            detail=("Дочищено пропусков: "+str(done)+" из "+str(total) if by=="auto" else
                    "Дочистка пропущена пользователем (сделано "+str(done)+" из "+str(total)+")") if total else "Пропусков, которые стоит дочищать, нет"
        elif kind=="scope" and not body.rooms and spec.rooms:
            # v0.39: the rooms chosen at launch, checked against the robot's current map.
            m=await scope_map(e)
            allowed={x["id"]:x.get("name") or x["id"] for x in m.get("rooms",[]) if x.get("cleanable") is not False}
            keep=[x for x in spec.rooms if x in allowed]; lost=[x for x in spec.rooms if x not in allowed]
            if not keep: raise HTTPException(409,"Ни одной из выбранных комнат нет в текущей карте робота")
            context.update(rooms=keep,revision=m["revision"],source_frame=m.get("source_frame"))
            detail="Комнаты: "+", ".join(allowed[x] for x in keep)+(" · нет в карте робота, пропущены: "+", ".join(lost) if lost else "")
        elif kind=="scope":
            m=await scope_map(e);validate_scope(m,body.rooms,body.revision)
            context.update(rooms=body.rooms,revision=body.revision,source_frame=m.get("source_frame"))
            detail="Область привязана к текущей ревизии карты"
        elif kind in ("command","sequence"):
            prior=e.db.rows("SELECT * FROM workflow_runs WHERE id=?",("ms-"+id,)) if kind=="sequence" else []
            if prior:
                if prior[0]["workflow_id"]!="mission-"+id: raise HTTPException(409,"Конфликт идентификаторов программы")
                context["workflow"]="ms-"+id
                history.append(dict(step=body.step,at=stamp(),detail="Восстановлена ранее созданная программа; повторного запуска нет"))
                return save_progress(e,r,context,history,body.step+1,"ready")
            if kind=="command":
                args=dict(st["args"])
                if st["action"]=="rooms":
                    if not context.get("rooms") or not context.get("revision"): raise HTTPException(409,"Область не зафиксирована")
                    args.update(rooms=context["rooms"],revision=context["revision"])
                key=f"ms-{id}-{body.step}"
                prev=e.db.rows("SELECT * FROM commands WHERE key=?",(key,))
                if prev:
                    q=prev[0]
                    if q["action"]!=st["action"] or json.loads(q["args"])!=args: raise HTTPException(409,"Конфликт ранее записанной команды")
                    detail=outcome(q)+"; повторной отправки нет"
                    history.append(dict(step=body.step,at=stamp(),detail=detail))
                    ok=q["status"] in ("acknowledged","verified")   # verified: the robot's state already confirmed it
                    n=body.step+1 if ok else body.step
                    return save_progress(e,r,context,history,n,("completed" if n==len(r["stages"]) else "ready") if ok else "blocked")
            await e.refresh(force=True);ensure_online(e)
            if e.drive.active() or e.workflows.active(): raise HTTPException(409,"Робот занят другим управляющим сеансом")
            if e.state.get("status") not in ("idle","docked") or station_busy(e.state):
                raise HTTPException(409,"Робот и станция должны быть свободны")
            if kind=="sequence" or st.get("action") in ("rooms","start"):
                if (e.state.get("battery") or 0)<spec.min_battery: raise HTTPException(409,"Заряд ниже минимума миссии")
                if spec.scope=="selected" and (kind=="sequence" or st.get("action")=="rooms"):
                    m=await scope_map(e)
                    validate_scope(m,context.get("rooms",[]),context.get("revision"))
                    if m.get("source_frame")!=context.get("source_frame"): raise HTTPException(409,"Координатная система карты изменилась")
            if kind=="sequence":
                if e.p.name!="simulator": raise HTTPException(409,"Автоматическая последовательность только в симуляторе")
                if spec.power and e.state.get("power")!=spec.power:
                    raise HTTPException(409,"Мощность изменилась после настройки; проверьте пульт")
                if spec.water and spec.strategy!="dry" and e.state.get("water")!=spec.water:
                    raise HTTPException(409,"Подача воды изменилась после настройки; проверьте пульт")
                # Deterministic keys make a crash/retry unable to launch another sequence.
                wf_id="mission-"+id
                key="ms-"+id
                existing=e.db.rows("SELECT * FROM workflows WHERE id=?",(wf_id,))
                if not existing:
                    workflow=WorkflowSpec(name=spec.name,steps=[{"rooms":context.get("rooms",[]),"mode":m,"passes":1} for m in st["modes"]],min_battery=spec.min_battery)
                    e.db.write("INSERT INTO workflows VALUES(?,?,?)",(wf_id,workflow.name,workflow.model_dump_json()))
                result=await e.workflows.launch_locked(wf_id,key)
                context["workflow"]=key
                detail="Программа поставлена в очередь симулятора"
            elif st["action"]=="dock" and e.state.get("status")=="docked":
                detail="Робот уже на станции; дополнительная команда не отправлена"
            else:
                result=await e.run_locked(Command(action=st["action"],args=args,key=key),min_battery=spec.min_battery if st["action"] in ("start","rooms") else None)
                detail=outcome(result)
                if st["action"] in ("start","rooms"):
                    purpose=st.get("purpose") or ("scan" if spec.rescan else None)
                    if purpose:
                        await e.coverage.finish(); e.coverage.fast(seconds=6*3600 if purpose=="scan" else 0,mission=id,purpose=purpose)
                    # The run the next «verify» stage waits for: started, seen cleaning, ended.
                    context["run"]={"at":time.time(),"seen":e.state.get("status") in RUNNING,"step":body.step}
                if result["status"]!="acknowledged":
                    history.append(dict(step=body.step,at=stamp(),detail=detail))
                    return save_progress(e,r,context,history,body.step,"blocked")
        elif kind=="sequence_verify":
            runs=e.db.rows("SELECT status FROM workflow_runs WHERE id=?",(context.get("workflow"),))
            if not runs or runs[0]["status"]!="completed":
                raise HTTPException(409,"Все проходы симулятора ещё не подтверждены; проверьте раздел «Программы уборки»")
            detail="Все проходы подтверждены движком симулятора"
        elif kind in ("verify","verify_dock"):
            await e.refresh(force=True);ensure_online(e)
            allowed=("docked",) if kind=="verify_dock" else ("idle","docked")
            if e.state.get("status") not in allowed:
                raise HTTPException(409,"Текущее состояние не подтверждает окончание; проверьте робот")
            context.pop("run",None)
            detail=("Робот на станции" if kind=="verify_dock" else
                    "Пользователь подтвердил результат; сервер проверил состояние, но не качество уборки" if by=="user"
                    else "Робот закончил и свободен — проверено по его состоянию, качество уборки не измеряется")
        history.append(dict(step=body.step,at=stamp(),detail=detail))
        step=body.step+1
        return save_progress(e,r,context,history,step,"completed" if step==len(r["stages"]) else "ready")


# ---------------------------------------------------------------------------------------------
# v0.38 Thorough scan: robot settings, own coverage track, gap fill
# ---------------------------------------------------------------------------------------------
TUNE=(("continuous","продолжение после зарядки"),("carpet_boost","усиление на коврах"))

async def tune_locked(e,id,step):
    """Switch on the settings that keep one pass complete. Only controls this connection really has."""
    done,skipped=[],[]
    mapping=getattr(getattr(e.p,"controls",None),"mapping",None)
    for key,label in TUNE:
        if e.p.name!="simulator" and (not mapping or key not in mapping):
            skipped.append(label); continue
        try:
            row=await e.run_locked(Command(action="extra",args={"control":key,"value":True},key=f"ms-{id}-{step}-{key}"))
            (done if row["status"] in ("acknowledged","verified") else skipped).append(label)
        except HTTPException:
            skipped.append(label)
    text=("Включено: "+", ".join(done)+". " if done else "")+("Нет у этого подключения или не принято: "+", ".join(skipped)+"." if skipped else "")
    return text.strip() or "Настраивать нечего"

def mission_tracks(e,r,spec,after):
    from . import coverage
    if e.coverage.run and (e.coverage.mission==r["id"] or spec.gaps_from): e.coverage.close()
    if spec.gaps_from:
        ids=[spec.gaps_from]
    else:
        ids=[x["id"] for x in e.db.rows("SELECT id FROM pose_runs WHERE mission=? AND purpose IN ('scan','clean','door') ORDER BY started_at",(r["id"],))]
    if after:
        ids+= [x["id"] for x in e.db.rows("SELECT id FROM pose_runs WHERE mission=? AND purpose='gapfill' ORDER BY started_at",(r["id"],))]
    return ids,[coverage.track(e.db,i) for i in ids]

THRESHOLD_MM=200   # v0.40 «Порог»: the gap fill keeps 20 cm off a door sill (Roborock forum wish)

def no_go_mm(e,floor,frame):
    """«Запретная зона» polygons and «Порог» lines (widened by 20 cm each side) of the newest plan of
    this floor, in the robot's millimetres — only when the plan comes from the robot's map in the same
    frame as the track."""
    from shapely.geometry import Polygon as P, LineString as L
    from shapely import affinity
    for id,rev,data in e.db.db.execute("SELECT id,revision,data FROM map_plans ORDER BY updated_at DESC").fetchall():
        try: p=mapstudio.Plan.model_validate_json(data)
        except ValueError: continue
        if p.floor!=floor: continue
        scale=20.0 if p.source_frame=="simulator" and frame=="sim_mm" else 1.0 if (p.source_frame or "").startswith("ha:") and frame=="robot_raw" else None
        if scale is None: return []
        return ([affinity.scale(P(f.points),scale,scale,origin=(0,0)) for f in p.features if f.kind=="no_go"]
                +[affinity.scale(L(f.points),scale,scale,origin=(0,0)).buffer(THRESHOLD_MM) for f in p.features if f.kind=="threshold"])
    return []

def coverage_locked(e,r,spec,after):
    from . import coverage
    ids,tracks=mission_tracks(e,r,spec,after)
    if not any(sum(p is not None for p in t)>=3 for t in tracks):
        r["context"]["coverage_after" if after else "coverage"]=None
        return ("Трек робота не записан: подключение не отдаёт положение (getPos) или объезд был слишком коротким. "
                "Анализ покрытия пропущен — карта всё равно обновится.")
    res=coverage.combined(tracks)
    res["runs"]=ids
    if after and len(ids)==len(mission_tracks(e,r,spec,False)[0]):
        r["context"]["coverage_after"]=None
        return "Трек дочисток не записан (зона убрана быстрее, чем Vacuum успел опросить положение робота) — повторная оценка покрытия невозможна."
    if after:
        before=r["context"].get("coverage") or {}
        res["before_pct"]=before.get("coverage_pct")
        res["unreachable"]=res.pop("gaps")    # what is still missed after a second visit
        r["context"]["coverage_after"]=res
        return (f"Покрытие после дочистки: {res['coverage_pct']}% (было {res['before_pct']}%). "
                +(f"Осталось {len(res['unreachable'])} мест, куда робот не смог попасть (вероятно, мебель или узкий проём)." if res["unreachable"] else "Непокрытых мест не осталось."))
    # v0.39: places marked «Запретная зона» on the plan are never visited by the gap fill.
    zones=no_go_mm(e,spec.floor,track_frame(e,ids))
    if zones and res.get("gaps"):
        from shapely.geometry import box as _box
        kept=[g for g in res["gaps"] if not any(_box(*g["rect"]).intersects(z) for z in zones)]
        res["skipped_no_go"]=len(res["gaps"])-len(kept); res["gaps"]=kept
    r["context"]["coverage"]=res; r["context"]["gap_i"]=0
    return (f"Покрытие {res['coverage_pct']}% достижимой площади ({res['covered_m2']} из {res['reached_m2']} м², путь {res['path_m']} м). "
            +(f"Найдено пропусков: {len(res['gaps'])}, всего {res['gap_m2']} м²." if res["gaps"] else "Пропусков не найдено.")
            +(f" В запретных зонах и у порогов пропусков: {res['skipped_no_go']} — туда робот не поедет." if res.get("skipped_no_go") else ""))

async def gapfill_auto(e,r):
    """One gap at a time: dispatch a zone clean, wait until the robot was seen cleaning and is free again."""
    ctx=r["context"]; s=e.state or {}; status=s.get("status"); now=time.time()
    gaps=(ctx.get("coverage") or {}).get("gaps") or []
    i=ctx.get("gap_i",0); run=ctx.get("zone_run")
    if run:
        if (status in RUNNING or e.ran_at>run["at"]) and not run.get("seen"):
            run["seen"]=True
        if not run.get("seen"):
            if now-run["at"]>START_GRACE: return note(e,r,"Автопилот остановлен: робот не начал дочистку пропуска за 3 минуты.",off=True)
            return note(e,r,f"Отправил робота к пропуску {i+1} из {len(gaps)}…",event=False)
        if status in ("idle","docked"):
            ctx.pop("zone_run",None); ctx["gap_i"]=i+1
            r["history"].append(dict(step=r["step"],at=stamp(),detail=f"Пропуск {i+1} из {len(gaps)} дочищен ({gaps[i]['gap_m2']} м²)"))
            return save_progress(e,r,ctx,r["history"],r["step"],r["status"])
        if now-run["at"]>RUN_LIMIT: return note(e,r,"Автопилот остановлен: дочистка идёт дольше 4 часов.",off=True)
        return note(e,r,f"Дочищаю пропуск {i+1} из {len(gaps)}…",event=False)
    if i>=len(gaps): return await auto_step(e,r)
    if stale(r):
        return note(e,r,"Автопилот снят: миссия больше 2 часов не продвигалась, и отправлять робота без вас было бы неожиданно. Включите автопилот снова.",off=True)
    if status not in ("idle","docked") or station_busy(s):
        return busy_wait(e,r)
    r["context"].pop("busy_since",None)
    if (s.get("battery") or 0)<max(20,r["spec"]["min_battery"]):
        return note(e,r,"Робот заряжается перед дочисткой — продолжу сам.",event=False)
    await e.coverage.finish(); e.coverage.fast(mission=r["id"],purpose="gapfill")
    try:
        row=await e.run_locked(Command(action="zone",args={"rect":gaps[i]["rect"],"count":1},key=f"ms-{r['id']}-{r['step']}-z{i}"))
    except HTTPException as exc:
        return note(e,r,"Автопилот остановлен:",off=True,reason=str(exc.detail))
    if row["status"] not in ("acknowledged","verified"):
        return note(e,r,"Автопилот остановлен: робот не принял зональную уборку ("+outcome(row)+").",off=True)
    ctx["zone_run"]={"at":now,"seen":e.state.get("status") in RUNNING}
    return note(e,r,f"Отправил робота к пропуску {i+1} из {len(gaps)}…",event=False)


# ---------------------------------------------------------------------------------------------
# v0.39 Rooms, doors, obstacles from the robot's own track; the final report
# ---------------------------------------------------------------------------------------------
DOOR_WAIT=10*60          # after «open the door» the robot goes there by itself in 10 minutes

def track_frame(e,ids):
    rows=[e.db.rows("SELECT frame FROM pose_runs WHERE id=?",(i,)) for i in ids]
    frames={x[0]["frame"] for x in rows if x}
    return frames.pop() if len(frames)==1 else None

async def room_visits(e,r,spec):
    from . import coverage, survey
    ids,tracks=mission_tracks(e,r,spec,True)
    ids+= [x["id"] for x in e.db.rows("SELECT id FROM pose_runs WHERE mission=? AND purpose='door' ORDER BY started_at",(r["id"],)) if x["id"] not in ids]
    tracks=[coverage.track(e.db,i) for i in ids]
    if not any(sum(p is not None for p in t)>=3 for t in tracks): return None,None
    m=await e.refresh_map()
    return survey.visits(m,tracks,track_frame(e,ids)),m

async def rooms_check_locked(e,r,spec,by):
    v,_=await room_visits(e,r,spec)
    ctx=r["context"]
    for k in ("door_wait","door_run","door_open","door_done"): ctx.pop(k,None)
    if v is None:
        ctx["rooms_seen"]=None
        return "Сравнить трек с комнатами нельзя: трек не записан или координаты карты и трека не совпадают (НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА)."
    ctx["rooms_seen"]={k:v[k] for k in ("closed","names","doors","verified","mm_per_unit")}
    names=v["names"]; closed=[names[x] for x in v["closed"]]
    t=f"Робот побывал в комнатах: {len(v['visited'])} из {len(names)}; проездов между комнатами (двери, проёмы): {len(v['doors'])}."
    if closed: t+=" Не заезжал: "+", ".join(closed)+" — вероятно, закрыта дверь или проезд перегорожен."
    if not v["verified"]: t+=" Совпадение координат карты и трека на живом T30C не проверено."
    return t

def analyze_locked(e,r,spec):
    from . import survey
    ctx=r["context"]; seen=ctx.get("rooms_seen"); scan_id=ctx.get("scan_id")
    if not scan_id: return "Новой карты нет — разбирать нечего."
    row=mapstudio.get(e.db.db,scan_id); p=mapstudio.Plan.model_validate_json(row["data"])
    rooms=[(f.id,f.name,Polygon(f.points)) for f in p.features if f.kind=="room"]
    if not rooms: return "В карте робота нет комнат с геометрией — двери и препятствия отметить не на чем."
    if not seen: return f"Комнат в карте: {len(rooms)}. Трек с картой не сопоставлен, поэтому двери и препятствия не отмечены."
    mm=seen.get("mm_per_unit") or 1.0
    # Robot room ids → plan feature ids (capture derives them from the same room ids)
    by_name={n:(i,g) for i,n,g in rooms}
    plan_rooms=[(rid,name,by_name[name][1]) for rid,name in seen["names"].items() if name in by_name]
    feats=[f.model_dump() for f in p.features if f.category!="auto"]
    doors=[d for d in (survey.door_feature(plan_rooms,d,mm,i) for i,d in enumerate(seen.get("doors") or [])) if d]
    after=ctx.get("coverage_after") or {}
    obstacles=survey.obstacle_features(after.get("unreachable"),mm,plan_rooms)
    added=0
    for f in doors+obstacles:
        try: mapstudio.Feature.model_validate(f); feats.append(f); added+=1
        except ValueError: continue
    try:
        newp=mapstudio.Plan.model_validate({**p.model_dump(),"features":feats})
        mapstudio.save(e.db.db,scan_id,newp,revision=row["revision"],reason="mission-auto-layers")
        ctx["scan_revision"]=row["revision"]+1
    except (ValueError,HTTPException):
        return "Слои дверей и препятствий не сохранены: план не прошёл проверку."
    ctx["layout"]={"rooms":len(rooms),"doors":len(doors),"obstacles":len(obstacles),"closed":[seen["names"][x] for x in seen.get("closed",[])]}
    return f"В новой карте: комнат {len(rooms)}, дверей и проёмов {len(doors)}, препятствий {len(obstacles)}. Они сохранены отдельными слоями — поправить можно в Редакторе карты."

def report_text(r):
    ctx=r["context"]; parts=[]
    cov=ctx.get("coverage"); after=ctx.get("coverage_after")
    if cov: parts.append(f"Покрытие {cov['coverage_pct']}%"+(f" → {after['coverage_pct']}% после дочистки" if after else "")+".")
    gaps=len((cov or {}).get("gaps") or [])
    if gaps: parts.append(f"Пропусков найдено {gaps}, дочищено {min(ctx.get('gap_i',0),gaps)}.")
    lay=ctx.get("layout")
    if lay: parts.append(f"Карта: комнат {lay['rooms']}, дверей и проёмов {lay['doors']}, препятствий {lay['obstacles']}."+(" Не удалось заехать: "+", ".join(lay["closed"])+"." if lay["closed"] else ""))
    reg=ctx.get("registration")
    if reg and reg.get("new_rooms") is not None: parts.append(f"По сравнению со старой картой новых комнат: {reg['new_rooms']}.")
    done=sum(1 for st in r["stages"][:r["step"]] if st["kind"]=="command" and st.get("purpose")=="clean")
    if done: parts.append(f"Проходов уборки выполнено: {done}.")
    return " ".join(parts) or "Миссия выполнена."

async def doors_auto(e,r):
    """A room the robot never entered: ask to open the door, then send it there in survey mode."""
    ctx=r["context"]; s=e.state or {}; status=s.get("status"); now=time.time()
    spec=MissionSpec.model_validate(r["spec"])
    if "door_wait" not in ctx and "door_run" not in ctx:
        if ctx.get("door_done"): return await auto_step(e,r)
        v,m=await room_visits(e,r,spec)
        targets=[x for x in (v or {}).get("closed",[]) if any(y["id"]==x and y.get("cleanable") is not False for y in (m or {}).get("rooms",[]))]
        if not v or not targets or "rooms" not in {k for k,c in (e.caps or {}).items() if c in ("declared","verified","simulated")}:
            return await auto_step(e,r)
        names=", ".join("«"+v["names"][x]+"»" for x in targets)
        ctx["door_wait"]={"at":now,"rooms":targets,"revision":m.get("revision"),"names":names}
        e.db.event("alert",{"kind":"door","level":"warning","mission":r["id"],"text":f"Робот не заехал в {names}. Похоже, закрыта дверь. Откройте её — через 10 минут робот сам доснимет комнату (или нажмите «Дверь открыта» в Миссиях)."})
        return note(e,r,f"Откройте дверь в {names}: робот доснимет комнату сам через 10 минут. Можно сразу — кнопкой «Дверь открыта».",event=False)
    if "door_wait" in ctx:
        w=ctx["door_wait"]
        if not ctx.get("door_open") and now-w["at"]<DOOR_WAIT:
            left=max(1,round((DOOR_WAIT-(now-w["at"]))/60))
            return note(e,r,f"Откройте дверь в {w['names']}: робот поедет туда сам через {left} мин. Можно сразу — кнопкой «Дверь открыта».",event=False)
        if status not in ("idle","docked") or station_busy(s):
            return note(e,r,"Жду, пока робот и станция освободятся.",event=False)
        await e.coverage.finish(); e.coverage.fast(mission=r["id"],purpose="door")
        try:
            row=await e.run_locked(Command(action="rooms",args={"rooms":w["rooms"],"revision":w["revision"],**({"mode":1} if (e.caps or {}).get("mode") in ("declared","verified","simulated") else {})},key=f"ms-{r['id']}-{r['step']}-door"))
        except HTTPException as exc:
            ctx.pop("door_wait",None); ctx["door_done"]=True
            r["history"].append(dict(step=r["step"],at=stamp(),detail="Досъёмка закрытой комнаты не запущена: "+str(exc.detail)))
            return save_progress(e,r,ctx,r["history"],r["step"],r["status"])
        ctx.pop("door_wait",None); ctx.pop("door_open",None)
        if row["status"] not in ("acknowledged","verified"):
            ctx["door_done"]=True
            r["history"].append(dict(step=r["step"],at=stamp(),detail="Робот не принял досъёмку комнаты: "+outcome(row)))
            return save_progress(e,r,ctx,r["history"],r["step"],r["status"])
        ctx["door_run"]={"at":now,"seen":e.state.get("status") in RUNNING,"names":w["names"]}
        return note(e,r,f"Робот поехал доснимать {w['names']}…",event=False)
    run=ctx["door_run"]
    if status in RUNNING or e.ran_at>run["at"]: run["seen"]=True
    if not run.get("seen") and now-run["at"]>START_GRACE:
        ctx.pop("door_run",None); ctx["door_done"]=True
        r["history"].append(dict(step=r["step"],at=stamp(),detail="Робот не начал досъёмку комнаты за 3 минуты — пропускаю"))
        return save_progress(e,r,ctx,r["history"],r["step"],r["status"])
    if run.get("seen") and status in ("idle","docked"):
        ctx.pop("door_run",None); ctx["door_done"]=True
        return await auto_step(e,r)
    if now-run["at"]>RUN_LIMIT: return note(e,r,"Автопилот остановлен: досъёмка идёт дольше 4 часов.",off=True)
    return note(e,r,f"Робот доснимает {run['names']}…",event=False)

class Door(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["open","skip"]


# ---------------------------------------------------------------------------------------------
# v0.37 Autopilot: a mission runs on a real robot by itself, driven by what the robot reports.
# Every step it takes is one the person could have pressed; it never invents a capability:
#   command/sequence/capture/align/baseline – done by the server, same checks as a button press;
#   verify – passes only after the robot was seen working and then idle or docked without errors;
#   verify_dock – passes when the robot reports «docked»;
#   acknowledgement stages (whole-home confirmation, settings check) – accepted at launch;
#   manual and scope stages – the autopilot waits for the person and says so.
# It stops (and says why) on a robot error, a refused or uncertain command, a run that never
# starts, a timeout, or the person taking manual control. Waiting for charge is not an error.
# ---------------------------------------------------------------------------------------------
RUNNING=("cleaning","paused","returning","moving","servicing")
START_GRACE=180          # a dispatched run must show up as «cleaning» within 3 minutes
RUN_LIMIT=4*3600         # one pass longer than 4 hours is treated as stuck
CHARGE_LIMIT=6*3600      # waiting for the battery to reach the mission minimum
DOCK_LIMIT=15*60

BUSY_LIMIT=30*60         # robot busy with something else: wait at most 30 minutes
STALE_LIMIT=2*3600       # an armed mission that made no progress for 2 h never starts cleaning by surprise

class Autopilot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool = Field(strict=True)
    takeover: bool = False     # stop the autopilot of another mission and take over

def note(e,r,text,off=False,event=True,reason=None):
    ctx=r["context"]
    if ctx.get("auto_note")==text and not off: return r
    ctx["auto_note"]=text; ctx["auto_reason"]=reason
    if off: ctx["auto"]=False
    if event: e.db.event("mission",{"id":r["id"],"name":r["spec"]["name"],"autopilot":"stopped" if off else "waiting","detail":text})
    return save_progress(e,r,ctx,r["history"],r["step"],r["status"])

def latest_plan(e,floor):
    rows=e.db.db.execute("SELECT id,revision,data FROM map_plans ORDER BY updated_at DESC").fetchall()
    for id,rev,data in rows:
        try:
            if mapstudio.Plan.model_validate_json(data).floor==floor: return id,rev
        except ValueError: continue
    return None

def busy_wait(e,r,text="Жду, пока робот и станция освободятся."):
    ctx=r["context"]; now=time.time()
    since=ctx.setdefault("busy_since",now)
    if now-since>BUSY_LIMIT:
        return note(e,r,"Автопилот остановлен: робот или станция заняты больше 30 минут. Запустите миссию снова, когда робот освободится.",off=True)
    return note(e,r,text,event=False)

def stale(r):
    """A dispatch only follows recent progress: an old armed mission must not start cleaning by surprise."""
    ctx=r["context"]; last=max(ctx.get("armed_at") or 0,ctx.get("progress_at") or 0,ctx.get("charge_since") or 0)
    return time.time()-last>STALE_LIMIT

async def auto_step(e,r,**kw):
    r["context"].pop("busy_since",None)
    try:
        m=await step_locked(e,r["id"],Advance(step=r["step"],confirm=True,**kw),by="auto")
    except HTTPException as exc:
        return note(e,public(get(e,r["id"])),"Автопилот остановлен:",off=True,reason=str(exc.detail))
    if m["status"]=="blocked":
        return note(e,m,"Автопилот остановлен: команда не подтвердилась. Проверьте робота и журнал.",off=True)
    m["context"]["auto_note"]=""; m["context"]["auto_reason"]=None; m["context"]["progress_at"]=time.time()
    if m["status"]=="completed":
        e.db.event("mission",{"id":m["id"],"name":m["spec"]["name"],"autopilot":"completed"})
    return save_progress(e,m,m["context"],m["history"],m["step"],m["status"])

async def autopilot_locked(e):
    """Called from the engine cycle under the engine lock, right after a fresh state read."""
    rows=e.db.rows("SELECT * FROM missions WHERE status='ready' ORDER BY updated_at DESC LIMIT 20")
    for row in rows:
        r=public(row)
        if r["context"].get("auto"):
            if not r["context"].get("armed_at"):
                # Armed by a version before 0.39: such a mission could start cleaning when the robot
                # became free (e.g. right after «Обновить»). Disarm it and say so.
                note(e,r,"Автопилот выключен после обновления Vacuum: включите его снова, если миссия ещё нужна.",off=True); continue
            await auto_run(e,r); return

async def auto_run(e,r):
    """Several instant stages (save a snapshot, compare, dispatch) go in one tick; waiting ends it."""
    for _ in range(12):
        before=r["step"]
        r=await auto_one(e,r)
        if not r or r["status"]!="ready" or not r["context"].get("auto") or r["step"]==before: return r
    return r

async def auto_one(e,r):
    ctx=r["context"]; st=r["stages"][r["step"]]; kind=st["kind"]; now=time.time()
    s=e.state or {}; status=s.get("status")
    if e.drive.active():
        return note(e,r,"Автопилот остановлен: роботом управляют вручную с пульта.",off=True)
    if not e.online:
        since=ctx.setdefault("offline_since",now)
        if now-since>600: return note(e,r,"Автопилот остановлен: нет связи с роботом больше 10 минут.",off=True)
        return note(e,r,"Нет связи с роботом — жду восстановления.",event=False)
    ctx.pop("offline_since",None)
    if s.get("error") and status not in ("idle","docked"):
        return note(e,r,"Автопилот остановлен: робот сообщил об ошибке ("+str(s.get("error"))+").",off=True)
    if kind=="manual":
        # v0.39: a stage the connection cannot do is started by the person in ECOVACS HOME; the
        # next «verify» stage notices the run by itself. Nothing to press here.
        return await auto_step(e,r)
    if kind=="check":
        if s.get("error") and status not in ("idle","docked"):
            return note(e,r,"Автопилот остановлен: робот сообщил об ошибке ("+str(s.get("error"))+").",off=True)
        if status not in ("idle","docked") or station_busy(s): return busy_wait(e,r)
        return await auto_step(e,r)
    if kind=="scope":
        if r["spec"].get("rooms"): return await auto_step(e,r)
        return note(e,r,"Выберите комнаты ниже — дальше автопилот всё сделает сам.",event=False)
    if kind=="rooms_check":
        return await doors_auto(e,r)
    if kind in ("restore","analyze","report"):
        return await auto_step(e,r)
    if kind=="baseline":
        found=latest_plan(e,r["spec"]["floor"])
        return await auto_step(e,r,**({"plan_id":found[0],"plan_revision":found[1]} if found else {}))
    if kind in ("capture","align","sequence","tune","coverage"):
        return await auto_step(e,r)
    if kind=="gapfill":
        return await gapfill_auto(e,r)
    if kind=="sequence_verify":
        runs=e.db.rows("SELECT status FROM workflow_runs WHERE id=?",(ctx.get("workflow"),))
        if runs and runs[0]["status"]=="completed": return await auto_step(e,r)
        if runs and runs[0]["status"] in ("failed","cancelled"):
            return note(e,r,"Автопилот остановлен: программа уборки не завершилась ("+runs[0]["status"]+").",off=True)
        return note(e,r,"Идут проходы уборки…",event=False)
    if kind=="command":
        if st.get("action") in ("start","rooms"):
            if stale(r):
                return note(e,r,"Автопилот снят: миссия больше 2 часов не продвигалась, и запускать уборку без вас было бы неожиданно. Включите автопилот снова.",off=True)
            if status not in ("idle","docked") or station_busy(s):
                return busy_wait(e,r)
            need=r["spec"]["min_battery"]
            if (s.get("battery") or 0)<need:
                since=ctx.setdefault("charge_since",now)
                if now-since>CHARGE_LIMIT: return note(e,r,"Автопилот остановлен: заряд не дошёл до "+str(need)+"% за 6 часов.",off=True)
                return note(e,r,"Робот заряжается до "+str(need)+"% — продолжу сам.",event=False)
            ctx.pop("charge_since",None)
        return await auto_step(e,r)
    if kind=="verify":
        run=ctx.get("run")
        if not run:
            # Nothing was dispatched by Vacuum (the connection cannot start it): watch for the run.
            run=ctx["run"]={"at":now,"seen":status in RUNNING,"external":True}
            save_progress(e,r,ctx,r["history"],r["step"],r["status"])
        if (status in RUNNING or e.ran_at>run["at"]) and not run.get("seen"):
            run["seen"]=True; ctx["auto_note"]="Робот убирает…"
            return save_progress(e,r,ctx,r["history"],r["step"],r["status"])
        if now-run["at"]>RUN_LIMIT:
            return note(e,r,"Автопилот остановлен: проход идёт дольше 4 часов. Проверьте робота.",off=True)
        if e.coverage.stuck_reported and e.coverage.run and status=="cleaning":
            return note(e,r,"Похоже, робот застрял: 3 минуты не двигается с места. Проверьте его — автопилот продолжит, когда он поедет.",event=False)
        if not run.get("seen"):
            if run.get("external"):
                if now-run["at"]>CHARGE_LIMIT: return note(e,r,"Автопилот остановлен: уборка так и не началась за 6 часов.",off=True)
                return note(e,r,"Запустите уборку в приложении ECOVACS (это подключение не умеет её запускать) — автопилот увидит её сам.",event=False)
            if now-run["at"]>START_GRACE: return note(e,r,"Автопилот остановлен: робот не начал уборку за 3 минуты после команды.",off=True)
            return note(e,r,"Жду, когда робот начнёт уборку…",event=False)
        if status in ("idle","docked"):
            if s.get("completion") not in (None,"","workComplete"):
                return note(e,r,"Робот вернулся раньше времени ("+str(s.get("completion"))+"). Обычно он продолжает сам после зарядки — жду.",event=False)
            ctx.pop("run",None)
            return await auto_step(e,r)
        return note(e,r,"Робот убирает…" if status=="cleaning" else "Робот на паузе — жду продолжения." if status=="paused" else ((e.state.get("cleaning_job") or {}).get("text") or "Робот на станции")+"." if status=="servicing" else "Робот возвращается на станцию…",event=False)
    if kind=="verify_dock":
        if status=="docked": return await auto_step(e,r)
        since=ctx.setdefault("dock_since",now)
        if now-since>DOCK_LIMIT: return note(e,r,"Автопилот остановлен: робот не вернулся на станцию за 15 минут.",off=True)
        return note(e,r,"Жду возвращения на станцию…",event=False)

class Repeat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    takeover: bool = False

@router.post("/{id}/repeat")
async def repeat(id:str,body:Repeat,req:Request):
    """The same mission again (same rooms, passes and settings) as a new one, with the autopilot on."""
    e=req.app.state.engine
    src=public(get(e,id))
    if src["status"]!="completed" or src["spec"].get("gaps_from"): raise HTTPException(409,"Повторить можно только завершённую миссию")
    spec=MissionSpec(**src["spec"])
    if getattr(e,"here",None) and e.here.active(): raise HTTPException(409,"Идёт уборка с места — дождитесь её окончания или остановите её")
    if getattr(e,"trials",None) and e.trials.owns(): raise HTTPException(409,"Идёт полная проверка робота — остановите её или дождитесь окончания")
    if getattr(e,"explore",None) and e.explore.active(): raise HTTPException(409,"Идёт разведка территории — дождитесь её окончания или остановите её")
    if body.takeover is False:
        # Check before creating: a refused repeat must not leave an orphan mission behind.
        for other in e.db.rows("SELECT * FROM missions WHERE status='ready'"):
            o=public(other)
            if o["context"].get("auto"):
                raise HTTPException(409,{"code":"autopilot_busy","id":o["id"],"name":o["spec"]["name"],
                                         "message":"Автопилот сейчас ведёт миссию «"+o["spec"]["name"]+"». Остановить её и запустить эту?"})
    m=await create(spec,req)
    return await autopilot(m["id"],Autopilot(on=True,takeover=body.takeover),req)

@router.post("/{id}/autopilot")
async def autopilot(id:str,body:Autopilot,req:Request):
    e=req.app.state.engine
    async with e.lock:
        r=public(get(e,id))
        if body.on:
            if r["status"]!="ready": raise HTTPException(409,"Миссия изменилась или остановлена; обновите экран")
            if getattr(e,"here",None) and e.here.active(): raise HTTPException(409,"Идёт уборка с места — дождитесь её окончания или остановите её")
            if getattr(e,"trials",None) and e.trials.owns(): raise HTTPException(409,"Идёт полная проверка робота — остановите её или дождитесь окончания")
            if getattr(e,"explore",None) and e.explore.active(): raise HTTPException(409,"Идёт разведка территории — дождитесь её окончания или остановите её")
            for other in e.db.rows("SELECT * FROM missions WHERE status='ready' AND id<>?",(id,)):
                o=public(other)
                if not o["context"].get("auto"): continue
                if not body.takeover:
                    raise HTTPException(409,{"code":"autopilot_busy","id":o["id"],"name":o["spec"]["name"],
                                             "message":"Автопилот сейчас ведёт миссию «"+o["spec"]["name"]+"». Остановить её и запустить эту?"})
                # Take over: the other mission is cancelled; a run it started is stopped, not left half-way.
                running=o["context"].get("run") or o["context"].get("zone_run") or o["context"].get("door_run")
                o["context"]["auto"]=False; o["context"]["auto_note"]="Автопилот передан миссии «"+r["spec"]["name"]+"»."
                save_progress(e,o,o["context"],o["history"],o["step"],"cancelled")
                e.db.event("mission",{"id":o["id"],"name":o["spec"]["name"],"autopilot":"stopped","detail":"Передан другой миссии"})
                await e.refresh(force=True)
                if running and e.state.get("status") in ("cleaning","paused","moving") and (e.caps or {}).get("stop") in ("declared","verified","simulated"):
                    try: await e.run_locked(Command(action="stop",args={},key=f"takeover-{o['id']}-{id}"))
                    except HTTPException: pass
            await e.refresh(force=True)
        r["context"]["auto"]=body.on; r["context"]["auto_note"]="" if body.on else "Автопилот выключен. Этапы можно выполнять вручную."
        if body.on: r["context"]["armed_at"]=time.time()
        for k in ("charge_since","dock_since","offline_since","busy_since"): r["context"].pop(k,None)
        r=save_progress(e,r,r["context"],r["history"],r["step"],r["status"])
        e.db.event("mission",{"id":id,"name":r["spec"]["name"],"autopilot":"on" if body.on else "off"})
        if body.on:
            await auto_run(e,r)   # first steps at once: the person sees it move
        return public(get(e,id))

@router.post("/{id}/door")
async def door(id:str,body:Door,req:Request):
    """«Дверь открыта» — go now; «Пропустить» — continue without that room."""
    e=req.app.state.engine
    async with e.lock:
        r=public(get(e,id))
        if r["status"]!="ready" or r["stages"][r["step"]]["kind"]!="rooms_check" or "door_wait" not in r["context"]:
            raise HTTPException(409,"Миссия сейчас не ждёт открытия двери")
        if body.action=="open":
            r["context"]["door_open"]=True
            r=save_progress(e,r,r["context"],r["history"],r["step"],r["status"])
            if r["context"].get("auto"): await auto_run(e,r)
        else:
            r["context"].pop("door_wait",None); r["context"]["door_done"]=True
            r["history"].append(dict(step=r["step"],at=stamp(),detail="Досъёмку закрытой комнаты пропустили"))
            r=save_progress(e,r,r["context"],r["history"],r["step"],r["status"])
            if r["context"].get("auto"): await auto_run(e,r)
        return public(get(e,id))
