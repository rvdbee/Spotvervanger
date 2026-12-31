"""Overzetten naar een ander apparaat (9.3b3, spotapp/transfer.py): database en spotteridentiteit exporteren en
importeren, de versleuteling, de controles bij importeren en het wisselen bij de volgende start.

Alles met nagemaakte gegevens: de demo-spots en sleutels die de test zelf maakt. Argon2id draait hier met weinig
geheugen (de echte instelling kost ruim een tiende seconde per keer)."""
import gc
import io
import json
import os
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import db as db_mod
from spotapp import signing, spotnet, transfer
from spotapp.app import create_app
from spotapp.auth import Auth
from spotapp.db import DEFAULT_SETTINGS, HIDE_WITHDRAWN, SCHEMA_VERSION
from spotapp.spotnet import Withdrawal
from spotapp.transfer import TransferError

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")  # de TestClient heet 'testserver'
PW = "lang genoeg wachtwoord"
DAY = 86400


@pytest.fixture(autouse=True)
def quick_kdf(monkeypatch):
    monkeypatch.setattr(transfer, "KDF", {"m": 8192, "t": 1, "p": 1})


def make_app(folder, demo=False, **kw):
    return create_app(db_path=str(folder / "spots.db"), data_dir=str(folder), start_scheduler=False, demo=demo, **kw)


def restart(app, folder):
    """Opnieuw starten zoals start.bat na een import: het oude proces is dan helemaal weg. Hier draait de oude app
    in hetzelfde proces door, dus eerst al zijn verbindingen met databases in deze map dicht: onder Windows kan
    een bestand dat nog open is niet worden verplaatst. Onder Linux kijkt de test ook na dat er echt niets meer
    open is (geen bestand en geen geheugenkoppeling, zoals Windows dat zou vasthouden)."""
    root = os.path.normcase(str(folder.resolve())) + os.sep
    for o in gc.get_objects():
        if not isinstance(o, sqlite3.Connection):
            continue
        try:
            files = [r[2] for r in o.execute("PRAGMA database_list")]
        except sqlite3.ProgrammingError:  # al dicht
            continue
        if any(f and os.path.normcase(str(Path(f).resolve())).startswith(root) for f in files):
            o.close()
    live = os.path.normcase(str((folder / "spots.db").resolve()))
    if os.path.isdir("/proc/self/fd"):
        held = []
        for fd in os.listdir("/proc/self/fd"):
            try:
                held.append(os.readlink(f"/proc/self/fd/{fd}"))
            except OSError:
                pass
        held += [line.split(None, 5)[-1].strip() for line in open("/proc/self/maps") if "/" in line]
        assert not [h for h in held if h.startswith(live)], "spots.db is nog open"
    new = make_app(folder)
    assert TestClient(new).get("/api/status").json()["imported"]["ok"] is True
    return new


def wait(app, timeout=60):
    end = time.time() + timeout
    while app.state.transfer.busy():
        assert time.time() < end, "taak blijft lopen"
        time.sleep(0.05)
    return TestClient(app).get("/api/transfer").json()


def export_zip(app, **body):
    c = TestClient(app)
    r = c.post("/api/transfer/export", json=body)
    assert r.status_code == 200, r.text
    st = wait(app)
    assert st["job"]["state"] == "done", st["job"]
    r = c.get("/api/transfer/export/file")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert st["export"]["name"] in r.headers["content-disposition"]
    return r.content


def upload(app, data: bytes):
    r = TestClient(app).post("/api/transfer/upload", content=data,
                             headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    return wait(app)


def rezip(data: bytes, db=None, manifest=None, identity=None, keep_hash=False) -> bytes:
    """Een export aanpassen zoals iemand met kwade bedoelingen zou doen: db(pad) wijzigt database.sqlite,
    manifest(dict) het manifest. De grootte en SHA-256 kloppen daarna weer, tenzij keep_hash."""
    import hashlib
    import tempfile
    src = zipfile.ZipFile(io.BytesIO(data))
    m = json.loads(src.read("manifest.json"))
    raw = src.read("database.sqlite")
    if db:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.sqlite"
            p.write_bytes(raw)
            c = sqlite3.connect(p)
            db(c)
            c.commit()
            c.close()
            raw = p.read_bytes()
    if not keep_hash:
        m.update(db_size=len(raw), db_sha256=hashlib.sha256(raw).hexdigest())
    if manifest:
        manifest(m)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("database.sqlite", raw)
        if identity is not None or "identity.json" in src.namelist():
            z.writestr("identity.json", identity if identity is not None else src.read("identity.json"))
        z.writestr("manifest.json", json.dumps(m))
    return out.getvalue()


@pytest.fixture
def source(tmp_path):
    """Apparaat A: demo-spots, een ingetrokken spot, een geblokkeerde afzender, een download, geheimen."""
    app = make_app(tmp_path / "a", demo=True)
    db, svc = app.state.db, app.state.svc
    db.save_settings({"nntp_host": "news.example.org", "nntp_port": 563, "nntp_ssl": True, "nntp_user": "gebruiker",
                      "nntp_pass": "geheim-usenet", "sab_apikey": "geheim-sab", "spot_name": "ProefSpotter",
                      "comment_name": "Proef", "pref_resolution": 1080})
    svc.comment_key()
    spot = dict(db.conn().execute("SELECT * FROM spots ORDER BY id LIMIT 1").fetchone())
    db.add_withdrawals([Withdrawal(target=spot["messageid"], messageid="", stamp=spot["stamp"], spotter="abc")])
    assert db.hide_withdrawn([spot["messageid"]]) == 1
    db.block_poster("SpamZender")
    db.mark_downloaded(dict(db.conn().execute("SELECT * FROM spots ORDER BY id DESC LIMIT 1").fetchone()), "nzo1")
    now = int(time.time())
    sid = spotnet.key_spotter(svc.current_key())
    db.add_own_spot("nieuw@spot.net", "Eigen spot", "ProefSpotter", 0, "a09", "film", 10, now - DAY, spotter=sid)
    db.add_own_spot("oud@spot.net", "Oude spot", "ProefSpotter", 0, "a09", "film", 10, now - 9 * DAY, spotter=sid)
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO sync_state(grp, last) VALUES (?, 12345)", (spotnet.SPOT_GROUP,))
    return app, spot


# ---------- versleuteling ----------

def test_seal_round_trip_and_wrong_password():
    box = transfer.seal(b"geheim" * 100, PW, {"format": "x"})
    assert b"geheim" not in json.dumps(box).encode()
    assert transfer.unseal(box, PW) == b"geheim" * 100
    with pytest.raises(TransferError, match="wachtwoord klopt niet"):
        transfer.unseal(box, PW + "!")
    # elke keer een nieuwe salt: twee keer hetzelfde versleutelen geeft iets anders
    assert transfer.seal(b"geheim", PW, {})["data"] != transfer.seal(b"geheim", PW, {})["data"]


def test_seal_detects_changes_in_data_and_head():
    box = transfer.seal(b"0123456789abcdef", PW, {"format": "x", "key_type": "rsa"})
    data = bytearray(transfer._unb64(box["data"], 100))
    data[3] ^= 1
    for bad in ({**box, "data": transfer._b64(bytes(data))}, {**box, "key_type": "ec"},
                {**box, "kdf": {**box["kdf"], "t": 2}}):
        with pytest.raises(TransferError, match="wachtwoord klopt niet"):
            transfer.unseal(bad, PW)


def test_unseal_refuses_absurd_settings_before_computing():
    box = transfer.seal(b"x", PW, {})
    for kdf in ({**box["kdf"], "m": 1 << 30}, {**box["kdf"], "t": 1000}, {**box["kdf"], "name": "scrypt"}):
        with pytest.raises(TransferError, match="beschadigd"):
            transfer.unseal({**box, "kdf": kdf}, PW)
    with pytest.raises(TransferError, match="nieuwere|kent"):
        transfer.unseal({**box, "cipher": "aes-gcm"}, PW)


def test_password_rules():
    with pytest.raises(TransferError, match="minstens"):
        transfer.check_password("kort")
    with pytest.raises(TransferError, match="te lang"):
        transfer.check_password("x" * 2000)


# ---------- spotteridentiteit ----------

def test_identity_file_checks_key_and_spotter_id():
    key = signing.generate_key()
    payload = transfer.identity_payload(key, {"spot_name": "Proef"}, [])
    ident = transfer.open_identity(transfer.seal_identity(payload, PW), PW)
    assert ident["key"] == key and ident["spotter_id"] == spotnet.key_spotter(key)
    assert ident["names"] == {"spot_name": "Proef"}
    # spotter-ID dat niet bij de sleutel hoort
    with pytest.raises(TransferError, match="spotter-ID"):
        transfer.open_identity(transfer.seal_identity({**payload, "spotter_id": "abcde"}, PW), PW)
    # onderdelen die niet bij elkaar horen
    other = signing.key_to_json(signing.generate_key())
    broken = {**payload, "key": {**payload["key"], "d": other["d"]}}
    with pytest.raises(TransferError, match="ongeldig"):
        transfer.open_identity(transfer.seal_identity(broken, PW), PW)
    broken = {**payload, "key": {**payload["key"], "p": other["p"]}}
    with pytest.raises(TransferError, match="ongeldig"):
        transfer.open_identity(transfer.seal_identity(broken, PW), PW)
    # hoort bij een andere database-export
    with pytest.raises(TransferError, match="hoort niet bij deze database"):
        transfer.open_identity(transfer.seal_identity(payload, PW, context="a" * 64), PW, context="b" * 64)
    # geen identiteit, of van een nieuwere versie
    with pytest.raises(TransferError, match="geen spotteridentiteit"):
        transfer.open_identity('{"format": "iets anders"}', PW)
    newer = json.loads(transfer.seal_identity(payload, PW))
    newer["version"] = 99
    with pytest.raises(TransferError, match="nieuwere versie"):
        transfer.open_identity(json.dumps(newer), PW)


def test_identity_export_and_import_between_devices(tmp_path, source):
    a, _ = source
    b = make_app(tmp_path / "b")
    ca, cb = TestClient(a), TestClient(b)
    # B heeft nog niets: exporteren kan niet
    r = cb.post("/api/transfer/identity/export", json={"password": PW})
    assert r.status_code == 409 and "nog geen spotteridentiteit" in r.json()["detail"]
    assert ca.post("/api/transfer/identity/export", json={"password": "kort"}).status_code == 400
    r = ca.post("/api/transfer/identity/export", json={"password": PW})
    assert r.status_code == 200
    out = r.json()
    sid = spotnet.key_spotter(a.state.svc.current_key())
    assert out["name"].startswith(f"Spotvervanger-identiteit-{sid}-") and out["name"].endswith(".json")
    head = json.loads(out["content"])
    assert head["format"] == "spotvervanger-identity" and "ProefSpotter" not in out["content"]
    assert str(a.state.svc.current_key()["d"]) not in out["content"]
    # fout wachtwoord: niets veranderd
    r = cb.post("/api/transfer/identity/import", json={"file": out["content"], "password": PW + "x"})
    assert r.status_code == 400 and b.state.svc.current_key() is None
    r = cb.post("/api/transfer/identity/import", json={"file": out["content"], "password": PW})
    assert r.status_code == 200, r.text
    assert r.json()["spotter_id"] == sid and r.json()["replaced"] == "" and r.json()["own_spots"] == 1
    assert b.state.svc.current_key() == a.state.svc.current_key()
    assert b.state.db.settings()["spot_name"] == "ProefSpotter"
    own = {o["messageid"]: o for o in b.state.svc.own_spots()}
    assert set(own) == {"nieuw@spot.net"}  # alleen de laatste 5 dagen
    assert own["nieuw@spot.net"]["can_withdraw"] and not own["nieuw@spot.net"]["other_key"]
    # nog een keer: dezelfde identiteit, geen vraag
    assert cb.post("/api/transfer/identity/import", json={"file": out["content"], "password": PW}).status_code == 200


def test_identity_import_asks_before_replacing_another(tmp_path, source):
    a, _ = source
    b = make_app(tmp_path / "b")
    old = b.state.svc.comment_key()
    old_id = spotnet.key_spotter(old)
    b.state.db.add_own_spot("b@spot.net", "Spot van B", "B", 0, "a09", "film", 1, int(time.time()) - DAY)
    content = TestClient(a).post("/api/transfer/identity/export", json={"password": PW}).json()["content"]
    cb = TestClient(b)
    r = cb.post("/api/transfer/identity/import", json={"file": content, "password": PW})
    new_id = spotnet.key_spotter(a.state.svc.current_key())
    assert r.status_code == 409 and r.json()["confirm"] is True
    assert r.json()["current"] == old_id and r.json()["new"] == new_id
    assert b.state.svc.current_key() == old
    r = cb.post("/api/transfer/identity/import", json={"file": content, "password": PW, "replace": True})
    assert r.status_code == 200 and r.json()["replaced"] == old_id
    own = {o["messageid"]: o for o in b.state.svc.own_spots()}
    # de spot van B is met de oude sleutel geplaatst: niet meer in te trekken op dit apparaat
    assert own["b@spot.net"]["spotter"] == old_id and own["b@spot.net"]["other_key"]
    assert not own["b@spot.net"]["can_withdraw"] and own["nieuw@spot.net"]["can_withdraw"]
    with pytest.raises(ValueError, match="andere spotteridentiteit"):
        b.state.svc.withdraw_spot("b@spot.net")


# ---------- database ----------

def test_database_export_contains_no_secrets(source):
    a, _ = source
    data = export_zip(a, history=True)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {"database.sqlite", "manifest.json"}  # zonder wachtwoord geen identiteit
    m = json.loads(z.read("manifest.json"))
    assert m["format"] == "spotvervanger-database" and m["schema"] == SCHEMA_VERSION and m["identity"] is False
    assert m["counts"]["spots"] == a.state.db.count() + 1  # plus de ingetrokken spot
    assert m["server"] == {"host": "news.example.org", "port": 563, "ssl": True}
    raw = z.read("database.sqlite")
    for secret in (b"geheim-usenet", b"geheim-sab", b"gebruiker", b"ProefSpotter", b"comment_key"):
        assert secret not in raw and secret not in z.read("manifest.json")
    c = sqlite3.connect(":memory:")
    c.deserialize(raw)
    keys = {r[0] for r in c.execute("SELECT key FROM settings")}
    assert "pref_resolution" in keys and not keys & transfer.DEVICE_SETTINGS
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    assert "own_spots" not in tables and "spots_fts" not in tables  # eigen spots alleen met de identiteit
    assert c.execute("SELECT COUNT(*) FROM downloads").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM spots WHERE hidden & 4").fetchone()[0] == 1
    # zonder downloadgeschiedenis
    z = zipfile.ZipFile(io.BytesIO(export_zip(a, history=False)))
    assert "downloads" not in json.loads(z.read("manifest.json"))["counts"]


def test_database_import_round_trip(tmp_path, source):
    a, spot = source
    data = export_zip(a, history=True)
    folder = tmp_path / "b"
    b = make_app(folder)
    b.state.db.save_settings({"nntp_host": "news.example.org", "nntp_user": "ander", "nntp_pass": "pw-b",
                              "sab_apikey": "sab-b", "spot_name": "SpotterB"})
    key_b = b.state.svc.comment_key()
    b.state.db.add_own_spot("b@spot.net", "Spot van B", "SpotterB", 0, "a09", "film", 1, int(time.time()) - DAY)
    st = upload(b, data)
    assert st["job"]["state"] == "done", st["job"]
    chk = st["checked"]
    assert chk["counts"]["spots"] == a.state.db.count() + 1 and chk["same_server"] and chk["configured"]
    assert chk["identity"] is False and chk["history"] is True
    r = TestClient(b).post("/api/transfer/import", json={"backup": True})
    assert r.status_code == 200
    st = wait(b)
    assert st["job"]["state"] == "done", st["job"]
    assert st["pending"]["spots"] == a.state.db.count() + 1 and st["can_restart"] is False
    assert b.state.db.count() == 0  # nog niets gewisseld: dat gebeurt bij de volgende start
    # opnieuw starten
    b2 = restart(b, folder)
    status = TestClient(b2).get("/api/status").json()
    assert status["imported"]["ok"] is True and status["imported"]["spots"] == st["pending"]["spots"]
    db = b2.state.db
    assert db.count() == a.state.db.count()
    row = db.conn().execute("SELECT hidden FROM spots WHERE messageid = ?", (spot["messageid"],)).fetchone()
    assert row and row[0] & HIDE_WITHDRAWN  # ingetrokken: nog verborgen, niet gewist
    assert db.conn().execute("SELECT COUNT(*) FROM withdrawn").fetchone()[0] == 1
    assert [x["name"] for x in db.blocked_list()] == ["SpamZender"]
    assert len(db.history()) == 1
    s = db.settings()
    assert (s["nntp_user"], s["nntp_pass"], s["sab_apikey"]) == ("ander", "pw-b", "sab-b")  # van dit apparaat
    assert s["spot_name"] == "SpotterB" and s["pref_resolution"] == 1080
    assert b2.state.svc.current_key() == key_b  # de identiteit van B blijft
    assert [o["messageid"] for o in b2.state.svc.own_spots()] == ["b@spot.net"]
    assert db.conn().execute("SELECT last FROM sync_state WHERE grp = ?", (spotnet.SPOT_GROUP,)).fetchone()[0] == 12345
    backups = list((folder / "backup").glob("spots-voor-import-*.db"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT COUNT(*) FROM own_spots").fetchone()[0] == 1 and old.execute(
        "SELECT COUNT(*) FROM spots").fetchone()[0] == 0
    old.close()
    assert not (folder / "transfer" / "pending.json").exists()


def test_import_on_new_device_takes_server_but_no_login(tmp_path, source):
    a, _ = source
    data = export_zip(a, history=False)
    folder = tmp_path / "b"
    b = make_app(folder)
    st = upload(b, data)
    assert st["checked"]["configured"] is False and st["checked"]["same_server"] is True
    assert (st["checked"]["server"], st["checked"]["port"], st["checked"]["ssl"]) == ("news.example.org", 563, True)
    TestClient(b).post("/api/transfer/import", json={"backup": False, "server": True})  # aangevinkt (sinds 9.6.4)
    wait(b)
    b2 = restart(b, folder)
    s = b2.state.db.settings()
    assert (s["nntp_host"], s["nntp_port"], s["nntp_ssl"]) == ("news.example.org", 563, True)
    assert s["nntp_user"] == "" and s["nntp_pass"] == ""
    assert b2.state.db.get_last(spotnet.SPOT_GROUP) == 12345  # het ophalen sluit aan op de geïmporteerde spots
    assert b2.state.db.history() == [] and not (folder / "backup").exists()


def test_import_on_new_device_keeps_its_own_server_unless_asked(tmp_path, source):
    """Sinds 9.6.4: het adres van de Usenet-server komt uit het bestand, dus het wordt alleen ingesteld als je dat
    bij het importeren aanvinkt. Zonder vinkje blijft de server van dit apparaat, en de stand van het ophalen (die
    hoort bij de server uit het bestand) komt dan ook niet mee."""
    a, _ = source
    folder = tmp_path / "b"
    b = make_app(folder)
    upload(b, export_zip(a, history=False))
    TestClient(b).post("/api/transfer/import", json={"backup": False})
    wait(b)
    b2 = restart(b, folder)
    s = b2.state.db.settings()
    assert s["nntp_host"] == DEFAULT_SETTINGS["nntp_host"] and s["nntp_user"] == ""
    assert b2.state.db.conn().execute("SELECT COUNT(*) FROM sync_state").fetchone()[0] == 0
    total = a.state.db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0]
    assert b2.state.db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == total


def test_import_keeps_the_app_working_whatever_the_file_holds(tmp_path, source):
    """Sinds 9.6.4: een exportbestand komt van een ander apparaat. Staat er in de kolommen met JSON of bij de
    voorkeuren iets wat er niet hoort, dan werken de lijst, de filters en de instellingen daarna nog gewoon."""
    a, _ = source
    a.state.db.save_settings({"images": "usenet", "theme": "dark"})

    def mess(c):
        ids = [r[0] for r in c.execute("SELECT id FROM spots ORDER BY id LIMIT 8")]
        odd = ['geen json', '[1, 2]', '"tekst"', '{"hdr": "<b>x</b>", "resolution": "<i>", "source": 5, "nlsub": "ja"}',
               '{"hdr": "dv", "resolution": 2160, "tags": [1, "proper"], "extra": {"a": 1}}', '12', 'null', '{"d": 5}']
        for i, text in zip(ids, odd):
            c.execute("UPDATE spots SET rel = ?, subcats = ? WHERE id = ?", (text, text, i))
        c.execute("UPDATE spots SET subcats = ? WHERE id = ?", ('{"a": [9], "d": ["x", 7, true], "zz": [1], "c": 4}', ids[0]))
        for key, value in (("history_days", '"veel"'), ("sync_interval_min", "-5"), ("pref_resolution", "123"),
                           ("hide_erotiek", '"misschien"'), ("theme", '"<script>"'), ("language", '"../../x"'),
                           ("images", '"all"'), ("pref_hdr", "[1]"), ("pref_nlsub", '"' + "x" * 5000 + '"')):
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value))
    b = make_app(tmp_path / "b")
    b.state.db.save_settings({"images": "none"})
    st = upload(b, rezip(export_zip(a), db=mess))
    assert st["job"]["state"] == "done", st["job"]
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    b2 = restart(b, tmp_path / "b")
    c = TestClient(b2)
    # De lijst, een filter op subcategorie en een spot openen: alles geeft gewoon antwoord
    r = c.get("/api/spots", params={"limit": 500})
    assert r.status_code == 200, r.text
    spots = r.json()["groups"] if "groups" in r.json() else r.json()
    assert spots
    spec = json.dumps({"category": "films", "sub": {"d": {"in": [7]}}})
    assert c.get("/api/filters/preview", params={"spec": spec}).status_code == 200
    rows = [db_mod.row_to_dict(r) for r in b2.state.db.conn().execute("SELECT subcats, rel FROM spots ORDER BY id LIMIT 8")]
    assert rows[0]["subcats"] == {"a": [9], "d": [7]} and rows[0]["rel"] == {}
    assert rows[3]["rel"] == {} and rows[4]["rel"] == {"resolution": 2160, "hdr": "dv", "tags": ["proper"]}
    assert all(isinstance(r["subcats"], dict) and isinstance(r["rel"], dict) for r in rows)
    # Voorkeuren: wat niet klopt wordt de standaardwaarde; wat bij dit apparaat hoort, blijft van dit apparaat
    s = b2.state.db.settings()
    for key in ("history_days", "sync_interval_min", "pref_resolution", "hide_erotiek", "theme", "language", "pref_hdr",
                "pref_nlsub"):
        assert s[key] == DEFAULT_SETTINGS[key], key
    assert s["images"] == "none"
    assert c.get("/api/settings").status_code == 200 and c.get("/api/status").status_code == 200


def test_database_files_are_for_the_own_user_only(tmp_path, source):
    """Sinds 9.6.4 (Linux, Docker, NAS): de database, een reservekopie en de map met exports zijn alleen voor de
    gebruiker van de app, net als data/auth.db. Onder Windows regelt de map dat zelf."""
    if os.name == "nt":
        pytest.skip("Windows kent deze rechten niet")
    a, _ = source
    folder = tmp_path / "b"
    b = make_app(folder)

    def mode(path):
        return path.stat().st_mode & 0o777
    assert mode(folder / "spots.db") == 0o600
    upload(b, export_zip(a))
    TestClient(b).post("/api/transfer/import", json={"backup": True})
    wait(b)
    assert mode(folder / "transfer") == 0o700
    restart(b, folder)
    backups = list((folder / "backup").glob("*.db"))
    assert backups and all(mode(p) == 0o600 for p in backups) and mode(folder / "backup") == 0o700
    assert mode(folder / "spots.db") == 0o600
    assert mode(tmp_path / "a" / "transfer") == 0o700
    # Een map die de app zelf aanmaakt, is ook alleen van de eigen gebruiker; een bestaande map blijft zoals hij is
    new, there = tmp_path / "nieuw" / "data", tmp_path / "bestaand"
    there.mkdir()
    there.chmod(0o755)
    make_app(new)
    make_app(there)
    assert mode(new) == 0o700 and mode(there) == 0o755 and mode(there / "spots.db") == 0o600


def test_other_server_does_not_take_sync_position(tmp_path, source):
    a, _ = source
    b = make_app(tmp_path / "b")
    b.state.db.save_settings({"nntp_host": "news.andere.example", "nntp_user": "x"})
    st = upload(b, export_zip(a))
    assert st["checked"]["same_server"] is False
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    b2 = restart(b, tmp_path / "b")
    assert b2.state.db.conn().execute("SELECT COUNT(*) FROM sync_state").fetchone()[0] == 0
    assert b2.state.db.settings()["nntp_host"] == "news.andere.example"


def test_database_with_identity(tmp_path, source):
    a, _ = source
    data = export_zip(a, history=True, password=PW)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert "identity.json" in z.namelist() and b"ProefSpotter" not in z.read("identity.json")
    folder = tmp_path / "b"
    b = make_app(folder)
    b.state.svc.comment_key()
    st = upload(b, data)
    sid = spotnet.key_spotter(a.state.svc.current_key())
    assert st["checked"]["identity"] is True and st["checked"]["identity_id"] == sid
    cb = TestClient(b)
    r = cb.post("/api/transfer/import", json={"identity": True, "password": PW + "x"})
    assert r.status_code == 400 and "wachtwoord" in r.json()["detail"]
    r = cb.post("/api/transfer/import", json={"identity": True, "password": PW})
    assert r.status_code == 409 and r.json()["confirm"] and r.json()["new"] == sid
    r = cb.post("/api/transfer/import", json={"identity": True, "password": PW, "replace": True})
    assert r.status_code == 200
    assert wait(b)["job"]["state"] == "done"
    b2 = restart(b, folder)
    assert b2.state.svc.current_key() == a.state.svc.current_key()
    assert b2.state.db.settings()["spot_name"] == "ProefSpotter"
    own = {o["messageid"]: o for o in b2.state.svc.own_spots()}  # alle eigen spots uit de database
    assert set(own) == {"nieuw@spot.net", "oud@spot.net"}
    assert own["nieuw@spot.net"]["can_withdraw"] and not own["oud@spot.net"]["can_withdraw"]


def test_identity_from_another_export_is_refused(tmp_path, source):
    a, _ = source
    first = export_zip(a, password=PW)
    a.state.db.block_poster("Nog een")
    second = export_zip(a, password=PW)
    mixed = rezip(second, identity=zipfile.ZipFile(io.BytesIO(first)).read("identity.json"))
    b = make_app(tmp_path / "b")
    upload(b, mixed)
    r = TestClient(b).post("/api/transfer/import", json={"identity": True, "password": PW})
    assert r.status_code == 400 and "hoort niet bij deze database" in r.json()["detail"]


@pytest.mark.parametrize("change, message", [
    (lambda c: c.execute("CREATE TRIGGER t AFTER INSERT ON spots BEGIN DELETE FROM spots; END"), "onbekend onderdeel"),
    (lambda c: c.execute("CREATE VIEW v AS SELECT 1"), "onbekend onderdeel"),
    (lambda c: c.execute("CREATE INDEX i ON spots(title)"), "onbekend onderdeel"),
    (lambda c: c.execute("CREATE TABLE extra (x)"), "onbekend onderdeel"),
    (lambda c: (c.execute("DROP TABLE blocked"),
                c.execute("CREATE TABLE blocked (name TEXT DEFAULT (random()), at INTEGER)")), "onbekend onderdeel"),
    (lambda c: c.execute("DROP TABLE withdrawn"), "beschadigd"),
])
def test_import_refuses_databases_with_other_contents(tmp_path, source, change, message):
    a, _ = source
    b = make_app(tmp_path / "b")
    st = upload(b, rezip(export_zip(a), db=change))
    assert st["job"]["state"] == "error" and message in st["job"]["error"], st["job"]
    assert st["checked"] is None
    r = TestClient(b).post("/api/transfer/import", json={})
    assert r.status_code == 409


def test_import_checks_manifest_and_hash(tmp_path, source):
    a, _ = source
    data = export_zip(a)
    b = make_app(tmp_path / "b")
    st = upload(b, rezip(data, db=lambda c: c.execute("UPDATE spots SET title = 'x'"), keep_hash=True))
    assert st["job"]["state"] == "error" and "beschadigd" in st["job"]["error"]

    def newer(m):
        m.update(schema=SCHEMA_VERSION + 1, app_version="99.0")
    st = upload(b, rezip(data, manifest=newer))
    assert st["job"]["state"] == "error" and "nieuwere versie" in st["job"]["error"] and "99.0" in st["job"]["error"]
    st = upload(b, rezip(data, manifest=lambda m: m.update(format="iets")))
    assert st["job"]["state"] == "error" and "geen database-export" in st["job"]["error"]
    st = upload(b, b"PK\x03\x04 dit is geen zip")
    assert st["job"]["state"] == "error" and "geen database-export" in st["job"]["error"]
    r = TestClient(b).post("/api/transfer/upload", content=b"")
    assert r.status_code == 400


def test_import_fixes_types_and_unknown_flags(tmp_path, source):
    a, _ = source

    def mess(c):
        c.execute("UPDATE spots SET size = 'veel', hidden = 255 WHERE id = (SELECT MIN(id) FROM spots)")
        c.execute("UPDATE spots SET title = NULL WHERE id = (SELECT MAX(id) FROM spots)")
    b = make_app(tmp_path / "b")
    st = upload(b, rezip(export_zip(a), db=mess))
    assert st["job"]["state"] == "done", st["job"]
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    b2 = restart(b, tmp_path / "b")
    rows = b2.state.db.conn().execute("SELECT size, hidden FROM spots ORDER BY id LIMIT 1").fetchone()
    assert tuple(rows) == (0, 7)
    total = a.state.db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0]
    assert b2.state.db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == total - 1  # zonder titel: niet


def test_spotter_identity_and_blocked_spotters_move_along(tmp_path, source):
    """Sinds 9.3b5 (formaat 2): spotter-ID en status per spot en de geblokkeerde spotters gaan mee. Sleutels worden
    bij het importeren opnieuw nagerekend; wat niet klopt, valt weg (die spots worden later opnieuw nagekeken)."""
    a, _ = source
    db = a.state.db
    keys = db.conn().execute("SELECT fingerprint, spotter, n FROM spot_keys ORDER BY n DESC").fetchall()
    assert len(keys) >= 3 and db.conn().execute("SELECT COUNT(*) FROM spots WHERE sig != 1").fetchone()[0] == 0
    hidden = db.block_key(keys[0][0], "Spammer")
    assert hidden == keys[0][2]

    def mess(c):  # een vervalste sleutel (andere vingerafdruk) en een kapotte
        c.execute("UPDATE spot_keys SET spotter = 'nep', fingerprint = 'nep' WHERE fingerprint = ?", (keys[1][0],))
        c.execute("UPDATE spot_keys SET modulus = '!!' WHERE fingerprint = ?", (keys[2][0],))
    data = rezip(export_zip(a), db=mess)
    assert json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))["version"] == transfer.DB_FORMAT_VERSION == 4
    b = make_app(tmp_path / "b")
    st = upload(b, data)
    assert st["job"]["state"] == "done", st["job"]
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    b2 = restart(b, tmp_path / "b")
    new = b2.state.db
    got = {r[0]: (r[1], r[2], r[3]) for r in new.conn().execute("SELECT fingerprint, spotter, n, blocked FROM spot_keys")}
    assert got[keys[0][0]][:2] == (keys[0][1], keys[0][2]) and got[keys[0][0]][2]  # nog geblokkeerd
    assert got[keys[1][0]][:2] == (keys[1][1], keys[1][2])  # opnieuw nagerekend uit de sleutel zelf
    assert keys[2][0] not in got and "nep" not in got
    lost = new.conn().execute("SELECT COUNT(*) FROM spots WHERE sig = 0 AND key_id IS NULL").fetchone()[0]
    assert lost == keys[2][2]  # de spots van de kapotte sleutel: opnieuw nakijken bij het aanvullen
    assert new.hidden_counts()["keys"] == hidden and [k["name"] for k in new.blocked_keys()] == ["Spammer"]


def test_external_lists_and_trusted_spotters_move_along(tmp_path, source):
    """Sinds 10.1b3: welke lijsten je gebruikt en wie je vertrouwt, niet de sleutels op de lijsten. Wat door een lijst
    verborgen was, is dat op het andere apparaat pas als dat de lijst zelf heeft opgehaald."""
    a, _ = source
    db = a.state.db
    keys = [r[0] for r in db.conn().execute("SELECT fingerprint FROM spot_keys ORDER BY n DESC LIMIT 2")]
    db.change_lists(lambda c: c.execute("INSERT INTO ext_keys VALUES (?, 1)", (keys[0],)))
    assert db.apply_lists() > 0
    db.trust_key(keys[1])
    with db.conn() as c:
        c.execute("UPDATE ext_lists SET enabled = 0 WHERE kind = 'white'")
    b = make_app(tmp_path / "b")
    b.state.lists.seen()  # de melding al gezien op dit apparaat
    data = export_zip(a)
    assert upload(b, data)["job"]["state"] == "done"
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    new = restart(b, tmp_path / "b").state
    assert [k["fingerprint"] for k in new.db.trusted_keys()] == [keys[1]] and not new.lists.notice()
    assert [(x["kind"], x["enabled"], x["keys"]) for x in new.lists.view()["lists"]] == [("black", True, 0), ("white", False, 0)]
    assert new.db.hidden_counts()["lists"] == 0
    new.lists.fetch = lambda url: (_ for _ in ()).throw(OSError("geen internet in de test"))
    new.lists._run(new.lists._apply)  # wat er na de herstart nog moest: niets te doen, en daarna klaar
    assert new.db.runtime_get(db_mod.LISTS_TODO) is None
    # Een export van een oudere versie (zonder deze gegevens): dan blijft wat dit apparaat had
    old = rezip(data, db=lambda c: c.execute("DELETE FROM state WHERE key = 'lists'"))
    d = make_app(tmp_path / "d")
    d.state.lists.seen(off=True)
    assert upload(d, old)["job"]["state"] == "done"
    TestClient(d).post("/api/transfer/import", json={})
    wait(d)
    new = restart(d, tmp_path / "d").state
    assert [x["enabled"] for x in new.lists.view()["lists"]] == [False, False] and new.db.trusted_keys() == []


def test_import_export_from_9_3b4(tmp_path, source):
    """Een export van 9.3b3/9.3b4 (formaat 1, zonder spotteridentiteit) blijft te importeren."""
    a, spot = source
    v1 = ", ".join(f"{c} {t.rstrip('?')}" for c, t in transfer.V1_SPOT_COLUMNS)

    def old(c):
        cols = ", ".join(c for c, _ in transfer.V1_SPOT_COLUMNS)
        c.execute(f"CREATE TEMP TABLE t AS SELECT {cols} FROM spots")
        c.execute("DROP TABLE spots")
        c.execute("DROP TABLE spot_keys")
        c.execute(f"CREATE TABLE spots ({v1})")
        c.execute(f"INSERT INTO spots SELECT {cols} FROM temp.t")
    data = rezip(export_zip(a), db=old, manifest=lambda m: m.update(version=1, app_version="9.3b4"))
    b = make_app(tmp_path / "b")
    st = upload(b, data)
    assert st["job"]["state"] == "done", st["job"]
    TestClient(b).post("/api/transfer/import", json={})
    wait(b)
    b2 = restart(b, tmp_path / "b")
    db = b2.state.db
    assert db.count() == a.state.db.count()
    assert db.conn().execute("SELECT COUNT(*) FROM spots WHERE sig != 0 OR key_id IS NOT NULL").fetchone()[0] == 0
    assert db.get_spot(spot["messageid"])["hidden"] & HIDE_WITHDRAWN


def test_filters_move_along(tmp_path, source):
    """Mijn filters (sinds 9.3b6) gaan mee met de database, elk opnieuw nagekeken. Een export zonder filters
    (9.3b5 en ouder) laat de filters van dit apparaat staan."""
    a, _ = source
    ca = TestClient(a)
    ca.post("/api/filters", json={"name": "Films 4K", "icon": "🎬", "spec": {"category": "films", "min_res": 2160}})
    ca.post("/api/filters", json={"name": "Groot", "spec": {"size_min": 20}, "show_new": False})
    ca.post("/api/filters", json={"name": "Kapot"})

    def mess(c):  # een filter dat niet klopt valt weg; de rest komt mee
        c.execute("""UPDATE filters SET spec = '{"days": 2}' WHERE name = 'Kapot'""")
    data = rezip(export_zip(a), db=mess)
    assert json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))["counts"]["filters"] == 3

    def move(data, folder, mine):
        b = make_app(folder)
        TestClient(b).post("/api/filters", json={"name": mine})
        assert upload(b, data)["job"]["state"] == "done"
        TestClient(b).post("/api/transfer/import", json={})
        assert wait(b)["job"]["state"] == "done"
        return [(f["name"], f["icon"], f["show_new"], f["spec"]["min_res"]) for f in restart(b, folder).state.db.list_filters()]
    assert move(data, tmp_path / "b", "Van B") == [("Films 4K", "🎬", True, 2160), ("Groot", "", False, 0)]

    def old(c):
        c.execute("DROP TABLE filters")
    data = rezip(export_zip(a), db=old, manifest=lambda m: m.update(version=2, app_version="9.3b5"))
    assert move(data, tmp_path / "c", "Van C") == [("Van C", "", True, 0)]


def test_filter_folders_move_along(tmp_path, source):
    """Sinds 9.6 gaan de mappen van Mijn filters mee. Een export van 9.3b6 t/m 9.5 (formaat 3, filters zonder map)
    blijft te importeren: de filters komen dan zonder map."""
    a, _ = source
    ca = TestClient(a)
    fid = ca.post("/api/folders", json={"name": "Series", "icon": "📺"}).json()["id"]
    ca.post("/api/filters", json={"name": "NL", "folder": fid, "spec": {"category": "series"}})
    ca.post("/api/filters", json={"name": "Los"})

    def move(data, folder):
        b = make_app(folder)
        assert upload(b, data)["job"]["state"] == "done"
        TestClient(b).post("/api/transfer/import", json={})
        assert wait(b)["job"]["state"] == "done"
        db = restart(b, folder).state.db
        folders = {d["id"]: (d["name"], d["icon"]) for d in db.list_folders()}
        return [(f["name"], folders.get(f["folder"])) for f in db.list_filters()]
    data = export_zip(a)
    assert json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))["counts"]["filter_folders"] == 1
    assert move(data, tmp_path / "b") == [("NL", ("Series", "📺")), ("Los", None)]

    def old(c):
        cols = ", ".join(c for c, _ in transfer.V3_FILTER_COLUMNS)
        c.execute(f"CREATE TABLE f3 AS SELECT {cols} FROM filters")
        c.execute("DROP TABLE filters")
        c.execute("DROP TABLE filter_folders")
        c.execute(transfer.create_sql("filters", columns=transfer.V3_FILTER_COLUMNS))
        c.execute(f"INSERT INTO filters SELECT {cols} FROM f3")
        c.execute("DROP TABLE f3")
    data = rezip(export_zip(a), db=old, manifest=lambda m: m.update(version=3, app_version="9.5"))
    assert move(data, tmp_path / "c") == [("NL", None), ("Los", None)]


def test_cancel_and_failed_switch_keep_the_old_database(tmp_path, source):
    a, _ = source
    data = export_zip(a)
    folder = tmp_path / "b"
    b = make_app(folder)
    b.state.db.block_poster("Blijft")
    upload(b, data)
    cb = TestClient(b)
    cb.post("/api/transfer/import", json={})
    assert wait(b)["pending"]
    assert cb.post("/api/transfer/upload", content=b"x").status_code == 409  # er staat er al een klaar
    st = cb.post("/api/transfer/cancel").json()
    assert st["pending"] is None and not list((folder / "transfer" / "import").glob("*"))
    assert [x["name"] for x in make_app(folder).state.db.blocked_list()] == ["Blijft"]
    # klaargezet, maar het bestand is weg: de oude blijft en de interface hoort waarom
    upload(b, data)
    cb.post("/api/transfer/import", json={})
    wait(b)
    (folder / "transfer" / "import" / "ready.sqlite").unlink()
    b3 = make_app(folder)
    imported = TestClient(b3).get("/api/status").json()["imported"]
    assert imported["ok"] is False and imported["error"]
    assert [x["name"] for x in b3.state.db.blocked_list()] == ["Blijft"]


def test_restart_after_import(tmp_path, source):
    a, _ = source
    folder = tmp_path / "b"
    b = make_app(folder)
    called = []
    b.state.transfer.restart = lambda: called.append(True)
    upload(b, export_zip(a))
    st = TestClient(b).post("/api/transfer/import", json={}).json()
    assert st["can_restart"] is True
    wait(b)
    end = time.time() + 5
    while not called and time.time() < end:
        time.sleep(0.05)
    assert called and transfer.restart_flag(folder) and transfer.restart_flag(folder, take=True)
    assert not transfer.restart_flag(folder)


# ---------- wie mag overzetten ----------

def test_only_this_pc_or_after_login(tmp_path, source):
    a, _ = source
    authz = Auth(tmp_path / "auth")
    app = make_app(tmp_path / "c", auth=authz)
    pc = TestClient(app, base_url="http://127.0.0.1:8765")
    phone = TestClient(app, base_url="http://192.168.1.10:8765", client=("192.168.1.20", 50000))
    paths = [("GET", "/api/transfer"), ("POST", "/api/transfer/export"), ("GET", "/api/transfer/export/file"),
             ("POST", "/api/transfer/upload"), ("POST", "/api/transfer/import"), ("POST", "/api/transfer/cancel"),
             ("POST", "/api/transfer/identity/export"), ("POST", "/api/transfer/identity/import")]
    body = {"file": "{}", "password": PW}
    for method, path in paths:
        assert phone.request(method, path, json=body).status_code == 401, path  # nog geen wachtwoord: dicht
    assert pc.post("/api/auth/settings", json={"password": PW}).json()["changed"]
    for method, path in paths:
        assert phone.request(method, path, json=body).status_code == 401, path  # niet ingelogd
    # vraagt de app via het netwerk niet om een wachtwoord, dan toch niet zonder inloggen
    assert pc.post("/api/auth/settings", json={"ask_network": False, "confirm": True, "current": PW}).status_code == 200
    for method, path in paths:
        r = phone.request(method, path, json=body)
        assert r.status_code == 403 and "Overzetten kan alleen" in r.json()["detail"], path
    assert pc.post("/api/auth/settings", json={"ask_network": True}).status_code == 200
    assert phone.post("/api/login", json={"password": PW}).status_code == 200
    assert phone.get("/api/transfer").status_code == 200
    r = phone.post("/api/transfer/identity/export", json={"password": PW})
    assert r.status_code == 409  # mag, maar er is nog geen identiteit
