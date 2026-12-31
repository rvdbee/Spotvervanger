"""Intrekken van spots (DISPOSE): herkennen, handtekening controleren, verbergen en eenmalig opruimen.

Alle berichten hier zijn nagemaakt en ondertekend met sleutels die de test zelf maakt; zo staan er geen
echte titels of namen in de repository. De moderatorsleutel van Spotnet wordt in de tests vervangen door
een eigen sleutel (de echte privésleutel heeft niemand). De controle zelf is nagerekend op echte berichten
uit free.pt: een moderatorbericht en twee intrekkingen door spotters klopten.
"""
import hashlib
import itertools
import os
import time
from email.utils import formatdate

import pytest

from spotapp import signing, spotnet
from spotapp.db import DB, HIDE_WITHDRAWN
from spotapp.nntp import NNTP
from spotapp.service import SWEEP_KEY, SpotService
from spotapp.spotnet import MODERATOR, Withdrawal, owner_of, parse_withdrawal, spotter_id, withdrawal_applies

from fake_nntp import FakeNNTPServer

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")  # de TestClient heet 'testserver'
DAY = 86400
NOW = int(time.time())
KEYS = {}


def key(name: str) -> dict:
    if name not in KEYS:
        KEYS[name] = signing.generate_key()
    return KEYS[name]


def mod_bytes(k: dict) -> bytes:
    return k["n"].to_bytes((k["n"].bit_length() + 7) // 8, "big")


def sid(name: str) -> str:
    return spotter_id(mod_bytes(key(name)))


def date(stamp: int) -> str:
    return formatdate(stamp, usegmt=True)


def hashcash_mid(prefix: str) -> str:
    """Een message-id waarvan SHA-1 (met punthaken) met 0000 begint, zoals Spotnet vraagt."""
    for i in itertools.count():
        mid = f"{prefix}.0.{i}@spot.net"
        if hashlib.sha1(f"<{mid}>".encode()).hexdigest().startswith("0000"):
            return mid


def spot_from(poster: str, keyname: str | None, stamp: int, mid: str, cat: str = "17a09d07z00") -> str:
    """From-header van een spot; met keyname de eigen sleutel ervoor, zoals nieuwere spots."""
    head = f"{cat}.1000.10.{stamp}.1.NL.SIG"
    if keyname is None:
        return f"{poster} <xyz@{head}>"
    k = key(keyname)
    user_sig = signing.special_b64(signing.sign(k, f"<{mid}>".encode()))
    return f"{poster} <{signing.special_b64(mod_bytes(k))}.{user_sig}@{head}>"


def withdrawal_from(poster: str, signer: str | None, title: str, stamp: int, moderator_key: dict | None = None) -> str:
    """From-header van een intrekbericht (sleutelnummer 2). signer: naam van de eigen sleutel;
    None = een moderatorbericht, ondertekend met moderator_key."""
    header = f"12a01.999.10.{stamp}.1.NL"
    if signer is None:
        sig = signing.sign(moderator_key, (title + header + poster).encode("latin-1"))
        return f"{poster} <10@{header}.{signing.special_b64(sig)}>"
    k = key(signer)
    sig = signing.sign(k, (title + header + poster).encode("latin-1"))
    return f"{poster} <{signing.special_b64(mod_bytes(k))}@{header}.{signing.special_b64(sig)}>"


@pytest.fixture
def modkey(monkeypatch):
    k = signing.generate_key()
    monkeypatch.setattr(spotnet, "MODERATOR_KEY", k["n"])
    return k


# ---------- herkennen en controleren ----------
def test_personal_withdrawal_is_verified():
    title = "DISPOSE oud1@spot.net - Een Film 2026 1080p"
    mid = hashcash_mid("oud1")
    w = parse_withdrawal(title, withdrawal_from("Bart", "bart", title, NOW), date(NOW), f"<{mid}>")
    assert w == Withdrawal(target="oud1@spot.net", messageid=mid, stamp=NOW, spotter=sid("bart"))
    # Een andere titel, afzender of spot dan ondertekend: niet geldig, maar ook nooit een spot
    frm = withdrawal_from("Bart", "bart", title, NOW)
    assert parse_withdrawal(title.replace("oud1", "iemand"), frm, date(NOW), f"<{mid}>").spotter == ""
    assert parse_withdrawal(title, frm.replace("Bart", "Bert", 1), date(NOW), f"<{mid}>").spotter == ""
    # Zonder het rekenwerk (hashcash) in het message-id telt een eigen sleutel niet
    w = parse_withdrawal(title, frm, date(NOW), "<zomaar@spot.net>")
    assert w is not None and w.spotter == "" and w.target == "oud1@spot.net"


def test_moderator_withdrawal(modkey):
    title = "DISPOSE spam1@spot.net - Rommel"
    frm = withdrawal_from("Moderator", None, title, NOW, modkey)
    assert parse_withdrawal(title, frm, date(NOW), "<m1@spot.net>").spotter == MODERATOR
    # Dezelfde handtekening onder een ander doel: ongeldig
    forged = "DISPOSE goed1@spot.net - Rommel"
    assert parse_withdrawal(forged, frm, date(NOW), "<m1@spot.net>").spotter == ""
    # Ondertekend met een andere sleutel dan die van de moderator: ongeldig
    other = withdrawal_from("Moderator", None, title, NOW, signing.generate_key())
    assert parse_withdrawal(title, other, date(NOW), "<m2@spot.net>").spotter == ""


def test_what_counts_as_withdrawal():
    spot = spot_from("Bart", "bart", NOW, "s@spot.net")
    assert parse_withdrawal("Een.Film.2026.1080p | tag", spot, date(NOW), "<s@spot.net>") is None
    assert parse_withdrawal("Remove Background Pro 2.0", spot, date(NOW), "<s@spot.net>") is None
    # Ziet eruit als intrekbericht maar heeft niet sleutel 2: weglaten, niet uitvoeren
    w = parse_withdrawal("dispose s@spot.net - x", spot, date(NOW), "<s2@spot.net>")
    assert w is not None and w.spotter == "" and w.target == "s@spot.net"
    # Sleutel 2 is nooit een spot, ook zonder geldige opdracht
    w = parse_withdrawal("Gewone titel", "X <10@12a01.1.10.1700000000.pEI.mod.SIG>", "", "<k2@spot.net>")
    assert w is not None and w.spotter == "" and w.target == "" and w.stamp == 1700000000
    assert spotnet.withdraw_target("REMOVE <a@b> - c") == "a@b" and spotnet.withdraw_target("Delete me") is None


def test_owner_and_rules():
    assert owner_of(spot_from("Bart", "bart", NOW, "s@spot.net")) == sid("bart") != sid("bert")
    assert owner_of(spot_from("Oud", None, NOW, "s@spot.net")) == "" and owner_of("rommel") == ""
    assert len(sid("bart")) <= 6 and not set(sid("bart")) & set("/+=")
    w = Withdrawal(target="t", messageid="m", stamp=NOW, spotter=sid("bart"))
    assert withdrawal_applies(w, sid("bart"), NOW - 4 * DAY)
    assert not withdrawal_applies(w, sid("bart"), NOW - 6 * DAY)    # te laat
    assert not withdrawal_applies(w, sid("bart"), NOW + 2 * 3600)   # spot van na het intrekbericht
    assert not withdrawal_applies(w, sid("bert"), NOW)              # andermans spot
    assert not withdrawal_applies(w, "", NOW)                       # eigenaar onbekend: niet doen
    mod = Withdrawal(target="t", messageid="m", stamp=NOW, spotter=MODERATOR)
    assert withdrawal_applies(mod, "", NOW - 3000 * DAY)
    assert not withdrawal_applies(Withdrawal(target="t", messageid="m", stamp=NOW), "", NOW)


def test_latin1_title_verifies():
    """De handtekening gaat over de oorspronkelijke bytes: een titel met é (latin-1) moet kloppen."""
    title = "DISPOSE oud2@spot.net - Proefcafé Één"
    mid = hashcash_mid("oud2")
    srv = FakeNNTPServer("free.pt", [{"num": 5, "subject": title, "from": withdrawal_from("Bart", "bart", title, NOW),
                                      "date": date(NOW), "mid": mid, "latin1": True}], {}, {})
    with NNTP("127.0.0.1", srv.port, use_ssl=False) as n:
        n.group("free.pt")
        h = n.xover(1, 10)[0]
        assert h["subject"] == title  # geen geldige UTF-8: dan leesbaar als ISO-8859-1 (sinds 9.1)
        w = parse_withdrawal(h["subject_raw"], h["from_raw"], h["date"], h["messageid"])
        assert w.spotter == sid("bart")  # en de handtekening klopt over de onbewerkte bytes
        assert [x and x["num"] for x in n.xover_each([5, 6])] == [5, None]


def test_encoded_title_verifies():
    """Een titel met RFC 2047-woorden: ondertekend over de bytes erachter (zoals Spotweb controleert)."""
    title = "DISPOSE oud3@spot.net - Caf\xe9"
    mid = hashcash_mid("oud3")
    frm = withdrawal_from("Bart", "bart", title, NOW)
    w = parse_withdrawal("DISPOSE oud3@spot.net - =?ISO-8859-1?Q?Caf=E9?=", frm, date(NOW), f"<{mid}>")
    assert w.spotter == sid("bart") and w.target == "oud3@spot.net"


# ---------- ophalen ----------
def _server(entries):
    ov = [{"num": i, "subject": t, "from": f, "date": date(st), "mid": m}
          for i, (t, f, st, m) in enumerate(entries, start=100)]
    return FakeNNTPServer("free.pt", ov, {}, {})


def _svc(tmp_path, srv):
    db = DB(tmp_path / "w.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    return SpotService(db, tmp_path / "cache"), db


def _visible(db):
    return sorted(s["messageid"] for s in db.query_spots())


def _scenario(modkey):
    """Spots en intrekberichten: (titel, From, datum, message-id)."""
    t0 = NOW - 3 * DAY
    spots = [
        ("Film.A.2026.1080p", spot_from("Bart", "bart", t0, "a@spot.net"), t0, "a@spot.net"),
        ("Film.B.2026.1080p", spot_from("Bert", "bert", t0, "b@spot.net"), t0, "b@spot.net"),
        ("Film.C.2020.720p", spot_from("Oud", None, t0, "c@spot.net"), t0, "c@spot.net"),
        ("Film.D.2026.1080p", spot_from("Bart", "bart", NOW - 9 * DAY, "d@spot.net"), NOW - 9 * DAY, "d@spot.net"),
        ("Show.S01E02.1080p", spot_from("Bart", "bart", t0, "e@spot.net"), t0, "e@spot.net"),
    ]
    ws = []
    for i, (title, signer, target) in enumerate([
            ("DISPOSE a@spot.net - Film.A.2026.1080p", "bart", "a"),        # eigen spot: weg
            ("DISPOSE b@spot.net - Film.B.2026.1080p", "bart", "b"),        # andermans spot: blijft
            ("dispose d@spot.net - Film.D.2026.1080p", "bart", "d"),        # te laat (9 dagen): blijft
            ("DISPOSE e@spot.net - Show.S01E02.1080p", "bart", "e")]):      # eigen aflevering: weg
        mid = hashcash_mid(f"w{i}")
        ws.append((title, withdrawal_from("Bart", signer, title, NOW), NOW, mid))
    mod = "DISPOSE c@spot.net - Film.C.2020.720p"
    ws.append((mod, withdrawal_from("Moderator", None, mod, NOW, modkey), NOW, "mod1@spot.net"))
    fake = "DISPOSE b@spot.net - Film.B.2026.1080p"  # nagemaakte moderator: telt niet
    ws.append((fake, withdrawal_from("Moderator", None, fake, NOW, signing.generate_key()), NOW, "mod2@spot.net"))
    return spots, ws


def test_sync_hides_withdrawn_spots(tmp_path, modkey):
    spots, ws = _scenario(modkey)
    srv = _server(spots + ws)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    assert _visible(db) == ["b@spot.net", "d@spot.net"]  # geen DISPOSE-regels, geen ingetrokken spots
    assert db.hidden_counts() == {"total": 0, "blocked": 0, "new": 0, "withdrawn": 3, "keys": 0, "lists": 0, "bare": 0}
    assert db.get_spot("a@spot.net")["hidden"] == HIDE_WITHDRAWN and db.count() == 2
    assert db.shows_list() == [] and (db.runtime_get(SWEEP_KEY) or {}).get("done")


def test_forward_sync_uses_stored_owner(tmp_path, modkey):
    """Spot eerst, intrekbericht later: wie de spot plaatste, staat sinds 9.3b5 bij de spot (geen extra vraag)."""
    spots, ws = _scenario(modkey)
    srv = _server(spots)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    assert len(_visible(db)) == 5
    srv.overview.extend({"num": 200 + i, "subject": t, "from": f, "date": date(st), "mid": m}
                        for i, (t, f, st, m) in enumerate(ws))
    n_cmds = len(srv.commands)
    svc.sync()
    assert _visible(db) == ["b@spot.net", "d@spot.net"]
    assert not any(c.startswith("XOVER 100-100") for c in srv.commands[n_cmds:])


def test_forward_sync_looks_up_owner(tmp_path, modkey):
    """Een spot van een oudere versie (nog niet nagekeken): wie hem plaatste, komt dan van de server (XOVER)."""
    spots, ws = _scenario(modkey)
    srv = _server(spots)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    db.conn().execute("UPDATE spots SET key_id = NULL, sig = 0")
    db.conn().commit()
    db.runtime_set("id_backfill", {"done": True, "top": 10**9})  # aanvullen even niet
    srv.overview.extend({"num": 200 + i, "subject": t, "from": f, "date": date(st), "mid": m}
                        for i, (t, f, st, m) in enumerate(ws))
    svc.sync()
    assert _visible(db) == ["b@spot.net", "d@spot.net"]
    assert any(c.startswith("XOVER 100-100") for c in srv.commands)  # eigenaar van spot a opgevraagd
    # Is het bericht er op dat artikelnummer niet meer, dan op message-id (HEAD)
    assert svc._reread(None, {"a@spot.net": 100}) == {}


def test_history_withdrawal_before_spot(tmp_path, modkey):
    """De geschiedenis gaat van nieuw naar oud: het intrekbericht komt binnen vóór de spot zelf."""
    spots, ws = _scenario(modkey)
    srv = _server(spots + ws)
    svc, db = _svc(tmp_path, srv)
    svc.sync(chunk=3)  # kleine porties: intrekberichten (nieuwste artikelen) eerst
    assert _visible(db) == ["b@spot.net", "d@spot.net"]


def test_sweep_cleans_up_old_database(tmp_path, modkey):
    """Een database van voor 9.0: daarin staan intrekberichten als spot. Eén keer opruimen."""
    spots, ws = _scenario(modkey)
    entries = spots + ws + [("Remove Background Pro 2.0", spot_from("Bart", "bart", NOW, "r@spot.net"), NOW, "r@spot.net")]
    srv = _server(entries)
    svc, db = _svc(tmp_path, srv)
    # Zoals een oudere versie ze opsloeg: alles als spot, zonder te kijken
    db.add_spots([spotnet.parse_xover_header(t, f, date(st), f"<{m}>", i) for i, (t, f, st, m) in enumerate(entries, 100)],
                 spotnet.genre_of)
    db.set_last("free.pt", 100 + len(entries) - 1)
    db.set_last("free.pt:low", 100)
    assert len(_visible(db)) == len(entries) and db.shows_list()
    # Het eerste intrekbericht is van de server verdwenen (op dat nummer staat iets anders): via HEAD
    first = ws[0]
    srv.overview[len(spots)]["mid"] = "iets-anders@spot.net"
    srv.heads[first[3]] = [f"From: {first[1]}", f"Subject: {first[0]}", f"Date: {date(first[2])}",
                           f"Message-ID: <{first[3]}>"]
    svc.sync()
    assert _visible(db) == ["b@spot.net", "d@spot.net", "r@spot.net"]
    assert any(c.startswith("HEAD <" + first[3]) for c in srv.commands)
    state = db.runtime_get(SWEEP_KEY)
    assert state["done"] and state["removed"] == len(ws) and state["hidden"] == 3
    assert db.shows_list() == []  # de aflevering is ingetrokken, het DISPOSE-bericht is weg
    # De tellers kloppen weer: alleen echte spots, per afzender
    assert db.count() == 3 and db.conn().execute("SELECT n FROM posters WHERE name = 'Bart'").fetchone()[0] == 4
    # Een tweede keer gebeurt er niets meer
    n_cmds = len(srv.commands)
    svc.sync()
    assert not any(c.startswith("HEAD") for c in srv.commands[n_cmds:])


def test_blocked_api_shows_withdrawn(tmp_path, modkey):
    from fastapi.testclient import TestClient
    from spotapp.app import create_app
    spots, ws = _scenario(modkey)
    srv = _server(spots + ws)
    svc, db = _svc(tmp_path, srv)
    svc.sync()
    client = TestClient(create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    assert client.get("/api/blocked").json()["hidden"]["withdrawn"] == 3
    assert client.get("/api/status").json()["hidden"] == 0  # de teller bovenaan gaat over afzenders


def test_spot_titled_delete_is_a_spot(tmp_path):
    """#26: een gewone spot (zonder sleutelnummer 2) die "Delete iemand@... - uitleg" heet, is gewoon een spot:
    bij het ophalen en bij het eenmalig opruimen. Een nagemaakt DISPOSE-bericht blijft weg."""
    frm = spot_from("Bart", "bart", NOW, "h@spot.net")
    assert parse_withdrawal("Delete iemand@voorbeeld.nl - uitleg", frm, date(NOW), "<h@spot.net>") is None
    assert parse_withdrawal("Remove x@y.nl - z", frm, date(NOW), "<h@spot.net>") is None
    assert parse_withdrawal("DISPOSE x@y.nl - z", frm, date(NOW), "<h@spot.net>").spotter == ""
    entries = [("Delete iemand@voorbeeld.nl - uitleg", frm, NOW, "h@spot.net"),
               ("DISPOSE b@spot.net - nep", spot_from("Nep", "nep", NOW, "n@spot.net"), NOW, "n@spot.net"),
               ("DISPOSE weg@spot.net - verlopen", spot_from("Oud", "oud", NOW, "v@spot.net"), NOW, "v@spot.net"),
               ("Remove weg@spot.net - verlopen", spot_from("Oud", "oud", NOW, "r@spot.net"), NOW, "r@spot.net")]
    srv = _server(entries)
    svc, db = _svc(tmp_path, srv)
    db.add_spots([spotnet.parse_xover_header(t, f, date(st), f"<{m}>", i) for i, (t, f, st, m) in enumerate(entries, 100)],
                 spotnet.genre_of)
    db.set_last("free.pt", 100 + len(entries) - 1)
    db.set_last("free.pt:low", 100)
    # De laatste twee staan niet meer op de server: dan beslist de titel. (Onder die nummers staat nu iets dat geen
    # spot is: sinds 9.6.2 loopt het ophalen de laatste nummers nog eens na, en een spot zou er dan bijkomen.)
    for i in (2, 3):
        srv.overview[i].update(mid=f"iets-anders{i}@voorbeeld.nl", subject="iets anders", **{"from": "Iemand <a@b.nl>"})
    svc.sync()
    assert _visible(db) == ["h@spot.net", "r@spot.net"]
