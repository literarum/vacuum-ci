"""Stable machine-readable codes for journal events (#40).

Event texts are Russian sentences written for people and may be reworded; integrations,
filters and support reports use these codes instead. A code is derived from the event kind
and its data, so old databases get codes too. The list is documented in docs/EVENT_CODES.md;
an unknown event gets "<kind>.other" rather than a guess."""
import json

PREFIXES={
    "schedule":(("Пропущено: тихие часы","skipped.quiet_hours"),("Отложено: тихие часы","deferred.quiet_hours"),
                ("После тихих часов","started.after_quiet_hours"),("Отложенный запуск отменён","deferred.expired"),
                ("Отложенный запуск пропущен","deferred.skipped"),("Отложенный запуск отклонён","deferred.rejected"),
                ("Пропущено: активно ручное управление","skipped.manual_control"),("Пропущено: выполняется программа","skipped.workflow"),
                ("Пропущено: есть незавершённая миссия","skipped.mission"),("Пропущено","skipped.robot_unavailable"),("Отклонено","rejected")),
    "automation":(("Пропущено: тихие часы","skipped.quiet_hours"),("Пропущено","skipped"),("Отклонено","rejected")),
    "login":(("Вход выполнен","ok"),("Неверный пароль","failed"),("Адрес заблокирован","locked"),("Выход","logout"),
             ("Пароль сброшен","password_reset"),("Завершены другие сеансы","sessions_ended"),("Сеанс завершён","session_ended")),
    "backup":(("Ежедневная копия создана","daily_created"),("Не удалось создать копию","failed"),("Восстановлено из копии","restored")),
    "settings":(("Тихие часы включены","quiet_hours.on"),("Тихие часы выключены","quiet_hours.off"),("Секреты хранятся","secret_store"),
                ("Запуск центра Vacuum","autostart")),
    "plan":(("Отложено","waiting"),("Пропущено","skipped"),("Запущено","started"),("Напоминание","reminder"),("Уборка поставлена","paused"),
            ("Робот отправлен","docked"),("Отклонено","rejected"),("Не выполнено","rejected")),
    "presence":(("Все ушли","away"),("Дома кто-то есть","home")),
    "hook":(("Адрес создан","created"),("Адрес удалён","deleted"),("Отправитель заблокирован","locked"),("Не выполнено","rejected"),("Робот не принял","rejected"),
            ("Неизвестно","uncertain"),("Кто дома","rejected"),("Запущено","started"),("Команда","sent"),("Робот отправлен","sent"),("Отмечено","presence")),
    "setup":(("Подключение сохранено","connection_saved"),),
}
STARTED=("ok","accepted","sent","confirmed","dispatched")

def code(kind,data):
    if isinstance(data,str):
        try: data=json.loads(data)
        except ValueError: data={}
    d=data if isinstance(data,dict) else {}
    if kind=="connection": return "connection."+(d.get("status") if d.get("status") in ("online","offline","diagnosed") else "other")
    if kind=="state": return "state.changed"
    if kind=="here": return "here."+(d.get("phase") if d.get("phase") in ("prepare","locate","scan","clean","finish","done","failed","cancelled") else "other")
    if kind=="remote": return "remote.path"
    if kind=="guard": return "guard."+(d.get("by") if d.get("by") in ("person","timeout","robot") else "asked")
    if kind=="tuning": return "tuning.follow"
    if kind=="firmware": return "firmware.answer"
    if kind=="explore": return "explore.progress"
    if kind=="chassis": return "chassis."+(d.get("kind") if d.get("kind") in ("care","due") else "other")
    if kind=="sensing": return "sensing."+(d.get("kind") if d.get("kind") in ("lidar","mops","carpets") else "other")
    if kind=="cleaning_job": return "cleaning_job.ended"
    if kind=="passport": return "passport.answer"
    if kind=="robotside": return "robotside.changed"
    if kind=="command":
        s=d.get("status")
        return "command."+(s if isinstance(s,str) and s.isidentifier() and len(s)<=20 else "other")
    result=d.get("result")
    if isinstance(result,str):
        for prefix,c in PREFIXES.get(kind,()):
            if result.startswith(prefix): return kind+"."+c
        if kind in ("schedule","automation") and result in STARTED: return kind+".started"
    return kind+".other"
