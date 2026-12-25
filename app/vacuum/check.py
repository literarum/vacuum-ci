"""Layered connection check (DEV-05): which link in the chain is broken, and what to do.

Server → adapter → service (ECOVACS cloud / Home Assistant) → robot → data freshness →
station → map. Each layer is probed independently with a time limit; a layer after a
failed one is reported as "not checked" rather than guessed. Read-only: no commands.
"""
import asyncio, time
import httpx
from fastapi import APIRouter, Request
from . import __version__
from .providers import ProviderError

router=APIRouter(prefix="/api/system")
LIMIT=15
STATION={"idle":"свободна","washing":"промывка мопов","drying":"сушка мопов","emptying":"опустошение","charging":"зарядка","busy":"занята"}
STATUS={"docked":"на станции","idle":"ожидает","cleaning":"уборка","paused":"пауза","returning":"возвращается на станцию","servicing":"на станции посреди уборки","charging":"заряжается","error":"ошибка","mapping":"построение карты"}
FAIL_ERRORS=(ProviderError,ValueError,TypeError,KeyError,AttributeError,httpx.HTTPError,asyncio.TimeoutError)

def layer(id,title,status,detail,advice=None,ms=None,reason=None):
    # reason: machine-readable cause the connection wizard uses to open the right step.
    return {"id":id,"title":title,"status":status,"detail":detail,"advice":advice,"ms":ms,"reason":reason}

def since(t): return round((time.monotonic()-t)*1000)

async def service(p):
    """Reach Home Assistant itself, separately from the robot."""
    if p.name=="home_assistant":
        try: r=await asyncio.wait_for(p.http.get("/api/"),LIMIT)
        except FAIL_ERRORS:
            return layer("service","Home Assistant","fail","Home Assistant не отвечает по указанному адресу.","Проверьте, что Home Assistant запущен и адрес доступен с этого компьютера (порт обычно 8123).",reason="unreachable")
        if r.status_code in (401,403):
            return layer("service","Home Assistant","fail","Home Assistant отклонил токен.","Создайте новый долгосрочный токен в профиле Home Assistant и укажите его в «Подключить робота».",reason="token_rejected")
        if r.status_code>=400:
            return layer("service","Home Assistant","fail",f"Home Assistant ответил ошибкой {r.status_code}.","Проверьте адрес: он должен вести на сам Home Assistant, без пути /lovelace.",reason="not_ha")
        return layer("service","Home Assistant","ok","Сервер отвечает, токен принят.")
    return None

async def run_check(e):
    p=e.p; out=[layer("server","Сервер Vacuum","ok",f"Работает, версия {__version__}.")]
    if p.name=="none":
        retired={"official":"Прежний способ — ключ ECOVACS Open API — больше не поддерживается.","simulator":"Демо-режим больше не поддерживается."}.get(getattr(p,"retired",None),"")
        out.append(layer("adapter","Подключение","fail",("Робот не подключён. "+retired).strip(),"Нажмите «Подключить робота» и войдите аккаунтом ECOVACS — мастер сделает остальное.",reason="retired" if retired else None))
        return out
    out.append(layer("adapter","Подключение",*(("warn","Тестовый симулятор для разработки: данные вымышлены.","Нажмите «Подключить робота».") if p.name=="simulator" else ("ok","Home Assistant."))))
    t=time.monotonic(); s=await service(p)
    if s:
        s["ms"]=since(t)
        out.append(s)
        if s["status"]=="fail": return out+[layer(x,t,"skip","Не проверялось: сначала исправьте предыдущий шаг.") for x,t in (("robot","Робот"),("station","Станция"),("map","Карта"))]
    t=time.monotonic()
    try: state=await asyncio.wait_for(p.read(),LIMIT)
    except FAIL_ERRORS: state=None
    read_ms=since(t)
    if not state or state.get("status") in ("unknown","unavailable",None):
        out.append(layer("robot","Робот","fail","Сервис доступен, но робот не отвечает.","Проверьте, что робот включён, стоит в зоне Wi‑Fi и виден в приложении производителя. Затем повторите проверку.",read_ms,reason="robot_offline"))
        return out+[layer(x,t,"skip","Не проверялось: робот не отвечает.") for x,t in (("station","Станция"),("map","Карта"))]
    battery=state.get("battery")
    out.append(layer("robot","Робот","ok","Отвечает. Состояние: "+STATUS.get(state.get("status"),str(state.get("status")))+(f", заряд {round(battery)}%." if isinstance(battery,(int,float)) else ", заряд неизвестен."),ms=read_ms))
    age=time.monotonic()-e.last_good if e.last_good else None
    if age is None or age>=120:
        out.append(layer("fresh","Обновление данных","warn","Фоновый опрос давно не получал данных." if age else "Фоновый опрос ещё не получал данных.","Обычно восстанавливается само за минуту. Если нет — перезапустите Vacuum."))
    else: out.append(layer("fresh","Обновление данных","ok",f"Последние данные {round(age)} с назад."+(" Поток событий Home Assistant подключён." if e.ha_stream_connected else "")))
    st=state.get("station")
    out.append(layer("station","Станция","ok" if st else "skip","Состояние станции: "+STATION.get(st,str(st))+"." if st else "Адаптер не сообщает состояние станции.",None if st else ("Для Home Assistant привяжите датчики станции в разделе «Док-станция»." if p.name=="home_assistant" else None)))
    t=time.monotonic()
    try:
        m=await asyncio.wait_for(p.map(),LIMIT); rooms=len(m.get("rooms") or [])
        if m.get("kind")=="none":
            out.append(layer("map","Карта","warn","Источник карты не выбран; уборка всего дома доступна.",
                             "Выберите сущность карты (image.…) в «Подключить робота»." if p.name=="home_assistant" else None,since(t),reason="no_map"))
            return out
        kind={"image":"изображение карты","vector":"план комнат","geometry":"геометрия","rooms":"только список комнат"}.get(m.get("kind"),"карта")
        out.append(layer("map","Карта","ok" if rooms or m.get("kind")=="image" else "warn",f"Получено: {kind}, комнат: {rooms}.",None if rooms or m.get("kind")=="image" else "Комнат нет: постройте карту в приложении производителя, затем обновите её здесь.",since(t)))
    except FAIL_ERRORS:
        out.append(layer("map","Карта","warn","Карту получить не удалось; уборка всего дома всё равно доступна.","Для Home Assistant выберите сущность карты в «Подключить робота».",since(t)))
    return out

CACHE_SECONDS=5

async def checked(e):
    """One check at a time per engine; a result younger than 5 s is reused (#21).
    Repeated clicks or several open tabs do not multiply calls to the cloud."""
    st=e.__dict__.setdefault("_check",{"task":None,"result":None,"at":float("-inf")})
    if st["task"] and not st["task"].done(): return {**await asyncio.shield(st["task"]),"shared":True}
    if st["result"] and time.monotonic()-st["at"]<CACHE_SECONDS: return {**st["result"],"cached":True}
    async def go():
        t=time.monotonic(); layers=await run_check(e)
        first=next((x for x in layers if x["status"]=="fail"),None) or next((x for x in layers if x["status"]=="warn"),None)
        r={"ok":not any(x["status"]=="fail" for x in layers),"layers":layers,"first_problem":first["id"] if first else None,
           "seconds":round(time.monotonic()-t,1),"at":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())}
        st["result"]=r; st["at"]=time.monotonic(); return r
    st["task"]=asyncio.ensure_future(go())
    return await asyncio.shield(st["task"])

@router.get("/check")
async def check(req:Request):
    return await checked(req.app.state.engine)
