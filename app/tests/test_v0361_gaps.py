"""v0.36.1: TZ gaps closed in code — consumable forecast (ST-08) and notifications to other services (DEV-06)."""
import io, json, sqlite3
from pathlib import Path
from fastapi.testclient import TestClient
from vacuum import consumables as cs, webhook as wh
from vacuum.app import create_app
from vacuum.providers import Simulator

H = {"x-vacuum-client": "1"}
DAY = 86400


def db():
    d = sqlite3.connect(":memory:"); cs.init(d); return d


def test_forecast_needs_three_days_of_falling_readings():
    d = db(); t0 = 1_700_000_000
    cs.remember(d, [{"key": "filter", "percent": 80}], now=t0)
    cs.remember(d, [{"key": "filter", "percent": 78}], now=t0 + DAY)
    assert cs.forecast(d, "filter", 78, now=t0 + DAY) is None            # too little history: nothing invented
    cs.remember(d, [{"key": "filter", "percent": 76}], now=t0 + 2 * DAY)
    cs.remember(d, [{"key": "filter", "percent": 74}], now=t0 + 3 * DAY)
    f = cs.forecast(d, "filter", 74, now=t0 + 3 * DAY)
    assert f["estimate"] and f["per_day"] == 2.0 and f["days"] == 32 and f["basis_days"] == 3.0


def test_replacement_starts_a_new_curve_and_flat_readings_give_no_forecast():
    d = db(); t0 = 1_700_000_000
    for day, p in enumerate((30, 28, 26, 24)):
        cs.remember(d, [{"key": "main_brush", "percent": p}], now=t0 + day * DAY)
    cs.remember(d, [{"key": "main_brush", "percent": 100}], now=t0 + 4 * DAY)   # replaced
    assert d.execute("SELECT COUNT(*) FROM consumable_readings").fetchone()[0] == 1
    for day in range(5, 9):
        cs.remember(d, [{"key": "main_brush", "percent": 100}], now=t0 + day * DAY)
    assert cs.forecast(d, "main_brush", 100, now=t0 + 9 * DAY) is None


def test_readings_are_not_stored_more_than_hourly():
    d = db()
    for s in range(0, 600, 60):
        cs.remember(d, [{"key": "mop", "percent": 50}], now=1_700_000_000 + s)
    assert d.execute("SELECT COUNT(*) FROM consumable_readings").fetchone()[0] == 1


class Resp(io.BytesIO):
    status = 204
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


class Opener:
    def __init__(self, fail=False): self.sent, self.fail = [], fail
    def open(self, req, timeout=None):
        if self.fail: raise OSError("connection refused")
        self.sent.append((req.full_url, json.loads(req.data))); return Resp()


def test_webhook_sends_only_robot_events_and_never_sign_ins(monkeypatch):
    s = wh.Sender(Opener())
    monkeypatch.delenv(wh.KEY, raising=False)
    assert not s.forward("state", {"from": "idle", "to": "cleaning"})      # off until an address is saved
    monkeypatch.setenv(wh.KEY, "http://192.168.1.10:1880/vacuum")
    assert not s.forward("login", {"result": "ok"}) and not s.forward("settings", {})
    msg = s.message("state", {"to": "docked"})
    assert s.post("http://192.168.1.10:1880/vacuum", msg)["ok"]
    url, body = s.opener.sent[0]
    assert body["kind"] == "state" and body["title"] == "Состояние робота" and body["source"] == "vacuum"
    bad = wh.Sender(Opener(fail=True)).post("http://x.local/a", msg)
    assert not bad["ok"] and "refused" in bad["detail"]


def test_webhook_address_validation_and_api(tmp_path, monkeypatch):
    for ok in ("http://192.168.1.10:1880/vacuum", "https://ntfy.sh/my-vacuum"):
        assert wh.valid(ok)
    for no in ("ftp://x/a", "http://user:pw@host/", "javascript:alert(1)", "http://", "http://a b/"):
        assert not wh.valid(no), no
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    monkeypatch.delenv(wh.KEY, raising=False)
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        assert c.get("/api/webhook").json()["set"] is False
        assert c.post("/api/webhook", headers=H, json={"url": "ftp://x"}).status_code == 422
        assert c.post("/api/webhook/test", headers=H).status_code == 409
        s = c.post("/api/webhook", headers=H, json={"url": "http://192.168.1.10:1880/vacuum?key=secret"}).json()
        assert s["set"] and s["target"] == "http://192.168.1.10:1880/…" and "secret" not in json.dumps(s)
        assert "VACUUM_WEBHOOK_URL" in (tmp_path / ".env").read_text()
        assert c.post("/api/webhook", headers=H, json={"url": ""}).json()["set"] is False


def test_webhook_is_in_the_settings_and_the_secret_list():
    from vacuum.config import SECRET_KEYS
    html = Path(__file__).resolve().parents[1].joinpath("vacuum/static/index.html").read_text(encoding="utf-8")
    assert "VACUUM_WEBHOOK_URL" in SECRET_KEYS and 'id="webhook-url"' in html and "/static/webhook.js" in html
