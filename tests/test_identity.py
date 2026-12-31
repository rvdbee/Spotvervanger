"""Spotteridentiteit (sinds 9.3b5): spotter-ID, vingerafdruk en handtekening per spot, aanvullen van oudere spots,
spotters blokkeren op hun sleutel.

Alle spots hier zijn nagemaakt en ondertekend met sleutels die de test zelf maakt. De regels zijn nagerekend op
100.000 echte koppen uit free.pt (op de pc van de ontwikkelaar, niet in deze repository): de kophandtekening gaat
over de titel, of bij veel programma's over het hele onderwerp (titel + " | tag")."""
import os
import time
from email.utils import formatdate

from fastapi.testclient import TestClient

from spotapp import signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB, HIDE_KEY
from spotapp.service import BACKFILL_KEY, BACKFILL_PAUSE, SYNC_NOW, SpotService
from spotapp.spotnet import SIG_INVALID, SIG_TODO, SIG_UNKNOWN, SIG_VALID, check_header, key_fingerprint, spotter_id

from fake_nntp import FakeNNTPServer
from test_withdraw import hashcash_mid, key, mod_bytes

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
DAY = 86400
NOW = int(time.time())


def signed_from(poster: str, keyname: str | None, signed_text: str, stamp: int, mid: str, keyid: int = 7,
                signer: dict | None = None) -> str:
    """From-header zoals Spotnet hem maakt: met keyname een eigen sleutel ervoor (sleutelnummer 7); zonder
    eigen sleutel ondertekend met `signer` (een sleutel van 'Spotnet zelf')."""
    header = f"1{keyid}a09d07z00.1000.10.{stamp}.1.NL"
    k = key(keyname) if keyname else signer
    sig = signing.special_b64(signing.sign(k, (signed_text + header + poster).encode("latin-1")))
    if not keyname:
        return f"{poster} <xyz@{header}.{sig}>"
    user_sig = signing.special_b64(signing.sign(k, f"<{mid}>".encode()))
    return f"{poster} <{signing.special_b64(mod_bytes(k))}.{user_sig}@{header}.{sig}>"


def date(stamp: int) -> str:
    return formatdate(stamp, usegmt=True)


# ---------- controleren ----------
def test_check_header_title_or_whole_subject():
    mid = hashcash_mid("id1")
    k = mod_bytes(key("bart"))
    # Alleen de titel ondertekend (zoals Spotvervanger zelf en Spotweb)
    frm = signed_from("Bart", "bart", "Een Film 2026", NOW, mid)
    assert check_header("Een Film 2026 | tag", frm, f"<{mid}>") == (k, SIG_VALID)
    # Het hele onderwerp ondertekend (titel + " | tag"), zoals veel andere programma's
    frm = signed_from("Bart", "bart", "Een Film 2026 | tag", NOW, mid)
    assert check_header(" Een Film 2026 | tag ", frm, mid) == (k, SIG_VALID)
    # Andere titel, andere afzender of een andere sleutel: klopt niet, maar de sleutel komt wel terug
    assert check_header("Een Andere Film | tag", frm, mid) == (k, SIG_INVALID)
    assert check_header("Een Film 2026 | tag", frm.replace("Bart", "Bert", 1), mid) == (k, SIG_INVALID)
    # Zonder het rekenwerk (hashcash) in het message-id telt een eigen sleutel niet
    assert check_header("Een Film 2026 | tag", frm, "<zomaar@spot.net>") == (k, SIG_INVALID)
    assert spotter_id(k) == spotnet.owner_of(frm) and len(key_fingerprint(k)) == 64


def test_check_header_server_keys_and_unknown(monkeypatch):
    srv = signing.generate_key()
    monkeypatch.setitem(spotnet.SERVER_KEYS, 3, srv["n"])
    frm = signed_from("Oud", None, "Oude Film", NOW, "o@spot.net", keyid=3, signer=srv)
    assert check_header("Oude Film", frm, "<o@spot.net>") == (b"", SIG_VALID)  # geen spotter-ID: sleutel van Spotnet
    assert check_header("Andere Film", frm, "<o@spot.net>") == (b"", SIG_INVALID)
    frm1 = signed_from("Oud", None, "Oude Film", NOW, "o@spot.net", keyid=1, signer=srv)
    assert check_header("Oude Film", frm1, "<o@spot.net>") == (b"", SIG_UNKNOWN)  # onbekend sleutelnummer
    assert check_header("x", "Iemand <a@b.c>", "<m@x>") == (b"", SIG_UNKNOWN)       # geen spotkop
    assert check_header("x", "rommel", "<m@x>") == (b"", SIG_UNKNOWN)
    # Een absurd grote 'sleutel' wordt niet doorgerekend
    big = signing.special_b64(b"\x01" * 1024)
    assert check_header("x", f"X <{big}.s@17a09.1.10.{NOW}.1.NL.SIG>", "<m@x>") == (b"", SIG_INVALID)


# ---------- ophalen ----------
def _server(entries):
    """entries: (titel, From, datum, message-id) in volgorde van binnenkomst, vanaf artikelnummer 100."""
    ov = [{"num": i, "subject": t, "from": f, "date": date(st), "mid": m}
          for i, (t, f, st, m) in enumerate(entries, start=100)]
    return FakeNNTPServer("free.pt", ov, {}, {})


def _svc(tmp_path, srv):
    db = DB(tmp_path / "id.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    return SpotService(db, tmp_path / "cache"), db


def _spot(title, poster, keyname, stamp, prefix, whole=False):
    mid = hashcash_mid(prefix)
    return (title, signed_from(poster, keyname, title if whole else title.split("|")[0].strip(), stamp, mid), stamp, mid)


def _entries():
    t0 = NOW - 3 * DAY
    return [
        _spot("Film.A.2026.1080p", "Bart", "bart", t0, "ia"),
        _spot("Film.B.2026.1080p | eng", "BartAnders", "bart", t0 + 60, "ib", whole=True),  # andere naam, zelfde sleutel
        _spot("Film.C.2026.1080p", "Bert", "bert", t0 + 120, "ic"),
        ("Film.D.2020.720p", f"Oud <xyz@17a09d07z00.1000.10.{t0}.1.NL.SIG>", t0 + 180, "id@spot.net"),
    ]


def test_sync_stores_identity(tmp_path):
    srv = _server(_entries())
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    rows = {r["title"]: dict(r) for r in db.conn().execute(
        "SELECT s.title, s.sig, k.spotter, k.n, k.name FROM spots s LEFT JOIN spot_keys k ON k.id = s.key_id")}
    bart = spotter_id(mod_bytes(key("bart")))
    assert rows["Film.A.2026.1080p"] == {"title": "Film.A.2026.1080p", "sig": SIG_VALID, "spotter": bart, "n": 2,
                                         "name": "BartAnders"}
    assert rows["Film.B.2026.1080p"]["spotter"] == bart and rows["Film.B.2026.1080p"]["sig"] == SIG_VALID
    assert rows["Film.C.2026.1080p"]["spotter"] == spotter_id(mod_bytes(key("bert")))
    assert rows["Film.D.2020.720p"]["spotter"] is None and rows["Film.D.2020.720p"]["sig"] == SIG_UNKNOWN
    assert db.conn().execute("SELECT COUNT(*) FROM spot_keys").fetchone()[0] == 2
    # Alles nagekeken: niets aan te vullen
    assert (db.runtime_get(BACKFILL_KEY) or {}).get("done") and svc.backfill_status()["done"]
    # In de interface: spotter-ID, vingerafdruk en het aantal spots van deze spotter
    client = TestClient(create_app(db_path=str(tmp_path / "id.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    mid = _entries()[0][3]
    svc.spot_full = lambda m: spotnet.SpotFull()
    d = client.get(f"/api/spot/{mid}").json()
    assert d["spotter"] == bart and d["sig"] == SIG_VALID and d["spotter_spots"] == 2 and not d["spotter_blocked"]
    assert d["fingerprint"] == key_fingerprint(mod_bytes(key("bart")))
    assert "spotter" not in client.get(f"/api/spot/{_entries()[3][3]}").json()


def test_block_spotter_on_key(tmp_path):
    entries = _entries()
    srv = _server(entries)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    client = TestClient(create_app(db_path=str(tmp_path / "id.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    fp = key_fingerprint(mod_bytes(key("bart")))
    r = client.post("/api/blocked/key", json={"fingerprint": fp, "name": "Bart"})
    assert r.status_code == 200 and r.json()["hidden"] == 2  # ook onder de andere naam
    assert sorted(s["title"] for s in db.query_spots()) == ["Film.C.2026.1080p", "Film.D.2020.720p"]
    assert db.hidden_counts() == {"total": 2, "blocked": 2, "new": 0, "withdrawn": 0, "keys": 2, "lists": 0, "bare": 0}
    lst = client.get("/api/blocked").json()
    assert lst["items"] == [] and [(k["spotter"], k["name"], k["spots"]) for k in lst["keys"]] == [
        (spotter_id(mod_bytes(key("bart"))), "Bart", 2)]
    assert client.post("/api/blocked/key", json={"fingerprint": "0" * 64}).status_code == 404
    assert client.post("/api/blocked/key", json={"fingerprint": "rommel"}).status_code == 400
    # Een nieuwe spot met dezelfde sleutel, onder weer een andere naam: meteen verborgen
    srv.overview.append({"num": 200, "subject": "Film.E.2026.2160p", "mid": hashcash_mid("ie"), "date": date(NOW),
                         "from": signed_from("Nieuw", "bart", "Film.E.2026.2160p", NOW, hashcash_mid("ie"))})
    svc.sync()
    assert db.get_spot(hashcash_mid("ie"))["hidden"] == HIDE_KEY and len(db.query_spots()) == 2
    # Weer tonen
    assert client.post("/api/unblock/key", json={"fingerprint": fp}).json()["shown"] == 3
    assert len(db.query_spots()) == 5 and client.get("/api/blocked").json()["keys"] == []


def _old_database(tmp_path, entries, extra=()):
    """Zoals een versie van vóór 9.3b5 de spots opsloeg: zonder sleutel en status. De geschiedenis is compleet."""
    srv = _server(entries)
    svc, db = _svc(tmp_path, srv)
    hdrs = [spotnet.parse_xover_header(t, f, date(st), f"<{m}>", i) for i, (t, f, st, m) in enumerate(entries, 100)]
    db.add_spots(hdrs + list(extra), spotnet.genre_of)
    db.set_last("free.pt", 100 + len(entries) - 1)
    db.set_last("free.pt:low", 100)
    return srv, svc, db


def test_backfill_older_spots(tmp_path):
    entries = _entries() + [_spot(f"Film.X{i}.2026.1080p", "Bart", "bart", NOW - 2 * DAY + i, f"ix{i}") for i in range(7)]
    gone = spotnet.SpotHeader(messageid="weg@spot.net", title="Weg.2020", poster="Ver", stamp=NOW - 4 * DAY, artnum=50)
    srv, svc, db = _old_database(tmp_path, entries, [gone])
    assert db.conn().execute("SELECT COUNT(*) FROM spots WHERE sig = 0").fetchone()[0] == 12
    assert svc.backfill_status() | {"pct": 0} == {"enabled": True, "paused": False, "done": False, "todo": 0,
                                                  "checked": 0, "running": False, "pct": 0}
    # Spotter Bert is al geblokkeerd (bijv. van een eerdere spot): zijn oudere spot verdwijnt bij het aanvullen
    db.conn().execute("INSERT INTO spot_keys(fingerprint, spotter, modulus, blocked) VALUES (?, ?, '', 1)",
                      (key_fingerprint(mod_bytes(key("bert"))), spotter_id(mod_bytes(key("bert")))))
    db.conn().commit()
    phases = []
    svc.status.on_change = lambda d: phases.append(d["phase"])
    svc.sync(chunk=4)  # kleine porties
    sig = dict(db.conn().execute("SELECT messageid, sig FROM spots"))
    assert sig.pop("weg@spot.net") == SIG_UNKNOWN  # niet (meer) op de server
    assert sig.pop("id@spot.net") == SIG_UNKNOWN and set(sig.values()) == {SIG_VALID}
    assert db.conn().execute("SELECT n FROM spot_keys WHERE spotter = ?",
                             (spotter_id(mod_bytes(key("bart"))),)).fetchone()[0] == 9
    assert db.get_spot(entries[2][3])["hidden"] == HIDE_KEY and len(db.query_spots()) == 11
    state = db.runtime_get(BACKFILL_KEY)
    assert state["done"] and state["checked"] == 11 and state["unknown"] == 1
    assert "backfill" in phases and phases[-1] == ""
    assert svc.backfill_status()["done"]
    xovers = [c for c in srv.commands if c.startswith("XOVER")]
    assert len(xovers) >= 3  # in porties van 4
    # Een volgende keer: niets meer door te lopen. Alleen de laatste nummers gaan nog eens langs (sinds 9.6.2).
    n_cmds = len(srv.commands)
    svc.sync()
    assert [c for c in srv.commands[n_cmds:] if c.startswith("XOVER")] == [f"XOVER 1-{db.get_last('free.pt')}"]
    # Spots zonder status erbij (opgehaald door een oudere versie, na terugvallen): dan opnieuw
    t, f, st, m = _spot("Film.Z.2026.1080p", "Bart", "bart", NOW, "iz")
    srv.overview.append({"num": 200, "subject": t, "from": f, "date": date(st), "mid": m})
    db.add_spots([spotnet.parse_xover_header(t, f, date(st), f"<{m}>", 200)], spotnet.genre_of)
    db.set_last("free.pt", 200)
    svc.sync()
    assert db.get_spot(m)["sig"] == SIG_VALID and db.runtime_get(BACKFILL_KEY)["done"]


def test_backfill_off_paused_and_new_spots_first(tmp_path, monkeypatch):
    entries = _entries()
    srv, svc, db = _old_database(tmp_path, entries)
    todo = lambda: db.conn().execute("SELECT COUNT(*) FROM spots WHERE sig = 0").fetchone()[0]
    db.save_settings({"id_backfill": False})
    svc.sync()
    assert todo() == 4 and not svc.backfill_status()["enabled"]
    db.save_settings({"id_backfill": True})
    started = []
    monkeypatch.setattr(svc, "start_sync", lambda: started.append(1) or True)
    svc.set_backfill_paused(True)
    svc.sync()
    assert todo() == 4 and svc.backfill_status()["paused"]
    svc.set_backfill_paused(False)
    assert started and not db.runtime_get(BACKFILL_PAUSE)
    # Op Vernieuwen geklikt tijdens het aanvullen: eerst de nieuwe spots
    srv.overview.append({"num": 200, "subject": "Film.N.2026.1080p", "mid": hashcash_mid("in"), "date": date(NOW),
                         "from": signed_from("Bart", "bart", "Film.N.2026.1080p", NOW, hashcash_mid("in"))})
    db.runtime_set(SYNC_NOW, 1)
    db.set_last("free.pt", 103)  # spot 200 is nog niet opgehaald
    original = svc._forward
    calls = []
    monkeypatch.setattr(svc, "_forward", lambda *a: calls.append(svc.status.phase) or original(*a))
    phases = []
    original_update = svc.status.update

    def update(*a, **k):
        if "phase" in k:
            phases.append(k["phase"])
        return original_update(*a, **k)
    monkeypatch.setattr(svc.status, "update", update)
    svc.sync()
    assert todo() == 0 and db.get_spot(hashcash_mid("in"))["sig"] == SIG_VALID
    # Tijdens dat tussendoor ophalen staat de fase op "fetch" (knop Bezig), daarna weer op aanvullen
    assert "fetch" in calls and not db.runtime_get(SYNC_NOW)
    assert phases[phases.index("fetch") + 1] == "backfill" and phases[-1] == ""
    d = svc.status.to_dict()
    assert d["forwards"] == 1 and d["added"] >= 1 and d["phase"] == ""


def test_api_identity_status_and_pause(tmp_path, monkeypatch):
    srv, svc, db = _old_database(tmp_path, _entries())
    monkeypatch.setattr(svc, "start_sync", lambda: True)
    client = TestClient(create_app(db_path=str(tmp_path / "id.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    st = client.get("/api/identity").json()
    assert st["enabled"] and not st["done"] and not st["paused"]
    assert client.post("/api/identity/pause").json()["paused"] is True
    assert client.post("/api/identity/resume").json()["paused"] is False
    svc.sync()
    svc._todo_probe = None
    assert client.get("/api/identity").json()["done"] is True


# De tabel spots van 9.3b4 (letterlijk uit spotapp/db.py van die versie)
SPOTS_9_3B4 = """CREATE TABLE spots (
    id          INTEGER PRIMARY KEY,      -- stamp << 20 | crc32(messageid) & 0xFFFFF
    messageid   TEXT NOT NULL UNIQUE,
    artnum      INTEGER DEFAULT 0,
    title       TEXT NOT NULL,
    tag         TEXT DEFAULT '',
    poster      TEXT DEFAULT '',
    hcat        INTEGER DEFAULT 0,
    category    TEXT DEFAULT 'films',
    subcats     TEXT DEFAULT '{}',
    genre       TEXT DEFAULT '',
    size        INTEGER DEFAULT 0,
    stamp       INTEGER DEFAULT 0,
    name        TEXT DEFAULT '',
    namekey     TEXT DEFAULT '',
    year        INTEGER,
    kind        TEXT DEFAULT 'film',
    season      INTEGER,
    season_end  INTEGER,
    episode     INTEGER,
    episode_end INTEGER,
    is_pack     INTEGER DEFAULT 0,
    resolution  INTEGER DEFAULT 0,
    nlsub       INTEGER DEFAULT 0,
    rel         TEXT DEFAULT '{}',
    hidden      INTEGER NOT NULL DEFAULT 0  -- 0 = zichtbaar, anders HIDE_BLOCKED, HIDE_NEW en/of HIDE_WITHDRAWN
)"""


def test_migration_from_9_3b4(tmp_path):
    """Een database van 9.3b4: kolommen erbij (meteen), spots blijven, oude en nieuwe code kunnen ermee werken."""
    path = tmp_path / "oud.db"
    db = DB(path)
    db.add_spots([spotnet.SpotHeader(messageid="m1@x", title="Film.2026", poster="P", stamp=NOW, artnum=1)],
                 spotnet.genre_of)
    c = db.conn()
    for t in ("spots_key_ai", "spots_key_au", "spots_key_ad"):
        c.execute(f"DROP TRIGGER {t}")
    c.execute("DROP TABLE spot_keys")
    # De tabel precies zoals 9.3b4 hem maakte (met opmerking achter de laatste kolom); niet via DROP COLUMN,
    # want dat gaat in oudere SQLite-versies (3.46/3.50) mis op de opmerkingen in de tabeldefinitie
    c.execute("CREATE TEMP TABLE t AS SELECT * FROM spots")
    c.execute("DROP TABLE spots")
    c.execute(SPOTS_9_3B4)
    cols = ", ".join(r[1] for r in c.execute("PRAGMA table_info(spots)"))
    c.execute(f"INSERT INTO spots({cols}) SELECT {cols} FROM temp.t")
    c.commit()
    c.close()
    db = DB(path)
    cols = {r[1] for r in db.conn().execute("PRAGMA table_info(spots)")}
    assert {"key_id", "sig"} <= cols and db.get_spot("m1@x")["sig"] == SIG_TODO
    # Zoals 9.3b4 invoegt (zonder de nieuwe kolommen): gaat goed, de spot wacht op aanvullen
    db.conn().execute("INSERT INTO spots(id, messageid, title) VALUES (5, 'm2@x', 'Oud')")
    assert db.get_spot("m2@x")["sig"] == SIG_TODO and db.get_spot("m2@x")["key_id"] is None


def test_withdrawal_uses_stored_key_and_respects_signature(tmp_path):
    """Intrekken door de spotter zelf: de sleutel van de spot staat erbij, ook na aanvullen."""
    from test_withdraw import withdrawal_from
    entries = _entries()
    srv, svc, db = _old_database(tmp_path, entries)
    svc.sync()  # aanvullen
    title = f"DISPOSE {entries[0][3]} - Film.A.2026.1080p"
    srv.overview.append({"num": 300, "subject": title, "from": withdrawal_from("Bart", "bart", title, NOW),
                         "date": date(NOW), "mid": hashcash_mid("wd")})
    n_cmds = len(srv.commands)
    svc.sync()
    assert db.get_spot(entries[0][3])["hidden"] & 4
    assert not [c for c in srv.commands[n_cmds:] if c.startswith(("XOVER 100", "HEAD"))]


def test_insert_is_not_slower_with_many_keys(tmp_path):
    """20.000 spots van 2.000 spotters invoegen kost niet wezenlijk meer dan dezelfde spots van één spotter (de echte
    meting gaat met het meetprogramma op een echte database). Sinds 10.0b3 een verhouding in plaats van een vaste
    tijd: zo zegt de test hetzelfde op een snelle en op een trage computer."""
    def insert(name: str, spotters: int, count: int = 20000):
        db = DB(tmp_path / name)
        keys = [os.urandom(48) for _ in range(spotters)]
        hdrs = [spotnet.SpotHeader(messageid=f"s{i}@x", title=f"Film.{i}.2026.1080p", poster=f"P{i % spotters}",
                                   stamp=NOW - i, artnum=i + 1, key=keys[i % spotters], sig=SIG_VALID)
                for i in range(count)]
        t0 = time.perf_counter()
        for i in range(0, len(hdrs), 2500):
            db.add_spots(hdrs[i:i + 2500], spotnet.genre_of)
        return db, time.perf_counter() - t0
    insert("warm.db", 5, 2500)   # de eerste keer telt niet mee (alles wordt dan nog geladen)
    _, few = insert("een.db", 1)
    db, many = insert("veel.db", 2000)
    assert many < few * 3 + 0.5, f"één spotter {few:.2f} s, 2.000 spotters {many:.2f} s"
    assert tuple(db.conn().execute("SELECT COUNT(*), SUM(n) FROM spot_keys").fetchone()) == (2000, 20000)