"""Contracts for the onboarding wizard, checklist and coach-mark tours."""
import json, re, shutil, subprocess
from pathlib import Path
import pytest

STATIC=Path(__file__).resolve().parents[1]/"vacuum"/"static"
HTML=(STATIC/"index.html").read_text()
JS="\n".join(p.read_text() for p in STATIC.glob("*.js"))
ONB=(STATIC/"onboarding.js").read_text()

def tours():
    node=shutil.which("node")
    if not node: pytest.skip("node not installed")
    src=ONB[ONB.index("const tours={"):ONB.index("};",ONB.index("const tours={"))+2]
    out=subprocess.run([node,"-e",src.replace("const tours=","const NAV='#nav, .bottom-nav';const tours=",1)+";console.log(JSON.stringify(tours))"],capture_output=True,text=True,check=True).stdout
    return json.loads(out)

def selector_exists(sel):
    """At least one simple selector of a comma list must exist in markup or be built by JS."""
    for part in (p.strip() for p in sel.split(",")):
        last=part.split()[-1]
        attr=re.fullmatch(r"\[([\w-]+)=([\w-]+)\]",last)
        if attr:
            if f'{attr.group(1)}="{attr.group(2)}"' in HTML: return True
            continue
        m=re.match(r"([#.])([\w-]+)",last)
        if not m: continue
        kind,name=m.groups()
        if kind=="#" and (f'id="{name}"' in HTML): return True
        if kind=="." and (re.search(r'class="[^"]*\b'+re.escape(name)+r'\b',HTML) or f'"{name}"' in JS): return True
    return False

def test_every_tour_target_exists():
    data=tours()
    pages=set(re.findall(r'<section id="([a-z]+)" class="page"',HTML))
    assert {"interface","map","control","dock","missions","mapstudio","automation","schedule"}<=set(data)
    for name,steps in data.items():
        assert steps, name
        for step in steps:
            assert step["page"] in pages, (name,step["page"])
            assert selector_exists(step["target"]), (name,step["target"])
            assert len(step["title"])<=40 and 20<=len(step["body"])<=320, (name,step["title"])

def test_every_page_has_a_contextual_tour():
    data=tours()
    pages=set(re.findall(r'<section id="([a-z]+)" class="page"',HTML))
    assert pages-{"overview"}<=set(data), pages-set(data)

def test_wizard_is_short_and_keeps_an_honest_comparison():
    # v0.50 (Apple HIG Onboarding: fast, optional): three steps, the comparison folded in the first.
    steps=re.findall(r'data-ob-step="([a-z]+)"',HTML)
    assert steps==["welcome","safety","start"]
    assert "open.ecovacs" not in HTML and "Open API" not in HTML
    table=HTML[HTML.index('<table class="compare">'):HTML.index("</table>",HTML.index('<table class="compare">'))]
    # The comparison states where the official app is stronger, not only where Vacuum is.
    assert "Где сильнее ECOVACS HOME" in table and table.count("<tr>")>=7

def test_tour_card_is_an_accessible_non_modal_dialog():
    card=re.search(r'<div class="tour-card"[^>]*>',HTML).group(0)
    assert 'role="dialog"' in card and 'aria-modal="false"' in card and 'aria-labelledby="tour-title"' in card
    assert '"Escape"' in ONB and "tourFocus.focus" in ONB and "returnFocus.focus" in ONB

def test_onboarding_script_loads_last():
    scripts=re.findall(r'<script src="/static/([a-z0-9]+)\.js"',HTML)
    assert scripts[:2]==["icons","i18n"] and scripts[-1]=="onboarding"
