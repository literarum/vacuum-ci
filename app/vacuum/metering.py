"""Meter readings per completed cleaning. No device values are inferred."""
import json
from statistics import median
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, TypeAdapter, ValidationError

from .plugin_sdk import AnalysisSpec, FIELDS, LIMIT, Reading, aggregate

from .providers import stamp

router = APIRouter(prefix="/api/metering")
KEY = "metering.v1"


class StoredReading(Reading):
    id: str = Field(pattern="^[a-f0-9]{32}$")
    at: str = Field(max_length=64, pattern=r"^\d{4}-\d{2}-\d{2}T[0-9:.]+[+]00:00$")


journal = TypeAdapter(list[StoredReading])


def read(db):
    rows = db.rows("SELECT value FROM metadata WHERE key=?", (KEY,))
    if not rows:
        return []
    raw = rows[0]["value"]
    invalid = HTTPException(409, "Журнал расхода повреждён. Проверьте резервную копию.")
    if not isinstance(raw, str) or len(raw) > 1000000:
        raise invalid
    try:
        entries = journal.validate_json(raw)
    except ValidationError:
        raise invalid from None
    if len(entries) > LIMIT or len({row.id for row in entries}) != len(entries):
        raise invalid
    return [row.model_dump() for row in entries]


def report(entries):
    totals = {}
    for key in FIELDS:
        values = [row[key] for row in entries if row[key] is not None]
        totals[key] = sum(values) if values else None
    samples = [row["water_ml"] for row in entries if row["water_ml"]][:10]
    remaining = entries[0]["remaining_ml"] if entries else None
    cycles = None
    if remaining is not None and len(samples) >= 3:
        cycles = int(remaining // median(samples))
    return {"schema":1, "source":"manual", "entries":entries, "totals":totals,
            "cycles_left":cycles, "sample_count":len(samples)}


@router.get("")
async def measurements(req: Request):
    return report(read(req.app.state.engine.db))


def save(db, entries):
    db.write("INSERT OR REPLACE INTO metadata VALUES(?,?)", (KEY,json.dumps(entries)))
    return report(entries)


@router.post("")
async def add_measurement(req: Request, reading: Reading):
    db = req.app.state.engine.db
    # Single-process SQLite. No await between read and write.
    entries = read(db)
    if len(entries) >= LIMIT:
        raise HTTPException(409,"Журнал заполнен. Сохраните копию и удалите старые записи.")
    entries.insert(0,dict(id=uuid4().hex, at=stamp(), **reading.model_dump()))
    return save(db,entries)


@router.delete("/{key}")
async def remove_measurement(req: Request, key: str):
    db = req.app.state.engine.db
    entries = read(db)
    kept = [row for row in entries if row["id"] != key]
    if len(kept) == len(entries):
        raise HTTPException(404,"Запись не найдена")
    return save(db,kept)


@router.post("/evaluate")
async def evaluate(req: Request, spec: AnalysisSpec):
    rows = read(req.app.state.engine.db)
    return aggregate(spec, rows)
