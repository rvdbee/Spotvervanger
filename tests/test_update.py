"""Bijwerken vanuit de app (spotapp/update.py), hier met de Windows-zip. De pakketten voor Linux en macOS:
tests/test_package.py. De echte test met het startscript en de meegeleverde Python draait per platform in GitHub
Actions (tests/package_update.py)."""
import base64
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp import signing, update
from spotapp.app import create_app
from spotapp.db import DB, SCHEMA_VERSION
from spotapp.update import Layout, UpdateError, Updater, parse_version

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")


@pytest.fixture(autouse=True)
def as_windows(monkeypatch):
    """Deze tests gaan over de Windows-zip, op welke computer ze ook draaien."""
    monkeypatch.setattr(update, "PLATFORM", "windows-x64")


def test_versions_in_order():
    order = ["8.3", "9.0a1", "9.0b1", "9.0b2", "9.0rc1", "9.0", "9.0.1", "9.1", "9.10", "10.0"]
    parsed = [parse_version(v) for v in order]
    assert parsed == sorted(parsed) and len(set(parsed)) == len(order)
    assert parse_version("9") == parse_version("9.0") == parse_version("v9.0.0")
    assert [parse_version(v) for v in ("", "9.0-beta", "abc", "9.0b", None)] == [None] * 5
    assert update.is_beta("9.0b1") and update.is_beta("9.0rc2") and not update.is_beta("9.0")


DL = "https://github.com/rvdbee/Spotvervanger/releases/download"


def _release(tag, prerelease=False, draft=False, asset=True, digest=True, signed=True):
    ver = tag.lstrip("v")
    name, man = f"Spotvervanger-{ver}-windows.zip", f"Spotvervanger-{ver}-update.json"
    assets = [{"name": name, "size": 1234, "digest": "sha256:" + "ab" * 32 if digest else None,
               "browser_download_url": f"{DL}/{tag}/{name}"}] if asset else []
    if signed:
        assets.append({"name": man, "size": 900, "browser_download_url": f"{DL}/{tag}/{man}"})
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "published_at": "2026-12-04T15:00:00Z",
            "html_url": f"https://github.com/rvdbee/Spotvervanger/releases/tag/{tag}", "assets": assets}


def test_choose_newest_release():
    rels = [_release("v9.1", draft=True), _release("v9.0b2", prerelease=True), _release("v9.0b1", prerelease=True),
            _release("v8.3"), _release("v8.2"), _release("v9.2", asset=False), {"tag_name": "rommel"}, "x"]
    assert update.choose(rels, "8.3", beta=False) is None             # alleen bèta's zijn nieuwer
    best = update.choose(rels, "8.3", beta=True)
    assert best["version"] == "9.0b2" and best["beta"] and best["sha256"] == "ab" * 32 and best["size"] == 1234
    assert update.choose(rels, "9.0b2", beta=True) is None            # al de nieuwste
    assert update.choose(rels + [_release("v9.0")], "9.0b2", beta=False)["version"] == "9.0"
    assert update.choose(rels, "8.2", beta=False)["version"] == "8.3"
    assert update.choose([_release("v9.0", digest=False)], "8.3", beta=False)["sha256"] == ""
    assert update.choose(rels, "onbekend", beta=True) is None
    assert best["manifest"] == f"{DL}/v9.0b2/Spotvervanger-9.0b2-update.json"
    # Een versie zonder ondertekend manifest kan niet geïnstalleerd worden en wordt dus niet aangeboden
    assert update.choose(rels + [_release("v9.3", signed=False)], "8.3", beta=True)["version"] == "9.0b2"


def _zip(version: str, extra: dict | None = None) -> bytes:
    top, app = f"Spotvervanger-{version}/", f"Spotvervanger-{version}/app/{version}/"
    files = {app + "python/python.exe": b"MZ", app + "spotapp/__main__.py": b"print('hoi')\n",
             app + "VERSION": version.encode(), top + "start.bat": b"@echo off\r\n", top + "README.md": b"# Nieuw\n"}
    files.update(extra or {})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_extract_only_the_program_folder(tmp_path):
    zpath = tmp_path / "s.zip"
    zpath.write_bytes(_zip("9.0b1"))
    root = update.extract(zpath, "9.0b1", tmp_path / "app" / "9.0b1")
    assert (tmp_path / "app/9.0b1/spotapp/__main__.py").read_bytes() == b"print('hoi')\n"
    assert (tmp_path / "app/9.0b1/VERSION").read_text() == "9.0b1"
    assert root == {"README.md": b"# Nieuw\n"}  # start.bat niet: die blijft zoals hij is
    with pytest.raises(UpdateError):  # verkeerde versie in de zip
        update.extract(zpath, "9.0b2", tmp_path / "x")
    for bad in ("../../buiten.txt", "a/../../buiten.txt", "/abs.txt", "c:/windows.txt", "a\\..\\b.txt"):
        zpath.write_bytes(_zip("9.0b1", {f"Spotvervanger-9.0b1/app/9.0b1/{bad}": b"!"}))
        with pytest.raises(UpdateError, match="Ongeldig pad"):
            update.extract(zpath, "9.0b1", tmp_path / f"t{abs(hash(bad))}")
    assert not (tmp_path / "buiten.txt").exists() and not (tmp_path.parent / "buiten.txt").exists()


@pytest.fixture
def signer(monkeypatch):
    """Een eigen sleutel in plaats van die van Spotvervanger (de geheime helft daarvan staat alleen in GitHub)."""
    key = signing.generate_key(1024)
    monkeypatch.setattr(update, "UPDATE_KEYS", (base64.b64encode(key["n"].to_bytes(128, "big")).decode(),))
    return key


def test_real_update_key_is_in_the_app():
    assert len(update.UPDATE_KEYS) >= 1 and update.UPDATE_E == 65537
    for k in update.UPDATE_KEYS:
        assert int.from_bytes(base64.b64decode(k, validate=True), "big").bit_length() >= 3072


def test_signed_manifest(tmp_path, signer):
    zpath = tmp_path / "Spotvervanger-9.0b4-windows.zip"
    zpath.write_bytes(_zip("9.0b4"))
    raw = update.signed_manifest(signer, "9.0b4", zpath, commit="abc")
    m = update.check_manifest(raw, "9.0b4")
    assert (m["file"], m["size"], m["sha256"], m["commit"]) == (zpath.name, zpath.stat().st_size,
                                                                 hashlib.sha256(zpath.read_bytes()).hexdigest(), "abc")
    outer = json.loads(raw)
    # Iets veranderd aan het manifest (grootte, hash of versie): de handtekening klopt niet meer
    for old, new in ((f'"size":{m["size"]}', f'"size":{m["size"] + 1}'), (m["sha256"], "0" * 64),
                     ('"version":"9.0b4"', '"version":"9.0b9"')):
        bad = json.dumps({**outer, "manifest": outer["manifest"].replace(old, new)}).encode()
        with pytest.raises(UpdateError, match="klopt niet"):
            update.check_manifest(bad, "9.0b4")
    # Ondertekend met een andere sleutel
    with pytest.raises(UpdateError, match="klopt niet"):
        update.check_manifest(update.signed_manifest(signing.generate_key(1024), "9.0b4", zpath), "9.0b4")
    # Goed ondertekend, maar voor een andere versie of een ander bestand
    with pytest.raises(UpdateError, match="horen niet bij"):
        update.check_manifest(raw, "9.0b5")
    other = tmp_path / "Spotvervanger-9.0b4-linux.zip"
    other.write_bytes(b"x")
    with pytest.raises(UpdateError, match="horen niet bij"):
        update.check_manifest(update.signed_manifest(signer, "9.0b4", other), "9.0b4")
    for junk in (b"", b"rommel", b"[]", b"{}", b'{"manifest": 1, "signature": "AA=="}',
                 b'{"manifest": "x", "signature": "geen base64!"}', b"[" * 100000, b" " * (update.MAX_MANIFEST + 1)):
        with pytest.raises(UpdateError, match="onleesbaar"):
            update.check_manifest(junk, "9.0b4")


def _install(tmp_path, version="8.9"):
    """Een installatie zoals uit de zip: app/<versie>/python/python.exe en app/current.txt."""
    app = tmp_path / "Spotvervanger" / "app"
    (app / version / "python").mkdir(parents=True)
    (app / version / "python" / "python.exe").write_bytes(b"MZ")
    (app / "current.txt").write_text(version)
    (app.parent / "README.md").write_text("# Oud\n")
    return Layout(app, version)


def test_layout_detection(tmp_path):
    lay = _install(tmp_path)
    found = update.layout(lay.app / "8.9")
    assert found == lay and found.root == tmp_path / "Spotvervanger"
    assert update.layout(ROOT) is None  # broncode
    (lay.app / "current.txt").unlink()
    assert update.layout(lay.app / "8.9") is None


def test_install_switch_and_cleanup(tmp_path, monkeypatch):
    lay = _install(tmp_path)
    db = DB(tmp_path / "s.db")
    data = _zip("9.0b1")
    cand = {"version": "9.0b1", "download": "https://github.com/rvdbee/Spotvervanger/releases/download/v9.0b1/x.zip",
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "beta": True, "url": "", "published": ""}
    monkeypatch.setattr(update, "fetch_manifest", lambda c: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    monkeypatch.setattr(update, "download", lambda c, dest, progress: dest.write_bytes(data))
    tested = []
    monkeypatch.setattr(update, "selftest", lambda folder, v: tested.append((folder.name, v)))
    upd = Updater(db, lay, "8.9")
    restarts = []
    upd.restart = lambda: restarts.append(1)
    upd.latest = cand
    upd._install(cand)
    assert upd.error is None and upd.phase == "restart" and restarts == [1] and tested == [("9.0b1", "9.0b1")]
    assert (lay.app / "9.0b1/spotapp/__main__.py").exists() and not (lay.app / update.WORK).exists()
    assert [lay.read(n) for n in ("current.txt", "previous.txt", "pending.txt")] == ["9.0b1", "8.9", "9.0b1"]
    assert (lay.root / "README.md").read_text() == "# Nieuw\n"

    # De oude versie meldt (te laat) dat hij goed gestart is: dat mag niets meer opruimen
    update.started(lay)
    assert lay.read("pending.txt") == "9.0b1" and (lay.app / "9.0b1").exists()

    # De nieuwe versie start goed: niet meer 'pending', en alleen de huidige en vorige versie blijven
    new = Layout(lay.app, "9.0b1")
    (lay.app / "8.0" / "python").mkdir(parents=True)
    (lay.app / "8.0.weg").mkdir()
    (lay.app / "geen-versie").mkdir()
    update.started(new)
    assert not (lay.app / "pending.txt").exists()
    assert sorted(p.name for p in lay.app.iterdir() if p.is_dir()) == ["8.9", "9.0b1", "geen-versie"]

    # Terug naar de vorige versie (knop in de app)
    upd2 = Updater(db, new, "9.0b1")
    upd2.restart = lambda: restarts.append(2)
    assert upd2.info(local=True)["previous"] == "8.9" and upd2.info(local=False)["previous"] == ""
    with pytest.raises(UpdateError):
        upd2.rollback(local=False)
    upd2.rollback(local=True)
    assert restarts == [1, 2] and [lay.read(n) for n in ("current.txt", "previous.txt")] == ["8.9", "9.0b1"]
    assert Updater(db, lay, "8.9").previous() == ""  # 9.0b1 is nieuwer: dat is geen 'terug'


def test_failed_download_leaves_everything(tmp_path, monkeypatch):
    lay = _install(tmp_path)
    upd = Updater(DB(tmp_path / "s.db"), lay, "8.9")
    cand = {"version": "9.0b1", "download": "x", "size": 1, "sha256": "0" * 64, "beta": True, "url": "", "published": ""}

    def broken(c, dest, progress):
        dest.write_bytes(b"half")
        raise UpdateError(update.N_("De download is onvolledig"))
    monkeypatch.setattr(update, "fetch_manifest", lambda c: {"size": 1, "sha256": "0" * 64})
    monkeypatch.setattr(update, "download", broken)
    upd.latest = cand
    upd._install(cand)
    assert upd.phase == "" and "onvolledig" in upd.info(local=True)["error"]
    assert lay.read("current.txt") == "8.9" and sorted(p.name for p in lay.app.iterdir()) == ["8.9", "current.txt"]

    # Proefstart mislukt: de uitgepakte map gaat weer weg
    data = _zip("9.0b1")
    monkeypatch.setattr(update, "download", lambda c, dest, progress: dest.write_bytes(data))

    def bad_test(folder, version):
        raise UpdateError(update.N_("Proefstart van de nieuwe versie mislukt: {err}"), err="ImportError: x")
    monkeypatch.setattr(update, "selftest", bad_test)
    upd._install(cand)
    assert "ImportError" in upd.info(local=True)["error"] and lay.read("current.txt") == "8.9"
    assert sorted(p.name for p in lay.app.iterdir()) == ["8.9", "current.txt"]


def test_new_version_that_does_not_start_goes_back(tmp_path):
    lay = _install(tmp_path)
    (lay.app / "9.0b1" / "python").mkdir(parents=True)
    (lay.app / "9.0b1" / "python" / "python.exe").write_bytes(b"MZ")
    update.switch(lay, "9.0b1")
    new = Layout(lay.app, "9.0b1")
    assert update.revert(new, "RuntimeError: kapot")
    assert lay.read("current.txt") == "8.9" and not lay.read("pending.txt") and not lay.read("previous.txt")
    old = Updater(DB(tmp_path / "s.db"), lay, "8.9")  # de vorige versie start en meldt het
    assert old.info(local=True)["failed"] == {"version": "9.0b1", "error": "RuntimeError: kapot"}
    assert not (lay.app / "update-failed.txt").exists()
    assert not update.revert(lay, "nog eens")  # geen vorige versie meer: dan blijft het zo


class _Routes:
    def __init__(self, routes):
        self.routes = routes

    def __call__(self, request):
        body = self.routes.get(str(request.url))
        return httpx.Response(404) if body is None else httpx.Response(200, content=body)


def test_download_is_checked(tmp_path, monkeypatch):
    data = b"zipinhoud" * 1000
    url = "https://github.com/rvdbee/Spotvervanger/releases/download/v9.0/Spotvervanger-9.0-windows.zip"
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(_Routes({url: data}))))
    good = {"download": url, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    seen = []
    update.download(good, tmp_path / "a.zip", lambda done, total: seen.append(done))
    assert (tmp_path / "a.zip").read_bytes() == data and seen[-1] == len(data)
    for change, msg in (({"sha256": "0" * 64}, "klopt niet"), ({"sha256": ""}, "controlegetal"),
                        ({"size": len(data) + 1}, "onvolledig"), ({"size": len(data) - 1}, "groter"),
                        ({"download": "https://example.com/x.zip"}, "niet vertrouwd"),
                        ({"download": url.replace("rvdbee", "iemand")}, "niet vertrouwd")):
        with pytest.raises(UpdateError, match=msg):
            update.download({**good, **change}, tmp_path / "b.zip")


def test_install_checks_the_signature_first(tmp_path, monkeypatch, signer):
    """Het hele bijwerken met nagebootste downloads: zonder geldige handtekening wordt de zip niet eens
    gedownload, en wordt er niets uitgepakt of gestart."""
    lay = _install(tmp_path)
    zpath = tmp_path / "Spotvervanger-9.0b4-windows.zip"
    zpath.write_bytes(_zip("9.0b4"))
    zurl, murl = f"{DL}/v9.0b4/{zpath.name}", f"{DL}/v9.0b4/Spotvervanger-9.0b4-update.json"
    cand = {"version": "9.0b4", "download": zurl, "manifest": murl, "size": 1, "sha256": "", "beta": True,
            "url": "", "published": ""}
    routes, asked, tested = {zurl: zpath.read_bytes()}, [], []

    def serve(request):
        asked.append(str(request.url))
        return _Routes(routes)(request)
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(serve)))
    monkeypatch.setattr(update, "selftest", lambda folder, v: tested.append(v))
    upd = Updater(DB(tmp_path / "s.db"), lay, "8.9")
    upd.restart = lambda: None

    def attempt(manifest: bytes | None, zip_data: bytes | None = None) -> str:
        routes.pop(murl, None)
        if manifest is not None:
            routes[murl] = manifest
        routes[zurl] = zip_data or zpath.read_bytes()
        asked.clear()
        upd.error = None  # zoals install() doet
        upd._install(dict(cand))
        return upd.info(local=True)["error"]

    nothing = ["8.9", "current.txt"]
    for manifest, msg in ((update.signed_manifest(signing.generate_key(1024), "9.0b4", zpath), "klopt niet"),
                          (b"<html>niet gevonden</html>", "onleesbaar"),
                          (None, "kon niet worden opgehaald (HTTP 404)")):
        err = attempt(manifest)
        assert msg in err and zurl not in asked and tested == [], err
        assert sorted(p.name for p in lay.app.iterdir()) == nothing and lay.read("current.txt") == "8.9"
    # Goed manifest, maar een andere zip op GitHub: de SHA-256 uit het manifest houdt hem tegen
    good = update.signed_manifest(signer, "9.0b4", zpath)
    err = attempt(good, _zip("9.0b4", {"Spotvervanger-9.0b4/app/9.0b4/spotapp/kwaad.py": b"!"}))
    assert ("klopt niet" in err or "groter" in err or "onvolledig" in err) and tested == [], err
    assert sorted(p.name for p in lay.app.iterdir()) == nothing
    # Geen manifest bekend: niet ondertekend
    upd.error = None
    upd._install({**cand, "manifest": ""})
    assert "niet ondertekend" in upd.info(local=True)["error"] and tested == []
    # Alles klopt: downloaden, uitpakken, proefstart en omschakelen
    assert attempt(good) == "" and tested == ["9.0b4"] and asked == [murl, zurl]
    assert lay.read("current.txt") == "9.0b4" and (lay.app / "9.0b4/spotapp/__main__.py").exists()


def test_check_via_github(tmp_path, monkeypatch):
    rels = [_release("v9.0b1", prerelease=True), _release("v8.3")]
    api = f"https://api.github.com/repos/{update.REPO}/releases?per_page=30"
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(_Routes({api: json.dumps(rels).encode()}))))
    db = DB(tmp_path / "s.db")
    upd = Updater(db, None, "8.3")
    assert upd.check() is None and upd.info(local=True)["latest"] is None
    db.save_settings({"update_beta": True})
    assert upd.check()["version"] == "9.0b1"
    info = upd.info(local=True)
    assert info["latest"]["version"] == "9.0b1" and info["error"] == "" and info["checked"] > 0
    assert not info["can_install"] and "Windows-zip" in info["reason"]  # broncode: alleen een melding
    assert Updater(db, None, "9.0b1").beta() and not Updater(DB(tmp_path / "t.db"), None, "9.0").beta()
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(403))))
    upd.check()
    info = upd.info(local=True)
    assert "GitHub weigert" in info["error"] and info["latest"]["version"] == "9.0b1"  # vorige uitkomst blijft


def test_update_api(tmp_path, monkeypatch):
    lay = _install(tmp_path)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, layout=lay)
    upd = app.state.updater
    upd.version = "8.9"
    upd.latest = {"version": "9.0b1", "beta": True, "url": "https://github.com/x", "published": "", "size": 5,
                  "download": "", "sha256": ""}
    started = []
    monkeypatch.setattr(upd, "_install", lambda cand: started.append(cand["version"]))
    phone = TestClient(app)  # via het netwerk (telefoon, laptop)
    assert phone.get("/api/status").json()["update"] == {"version": "8.9", "available": "9.0b1", "phase": "", "progress": 0,
                                                         "notice": None}
    info = phone.get("/api/update").json()
    assert not info["can_install"] and "127.0.0.1" in info["reason"]
    assert phone.post("/api/update/install").status_code == 409 and started == []
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    assert pc.get("/api/update").json()["can_install"]
    assert pc.post("/api/update/install", headers={"Origin": "https://evil.example"}).status_code == 403
    assert pc.post("/api/update/install").status_code == 200 and started == ["9.0b1"]
    assert pc.post("/api/update/install").status_code == 409  # al bezig
    assert pc.post("/api/update/rollback").status_code == 409
    en = pc.get("/api/update", headers={"Accept-Language": "en"}).json()
    assert en["phase"] == "download"
    s = pc.get("/api/settings").json()
    assert s["update_check"] is True and s["update_beta"] is False
    assert en["updated_from"] == ""
    upd.updated_from = "8.8"  # net bijgewerkt (gezet door __main__ na de herstart)
    assert pc.get("/api/update").json()["updated_from"] == "8.8"


def test_selftest_of_this_version():
    r = subprocess.run([sys.executable, "-m", "spotapp", "--selftest"], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    version = (ROOT / "VERSION").read_text().strip()
    assert r.returncode == 0 and f"Spotvervanger {version} OK" in r.stdout, r.stdout + r.stderr


def test_database_backup_before_migration(tmp_path):
    path = tmp_path / "s.db"
    db = DB(path)
    db.save_settings({"nntp_user": "x"})
    db.conn().execute("INSERT INTO spots(id, messageid, title, stamp) VALUES (1, 'a@b', 'Iets', 1700000000)")
    db.conn().commit()
    db.conn().execute(f"PRAGMA user_version = {SCHEMA_VERSION - 1}")
    db.conn().close()
    DB(path)
    backup = tmp_path / "backup" / f"spots-schema{SCHEMA_VERSION - 1}.db"
    assert sorted(p.name for p in backup.parent.iterdir()) == [backup.name]
    c = sqlite3.connect(backup)
    assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION - 1
    assert c.execute("SELECT value FROM settings WHERE key = 'nntp_user'").fetchone()[0] == '"x"'
    c.close()


def test_database_of_a_newer_version_keeps_its_number(tmp_path):
    """Terug naar een oudere versie: die laat het (hogere) schemanummer staan, anders zou de nieuwere
    versie bij de volgende keer zijn migratie opnieuw doen."""
    path = tmp_path / "s.db"
    db = DB(path)
    db.conn().execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    db.conn().close()
    db = DB(path)
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION + 1
    assert not (tmp_path / "backup").exists()


def test_start_bat_restarts_on_code_75():
    raw = (ROOT / "start.bat").read_bytes()
    assert raw.decode("ascii") and b"\n" not in raw.replace(b"\r\n", b"")  # alleen CRLF en ASCII (cmd.exe)
    text = raw.decode()
    assert update.RESTART_CODE == 75 and "if errorlevel 75 if not errorlevel 76 goto opnieuw" in text
    assert "set /p SPOTAPP_V=<app\\current.txt" in text and ':opnieuw' in text


# ---------- pop-ups bij een belangrijke beveiligingsupdate of een grote nieuwe versie (sinds 9.1) ----------
def test_notice_fields_for_the_workflow():
    assert update.notice_fields({"security_below": "", "major": ""}, "9.1") == {}
    assert update.notice_fields({"security_below": "9.1", "major": " 9.1 "}, "9.2") == {"security_below": "9.1",
                                                                                          "major": "9.1"}
    assert update.notice_fields({}, "9.1b1") == {}
    for data, version in (([], "9.1"), ({"anders": "9.1"}, "9.1"), ({"security_below": "9.1b1"}, "9.1"),
                          ({"security_below": "v9.1"}, "9.1"), ({"major": "tien"}, "9.1"),
                          ({"security_below": "9.2"}, "9.1"), ({"major": "10.0"}, "9.1b1")):
        with pytest.raises(ValueError):
            update.notice_fields(data, version)
    # Het bestand in de repository moet altijd geldig zijn, anders faalt het uitbrengen
    data = json.loads((ROOT / update.NOTICE_FILE).read_text(encoding="utf-8"))
    update.notice_fields(data, (ROOT / "VERSION").read_text(encoding="utf-8").strip())


def test_notices_for_this_version():
    stable = {"version": "9.3"}
    m = {"security_below": "9.2", "major": "9.3"}
    out = update.notices_for(m, "9.1", stable)
    assert out["security"] == {"kind": "security", "version": "9.3", "target": "9.2",
                               "url": f"{update.RELEASES}/tag/v9.2"}
    assert out["major"]["target"] == "9.3" and out["major"]["kind"] == "major"
    assert update.notices_for(m, "9.2", stable) == {"major": out["major"]}   # beveiligingsupdate al binnen
    assert update.notices_for(m, "9.2b1", stable)["security"]["target"] == "9.2"  # bèta van vóór de oplossing
    assert update.notices_for(m, "9.3", stable) == {}
    assert update.notices_for({"security_below": "9.2b1", "major": 10}, "9.1", stable) == {}  # nooit bèta's of rommel
    assert update.notices_for({"security_below": "9.4"}, "9.1", stable) == {}  # niet nieuwer dan de versie zelf


def test_notices_only_from_stable_releases(tmp_path, monkeypatch, signer):
    """De pop-up komt uit het ondertekende manifest van de nieuwste stabiele versie; een bèta geeft er nooit een,
    ook niet met het bètakanaal aan. 'Later herinneren' wacht 24 uur, een grote versie zie je één keer."""
    def release(version, beta=False, **notice):
        z = tmp_path / f"Spotvervanger-{version}-windows.zip"
        z.write_bytes(_zip(version))
        routes[f"{DL}/v{version}/Spotvervanger-{version}-update.json"] = update.signed_manifest(signer, version, z,
                                                                                               **notice)
        return _release(f"v{version}", prerelease=beta)

    routes = {}
    rels = [release("9.4b1", beta=True, security_below="9.4b1", major="9.4b1"),
            release("9.3", security_below="9.2", major="9.3"), release("9.2")]
    api = f"https://api.github.com/repos/{update.REPO}/releases?per_page=30"
    routes[api] = json.dumps(rels).encode()
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(_Routes(routes))))
    db = DB(tmp_path / "n.db")
    db.save_settings({"update_beta": True})
    upd = Updater(db, None, "9.1")
    assert upd.check()["version"] == "9.4b1"          # de bèta wordt wel aangeboden (rechtsboven)...
    n = upd.brief()["notice"]
    assert n == {"kind": "security", "version": "9.3", "target": "9.2", "url": f"{update.RELEASES}/tag/v9.2"}
    upd.dismiss("security")                            # ...maar de pop-up komt van 9.3: later herinneren
    assert upd.brief()["notice"]["kind"] == "major"
    upd.dismiss("major")
    assert upd.brief()["notice"] is None
    db.runtime_set("notice_snooze", {"target": "9.2", "until": 1})  # 24 uur voorbij
    assert upd.brief()["notice"]["kind"] == "security"
    assert Updater(db, None, "9.3").brief()["notice"] is None
    up = Updater(db, None, "9.3")
    up.check()
    assert up.brief()["notice"] is None                # al bijgewerkt: geen pop-up
    # Alleen een nieuwere bèta: nooit een pop-up
    routes[api] = json.dumps(rels[:1]).encode()
    upd.check()
    assert upd.brief()["notice"] is None
    # Manifest van de stabiele versie niet te lezen: geen pop-up, de gewone melding blijft
    routes[api] = json.dumps(rels).encode()
    del routes[f"{DL}/v9.3/Spotvervanger-9.3-update.json"]
    assert upd.check()["version"] == "9.4b1" and upd.brief()["notice"] is None


def test_notice_api(tmp_path):
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False)
    upd, c = app.state.updater, TestClient(app)
    upd.notices = {"security": {"kind": "security", "version": "9.3", "target": "9.2", "url": "x"}}
    assert c.get("/api/status").json()["update"]["notice"]["target"] == "9.2"
    assert c.post("/api/update/notice", json={"kind": "iets"}).status_code == 400
    r = c.post("/api/update/notice", json={"kind": "security"})
    assert r.status_code == 200 and r.json()["notice"] is None
    assert app.state.db.runtime_get("notice_snooze")["target"] == "9.2"


def test_update_from_phone_only_when_logged_in(tmp_path, monkeypatch):
    """Sinds 9.6: bijwerken kan ook vanaf je telefoon of een andere pc, maar alleen na inloggen met een wachtwoord.
    Teruggaan naar de vorige versie blijft alleen op de pc zelf (anders zou je vanaf het netwerk een oudere versie
    met een bekend lek kunnen terugzetten)."""
    lay = _install(tmp_path)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, layout=lay)
    upd = app.state.updater
    upd.version = "9.5"
    upd.latest = {"version": "9.6b1", "beta": True, "url": "https://github.com/x", "published": "", "size": 5,
                  "download": "", "sha256": ""}
    started = []
    monkeypatch.setattr(upd, "_install", lambda cand: started.append(cand["version"]))
    monkeypatch.setattr(upd, "previous", lambda: "9.4")
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    phone = TestClient(app, base_url="http://192.168.1.10:8765", client=("192.168.1.20", 50000))
    # Netwerk open zonder wachtwoord: alleen op de pc zelf
    pc.post("/api/auth/settings", json={"ask_network": False, "confirm": True})
    assert phone.get("/api/status").status_code == 200  # de webinterface is open...
    info = phone.get("/api/update").json()
    assert not info["can_install"] and "ingelogd" in info["reason"] and info["previous"] == ""  # ...bijwerken niet
    assert phone.post("/api/update/install").status_code == 409 and started == []
    # Met een wachtwoord en ingelogd: installeren wel, terugzetten niet
    pc.post("/api/auth/settings", json={"password": "lange zin met woorden", "ask_network": True})
    assert phone.post("/api/login", json={"password": "lange zin met woorden"}).status_code == 200
    info = phone.get("/api/update").json()
    assert info["can_install"] and info["previous"] == ""
    assert phone.post("/api/update/rollback").status_code == 409
    assert phone.post("/api/update/install").status_code == 200 and started == ["9.6b1"]
    assert pc.get("/api/update").json()["previous"] == "9.4"  # op de pc zelf staat terugzetten er wel
