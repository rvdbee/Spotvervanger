"""Zoeken in omschrijvingen (9.3b1): aparte zoekdatabase, ophalen van de omschrijvingen en zoeken.

Alle spots hier zijn verzonnen; de nep-server (fake_nntp) geeft hun koppen met de Spotnet-XML.
"""
import os
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from spotapp import descindex
from spotapp.app import create_app
from spotapp.db import DB, HIDE_WITHDRAWN
from spotapp.descindex import (EMPTY, HOLD_SAB, HOLD_SYNC, INDEXED, MISSING, WITHDRAWN, DescIndexer, Store,
                               Worker, match)
from spotapp.spotnet import SpotHeader, genre_of

from fake_nntp import FakeNNTPServer

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
DAY = 86400
NOW = int(time.time())

# (message-id, titel, omschrijving of None = geen spot-XML, leeftijd in dagen, film/serie)
SPOTS = [
    ("a1", "Zeewind 2026 1080p", "Een rustige film over een café aan zee. Nederlandse ondertitels.", 1, "films"),
    ("a2", "Duinpad S01E01 2160p", "Eerste aflevering van het nieuwe seizoen, met [b]Dolby Vision[/b].", 2, "series"),
    ("a3", "Duinpad S01E02 2160p", "Tweede aflevering. Seizoenen 1 tot en met 3 volgen.", 3, "series"),
    ("a4", "Ijsvogel 2025 720p", "Natuurfilm over de ijsvogel, opgenomen in de polder.", 40, "films"),
    ("a5", "Oud Nieuws 2020 1080p", "Een documentaire over een vergeten krant, gemaakt met camera's uit 1950.", 200, "films"),
    ("a6", "Zonder XML 2026", None, 5, "films"),
    ("a7", "Verdwenen 2026 1080p", "MISSING", 6, "films"),       # HEAD geeft 430
    ("a8", "Ingetrokken 2026 1080p", "Deze spot is ingetrokken door de spotter.", 7, "films"),
]


def _xml(title: str, desc: str) -> str:
    return (f"<Spotnet><Posting><Title>{title}</Title><Description>{desc}</Description>"
            f"<Category>01<Sub>01a09</Sub></Category><NZB><Segment>{title}-nzb@spot.net</Segment></NZB>"
            f"</Posting></Spotnet>")


@pytest.fixture
def world(tmp_path):
    heads = {}
    for mid, title, desc, _, _ in SPOTS:
        if desc == "MISSING":
            continue
        if desc is None:
            heads[f"{mid}@spot.net"] = ["Subject: " + title]
        else:
            xml = _xml(title, desc)
            heads[f"{mid}@spot.net"] = ["Subject: " + title, "X-XML: " + xml[:70], "X-XML: " + xml[70:]]
    srv = FakeNNTPServer("free.pt", [], heads, {})
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "desc_search": True, "desc_days": 90, "desc_connections": 2})
    add(db, SPOTS)
    db.hide_withdrawn(["a8@spot.net"])
    yield db, srv, tmp_path
    srv.close()


def add(db: DB, spots, art: int = 1000):
    headers = []
    for i, (mid, title, _, age, cat) in enumerate(spots):
        sub = {"a": [9], "z": [1]} if cat == "series" else {"a": [9], "z": [0]}
        headers.append(SpotHeader(messageid=f"{mid}@spot.net", title=title, tag="", poster="Zeemeeuw", hcat=0,
                                  subcats=sub, size=1 << 30, stamp=NOW - age * DAY - i, artnum=art + i))
    db.add_spots(headers, genre_of)


def run_worker(tmp_path, hold=lambda: 0, steps: int = 50) -> Worker:
    w = Worker(str(tmp_path / "spots.db"), str(tmp_path / descindex.FILE_NAME), hold=hold)
    for _ in range(steps):
        w.step()
        if w.state in ("done", "error", "wait_sync", "wait_sab"):
            break
    return w


def client_for(tmp_path) -> TestClient:
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    return TestClient(app)


def search(c: TestClient, q: str, desc: bool = True, **extra) -> dict:
    params = {"q": q, "group": "false", **({"desc_q": "true"} if desc else {}), **extra}
    return c.get("/api/spots", params=params).json()


def mids(res: dict) -> list[str]:
    return [g["variants"][0]["messageid"] for g in res["groups"]]


def test_match_expression():
    assert match("café") == '"café"'
    assert match("Duinpad seizoen*") == '"Duinpad" AND "seizoen"*'
    assert match("e-ac3 -cam") == '("e" AND "ac3") NOT ("cam")'
    assert match("-cam") is None and match("  ") is None and match("*") is None
    assert match('a"b') == '"a" AND "b"'  # aanhalingstekens kunnen de expressie niet breken


def test_index_and_search(world):
    db, srv, tmp = world
    w = run_worker(tmp)
    assert w.state == "done", w.error
    st = Store(tmp / descindex.FILE_NAME)
    status = dict(st.c.execute("SELECT id, status FROM done"))
    by_mid = {r["messageid"]: r["id"] for r in db.conn().execute("SELECT id, messageid FROM spots")}
    assert status[by_mid["a1@spot.net"]] == INDEXED and status[by_mid["a6@spot.net"]] == EMPTY
    assert status[by_mid["a7@spot.net"]] == MISSING and status[by_mid["a8@spot.net"]] == WITHDRAWN
    assert by_mid["a5@spot.net"] not in status  # ouder dan 90 dagen
    # Ingetrokken spots worden niet eens opgevraagd
    assert not any("a8@spot.net" in cmd for cmd in srv.commands)
    st.close()

    c = client_for(tmp)
    assert c.get("/api/status").json()["desc_search"] is True
    # Alleen in de omschrijving: zonder vinkje niet, met vinkje wel (en gemarkeerd)
    assert mids(search(c, "ijsvogel polder", desc=False)) == []
    res = search(c, "ijsvogel polder")
    assert mids(res) == ["a4@spot.net"] and res["groups"][0]["variants"][0]["desc"] is True
    assert res["desc"]["complete"] is True and res["desc"]["error"] == ""
    # Accentongevoelig, BBCode weg, woordbegin met *
    assert mids(search(c, "cafe")) == ["a1@spot.net"]
    assert mids(search(c, "dolby vision")) == ["a2@spot.net"]
    assert mids(search(c, "seizoen*")) == ["a2@spot.net", "a3@spot.net"]
    assert mids(search(c, "seizoen")) == ["a2@spot.net"]  # zonder *: hele woorden
    # Titel + omschrijving samen; gewone treffers (titel) zonder markering
    assert mids(search(c, "duinpad tweede")) == ["a3@spot.net"]
    res = search(c, "duinpad")
    assert mids(res) == ["a2@spot.net", "a3@spot.net"] and not any(g["variants"][0].get("desc") for g in res["groups"])
    # Uitsluiten en filters gelden ook hier
    assert mids(search(c, "aflevering -tweede")) == ["a2@spot.net"]
    assert mids(search(c, "aflevering", category="films")) == []
    assert mids(search(c, "aflevering", category="series")) == ["a2@spot.net", "a3@spot.net"]
    # -woord sluit ook woorden in de titel uit die zo beginnen, zoals het gewone zoeken
    assert mids(search(c, "aflevering -duin")) == []
    # Ingetrokken en ontbrekende spots nooit via de omschrijving
    assert mids(search(c, "spotter")) == []


def test_status_api(world):
    db, srv, tmp = world
    c = client_for(tmp)
    st = c.get("/api/desc").json()
    assert st["enabled"] and st["state"] == "starting" and not st["exists"]
    run_worker(tmp)
    st = c.get("/api/desc").json()
    # Zonder lopend ophaalproces: de laatst bekende stand
    assert st["exists"] and st["size"] > 0 and st["indexed"] == 4 and st["missing"] == 1 and st["empty"] == 1
    assert st["total"] == 6 and st["done"] == 6 and st["pct"] == 100.0 and st["complete"]  # zonder ingetrokken


def test_missing_not_asked_again_and_new_spots_follow(world):
    db, srv, tmp = world
    w = run_worker(tmp)
    assert w.state == "done"
    srv.commands.clear()
    # Nieuwe spots na het gewone ophalen: een nieuwe ronde, alleen voor wat ontbreekt
    add(db, [("b1", "Kustlijn 2026", None, 0, "films")], art=5000)
    srv.heads["b1@spot.net"] = ["X-XML: " + _xml("Kustlijn 2026", "Over een vuurtoren op een eiland.")]
    db.runtime_set("sync", {"running": False, "last_run": int(time.time())})
    for _ in range(10):
        w.step()
        if w.state == "done" and w.hi is not None:
            break
    heads = [cmd for cmd in srv.commands if cmd.upper().startswith("HEAD")]
    assert heads == ["HEAD <b1@spot.net>"]
    assert mids(search(client_for(tmp), "vuurtoren")) == ["b1@spot.net"]
    w.close()


def test_shorter_period_removes_older(world):
    db, srv, tmp = world
    db.save_settings({"desc_days": 365})
    run_worker(tmp).close()
    c = client_for(tmp)
    assert mids(search(c, "krant")) == ["a5@spot.net"]
    assert mids(search(c, "polder")) == ["a4@spot.net"]
    db.save_settings({"desc_days": 30})
    run_worker(tmp).close()
    assert mids(search(c, "krant")) == [] and mids(search(c, "polder")) == []
    assert mids(search(c, "cafe")) == ["a1@spot.net"]
    st = Store(tmp / descindex.FILE_NAME)
    oldest = st.c.execute("SELECT MIN(id) FROM done").fetchone()[0]
    assert oldest >= descindex.cutoff_id(30)
    st.close()


def test_withdrawn_later_leaves_index(world):
    db, srv, tmp = world
    run_worker(tmp).close()
    c = client_for(tmp)
    assert mids(search(c, "cafe")) == ["a1@spot.net"]
    db.hide_withdrawn(["a1@spot.net"])
    run_worker(tmp).close()  # nieuwe ronde: ingetrokken spots eruit
    st = Store(tmp / descindex.FILE_NAME)
    sid = db.get_spot("a1@spot.net")["id"]
    assert st.c.execute("SELECT status FROM done WHERE id = ?", (sid,)).fetchone()[0] == WITHDRAWN
    assert st.c.execute("SELECT COUNT(*) FROM desc_fts WHERE desc_fts MATCH 'cafe'").fetchone()[0] == 0
    st.close()
    # In de gewone database blijft de spot staan (verborgen), niet gewist
    assert db.get_spot("a1@spot.net")["hidden"] & HIDE_WITHDRAWN


def test_main_database_untouched(world):
    db, srv, tmp = world
    before = db.conn().execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    count = db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0]
    w = run_worker(tmp)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):  # alleen lezen, ook als we het zouden proberen
        w.store.c.execute("INSERT INTO m.settings(key, value) VALUES ('x', '1')")
    w.close()
    assert db.conn().execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall() == before
    assert db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == count


def test_waits_for_sync_and_sab(world):
    db, srv, tmp = world
    w = run_worker(tmp, hold=lambda: HOLD_SYNC)
    assert w.state == "wait_sync" and not any(cmd.upper().startswith("HEAD") for cmd in srv.commands)
    w.hold = lambda: HOLD_SAB
    w.step()
    assert w.state == "wait_sab"
    w.hold = lambda: 0
    for _ in range(20):
        w.step()
        if w.state == "done":
            break
    assert w.state == "done"
    w.close()


def test_hold_reason_from_sync_and_sab(world, monkeypatch):
    db, srv, tmp = world

    class Svc:
        busy = False
        phase = ""
        queue = {"paused": False, "status": "Idle", "slots": []}

        def sync_running(self):
            return self.busy

        def sync_phase(self):
            return self.phase if self.busy else ""

        def queue(self, max_age=0.0):  # noqa: F811 - de wachtrij van het gekozen downloadprogramma
            assert max_age > 0  # een antwoord dat de pagina net al kreeg, is goed genoeg
            return Svc.q

    Svc.q = {"paused": False, "status": "Idle", "slots": []}
    svc = Svc()
    d = DescIndexer(db, tmp, svc)
    s = {**db.settings(), "sab_apikey": "KEY"}
    assert d._hold_reason(s) == 0
    svc.busy = True
    assert d._hold_reason(s) == HOLD_SYNC
    svc.phase = "backfill"  # spotteridentiteit aanvullen (9.3b5): dan hoeft het niet te wachten
    assert d._hold_reason(s) == 0
    svc.busy, svc.phase = False, ""
    Svc.q = {"paused": False, "status": "Downloading", "slots": [{"status": "Downloading"}]}
    d._sab_checked = 0
    assert d._hold_reason(s) == HOLD_SAB
    Svc.q = {"paused": True, "status": "Paused", "slots": [{"status": "Downloading"}]}
    d._sab_checked = 0
    assert d._hold_reason(s) == 0  # SABnzbd gepauzeerd: dan downloadt hij niet
    # Sinds 9.5: NZBGet telt net zo; een map (NZB opslaan in een map) heeft geen wachtrij om op te wachten
    Svc.q = {"paused": False, "status": "Downloading", "slots": []}
    d._sab_checked = 0
    assert d._hold_reason({**db.settings(), "download_client": "nzbget"}) == HOLD_SAB
    d._sab_checked = 0
    assert d._hold_reason({**db.settings(), "download_client": "folder", "nzb_dir": str(tmp)}) == 0
    d._sab_checked = 0
    assert d._hold_reason({**db.settings(), "sab_apikey": ""}) == 0  # SABnzbd niet ingesteld: niets te vragen


def test_connection_trouble_backs_off(world):
    db, srv, tmp = world
    db.save_settings({"nntp_pass": "fout"})
    w = run_worker(tmp)
    assert w.state == "error" and "481" in w.error and w.backoff > time.monotonic() + 200
    st = client_for(tmp).get("/api/desc").json()
    assert st["indexed"] == 0
    w.close()


def test_search_never_breaks(world, monkeypatch):
    db, srv, tmp = world
    run_worker(tmp).close()
    c = client_for(tmp)
    plain = search(c, "zeewind", desc=False)
    # Te traag: afgebroken, het gewone resultaat blijft
    monkeypatch.setattr(descindex, "SEARCH_SECONDS", -1)
    monkeypatch.setattr(descindex, "PROGRESS_STEPS", 1)
    res = search(c, "zeewind")
    assert mids(res) == mids(plain) == ["a1@spot.net"] and res["desc"]["error"] == "slow"
    monkeypatch.setattr(descindex, "SEARCH_SECONDS", 3.0)
    # Kapot bestand
    c.app.state.desc._close_reader()
    (tmp / descindex.FILE_NAME).write_bytes(b"geen database" * 100)
    for suffix in ("-wal", "-shm"):
        (tmp / (descindex.FILE_NAME + suffix)).unlink(missing_ok=True)
    res = search(c, "zeewind")
    assert mids(res) == ["a1@spot.net"] and res["desc"]["error"] == "failed"
    # Uit in Instellingen: het vinkje doet niets
    db.save_settings({"desc_search": False})
    res = search(c, "zeewind")
    assert mids(res) == ["a1@spot.net"] and "desc" not in res


def test_pause_is_remembered_and_wipe(world):
    db, srv, tmp = world
    run_worker(tmp).close()
    c = client_for(tmp)
    assert c.post("/api/desc/pause").json()["state"] == "paused"
    assert DescIndexer(db, tmp).paused()  # ook na een herstart
    assert not DescIndexer(db, tmp).should_run()
    assert c.post("/api/desc/resume").json()["paused"] is False
    count = db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0]
    assert mids(search(c, "cafe")) == ["a1@spot.net"]  # de verbinding om te zoeken staat nu open
    st = c.post("/api/desc/wipe").json()
    assert not st["exists"] and not st["enabled"] and st["state"] == "off"
    assert not any(p.name.startswith(descindex.FILE_NAME) for p in tmp.iterdir())
    assert db.settings()["desc_search"] is False
    assert db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == count  # spots blijven
    assert c.get("/api/status").json()["desc_search"] is False


def test_settings_are_checked(world):
    db, srv, tmp = world
    c = client_for(tmp)
    out = c.post("/api/settings", json={"desc_days": 12, "desc_connections": 99}).json()
    assert out["desc_days"] == 90 and out["desc_connections"] == descindex.MAX_CONNECTIONS
    out = c.post("/api/settings", json={"desc_days": "0", "desc_connections": "0"}).json()
    assert out["desc_days"] == 0 and out["desc_connections"] == 1


def test_off_by_default(tmp_path):
    db = DB(tmp_path / "spots.db")
    s = db.settings()
    assert s["desc_search"] is False and s["desc_days"] == 90 and s["desc_connections"] == 2
    c = client_for(tmp_path)
    assert c.get("/api/status").json()["desc_search"] is False
    st = c.get("/api/desc").json()
    assert st["state"] == "off" and not st["exists"]
    assert not (tmp_path / descindex.FILE_NAME).exists()  # niets aangemaakt zolang het uit staat


def test_nntp_heads_codes(world):
    db, srv, tmp = world
    from spotapp.nntp import NNTP
    with NNTP("127.0.0.1", srv.port, False, "u", "geheim") as n:
        out = n.heads(["a1@spot.net", "a7@spot.net", "ongeldig"])
    assert out[0][0] == 221 and any(k == "X-XML" for k, _ in out[0][1])
    assert out[1] == (430, None) and out[2] == (0, None)


# --- spots waarop de server geen antwoord geeft, en nieuwe spots die er nog niet zijn (sinds 9.6.3) ---
HOUR = 3600


class FakeClock:
    """De klok van het ophaalproces, vooruit te zetten. De rest (de nep-server, de gewone database) merkt er
    niets van."""

    def __init__(self):
        self.offset = 0.0

    def time(self) -> float:
        return time.time() + self.offset

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(descindex, "time", c)
    return c


def settle(w: Worker, steps: int = 200) -> bool:
    """Stappen tot er niets meer te doen is: de ronde is rond en geen spot die apart staat is aan de beurt.
    Het wachten na een fout (backoff) slaan we hier over."""
    for _ in range(steps):
        w.backoff = 0.0
        w.step()
        if w.hi is not None and w.state in ("done", "waiting") \
                and not any(e["next"] <= descindex.time.time() for e in w.waiting.values()):
            return True
    return False


def later(clock: FakeClock, w: Worker, hours: float, step: float = 0.5) -> bool:
    """Zoveel uur verder, in stappen van een half uur. Het ophaalproces loopt steeds door, zoals in het echt.
    False als het aan het eind niet tot rust is gekomen (de server werkt niet)."""
    ok, left = True, hours
    while left > 1e-9:
        d = min(step, left)
        clock.offset += d * HOUR
        left -= d
        ok = settle(w, 30)
    return ok


def new_round(db: DB, w: Worker) -> bool:
    """Zoals na het gewone ophalen: het ophaalproces begint een nieuwe ronde bij de nieuwste spot."""
    last = int((db.runtime_get("sync") or {}).get("last_run") or 0)
    db.runtime_set("sync", {"running": False, "last_run": max(int(time.time()), last) + 1})
    return settle(w)


def counts(w: Worker) -> dict:
    return w.store.counts(0)


def apart(w: Worker, db: DB, mid: str) -> dict | None:
    return w.waiting.get(db.get_spot(f"{mid}@spot.net")["id"])


def worker(tmp) -> Worker:
    return Worker(str(tmp / "spots.db"), str(tmp / descindex.FILE_NAME))


def status_while_running(db: DB, tmp) -> dict:
    d = DescIndexer(db, tmp)
    d.running = lambda: True   # alsof het ophaalproces draait: dan geldt de toestand die het zelf meldt
    return d.status()


def closed_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port   # daar luistert niets: verbinden lukt niet


@pytest.fixture
def twenty(tmp_path):
    """Twintig spots van een paar dagen oud, p00 (de nieuwste) tot en met p19, elk met een omschrijving."""
    srv = FakeNNTPServer("free.pt", [], {}, {})
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "desc_search": True, "desc_days": 90, "desc_connections": 2})
    more(db, srv, "p", 20, age=3 * DAY)
    yield db, srv, tmp_path
    srv.close()


def more(db: DB, srv: FakeNNTPServer, prefix: str, n: int, age: float, art: int = 1000, on_server: bool = True):
    headers = []
    for i in range(n):   # i = 0 is de nieuwste
        mid, title = f"{prefix}{i:02d}@spot.net", f"Proefspot {prefix}{i:02d} 1080p"
        if on_server:
            srv.heads[mid] = ["Subject: " + title, "X-XML: " + _xml(title, f"Tekst met kenwoord{prefix}{i:02d} erin.")]
        headers.append(SpotHeader(messageid=mid, title=title, tag="", poster="Zeemeeuw", hcat=0,
                                  subcats={"a": [9], "z": [0]}, size=1 << 30,
                                  stamp=int(descindex.time.time() - age - i * 60), artnum=art + n - i))
    db.add_spots(headers, genre_of)


def fault(n: int = 20, first: int = 5, reply: bytes = b"503 backend timeout") -> dict:
    """De server geeft op p05 tot en met p19 een fout, op p00 tot en met p04 gewoon antwoord."""
    return {f"p{i:02d}@spot.net": reply for i in range(first, n)}


def test_a_spot_the_server_never_answers_does_not_stop_the_rest(world, monkeypatch, clock):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)
    srv.hang = {"a3@spot.net"}   # de server blijft stil op deze ene spot, ook bij elke volgende poging
    w = worker(tmp)
    assert settle(w)
    # De rest is gewoon opgehaald, ook de oudere spot na a3. a3 zelf staat apart, niet als "niet beschikbaar"
    assert counts(w) == {INDEXED: 3, MISSING: 1, EMPTY: 1, WITHDRAWN: 1}
    e = apart(w, db, "a3")
    assert e["fails"] == 1 and e["clock"] == 0 and e["next"] > clock.time() + 600 and w.state == "waiting"
    c = client_for(tmp)
    assert mids(search(c, "polder")) == ["a4@spot.net"]
    # Eerlijk over de stand: nog niet klaar, ook niet in de zoekregel
    st = status_while_running(db, tmp)
    assert st["state"] == "waiting" and st["waiting"] == 1 and not st["complete"] and (st["done"], st["total"]) == (5, 6)
    assert search(c, "polder")["desc"]["complete"] is False
    # Een gewone nieuwe ronde (na het ophalen van spots) vraagt hem niet opnieuw: hij is nog niet aan de beurt
    srv.commands.clear()
    assert new_round(db, w) and w.state == "waiting"
    assert not any("a3@spot.net" in cmd for cmd in srv.commands)
    # Na een kwartier en na een uur wel, en hij blijft apart staan zolang de server stil blijft
    assert later(clock, w, 0.3) and apart(w, db, "a3")["fails"] == 2
    assert later(clock, w, 1.1) and apart(w, db, "a3")["fails"] == 3
    assert counts(w)[MISSING] == 1 and w.state == "waiting" and w.careful_low is None
    # Geeft de server hem later alsnog, dan komt hij er gewoon bij
    srv.hang = set()
    assert later(clock, w, 6.1)
    assert w.state == "done" and not w.waiting and counts(w)[INDEXED] == 4 and counts(w)[MISSING] == 1
    assert mids(search(c, "tweede aflevering")) == ["a3@spot.net"]
    st = status_while_running(db, tmp)
    assert st["state"] == "done" and st["complete"] and st["waiting"] == 0 and st["pct"] == 100.0
    w.close()


def test_only_after_48_hours_without_an_answer_a_spot_counts_as_missing(twenty, clock):
    db, srv, tmp = twenty
    srv.head_replies = {"p07@spot.net": b"503 backend timeout"}   # blijft zo, terwijl de server verder werkt
    w = worker(tmp)
    assert settle(w) and counts(w) == {INDEXED: 19}
    assert later(clock, w, 47.5)
    e = apart(w, db, "p07")
    assert e["fails"] >= 10 and e["clock"] >= 43 * HOUR and counts(w) == {INDEXED: 19} and w.state == "waiting"
    assert later(clock, w, 1)
    assert counts(w) == {INDEXED: 19, MISSING: 1} and not w.waiting and w.state == "done"
    assert status_while_running(db, tmp)["complete"]
    w.close()


def test_temporary_server_errors_never_drop_descriptions(twenty, clock):
    db, srv, tmp = twenty
    # De server geeft op 15 van de 20 spots tijdelijk een fout, op de andere 5 gewoon antwoord
    srv.head_replies = fault()
    w = worker(tmp)
    assert settle(w)
    assert counts(w) == {INDEXED: 5} and len(w.waiting) == 15 and w.state == "waiting"
    st = status_while_running(db, tmp)
    assert not st["complete"] and st["pct"] == 25.0 and st["waiting"] == 15 and st["missing"] == 0
    # Hoeveel rondes er ook komen (na elk ophalen van spots): er wordt niets als "niet beschikbaar" onthouden
    for _ in range(4):
        assert new_round(db, w)
    assert later(clock, w, 30)
    assert counts(w) == {INDEXED: 5} and len(w.waiting) == 15
    # Ook na een herstart staan ze nog apart, met dezelfde klok
    clocks = {sid: e["clock"] for sid, e in w.waiting.items()}
    w.close()
    w = worker(tmp)
    assert {sid: e["clock"] for sid, e in w.waiting.items()} == clocks and min(clocks.values()) > 20 * HOUR
    assert settle(w) and w.state == "waiting" and counts(w) == {INDEXED: 5}
    # Werkt de server weer, dan komt alles alsnog binnen
    srv.head_replies = {}
    assert later(clock, w, 6.1)
    assert counts(w) == {INDEXED: 20} and not w.waiting and w.state == "done"
    st = status_while_running(db, tmp)
    assert st["complete"] and st["pct"] == 100.0
    assert mids(search(client_for(tmp), "kenwoordp17")) == ["p17@spot.net"]
    w.close()


def test_an_unreachable_server_does_not_run_the_clock(twenty, monkeypatch, clock):
    db, srv, tmp = twenty
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)
    srv.head_replies = fault()
    w = worker(tmp)
    assert settle(w) and later(clock, w, 0.3) and later(clock, w, 1.1)
    assert {e["fails"] for e in w.waiting.values()} == {3}
    assert later(clock, w, 5.5)   # vlak voor de vierde poging...
    # ...is de server 42 uur helemaal onbereikbaar
    db.save_settings({"nntp_port": closed_port()})
    assert not later(clock, w, 42, step=3)
    assert w.state == "error" and counts(w) == {INDEXED: 5} and len(w.waiting) == 15
    # Daarna geven die 15 nog één keer een fout. De storing telde niet mee: er wordt niets afgeschreven
    db.save_settings({"nntp_port": srv.port})
    assert settle(w)
    assert counts(w) == {INDEXED: 5} and len(w.waiting) == 15 and w.state == "waiting"
    assert max(e["clock"] for e in w.waiting.values()) < 2 * HOUR
    # En als alles weer werkt, komen ze gewoon binnen, ook na een herstart
    srv.head_replies = {}
    assert later(clock, w, 6.1)
    assert counts(w) == {INDEXED: 20} and not w.waiting and w.state == "done"
    w.close()
    w = worker(tmp)
    assert settle(w) and counts(w) == {INDEXED: 20} and w.state == "done"
    w.close()


def test_an_app_that_was_off_does_not_run_the_clock(twenty, clock):
    db, srv, tmp = twenty
    srv.head_replies = fault()
    w = worker(tmp)
    assert settle(w) and later(clock, w, 0.3) and later(clock, w, 1.1)
    w.close()
    clock.offset += 60 * HOUR   # de app staat ruim twee dagen uit
    w = worker(tmp)
    assert settle(w)
    # Alleen de wachttijd die gepland was (6 uur) telt, niet de tijd dat de app uit stond
    assert counts(w) == {INDEXED: 5} and len(w.waiting) == 15
    assert {e["clock"] for e in w.waiting.values()} == {int(1.25 * HOUR) + 6 * HOUR}
    w.close()


def test_login_answers_are_about_the_server_not_the_spot(twenty, clock):
    db, srv, tmp = twenty
    # De verbinding lukt, maar op 15 spots zegt de server "eerst inloggen" (480)
    srv.head_replies = fault(reply=b"480 authentication required")
    w = worker(tmp)
    assert not later(clock, w, 50, step=5)
    # Dat ligt aan de verbinding: wachten en opnieuw, niets apart en niets onthouden (zoals 9.6.2)
    assert w.state == "error" and "480" in w.error and counts(w) == {} and not w.waiting
    srv.head_replies = {}
    assert settle(w) and counts(w) == {INDEXED: 20} and w.state == "done"
    w.close()


def test_two_silent_spots_in_a_row_do_not_stop_the_rest(twenty, monkeypatch):
    db, srv, tmp = twenty
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)
    # Nog niets opgehaald, en de twee nieuwste spots blijven allebei stil
    srv.hang = {"p00@spot.net", "p01@spot.net"}
    w = worker(tmp)
    assert settle(w)
    assert counts(w) == {INDEXED: 18} and w.state == "waiting"
    assert apart(w, db, "p00")["fails"] == 1 and apart(w, db, "p01")["fails"] == 1 and len(w.waiting) == 2
    w.close()


def test_a_silent_spot_goes_apart_when_the_spot_used_as_a_check_is_silent_too(twenty, monkeypatch):
    db, srv, tmp = twenty
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)
    w = worker(tmp)
    assert settle(w) and counts(w) == {INDEXED: 20} and w.state == "done"
    # Daarna blijft de nieuwste spot die al lukte stil (daarmee toetst de app de server), en een nieuwe spot ook
    more(db, srv, "n", 1, age=2 * DAY, art=5000)
    srv.hang = {"p00@spot.net", "n00@spot.net"}
    assert new_round(db, w)
    assert apart(w, db, "n00")["fails"] == 1 and counts(w) == {INDEXED: 20} and w.state == "waiting"
    w.close()


def test_a_server_that_is_down_drops_nothing(world, monkeypatch):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.3)
    srv.hang_seconds = 1.0
    srv.hang = {f"{mid}@spot.net" for mid, *_ in SPOTS}   # alles blijft stil: dat ligt aan de server
    w = worker(tmp)
    assert not settle(w, steps=4)
    assert w.state == "error" and counts(w) == {} and not w.waiting
    # Werkt de server weer, dan komt alles gewoon binnen: er is niets apart gezet of als ontbrekend onthouden
    srv.hang = set()
    assert settle(w)
    assert counts(w) == {INDEXED: 4, MISSING: 1, EMPTY: 1, WITHDRAWN: 1} and w.state == "done"
    w.close()


def test_when_it_stays_unclear_a_spot_goes_apart_without_counting(world, monkeypatch, clock):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.2)
    srv.hang_seconds = 0.6
    srv.hang = {f"{mid}@spot.net" for mid, *_ in SPOTS}
    w = worker(tmp)
    for _ in range(descindex.STRIKES * 3):   # STRIKES keer blijft onduidelijk of het aan de spot of de server ligt
        w.backoff = 0.0
        w.step()
        if w.waiting:
            break
    # De nieuwste spot gaat apart zodat de rest verder kan, maar het telt niet: de klok loopt niet
    e = apart(w, db, "a1")
    assert len(w.waiting) == 1 and e["fails"] == 0 and e["clock"] == 0 and e["wait"] == 0 and counts(w) == {}
    # Ook als dat dagen zo blijft, telt hij nooit als niet beschikbaar
    for _ in range(3):
        clock.offset += 30 * HOUR
        w.hi = None
        for _ in range(2):
            w.backoff = 0.0
            w.step()
    e = apart(w, db, "a1")
    assert e["fails"] == 0 and e["clock"] == 0 and e["tries"] == 4 and counts(w) == {}
    w.close()


def test_a_silent_spot_is_not_dropped_while_the_whole_server_is_silent(world, monkeypatch, clock):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.3)
    srv.hang_seconds = 1.0
    srv.hang = {"a3@spot.net"}
    w = worker(tmp)
    assert settle(w) and later(clock, w, 0.3) and later(clock, w, 1.1)
    e = apart(w, db, "a3")
    assert e["fails"] == 3 and e["clock"] == int(1.25 * HOUR) and e["wait"] == 6 * HOUR
    # Dan blijft de hele server stil, ook op de spots die eerder lukten: die poging telt niet mee...
    srv.hang = {f"{mid}@spot.net" for mid, *_ in SPOTS}
    later(clock, w, 6.1, step=6.1)
    e = apart(w, db, "a3")
    assert e["fails"] == 3 and e["clock"] == int(1.25 * HOUR) and e["wait"] == 0 and counts(w)[MISSING] == 1
    # ...en de wachttijd erna ook niet: pas tussen twee pogingen waarbij de server verder werkte loopt de klok
    srv.hang = {"a3@spot.net"}
    assert later(clock, w, 6.1, step=6.1)
    e = apart(w, db, "a3")
    assert e["fails"] == 4 and e["clock"] == int(1.25 * HOUR) and e["wait"] == 6 * HOUR
    assert later(clock, w, 6.1, step=6.1)
    assert apart(w, db, "a3")["clock"] == int(7.25 * HOUR) and counts(w)[MISSING] == 1
    w.close()


def test_no_connection_is_never_blamed_on_a_spot(world, monkeypatch):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)   # Windows wacht anders seconden op een poort waar niets luistert
    db.save_settings({"nntp_port": closed_port()})
    w = worker(tmp)
    assert not settle(w, steps=descindex.STRIKES + 2)
    assert w.state == "error" and counts(w) == {} and not w.waiting and w.strikes == (0, 0)
    db.save_settings({"nntp_port": srv.port})
    assert settle(w) and w.state == "done" and counts(w)[INDEXED] == 4
    w.close()


def test_an_odd_answer_for_one_spot_does_not_stop_the_rest(world):
    db, srv, tmp = world
    srv.head_replies = {"a2@spot.net": b"503 backend timeout"}
    w = worker(tmp)
    assert settle(w)
    assert counts(w) == {INDEXED: 3, MISSING: 1, EMPTY: 1, WITHDRAWN: 1}
    assert apart(w, db, "a2")["fails"] == 1 and w.state == "waiting" and w.careful_low is None
    w.close()


def test_an_odd_answer_for_everything_is_a_server_problem(world):
    db, srv, tmp = world
    srv.head_replies = {f"{mid}@spot.net": b"503 backend timeout" for mid, *_ in SPOTS}
    w = run_worker(tmp)
    assert w.state == "error" and "503" in w.error and counts(w) == {} and not w.waiting
    w.close()


def test_one_odd_answer_in_a_large_batch_goes_apart_at_once(world):
    db, srv, tmp = world
    # Veel spots in één portie, waarvan er één een vreemd antwoord krijgt: de rest gaat gewoon door
    more(db, srv, "m", 30, age=10 * DAY, art=3000)
    srv.head_replies = {"m07@spot.net": b"503 backend timeout"}
    w = worker(tmp)
    assert settle(w)
    assert counts(w)[INDEXED] == 4 + 29 and w.careful_low is None and list(w.waiting) == [db.get_spot("m07@spot.net")["id"]]
    w.close()


def test_too_many_spots_without_an_answer_is_a_server_problem(twenty, monkeypatch):
    db, srv, tmp = twenty
    monkeypatch.setattr(descindex, "MAX_WAITING", 3)
    srv.head_replies = fault()
    w = run_worker(tmp)
    # Zoveel spots apart zetten doet de app niet: wachten en later opnieuw, zonder iets te onthouden
    assert w.state == "error" and "503" in w.error and counts(w) == {} and not w.waiting
    srv.head_replies = {}
    assert settle(w) and counts(w) == {INDEXED: 20} and w.state == "done"
    w.close()


def test_a_full_waiting_list_does_not_write_off_a_new_spot(twenty, monkeypatch, clock):
    db, srv, tmp = twenty
    monkeypatch.setattr(descindex, "MAX_WAITING", 3)
    srv.head_replies = fault(first=17)   # drie spots zonder antwoord: de wachtlijst is vol
    w = worker(tmp)
    assert settle(w) and len(w.waiting) == 3 and counts(w) == {INDEXED: 17}
    # Een spot van twee minuten oud die de server nog niet heeft (430) past er niet meer bij. Hij wordt niet
    # afgeschreven: hij blijft open staan en telt mee als "later opnieuw"
    more(db, srv, "n", 1, age=120, art=5000, on_server=False)
    assert new_round(db, w)
    assert counts(w) == {INDEXED: 17} and w.state == "waiting" and w.open == 1
    st = status_while_running(db, tmp)
    assert st["waiting"] == 4 and not st["complete"]
    # Heeft de server hem later wel, dan komt hij er gewoon bij
    srv.heads["n00@spot.net"] = ["X-XML: " + _xml("Kustlijn 2026", "Over een vuurtoren op een eiland.")]
    assert later(clock, w, 0.5)
    assert counts(w) == {INDEXED: 18} and mids(search(client_for(tmp), "vuurtoren")) == ["n00@spot.net"]
    w.close()


def test_when_one_spot_answers_again_the_others_are_asked_at_once(twenty, clock):
    db, srv, tmp = twenty
    srv.head_replies = {"p05@spot.net": b"503 backend timeout", "p06@spot.net": b"503 backend timeout"}
    w = worker(tmp)
    assert settle(w) and len(w.waiting) == 2
    # p05 is aan de beurt en lukt nu; p06 is nog lang niet aan de beurt, maar wordt dan meteen ook gevraagd
    del srv.head_replies["p05@spot.net"]
    before = dict(apart(w, db, "p06"))
    w.pass_started -= 10
    apart(w, db, "p05")["next"] = clock.time() - 1
    srv.commands.clear()
    assert settle(w)
    assert "HEAD <p06@spot.net>" in srv.commands and apart(w, db, "p05") is None
    # Die extra poging telt niet mee en verschuift niets: p06 staat nog net zo apart
    assert apart(w, db, "p06") == before and w.state == "waiting"
    w.close()


def test_a_new_spot_the_server_does_not_have_yet_is_asked_again(world, clock):
    db, srv, tmp = world
    w = worker(tmp)
    assert settle(w) and w.state == "done"
    # Een spot van een dag of ouder die er niet is (a7): meteen definitief, zoals altijd
    assert apart(w, db, "a7") is None and counts(w)[MISSING] == 1
    # Een nieuwe spot die deze server nog niet heeft (430): dat is nog niet definitief
    more(db, srv, "b", 1, age=120, art=5000, on_server=False)
    assert new_round(db, w)
    e = apart(w, db, "b00")
    assert e["gone"] and e["fails"] == 0 and e["next"] > clock.time() + 600 and counts(w)[MISSING] == 1
    assert w.state == "waiting" and not status_while_running(db, tmp)["complete"]
    # Later staat hij er wel: dan komt hij gewoon in de zoekdatabase
    srv.heads["b00@spot.net"] = ["X-XML: " + _xml("Kustlijn 2026", "Over een vuurtoren op een eiland.")]
    assert later(clock, w, 0.3)
    assert w.state == "done" and not w.waiting and mids(search(client_for(tmp), "vuurtoren")) == ["b00@spot.net"]
    w.close()


def test_a_new_spot_that_stays_away_counts_as_missing_after_a_day(world, clock):
    db, srv, tmp = world
    w = worker(tmp)
    assert settle(w)
    more(db, srv, "b", 1, age=120, art=5000, on_server=False)
    assert new_round(db, w) and apart(w, db, "b00")
    # Opnieuw gevraagd en nog steeds niet: zolang de spot jonger is dan een dag blijft hij apart staan
    assert later(clock, w, 23.5)
    e = apart(w, db, "b00")
    assert e["tries"] >= 5 and counts(w)[MISSING] == 1 and w.state == "waiting"
    # De laatste poging valt als de spot een dag oud is: dan telt "bestaat niet" wel
    born = db.get_spot("b00@spot.net")["id"] >> descindex.ID_BITS
    assert e["next"] <= born + descindex.FRESH
    assert later(clock, w, 1)
    assert w.state == "done" and not w.waiting and counts(w)[MISSING] == 2
    w.close()


def test_another_usenet_server_is_asked_everything_again(twenty):
    db, srv, tmp = twenty
    good = dict(srv.heads)
    srv.head_replies = fault()
    w = worker(tmp)
    assert settle(w) and len(w.waiting) == 15
    other = FakeNNTPServer("free.pt", [], good, {})
    try:
        db.save_settings({"nntp_host": "localhost", "nntp_port": other.port})
        assert settle(w)   # niet wachten tot ze aan de beurt zijn: de nieuwe server krijgt ze meteen gevraagd
        assert counts(w) == {INDEXED: 20} and not w.waiting and w.state == "done"
    finally:
        w.close()
        other.close()


def test_unreadable_waiting_list_is_ignored(world):
    db, srv, tmp = world
    st = Store(tmp / descindex.FILE_NAME)
    st.put("waiting", {"host": "127.0.0.1", "spots": {"abc": "kapot"}})
    st.close()
    w = worker(tmp)
    assert w.waiting == {} and settle(w) and w.state == "done"
    w.close()


def test_a_spot_that_leaves_the_period_no_longer_waits(world, monkeypatch):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.5)
    db.save_settings({"desc_days": 365})
    srv.hang = {"a5@spot.net"}   # 200 dagen oud
    w = worker(tmp)
    assert settle(w) and apart(w, db, "a5") and w.state == "waiting"
    db.save_settings({"desc_days": 90})   # nu valt hij buiten de periode
    assert settle(w)
    assert not w.waiting and w.state == "done" and status_while_running(db, tmp)["complete"]
    w.close()


def sqlite_work(w: Worker, steps: int) -> tuple[int, list[float]]:
    """Zoveel stappen van het ophaalproces. Geeft het rekenwerk in de database (stappen van SQLite) en hoe lang
    het ophaalproces na elke stap wil wachten."""
    n, waits = [0], []

    def tick():
        n[0] += 1

    w.store.c.set_progress_handler(tick, 1)
    try:
        for _ in range(steps):
            waits.append(w.step())
    finally:
        w.store.c.set_progress_handler(None, 0)
    return n[0], waits


def kustlijn(db: DB, srv: FakeNNTPServer, mid: str, word: str, age_days: int, art: int):
    """Een spot erbij in de gewone database, met een omschrijving op de server."""
    add(db, [(mid, f"Kustlijn {mid}", None, age_days, "films")], art=art)
    srv.heads[f"{mid}@spot.net"] = ["X-XML: " + _xml(f"Kustlijn {mid}", f"Over een {word} op een eiland.")]


def test_at_rest_the_spots_are_not_gone_through_again(world):
    """Is alles verwerkt, dan loopt het ophaalproces niet elke halve minuut alle spots opnieuw na. Tot en met
    10.1 deed het dat wel: bij een paar miljoen spots bleef het in rust rekentijd gebruiken."""
    db, srv, tmp = world
    many = 3000
    add(db, [(f"m{i}", f"Veel {i}", None, 2 + i % 60, "films") for i in range(many)], art=20000)
    w = worker(tmp)
    with w.store.c:   # alsof die allemaal al verwerkt zijn
        w.store.c.execute(f"INSERT INTO done SELECT id, {EMPTY} FROM m.spots WHERE messageid LIKE 'm%'")
    assert settle(w) and w.state == "done" and counts(w)[EMPTY] > many
    w.counted_at -= 1000     # ook het tellen voor de voortgang (tijdens een ronde om de vijf minuten) blijft uit
    work, waits = sqlite_work(w, 5)
    assert waits == [30.0] * 5 and w.state == "done"
    assert work < many / 2   # op 10.1: bij elke stap alle spots, samen ruim honderd keer zoveel
    assert w.progress()["total"] == many + 6 and w.progress()["empty"] == many + 1   # geteld aan het eind van de ronde
    # ...en het blijft de voortgang melden (de interface ziet daaraan dat het proces loopt)
    w.last_written = 0.0
    before = w.store.get("progress")["at"]
    time.sleep(1.1)
    w.step()
    assert w.store.get("progress")["at"] > before and w.store.get("progress")["state"] == "done"
    w.close()


def test_after_resting_a_new_round_still_comes(world, clock):
    """In rust wordt er niets meer nagelopen, maar een nieuwe ronde komt er nog steeds: na het gewone ophalen,
    bij een langere periode, en ook zonder dat om de zes uur."""
    db, srv, tmp = world
    w = worker(tmp)
    assert settle(w) and w.state == "done"
    assert sqlite_work(w, 3)[1] == [30.0] * 3
    c = client_for(tmp)
    # na het gewone ophalen
    kustlijn(db, srv, "b1", "vuurtoren", 0, 5000)
    assert new_round(db, w) and mids(search(c, "vuurtoren")) == ["b1@spot.net"]
    assert sqlite_work(w, 3)[1] == [30.0] * 3
    # een langere periode: de oudere spots komen erbij
    assert mids(search(c, "krant")) == []
    db.save_settings({"desc_days": 365})
    assert settle(w) and mids(search(c, "krant")) == ["a5@spot.net"]
    assert sqlite_work(w, 3)[1] == [30.0] * 3
    # Een oudere spot die er zonder ophalen bij komt (in het echt gebeurt dat niet): die wacht op de ronde die
    # er om de zes uur toch komt
    kustlijn(db, srv, "b2", "zeehond", 10, 6000)
    assert sqlite_work(w, 3)[1] == [30.0] * 3 and mids(search(c, "zeehond")) == []
    assert later(clock, w, 5.5) and mids(search(c, "zeehond")) == []
    assert later(clock, w, 1) and mids(search(c, "zeehond")) == ["b2@spot.net"]
    assert w.state == "done" and sqlite_work(w, 3)[1] == [30.0] * 3
    w.close()


def test_spots_that_come_in_while_the_sync_is_still_busy_follow_at_once(world):
    """Tijdens het aanvullen haalt het gewone ophalen tussendoor nieuwe spots op, zonder dat het klaar is. Die
    komen er meteen bij, met één ronde. Tot en met 10.1 lukte dat alleen als de vorige ronde niets te doen had."""
    db, srv, tmp = world
    w = worker(tmp)
    assert settle(w) and w.state == "done"
    srv.commands.clear()
    kustlijn(db, srv, "b1", "vuurtoren", 0, 5000)
    assert settle(w) and w.state == "done"
    assert [cmd for cmd in srv.commands if cmd.upper().startswith("HEAD")] == ["HEAD <b1@spot.net>"]
    assert mids(search(client_for(tmp), "vuurtoren")) == ["b1@spot.net"]
    work, waits = sqlite_work(w, 5)   # daarna weer rust: geen ronde na ronde
    assert waits == [30.0] * 5 and work < 1500
    # Ook als zo'n spot nog niet bij de provider staat (hij staat dan apart): één ronde, daarna rust
    add(db, [("b2", "Kustlijn b2", None, 0, "films")], art=5001)
    assert settle(w) and w.state == "waiting" and apart(w, db, "b2")
    assert sqlite_work(w, 5)[1] == [30.0] * 5
    w.close()


def test_percentage_is_never_100_before_it_is_done(tmp_path):
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "news.example", "nntp_user": "u", "desc_search": True})
    st = Store(tmp_path / descindex.FILE_NAME)
    st.put("progress", {"state": "waiting", "total": 7500, "indexed": 7499, "missing": 0, "empty": 0, "waiting": 1})
    st.close()
    out = status_while_running(db, tmp_path)
    assert out["pct"] == 99.9 and not out["complete"] and out["done"] == 7499
    st = Store(tmp_path / descindex.FILE_NAME)
    st.put("progress", {"state": "running", "total": 3, "indexed": 2, "missing": 0, "empty": 0})
    st.close()
    assert status_while_running(db, tmp_path)["pct"] == 66.6   # naar beneden, niet 66,7
    st = Store(tmp_path / descindex.FILE_NAME)
    st.put("progress", {"state": "done", "total": 7500, "indexed": 7400, "missing": 90, "empty": 10})
    st.close()
    out = status_while_running(db, tmp_path)
    assert out["pct"] == 100.0 and out["complete"]
