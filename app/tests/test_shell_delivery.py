"""v0.32: the interface is compressed and revalidated; private API answers are neither."""
import gzip
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator

def client(tmp_path):
    return TestClient(create_app(Simulator(),str(tmp_path/"v.db"),token="",background=False))

def test_shell_is_gzipped_and_revalidated(tmp_path):
    c=client(tmp_path)
    for path in ("/","/static/style.css","/static/app.js"):
        r=c.get(path,headers={"Accept-Encoding":"gzip"})
        assert r.status_code==200 and r.headers["content-encoding"]=="gzip", path
        assert r.headers["cache-control"]=="no-cache", path
        assert r.headers["x-content-type-options"]=="nosniff"
    css=c.get("/static/style.css",headers={"Accept-Encoding":"gzip"})
    assert len(gzip.compress(css.content))<len(css.content)/3
    etag=c.get("/static/app.js").headers["etag"]
    assert c.get("/static/app.js",headers={"If-None-Match":etag}).status_code==304

def test_api_is_never_cached_or_compressed(tmp_path):
    c=client(tmp_path)
    r=c.get("/api/status",headers={"Accept-Encoding":"gzip"})
    assert r.headers["cache-control"]=="no-store" and "content-encoding" not in r.headers

def test_event_indexes_and_sync_mode(tmp_path):
    from vacuum.app import Store
    db=Store(str(tmp_path/"s.db")).db
    assert db.execute("PRAGMA synchronous").fetchone()[0]==1   # NORMAL
    assert "events_kind" in {r[1] for r in db.execute("PRAGMA index_list(events)")}
