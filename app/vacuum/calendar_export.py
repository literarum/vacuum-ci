"""Read-only iCalendar snapshots. The scheduler remains the source of truth."""
from datetime import datetime, timedelta, timezone
from uuid import uuid5, NAMESPACE_URL

from .automation import Rule, upcoming
from .quiet import inside


def escape(value):
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c=="\n" or c.isprintable())
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def fold(line):
    """Fold by UTF-8 octets, counting the leading space on continuation lines."""
    part = bytearray()
    for c in line:
        raw = c.encode()
        if len(part)+len(raw)>75:
            yield part.decode()
            part = bytearray(b" ")
        part.extend(raw)
    yield part.decode()


def render(rows, quiet, now):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Vacuum//Schedules//RU", "CALSCALE:GREGORIAN"]
    fmt = "%Y%m%dT%H%M%SZ"
    stamp = now.astimezone(timezone.utc).strftime(fmt)
    end = now+timedelta(days=28)
    for row in rows:
        if not row["enabled"]:
            continue
        rule = Rule(name=row["name"], at=row["at"], timezone=row["timezone"], weekdays=row["weekdays"])
        for item in upcoming(rule, now, row["last_day"], limit=32):
            moment = datetime.fromisoformat(item["utc"])
            if moment>end:
                break
            start = moment.strftime(fmt)
            uid = uuid5(NAMESPACE_URL, "vacuum:schedule:"+row["id"]+":"+start)
            info = f'Плановое время. Минимальный заряд {row["min_battery"]}%. Робот должен быть свободен.'
            if inside(quiet, moment):
                info += " Тихие часы. " + ("Возможен перенос." if quiet.defer else "Запуск будет пропущен.")
            lines.extend(["BEGIN:VEVENT", f"UID:{uid}@vacuum.local", "DTSTAMP:"+stamp, "DTSTART:"+start,
                          "SUMMARY:Vacuum · "+escape(rule.name), "DESCRIPTION:"+escape(info),
                          "STATUS:TENTATIVE", "TRANSP:TRANSPARENT", "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(part for line in lines for part in fold(line))+"\r\n"
