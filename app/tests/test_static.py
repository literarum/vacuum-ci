from html.parser import HTMLParser
from pathlib import Path
import re,json
STATIC=Path(__file__).resolve().parents[1]/"vacuum"/"static"
class Doc(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[];self.labels=[];self.nav=[];self.pages=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "id" in a:self.ids.append(a["id"])
        if tag=="label" and "for" in a:self.labels.append(a["for"])
        if tag=="a" and a.get("href","").startswith("#") and a.get("class")!="skip-link":self.nav.append(a["href"][1:])
        if tag=="section" and "page" in a.get("class","").split():self.pages.append(a["id"])
def test_html_contract():
    d=Doc();d.feed((STATIC/"index.html").read_text())
    assert len(d.ids)==len(set(d.ids))
    assert set(d.labels)<=set(d.ids)
    assert set(d.nav)==set(d.pages)
    js="\n".join(f.read_text() for f in STATIC.glob("*.js"))
    assert set(re.findall(r'\$\("([a-z0-9-]+)"\)',js))<=set(d.ids)
    assert ".innerHTML" not in js
def test_manifest():
    m=json.loads((STATIC/"manifest.json").read_text());assert m["start_url"]=="/"
