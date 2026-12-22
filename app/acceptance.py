"""Owner acceptance check on the real robot (#47): python acceptance.py [--move] [--json FILE]

Uses the connection saved in .env (the same one Vacuum uses). By default it only READS:
layered connection check, robot state, capabilities, map/rooms, consumables, and how long each
answer took. Nothing is sent to the robot. Stop Vacuum first, or run it while Vacuum is
running: reads are harmless either way.

--move adds ONE physical step after an explicit "yes": send the robot back to its station
(or, if it is already docked, start cleaning and stop it again after 20 s), then watch the
reported state for up to 90 s. Use it only when the robot is in sight and the floor is clear.

The printed report (and --json FILE) is what to attach to a hardware acceptance record.
It contains no keys or tokens; the robot name is shown as you configured it."""
import argparse, asyncio, json, os, sys, tempfile, time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from vacuum.config import load_config  # noqa: E402

def line(ok,title,detail=""):
    mark={True:"[ OK ]",False:"[FAIL]",None:"[ -- ]"}[ok]
    print(f"{mark} {title}"+(f": {detail}" if detail else ""),flush=True)

async def timed(coro):
    t=time.monotonic()
    try: return await asyncio.wait_for(coro,20),round((time.monotonic()-t)*1000),None
    except Exception as exc: return None,round((time.monotonic()-t)*1000),type(exc).__name__

async def watch(p,want,seconds=90):
    t=time.monotonic(); seen=[]
    while time.monotonic()-t<seconds:
        s,_,err=await timed(p.read())
        status=s.get("status") if s else "нет ответа"
        if not seen or seen[-1]!=status: seen.append(status); print(f"       {round(time.monotonic()-t)} с: {status}",flush=True)
        if status in want: return True,round(time.monotonic()-t),seen
        await asyncio.sleep(3)
    return False,seconds,seen

async def main(args):
    load_config(ROOT/".env",os.environ)
    from vacuum.providers import make_provider
    from vacuum.app import Engine, Store
    from vacuum.check import run_check
    try: p=make_provider()
    except RuntimeError as exc: print("Подключение не настроено:",exc); return 2
    if p.name in ("none","simulator"):
        print("Сейчас настроен "+("демо-режим" if p.name=="simulator" else "режим без робота")+". Подключите робота в Vacuum («Подключить робота»), затем повторите."); return 2
    report={"provider":p.name,"started":time.strftime("%Y-%m-%d %H:%M:%S"),"steps":[]}
    with tempfile.TemporaryDirectory() as tmp:
        e=Engine(p,Store(str(Path(tmp)/"acceptance.sqlite3"),p.name))
        print(f"Проверка подключения ({p.name}) — только чтение\n",flush=True)
        for x in await run_check(e):
            if x["id"]=="fresh": continue          # background polling does not run in this script
            ok={"ok":True,"fail":False}.get(x["status"])
            line(ok,x["title"],x["detail"]+(f" ({x['ms']} мс)" if x.get("ms") is not None else "")+(" — "+x["advice"] if x.get("advice") and ok is not True else ""))
            report["steps"].append(x)
        reads=[]
        for _ in range(3):
            _,ms,err=await timed(p.read()); reads.append(ms if not err else None)
        good=[r for r in reads if r is not None]
        line(bool(good),"Три чтения состояния подряд",", ".join(f"{r} мс" if r is not None else "ошибка" for r in reads))
        caps,_,err=await timed(p.capabilities())
        line(caps is not None,"Возможности адаптера",", ".join(sorted(caps)) if caps else str(err))
        report.update(reads_ms=reads,capabilities=sorted(caps or {}))
        if p.name=="home_assistant":
            try:
                from vacuum.consumables import from_states
                items=from_states(await p._call("GET","/api/states"),p.entity)
                line(bool(items) or None,"Ресурс расходников",", ".join(f"{i['name']} {i['percent']}%" if i["percent"] is not None else f"{i['name']} {i['remaining']} ч" for i in items) or "датчиков ресурса нет")
                report["consumables"]=items
            except Exception as exc: line(False,"Ресурс расходников",type(exc).__name__)
        if args.move:
            print("\nФизический шаг. Робот должен быть на виду, пол свободен.",flush=True)
            state,_,_=await timed(p.read()); status=(state or {}).get("status")
            plan="старт уборки и остановка через 20 с" if status in ("docked","charging","idle") else "возврат на станцию"
            if input(f"Сейчас робот: {status}. Выполнить «{plan}»? Введите yes: ").strip().lower()!="yes":
                print("Отменено, команды не отправлялись.")
            elif plan.startswith("старт"):
                r,ms,err=await timed(p.execute("start",{})); line(err is None,"Команда «старт» принята",f"{ms} мс" if not err else err)
                ok,sec,seen=await watch(p,("cleaning",),60); line(ok,"Робот начал уборку",f"через {sec} с ({' → '.join(seen)})")
                await asyncio.sleep(20)
                r,ms,err=await timed(p.execute("stop",{})); line(err is None,"Команда «стоп» принята",f"{ms} мс" if not err else err)
                ok2,sec2,seen2=await watch(p,("idle","paused","docked","returning"),60); line(ok2,"Робот остановился",f"через {sec2} с ({' → '.join(seen2)})")
                print("       Робот остался на месте: верните его на станцию в Vacuum или в приложении.")
                report["move"]={"plan":"start_stop","started":ok,"start_seconds":sec,"stopped":ok2,"stop_seconds":sec2}
            else:
                r,ms,err=await timed(p.execute("dock",{})); line(err is None,"Команда «на станцию» принята",f"{ms} мс" if not err else err)
                ok,sec,seen=await watch(p,("returning","docked","charging"),90); line(ok,"Робот поехал на станцию",f"через {sec} с ({' → '.join(seen)})")
                report["move"]={"plan":"dock","ok":ok,"seconds":sec}
        e.db.db.close()
    if hasattr(p,"close"): await p.close()
    failed=[s for s in report["steps"] if s["status"]=="fail"]
    print("\nИтог:","есть проблемы — см. [FAIL] выше" if failed else "подключение работает",flush=True)
    if args.json: Path(args.json).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8"); print("Отчёт сохранён:",args.json)
    return 1 if failed else 0

if __name__=="__main__":
    ap=argparse.ArgumentParser(description="Проверка Vacuum на настоящем роботе (по умолчанию только чтение)")
    ap.add_argument("--move",action="store_true",help="добавить один физический шаг после подтверждения")
    ap.add_argument("--json",metavar="FILE",help="сохранить отчёт в JSON")
    raise SystemExit(asyncio.run(main(ap.parse_args())))
