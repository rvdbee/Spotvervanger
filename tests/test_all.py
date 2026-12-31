import json
import os
import sqlite3
import sys
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp.releases import parse_release, Prefs, score
from spotapp import spotnet
from spotapp.spotnet import parse_xover_header, special_zip, unspecial_zip, parse_spot_xml
from spotapp.db import DB
from spotapp.service import SpotService
from spotapp.series import build_show, all_seasons_plan
from spotapp.app import create_app
from spotapp.demo import seed

from fake_nntp import FakeNNTPServer

# De TestClient spreekt de app aan als 'testserver'; de adrescontrole moet die naam toelaten.
os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")


# ---------- releases ----------
@pytest.mark.parametrize("title,name,kind,season,episode,pack", [
    ("The.Last.of.Us.S02E03.1080p.WEB-DL", "The Last of Us", "serie", 2, 3, False),
    ("Slow Horses S01-S04 1080p NLsubs", "Slow Horses", "serie", 1, None, True),
    ("Friends Seizoen 3 DVDRip", "Friends", "serie", 3, None, True),
    ("Breaking Bad 2x05 720p", "Breaking Bad", "serie", 2, 5, False),
    ("Severance.S02.COMPLETE.2160p", "Severance", "serie", 2, None, True),
    ("Whalefall (2026) - 2160p H265 - HDR10 - Dolby Vision - NLsub", "Whalefall", "film", None, None, False),
    ("2012.2009.1080p.BluRay", "2012", "film", None, None, False),
])
def test_parse_release(title, name, kind, season, episode, pack):
    r = parse_release(title)
    assert (r.name, r.kind, r.season, r.episode, r.is_pack) == (name, kind, season, episode, pack)


def test_whalefall_variants_share_key():
    keys = {parse_release(t).key for t in [
        "Whalefall (2026) - 1080p H265 - HDR10 - Dolby Vision - 768 kb/s Dolby Atmos - NLsub",
        "Whalefall.2026.2160p.AMZN.WEB-DL.DDP5.1.HDR10.H.265-GP-M-NLsubs-Retail-Multi",
        "Whalefall.2026.HDR.2160P.WEB.H265-POKE"]}
    assert keys == {"whalefall"}


def test_score_prefers_2160_nlsub():
    p = Prefs(resolution=2160)
    a = score(parse_release("X.2026.2160p.WEB-DL.H265.NLsubs"), p)
    b = score(parse_release("X.2026.1080p.WEB-DL.H264.NLsubs"), p)
    c = score(parse_release("X.2026.2160p.WEB-DL.H265"), p)
    d = score(parse_release("X.2026.3D.1080p"), p)
    assert a > b and a > c and b > d


# ---------- spotnet ----------
@pytest.mark.parametrize("title,want", [
    ("Whalefall (2026) - 2160p H265 - HDR10 - Dolby Vision - NLsub",
     {"resolution": 2160, "codec": "x265", "hdr": "dv", "nlsub": True}),
    ("Show.S01E02.1080i.BDRip.AVC.DTS-HD.DUTCH.PROPER",
     {"resolution": 1080, "source": "bluray", "codec": "x264", "audio": "dts-hd", "dutch": True, "tags": ["proper"]}),
    ("Film 2019 4K WEB DL AV1 HDR10+ DD+ NL ondertiteling", {"resolution": 2160, "source": "web-dl", "codec": "av1",
                                                             "hdr": "hdr10+", "audio": "ddp", "nlsub": True}),
    ("Film.2020.WEB.HEVC.HDR.Atmos.3D", {"source": "webrip", "codec": "x265", "hdr": "hdr", "audio": "atmos", "is_3d": True}),
    ("Oude.Film.1999.DVDRip.XviD.COMPLETE", {"resolution": 480, "source": "dvd", "tags": ["complete-disc"]}),
    ("Serie Complete Collection 720p HDTV TrueHD Vlaams", {"resolution": 720, "source": "hdtv", "audio": "truehd",
                                                         "dutch": True}),
])
def test_quality_is_recognised_and_stored_compactly(title, want):
    """Sinds 9.6.1 staan de patronen voor de kwaliteit vooraf klaar en bewaart DB._row de velden rechtstreeks
    (vars) in plaats van via een diepe kopie (to_dict): sneller bij het ophalen, zelfde uitkomst. Wat in de database
    komt, is precies wat de oude weg opleverde."""
    from spotapp.db import _compact_rel
    r = parse_release(title)
    compact = _compact_rel(r.to_dict())
    assert compact == want
    row = DB._row(spotnet.SpotHeader(messageid="m@x", title=title, hcat=0, subcats={"a": [9]}, poster="P", artnum=1,
                                     stamp=1700000000, size=1), spotnet.genre_of)
    assert row[-1] == json.dumps(compact, separators=(",", ":"))
    assert r.tags == want.get("tags", [])            # vars geeft de lijst zelf door: die blijft ongemoeid


def test_release_patterns_are_compiled_once():
    """parse_release loopt bij het ophalen over elke titel. Een los re.search met een tekst zoekt het patroon elke
    keer opnieuw op: alle patronen staan daarom bovenaan het bestand."""
    import re as _re
    from spotapp import releases
    src = open(releases.__file__, encoding="utf-8").read()
    assert not _re.search(r"\bre\.(search|sub|match|fullmatch|findall|split|finditer)\(", src)


def test_parse_xover_header():
    h = parse_xover_header("The.Last.of.Us.S02E03.2160p | tvtag", "Bart <abc-sdef@17a09b04c01d07z01.4500000000.99.1700000000.0.SIG>",
                           "Tue, 01 Dec 2026 10:00:00 +0000", "<x1@spot.net>", 12)
    assert h.hcat == 0 and h.subcats == {"a": [9], "b": [4], "c": [1], "d": [7], "z": [1]}
    assert h.category == "series" and h.size == 4500000000 and h.poster == "Bart" and h.tag == "tvtag"
    assert h.messageid == "x1@spot.net" and h.stamp > 1700000000


def test_categories():
    cat = spotnet.categorize
    assert cat(0, {"z": [0], "d": [7]}) == "films"
    assert cat(0, {"z": [3]}) == "erotiek"
    assert cat(0, {"d": [23]}) == "erotiek"
    assert cat(0, {"z": [2]}) == "boeken"
    assert cat(1, {}) == "muziek"
    # Erotisch genre wint, ook als de afzender er 'film' bij zette (zoals in Spotweb issue 306)
    assert cat(0, {"a": [9], "b": [3], "c": [0], "d": [75], "z": [3, 0]}) == "erotiek"
    assert cat(0, {"z": [0], "d": [75]}) == "erotiek" and cat(0, {"z": [1], "d": [89]}) == "erotiek"
    # Genres 27-71 zijn geen erotiek: Aziatisch, Anime en boekgenres
    assert cat(0, {"z": [0], "d": [28]}) == "films"
    assert cat(0, {"z": [1], "d": [29]}) == "series"
    assert cat(0, {"z": [2], "d": [48, 50]}) == "boeken"
    assert cat(0, {"z": [0], "d": [41, 54]}) == "films"
    # Oude spots zonder type
    assert cat(0, {"a": [5]}) == "boeken" and cat(0, {"b": [4]}) == "series" and cat(0, {"d": [11]}) == "series"
    assert cat(0, {"a": [9], "d": [7]}) == "films"
    assert spotnet.genre_of(0, {"d": [29, 75]}) == "Anime, Hetero"
    assert spotnet.genre_of(0, {"d": [48]}) == "Roman"


def test_zip_roundtrip():
    data = b"<nzb>\r\n=\x00 abc " * 50
    enc = special_zip(data)
    assert b"\n" not in enc and b"\r" not in enc
    assert unspecial_zip(enc) == data


def test_parse_spot_xml():
    xml = ("<Spotnet><Posting><Key>7</Key><Created>1700000000</Created><Poster>Bart</Poster><Title>Film & zo</Title>"
           "<Description>Mooi[br]verhaal</Description><Size>123</Size><Category>01<Sub>01a09</Sub><Sub>01d07</Sub></Category>"
           "<NZB><Segment>n1@spot.net</Segment><Segment>n2@spot.net</Segment></NZB></Posting></Spotnet>")
    s = parse_spot_xml(xml)
    assert s.title == "Film & zo" and s.description == "Mooi\nverhaal" and s.hcat == 0
    assert s.subcats == {"a": [9], "d": [7]} and s.nzb_segments == ["n1@spot.net", "n2@spot.net"]


# ---------- end-to-end met nep-server en nep-SAB ----------
NZB = b'<?xml version="1.0"?>\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"><file subject="test"></file></nzb>\n'


@pytest.fixture
def env(tmp_path):
    now = time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime())
    eps = [("Show.S01E01.2160p.WEB-DL.NLsubs", "e1"), ("Show.S01E02.2160p.WEB-DL.NLsubs", "e2"),
           ("Show.S01E02.1080p.WEB", "e2b"), ("Show.S01E03.2160p.WEB-DL.NLsubs", "e3"),
           ("Show.S02E01.2160p.WEB-DL.NLsubs", "f1"), ("Whalefall.2026.2160p.WEB.NLsubs", "w1"),
           ("Whalefall.2026.1080p.WEB", "w2")]
    overview, heads, bodies = [], {}, {}
    enc = special_zip(NZB)
    for i, (t, mid) in enumerate(eps, start=100):
        z = 1 if t.startswith("Show") else 0
        overview.append({"num": i, "subject": t, "from": f"Bart <k@17a09d07z0{z}.1000.1.1700000000.0.S>", "date": now, "mid": f"{mid}@spot.net"})
        xml = (f"<Spotnet><Posting><Title>{t}</Title><Category>01<Sub>01a09</Sub></Category>"
               f"<NZB><Segment>{mid}-nzb@spot.net</Segment></NZB></Posting></Spotnet>")
        heads[f"{mid}@spot.net"] = ["Subject: " + t, "X-XML: " + xml[:60], "X-XML: " + xml[60:]]
        bodies[f"{mid}-nzb@spot.net"] = enc
    srv = FakeNNTPServer("free.pt", overview, heads, bodies)

    sab_calls = []

    def sab_handler(req: httpx.Request):
        mode = req.url.params.get("mode")
        if req.url.params.get("apikey") != "KEY":
            return httpx.Response(200, json={"status": False, "error": "API Key Incorrect"})
        if mode == "addfile":
            sab_calls.append({"name": req.url.params.get("nzbname"), "cat": req.url.params.get("cat"), "body": req.content})
            return httpx.Response(200, json={"status": True, "nzo_ids": [f"SABnzbd_nzo_{len(sab_calls)}"]})
        if mode == "version":
            return httpx.Response(200, json={"version": "4.4.0"})
        if mode == "get_cats":
            return httpx.Response(200, json={"categories": ["*", "movies", "tv"]})
        if mode == "queue":
            return httpx.Response(200, json={"queue": {"speed": "10 M", "timeleft": "0:01:00", "slots": []}})
        return httpx.Response(400)

    db = DB(tmp_path / "t.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "sab_apikey": "KEY", "sab_url": "http://sab.local:8080"})
    svc = SpotService(db, tmp_path / "cache", sab_transport=httpx.MockTransport(sab_handler))
    app = create_app(db_path=str(tmp_path / "t.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    client = TestClient(app)
    yield client, svc, sab_calls
    srv.close()


def test_full_flow(env):
    client, svc, sab_calls = env
    assert svc.sync() == 7, svc.status.message
    st = client.get("/api/status").json()
    assert st["counts"]["series"] == 5 and st["counts"]["films"] == 2

    # Varianten samengevoegd: Whalefall 1 regel, 2160p NLsubs bovenaan
    films = client.get("/api/spots?category=films").json()
    assert len(films["groups"]) == 1 and films["groups"][0]["count"] == 2
    assert films["groups"][0]["variants"][0]["messageid"] == "w1@spot.net"

    # Eén aflevering versturen -> suggestie voor rest van seizoen
    r = client.post("/api/send", json={"messageids": ["e1@spot.net"]}).json()
    assert r["sent"] == 1 and sab_calls[0]["body"].count(NZB) == 1 and sab_calls[0]["cat"] == "tv"
    sug = r["suggestion"]
    assert sug["season"] == 1 and sug["season_count"] == 2 and sug["other_seasons"] == ["S02"]

    # Seriedetail
    show = client.get("/api/series/show").json()
    assert [s["season"] for s in show["seasons"]] == [1, 2]
    s1 = show["seasons"][0]
    assert s1["plan"] == ["e1@spot.net", "e2@spot.net", "e3@spot.net"]  # beste versie van E02
    assert s1["episodes"][0]["downloaded"]

    # Rest van het seizoen: e1 is al verstuurd, dus alleen e2 en e3
    r = client.post("/api/send/season", json={"namekey": "show", "season": 1}).json()
    assert r["sent"] == 2
    # Alle seizoenen: alleen S02E01 is nog over
    r = client.post("/api/send/season", json={"namekey": "show"}).json()
    assert r["sent"] == 1 and len(sab_calls) == 4

    # Al verstuurd verbergen
    left = client.get("/api/spots?category=series&hide_dl=true&group=false").json()
    assert [g["variants"][0]["messageid"] for g in left["groups"]] == ["e2b@spot.net"]
    assert client.get("/api/test/sab").json()["ok"]
    assert client.get("/api/test/nntp").json()["ok"]
    # Instellingen: geheimen gemaskeerd
    assert client.get("/api/settings").json()["sab_apikey"] == "••••••••"


def test_sending_a_season_skips_the_suggestion(env, monkeypatch):
    """Na één aflevering stelt de app de rest van het seizoen voor. Bij een heel seizoen (of alle seizoenen) hoeft dat
    niet: het antwoord heeft dan geen voorstel, en het wordt sinds 9.6.1 ook niet meer eerst uitgerekend (bij een
    serie met één seizoen liep dat voor elke aflevering de hele downloadlijst af)."""
    from spotapp import app as appmod
    client, svc, sab_calls = env
    assert svc.sync() == 7, svc.status.message
    calls = []
    real = appmod.season_suggestion
    monkeypatch.setattr(appmod, "season_suggestion", lambda *a, **kw: calls.append(1) or real(*a, **kw))
    r = client.post("/api/send/season", json={"namekey": "show", "season": 1}).json()
    assert r["sent"] == 3 and r["suggestion"] is None and calls == []
    r = client.post("/api/send/season", json={"namekey": "show"}).json()
    assert r["sent"] == 1 and r["suggestion"] is None and calls == [] and len(sab_calls) == 4
    r = client.post("/api/send/season", json={"namekey": "show"}).json()
    assert r["sent"] == 0 and calls == []                       # alles is al verstuurd
    # een losse versie versturen: daar blijft het voorstel (hier is niets meer over, maar er wordt wel naar gekeken)
    r = client.post("/api/send", json={"messageids": ["e2b@spot.net"]}).json()
    assert r["sent"] == 1 and calls == [1]


def test_incremental_sync(env):
    client, svc, _ = env
    svc.sync()
    assert svc.sync() == 0  # niets nieuws


def test_clear_history(env, tmp_path):
    """Geschiedenis wissen (sinds 9.1): alles of één categorie, samen met de bewaarde NZB-bestanden."""
    client, svc, _ = env
    svc.sync()
    assert client.post("/api/send", json={"messageids": ["e1@spot.net", "e2@spot.net", "w1@spot.net"]}).json()["sent"] == 3
    h = client.get("/api/history").json()
    assert h["counts"] == {"series": 2, "films": 1} and {i["category"] for i in h["items"]} == {"series", "films"}
    assert len(list((tmp_path / "cache").glob("*.nzb"))) == 3
    assert client.post("/api/history/clear", json={"category": "iets"}).status_code == 400
    r = client.post("/api/history/clear", json={"category": "series"}).json()
    assert r == {"deleted": 2, "counts": {"films": 1}} and list((tmp_path / "cache").glob("*.nzb")) == []
    show = client.get("/api/series/show").json()
    assert not show["seasons"][0]["episodes"][0]["downloaded"]  # de app weet niet meer wat er verstuurd is
    films = client.get("/api/spots?category=films&hide_dl=true&group=false").json()["groups"]
    assert [g["variants"][0]["messageid"] for g in films] == ["w2@spot.net"]  # films blijven staan
    r = client.post("/api/history/clear", json={}).json()
    assert r == {"deleted": 1, "counts": {}} and client.get("/api/history").json()["items"] == []
    assert client.post("/api/send", json={"messageids": ["e1@spot.net"]}).json()["sent"] == 1  # kan opnieuw


def test_history_category_for_older_database(env, tmp_path):
    """Een database van voor 9.1 krijgt de categorie bij de geschiedenis erbij, ingevuld vanuit de spots."""
    client, svc, _ = env
    svc.sync()
    client.post("/api/send", json={"messageids": ["e1@spot.net", "w1@spot.net"]})
    with sqlite3.connect(tmp_path / "t.db") as c:
        c.execute("ALTER TABLE downloads DROP COLUMN category")
    db = DB(tmp_path / "t.db")
    assert db.history_counts() == {"series": 1, "films": 1}


def test_windows_integration_elsewhere(tmp_path):
    """Op andere systemen (en in de demo) is er geen snelkoppeling; de knoppen staan dan niet in beeld."""
    app = create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    info = c.get("/api/windows").json()
    assert info["available"] is False and info["shortcut"] == "none"
    assert c.post("/api/windows/shortcut").status_code == 404
    assert c.delete("/api/windows/shortcut").status_code == 404


@pytest.mark.skipif(sys.platform != "win32", reason="alleen onder Windows")
def test_shortcut_on_windows(tmp_path):
    from spotapp import winshortcut
    root, desk, other = tmp_path / "Spotvervanger", tmp_path / "Bureaublad", tmp_path / "Ander"
    for d in (root, desk, other):
        d.mkdir()
        (d / "start.bat").write_text("@echo off\r\n")
    assert winshortcut.desktop().is_dir()
    assert winshortcut.state(root, desk) == "none"
    lnk = winshortcut.create(root, desk)
    assert lnk == desk / "Spotvervanger.lnk" and lnk.is_file()
    assert (root / "spotvervanger.ico").read_bytes() == winshortcut.ICON_SOURCE.read_bytes()
    assert winshortcut.state(root, desk) == "ours" and winshortcut.create(root, desk) == lnk  # opnieuw goed zetten
    assert winshortcut.state(other, desk) == "foreign"  # die van iemand anders blijft staan
    for fn in (winshortcut.create, winshortcut.remove):
        with pytest.raises(winshortcut.ShortcutError):
            fn(other, desk)
    assert lnk.is_file() and winshortcut.remove(root, desk) and not lnk.exists()
    assert winshortcut.remove(root, desk) is False
    (root / "start.bat").unlink()
    with pytest.raises(winshortcut.ShortcutError):
        winshortcut.create(root, desk)


def test_wrong_password(env, tmp_path):
    client, svc, _ = env
    svc.db.save_settings({"nntp_pass": "fout"})
    assert svc.sync() == 0 and "Inloggen mislukt" in svc.status.error


def test_season_pack_preferred():
    p = Prefs(resolution=1080)
    mk = lambda mid, t, **kw: {"messageid": mid, "title": t, "namekey": "x", "name": "X", "stamp": 1, "size": 0,
                               "rel": parse_release(t).to_dict(), **{k: v for k, v in parse_release(t).to_dict().items()
                                                                     if k in ("season", "episode", "season_end", "episode_end", "is_pack")}}
    spots = [mk("a", "X.S01E01.1080p.WEB-DL"), mk("b", "X.S01E02.1080p.WEB-DL"), mk("p", "X.S01.1080p.WEB-DL.NLsubs"),
             mk("m", "X.S01-S03.720p")]
    show = build_show(spots, p)
    assert show["seasons"][0]["plan"] == ["p"] and show["seasons"][0]["plan_kind"] == "pakket"
    assert all_seasons_plan(show, p) == ["m"]


def test_demo(tmp_path):
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path), start_scheduler=False)
    app.state.svc.demo = True  # zoals create_app(demo=True): dan gaat er niets naar SABnzbd
    n = seed(app.state.db)
    assert n > 100
    c = TestClient(app)
    shows = c.get("/api/series").json()["shows"]
    assert {"Dijkwachters", "Kantoortuin"} <= {s["name"] for s in shows}
    sev = c.get("/api/series/kantoortuin").json()
    assert sev["seasons"][0]["missing"] == [4]
    g = [x for x in c.get("/api/spots?q=diepzee").json()["groups"]]
    assert len(g) == 1 and g[0]["count"] == 7 and g[0]["variants"][0]["resolution"] == 2160
    mid = sev["seasons"][0]["episodes"][0]["best"]["messageid"]
    r = c.post("/api/send", json={"messageids": [mid]}).json()
    assert r["sent"] == 1 and r["suggestion"]["season_label"] == "S01"


def _mk_server(n, newest_offset_days=0):
    """n spots, artikel i is (n - i) dagen oud."""
    ov = []
    for i in range(1, n + 1):
        t = time.gmtime(time.time() - (n - i + newest_offset_days) * 86400)
        ov.append({"num": i, "subject": f"Flikken.Maastricht.S{1 + i // 10:02d}E{i % 10 + 1:02d}.1080p" if i % 2 else f"Film.Nummer.{i}.2020.1080p",
                   "from": f"P <k@17a09d07z0{i % 2}.1000.1.1700000000.0.S>",
                   "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", t), "mid": f"m{i}@spot.net"})
    return FakeNNTPServer("free.pt", ov, {}, {})


def _svc(tmp_path, srv, **settings):
    db = DB(tmp_path / "b.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", **settings})
    return SpotService(db, tmp_path / "cache"), db


def test_backfill_all_history(tmp_path):
    srv = _mk_server(95)
    svc, db = _svc(tmp_path, srv)
    assert svc.sync(chunk=10) == 95  # alles, ook 94 dagen oud
    assert db.count() == 95
    srv.overview.append({"num": 96, "subject": "Nieuw.2026.2160p", "from": "P <k@17a09d07z00.1.1.1.0.S>",
                         "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime()), "mid": "m96@spot.net"})
    assert svc.sync(chunk=10) == 1
    srv.close()


def test_backfill_respects_days_and_resumes(tmp_path):
    srv = _mk_server(95)
    svc, db = _svc(tmp_path, srv, history_days=30)
    svc.sync(chunk=10)
    assert 30 <= db.count() <= 41  # stopt na het blok waarin 30 dagen bereikt is
    db.save_settings({"history_days": 0})  # daarna alles: gaat verder waar hij was
    svc.sync(chunk=10)
    assert db.count() == 95
    srv.close()


def test_history_setting_changes_during_fetch(tmp_path):
    """'Geschiedenis ophalen' tijdens het ophalen korter of langer zetten werkt meteen, zonder herstart."""
    srv = _mk_server(95)
    svc, db = _svc(tmp_path, srv)  # alles
    store, calls = svc._store, []

    def shorten_after_first(*a, **kw):
        out = store(*a, **kw)
        calls.append(1)
        if len(calls) == 2:  # na het eerste blok geschiedenis: toch maar 30 dagen
            db.save_settings({"history_days": 30})
        return out
    svc._store = shorten_after_first
    svc.sync(chunk=10)
    assert 30 <= db.count() <= 41  # gestopt na het blok waarin 30 dagen bereikt is, niet alle 95
    svc._store = store
    db.save_settings({"history_days": 0})
    svc.sync(chunk=10)
    assert db.count() == 95  # langer: gaat verder waar hij was
    srv.close()


def test_migrate_old_database(tmp_path):
    """Database van versie 1 (alleen laatste 14 dagen, geen 'low'-markering) vult zich aan."""
    srv = _mk_server(50)
    svc, db = _svc(tmp_path, srv)
    svc._store(svc.nntp().connect().xover(40, 50))
    db.set_last("free.pt", 50)
    assert db.count() == 11
    svc.sync(chunk=10)
    assert db.count() == 50
    srv.close()


def test_fts_search(tmp_path):
    srv = _mk_server(40)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    assert db.fts
    hits = db.query_spots(q="flikken maastricht")
    assert len(hits) == 20 and all("Flikken" in h["title"] for h in hits)
    assert len(db.query_spots(q="flik")) == 20               # prefix
    assert len(db.query_spots(q="flikken -S02E02")) == 19    # uitsluiten
    assert len(db.query_spots(q="Flikken.Maastricht.S01")) >= 1
    # Met periode of 'alleen nieuw' (artikel i is 40 - i dagen oud; flikken = oneven nummers)
    since = int(time.time() - 10.5 * 86400)
    assert sorted(h["artnum"] for h in db.query_spots(q="flikken", since=since)) == [31, 33, 35, 37, 39]
    assert sorted(h["artnum"] for h in db.query_spots(q="flik", since=since)) == [31, 33, 35, 37, 39]
    assert sorted(h["artnum"] for h in db.query_spots(q="flikken", new_after=35)) == [37, 39]
    assert sorted(h["artnum"] for h in db.query_spots(new_after=37)) == [38, 39, 40]
    assert db.query_spots(new_after=40) == [] and db.new_counts(37)["series"] == 1
    shows = db.shows_list(q="maastricht")
    assert [r["namekey"] for r in shows] == ["flikken maastricht"]
    assert shows[0]["n"] == 20 and sum(x["eps"] for x in shows[0]["seasons"]) == 20
    # Rare invoer mag nooit een fout geven
    for q in ['"', "-", "a_b", "*", "(", "NOT", "AND OR", "é", "S01E01-E02", "h.264", "--x"]:
        db.query_spots(q=q)
    srv.close()


def test_migrate_v1_database(tmp_path):
    """Een database uit versie 1 wordt bij het opstarten omgezet, met behoud van downloads en instellingen."""
    import sqlite3
    path = tmp_path / "v1.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE spots (messageid TEXT PRIMARY KEY, artnum INTEGER DEFAULT 0, title TEXT NOT NULL, tag TEXT DEFAULT '',
            poster TEXT DEFAULT '', hcat INTEGER DEFAULT 0, category TEXT DEFAULT 'films', subcats TEXT DEFAULT '{}',
            genre TEXT DEFAULT '', size INTEGER DEFAULT 0, stamp INTEGER DEFAULT 0, name TEXT DEFAULT '', namekey TEXT DEFAULT '',
            year INTEGER, kind TEXT DEFAULT 'film', season INTEGER, season_end INTEGER, episode INTEGER, episode_end INTEGER,
            is_pack INTEGER DEFAULT 0, resolution INTEGER DEFAULT 0, rel TEXT DEFAULT '{}');
        CREATE INDEX ix_spots_stamp ON spots(stamp DESC);
        CREATE INDEX ix_spots_cat ON spots(category, stamp DESC);
        CREATE VIRTUAL TABLE spots_fts USING fts5(title, poster, tag, content='spots', content_rowid='rowid');
        CREATE TRIGGER spots_ai AFTER INSERT ON spots BEGIN
          INSERT INTO spots_fts(rowid, title, poster, tag) VALUES (new.rowid, new.title, new.poster, new.tag); END;
        CREATE TABLE downloads (messageid TEXT PRIMARY KEY, title TEXT, sent_at INTEGER, nzo_id TEXT DEFAULT '',
            namekey TEXT DEFAULT '', season INTEGER, episode INTEGER);
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE sync_state (grp TEXT PRIMARY KEY, last INTEGER DEFAULT 0);
        INSERT INTO settings VALUES ('nntp_user', '"testgebruiker"');
        INSERT INTO sync_state VALUES ('free.pt', 500);
        INSERT INTO downloads VALUES ('a@x', 'Show.S01E01', 1, 'nzo', 'show', 1, 1);
    """)
    for i, t in enumerate(["Show.S01E01.1080p", "Show.S01E02.1080p", "Film.2020.2160p.NLsubs"]):
        c.execute("INSERT INTO spots(messageid, artnum, title, poster, hcat, subcats, size, stamp) VALUES (?,?,?,?,?,?,?,?)",
                  (f"{'abc'[i]}@x", 400 + i, t, "Bart", 0, '{"a":[9],"z":[%d]}' % (0 if i == 2 else 1), 1000, 1700000000 + i))
    c.commit()
    c.close()
    db = DB(path)
    assert db.count() == 3 and db.category_counts()["series"] == 2
    assert db.settings()["nntp_user"] == "testgebruiker" and db.get_last("free.pt") == 500
    assert [s["title"] for s in db.query_spots(q="show")] == ["Show.S01E02.1080p", "Show.S01E01.1080p"]
    assert db.query_spots(q="film")[0]["nlsub"] == 1
    assert db.shows_list()[0]["downloaded"] == 1
    assert db.oldest() == (400, 1700000000)
    DB(path)  # tweede keer opstarten: niets meer te migreren
    assert db.count() == 3


def test_id_collision_and_prune(tmp_path):
    from spotapp.spotnet import genre_of
    import spotapp.db as dbmod
    db = DB(tmp_path / "c.db")
    now = int(time.time())
    orig = dbmod.spot_id
    dbmod.spot_id = lambda stamp, mid: stamp << 20  # forceer botsingen
    try:
        hs = [spotnet.SpotHeader(messageid=f"m{i}@x", title=f"Show.S01E0{i}.720p", hcat=0, subcats={"z": [1]},
                                 stamp=now, artnum=i) for i in range(1, 4)]
        assert db.add_spots(hs, genre_of) == 3
        assert db.add_spots(hs, genre_of) == 0  # dubbel: niets erbij
    finally:
        dbmod.spot_id = orig
    old = [spotnet.SpotHeader(messageid=f"o{i}@x", title=f"Show.S02E0{i}.720p", hcat=0, subcats={"z": [1]},
                              stamp=now - 400 * 86400, artnum=i) for i in range(1, 3)]
    db.add_spots(old, genre_of)
    sh = db.shows_list()[0]
    assert sh["n"] == 5 and {x["season"]: x["eps"] for x in sh["seasons"]} == {1: 3, 2: 2}
    assert db.prune(30) == 2
    sh = db.shows_list()[0]
    assert sh["n"] == 3 and {x["season"]: x["eps"] for x in sh["seasons"]} == {1: 3}
    assert db.category_counts()["series"] == 3 and len(db.query_spots(q="show")) == 3


def test_query_plans_use_order(tmp_path):
    """De lijst- en zoekquery's moeten de volgorde uit de index halen (geen sortering van alle resultaten)."""
    db = DB(tmp_path / "p.db")
    c = db.conn()
    plans = [
        "SELECT s.* FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid WHERE s.category = 'films' ORDER BY s.id DESC LIMIT 10",
        "SELECT s.* FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid WHERE s.category NOT IN ('erotiek') ORDER BY s.id DESC LIMIT 10",
        "SELECT s.* FROM spots_fts f CROSS JOIN spots s ON s.id = f.rowid LEFT JOIN downloads d ON d.messageid = s.messageid "
        "WHERE f.spots_fts MATCH '\"x\"*' AND s.category = 'films' ORDER BY f.rowid DESC LIMIT 10",
    ]
    for sql in plans:
        plan = " | ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql))
        assert "TEMP B-TREE" not in plan, plan


def test_sync_in_separate_process(tmp_path):
    srv = _mk_server(60)
    svc, db = _svc(tmp_path, srv)
    assert svc.start_sync()
    assert not svc.start_sync()  # loopt al
    assert svc.sync_status()["running"]
    svc._proc.join(timeout=60)
    st = svc.sync_status()
    assert not st["running"] and st["added"] == 60 and st["message"].startswith("Klaar"), st
    assert db.count() == 60
    svc.stop()
    srv.close()


# ---------- afbeelding, reacties, nieuw-markering (versie 3) ----------
JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 20 + b"\xff\xd9"


def _escape(data: bytes) -> bytes:
    return data.replace(b"=", b"=D").replace(b"\n", b"=C").replace(b"\r", b"=B").replace(b"\x00", b"=A")


@pytest.fixture
def env3(tmp_path):
    now = time.time()
    fmt = lambda t: time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(t))
    spots = [("Severance.S02E01.2160p.WEB-DL.NLsubs", "s1", 1), ("Whalefall.2026.2160p.WEB.NLsubs", "w1", 0)]
    overview, heads, bodies = [], {}, {}
    for i, (title, mid, z) in enumerate(spots, start=1):
        overview.append({"num": i, "subject": title, "from": f"Bart <k@17a09d07z0{z}.1000.1.1.0.S>",
                         "date": fmt(now - 3600 + i), "mid": f"{mid}@spot.net"})
        img = f"<Image Width='100' Height='150'><Segment>{mid}-img1@spot.net</Segment><Segment>{mid}-img2@spot.net</Segment></Image>" if mid == "w1" else ""
        xml = (f"<Spotnet><Posting><Title>{title}</Title><Description>Mooie film</Description>{img}"
               f"<Category>01<Sub>01a09</Sub></Category><NZB><Segment>{mid}-nzb@spot.net</Segment></NZB></Posting></Spotnet>")
        heads[f"{mid}@spot.net"] = ["Subject: " + title, "X-XML: " + xml]
        bodies[f"{mid}-nzb@spot.net"] = special_zip(NZB)
    enc = _escape(JPEG)
    bodies["w1-img1@spot.net"], bodies["w1-img2@spot.net"] = enc[:700], enc[700:]
    comments = []
    for i, (mid, ref, who, text) in enumerate([
            ("c1.8.a.b@spot.net", "w1@spot.net", "Henk", "Prima kwaliteit, NL subs kloppen."),
            ("c2.x@spot.net", "w1@spot.net", "Piet", "Geluid loopt iets achter[br]maar verder goed"),
            ("c3.9.a.b@spot.net", "w1@spot.net", "Kees", "Top!"),
            ("c4@spot.net", "onbekend@spot.net", "X", "hoort bij spot die we niet hebben"),
            ("c5@spot.net", "s1@spot.net", "Jan", "Aflevering 1 werkt")], start=500):
        comments.append({"num": i, "subject": "Re: spot", "from": f"{who} <sig@x>", "date": fmt(now - 600 + i),
                         "mid": mid, "refs": f"<{ref}>"})
        heads[mid] = [f"From: {who} <sig@x>", "Subject: Re: spot", f"References: <{ref}>",
                      f"Message-ID: <{mid}>", f"Date: {fmt(now - 600 + i)}"]
        bodies[mid] = text.encode("utf-8")
    srv = FakeNNTPServer("free.pt", overview, heads, bodies, groups={"free.usenet": comments})

    def sab_handler(req: httpx.Request):
        return httpx.Response(200, json={"status": True, "nzo_ids": ["SABnzbd_nzo_x"]})

    db = DB(tmp_path / "t3.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "sab_apikey": "KEY"})
    svc = SpotService(db, tmp_path / "nzb-cache", sab_transport=httpx.MockTransport(sab_handler))
    app = create_app(db_path=str(tmp_path / "t3.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    yield TestClient(app), svc, db, srv
    srv.close()


def test_image_from_usenet(env3):
    client, svc, db, srv = env3
    svc.sync()
    d = client.get("/api/spot/w1@spot.net").json()
    assert d["description"] == "Mooie film" and d["image"] == "/api/image/w1%40spot.net"
    r = client.get(d["image"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == JPEG
    # Tweede keer van schijf, ook als de server weg is
    srv.close()
    assert client.get(d["image"]).content == JPEG
    assert client.get("/api/spot/s1@spot.net").json().get("image") in (None, "")


def test_unsafe_links_from_spot_are_dropped(env3):
    client, svc, db, srv = env3
    svc.sync()
    srv.heads["s1@spot.net"] = ["X-XML: <Spotnet><Posting><Title>x</Title><Image>javascript:alert(1)</Image>"
                                "<Website>javascript:alert(2)</Website></Posting></Spotnet>"]
    d = client.get("/api/spot/s1@spot.net").json()
    assert d["image"] == "" and d["website"] == ""


def test_image_setting(env3):
    """Instelling voor afbeeldingen: alle, alleen van Usenet (standaard: een plaatje op een andere website ziet
    anders je IP-adres) of geen (ook niets van Usenet ophalen). De server en de CSP dwingen het af."""
    client, svc, db, srv = env3
    svc.sync()
    ext = "https://plaatjes.voorbeeld.test/spot.jpg"
    srv.heads["s1@spot.net"] = [f"X-XML: <Spotnet><Posting><Title>x</Title><Image>{ext}</Image></Posting></Spotnet>"]
    assert client.get("/api/settings").json()["images"] == "usenet"

    def mode(m):
        r = client.post("/api/settings", json={"images": m})
        assert r.status_code == 200
        return r.json()["images"]

    def csp():
        return client.get("/").headers["content-security-policy"]

    # Standaard: een plaatje van Usenet wel, een van een andere website alleen als link
    usenet_img, other = client.get("/api/spot/w1@spot.net").json(), client.get("/api/spot/s1@spot.net").json()
    assert usenet_img["image"] == "/api/image/w1%40spot.net" and "image_external" not in usenet_img
    assert other["image"] == "" and other["image_external"] == ext
    assert "img-src 'self' data:;" in csp()
    assert client.get("/api/image/w1%40spot.net").status_code == 200
    # Alle afbeeldingen: zoals voor 9.0b5
    assert mode("all") == "all"
    assert client.get("/api/spot/s1@spot.net").json()["image"] == ext
    assert "img-src 'self' data: http: https:;" in csp()
    # Geen: geen plaatje en geen link, en ook niets van Usenet (ook niet uit de cache)
    assert mode("none") == "none"
    for mid in ("w1@spot.net", "s1@spot.net"):
        d = client.get(f"/api/spot/{mid}").json()
        assert d["image"] == "" and "image_external" not in d, d
    srv.close()
    assert client.get("/api/image/w1%40spot.net").status_code == 404
    assert "img-src 'self' data:;" in csp()
    assert mode("iets") == "usenet"  # onbekende waarde: de standaard


def test_image_when_pointing_at_a_title_setting(env3):
    """Sinds 10.0b5: 'Afbeelding tonen als je een titel aanwijst'. Standaard uit, want elke afbeelding kost een vraag
    aan de Usenet-server. De pagina leest uit /api/status of het aan staat; met 'Geen afbeeldingen' staat het uit,
    wat het vinkje ook zegt. De afbeelding komt via /api/image en dus altijd van Usenet: van een spot met alleen een
    afbeelding op een andere website komt er niets, ook niet met 'Alle afbeeldingen'."""
    client, svc, db, srv = env3
    svc.sync()
    ext = "https://plaatjes.voorbeeld.test/spot.jpg"
    srv.heads["s1@spot.net"] = [f"X-XML: <Spotnet><Posting><Title>x</Title><Image>{ext}</Image></Posting></Spotnet>"]

    def save(**values):
        r = client.post("/api/settings", json=values)
        assert r.status_code == 200
        return r.json()

    def status():
        return client.get("/api/status").json()["hover_image"]

    assert client.get("/api/settings").json()["hover_image"] is False and status() is False
    saved = save(hover_image=True)
    assert saved["hover_image"] is True and saved["images"] == "usenet" and status() is True
    assert client.get("/api/image/w1%40spot.net").content == JPEG
    assert client.get("/api/image/s1%40spot.net").status_code == 404
    save(images="all")
    assert status() is True and client.get("/api/spot/s1@spot.net").json()["image"] == ext
    assert client.get("/api/image/s1%40spot.net").status_code == 404
    # Geen afbeeldingen gaat voor: het vinkje blijft bewaard, maar de pagina hoort dat het uit staat
    assert save(images="none")["hover_image"] is True and status() is False
    assert client.get("/api/image/w1%40spot.net").status_code == 404
    assert save(images="usenet")["hover_image"] is True and status() is True
    assert save(hover_image=False)["hover_image"] is False and status() is False


def test_sync_leaves_comments_alone(env3):
    """Reacties worden niet meer bij het vernieuwen opgehaald, alleen als je erom vraagt."""
    client, svc, db, srv = env3
    svc.sync()
    assert not any(cmd.upper().startswith("GROUP FREE.USENET") for cmd in srv.commands)
    assert svc.status.message.startswith("Klaar: 2 nieuwe spots")
    info = client.get("/api/comments/w1@spot.net").json()
    assert info == {"comments": [], "pending": 0, "fetched_at": 0, "complete": False}


def test_comments_on_request(env3):
    client, svc, db, srv = env3
    svc.sync()
    srv.commands.clear()
    info = client.post("/api/comments/w1@spot.net").json()
    c = info["comments"]
    assert [x["poster"] for x in c] == ["Henk", "Piet", "Kees"]
    assert [x["rating"] for x in c] == [8, 0, 9]
    assert c[1]["body"] == "Geluid loopt iets achter\nmaar verder goed"
    assert info["fetched_at"] > 0 and not info["complete"]  # spot is nog jong: later kan er meer bijkomen
    # Alleen de reacties op deze spot zijn opgehaald, de server zocht zelf (XPAT)
    assert sorted(x for x in srv.commands if x.startswith("ARTICLE")) == ["ARTICLE 500", "ARTICLE 501", "ARTICLE 502"]
    assert any(x.startswith("XPAT References 500-504 *w1@spot.net*") for x in srv.commands)
    groups = client.get("/api/spots?q=whalefall").json()["groups"]
    assert groups[0]["variants"][0]["comments"] == 3
    # Bewaard: daarna zonder server te lezen
    srv.close()
    svc.server_changed()
    again = client.get("/api/comments/w1@spot.net").json()
    assert again["comments"] == c and again["fetched_at"] == info["fetched_at"]
    assert client.get("/api/comments/s1@spot.net").json()["fetched_at"] == 0
    assert client.post("/api/comments/s1@spot.net").status_code == 502  # server weg: nette foutmelding


def test_comments_incremental(env3):
    client, svc, db, srv = env3
    svc.sync()
    assert [x["body"] for x in client.post("/api/comments/s1@spot.net").json()["comments"]] == ["Aflevering 1 werkt"]
    srv.groups["free.usenet"].append({"num": 600, "subject": "Re: spot", "from": "Nieuw <a@b>",
                                      "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime()),
                                      "mid": "c6.7.a.b.c@spot.net", "refs": "<s1@spot.net>"})
    srv.heads["c6.7.a.b.c@spot.net"] = ["From: Nieuw <a@b>", "References: <s1@spot.net>", "Message-ID: <c6.7.a.b.c@spot.net>"]
    srv.bodies["c6.7.a.b.c@spot.net"] = b"Nog een reactie"
    srv.commands.clear()
    info = client.post("/api/comments/s1@spot.net").json()
    assert [x["body"] for x in info["comments"]] == ["Aflevering 1 werkt", "Nog een reactie"]
    assert [x for x in srv.commands if x.startswith("XPAT")] == ["XPAT References 505-600 *s1@spot.net*"]  # alleen het nieuwe stuk
    assert db.comment_count(db.get_spot("s1@spot.net")["id"]) == 2
    client.post("/api/comments/s1@spot.net")
    assert db.comment_count(db.get_spot("s1@spot.net")["id"]) == 2  # niet dubbel


@pytest.mark.parametrize("disabled,used", [({"XPAT"}, "XHDR"), ({"XPAT", "XHDR"}, "XOVER"), (set(), "XPAT")])
def test_comments_without_xpat(env3, disabled, used):
    """Niet elke server kan zelf zoeken; dan de verwijzingen ophalen en zelf filteren."""
    client, svc, db, srv = env3
    svc.sync()
    srv.disabled = disabled
    srv.commands.clear()
    assert len(client.post("/api/comments/w1@spot.net").json()["comments"]) == 3
    assert any(x.startswith(used) and "500-504" in x for x in srv.commands)
    assert len(client.post("/api/comments/s1@spot.net").json()["comments"]) == 1


def test_comments_xpat_that_finds_nothing(env3):
    """Een server die XPAT wel 'kent' maar nooit iets vindt: eerst testen, dan XHDR gebruiken."""
    client, svc, db, srv = env3
    svc.sync()
    srv.empty = {"XPAT"}
    assert len(client.post("/api/comments/w1@spot.net").json()["comments"]) == 3
    assert svc._ref_mode == "xhdr"


def test_pool_reuses_and_recovers(env3):
    client, svc, db, srv = env3
    svc.sync()
    before = srv.connections
    client.get("/api/spot/w1@spot.net")
    client.post("/api/comments/w1@spot.net")
    client.get("/api/spot/s1@spot.net")
    assert srv.connections == before + 1  # één verbinding hergebruikt
    srv.drop_connections()                # server sluit inactieve verbindingen
    assert client.post("/api/comments/s1@spot.net").json()["comments"][0]["poster"] == "Jan"
    assert srv.connections == before + 2


def test_old_comment_references_are_completed(env3):
    """Verwijzingen die versie 3 al verzamelde (zonder tekst): bij ophalen aangevuld of opgeruimd."""
    client, svc, db, srv = env3
    svc.sync()
    sid = db.get_spot("s1@spot.net")["id"]
    stamp = spotnet.parse_date(srv.groups["free.usenet"][4]["date"])
    from spotapp.db import spot_id
    with db.conn() as c:
        c.executemany("INSERT INTO comments(spot_id, id, artnum, rating) VALUES (?,?,?,0)",
                      [(sid, spot_id(stamp, "c5@spot.net"), 504),   # bestaat: tekst erbij
                       (sid, 12345, 999),                           # bestaat niet (meer)
                       (sid, 67890, 500)])                          # nummer van een reactie op een andere spot
        # versie 3 bewaarde een reactie die er niet meer was als lege tekst
        c.execute("INSERT INTO comments(spot_id, id, artnum, rating, poster, body) VALUES (?, 555, 998, 0, '', '')", (sid,))
    assert db.comment_count(sid) == 4
    assert client.get("/api/comments/s1@spot.net").json()["comments"] == []
    before = client.get("/api/comments/s1@spot.net").json()
    assert before["pending"] == 3 and before["comments"] == []
    info = client.post("/api/comments/s1@spot.net").json()
    assert [(x["poster"], x["body"]) for x in info["comments"]] == [("Jan", "Aflevering 1 werkt")]
    assert info["pending"] == 0 and db.comment_count(sid) == 1


def test_purge_comments(env3):
    client, svc, db, srv = env3
    svc.sync()
    client.post("/api/comments/w1@spot.net")
    client.post("/api/comments/s1@spot.net")
    db.set_last("free.usenet", 504)  # stand van het ophalen in versie 3
    db.set_last("free.usenet:low", 500)
    assert client.post("/api/purge/comments").json() == {"deleted": 4}
    wid = db.get_spot("w1@spot.net")["id"]
    assert db.comment_count(wid) == 0 and db.comment_scan(wid) is None
    assert db.get_last("free.usenet") == 0 and db.get_last("free.usenet:low") == 0 and db.get_last("free.pt") > 0
    assert client.get("/api/comments/w1@spot.net").json()["fetched_at"] == 0
    # Daarna gewoon opnieuw op te halen; de teller klopt weer
    assert len(client.post("/api/comments/w1@spot.net").json()["comments"]) == 3
    assert db.comment_count(wid) == 3
    assert client.post("/api/purge/comments").json() == {"deleted": 3}


# ---------- reacties plaatsen (versie 8) ----------
from spotapp import signing

# Een echte reactie uit free.usenet (Spotnet 3.0.0.7, 4 december 2026), zonder de naam van de schrijver
REAL_COMMENT = {
    "message-id": "<2zTB68JFY2IiA8MawkMvl.0.BsAloBmhXSAProSaw.3XIv@spot.net>",
    "x-user-signature": "TsEyMnDdaDsm9Yi3apFTP1wsUfbBQY7tOze-sxaY-pDqETnMzjjKFWL0KLr-pYEhLrJ",
    "x-user-key": "<RSAKeyValue><Modulus>rs7HAoOCqsflxiODyvFJ2mXfK/d53bDRbp6IZ31paYw5xYD+uF0P1/SM62WHqaNN"
                  "</Modulus><Exponent>AQAB</Exponent></RSAKeyValue>",
}


def _article(raw: bytes) -> tuple[list[tuple[str, str]], list[bytes]]:
    head, _, body = raw.partition(b"\r\n\r\n")
    return [tuple(x.strip() for x in h.split(":", 1)) for h in head.decode("ascii").split("\r\n")], body.split(b"\r\n")


def test_signing_like_spotnet():
    # Ondertekend zoals Spotnet: deze echte reactie klopt, en met één teken anders niet meer
    assert spotnet.verify_comment(REAL_COMMENT)
    assert not spotnet.verify_comment({**REAL_COMMENT, "message-id": REAL_COMMENT["message-id"].replace("3XIv", "3XIw")})
    key = signing.generate_key()
    assert key["n"].bit_length() == 384 and key["e"] == 65537
    assert signing.key_from_json(json.loads(json.dumps(signing.key_to_json(key)))) == key
    sig = signing.sign(key, b"<a.0.b.c@spot.net>")
    assert len(sig) == 48 and signing.verify(key["n"], key["e"], b"<a.0.b.c@spot.net>", sig)
    assert not signing.verify(key["n"], key["e"], b"<a.0.b.d@spot.net>", sig)
    assert signing.parse_pubkey_xml(signing.pubkey_xml(key)) == (key["n"], key["e"])
    assert signing.unspecial_b64(signing.special_b64(sig)) == sig
    try:  # dezelfde uitkomst als een gewone RSA-bibliotheek, als die er is
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        return
    rsa.RSAPublicNumbers(key["e"], key["n"]).public_key().verify(sig, b"<a.0.b.c@spot.net>", padding.PKCS1v15(), hashes.SHA1())


def test_comment_messageid_hashcash():
    import hashlib
    for rating in (0, 7):
        mid = spotnet.comment_messageid("<2zTB68JFY2IiA8MawkMvl@spot.net>", rating)
        local, domain = mid.split("@")
        parts = local.split(".")
        assert domain == "spot.net" and parts[:2] == ["2zTB68JFY2IiA8MawkMvl", str(rating)]
        assert [len(p) for p in parts[2:]] == [17, 4] and all(p.isalnum() for p in parts)
        assert hashlib.sha1(f"<{mid}>".encode()).hexdigest().startswith("0000")
        assert spotnet.comment_rating(mid) == rating


def test_build_comment_like_spotnet():
    key = signing.generate_key()
    text = spotnet.clean_comment("  Mooi! 😎 Café “top” – €5 ✓\r\n\r\n.punt vooraan  \n")
    assert text == 'Mooi! [img=cool] Café "top" - EUR5 ?\n\n.punt vooraan'
    mid, raw = spotnet.build_comment("w1@spot.net", "Whalefall.2026.2160p", "Richard", text, key, "Spotvervanger 8.0", 1796389449)
    headers, body = _article(raw)
    # Zelfde koppen in dezelfde volgorde als Spotnet 3.0
    assert [k for k, v in headers] == ["From", "Subject", "Newsgroups", "Message-ID", "References", "X-User-Signature",
                                       "X-User-Key", "X-Newsreader", "X-No-Archive", "Content-Type",
                                       "Content-Transfer-Encoding", "Date"]
    h = dict(headers)
    assert h["Subject"] == "Re: Whalefall.2026.2160p" and h["Newsgroups"] == "free.usenet"
    assert h["Message-ID"] == f"<{mid}>" and mid.startswith("w1.0.") and h["References"] == "<w1@spot.net>"
    assert h["Content-Type"] == "text/plain; charset=ISO-8859-1" and h["Date"] == "Fri, 04 Dec 2026 13:04:09 GMT"
    modulus = signing.special_b64(key["n"].to_bytes(48, "big"))
    assert h["From"] == f"Richard <{modulus}.{h['X-User-Signature']}@spot.net>"
    assert spotnet.verify_comment({k.lower(): v for k, v in headers})
    assert spotnet.poster_name(h["From"]) == "Richard"
    assert body == ['Mooi! [img=cool] Caf\xe9 "top" - EUR5 ?'.encode("latin-1"), b"", b".punt vooraan", b""]
    # Een titel met bijzondere tekens wordt netjes gecodeerd; lange regels worden afgebroken
    long_line = " ".join(["woord"] * 200)
    _, raw = spotnet.build_comment("w1@spot.net", "Amélie (2001)", "R", long_line, key, "S", 0)
    headers, body = _article(raw)
    assert spotnet.decode_mime(dict(headers)["Subject"]) == "Re: Amélie (2001)"
    assert len(body) == 3 and max(map(len, body)) <= 900 and b" ".join(body[:2]).decode() == long_line
    # Met user_agent komt er een kop User-Agent direct na X-Newsreader; de handtekening blijft kloppen
    _, raw = spotnet.build_comment("w1@spot.net", "T", "R", "Top", key, spotnet.SPOTNET_NEWSREADER, 0,
                                   user_agent="Spotvervanger 9.3b8")
    headers, _ = _article(raw)
    names = [k for k, v in headers]
    assert names[names.index("X-Newsreader") + 1] == "User-Agent" and names.count("X-Newsreader") == 1
    assert dict(headers)["User-Agent"] == "Spotvervanger 9.3b8"
    assert spotnet.verify_comment({k.lower(): v for k, v in headers})


def _spotnet_knows(newsreader: str) -> bool:
    """Zoals Spotnet 3.0.0.8 (Spotclient.Comments.IsKnownCommentClient) een programma herkent: alleen
    "Spotnet <versie>" vanaf 1.8.4 of "Spotlite <versie>" vanaf 3.3.9, hoofdletterongevoelig."""
    m = re.fullmatch(r"(Spotnet|Spotlite)[ \t]+([0-9]+(?:\.[0-9]+){1,3})", newsreader.strip(" \t"), re.I)
    if not m:
        return False
    version = tuple(int(x) for x in m.group(2).split(".")) + (0,) * 3
    return version[:4] >= ((3, 3, 9, 0) if m.group(1).lower() == "spotlite" else (1, 8, 4, 0))


def test_spotnet_recognises_our_newsreader():
    assert _spotnet_knows(spotnet.SPOTNET_NEWSREADER)
    assert _spotnet_knows("Spotnet 3.0.0.8") and _spotnet_knows("spotnet 1.9")
    assert not _spotnet_knows("Spotvervanger 9.3b8") and not _spotnet_knows("SpotWeb v0.68.42.80")
    assert not _spotnet_knows("Spotnet 1.8.3") and not _spotnet_knows("Spotnet 3.0 (Spotvervanger)")


@pytest.mark.parametrize("name,ok", [("Richard", True), (" Rich  van  B ", True), ("", False), ("Renée", False),
                                     ("a<b>", False), ("x" * 31, False)])
def test_comment_name(name, ok):
    if ok:
        assert spotnet.clean_name(name) == " ".join(name.split())
    else:
        with pytest.raises(ValueError):
            spotnet.clean_name(name)


def test_comment_max_same_in_app():
    """De teller in de app en de controle op de server gebruiken hetzelfde maximum."""
    js = (ROOT / "spotapp/static/app.js").read_text(encoding="utf-8")
    assert re.search(r"const COMMENT_MAX = (\d+);", js).group(1) == str(spotnet.COMMENT_MAX) == "900"


def test_post_comment(env3):
    client, svc, db, srv = env3
    svc.sync()
    srv.commands.clear()
    r = client.post("/api/post-comment", json={"messageid": "w1@spot.net", "body": "Mooie film, bedankt!", "name": "Richard"})
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["comments"][-1]["poster"] == "Richard" and info["comments"][-1]["body"] == "Mooie film, bedankt!"
    assert not info["demo"] and info["posted"].startswith("w1.0.")
    assert "POST" in srv.commands and any(c.startswith("AUTHINFO USER") for c in srv.commands)
    assert client.get("/api/settings").json()["comment_name"] == "Richard"
    headers, body = _article(b"\r\n".join(srv.posted[0]))
    h = dict(headers)
    assert h["Newsgroups"] == "free.usenet" and h["References"] == "<w1@spot.net>"
    assert h["Message-ID"] == f"<{info['posted']}>"
    # Standaard de kop die Spotnet 3.0 herkent, en eerlijk in User-Agent dat het Spotvervanger is
    assert client.get("/api/settings").json()["comment_spotnet_header"] is True
    assert h["X-Newsreader"] == spotnet.SPOTNET_NEWSREADER and _spotnet_knows(h["X-Newsreader"])
    assert h["User-Agent"].startswith("Spotvervanger ")
    assert spotnet.verify_comment({k.lower(): v for k, v in headers})
    # De sleutel wordt bewaard (niet bij de instellingen) en daarna steeds gebruikt
    stored = db.runtime_get("comment_key")
    assert stored and "comment_key" not in client.get("/api/settings").json()
    client.post("/api/post-comment", json={"messageid": "w1@spot.net", "body": ".begint met een punt\nen nog een regel",
                                           "name": "Richard"})
    assert dict(_article(b"\r\n".join(srv.posted[1]))[0])["X-User-Key"] == h["X-User-Key"]
    # Ophalen vindt ze op de server, zonder dubbele; de tekst komt ongeschonden terug
    info = client.post("/api/comments/w1@spot.net").json()
    assert [c["poster"] for c in info["comments"]] == ["Henk", "Piet", "Kees", "Richard", "Richard"]
    assert info["comments"][-1]["body"] == ".begint met een punt\nen nog een regel"
    assert db.comment_count(db.get_spot("w1@spot.net")["id"]) == 5
    assert client.get("/api/spots?q=whalefall").json()["groups"][0]["variants"][0]["comments"] == 5


def test_post_comment_own_newsreader(env3):
    """Met de instelling uit staat er alleen X-Newsreader "Spotvervanger <versie>" in, zonder User-Agent."""
    client, svc, db, srv = env3
    svc.sync()
    assert client.post("/api/settings", json={"comment_spotnet_header": False}).status_code == 200
    assert client.get("/api/settings").json()["comment_spotnet_header"] is False
    r = client.post("/api/post-comment", json={"messageid": "w1@spot.net", "body": "Top", "name": "R"})
    assert r.status_code == 200, r.text
    headers, _ = _article(b"\r\n".join(srv.posted[-1]))
    h = dict(headers)
    assert h["X-Newsreader"].startswith("Spotvervanger ") and "User-Agent" not in h
    assert not _spotnet_knows(h["X-Newsreader"])
    assert spotnet.verify_comment({k.lower(): v for k, v in headers})


def test_post_comment_server_changes_date(env3):
    """Bewaart de server een andere datum dan wij meestuurden, dan blijft er toch één reactie over."""
    client, svc, db, srv = env3
    svc.sync()
    mid = client.post("/api/post-comment", json={"messageid": "s1@spot.net", "body": "Werkt prima", "name": "R"}).json()["posted"]
    later = time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(time.time() + 300))
    srv.heads[mid] = [x if not x.startswith("Date:") else "Date: " + later for x in srv.heads[mid]]
    info = client.post("/api/comments/s1@spot.net").json()
    assert [c["body"] for c in info["comments"]] == ["Aflevering 1 werkt", "Werkt prima"]


def test_post_comment_refused(env3):
    client, svc, db, srv = env3
    svc.sync()
    post = lambda **kw: client.post("/api/post-comment", json={"messageid": "w1@spot.net", "body": "Prima!", "name": "R", **kw})
    assert post(name="").status_code == 400
    assert post(body=" x ").status_code == 400
    r = post(body="x" * 901)
    assert r.status_code == 400 and "900" in r.json()["detail"]
    assert len(spotnet.clean_comment("x" * 900)) == 900  # precies het maximum mag wel
    assert post(messageid="bestaat-niet@spot.net").status_code == 404
    srv.post_reply = b"440 posting not allowed"
    r = post()
    assert r.status_code == 502 and "440 " in r.json()["detail"] and r.json()["detail"].endswith(": posting not allowed")
    r = client.post("/api/post-comment", headers={"Accept-Language": "en"},
                    json={"messageid": "w1@spot.net", "body": "Prima!", "name": ""})
    assert r.json()["detail"] == "Fill in your name; it is shown with your comment"
    assert srv.posted == [] and db.comment_count(db.get_spot("w1@spot.net")["id"]) == 0
    assert client.get("/api/settings").json()["comment_name"] == ""
    # Een andere website mag niet namens jou reageren
    r = client.post("/api/post-comment", headers={"Origin": "https://evil.example"},
                    json={"messageid": "w1@spot.net", "body": "Prima!", "name": "R"})
    assert r.status_code == 403 and srv.posted == []


@pytest.mark.parametrize("host,post,expected", [
    ("news.eweka.nl", "", "post.eweka.nl"),           # Eweka laat niet plaatsen via news.eweka.nl (440)
    ("News.Eweka.NL", "", "post.eweka.nl"),
    ("news.newshosting.com", "", "news.newshosting.com"),
    ("news.eweka.nl", " eigen.server.nl ", "eigen.server.nl"),  # zelf ingevuld gaat voor
])
def test_post_host(host, post, expected):
    from spotapp.service import post_host
    assert post_host({"nntp_host": host, "nntp_post_host": post}) == expected


def test_post_comment_uses_post_server(env3, monkeypatch):
    client, svc, db, srv = env3
    svc.sync()
    hosts, real = [], svc.nntp
    monkeypatch.setattr(svc, "nntp", lambda host=None: hosts.append(host) or real(host))
    db.save_settings({"nntp_post_host": "127.0.0.1"})
    assert client.post("/api/post-comment", json={"messageid": "w1@spot.net", "body": "Top", "name": "R"}).status_code == 200
    assert hosts == ["127.0.0.1"]
    # Weigert de server het plaatsen, dan zegt de melding waar je de server voor plaatsen invult
    srv.post_reply = b"440 Posting Not Allowed"
    for lang, hint in (("nl", "Vul bij Instellingen onder Reacties de server voor plaatsen in: Posting Not Allowed"),
                       ("en", "Fill in the server for posting in Settings under Comments: Posting Not Allowed")):
        r = client.post("/api/post-comment", headers={"Accept-Language": lang},
                        json={"messageid": "w1@spot.net", "body": "Top", "name": "R"})
        assert r.status_code == 502 and r.json()["detail"].endswith(hint) and "440" in r.json()["detail"]


def test_post_comment_demo(tmp_path):
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    client = TestClient(app)
    mid = client.get("/api/spots").json()["groups"][0]["variants"][0]["messageid"]
    r = client.post("/api/post-comment", json={"messageid": mid, "body": "Uitproberen", "name": "Demo"})
    assert r.status_code == 200 and r.json()["demo"] and r.json()["comments"][-1]["body"] == "Uitproberen"


def test_comments_in_a_big_group(tmp_path):
    """Zoeken in een grote groep: met een handvol steekproeven naar de juiste periode. Bij een oude spot
    de eerste 30 dagen na de spot en de laatste 30 dagen (voor een nieuwe reactie, zoals je eigen); wat
    daartussen ligt slaan we over. Opnieuw ophalen bekijkt alleen wat er sindsdien bij kwam."""
    now = int(time.time())
    fmt = lambda t: time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(t))
    spot_t = now - 100 * 86400
    ov = [{"num": 7, "subject": "Oud.2026.1080p", "from": "Bart <k@17a09d07z00.1.1.1.0.S>", "date": fmt(spot_t), "mid": "old@spot.net"}]
    comments, heads, bodies = [], {}, {}
    n = 100_000
    for i in range(12_000):  # 120 dagen, 100 per dag, met af en toe een verkeerde klok
        t = now - 120 * 86400 + i * 864 + (i % 7) * 30
        if i % 97 == 0:
            t -= 400 * 86400
        comments.append({"num": n + i, "subject": "Re", "from": "X <x@y>", "date": fmt(t), "mid": f"r{i}@spot.net",
                         "refs": "<other@spot.net>"})

    def comment_on_old(k, text):
        comments[k]["refs"] = "<old@spot.net>"
        mid = comments[k]["mid"]
        heads[mid] = [f"Message-ID: <{mid}>", f"Date: {comments[k]['date']}", "From: Lezer <l@x>", "References: <old@spot.net>"]
        bodies[mid] = text.encode()

    hits = {}
    for days in (-0.5, 2, 29, 50, 85):  # reacties op 'old' op deze dagen na de spot (die is 100 dagen oud)
        k = next(j for j in range(12_000) if spotnet.parse_date(comments[j]["date"]) >= spot_t + days * 86400 and j % 97)
        comment_on_old(k, f"na {days} dagen")
        hits[days] = comments[k]["num"]
    srv = FakeNNTPServer("free.pt", ov, heads, bodies, groups={"free.usenet": comments})
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    t0 = time.time()
    info = svc.fetch_comments("old@spot.net")
    took = time.time() - t0
    # 50 dagen na de spot valt tussen de eerste maand en de laatste 30 dagen: overgeslagen
    assert [c["body"] for c in info["comments"]] == ["na -0.5 dagen", "na 2 dagen", "na 29 dagen", "na 85 dagen"]
    assert info["complete"]
    probes = [x for x in srv.commands if x.startswith("XOVER")]
    assert len(probes) <= 45, probes
    xpat = [[int(v) for v in x.split()[2].split("-")] for x in srv.commands if x.startswith("XPAT")]
    (lo1, hi1), (lo2, hi2) = xpat[-2:]
    assert lo1 <= hits[-0.5] and hits[29] <= hi1 and hi1 - lo1 < 3100 + 2 * 2000, xpat  # ongeveer 31 dagen
    assert lo2 <= hits[85] and hi2 == n + 11_999 and hi2 - lo2 < 3000 + 2 * 2000, xpat  # de laatste 30 dagen
    assert hi1 < hits[50] < lo2
    assert took < 5
    srv.commands.clear()
    assert svc.fetch_comments("old@spot.net")["comments"] == info["comments"]
    assert not [x for x in srv.commands if x.startswith(("XPAT", "XHDR", "XOVER", "ARTICLE"))]  # niets nieuws
    # Een nieuwe reactie op de oude spot (zoals je eigen) komt er bij Opnieuw ophalen gewoon bij
    comments.append({"num": n + 12_000, "subject": "Re", "from": "X <x@y>", "date": fmt(now), "mid": "eigen@spot.net",
                     "refs": "<other@spot.net>"})
    comment_on_old(12_000, "mijn reactie")
    srv.commands.clear()
    info = svc.fetch_comments("old@spot.net")
    assert [c["body"] for c in info["comments"]][-1] == "mijn reactie" and len(info["comments"]) == 5
    assert [x for x in srv.commands if x.startswith("XPAT")] == [f"XPAT References {n + 12_000}-{n + 12_000} *old@spot.net*"]
    srv.close()


def _new_spot(srv, num, mid, title="Nieuwe.Film.2026.2160p.NLsubs", z=0, age=0):
    srv.overview.append({"num": num, "subject": title, "from": f"Bart <k@17a09d07z0{z}.1.1.1.0.S>",
                         "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(time.time() - age)),
                         "mid": mid})


def test_new_since_last_look(env3, tmp_path):
    """Nieuw (dikgedrukt) = sinds je de vorige keer keek; blijft zo tot het programma opnieuw start."""
    _, svc, db, srv = env3
    svc.sync()
    start = lambda: TestClient(create_app(db_path=str(tmp_path / "t3.db"), data_dir=str(tmp_path),
                                          service=svc, start_scheduler=False))
    client = start()
    st = client.get("/api/status").json()
    assert sum(st["new_counts"].values()) == 0
    _new_spot(srv, 3, "n1@spot.net")       # komt binnen terwijl het programma openstaat
    svc.sync()
    st = client.get("/api/status").json()
    assert st["new_counts"]["films"] == 1 and st["new_counts"]["series"] == 0
    only = client.get("/api/spots?only_new=true").json()
    assert [g["variants"][0]["messageid"] for g in only["groups"]] == ["n1@spot.net"]
    assert only["groups"][0]["variants"][0]["artnum"] > only["new_after"] == st["new_after"]
    shows = client.get("/api/series").json()["shows"]
    assert [x["new"] for x in shows] == [False]
    assert len(client.get("/api/spots").json()["groups"]) == 3
    assert client.get("/api/status").json()["new_counts"]["films"] == 1  # blijft nieuw zolang hij draait
    client = start()                        # opnieuw opstarten: wat je al zag is niet meer nieuw
    assert sum(client.get("/api/status").json()["new_counts"].values()) == 0
    _new_spot(srv, 4, "n2@spot.net")        # binnengekomen zonder dat je keek (venster dicht)
    svc.sync()
    client = start()
    assert client.get("/api/status").json()["new_counts"]["films"] == 1
    assert [g["variants"][0]["messageid"] for g in client.get("/api/spots?only_new=1").json()["groups"]] == ["n2@spot.net"]
    # Komt later binnen dan de datum doet vermoeden (oudere datum): toch nieuw
    _new_spot(srv, 5, "n3@spot.net", "Severance.S02E02.2160p.WEB-DL.NLsubs", z=1, age=7200)
    svc.sync()
    assert client.get("/api/status").json()["new_counts"]["series"] == 1
    assert [x["new"] for x in client.get("/api/series").json()["shows"]] == [True]
    eps = client.get("/api/series/severance").json()["seasons"][0]["episodes"]
    assert [e["best"]["artnum"] > client.get("/api/status").json()["new_after"] for e in eps] == [False, True]


def test_new_marks_cleared_at_refresh(env3, tmp_path, monkeypatch):
    """Sinds 9.5, als je daarvoor kiest: met de knop Vernieuwen begint 'nieuw' opnieuw. Standaard niet (dikgedrukt
    tot het programma opnieuw start), en het automatische vernieuwen doet het nooit."""
    _, svc, db, srv = env3
    svc.sync()
    client = TestClient(create_app(db_path=str(tmp_path / "t3.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    monkeypatch.setattr(svc, "start_sync", lambda: svc.sync() and True)  # in dit proces, zoals de knop het start
    new = lambda: sum(client.get("/api/status").json()["new_counts"].values())
    _new_spot(srv, 3, "n1@spot.net")
    assert client.post("/api/sync").status_code == 200 and new() == 1
    before = client.get("/api/status").json()["new_after"]
    assert client.post("/api/sync").json()["new_after"] == before and new() == 1  # standaard: blijft nieuw
    db.save_settings({"new_reset_on_refresh": True})
    _new_spot(srv, 4, "n2@spot.net")
    svc.sync()                                  # automatisch vernieuwen: beide blijven nieuw
    assert new() == 2
    _new_spot(srv, 5, "n3@spot.net")
    out = client.post("/api/sync").json()       # de knop: wat er al stond is niet meer nieuw, alleen wat nu binnenkomt
    assert out["new_after"] > before and out["new_after"] == client.get("/api/status").json()["new_after"]
    assert new() == 1
    only = client.get("/api/spots?only_new=true").json()
    assert [g["variants"][0]["messageid"] for g in only["groups"]] == ["n3@spot.net"]
    assert client.post("/api/sync").status_code == 200 and new() == 0  # nog een keer: alles gezien
    assert db.count() == 5                      # er wordt niets gewist, alleen de markering


def test_migrate_v2_to_v5(tmp_path):
    """Een database van versie 2 wordt bijgewerkt; alles blijft staan. De oude instelling 'Afzenders
    negeren' wordt de lijst met geblokkeerde afzenders."""
    import importlib.util
    from pathlib import Path
    from spotapp.spotnet import genre_of
    spec = importlib.util.spec_from_file_location("spotapp._db_v2", Path(__file__).parent / "fixtures" / "db_v2.py")
    v2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v2)
    path = tmp_path / "v2.db"
    old = v2.DB(path)
    old.add_spots([spotnet.SpotHeader(messageid=f"m{i}@x", title=f"Show.S01E0{i}.1080p", hcat=0, subcats={"z": [1]},
                                      stamp=1700000000 + i, artnum=i) for i in range(1, 4)], genre_of)
    old.add_spots([spotnet.SpotHeader(messageid="spam@x", title="Show.S01E09.1080p", hcat=0, subcats={"z": [1]},
                                      stamp=1700000009, artnum=9, poster="SpamKoning")], genre_of)
    old.save_settings({"nntp_user": "testgebruiker", "blocked_posters": " spamkoning , Iemand Anders,"})
    old.mark_downloaded(old.get_spot("m1@x"), "nzo")
    assert old.conn().execute("PRAGMA user_version").fetchone()[0] == 2
    assert len(old.query_spots(q="show")) == 4 and old.shows_list()[0]["n"] == 4
    old.conn().close()
    db = DB(path)
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == 5
    assert db.count() == 3 and db.settings()["nntp_user"] == "testgebruiker" and db.downloaded_ids() == {"m1@x"}
    assert [b["name"] for b in db.blocked_list()] == ["Iemand Anders", "spamkoning"]
    assert "blocked_posters" not in db.settings() and db.get_spot("spam@x")["hidden"] == 1
    assert db.blocked_list()[1]["spots"] == 1 and db.hidden_counts() == {"total": 1, "blocked": 1, "new": 0, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    sid = db.get_spot("m2@x")["id"]
    assert db.comment_count(sid) == 0
    db.save_comments(sid, [(1700000100 << 20, 501, 7, "Henk", "Goed")], [], upto=501, done=False)
    assert db.comment_count(sid) == 1 and len(db.query_spots(q="show")) == 3
    assert [r["ncomments"] for r in db.query_spots(q="show")] == [0, 1, 0]
    assert db.shows_list()[0]["n"] == 3
    DB(path)  # nogmaals openen: niets te doen


def _spot(mid, title, subcats, stamp=1700000000, artnum=0):
    return spotnet.SpotHeader(messageid=mid, title=title, hcat=0, subcats=subcats, stamp=stamp, artnum=artnum, poster="P")


def test_migrate_v3_recategorizes(tmp_path):
    """Versie 3 zette ook boeken, anime en Aziatische films onder erotiek. Bij het bijwerken komen
    die terug in hun eigen categorie (ook in het series-overzicht); echte erotiek blijft."""
    from spotapp.spotnet import genre_of
    path = tmp_path / "v3.db"
    db = DB(path)
    db.add_spots([_spot("b@x", "Een Roman - Schrijver", {"a": [5], "d": [48], "z": [2]}),
                  _spot("a1@x", "Anime.Show.S01E01.1080p", {"a": [9], "d": [29], "z": [1]}),
                  _spot("a2@x", "Anime.Show.S01E02.1080p", {"a": [9], "d": [29], "z": [1]}),
                  _spot("f@x", "Aziatische.Film.2024.1080p", {"a": [9], "d": [28], "z": [0]}),
                  _spot("x@x", "Iets.Erotisch.1080p", {"a": [9], "d": [75], "z": [3, 0]}),
                  _spot("y@x", "Ook.Erotisch.S01E01", {"d": [23]}),
                  _spot("g@x", "Gewone.Film.2024.1080p", {"a": [9], "d": [7], "z": [0]})], genre_of)
    with db.conn() as c:  # zoals versie 3 ze had ingedeeld
        c.execute("UPDATE spots SET category = 'erotiek', kind = 'overig' WHERE messageid IN ('b@x','a1@x','a2@x','f@x')")
    db.rebuild_summaries()
    db.conn().execute("PRAGMA user_version = 3")
    assert db.category_counts()["erotiek"] == 6 and db.shows_list() == []
    db.conn().close()
    db = DB(path)
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == 5
    cats = {m: db.get_spot(m)["category"] for m in ("b@x", "a1@x", "a2@x", "f@x", "x@x", "y@x", "g@x")}
    assert cats == {"b@x": "boeken", "a1@x": "series", "a2@x": "series", "f@x": "films", "x@x": "erotiek",
                    "y@x": "erotiek", "g@x": "films"}
    counts = db.category_counts()
    assert (counts["erotiek"], counts["series"], counts["films"], counts["boeken"]) == (2, 2, 2, 1)
    shows = db.shows_list()
    assert [(s["namekey"], s["n"]) for s in shows] == [("anime show", 2)]
    assert db.get_spot("a1@x")["kind"] == "serie" and db.get_spot("f@x")["kind"] == "film"


def test_hide_erotiek(tmp_path):
    from spotapp.spotnet import genre_of
    app = create_app(db_path=str(tmp_path / "e.db"), data_dir=str(tmp_path), start_scheduler=False)
    db = app.state.db
    now = int(time.time())
    db.add_spots([_spot("f@x", "Film.Een.2024.1080p", {"z": [0], "d": [7]}, now - 50, 1),
                  _spot("e@x", "Film.Twee.2024.1080p", {"z": [3], "d": [75]}, now - 40, 2),
                  _spot("a@x", "Anime.Drie.S01E01.1080p", {"z": [1], "d": [29]}, now - 30, 3)], genre_of)
    c = TestClient(app)
    mids = lambda url: sorted(v["messageid"] for g in c.get(url).json()["groups"] for v in g["variants"])
    # Standaard: niet onder Alles, wel onder Erotiek
    assert mids("/api/spots") == ["a@x", "f@x"] and mids("/api/spots?q=film") == ["f@x"]
    assert mids("/api/spots?category=erotiek") == ["e@x"]
    st = c.get("/api/status").json()
    assert st["hide_erotiek"] and not st["hide_erotiek_all"] and st["counts"]["erotiek"] == 1
    # Uit: overal
    c.post("/api/settings", json={"hide_erotiek": False})
    assert mids("/api/spots") == ["a@x", "e@x", "f@x"]
    # Helemaal verbergen: nergens, ook niet in de eigen categorie of bij zoeken
    c.post("/api/settings", json={"hide_erotiek_all": True})
    assert mids("/api/spots") == ["a@x", "f@x"] and mids("/api/spots?category=erotiek") == []
    assert mids("/api/spots?q=twee") == [] and c.get("/api/status").json()["hide_erotiek_all"]
    db.runtime_set("last_seen", 0)
    assert c.get("/api/spots?category=films").json()["groups"][0]["variants"][0]["genre"] == "Drama"
    assert c.get("/api/spots?category=series").json()["groups"][0]["variants"][0]["genre"] == "Anime"


def test_adrescontrole(tmp_path, monkeypatch):
    from spotapp.app import host_allowed, pc_names
    monkeypatch.setattr("socket.gethostname", lambda: "MIJN-PC")
    monkeypatch.setattr("socket.getfqdn", lambda name="": "Mijn-PC.fritz.box")
    pc_names.cache_clear()
    assert host_allowed("127.0.0.1:8765") and host_allowed("localhost:8765") and host_allowed("[::1]:8765")
    assert host_allowed("192.168.1.20:8765") and host_allowed("mijn-pc:8765") and host_allowed("Mijn-PC.fritz.box:8765")
    assert host_allowed("mijn-pc.local:8765") and host_allowed("mijn-pc.:8765")
    assert not host_allowed("evil.example:8765") and not host_allowed("mijn-pc-evil.example") and not host_allowed("")
    # Alleen precies de naam van deze pc, niet een domein van iemand anders dat ermee begint
    assert not host_allowed("mijn-pc.evil.example:8765") and not host_allowed("mijn-pc.fritz.box.evil.example")
    assert host_allowed("spots.thuis", {"spots.thuis"})
    pc_names.cache_clear()
    app = create_app(db_path=str(tmp_path / "h.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    assert c.get("/api/settings").status_code == 200
    # DNS-rebinding: een website met een eigen domeinnaam die naar 127.0.0.1 wijst
    assert c.get("/api/settings", headers={"host": "evil.example:8765"}).status_code == 403
    # Een andere website probeert de instellingen te wijzigen of iets te wissen
    r = c.post("/api/settings", json={"sab_url": "http://evil.example"}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403 and c.get("/api/settings").json()["sab_url"] == "http://localhost:8080"
    assert c.post("/api/purge/comments", headers={"origin": "null"}).status_code == 403
    # De app zelf mag het wel
    r = c.post("/api/settings", json={"sab_url": "http://localhost:9090"}, headers={"origin": "http://127.0.0.1:8765"})
    assert r.status_code == 200 and r.json()["sab_url"] == "http://localhost:9090"


def _poster_spot(mid, title, poster, days_ago, artnum, z=0):
    return spotnet.SpotHeader(messageid=mid, title=title, hcat=0, subcats={"z": [z], "d": [7]}, poster=poster,
                              stamp=int(time.time() - days_ago * 86400), artnum=artnum)


def test_block_poster(tmp_path):
    """Een geblokkeerde afzender verdwijnt overal: lijst, zoeken, tellers, 'nieuw' en series. Terughalen
    zet alles terug; nieuwe spots van een geblokkeerde afzender komen meteen verborgen binnen."""
    from spotapp.spotnet import genre_of
    app = create_app(db_path=str(tmp_path / "b.db"), data_dir=str(tmp_path), start_scheduler=False)
    db, client = app.state.db, TestClient(app)
    db.add_spots([_poster_spot("g1@x", "Gewoon.S01E01.1080p", "Goed", 3, 1, z=1),
                  _poster_spot("g2@x", "Gewoon.S01E02.1080p", "Goed", 2, 2, z=1),
                  _poster_spot("s1@x", "Gewoon.S01E03.1080p", "Spammer", 2, 3, z=1),
                  _poster_spot("s2@x", "Alleen.Spam.S01E01.1080p", "Spammer", 1, 4, z=1),
                  _poster_spot("s3@x", "Gewoon.Film.2024.1080p", "SPAMMER", 1, 5),
                  _poster_spot("f1@x", "Gewoon.Film.2024.2160p", "Goed", 1, 6)], genre_of)
    status = lambda: client.get("/api/status").json()
    titles = lambda **p: sorted(v["title"] for g in client.get("/api/spots", params={"group": False, **p}).json()["groups"]
                                for v in g["variants"])
    before = status()
    assert before["total"] == 6 and before["hidden"] == 0
    assert [(s["namekey"], s["spots"]) for s in client.get("/api/series").json()["shows"]] == [("alleen spam", 1), ("gewoon", 3)]
    new_after = 2  # alles na artikel 2 telt als nieuw
    assert db.new_counts(new_after)["series"] == 2 and db.new_counts(new_after)["films"] == 2

    r = client.post("/api/blocked", json={"name": " spammer "})
    assert r.status_code == 200 and r.json() == {"name": "spammer", "hidden": 3}
    st = status()
    assert st["total"] == 3 and st["counts"]["series"] == 2 and st["counts"]["films"] == 1 and st["hidden"] == 3
    assert titles() == ["Gewoon.Film.2024.2160p", "Gewoon.S01E01.1080p", "Gewoon.S01E02.1080p"]
    assert titles(q="spam") == [] and titles(q="gewoon film") == ["Gewoon.Film.2024.2160p"]
    assert db.new_counts(new_after)["series"] == 0 and db.new_counts(new_after)["films"] == 1
    assert [(s["namekey"], s["spots"]) for s in client.get("/api/series").json()["shows"]] == [("gewoon", 2)]
    show = client.get("/api/series/gewoon").json()
    assert [e["episode"] for e in show["seasons"][0]["episodes"]] == [1, 2]
    lst = client.get("/api/blocked").json()
    assert [(b["name"], b["spots"]) for b in lst["items"]] == [("spammer", 3)]
    assert lst["hidden"] == {"total": 3, "blocked": 3, "new": 0, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    # Nieuwe spots van een geblokkeerde afzender komen verborgen binnen
    db.add_spots([_poster_spot("s4@x", "Gewoon.S01E04.1080p", "Spammer", 0, 7, z=1)], genre_of)
    assert db.get_spot("s4@x")["hidden"] == 1 and status()["total"] == 3
    assert [s["n"] for s in db.shows_list()] == [2]
    # Nog een keer blokkeren (andere schrijfwijze) verandert niets
    assert client.post("/api/blocked", json={"name": "SPAMMER"}).json()["hidden"] == 0
    assert len(client.get("/api/blocked").json()["items"]) == 1
    assert client.post("/api/blocked", json={"name": "  "}).status_code == 400

    r = client.post("/api/unblock", json={"name": "Spammer"})
    assert r.status_code == 200 and r.json()["shown"] == 4
    st = status()
    assert st["total"] == 7 and st["hidden"] == 0 and client.get("/api/blocked").json()["items"] == []
    assert sorted((s["namekey"], s["n"]) for s in db.shows_list()) == [("alleen spam", 1), ("gewoon", 4)]
    assert db.new_counts(new_after)["series"] == 3
    show = client.get("/api/series/gewoon").json()
    assert [e["episode"] for e in show["seasons"][0]["episodes"]] == [1, 2, 3, 4]
    # Zelfde stand als wanneer alles opnieuw wordt berekend
    snap = lambda: (db.category_counts(), [tuple(r) for r in db.conn().execute("SELECT * FROM show_seasons ORDER BY 1, 2, 3, 4")])
    a = snap()
    db.rebuild_summaries()
    assert snap() == a


def test_hide_new_posters(tmp_path):
    """Optie 'nieuwe afzenders verbergen': standaard uit. Aan = afzenders met minder dan 10 spots of die
    korter dan een maand actief zijn, verdwijnen tot ze dat niet meer zijn."""
    from spotapp.spotnet import genre_of
    app = create_app(db_path=str(tmp_path / "n.db"), data_dir=str(tmp_path), start_scheduler=False)
    db, client = app.state.db, TestClient(app)
    spots = [_poster_spot(f"v{i}@x", f"Vaste.Film.{i}.2020.1080p", "Vaste", 200 - i, i) for i in range(12)]
    spots += [_poster_spot(f"r{i}@x", f"Recent.Film.{i}.2020.1080p", "Recent", 20 - i, 100 + i) for i in range(12)]
    spots += [_poster_spot(f"w{i}@x", f"Weinig.Film.{i}.2020.1080p", "Weinig", 150 - i, 200 + i) for i in range(3)]
    db.add_spots(spots, genre_of)
    assert client.get("/api/settings").json()["hide_new_posters"] is False
    assert client.get("/api/status").json()["total"] == 27
    settings = client.get("/api/settings").json()
    assert client.post("/api/settings", json={**settings, "hide_new_posters": True}).status_code == 200
    st = client.get("/api/status").json()
    assert st["total"] == 12 and st["hidden"] == 15
    assert {v["poster"] for g in client.get("/api/spots").json()["groups"] for v in g["variants"]} == {"Vaste"}
    assert db.hidden_counts() == {"total": 15, "blocked": 0, "new": 15, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    # Nieuwe spots: een onbekende afzender komt verborgen binnen, een vaste niet
    db.add_spots([_poster_spot("x@x", "Vers.Film.2026.1080p", "Vers", 0, 300),
                  _poster_spot("v99@x", "Vaste.Film.99.2026.1080p", "Vaste", 0, 301)], genre_of)
    assert db.get_spot("x@x")["hidden"] == 2 and db.get_spot("v99@x")["hidden"] == 0
    # Blokkeren en 'nieuw' samen: pas zichtbaar als beide redenen weg zijn
    db.block_poster("Weinig")
    assert db.hidden_counts() == {"total": 16, "blocked": 3, "new": 16, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    # 'Weinig' plaatst er genoeg bij: na het ophalen (refresh) niet meer nieuw, wel nog geblokkeerd
    db.add_spots([_poster_spot(f"w{i}@x", f"Weinig.Film.{i}.2020.1080p", "Weinig", 140 - i, 200 + i) for i in range(3, 12)],
                 genre_of)
    db.refresh_new_posters()
    assert db.hidden_counts() == {"total": 25, "blocked": 12, "new": 13, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    db.unblock_poster("Weinig")
    assert db.hidden_counts() == {"total": 13, "blocked": 0, "new": 13, "withdrawn": 0, "keys": 0, "lists": 0, "bare": 0}
    # Optie weer uit: alles terug
    assert client.post("/api/settings", json={**settings, "hide_new_posters": False}).status_code == 200
    assert client.get("/api/status").json()["total"] == 38 and db.hidden_counts()["total"] == 0


def test_new_posters_short_history(tmp_path):
    """Met maar een paar dagen geschiedenis is iedereen 'kort actief': dan telt alleen het aantal spots."""
    from spotapp.spotnet import genre_of
    db = DB(tmp_path / "k.db")
    db.add_spots([_poster_spot(f"a{i}@x", f"Film.{i}.2020.1080p", "Veel", 5 - i * 0.1, i) for i in range(12)]
                 + [_poster_spot("b@x", "Film.B.2020.1080p", "Een", 1, 50)], genre_of)
    db.save_settings({"hide_new_posters": True})
    db.refresh_new_posters()
    assert db.get_spot("b@x")["hidden"] == 2 and db.get_spot("a0@x")["hidden"] == 0


def test_sync_at_startup(tmp_path, monkeypatch):
    """Bij het opstarten altijd meteen ophalen, ook als de vorige keer net geweest is."""
    db = DB(tmp_path / "s.db")
    svc = SpotService(db, tmp_path / "cache")
    db.runtime_set("sync", {"last_run": int(time.time())})
    calls = []
    monkeypatch.setattr(svc, "start_sync", lambda: calls.append(1) or True)
    monkeypatch.setattr(svc, "sync_running", lambda: False)
    svc.start_scheduler()  # nog geen Usenet-gegevens: niets doen
    time.sleep(0.3)
    svc._stop.set()
    assert calls == []
    db.save_settings({"nntp_user": "u"})
    svc2 = SpotService(db, tmp_path / "cache")
    monkeypatch.setattr(svc2, "start_sync", lambda: calls.append(2) or True)
    monkeypatch.setattr(svc2, "sync_running", lambda: False)
    svc2.start_scheduler()
    for _ in range(50):
        if calls:
            break
        time.sleep(0.05)
    svc2._stop.set()
    assert calls == [2]


def test_server_answers_without_delay(tmp_path):
    """Elke verbinding met TCP_NODELAY: anders wacht ieder antwoord na het eerste op de browser (~40 ms)."""
    import http.client
    import socket
    import threading
    from spotapp.__main__ import _bind, make_server
    app = create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path), start_scheduler=False)
    sock = _bind("127.0.0.1", 0)
    server = make_server(app)
    th = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    th.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        c = http.client.HTTPConnection("127.0.0.1", sock.getsockname()[1], timeout=10)
        for _ in range(3):  # dezelfde verbinding blijft open
            c.request("GET", "/api/lang")
            r = c.getresponse()
            assert r.status == 200 and json.loads(r.read())["lang"] == "nl"
        conns = list(server.server_state.connections)
        assert len(conns) == 1
        assert conns[0].transport.get_extra_info("socket").getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY)
        c.close()
    finally:
        server.should_exit = True
        th.join(10)
    assert not th.is_alive()


# ---------- Talen ----------
import ast
import contextlib
import re
from html.parser import HTMLParser
from pathlib import Path

from spotapp import i18n

ROOT = Path(__file__).resolve().parent.parent
# Teksten die in elke taal hetzelfde zijn (merknaam, techniek)
NEUTRAL = {"Spotvervanger", "Spot", "vervanger", "720p", "1080p", "4K", "2160p (4K)", "×", "SSL", "SABnzbd", "NZBGet",
           "http://localhost:8080", "http://localhost:6789"}


@contextlib.contextmanager
def taal(code):
    token = i18n.use(code)
    try:
        yield
    finally:
        i18n.reset(token)


def _js_strings(src: str) -> list[tuple[str, str]]:
    """String-literals in JavaScript als (aanhalingsteken, tekst); van templates alleen de vaste delen."""
    out, i = [], 0
    while i < len(src):
        c = src[i]
        if src.startswith("//", i):
            i = src.find("\n", i) % (len(src) + 1)
            continue
        if c in "\"'`":
            j, buf = i + 1, []
            while src[j] != c:
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                elif c == "`" and src.startswith("${", j):
                    k, depth = j + 2, 1
                    while depth:
                        if src[k] in "\"'`":  # string binnen de expressie overslaan
                            q, k = src[k], k + 1
                            while src[k] != q:
                                k += 2 if src[k] == "\\" else 1
                        depth += {"{": 1, "}": -1}.get(src[k], 0)
                        k += 1
                    out += _js_strings(src[j + 2:k - 1])
                    buf.append("\0")
                    j = k
                else:
                    buf.append(src[j])
                    j += 1
            out.append((c, "".join(buf)))
            i = j + 1
            continue
        if c == "/" and re.search(r"[(,=:!&|?]\s*$", src[:i]) and src[i + 1] not in "/*":
            m = re.match(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\n\\\[])+/[a-z]*", src[i:])  # reguliere expressie
            if m:
                i += m.end()
                continue
        i += 1
    return out


def _t_keys(src: str) -> list[str]:
    """De teksten in het eerste argument van elke t(...) in app.js (ook beide kanten van a ? "x" : "y")."""
    keys = []
    for m in re.finditer(r"(?<![\w.$])t\(", src):
        i, depth = m.end(), 1
        while depth:
            ch = src[i]
            if ch in "\"'`":
                q, i = ch, i + 1
                while src[i] != q:
                    i += 2 if src[i] == "\\" else 1
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 1:
                break
            i += 1
        for q, text in _js_strings(src[m.end():i if depth else i - 1]):
            assert q != "`", "sleutel van t() moet een vaste tekst zijn: " + text
            keys.append(text.replace("\\'", "'").replace('\\"', '"'))
    return keys


def _needed_keys() -> set[str]:
    keys = set()
    for js in ("app.js", "login.js"):  # login.js: de inlogpagina (sinds 9.3b2)
        keys.update(_t_keys((ROOT / "spotapp/static" / js).read_text(encoding="utf-8")))

    class Page(HTMLParser):
        skip = 0

        def handle_starttag(self, tag, attrs):
            self.skip += tag in ("script", "style")
            keys.update(v.strip() for a, v in attrs if a in ("placeholder", "title") and v)

        def handle_endtag(self, tag):
            self.skip -= tag in ("script", "style")

        def handle_data(self, data):
            if not self.skip and data.strip():
                keys.add(data.strip())

    for html in ("index.html", "login.html"):
        Page().feed((ROOT / "spotapp/static" / html).read_text(encoding="utf-8"))
    for f in sorted((ROOT / "spotapp").glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("tr", "N_") and node.args:
                a = node.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    keys.add(a.value)
    keys.update(spotnet.CATEGORY_LABELS.values())
    for table in (spotnet.GENRE_D, spotnet.GENRE_D_MUSIC, spotnet.GENRE_D_GAMES, spotnet.GENRE_B_APPS):
        keys.update(table.values())
    for extra in spotnet.FILTER_EXTRA.values():  # keuzes die er alleen voor een filter bij zijn (9.6.4)
        for options in extra.values():
            keys.update(options.values())
    for extra in spotnet.SHOW_EXTRA.values():  # oude nummers die alleen in een geopende spot te zien zijn (10.1)
        for names in extra.values():
            keys.update(names.values())
    keys.add("Compleet")  # serie zonder seizoen (series.ep_label)
    for _, _, label, fields in spotnet.POST_KINDS.values():  # spot plaatsen (app.post_kinds)
        keys.add(label)
        for _, name, options, _, translate in fields:
            keys.add(name)
            if translate:
                keys.update(options.values())
    return keys - NEUTRAL


def test_translations_complete():
    """Elke Nederlandse tekst in de interface en de meldingen heeft een Engelse vertaling. Voor elke taal:
    dezelfde plaatshouders en HTML-tags, en niets wat niet (meer) gebruikt wordt. Een andere taal dan
    Engels mag regels overslaan (die blijven Nederlands)."""
    needed = _needed_keys()
    shape = lambda s: (sorted(re.findall(r"\{\w+\}", s)), re.findall(r"</?\w+[^>]*>", s))
    files = sorted((ROOT / "spotapp/static/lang").glob("*.json"))
    assert "en.json" in [p.name for p in files]
    for p in files:
        d = json.loads(p.read_text(encoding="utf-8"))
        assert {"_name", "_locale", "_thousands", "_date"} <= set(d), p.name
        assert sorted(k for k in d if not k.startswith("_") and k not in needed) == [], p.name
        assert [k for k in d if not k.startswith("_") and shape(k) != shape(d[k])] == [], p.name
        if p.name == "en.json":
            assert sorted(needed - set(d)) == []


def test_i18n_functions():
    assert i18n.languages() == [{"code": "nl", "name": "Nederlands"}, {"code": "en", "name": "English"}]
    assert i18n.from_accept("nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7") == "nl"
    assert i18n.from_accept("en-US,en;q=0.9,nl;q=0.8") == "en"
    assert i18n.from_accept("de-DE,de;q=0.9") == "en"         # taal die we niet hebben: Engels
    assert i18n.from_accept("de;q=0.9, nl;q=0.5") == "nl"
    assert i18n.from_accept("nl;q=0, en;q=0.1") == "en" and i18n.from_accept("") is None
    assert i18n.resolve("nl", "en-US") == "nl" and i18n.resolve("", "en-US") == "en" and i18n.resolve("xx", None) == "nl"
    assert i18n.tr("{n} spots", n=3) == "3 spots" and i18n.num(1234567) == "1.234.567"
    with taal("en"):
        assert i18n.tr("Instellingen") == "Settings" and i18n.tr("Bestaat niet {x}", x=1) == "Bestaat niet 1"
        assert i18n.tr("{n} reacties gewist", n=5) == "5 comments deleted" and i18n.num(1234567) == "1,234,567"
        # meldingen uit de kern
        assert i18n.tr_msg("0 Vul eerst je Usenet-server en inloggegevens in bij Instellingen") \
            == "First fill in your Usenet server and login details in Settings"
        assert i18n.tr_msg("481 Inloggen mislukt: Authentication failed") == "481 Login failed: Authentication failed"
        assert i18n.tr_msg("SABnzbd niet bereikbaar op http://localhost:8080/api: [Errno 111] Connection refused") \
            == "SABnzbd not reachable at http://localhost:8080/api: [Errno 111] Connection refused"
        assert i18n.tr_msg("SABnzbd: onbekende fout") == "SABnzbd: unknown error"
        assert i18n.tr_msg("[Errno 11001] getaddrinfo failed") == "[Errno 11001] getaddrinfo failed"
        assert i18n.fmt("Geschiedenis ophalen: terug tot {date} · {n} spots erbij · {pct}%",
                        {"date": 0, "n": 12345, "pct": 45.4}) == "Fetching history: back to ... · 12,345 spots added · 45%"
    assert i18n.tr_msg("0 Spot niet gevonden") == "Spot niet gevonden"  # Nederlands: alleen de nietszeggende code 0 weg
    assert i18n.current() == "nl"


def test_language_per_request(tmp_path):
    app = create_app(db_path=str(tmp_path / "l.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    en = {"accept-language": "en-GB,en;q=0.9"}
    d = c.get("/api/lang", headers=en).json()
    assert d["lang"] == "en" and d["locale"] == "en-GB" and d["dict"]["Vernieuwen"] == "Refresh" and d["choice"] == ""
    d = c.get("/api/lang", headers={"accept-language": "nl-NL,nl;q=0.9"}).json()
    assert d["lang"] == "nl" and d["dict"] == {} and [x["code"] for x in d["languages"]] == ["nl", "en"]
    assert c.get("/api/lang").json()["lang"] == "nl"  # geen voorkeur (geen browser): Nederlands
    assert c.get("/api/series/bestaat-niet", headers=en).json()["detail"] == "Series not found"
    assert c.get("/api/series/bestaat-niet").json()["detail"] == "Serie niet gevonden"
    assert c.get("/api/settings", headers={**en, "host": "evil.example:8765"}).text.startswith("Refused:")
    # De keuze in Instellingen gaat voor de browser
    assert c.post("/api/settings", json={"language": "nl"}).json()["language"] == "nl"
    assert c.get("/api/series/bestaat-niet", headers=en).json()["detail"] == "Serie niet gevonden"
    assert c.get("/api/lang", headers=en).json()["choice"] == "nl"
    assert c.post("/api/settings", json={"language": "en"}).json()["language"] == "en"
    assert c.get("/api/lang").json()["lang"] == "en"
    assert c.post("/api/settings", json={"language": "xx"}).json()["language"] == ""  # onbekend: automatisch
    assert c.get("/api/lang").json()["lang"] == "nl"


def test_page_visible_at_once_in_dutch(tmp_path):
    """Sinds 9.2: in het Nederlands staat de pagina (met de zoekbalk) er meteen; alleen in een andere taal
    blijft hij onzichtbaar tot de vertalingen er zijn, anders flitst eerst de Nederlandse tekst voorbij."""
    app = create_app(db_path=str(tmp_path / "p.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    nl = c.get("/", headers={"accept-language": "nl-NL,nl;q=0.9"})
    assert nl.status_code == 200 and nl.headers["content-type"].startswith("text/html")
    # no-store sinds 9.3b2: de pagina bevat het CSRF-token (zie auth.py)
    assert nl.headers["cache-control"] == "no-store" and "content-security-policy" in nl.headers
    assert "<body>" in nl.text and "i18n-wait" not in nl.text and 'id="q"' in nl.text
    assert 'class="i18n-wait"' in c.get("/", headers={"accept-language": "en-GB,en;q=0.9"}).text
    assert c.post("/api/settings", json={"language": "en"}).status_code == 200  # keuze in Instellingen
    assert 'class="i18n-wait"' in c.get("/", headers={"accept-language": "nl"}).text


def test_sync_message_in_language(env3):
    client, svc, db, srv = env3
    svc.sync()
    assert svc.status.message.startswith("Klaar: 2 nieuwe spots")  # de kern blijft Nederlands
    en = {"accept-language": "en"}
    assert client.get("/api/status", headers=en).json()["sync"]["message"] == "Done: 2 new spots"
    assert client.get("/api/status").json()["sync"]["message"] == "Klaar: 2 nieuwe spots"
    db.save_settings({"nntp_pass": "fout"})
    svc.server_changed()
    svc.sync()
    msg = client.get("/api/status", headers=en).json()["sync"]["message"]
    assert msg.startswith("Sync failed: ") and "Login failed" in msg, msg
    # Een fout bij versturen komt vertaald terug
    db.save_settings({"sab_apikey": ""})
    assert client.post("/api/send", json={"messageids": ["w1@spot.net"]}, headers=en).json()["detail"] \
        == "First fill in the SABnzbd API key in Settings"


def test_theme_setting(tmp_path):
    """Thema: automatisch (zoals Windows of de telefoon) of altijd licht/donker, meteen goed in de pagina."""
    app = create_app(db_path=str(tmp_path / "t.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = TestClient(app)
    assert c.get("/api/settings").json()["theme"] == "auto"
    assert 'data-theme' not in c.get("/").text.split(">", 2)[1]
    for theme in ("dark", "light"):
        assert c.post("/api/settings", json={"theme": theme}).json()["theme"] == theme
        assert f'<html lang="nl" data-theme="{theme}">' in c.get("/").text
    assert c.post("/api/settings", json={"theme": "paars\"><script>"}).json()["theme"] == "auto"
    assert "data-theme" not in c.get("/").text.split(">", 2)[1]
