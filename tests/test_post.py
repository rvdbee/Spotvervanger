"""Eigen spots plaatsen en intrekken (sinds 9.1): de opbouw zoals Spotnet en Spotweb hem lezen, de handtekeningen,
de hele weg via een nep-server (plaatsen, ophalen, NZB en afbeelding terug, intrekken) en de API, ook in de demo.
Alleen verzonnen titels en namen."""
import base64
import hashlib
import os
import struct
import time
import zlib

import pytest
from fastapi.testclient import TestClient

from spotapp import signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB, HIDE_WITHDRAWN
from spotapp.nntp import parse_headers
from spotapp.service import SpotService

from fake_nntp import FakeNNTPServer

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
KEY = signing.generate_key()


def png(w: int = 40, h: int = 30) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + bytes((x * 7 % 256, y * 5 % 256, 200)) * 1 + b"\x10\x20\x30" * (w - 1)
                   for y in range(h) for x in [y])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def nzb(size: int = 123456, files: int = 1) -> bytes:
    segs = "".join(f'<segment bytes="{size}" number="{i}">part{i}.{n}@example.invalid</segment>'
                   for n in range(files) for i in (1,))
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE nzb PUBLIC "-//newzBin//DTD NZB 1.1//EN" '
            '"http://www.newzbin.com/DTD/nzb/nzb-1.1.dtd">\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            f'<file poster="x" date="1" subject="proef"><groups><group>alt.binaries.test</group></groups>'
            f'<segments>{segs}</segments></file></nzb>\n').encode()


DESC = "Een verzonnen proefspot.\nTweede regel met <tekens> & meer, lang genoeg."


def form(**kw) -> dict:
    d = {"kind": "serie", "title": "Proefserie S01E01 2160p", "tag": "NL", "description": DESC,
         "website": "https://example.org/info", "name": "Proefzender",
         "sub": {"a": 9, "b": "11", "c": 2, "d": 7}, "image": base64.b64encode(png()).decode(),
         "nzb": base64.b64encode(nzb()).decode()}
    d.update(kw)
    return d


# ---------- de opbouw ----------
def test_cleaning_and_categories():
    assert spotnet.subcat_code("film", {"a": 9, "c": "1"}) == (0, "a09c01z00")
    assert spotnet.subcat_code("serie", {"a": 9, "b": 11, "c": 2, "d": 7}) == (0, "a09b11c02d07z01")
    assert spotnet.subcat_code("muziek", {"a": 8, "z": 0, "c": 8}) == (1, "a08c08z00")
    assert spotnet.subcat_code("spel", {"a": 0, "c": 3}) == (2, "a00c03")
    assert spotnet.subcat_code("applicatie", {"a": 2, "b": 30}) == (3, "a02b30")
    assert spotnet.subcat_code("erotiek", {"a": 9, "d": 75}) == (0, "a09d75z03")
    for kind, chosen, msg in (("onbekend", {}, "Kies wat"), ("film", {}, "Kies een waarde bij Formaat"),
                              ("film", {"a": 4}, "Ongeldige keuze bij Formaat"), ("film", {"a": "x"}, "Ongeldige"),
                              ("erotiek", {"a": 9, "d": 7}, "Ongeldige keuze bij Genre")):
        with pytest.raises(ValueError, match=msg):
            spotnet.subcat_code(kind, chosen)
    for kind, (hcat, z, _, _) in spotnet.POST_KINDS.items():  # elke soort komt in zijn eigen categorie terecht
        req = {f[0]: next(iter(f[2])) for f in spotnet.POST_KINDS[kind][3] if f[3]}
        h, subs = spotnet.subcat_code(kind, req)
        assert spotnet.kind_of(h, subs) == {"film": "films", "serie": "series", "boek": "boeken", "erotiek": "erotiek",
                                            "muziek": "muziek", "spel": "spellen", "applicatie": "applicaties"}[kind]
    assert spotnet.clean_poster(" Proef_1 ") == "Proef_1" and spotnet.clean_poster("Proef Zender") == "ProefZender"
    for bad in ("ab", "a b", "x" * 23, "Bjørn", "admin", "SpotNet", "<naam>"):
        with pytest.raises(ValueError):
            spotnet.clean_poster(bad)
    assert spotnet.clean_title("  proef “één”  café | tag ") == 'Proef "één" café tag'
    for bad in ("kort", "x" * 301, "DISPOSE abc@spot.net - weg", "=?UTF-8?B?eA==?= titel", "Smiley 😀 erin"):
        with pytest.raises(ValueError):
            spotnet.clean_title(bad)
    assert spotnet.clean_tag(" NL ") == "NL" and spotnet.clean_tag("") == ""
    with pytest.raises(ValueError):
        spotnet.clean_tag("met spatie<>")
    assert spotnet.clean_website("") == "" and spotnet.clean_website(" https://a.example/x ") == "https://a.example/x"
    for bad in ("javascript:alert(1)", "ftp://a.example", "https://a.example/ x"):
        with pytest.raises(ValueError):
            spotnet.clean_website(bad)
    assert spotnet.clean_description("  regel 1  \r\nregel 2 " + "x" * 30) == "regel 1\nregel 2 " + "x" * 30
    with pytest.raises(ValueError, match="te kort"):
        spotnet.clean_description("te kort")


def test_files_are_checked():
    data, w, h = spotnet.check_image(png(40, 30) + b"  ")
    assert (w, h) == (40, 30) and not data.endswith(b" ")
    gif = b"GIF89a" + struct.pack("<HH", 12, 34) + b"\x00" * 20
    jpg = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
           b"\xff\xc0\x00\x11\x08\x00\x2a\x00\x38\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01\xff\xd9")
    assert spotnet.image_size(gif)[1:] == (12, 34) and spotnet.image_size(jpg) == ("image/jpeg", 56, 42)
    for bad, msg in ((b"", "Kies een afbeelding"), (b"BM" + b"\x00" * 60, "JPG, PNG of GIF"),
                     (png() + b"\x00" * spotnet.POST_IMAGE_MAX, "groter dan 1 MB")):
        with pytest.raises(ValueError, match=msg):
            spotnet.check_image(bad)
    assert spotnet.nzb_size(nzb(1000, files=3)) == 3000
    for bad in (b"", b"geen xml", b"<nzb></nzb>", b"<html/>", nzb(0),
                b'<!DOCTYPE x [<!ENTITY e "boem">]><nzb><file><segment bytes="5">&e;</segment></file></nzb>'):
        with pytest.raises(ValueError):
            spotnet.nzb_size(bad)


def _article(raw: bytes) -> tuple[dict[str, str], list[tuple[str, str]], list[bytes]]:
    head, body = raw.split(b"\r\n\r\n", 1)
    lines = head.split(b"\r\n")
    assert all(len(line) <= 998 for line in lines) and all(len(x) <= 998 for x in body.split(b"\r\n"))
    raw_heads = {}
    for line in lines:
        k, v = line.decode("latin-1").split(":", 1)
        raw_heads.setdefault(k.lower(), v.strip())
    return raw_heads, parse_headers(lines), body.split(b"\r\n")[:-1]


def test_spot_is_signed_like_spotnet():
    """Eén spot nagelopen zoals Spotweb hem controleert: hashcash, de handtekeningen en de XML."""
    now = 1765000000
    title = spotnet.clean_title("Proeffilm met café en één accent")
    hcat, subs = spotnet.subcat_code("film", {"a": 9, "c": 1, "d": 7})
    mid, art = spotnet.build_spot(title, "Proefzender", "NL", DESC, "https://example.org", hcat, subs, 123456,
                                  (40, 30, ["img@spot.net"]), ["n1@spot.net", "n2@spot.net"], KEY, "Spotvervanger 9.1",
                                  now)
    assert hashlib.sha1(f"<{mid}>".encode()).hexdigest().startswith("0000") and mid.endswith("@spot.net")
    raw, hdrs, body = _article(art)
    assert raw["subject"] == title + " | NL" and raw["newsgroups"] == "free.pt" and raw["x-newsreader"].startswith("Spot")
    assert art.split(b"\r\n\r\n")[0].count("café".encode("latin-1")) == 1  # titel in ISO-8859-1, zoals Spotweb
    sp = spotnet.parse_xover_header(raw["subject"], raw["from"], raw["date"], f"<{mid}>")
    assert (sp.title, sp.tag, sp.poster, sp.category, sp.size, sp.stamp) == (title, "NL", "Proefzender", "films",
                                                                              123456, now)
    assert spotnet.owner_of(raw["from"]) == spotnet.key_spotter(KEY)
    poster, local, header = spotnet._address(raw["from"])
    modulus, user_sig = (signing.unspecial_b64(x) for x in local.split("."))
    n = int.from_bytes(modulus, "big")
    assert header.startswith(f"1{spotnet.SELF_SIGNED}{subs}.123456.10.{now}.")
    assert signing.verify(n, 65537, f"<{mid}>".encode(), user_sig)
    assert signing.verify(n, 65537, f"<{mid}>".encode(), signing.unspecial_b64(raw["x-user-signature"]))
    signed = (title + header[:header.rfind(".")] + poster).encode("latin-1")
    assert signing.verify(n, 65537, signed, signing.unspecial_b64(header.rsplit(".", 1)[1]))
    xml = spotnet.extract_xml_from_headers(hdrs)
    assert xml.isascii() and signing.verify(n, 65537, xml.encode(), signing.unspecial_b64(raw["x-xml-signature"]))
    assert signing.parse_pubkey_xml(raw["x-user-key"]) == (n, 65537)
    full = spotnet.parse_spot_xml(xml)
    assert (full.title, full.poster, full.tag, full.description, full.website, full.size, full.created) == (
        title, "Proefzender", "NL", DESC, "https://example.org", 123456, now)
    assert full.hcat == 0 and full.subcats == {"a": [9], "c": [1], "d": [7], "z": [0]}
    assert full.nzb_segments == ["n1@spot.net", "n2@spot.net"] and full.image_segments == ["img@spot.net"]
    assert b"".join(body).decode("latin-1").startswith("Een verzonnen proefspot.")


def test_binaries_come_back_unchanged():
    """Afbeelding en NZB in alt.binaries.ftd: in delen, met de escape van Spotnet, geen regel die op witruimte
    eindigt. Teruglezen (regels aan elkaar, zoals de lezers doen) geeft exact hetzelfde."""
    import random
    rnd = random.Random(5)
    blob = bytes(rnd.randrange(256) for _ in range(2_300_000)) + b" \t" * 50 + b"\r\n.\r\n=A\x00"
    arts = spotnet.binary_articles(blob, "Proefzender", KEY, "Spotvervanger", 1765000000)
    assert len(arts) == 3 and len({m for m, _ in arts}) == 3
    joined = b""
    for mid, art in arts:
        raw, _, lines = _article(art)
        assert raw["newsgroups"] == "alt.binaries.ftd" and raw["message-id"] == f"<{mid}>"
        assert all(not line.endswith((b" ", b"\t")) and b"\n" not in line and b"\r" not in line for line in lines)
        joined += b"".join(lines)
    assert spotnet.unspecial_bytes(joined) == blob
    packed = spotnet.binary_articles(nzb(), "Proefzender", KEY, "Spotvervanger", compress=True)
    assert spotnet.unspecial_zip(b"".join(b"".join(_article(a)[2]) for _, a in packed)) == nzb()
    img = png()
    assert spotnet.decode_image(b"".join(b"".join(_article(a)[2]) for _, a in spotnet.binary_articles(
        img, "Proefzender", KEY, "Spotvervanger"))) == (img, "image/png")


# ---------- plaatsen en intrekken via een nep-server ----------
@pytest.fixture
def env(tmp_path):
    srv = FakeNNTPServer("free.pt", [], {}, {}, groups={"alt.binaries.ftd": [], "free.usenet": []})
    db = DB(tmp_path / "p.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "comment_name": "Proef Zender"})
    svc = SpotService(db, tmp_path / "nzb-cache")
    app = create_app(db_path=str(tmp_path / "p.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    yield TestClient(app), svc, db, srv
    srv.close()


def test_post_sync_and_withdraw(env, tmp_path):
    client, svc, db, srv = env
    info = client.get("/api/own-spots").json()
    assert info["items"] == [] and info["name"] == "ProefZender" and not info["demo"] and info["withdraw_days"] == 5
    kinds = {k["kind"]: k for k in info["kinds"]}
    assert list(kinds) == list(spotnet.POST_KINDS) and kinds["serie"]["label"] == "Serie"
    assert [f["letter"] for f in kinds["serie"]["fields"]] == ["a", "b", "c", "d"]
    genres = [o["label"] for o in kinds["serie"]["fields"][3]["options"]]
    assert genres == sorted(genres, key=str.casefold)

    r = client.post("/api/own-spots", json=form())
    assert r.status_code == 200, r.text
    out = r.json()
    mid = out["messageid"]
    assert not out["demo"] and out["items"][0]["messageid"] == mid and out["items"][0]["can_withdraw"]
    assert out["items"][0]["category"] == "series" and not out["items"][0]["known"]
    assert len(srv.posted) == 3  # afbeelding, NZB en de spot zelf, in die volgorde
    assert [o["mid"] for o in srv.groups["alt.binaries.ftd"]] + [o["mid"] for o in srv.groups["free.pt"]] == [
        line.decode().split(": ", 1)[1].strip("<>") for p in srv.posted for line in p if line.startswith(b"Message-ID")]
    assert db.settings()["spot_name"] == "Proefzender"

    assert svc.sync() == 1
    spot = db.get_spot(mid)
    assert spot["title"] == "Proefserie S01E01 2160p" and spot["poster"] == "Proefzender" and spot["category"] == "series"
    assert spot["size"] == 123456 and spot["tag"] == "NL"
    full = svc.spot_full(mid)
    assert full.description == DESC and full.website == "https://example.org/info"
    assert svc.get_nzb(mid) == nzb() and svc.get_image(mid) == (png(), "image/png")
    assert client.get("/api/own-spots").json()["items"][0]["known"]

    # Iemand anders met Spotvervanger ziet de spot ook
    other = SpotService(DB(tmp_path / "ander.db"), tmp_path / "ander-cache")
    other.db.save_settings({k: db.settings()[k] for k in ("nntp_host", "nntp_port", "nntp_ssl", "nntp_user", "nntp_pass")})
    assert other.sync() == 1 and other.db.get_spot(mid)["hidden"] == 0

    r = client.post("/api/own-spots/withdraw", json={"messageid": mid})
    assert r.status_code == 200, r.text
    item = r.json()["items"][0]
    assert item["withdrawn_at"] and not item["can_withdraw"] and not r.json()["demo"]
    assert db.get_spot(mid)["hidden"] & HIDE_WITHDRAWN and mid not in [s["messageid"] for s in db.query_spots()]
    dispose = srv.groups["free.pt"][-1]
    assert dispose["subject"].startswith(f"DISPOSE {mid} - ") and len(srv.posted) == 4
    assert client.post("/api/own-spots/withdraw", json={"messageid": mid}).status_code == 400  # al ingetrokken
    # Bij het ophalen wordt het intrekbericht geen spot, en de ander verbergt de spot ook (zelfde sleutel)
    assert svc.sync() == 0 and db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == 1
    other.sync()
    assert other.db.get_spot(mid)["hidden"] & HIDE_WITHDRAWN
    # Iemand die de spot pas later voor het eerst ophaalt (intrekbericht en spot tegelijk binnen)
    third = SpotService(DB(tmp_path / "derde.db"), tmp_path / "derde-cache")
    third.db.save_settings({k: db.settings()[k] for k in ("nntp_host", "nntp_port", "nntp_ssl", "nntp_user", "nntp_pass")})
    third.sync()
    assert third.db.get_spot(mid)["hidden"] & HIDE_WITHDRAWN


def test_post_errors(env):
    client, svc, db, srv = env
    en = {"Accept-Language": "en"}
    for change, msg in (({"description": "te kort"}, "te kort"), ({"name": "a b"}, "afzender"),
                        ({"sub": {}}, "Kies een waarde bij Formaat"), ({"kind": "x"}, "Kies wat voor spot"),
                        ({"image": ""}, "Kies een afbeelding"), ({"nzb": "@@@"}, "kon niet worden gelezen"),
                        ({"nzb": base64.b64encode(b"<html/>").decode()}, "geen geldig NZB"),
                        ({"image": "A" * (spotnet.POST_IMAGE_MAX * 2)}, "te groot")):
        r = client.post("/api/own-spots", json=form(**change))
        assert r.status_code == 400 and msg in r.json()["detail"], (change, r.text)
    r = client.post("/api/own-spots", json=form(sub={}), headers=en)
    assert r.json()["detail"] == "Choose a value for Format"
    assert srv.posted == [] and db.own_spots() == []
    # De server laat niet plaatsen: duidelijke melding, en er is niets bewaard
    srv.post_reply = b"440 posting not allowed"
    r = client.post("/api/own-spots", json=form())
    assert r.status_code == 502 and "server voor plaatsen" in r.json()["detail"] and db.own_spots() == []
    srv.post_reply = None
    # Er wordt al iets geplaatst: niet nog een keer tegelijk
    svc._post_lock.acquire()
    try:
        r = client.post("/api/own-spots", json=form())
        assert r.status_code == 400 and "wacht" in r.json()["detail"] and srv.posted == []
    finally:
        svc._post_lock.release()
    # Intrekken: alleen eigen spots, en alleen binnen 5 dagen
    assert client.post("/api/own-spots/withdraw", json={"messageid": "vreemd@spot.net"}).status_code == 404
    mid = client.post("/api/own-spots", json=form()).json()["messageid"]
    with db.conn() as c:
        c.execute("UPDATE own_spots SET posted_at = posted_at - 5 * 86400 + 3000 WHERE messageid = ?", (mid,))
    assert not client.get("/api/own-spots").json()["items"][0]["can_withdraw"]
    r = client.post("/api/own-spots/withdraw", json={"messageid": mid})
    assert r.status_code == 400 and "termijn" in r.json()["detail"]


def test_demo_posts_nothing(tmp_path):
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    client = TestClient(app)
    assert client.get("/api/own-spots").json()["demo"]
    r = client.post("/api/own-spots", json=form())  # geen server ingesteld: in de demo gaat er niets heen
    assert r.status_code == 200 and r.json()["demo"] and r.json()["items"][0]["demo"]
    r = client.post("/api/own-spots/withdraw", json={"messageid": r.json()["messageid"]})
    assert r.status_code == 200 and r.json()["demo"] and r.json()["items"][0]["withdrawn_at"]
