"""In-place update from GitHub (v0.36.0): no more «delete the folder, download, start again»."""
import io, json, zipfile
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
import pytest
from fastapi.testclient import TestClient
from vacuum import self_update as su
from vacuum.app import create_app
from vacuum.providers import Simulator

H = {"x-vacuum-client": "1"}
PROGRAM = {"app/launch.py": "new launcher", "app/requirements.txt": "fastapi\n", "app/vacuum/main.py": "main",
           "app/vacuum/app.py": "app", "Запустить Vacuum.cmd": "cmd", "Запустить Vacuum.command": "sh",
           "README.md": "readme", "app/vacuum/static/new.js": "new"}


def zip_bytes(version="9.9.9", top="literarum-Vacuum-1a2b3c4", extra=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        files = dict(PROGRAM, **{"app/vacuum/__init__.py": f'__version__ = "{version}"\n',
                                 ".github/workflows/ci.yml": "ci", "AUDIT_NOTES.txt": "not installed"})
        files.update(extra or {})
        for name, text in files.items():
            z.writestr(top + "/" + name, text)
    return buf.getvalue()


class Response(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


class GitHub:
    """Answers like api.github.com for a private-or-public repository without releases."""
    def __init__(self, version="9.9.9", release=None, private=False, archive=None):
        self.version, self.release, self.private, self.seen = version, release, private, []
        self.archive = archive if archive is not None else zip_bytes(version)
    def open(self, req, timeout=None):
        url = req.full_url; self.seen.append((url, req.get_header("Authorization")))
        if self.private and not req.get_header("Authorization"):
            raise HTTPError(url, 404, "Not Found", {}, None)
        if url.endswith("/releases/latest"):
            if not self.release: raise HTTPError(url, 404, "Not Found", {}, None)
            return Response(json.dumps(self.release).encode())
        if "/contents/app/vacuum/__init__.py" in url:
            return Response(f'"""Vacuum."""\n__version__ = "{self.version}"\n'.encode())
        if url.endswith("/zipball/main") or url.endswith("/assets/1"):
            return Response(self.archive)
        raise HTTPError(url, 404, "Not Found", {}, None)


def test_only_program_files_are_managed():
    ok = ["README.md", "Запустить Vacuum.cmd", "app/launch.py", "app/vacuum/static/app.js", "app/docs/RELEASE_0.36.md"]
    no = ["app/.env", "app/vacuum-home_assistant.sqlite3", "app/.venv/x.py", "app/.vacuum-runtime/homeassistant/config/x",
          "app/recovered/a.sqlite3", "app/vacuum/__pycache__/a.pyc", ".github/workflows/ci.yml", "app/artifacts/x.png", "evil.py"]
    assert all(su.managed(PurePosixPath(p)) for p in ok)
    assert not any(su.managed(PurePosixPath(p)) for p in no)


def test_check_falls_back_to_the_branch_and_compares_versions():
    info = su.check(client=GitHub("0.40.1"), current="0.36.0")
    assert info["available"] and info["latest"] == "0.40.1" and info["source"] == "branch"
    assert not su.check(client=GitHub("0.36.0"), current="0.36.0")["available"]


def test_an_old_token_does_not_stand_in_the_way_of_the_public_repository(tmp_path):
    class Refusing(GitHub):
        def open(self, req, timeout=None):
            if req.get_header("Authorization"): raise HTTPError(req.full_url, 401, "Bad credentials", {}, None)
            return super().open(req, timeout=timeout)
    gh = Refusing(); info = su.check("github_pat_expired", client=gh, current="0.36.0"); assert info["available"]
    su.download(gh, info["_pick"], "github_pat_expired", tmp_path / "x.zip"); assert (tmp_path / "x.zip").stat().st_size
    assert su.REPO == "literarum/vacuum-ci"


def test_private_repository_needs_a_token_and_never_leaks_it_to_downloads(tmp_path):
    with pytest.raises(su.UpdateError, match="ключ доступа"):
        su.check(client=GitHub(private=True), current="0.36.0")
    gh = GitHub(private=True)
    assert su.check("ghp_x" * 5, client=gh, current="0.36.0")["available"]
    assert all(auth == "Bearer " + "ghp_x" * 5 for _, auth in gh.seen)
    redirect = su.Restricted()
    from urllib.request import Request
    req = Request("https://api.github.com/x", headers={"Authorization": "Bearer t"})
    new = redirect.redirect_request(req, None, 302, "Found", {}, "https://codeload.github.com/a.zip")
    assert new.get_header("Authorization") is None
    with pytest.raises(su.UpdateError):
        redirect.redirect_request(req, None, 302, "Found", {}, "https://evil.example/a.zip")


def test_release_is_preferred_and_its_sha256_is_checked(tmp_path):
    archive = zip_bytes("0.37.0", top="Vacuum")
    import hashlib
    rel = {"tag_name": "v0.37.0", "body": "Notes", "html_url": "https://github.com/literarum/vacuum-ci/releases/tag/v0.37.0",
           "assets": [{"name": "Vacuum-v0.37.0.zip", "url": "https://api.github.com/repos/literarum/vacuum-ci/releases/assets/1",
                       "size": len(archive), "digest": "sha256:" + hashlib.sha256(archive).hexdigest()}]}
    gh = GitHub("0.36.5", release=rel, archive=archive)
    info = su.check(client=gh, current="0.36.0")
    assert info["source"] == "release" and info["notes"] == "Notes"
    root = tmp_path / "Vacuum" / "app"; root.mkdir(parents=True)
    assert su.stage(root, info, client=gh)["version"] == "0.37.0"
    rel["assets"][0]["digest"] = "sha256:" + "0" * 64
    info = su.check(client=GitHub(release=rel, archive=archive), current="0.36.0")
    with pytest.raises(su.UpdateError, match="Контрольная сумма"):
        su.stage(root, info, client=GitHub(release=rel, archive=archive))


def test_unsafe_or_incomplete_archives_are_refused(tmp_path):
    root = tmp_path / "Vacuum" / "app"; root.mkdir(parents=True)
    for archive in (zip_bytes(extra={"app/vacuum/../../../evil.py": "x"}),):
        gh = GitHub(archive=archive)
        with pytest.raises(su.UpdateError):
            su.stage(root, su.check(client=gh, current="0.1.0"), client=gh)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z: z.writestr("x/app/launch.py", "only this")
    gh = GitHub(archive=buf.getvalue())
    with pytest.raises(su.UpdateError, match="неполный"):
        su.stage(root, su.check(client=gh, current="0.1.0"), client=gh)
    assert su.pending(root) is None and not (tmp_path / "evil.py").exists()


def installed(tmp_path):
    install = tmp_path / "Vacuum"; app = install / "app"
    files = {"README.md": "old", "Запустить Vacuum.cmd": "old", "Запустить Vacuum.command": "old",
             "app/launch.py": "old launcher", "app/requirements.txt": "old", "app/vacuum/__init__.py": '__version__ = "0.36.0"\n',
             "app/vacuum/main.py": "old", "app/vacuum/app.py": "old", "app/vacuum/static/light.js": "gone in new version",
             # the person's data: never touched
             "app/.env": "VACUUM_TOKEN=secret\n", "app/vacuum-home_assistant.sqlite3": "db",
             "app/.vacuum-runtime/homeassistant/config/.storage/core.config_entries": "ecovacs sign-in",
             "app/.venv/pyvenv.cfg": "venv", "app/recovered/old.sqlite3": "copy"}
    for name, text in files.items():
        p = install / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8")
    return install, app


def test_update_in_place_keeps_every_bit_of_the_persons_data(tmp_path):
    install, app = installed(tmp_path)
    gh = GitHub("0.37.0")
    ready = su.stage(app, su.check(client=gh, current="0.36.0"), client=gh)
    assert ready["version"] == "0.37.0" and su.pending(app)["version"] == "0.37.0"
    assert (app / "launch.py").read_text() == "old launcher"          # nothing changes before the restart
    steps = []
    result = su.apply_staged(app, lambda t, d="": steps.append(t))
    assert result["status"] == "installed" and steps == ["Устанавливаем обновление"]
    assert (app / "launch.py").read_text() == "new launcher" and (app / "vacuum/static/new.js").exists()
    assert not (app / "vacuum/static/light.js").exists() and not (install / "AUDIT_NOTES.txt").exists()
    assert not (install / ".github").exists()
    for name, text in {".env": "VACUUM_TOKEN=secret\n", "vacuum-home_assistant.sqlite3": "db", ".venv/pyvenv.cfg": "venv",
                       ".vacuum-runtime/homeassistant/config/.storage/core.config_entries": "ecovacs sign-in",
                       "recovered/old.sqlite3": "copy"}.items():
        assert (app / name).read_text() == text, name
    assert (app / ".vacuum-runtime/update/previous/app/launch.py").read_text() == "old launcher"
    assert su.pending(app) is None and su.last_result(app)["version"] == "0.37.0"
    assert su.apply_staged(app) is None                                # nothing waiting: nothing happens


def test_failed_install_puts_the_old_version_back(tmp_path, monkeypatch):
    install, app = installed(tmp_path)
    gh = GitHub("0.37.0")
    su.stage(app, su.check(client=gh, current="0.36.0"), client=gh)
    real, calls = su.os.replace, []
    def flaky(src, dst):
        calls.append(dst)
        if str(dst).endswith("main.py"): raise OSError("disk full")
        return real(src, dst)
    monkeypatch.setattr(su.os, "replace", flaky)
    result = su.apply_staged(app)
    monkeypatch.setattr(su.os, "replace", real)
    assert result["status"] == "failed" and "disk full" in result["error"]
    assert (app / "launch.py").read_text() == "old launcher" and (app / "vacuum/static/light.js").exists()
    assert not (app / "vacuum/static/new.js").exists()
    assert su.pending(app) is None                                     # no endless retry loop


def test_api_status_install_and_token(tmp_path, monkeypatch):
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    monkeypatch.delenv("VACUUM_GITHUB_TOKEN", raising=False)
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        s = c.get("/api/update").json()
        assert s["current"] and s["can_restart"] is False and s["token_set"] is False
        r = c.post("/api/update/install", headers=H)
        assert r.status_code == 409 and "launcher" in r.json()["detail"]
        assert c.post("/api/update/token", headers=H, json={"token": "short"}).status_code == 422
        assert c.post("/api/update/token", headers=H, json={"token": "github_pat_" + "a" * 30}).json()["token_set"]
        assert "VACUUM_GITHUB_TOKEN=\"github_pat_" in (tmp_path / ".env").read_text()
        assert c.get("/api/update").json()["token_set"] and "github_pat" not in c.get("/api/update").text
        assert c.post("/api/update/token", headers=H, json={"token": ""}).json()["token_set"] is False


def test_launcher_installs_before_the_server_starts():
    src = Path(__file__).resolve().parents[1].joinpath("launch.py").read_text(encoding="utf-8")
    worker = src[src.index("def worker("):src.index("def safe_console")]
    assert worker.index("install_update(progress.step)") < worker.index("bring_up(progress)")
    assert "--after-update" in src and '"Устанавливаем обновление": 1' in src


def test_first_run_page_uses_the_calm_design():
    import launch
    assert "#0e0f13" in launch.PAGE and "#f4f4f6" in launch.PAGE
    for old in ("--blobs", "--orb", "linear-gradient(135deg", "backdrop-filter"):
        assert old not in launch.PAGE, old


def test_rollback_brings_the_previous_version_back(tmp_path):
    install, app = installed(tmp_path)
    assert su.previous_version(app) is None
    with pytest.raises(su.UpdateError):
        su.stage_rollback(app)
    gh = GitHub("0.37.0")
    su.stage(app, su.check(client=gh, current="0.36.0"), client=gh)
    su.apply_staged(app)
    assert su.previous_version(app) == "0.36.0"
    assert su.stage_rollback(app, current="0.37.0")["version"] == "0.36.0"
    assert su.apply_staged(app)["status"] == "installed"
    assert (app / "launch.py").read_text() == "old launcher" and (app / "vacuum/static/light.js").exists()
    assert not (app / "vacuum/static/new.js").exists() and (app / ".env").read_text() == "VACUUM_TOKEN=secret\n"
    assert su.previous_version(app) == "0.37.0"                         # and forward again, if wanted

def test_background_failure_is_visible_and_uncached(c,monkeypatch):
    def offline(*args):
        raise su.UpdateError("GitHub недоступен")
    monkeypatch.setattr(su,"check",offline)
    reply=c.post("/api/update/check",headers=H,json={"background":True})
    assert reply.status_code==200
    assert reply.json()=={"status":"check_failed","message":"GitHub недоступен"}
    assert c.get("/api/update").json()["check"] is None
    for body in ({},{"background":True,"force":True}):
        assert c.post("/api/update/check",headers=H,json=body).status_code==502


def test_private_background_check_never_reports_current(c,monkeypatch):
    monkeypatch.delenv("VACUUM_GITHUB_TOKEN",raising=False)
    monkeypatch.setattr(su,"opener",lambda:GitHub(private=True))
    reply=c.post("/api/update/check",headers=H,json={"background":True})
    assert reply.status_code==200 and reply.json()["status"]=="access_required"
    assert "available" not in reply.json()
    assert c.get("/api/update").json()["check"] is None
    assert c.post("/api/update/check",headers=H,json={"force":True}).status_code==502
    monkeypatch.setenv("VACUUM_GITHUB_TOKEN","dummy-test-value")
    assert c.post("/api/update/check",headers=H,json={"force":True}).json()["latest"]=="9.9.9"
