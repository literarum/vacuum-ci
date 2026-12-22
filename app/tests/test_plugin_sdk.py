"""Public SDK contracts, tested against actual API data."""
import json
import pytest
from pydantic import ValidationError

H={"X-Vacuum-Client":"1"}


def test_sdk_roundtrip(c):
    from vacuum.plugin_sdk import AnalysisSpec, evaluate
    for value in (4,9,10):
        assert c.post("/api/metering",headers=H,json={"energy_wh":value}).is_success
    export=c.get("/api/metering").json()
    for operation,want in (("mean",7.667),("min",4),("max",10),("sum",23),("median",9)):
        plugin=AnalysisSpec(schema_version=1,metric="energy_wh",operation=operation,count=3)
        result=c.post("/api/metering/evaluate",headers=H,json=json.loads(plugin.model_dump_json()))
        assert result.is_success
        assert result.json()==evaluate(plugin,export)=={"samples":3,"value":want,"unit":"Вт·ч"}
    for bad in ({**export,"schema":2},{"schema":1,"entries":[{"energy_wh":True}]}):
        with pytest.raises(ValueError):
            evaluate(plugin,bad)
    with pytest.raises(ValidationError):
        AnalysisSpec(schema_version=True,metric="energy_wh",operation="mean",count=1)


def test_event_sdk():
    from vacuum.plugin_sdk import parse_event
    from vacuum.notifications import message
    event=message("state",{"to":"cleaning","name":"Kitchen"})
    result=parse_event(json.dumps(event).encode())
    assert result.kind=="state" and result.data=={"to":"cleaning"}
    for bad in ({"schema_version":2},{"kind":"login"},{"source":"another"},{"data":{"token":"secret"}},{"command":"start"}):
        with pytest.raises(ValueError):
            parse_event(json.dumps({**event,**bad}).encode())
    with pytest.raises(ValueError):
        parse_event(b" "*8192)


def test_plugin_cli(tmp_path,capsys):
    from vacuum.plugin_sdk import main
    main(["build","water_ml","mean","3"])
    spec=capsys.readouterr().out
    assert json.loads(spec)=={"schema_version":1,"metric":"water_ml","operation":"mean","count":3}
    plugin=tmp_path/"test.json"
    plugin.write_text(spec,encoding="utf8")
    data=tmp_path/"export.json"
    data.write_text('{"schema":1,"entries":[{"water_ml":200},{"water_ml":100}]}',encoding="utf8")
    main(["preview",str(plugin),str(data)])
    assert json.loads(capsys.readouterr().out)["value"]==150
