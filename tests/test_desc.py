"""Zoeken in omschrijvingen (9.3b1): aparte zoekdatabase, ophalen van de omschrijvingen en zoeken.

Alle spots hier zijn verzonnen; de nep-server (fake_nntp) geeft hun koppen met de Spotnet-XML.
"""
import json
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

        def downloader(self):  # het gekozen downloadprogramma (sinds 9.5: SABnzbd of NZBGet)
            return self

        def queue(self):  # noqa: F811 - nep-SABnzbd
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


# --- een spot waarbij de server niet antwoordt (sinds 9.6.3) ---

def steps_until_done(w: Worker, steps: int = 100) -> bool:
    """Stappen tot de ronde klaar is. Het wachten na een fout (backoff) slaan we hier over."""
    for _ in range(steps):
        w.backoff = 0.0
        w.step()
        if w.state == "done":
            return True
    return False


def new_round(db: DB, w: Worker):
    """Zoals na het gewone ophalen: het ophaalproces begint een nieuwe ronde bij de nieuwste spot."""
    last = int((db.runtime_get("sync") or {}).get("last_run") or 0)
    db.runtime_set("sync", {"running": False, "last_run": max(int(time.time()), last) + 1})
    w.step()                       # ziet het nieuwe ophalen: de ronde begint opnieuw
    w.step()                       # opruimen en tellen
    assert w.state == "running"


def counts(w: Worker) -> dict:
    return w.store.counts(0)


def test_a_spot_the_server_never_answers_does_not_stop_the_rest(world, monkeypatch):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.3)
    srv.hang = {"a3@spot.net"}   # de server blijft stil op deze ene spot, ook bij elke volgende poging
    w = Worker(str(tmp / "spots.db"), str(tmp / descindex.FILE_NAME))
    assert steps_until_done(w)
    # De rest is gewoon opgehaald, ook de oudere spot na a3; a3 zelf wordt deze ronde overgeslagen
    assert counts(w) == {descindex.INDEXED: 3, descindex.MISSING: 1, descindex.EMPTY: 1, descindex.WITHDRAWN: 1}
    c = client_for(tmp)
    assert mids(search(c, "polder")) == ["a4@spot.net"]
    # De volgende ronde probeert a3 nog eens; geeft hij weer niets, dan telt hij als niet beschikbaar
    new_round(db, w)
    assert steps_until_done(w)
    assert counts(w)[descindex.MISSING] == 2 and w.careful_low is None
    st = c.get("/api/desc").json()
    assert st["complete"] and st["missing"] == 2
    w.close()


def test_a_server_that_is_down_skips_nothing(world, monkeypatch):
    db, srv, tmp = world
    monkeypatch.setattr(descindex, "TIMEOUT", 0.2)
    srv.hang_seconds = 1.0
    srv.hang = {f"{mid}@spot.net" for mid, *_ in SPOTS}   # alles blijft stil: dat ligt aan de verbinding
    w = Worker(str(tmp / "spots.db"), str(tmp / descindex.FILE_NAME))
    assert not steps_until_done(w, steps=6)
    assert w.state == "error" and counts(w) == {} and not w.fails
    # Werkt de server weer, dan komt alles gewoon binnen: er is niets overgeslagen of als ontbrekend onthouden
    srv.hang = set()
    assert steps_until_done(w)
    assert counts(w) == {descindex.INDEXED: 4, descindex.MISSING: 1, descindex.EMPTY: 1, descindex.WITHDRAWN: 1}
    w.close()


def test_an_odd_answer_for_one_spot_does_not_stop_the_rest(world):
    db, srv, tmp = world
    srv.head_replies = {"a2@spot.net": b"503 backend timeout"}
    w = Worker(str(tmp / "spots.db"), str(tmp / descindex.FILE_NAME))
    assert steps_until_done(w)
    assert counts(w) == {descindex.INDEXED: 3, descindex.MISSING: 1, descindex.EMPTY: 1, descindex.WITHDRAWN: 1}
    new_round(db, w)
    assert steps_until_done(w)
    assert counts(w)[descindex.MISSING] == 2
    w.close()


def test_an_odd_answer_for_everything_is_a_server_problem(world):
    db, srv, tmp = world
    srv.head_replies = {f"{mid}@spot.net": b"503 backend timeout" for mid, *_ in SPOTS}
    w = run_worker(tmp)
    assert w.state == "error" and "503" in w.error and counts(w) == {}
    w.close()


def test_one_odd_answer_in_a_large_batch_is_skipped_at_once(world):
    db, srv, tmp = world
    # Veel spots in één portie, waarvan er één een vreemd antwoord krijgt: de rest gaat gewoon door
    many = [(f"m{i}", f"Kustfilm {i} 1080p", f"Film nummer {i} over de kust.", 10, "films") for i in range(30)]
    for mid, title, desc, *_ in many:
        xml = _xml(title, desc)
        srv.heads[f"{mid}@spot.net"] = ["Subject: " + title, "X-XML: " + xml]
    add(db, many, art=3000)
    srv.head_replies = {"m7@spot.net": b"503 backend timeout"}
    w = Worker(str(tmp / "spots.db"), str(tmp / descindex.FILE_NAME))
    assert steps_until_done(w)
    assert counts(w)[descindex.INDEXED] == 4 + 29 and w.careful_low is None and w.fails
    w.close()
