"""Vacuum extension SDK v1. Only Pydantic and the standard library, no device access."""
import argparse
import json
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIELDS = ("water_ml", "detergent_ml", "energy_wh")
LIMIT = 1000


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    water_ml: int | None = Field(None, ge=0, le=100000)
    detergent_ml: int | None = Field(None, ge=0, le=10000)
    energy_wh: int | None = Field(None, ge=0, le=100000)
    remaining_ml: int | None = Field(None, ge=0, le=100000)

    @model_validator(mode="after")
    def measured(self):
        if all(getattr(self, key) is None for key in FIELDS):
            raise ValueError("Укажите расход хотя бы одного ресурса")
        return self


class AnalysisSpec(BaseModel):
    """Declarative plugins can request a single aggregate, never a command."""
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: int = Field(ge=1, le=1)
    metric: Literal["water_ml","energy_wh","detergent_ml"]
    operation: Literal["min","max","mean","median","sum"]
    count: int = Field(ge=1,le=LIMIT)



class ExportRow(Reading):
    id: str | None = None
    at: str | None = None


class Export(BaseModel):
    model_config = ConfigDict(strict=True)
    schema_id: int = Field(alias="schema", ge=1, le=1)
    entries: list[ExportRow] = Field(max_length=LIMIT)


def aggregate(spec, rows):
    values = [r[spec.metric] for r in rows if r[spec.metric] is not None][:spec.count]
    fn = {"min":min, "max":max, "mean":lambda x:sum(x)/len(x), "median":median, "sum":sum}
    return {"value":round(fn[spec.operation](values),3) if values else None,
            "samples":len(values),"unit":"Вт·ч" if spec.metric=="energy_wh" else "мл"}


def evaluate(spec: AnalysisSpec, exported: dict) -> dict:
    """Run a declarative extension against an offline export, newest first."""
    rows = Export.model_validate(exported).entries
    return aggregate(spec, (r.model_dump() for r in rows))


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    schema_version: int = Field(ge=1, le=1)
    source: Literal["vacuum"]
    version: str = Field(max_length=40)
    at: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
    kind: Literal["command","station","schedule","automation","workflow","mopcare",
                  "connection","state","mission","watchdog","coverage","alert","test"]
    title: str = Field(max_length=200)
    data: dict[Literal["to","status","level","autopilot","result"],str]


def parse_event(payload: bytes) -> Event:
    """Validate a single MQTT message. The broker controls sender authentication."""
    if not isinstance(payload,bytes) or len(payload)>4096:
        raise ValueError("Нужно одно сообщение MQTT до 4096 байт")
    return Event.model_validate_json(payload)


def read_file(name, limit):
    with Path(name).open("rb") as f:
        data=f.read(limit+1)
    if len(data)>limit:
        raise ValueError("Файл слишком большой")
    return data


def main(argv=None):
    parser=argparse.ArgumentParser(description="Расширения Vacuum")
    sub=parser.add_subparsers(dest="action", required=True)
    build=sub.add_parser("build",help="Создать JSON для импорта")
    build.add_argument("metric",choices=FIELDS)
    build.add_argument("operation",choices=["min","max","mean","median","sum"])
    build.add_argument("count",type=int)
    preview=sub.add_parser("preview",help="Рассчитать по локальной выгрузке")
    preview.add_argument("plugin")
    preview.add_argument("export")
    sub.add_parser("event",help="Проверить сообщение MQTT").add_argument("payload")
    args=parser.parse_args(argv)
    try:
        if args.action=="build":
            plugin=AnalysisSpec(schema_version=1,metric=args.metric,operation=args.operation,count=args.count)
            print(plugin.model_dump_json())
        elif args.action=="preview":
            plugin=AnalysisSpec.model_validate_json(read_file(args.plugin,4096))
            result=evaluate(plugin,json.loads(read_file(args.export,1000000)))
            print(json.dumps(result))
        else:
            print(parse_event(read_file(args.payload,4096)).model_dump_json())
    except (OSError, ValueError, RecursionError):
        parser.error("Проверьте путь, размер файла, формат данных и число измерений (1–1000).")


if __name__=="__main__":
    main()
