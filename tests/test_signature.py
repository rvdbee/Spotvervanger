"""Handtekeningen van spots met een eigen sleutel (sinds 9.6b3): naast de kop ook de handtekening over het
message-id, bij het ophalen (achter de sleutel in de From-header) en bij het openen van de spot (X-User-Key en
X-User-Signature), zoals Spotnet en Spotweb die nakijken.

Alle spots hier zijn nagemaakt en ondertekend met sleutels die de test zelf maakt."""
import os
import time

from fastapi.testclient import TestClient

from spotapp import nntp, signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB
from spotapp.service import SpotService
from spotapp.spotnet import SIG_INVALID, SIG_TODO, SIG_UNKNOWN, SIG_VALID, check_header, check_message

from fake_nntp import FakeNNTPServer
from test_identity import date, signed_from
from test_withdraw import hashcash_mid, key, mod_bytes

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
NOW = int(time.time())
TITLE = "Een Film 2026"


def b64(k: dict, text: str) -> str:
    return signing.special_b64(signing.sign(k, text.encode()))


def without_second(frm: str) -> str:
    """Dezelfde From-header, met alleen de sleutel voor de @ (zonder handtekening erachter)."""
    local = frm[frm.rfind("<") + 1:frm.rfind("@")]
    return frm.replace(local, local.split(".")[0], 1)


def message(keyname: str, mid: str, frm: str | None = None, **over) -> list[tuple[str, str]]:
    """De headers van een spot zoals de server ze geeft. Met over vervang je een header, of laat je hem weg (None)."""
    k = key(keyname)
    h = {"From": frm or signed_from("Bart", keyname, TITLE, NOW, mid), "Subject": TITLE, "Message-ID": f"<{mid}>",
         "X-XML": "<Spotnet><Posting><Title>Een Film 2026</Title></Posting></Spotnet>",
         "X-XML-Signature": b64(k, "xml"), "X-User-Key": signing.pubkey_xml(k), "X-User-Signature": b64(k, f"<{mid}>")}
    h.update({name.replace("_", "-"): v for name, v in over.items()})
    return [(name, v) for name, v in h.items() if v is not None]


# ---------- bij het ophalen ----------
def test_check_header_second_signature():
    mid, other = hashcash_mid("s1"), hashcash_mid("s2")
    k = mod_bytes(key("bart"))
    frm = signed_from("Bart", "bart", TITLE, NOW, mid)
    assert check_header(TITLE, frm, f"<{mid}>") == (k, SIG_VALID)
    # Zonder handtekening achter de sleutel: alleen de kop telt, zoals voorheen
    assert check_header(TITLE, without_second(frm), mid) == (k, SIG_VALID)
    # Staat hij er wel, dan hoort hij bij dit message-id en bij deze sleutel
    assert check_header(TITLE, frm, other) == (k, SIG_INVALID)
    wrong_key = frm.replace(b64(key("bart"), f"<{mid}>"), b64(key("bert"), f"<{mid}>"), 1)
    assert wrong_key != frm and check_header(TITLE, wrong_key, mid) == (k, SIG_INVALID)
    unreadable = frm.replace(b64(key("bart"), f"<{mid}>"), "geen*base64", 1)
    assert check_header(TITLE, unreadable, mid) == (k, SIG_INVALID)
    # De kop zelf gaat nog steeds voor
    assert check_header("Een Andere Film", frm, mid) == (k, SIG_INVALID)


def test_check_header_own_spot_and_withdrawal_unchanged():
    """Wat de app zelf plaatst, klopt volledig; een spot zonder eigen sleutel verandert niet."""
    k = key("eigen")
    mid, article = spotnet.build_spot("Proefserie S01E01", "Proefzender", "NL", "Tekst", "", 0, "a09d07z01", 1000,
                                      (0, 0, []), ["nzb@spot.net"], k, "Spotvervanger", now=NOW)
    headers = nntp.parse_headers(article.split(b"\r\n\r\n", 1)[0].split(b"\r\n"))
    get = dict(headers)
    assert check_header(get["Subject"], get["From"], mid) == (mod_bytes(k), SIG_VALID)
    assert check_message(headers, mid) == (mod_bytes(k), SIG_VALID)
    old = f"Oud <xyz@17a09d07z00.1000.10.{NOW}.1.NL.SIG>"
    assert check_message([("From", old), ("Subject", "Oude Film")], "o@spot.net") == (b"", SIG_UNKNOWN)
    assert check_message([("Subject", "Zonder afzender")], "o@spot.net") == (b"", SIG_UNKNOWN)


# ---------- bij het openen ----------
def test_check_message():
    mid, other = hashcash_mid("m1"), hashcash_mid("m2")
    bart, bert = key("bart"), key("bert")
    k = mod_bytes(bart)
    frm = signed_from("Bart", "bart", TITLE, NOW, mid)
    bare = without_second(frm)
    assert check_message(message("bart", mid), mid) == (k, SIG_VALID)
    assert check_message(message("bart", mid), f"<{mid}>") == (k, SIG_VALID)
    # Eén handtekening over het message-id is genoeg: in de From-header, of in X-User-Signature
    assert check_message(message("bart", mid, bare), mid) == (k, SIG_VALID)
    assert check_message(message("bart", mid, X_User_Key=None, X_User_Signature=None), mid) == (k, SIG_VALID)
    assert check_message(message("bart", mid, bare, X_User_Key=None), mid) == (k, SIG_VALID)
    # X-User-Key als losse modulus, zoals oudere programma's hem meesturen
    assert check_message(message("bart", mid, bare, X_User_Key=signing.special_b64(k)), mid) == (k, SIG_VALID)
    # Geen handtekening over het message-id: niet na te kijken
    assert check_message(message("bart", mid, bare, X_User_Signature=None), mid) == (k, SIG_UNKNOWN)
    assert check_message(message("bart", mid, bare, X_User_Key=None, X_User_Signature=None), mid) == (k, SIG_UNKNOWN)
    # X-User-Signature over de tekst van X-XML-Signature (oudere programma's): ook niet na te kijken
    xml_sig = b64(bart, "xml")
    for text in (xml_sig, xml_sig.replace("-s", "/").replace("-p", "+")):
        old_way = message("bart", mid, bare, X_XML_Signature=xml_sig, X_User_Signature=b64(bart, text))
        assert check_message(old_way, mid) == (k, SIG_UNKNOWN)
    # Een andere sleutel in X-User-Key, of een handtekening die nergens bij hoort: klopt niet
    assert check_message(message("bart", mid, X_User_Key=signing.pubkey_xml(bert)), mid) == (k, SIG_INVALID)
    assert check_message(message("bart", mid, bare, X_User_Key="<RSAKeyValue>rommel</RSAKeyValue>"), mid) == (k, SIG_INVALID)
    assert check_message(message("bart", mid, bare, X_User_Signature=b64(bert, f"<{mid}>")), mid) == (k, SIG_INVALID)
    assert check_message(message("bart", mid, bare, X_User_Signature=b64(bart, f"<{other}>")), mid) == (k, SIG_INVALID)
    assert check_message(message("bart", mid, X_User_Signature="geen*base64"), mid) == (k, SIG_INVALID)
    assert check_message(message("bart", mid, bare, X_User_Signature=b64(bart, f"<{other}>"), X_XML_Signature=None),
                         mid) == (k, SIG_INVALID)
    # De handtekening in de From-header hoort bij dit message-id
    assert check_message(message("bart", other, frm), other) == (k, SIG_INVALID)
    assert check_message(message("bart", mid), other) == (k, SIG_INVALID)
    # Een onbruikbare sleutel
    big = signing.special_b64(b"\x01" * 1024)
    assert check_message([("From", f"X <{big}.s@17a09.1.10.{NOW}.1.NL.SIG>")], mid) == (b"", SIG_INVALID)
    assert check_message([("From", f"X <{'*' * 60}@17a09.1.10.{NOW}.1.NL.SIG>")], mid) == (b"", SIG_INVALID)


# ---------- in de app ----------
def _head(headers: list[tuple[str, str]]) -> list[str]:
    return [f"{name}: {v}" for name, v in headers]


def test_spot_detail_shows_message_status(tmp_path):
    t0 = NOW - 3600
    mids = {name: hashcash_mid(f"d{name}") for name in ("ok", "geen", "anders", "kop")}
    froms = {name: signed_from("Bart", "bart", TITLE, t0, mid) for name, mid in mids.items()}
    froms["geen"], froms["anders"] = without_second(froms["geen"]), without_second(froms["anders"])
    froms["kop"] = signed_from("Bart", "bart", TITLE, t0, hashcash_mid("elders"))  # hoort bij een ander bericht
    heads = {
        mids["ok"]: _head(message("bart", mids["ok"], froms["ok"])),
        mids["geen"]: _head(message("bart", mids["geen"], froms["geen"], X_User_Key=None, X_User_Signature=None)),
        mids["anders"]: _head(message("bart", mids["anders"], froms["anders"],
                                      X_User_Key=signing.pubkey_xml(key("bert")),
                                      X_User_Signature=b64(key("bert"), f"<{mids['anders']}>"))),
        mids["kop"]: _head(message("bart", mids["kop"], froms["kop"])),
        "oud@spot.net": ["From: Oud <xyz@17a09d07z00.1000.10.1.1.NL.SIG>", "Subject: Oude Film",
                         "X-XML: <Spotnet><Posting><Title>Oude Film</Title></Posting></Spotnet>"],
    }
    ov = [{"num": 100 + i, "subject": TITLE, "from": froms[name], "date": date(t0 + i), "mid": mid}
          for i, (name, mid) in enumerate(mids.items())]
    ov.append({"num": 200, "subject": "Oude Film", "from": "Oud <xyz@17a09d07z00.1000.10.1.1.NL.SIG>",
               "date": date(t0), "mid": "oud@spot.net"})
    srv = FakeNNTPServer("free.pt", ov, heads, {})
    db = DB(tmp_path / "sig.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    svc = SpotService(db, tmp_path / "cache")
    svc.sync()
    client = TestClient(create_app(db_path=str(tmp_path / "sig.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    detail = {name: client.get(f"/api/spot/{mid}").json() for name, mid in mids.items()}
    assert all(d["spotter"] == spotnet.spotter_id(mod_bytes(key("bart"))) for d in detail.values())
    assert (detail["ok"]["sig"], detail["ok"]["signed"]) == (SIG_VALID, SIG_VALID)
    assert (detail["geen"]["sig"], detail["geen"]["signed"]) == (SIG_VALID, SIG_UNKNOWN)
    assert (detail["anders"]["sig"], detail["anders"]["signed"]) == (SIG_VALID, SIG_INVALID)
    # Bij het ophalen al gezien en zo bewaard
    assert (detail["kop"]["sig"], detail["kop"]["signed"]) == (SIG_INVALID, SIG_INVALID)
    assert db.get_spot(mids["kop"])["sig"] == SIG_INVALID and db.get_spot(mids["ok"])["sig"] == SIG_VALID
    # Een spot zonder eigen sleutel heeft geen spotter-ID en dus ook deze status niet
    old = client.get("/api/spot/oud@spot.net").json()
    assert "signed" not in old and "spotter" not in old and old["description"] == ""
    # Een spot die al bewaard was (door een oudere versie) wordt bij het openen nagekeken, zonder opnieuw ophalen
    db.conn().execute("UPDATE spots SET sig = ? WHERE messageid = ?", (SIG_VALID, mids["kop"]))
    db.conn().commit()
    again = client.get(f"/api/spot/{mids['kop']}").json()
    assert (again["sig"], again["signed"]) == (SIG_VALID, SIG_INVALID)
    # Is de spot zelf niet op te halen, dan is er niets nagekeken
    svc._full_cache.clear()
    srv.heads.pop(mids["ok"])
    gone = client.get(f"/api/spot/{mids['ok']}").json()
    assert gone["sig"] == SIG_VALID and "signed" not in gone and gone["description_error"]


def test_spot_detail_other_key_than_stored(tmp_path):
    """De sleutel in het bericht moet dezelfde zijn als die bij de spot bewaard is."""
    mid = hashcash_mid("dk")
    srv = FakeNNTPServer("free.pt", [{"num": 100, "subject": TITLE, "date": date(NOW), "mid": mid,
                                      "from": signed_from("Bart", "bart", TITLE, NOW, mid)}],
                         {mid: _head(message("bert", mid, signed_from("Bart", "bert", TITLE, NOW, mid)))}, {})
    db = DB(tmp_path / "sig.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    svc = SpotService(db, tmp_path / "cache")
    svc.sync()
    client = TestClient(create_app(db_path=str(tmp_path / "sig.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    d = client.get(f"/api/spot/{mid}").json()
    assert d["spotter"] == spotnet.spotter_id(mod_bytes(key("bart"))) and (d["sig"], d["signed"]) == (SIG_VALID, SIG_INVALID)
    # Zonder nagekeken bericht (hier: een nagemaakte SpotFull) blijft de status leeg
    svc.spot_full = lambda m: spotnet.SpotFull()
    assert client.get(f"/api/spot/{mid}").json()["signed"] == SIG_TODO


def test_demo_spots_keep_their_mark(tmp_path):
    """De voorbeeldspots van de demo staan op geen enkele server; ze houden hun vinkje."""
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    client = TestClient(app)
    mid = client.get("/api/spots").json()["groups"][0]["variants"][0]["messageid"]
    d = client.get(f"/api/spot/{mid}").json()
    assert d["spotter"] and (d["sig"], d["signed"]) == (SIG_VALID, SIG_VALID) and d["description_error"]
