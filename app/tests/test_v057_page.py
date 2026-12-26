"""v0.57: what the page says and what it is built of."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "vacuum/static").glob("*.js")}
HTML = (ROOT / "vacuum/static/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "vacuum/static/style.css").read_text(encoding="utf-8")


def test_every_english_answer_of_the_server_has_russian_words():
    known = set(re.findall(r'"([A-Z][^"\n]+)" *:', JS["i18n.js"])); missing = []
    for f in sorted((ROOT / "vacuum").glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call) or getattr(n.func, "id", getattr(n.func, "attr", "")) not in ("HTTPException", "ProviderError"): continue
            for a in [*n.args, *(k.value for k in n.keywords if k.arg == "detail")]:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search("[A-Za-z]{3}", a.value) and not re.search("[А-Яа-я]", a.value) and a.value not in known: missing.append(f"{f.name}:{n.lineno} {a.value}")
    assert not missing, missing


def test_every_kind_of_event_has_a_name():
    names = re.search(r"const events=\{(.*?)\};", JS["i18n.js"], re.S)[1]; have = set(re.findall(r'(\w+):"', names)) | {"command", "state", "connection", "station"}
    kinds = {k for f in (ROOT / "vacuum").glob("*.py") for k in re.findall(r"\.event\(\s*[\"'](\w+)[\"']", f.read_text(encoding="utf-8"))}
    assert len(kinds) > 8 and not kinds - have, kinds - have


def test_scripts_only_touch_elements_that_exist():
    ids = set(re.findall(r'id="([^"]+)"', HTML)); made = {x for s in JS.values() for t in re.findall(r'\.id *= *"([^"]+)"|id:"([^"]+)"', s) for x in t if x}
    gone = {(f, x) for f, s in JS.items() for t in re.findall(r'\$\("([\w-]+)"\)|setText\("([\w-]+)"', s) for x in t if x and x not in ids | made}
    assert not gone, gone


def test_the_full_check_is_wired_and_drying_blocks_nothing_on_the_page():
    assert '<a href="#trials">' in HTML and "/static/trials.js" in HTML and '"/static/trials.js"' in JS["sw.js"]
    assert 'function stationBusy(){return ![null,undefined,"idle"].includes(current.state?.station)&&!isDrying()}' in JS["app.js"]
    assert ".week-day>strong{grid-row:1/99}" not in CSS          # 98 empty rows made every day of the week 600 px high on a phone


def test_rooms_named_by_kind_are_in_russian_and_a_persons_name_stays():
    from vacuum.providers import room_names
    assert room_names([("1", "kitchen"), ("2", "Living room"), ("3", "Bedroom 2"), ("4", "Лаборатория"), ("5", "Maria's corner")]) == [
        ("1", "Кухня"), ("2", "Гостиная"), ("3", "Спальня 2"), ("4", "Лаборатория"), ("5", "Maria's corner")]


def test_nobody_else_takes_drying_for_a_busy_station():
    """station.active() also names a drying that Vacuum started; only these may ask it directly."""
    own = {"station.py", "app.py", "robotside.py", "setup.py", "mopcare.py", "trial_tests.py", "trials.py", "trialreport.py"}
    assert not [f.name for f in (ROOT / "vacuum").glob("*.py") if f.name not in own and "station.active()" in f.read_text(encoding="utf-8")]
