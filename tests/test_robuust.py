"""Robuuster ophalen en kleine verbeteringen (9.6.1b2 en 9.6.1b3): ongewone koppen en waarden van Usenet, het eerste
wachtwoord, instellingen bij Beveiliging, de Newznab-API en de bestandsnaam van een NZB."""
import json
import logging
import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import newznab, runtime, signing, spotnet
from spotapp.app import create_app
from spotapp.auth import Auth
from spotapp.db import DB
from spotapp.service import SpotService
from spotapp.spotnet import genre_of, spotter_id

sys.path.insert(0, str(Path(__file__).parent))
from fake_nntp import FakeNNTPServer  # noqa: E402
from test_identity import date, signed_from  # noqa: E402
from test_signature import TITLE, _head, b64, message, without_second  # noqa: E402
from test_withdraw import hashcash_mid, key  # noqa: E402

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
PW = "lange zin met woorden"
PHONE = ("192.168.1.20", 50000)
FROM = "P <k@17a09d07z00.1000.1.1700000000.0.S>"
KEY_A = ((1 << 383) | 0xA11CE).to_bytes(48, "big")

# Ongewone koppen
ODD_FROM = [
    "P <k@17a09d07z00.99999999999999999999.1.1700000000.0.S>",
    "P <k@17a09d07z00.9223372036854775808.1.1700000000.0.S>",
    "P <k@17a09d07z00.1\u00b2.1.1700000000.0.S>",
    "P <k@\u00b97a09d07z00.1000.1.1700000000.0.S>",
    "P <k@1\u00b2a09d07z00.1000.1.1700000000.0.S>",
    "P <k@17a09d07z00.1000." + "9" * 5000 + ".1.0.S>",
]
ODD_SUBJECT = ["=?utf-8?b?AAAAA?=", "Film =?utf-8?q?=ZZ?= 2024", "=?x-onbekend?q?abc?="]


def header(i, subject=None, from_=None, date=None):
    t = time.gmtime(time.time() - (1000 - i) * 60)
    return {"num": i, "subject": subject or f"Film.Nummer.{i}.2020.1080p", "from": from_ or FROM,
            "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", t) if date is None else date, "mid": f"m{i}@spot.net"}


# ---------- ophalen ----------

def test_unusual_headers_while_fetching(tmp_path, caplog):
    """Ongewone koppen tussen gewone spots: de gewone spots komen binnen."""
    ov = [header(i) for i in range(1, 11)]
    srv = FakeNNTPServer("free.pt", ov, {}, {})
    try:
        db = DB(tmp_path / "spots.db")
        db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False,
                          "nntp_user": "u", "nntp_pass": "geheim"})
        svc = SpotService(db, tmp_path / "cache")
        svc.sync()
        assert db.count() == 10 and not svc.status.error
        n = 11
        for f in ODD_FROM:
            ov.append(header(n, from_=f))
            n += 1
        for s in ODD_SUBJECT:
            ov.append(header(n, subject=s))
            n += 1
        ov.append(header(n, date=""))  # geen datum: tijdstempel uit de kop
        n += 1
        normal = range(n, n + 25)
        ov += [header(i) for i in normal]
        with caplog.at_level(logging.WARNING, logger="spotapp"):
            svc.sync()
        assert not svc.status.error
        have = {r["messageid"] for r in db.conn().execute("SELECT messageid FROM spots")}
        assert {f"m{i}@spot.net" for i in normal} <= have
        assert db.get_last(spotnet.SPOT_GROUP) == ov[-1]["num"]  # dit stuk hoeft niet nog eens
        svc.sync()
        assert not svc.status.error
        for r in db.conn().execute("SELECT size, stamp FROM spots"):
            assert 0 <= r["size"] < 10 ** 15 and 0 <= r["stamp"] < spotnet.MAX_STAMP
    finally:
        srv.close()


def test_storing_spots_one_by_one_when_needed(tmp_path, monkeypatch):
    db = DB(tmp_path / "spots.db")
    svc = SpotService(db, tmp_path / "cache")
    spots = [spotnet.SpotHeader(messageid=f"s{i}@x", title=f"Film {i} 1080p", hcat=0, subcats={"a": [9]},
                                poster="P", stamp=1_700_000_000 + i, artnum=i, size=1000) for i in range(5)]
    spots[2].size = 1 << 64
    assert svc._add_spots(spots) == 4
    assert db.get_spot("s2@x") is None and db.get_spot("s3@x") is not None


def test_numbers_from_usenet():
    n = spotnet.number
    assert n("1000", 15) == 1000 and n("0", 1) == 0
    assert n("", 5) is None and n("1\u00b2", 5) is None and n("\u0663", 5) is None and n("123456", 5) is None
    assert n("-1", 5) is None and n(" 1", 5) is None
    sp = spotnet.parse_xover_header("Film", "P <k@17a09d07z00.99999999999999999999.1.1700000000.0.S>",
                                    "", "<m@x>")
    assert sp.size == 0 and sp.stamp == 1_700_000_000
    sp = spotnet.parse_xover_header("Film", "P <k@17a09d07z00.1000.99999999999.1.0.S>", "", "<m@x>")
    assert sp.size == 1000 and sp.stamp == 0
    sp = spotnet.parse_xover_header("Film", FROM, "Fri, 31 Dec 9999 23:59:59 +0000", "<m@x>")
    assert sp.stamp == 1_700_000_000  # datum te ver weg: die uit de kop
    assert spotnet.parse_xover_header("Film", "P <k@\u00b97a09d07z00.1000.1.1700000000.0.S>", "", "<m@x>") is None
    assert spotnet.comment_rating("<a.7.b.c@spot.net>") == 7
    assert spotnet.comment_rating("<a.\u00b2.b.c@spot.net>") == 0 and spotnet.comment_rating("<a.11.b.c@x>") == 0
    for s in ODD_SUBJECT:
        spotnet.parse_withdrawal(s, FROM, "", "<m@x>")
        spotnet.check_header(s, FROM, "<m@x>")
    xml = ("<Spotnet><Posting><Title>T</Title><Size>1\u00b2</Size><Created>99999999999999</Created>"
           "<Category>\u00b9<Sub>01a09</Sub></Category></Posting></Spotnet>")
    full = spotnet.parse_spot_xml(xml)
    assert full.size == 0 and full.created == 0


def test_control_characters_leave_the_title():
    sp = spotnet.parse_xover_header("=?utf-8?q?Film=08=0A=00_2024_|_tag=09x?=", "=?utf-8?q?Na=07me?= <" + FROM[3:],
                                    "", "<m@x>")
    assert sp.title.split() == ["Film", "2024"] and sp.tag.split() == ["tag", "x"] and sp.poster.split() == ["Na", "me"]
    for text in (sp.title, sp.tag, sp.poster):
        assert not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text), repr(text)


# ---------- Newznab ----------

def test_newznab_answer_stays_valid_xml():
    rows = [{"messageid": "a\x01@b", "title": "Film\x08.2026\x1b.1080p\ufffe", "size": 1, "stamp": 10 ** 15,
             "category": "films", "resolution": 1080, "subcats": {}, "poster": "p\x00"}]
    root = ET.fromstring(newznab.rss(rows, "http://h", "k", 0, 1))
    assert root.find("channel/item/title").text == "Film.2026.1080p"
    ET.fromstring(newznab.xml_error(300, "fout\x08"))


@pytest.fixture
def signed_app(tmp_path):
    a = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)

    def spot(mid, title, sig, artnum):
        return spotnet.SpotHeader(messageid=mid, title=title, hcat=0, subcats={"a": [9], "z": [0]}, poster="Alfa",
                                  stamp=int(time.time()) - 3600 * artnum, artnum=artnum, size=1 << 30,
                                  key=KEY_A, sig=sig)
    a.state.db.add_spots([spot("goed@x", "Matrix 1999 1080p", spotnet.SIG_VALID, 1),
                          spot("fout@x", "Matrix 1999 2160p", spotnet.SIG_INVALID, 2),
                          spot("onbekend@x", "Matrix 1999 720p", spotnet.SIG_UNKNOWN, 3)], genre_of)
    return a


def test_wrong_signature_not_offered_through_newznab(signed_app, monkeypatch):
    app = signed_app
    c = TestClient(app)
    assert c.post("/api/settings", json={"newznab_enabled": True}).status_code == 200
    key = c.get("/api/newznab").json()["key"]
    monkeypatch.setattr(app.state.svc, "get_nzb", lambda mid: b"<nzb/>")
    monkeypatch.setattr(app.state.svc, "spot_full", lambda mid: spotnet.SpotFull(key=KEY_A, signed=spotnet.SIG_VALID))
    nz = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    root = ET.fromstring(nz.get("/newznab/api", params={"t": "search", "q": "matrix", "apikey": key}).content)
    assert sorted(i.findtext("title") for i in root.iter("item")) == ["Matrix 1999 1080p", "Matrix 1999 720p"]
    r = nz.get("/newznab/api", params={"t": "get", "id": "fout@x", "apikey": key})
    assert ET.fromstring(r.content).attrib["code"] == "300"
    r = nz.get("/newznab/api", params={"t": "get", "id": "goed@x", "apikey": key})
    assert r.status_code == 200 and r.content == b"<nzb/>"
    # In de lijst van de app zelf blijft hij staan (met de waarschuwing als je hem opent)
    rows = c.get("/api/spots", params={"group": False, "q": "matrix"}).json()["groups"]
    assert len([v for g in rows for v in g["variants"]]) == 3


def test_spotter_filter_skips_wrong_signature(signed_app):
    c = TestClient(signed_app)
    spec = json.dumps({"spotters": [spotter_id(KEY_A)]})
    r = c.get("/api/spots", params={"group": False, "spec": spec})
    found = sorted(v["messageid"] for g in r.json()["groups"] for v in g["variants"])
    assert found == ["goed@x", "onbekend@x"]


def test_newznab_looks_at_the_message_like_opening_a_spot(tmp_path):
    """Sinds 9.6.1b3 kijkt Newznab bij het downloaden ook naar het bericht zelf, net als het spotvenster: wat daar
    als "klopt niet" staat, gaat niet naar Sonarr of Radarr. "Niet na te kijken" mag wel. Sinds 9.6.1b4 levert Newznab
    niets zolang het bericht niet op te halen is."""
    t0 = int(time.time()) - 3600
    names = ("goed", "anders", "geen", "eerder")
    mids = {n: hashcash_mid(f"nz{n}") for n in names}
    froms = {n: signed_from("Bart", "bart", TITLE, t0, m) for n, m in mids.items()}
    froms["anders"], froms["geen"] = without_second(froms["anders"]), without_second(froms["geen"])
    froms["eerder"] = signed_from("Bart", "bart", TITLE, t0, hashcash_mid("nzelders"))
    heads, bodies = {}, {}
    for n, m in mids.items():
        bodies[f"nzb-{n}@x"] = spotnet.special_zip(f"<nzb>{n}</nzb>".encode())
        over = {"X_XML": f"<Spotnet><Posting><Title>{TITLE}</Title><NZB><Segment>nzb-{n}@x</Segment></NZB>"
                         "</Posting></Spotnet>"}
        if n == "anders":
            over.update(X_User_Key=signing.pubkey_xml(key("bert")), X_User_Signature=b64(key("bert"), f"<{m}>"))
        if n == "geen":
            over.update(X_User_Key=None, X_User_Signature=None)
        heads[m] = _head(message("bart", m, froms[n], **over))
    srv = FakeNNTPServer("free.pt", [{"num": 100 + i, "subject": TITLE, "from": froms[n], "date": date(t0 + i),
                                      "mid": m} for i, (n, m) in enumerate(mids.items())], heads, bodies)
    db = DB(tmp_path / "nz.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "newznab_enabled": True, "newznab_key": "k" * 32})
    svc = SpotService(db, tmp_path / "cache")
    svc.sync()
    # zoals opgeslagen door een oudere versie
    db.conn().execute("UPDATE spots SET sig = ? WHERE messageid = ?", (spotnet.SIG_VALID, mids["eerder"]))
    db.conn().commit()
    app = create_app(db_path=str(tmp_path / "nz.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    nz = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    get = lambda n: nz.get("/newznab/api", params={"t": "get", "id": mids[n], "apikey": "k" * 32})
    assert get("goed").content == b"<nzb>goed</nzb>" and get("geen").content == b"<nzb>geen</nzb>"
    for n in ("anders", "eerder"):
        assert ET.fromstring(get(n).content).attrib["code"] == "300", n
    # Ook niet als de NZB al eens bewaard is (bijvoorbeeld na zelf downloaden in de app)
    assert TestClient(app).get(f"/api/nzb/{mids['anders']}").content == b"<nzb>anders</nzb>"
    assert ET.fromstring(get("anders").content).attrib["code"] == "300"
    # Is het bericht even niet op te halen, dan niets, ook geen bewaarde NZB (ook niet na een herstart)
    svc._full_cache.clear()
    for n in ("goed", "anders"):
        srv.heads.pop(mids[n])
        assert ET.fromstring(get(n).content).attrib["code"] == "300", n
    srv.heads[mids["goed"]] = _head(message("bart", mids["goed"], froms["goed"],
                                            X_XML=f"<Spotnet><Posting><Title>{TITLE}</Title><NZB><Segment>nzb-goed@x"
                                                  "</Segment></NZB></Posting></Spotnet>"))
    assert get("goed").content == b"<nzb>goed</nzb>"


# ---------- NZB downloaden ----------

@pytest.mark.parametrize("title, plain", [("Фильм 2024 1080p", "2024 1080p"), ("映画", "spot"), ("Café 2024", "Cafe 2024"),
                                          ("Gewone Film 2024", "Gewone Film 2024")])
def test_nzb_file_name_in_any_script(tmp_path, monkeypatch, title, plain):
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    app.state.db.add_spots([spotnet.SpotHeader(messageid="n@x", title=title, hcat=0, subcats={"a": [9]},
                                               poster="P", stamp=int(time.time()), artnum=1, size=1)], genre_of)
    monkeypatch.setattr(app.state.svc, "get_nzb", lambda mid: b"<nzb/>")
    r = TestClient(app).get("/api/nzb/n@x")
    assert r.status_code == 200 and r.content == b"<nzb/>"
    cd = r.headers["content-disposition"]
    assert f'filename="{plain}.nzb"' in cd
    assert ("filename*=UTF-8''" in cd) == (plain != title)


# ---------- Beveiliging ----------

@pytest.fixture
def env(tmp_path):
    authz = Auth(tmp_path)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, auth=authz)
    return app, authz


def pc(app):
    return TestClient(app, base_url="http://127.0.0.1:8765")


def phone(app):
    return TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)


def test_first_password(env, monkeypatch):
    """Het eerste wachtwoord stel je in op de pc zelf (in Docker met --set-password of de instellink)."""
    app, authz = env
    r = pc(app).post("/api/auth/settings", json={"ask_network": False, "confirm": True})
    assert r.status_code == 200 and not authz.ask_network
    c = phone(app)
    assert c.get("/api/settings").status_code == 200
    r = c.post("/api/auth/settings", json={"password": PW, "ask_local": True, "ask_network": True})
    assert r.status_code == 403 and "pc waar Spotvervanger draait" in r.json()["detail"]
    assert not authz.has_password and not authz.ask_local and not authz.ask_network
    assert c.get("/api/transfer").status_code == 403
    monkeypatch.setenv(runtime.ENV, "docker")
    r = c.post("/api/auth/settings", json={"password": PW})
    assert r.status_code == 403 and "--set-password" in r.json()["detail"] and not authz.has_password
    monkeypatch.delenv(runtime.ENV)
    r = pc(app).post("/api/auth/settings", json={"password": PW})
    assert r.status_code == 200 and authz.has_password


def test_less_strict_settings_need_the_current_password(env):
    app, authz = env
    assert pc(app).post("/api/auth/settings", json={"password": PW, "https": True, "idle_min": 60}).status_code == 200
    c = phone(app)
    assert c.post("/api/login", json={"password": PW}).status_code == 200
    for change in ({"https": False}, {"idle_min": 0}, {"idle_min": 480}):
        r = c.post("/api/auth/settings", json=change)
        assert r.status_code == 403 and r.json()["detail"] == "Vul je huidige wachtwoord in", change
    assert authz.https and authz.idle_min == 60
    # Strenger mag zonder
    assert c.post("/api/auth/settings", json={"idle_min": 15}).status_code == 200 and authz.idle_min == 15
    assert c.post("/api/auth/settings", json={"idle_min": 0, "current": PW}).status_code == 200
    assert authz.idle_min == 0
    assert c.post("/api/auth/settings", json={"https": False, "current": PW}).status_code == 200
    assert not authz.https
    # Op de pc zelf, zonder wachtwoordvraag daar: zoals altijd zonder
    assert pc(app).post("/api/auth/settings", json={"https": True}).status_code == 200
    assert pc(app).post("/api/auth/settings", json={"https": False}).status_code == 200


def test_signing_in_when_turning_the_network_password_on(env):
    """Het wachtwoord via het netwerk weer aanzetten mag zonder wachtwoord (het wordt er strenger van). Ingelogd via
    het netwerk ben je, net als bij inloggen, met het wachtwoord."""
    app, authz = env
    me = pc(app)
    assert me.post("/api/auth/settings", json={"password": PW}).status_code == 200
    off = lambda: me.post("/api/auth/settings", json={"ask_network": False, "confirm": True}).status_code == 200
    assert off()
    c = phone(app)
    assert c.get("/api/status").status_code == 200 and c.get("/api/transfer").status_code == 403
    r = c.post("/api/auth/settings", json={"ask_network": True})
    assert r.status_code == 200 and authz.ask_network and not r.json()["logged_in"]
    assert c.get("/api/status").status_code == 401 and c.get("/api/transfer").status_code == 401
    assert off()
    r = c.post("/api/auth/settings", json={"ask_network": True, "current": "niet het wachtwoord"})
    assert r.status_code == 200 and authz.ask_network and not r.json()["logged_in"]
    assert c.get("/api/status").status_code == 401
    assert off()
    r = c.post("/api/auth/settings", json={"ask_network": True, "current": PW})
    assert r.status_code == 200 and r.json()["logged_in"]
    assert c.get("/api/status").status_code == 200 and c.get("/api/transfer").status_code == 200
    # Op de pc zelf blijf je ingelogd als je daar het wachtwoord aanzet, zoals altijd
    r = me.post("/api/auth/settings", json={"ask_local": True})
    assert r.status_code == 200 and r.json()["logged_in"] and me.get("/api/status").status_code == 200


# ---------- sinds 9.6.4 ----------
def test_slow_request_in_the_log_without_values(tmp_path, caplog, monkeypatch):
    """Een trage aanvraag komt in het logboek met zijn pad en de namen van de onderdelen, zonder de waarden."""
    import spotapp.app as appmod
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    clock = iter(range(0, 10 ** 6, 5))
    monkeypatch.setattr(appmod.time, "perf_counter", lambda: next(clock))  # elke aanvraag lijkt seconden te duren
    with caplog.at_level(logging.WARNING, logger="spotapp"):
        assert pc(app).get("/api/spots", params={"q": "eigen zoekwoord", "limit": 5}).status_code == 200
    lines = [r.getMessage() for r in caplog.records if "Trage aanvraag" in r.getMessage()]
    assert lines and all("zoekwoord" not in line for line in lines), lines
    assert any(line.endswith("/api/spots?q&limit") for line in lines), lines


def test_unexpected_answer_gives_only_the_status():
    """Antwoordt er op het adres iets anders dan het downloadprogramma, dan noemt de melding alleen de statuscode."""
    import httpx
    from spotapp.nzbget import NzbGet, NzbGetError
    from spotapp.sab import Sab, SabError
    page = "<html><title>Router</title>iets heel anders</html>"
    for make, kind, answers in (
            (lambda t: Sab("http://nas.local:8080", "sleutel-1234", transport=t), SabError, [httpx.Response(200, text=page)]),
            (lambda t: NzbGet("http://nas.local:6789", "nzbget", "x", transport=t), NzbGetError,
             [httpx.Response(200, text=page), httpx.Response(200, json=["iets", "anders"])])):
        for answer in answers:
            with pytest.raises(kind) as e:
                make(httpx.MockTransport(lambda r, a=answer: a)).version()
            text = str(e.value)
            assert "HTTP 200" in text and "Router" not in text and "anders" not in text, text


def test_nzbget_login_typed_in_the_address_goes_to_its_own_fields(tmp_path):
    """Naam en wachtwoord in het adres van NZBGet (http://naam:wachtwoord@nas:6789) komen in hun eigen velden; het
    adres blijft zonder over, bij het opslaan en ook voor een adres dat een eerdere versie zo bewaarde."""
    from spotapp.app import MASK
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = pc(app)
    r = c.post("/api/settings", json={"download_client": "nzbget", "nzbget_url": " http://piet:lang-wachtwoord@nas:6789 ",
                                      "nzbget_user": "nzbget", "nzbget_pass": ""})
    assert r.status_code == 200, r.text
    shown = c.get("/api/settings").json()
    assert (shown["nzbget_url"], shown["nzbget_user"], shown["nzbget_pass"]) == ("http://nas:6789", "piet", MASK)
    assert "lang-wachtwoord" not in json.dumps(shown) and app.state.db.settings()["nzbget_pass"] == "lang-wachtwoord"
    # Nog eens opslaan zoals de interface dat doet (wachtwoord gemaskeerd): er verandert niets
    assert c.post("/api/settings", json={k: shown[k] for k in ("nzbget_url", "nzbget_user", "nzbget_pass")}).status_code == 200
    s = app.state.db.settings()
    assert (s["nzbget_url"], s["nzbget_user"], s["nzbget_pass"]) == ("http://nas:6789", "piet", "lang-wachtwoord")
    # Zo bewaard door een eerdere versie. Met lege velden gold de inlog uit het adres: die komt in de velden.
    old = tmp_path / "oud"
    old.mkdir()
    db = DB(old / "a.db")
    db.save_settings({"nzbget_url": "http://jan:ouder-wachtwoord@nas:6789/", "nzbget_user": "", "nzbget_pass": ""})
    s = create_app(db_path=str(old / "a.db"), data_dir=str(old), start_scheduler=False).state.db.settings()
    assert (s["nzbget_url"], s["nzbget_user"], s["nzbget_pass"]) == ("http://nas:6789/", "jan", "ouder-wachtwoord")
    # Met ingevulde velden golden die al: dan gaat de inlog alleen uit het adres
    db.save_settings({"nzbget_url": "http://jan:ouder-wachtwoord@nas:6789", "nzbget_user": "kees", "nzbget_pass": "eigen"})
    s = create_app(db_path=str(old / "a.db"), data_dir=str(old), start_scheduler=False).state.db.settings()
    assert (s["nzbget_url"], s["nzbget_user"], s["nzbget_pass"]) == ("http://nas:6789", "kees", "eigen")


def test_kept_files_have_a_maximum(tmp_path, monkeypatch):
    """De mappen met bewaarde NZB's en afbeeldingen groeien niet door: boven de grens gaan de oudste bestanden weg."""
    svc = SpotService(DB(tmp_path / "a.db"), tmp_path / "nzb")
    monkeypatch.setattr(SpotService, "KEEP_MAX_BYTES", 1000)
    monkeypatch.setattr(SpotService, "KEEP_MAX_FILES", 6)
    now = time.time()
    for i in range(3):  # stond er al, van een vorige keer
        p = svc.cache_dir / f"oud{i}.nzb"
        p.write_bytes(b"x" * 100)
        os.utime(p, (now - 1000 + i, now - 1000 + i))

    def keep(name, size, age):
        svc._keep(svc.cache_dir / name, b"x" * size)
        os.utime(svc.cache_dir / name, (now - age, now - age))

    def names():
        return sorted(p.name for p in svc.cache_dir.iterdir())
    keep("a.nzb", 300, 90)
    keep("b.nzb", 300, 80)
    assert names() == ["a.nzb", "b.nzb", "oud0.nzb", "oud1.nzb", "oud2.nzb"]  # 900 bytes: nog onder de grens
    keep("c.nzb", 300, 70)  # 1200 bytes: de oudste weg tot er hooguit 800 staat
    assert names() == ["b.nzb", "c.nzb"]
    for i in range(5):      # daarna telt ook het aantal: het zevende bestand is er een te veel
        keep(f"klein{i}.nzb", 1, 60 - i)
    assert names() == ["klein1.nzb", "klein2.nzb", "klein3.nzb", "klein4.nzb"]
    # De map met afbeeldingen telt apart
    svc.image_dir.mkdir(exist_ok=True)
    svc._keep(svc.image_dir / "p.jpg", b"x" * 900)
    assert [p.name for p in svc.image_dir.iterdir()] == ["p.jpg"] and len(names()) == 4

