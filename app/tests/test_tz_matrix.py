"""The TZ verification matrix must be complete and cite only tests that exist."""
import re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DOC=(ROOT/"docs/TZ_VERIFICATION.md").read_text()
IDS=[f"DEV-0{i}" for i in range(1,7)]+[f"CTL-0{i}" for i in range(1,7)]+[f"MAP-{i:02}" for i in range(1,12)]+\
    [f"MIS-0{i}" for i in range(1,10)]+[f"ST-0{i}" for i in range(1,9)]+[f"UX-0{i}" for i in range(1,8)]+\
    [f"SYS-0{i}" for i in range(1,6)]+[f"ENG-0{i}" for i in range(1,5)]

def rows():
    return {m.group(1):m.group(2) for m in re.finditer(r"^\| ((?:DEV|CTL|MAP|MIS|ST|UX|SYS|ENG)-\d\d) \| ([^|]+) \|",DOC,re.M)}

def test_all_56_requirements_have_a_row():
    assert len(IDS)==56
    r=rows()
    assert sorted(r)==sorted(IDS)

def test_every_cited_test_exists():
    defined=set()
    for f in (ROOT/"tests").glob("*.py"):
        defined|=set(re.findall(r"^(?:async )?def (test_\w+)",f.read_text(),re.M))
    cited=set(re.findall(r"`(test_\w+)`",DOC))
    assert cited and not cited-defined, sorted(cited-defined)

def test_summary_matches_rows():
    r=rows()
    works=sum(v.strip().startswith("Работает") for v in r.values())
    partial=sum(v.strip()=="Частично" for v in r.values())
    none=sum(v.strip()=="Нет" for v in r.values())
    assert works+partial+none==56
    assert f"| {works} |" in DOC and f"| {partial} |" in DOC and f"| {none} (" in DOC

def test_custom_controls_contract():
    css=(ROOT/"vacuum/static/style.css").read_text()
    html=(ROOT/"vacuum/static/index.html").read_text()
    # Every native control is restyled in the design system.
    for needle in ("input[type=checkbox],input[type=radio]{appearance:none","select{appearance:none",
                   "@supports (appearance:base-select)","::picker(select)","::checkmark",
                   "::-webkit-scrollbar-button:single-button:vertical:decrement","--sb-up:url(",
                   "@supports not selector(::-webkit-scrollbar)","::-webkit-slider-thumb","forced-colors:active"):
        assert needle in css, needle
    # scrollbar-color outside the Firefox fallback would disable the webkit arrows in Chromium 121+.
    outside=css.split("@supports not selector(::-webkit-scrollbar)")[0]
    assert "scrollbar-color" not in outside and "scrollbar-width" not in outside
    # v0.52: no app-specific theme picker (Apple HIG: Dark Mode); other segmented choices remain radio groups.
    assert 'role="radiogroup"' in html and 'name="theme-mode"' not in html
    assert "accent-color" not in css
