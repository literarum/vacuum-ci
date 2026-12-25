"""Offline recovery into a NEW SQLite file, never overwrite the active database."""
import os
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

def restore_copy(source, folder, provider):
    source=Path(source).resolve()
    folder=Path(folder).resolve()
    if not source.is_file() or source.stat().st_size>2*1024**3:
        raise ValueError("Выберите резервную копию Vacuum (SQLite, до 2 ГиБ)")
    folder.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix="vacuum-recovered-",suffix=".sqlite3",dir=folder)
    os.close(fd); result=Path(name)
    try:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(result)) as dst:
            src.execute("PRAGMA trusted_schema=OFF")
            if src.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                raise ValueError("Копия не прошла проверку целостности")
            objects=src.execute("SELECT type,name FROM sqlite_master WHERE type IN ('table','trigger','view')").fetchall()
            if any(t!="table" for t,n in objects):
                raise ValueError("Неожиданная структура базы данных")
            tables={n for t,n in objects}
            if not {"metadata","commands","events","telemetry","schedules","workflow_runs","map_plans"}<=tables:
                raise ValueError("Файл не является совместимой копией Vacuum")
            row=src.execute("SELECT value FROM metadata WHERE key='provider'").fetchone()
            if not row or row[0]!=provider:
                raise ValueError("Копия создана для другого способа подключения")
            src.backup(dst)
            dst.execute("PRAGMA trusted_schema=OFF")
            # Recovered historical automation must not start a physical robot unexpectedly.
            with dst:
                dst.execute("UPDATE schedules SET enabled=0")
                dst.execute("DELETE FROM metadata WHERE key IN ('quiet_deferred','recipe_restore','cleaning_job','plans_seen')")
                if "hooks" in tables: dst.execute("UPDATE hooks SET enabled=0")
                if "plans" in tables:
                    import json
                    for id,raw in dst.execute("SELECT id,data FROM plans").fetchall():
                        plan=json.loads(raw);plan["enabled"]=False
                        dst.execute("UPDATE plans SET data=? WHERE id=?",(json.dumps(plan,ensure_ascii=False),id))
                    if "plan_runs" in tables: dst.execute("UPDATE plan_runs SET status='skipped',result='Отменено: база восстановлена из копии' WHERE status='waiting'")
                if "local_rules" in tables:
                    import json
                    for id,raw in dst.execute("SELECT id,spec FROM local_rules").fetchall():
                        spec=json.loads(raw);spec["enabled"]=False
                        dst.execute("UPDATE local_rules SET spec=? WHERE id=?",(json.dumps(spec),id))
                dst.execute("UPDATE commands SET status='uncertain',detail='Recovered snapshot; check actual device' WHERE status='dispatching'")
                dst.execute("UPDATE workflow_runs SET status='interrupted',detail='Recovered snapshot; inspect robot' WHERE status IN ('queued','waiting')")
                if "missions" in tables:
                    dst.execute("UPDATE missions SET status='blocked' WHERE status='ready' AND step>0")
                dst.execute("INSERT OR REPLACE INTO metadata VALUES('auto_backup','0')")
            if dst.execute("PRAGMA quick_check").fetchone()[0]!="ok": raise ValueError("Восстановленная база не прошла проверку")
        return result
    except BaseException:
        result.unlink(missing_ok=True)
        raise
