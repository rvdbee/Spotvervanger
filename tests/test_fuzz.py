"""Sinds 10.0b3: alles wat tekst van buiten leest, met duizenden beschadigde en willekeurige invoeren.

Wat van Usenet of uit een bestand komt, kan door iemand anders gemaakt zijn. Hier krijgt elk onderdeel dat zulke
tekst leest goede voorbeelden (de berichten uit tests/fixtures/berichten) waar stukken uit weg zijn, dubbel in staan of
door elkaar gehaald zijn. De afspraak is steeds dezelfde: het onderdeel geeft een antwoord of weigert op de manier die
de rest van de app verwacht, het gooit nooit een andere fout, en geen enkele invoer houdt het lang bezig.

De invoeren zijn elke keer dezelfde (een vast begingetal, zie SEED): een fout komt bij een tweede keer draaien precies
zo terug. De opmaak van omschrijvingen en reacties in de browser heeft zijn eigen proef, in tests/test_browser.py."""
import json
import os
import random
import time
import zlib
from pathlib import Path
from xml.etree.ElementTree import ParseError

import pytest
from fastapi.testclient import TestClient

from spotapp import filterimport, newznab, nntp, releases, signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB, SearchError, search_terms
from spotapp.service import SpotService, _full_size
from spotapp.spotnet import SIG_INVALID, SIG_TODO, SIG_UNKNOWN, SIG_VALID, SpotFull, SpotHeader, Withdrawal

from fake_nntp import FakeNNTPServer
from test_folders import SPOTNET, SPOTWEB
from test_post import nzb, png

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
SEED = 100003
SLOW = 2.0   # seconden. Gewoon kost één invoer veel minder dan een milliseconde; dit vangt alleen wat echt vastloopt
STORED = sorted((Path(__file__).resolve().parent / "fixtures" / "berichten").glob("*.json"))
STATES = {SIG_TODO, SIG_VALID, SIG_INVALID, SIG_UNKNOWN}

JUNK = ["<", ">", "@", ".", "|", " ", "\t", "=?", "?=", "=?utf-8?B?", "=?iso-8859-1?Q?", "=?x?b?", "=?utf-8?q?=E2=82?=",
        "=", "==", "-s", "-p", "\x00", "\x7f", "\xe9", "\xff", "\u20ac", "\U0001f600", "0", "7", "9" * 12, "1" * 40,
        "DISPOSE ", "delete ", "REMOVE <", "Re: ", "..", "@spot.net", "<a@b>", "\\", '"', "'", "%", "&", "&amp;",
        "&#x41;", "&#99999999999;", "<!DOCTYPE x>", "<!ENTITY a 'b'>", "<![CDATA[", "]]>", "<Spotnet>", "</Posting>",
        "<Sub>", "<Segment>", "<Size>", "[br]", "\r", "\n", ":", ";", ",", "(", ")", "*", "-", "+", "/", "NEAR",
        "AND", "OR", "NOT", "^", "{", "}", "a09", "d07", "z99", "S01E01", "2160p", "17a09d07z00", "x" * 300]
OLD_SPOT = {"subject": "Oude Film 2011 | tag", "from": "Henk <xyz@17a09d07z00.1000.10.1300000000.1.NL.SIG>",
            "date": "Sun, 13 Mar 2011 07:06:40 GMT", "mid": "<oud1@spot.net>", "refs": ""}
CODED = {"subject": "=?utf-8?B?Q2Fmw6kgZGUgRmlsbSAyMDI2?= | =?iso-8859-1?Q?caf=E9?=",
         "from": "=?utf-8?Q?J=C3=B6rg?= <xyz@27a00b03c00d05z03.5000.10.1790000000.1.NL.SIG>",
         "date": "Wed, 23 Sep 2026 10:00:00 +0200", "mid": "<mime1@spot.net>", "refs": ""}
MODERATOR = {"subject": "DISPOSE oud1@spot.net - Oude Film 2011", "from": "Mod <10@12a01.999.10.1300000100.1.NL.c2ln>",
             "date": "Sun, 13 Mar 2011 07:08:20 GMT", "mid": "<weg1@spot.net>", "refs": ""}
TITLES = ["Proefserie.S01E01.2160p.NL.Subs.WEB-DL.x265-GROEP", "Een Film (2026) 1080p BluRay x264 DTS NL", "Serie 3x07",
          "Serie Seizoen 2 Compleet 720p", "Boek - Schrijver - Titel (epub)", "Artiest - Album (2026) FLAC",
          "Programma v12.3.4 x64 Multilingual", "Serie.2026.12.23.Aflevering.Titel.HDTV", "S01E01E02 dubbel", ""]


def mangle(rnd: random.Random, text: str) -> str:
    """Een paar beschadigingen: een stuk weg, een stuk (heel vaak) dubbel, iets ertussen, afgekapt, een ander teken, of
    achterstevoren aan elkaar."""
    for _ in range(rnd.choice((1, 1, 1, 2, 3))):
        a = rnd.randrange(len(text) + 1)
        b = min(len(text), a + rnd.choice((1, 1, 2, 5, 20, 200)))
        kind = rnd.randrange(8)
        if kind == 0:
            text = text[:a] + text[b:]
        elif kind == 1:
            text = text[:b] + text[a:b] * rnd.choice((1, 2, 30)) + text[b:]
        elif kind == 2:
            text = text[:a] + rnd.choice(JUNK) + text[a:]
        elif kind == 3:
            text = text[:a] + "".join(rnd.choice(JUNK) for _ in range(rnd.randrange(1, 6))) + text[b:]
        elif kind == 4:
            text = text[:a]
        elif kind == 5:
            text = text[:a] + rnd.choice(JUNK) * rnd.choice((50, 500, 5000)) + text[a:]
        elif kind == 6:
            text = text[:a] + chr(rnd.randrange(256)) + text[a + 1:]
        else:
            text = text[a:] + text[:a]
    return text


def stored_messages() -> list[dict]:
    """Alle bewaarde berichten, met de velden van hun overzichtsregel erbij."""
    from test_berichten import overview_of
    out = []
    for path in STORED:
        doc = json.loads(path.read_text(encoding="utf-8"))
        for kind in ("spots", "comments", "withdrawals"):
            for msg in doc[kind]:
                h = overview_of(msg)
                out.append({"kind": kind, "head": msg["head"], "body": msg["body"], "subject": h["subject_raw"],
                            "from": h["from_raw"], "date": h["date"], "mid": h["messageid"], "refs": h["references"]})
    return out


def timed(seen: list, what: str, fn, *args):
    """Voert fn uit en onthoudt de langzaamste invoer."""
    t0 = time.perf_counter()
    try:
        return fn(*args)
    finally:
        took = time.perf_counter() - t0
        if took > seen[0]:
            seen[:] = [took, what, [repr(a)[:300] for a in args]]


def clean(text: str) -> bool:
    return not any(ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in text)


# ---------- bij het ophalen: de regels van het overzicht ----------
def read_overview(seen: list, line: bytes) -> str:
    """Wat het ophalen met één regel van de server doet (zie SpotService._store), zonder het vangnet eromheen: hier
    mag geen enkele stap een fout geven. Geeft terug wat het werd."""
    h = timed(seen, "overview", nntp._overview, line)
    if h is None:
        return "geen regel"
    assert isinstance(h["num"], int) and all(isinstance(h[k], str) for k in h if k != "num"), h
    subject, from_ = h["subject_raw"], h["from_raw"]
    w = timed(seen, "parse_withdrawal", spotnet.parse_withdrawal, subject, from_, h["date"], h["messageid"])
    for text in (subject, from_, h["subject"], h["from"]):
        assert isinstance(timed(seen, "decode_mime", spotnet.decode_mime, text), str)
        assert isinstance(spotnet.owner_of(text), str) and isinstance(spotnet.poster_name(text), str)
        assert isinstance(spotnet.looks_like_dispose(text), bool)
        assert spotnet.withdraw_target(text) is None or isinstance(spotnet.withdraw_target(text), str)
    assert 0 <= spotnet.parse_date(h["date"]) < spotnet.MAX_STAMP
    assert 0 <= spotnet.comment_rating(h["messageid"]) <= 10
    assert all(isinstance(r, str) for r in spotnet.references_of(h["references"]))
    if w is not None:
        assert isinstance(w, Withdrawal) and 0 <= w.stamp < spotnet.MAX_STAMP, w
        assert all(isinstance(x, str) for x in (w.target, w.messageid, w.spotter)), w
        assert isinstance(spotnet.within_window(w, 1790000000), bool)
        return "intrekbericht"
    sp = timed(seen, "parse_xover_header", spotnet.parse_xover_header, h["subject"], h["from"], h["date"],
               h["messageid"], h["num"])
    if sp is None:
        return "geen spot"
    assert isinstance(sp, SpotHeader) and sp.hcat in spotnet.HCAT_NAMES, sp
    assert 0 <= sp.size < 10 ** spotnet.MAX_SIZE_DIGITS and 0 <= sp.stamp < spotnet.MAX_STAMP, sp
    assert clean(sp.title) and clean(sp.tag) and clean(sp.poster), sp
    assert sp.category in spotnet.CATEGORIES, sp.category
    assert all(isinstance(v, int) and v >= 0 for vals in sp.subcats.values() for v in vals), sp.subcats
    key, state = timed(seen, "check_header", spotnet.check_header, subject, from_, h["messageid"])
    assert isinstance(key, bytes) and state in STATES, (key, state)
    if key:
        assert spotnet.spotter_id(key) and isinstance(spotnet.key_fingerprint(key), str)
    assert isinstance(spotnet.genre_of(sp.hcat, sp.subcats), str)
    assert all(isinstance(x, bool) for x in spotnet.dutch_of(sp.hcat, sp.subcats))
    json.dumps(releases.parse_release(sp.title).to_dict())
    return "spot"


def overview_line(m: dict, num: int = 5) -> str:
    return "\t".join([str(num), m["subject"], m["from"], m["date"], m["mid"], m["refs"], "1000", "10"])


def test_overview_lines_never_stop_the_fetching():
    rnd = random.Random(SEED)
    bases = stored_messages() + [OLD_SPOT, CODED, MODERATOR]
    assert len(bases) >= 6
    seen, became = [0.0, "", []], {}
    for m in bases:  # onbeschadigd: elk voorbeeld is wat het hoort te zijn
        what = read_overview(seen, overview_line(m).encode("latin-1"))
        kind = "withdrawals" if m is MODERATOR else m.get("kind", "spots")
        assert what == {"spots": "spot", "withdrawals": "intrekbericht", "comments": "geen spot"}[kind], m
    for i in range(12000):
        m = dict(rnd.choice(bases))
        if rnd.random() < 0.8:  # één of twee velden beschadigd, de rest heel
            for field in rnd.sample(("subject", "from", "date", "mid", "refs"), rnd.choice((1, 1, 2))):
                m[field] = mangle(rnd, m[field])
            line = overview_line(m, rnd.choice((0, 5, 2 ** 31, 10 ** 30)))
        else:                   # de hele regel
            line = mangle(rnd, overview_line(m))
        raw = line.encode("utf-8", "replace") if i % 2 else line.encode("latin-1", "replace")
        what = read_overview(seen, raw)
        became[what] = became.get(what, 0) + 1
    assert seen[0] < SLOW, seen
    # De proef stelt alleen iets voor als er van alles uit komt: nog steeds een spot, niets meer, een intrekbericht
    assert all(became.get(what, 0) > 200 for what in ("spot", "geen spot", "intrekbericht")), became


def test_parsers_take_any_text():
    """Dezelfde lezers, nu rechtstreeks en met tekst die niet eens op een bericht lijkt (ook tekens die in een kop
    van Usenet niet kunnen voorkomen)."""
    rnd = random.Random(SEED + 1)
    seen = [0.0, "", []]
    for _ in range(6000):
        a, b, c, d = ("".join(rnd.choice(JUNK) for _ in range(rnd.randrange(0, 12))) for _ in range(4))
        w = timed(seen, "parse_withdrawal", spotnet.parse_withdrawal, a, b, c, d)
        assert w is None or isinstance(w, Withdrawal)
        sp = timed(seen, "parse_xover_header", spotnet.parse_xover_header, a, b, c, d, 1)
        assert sp is None or isinstance(sp, SpotHeader)
        key, state = timed(seen, "check_header", spotnet.check_header, a, b, d)
        assert isinstance(key, bytes) and state in STATES
        key, state = timed(seen, "check_message", spotnet.check_message,
                           [("From", b), ("Subject", a), ("X-User-Key", c), ("X-User-Signature", d),
                            ("X-XML-Signature", a)], d)
        assert isinstance(key, bytes) and state in STATES
        assert isinstance(spotnet.verify_comment({"x-user-key": a, "x-user-signature": b, "message-id": d}), bool)
        assert isinstance(timed(seen, "decode_mime", spotnet.decode_mime, a + b), str)
        assert isinstance(spotnet.clean_line(a), str) and isinstance(spotnet.parse_subcats(a), dict)
        pos, neg = timed(seen, "search_terms", search_terms, a + " " + b)
        assert all(isinstance(t, str) and t for t in pos + neg)
        assert len(newznab.clean_query(a + b)) <= 200 and isinstance(newznab.parse_cats(a), list)
        title = mangle(rnd, rnd.choice(TITLES))[:spotnet.MAX_HEADER]   # langer komt een titel de app niet in
        json.dumps(timed(seen, "parse_release", releases.parse_release, title).to_dict())
        assert isinstance(releases.normalize_key(a), str)
    assert seen[0] < SLOW, seen


# ---------- bij het openen van een spot en van de reacties: het hele bericht ----------
def test_message_headers_and_bodies():
    rnd = random.Random(SEED + 2)
    bases = stored_messages()
    seen, read, refused = [0.0, "", []], 0, 0
    for i in range(5000):
        m = rnd.choice(bases)
        head = list(m["head"])
        for _ in range(rnd.choice((1, 1, 2))):
            at = rnd.randrange(len(head))
            head[at] = mangle(rnd, head[at])
        if i % 7 == 0:
            rnd.shuffle(head)
        if i % 11 == 0:
            head.insert(rnd.randrange(len(head) + 1), rnd.choice(head))
        lines = [line.encode("utf-8", "replace") if i % 2 else line.encode("latin-1", "replace") for line in head]
        headers = timed(seen, "parse_headers", nntp.parse_headers, lines)
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in headers)
        low = {k.lower(): v for k, v in headers}
        mid = low.get("message-id", "")
        key, state = timed(seen, "check_message", spotnet.check_message, headers, mid)
        assert isinstance(key, bytes) and state in STATES
        assert isinstance(timed(seen, "verify_comment", spotnet.verify_comment, low), bool)
        assert isinstance(spotnet.poster_name(low.get("from", "")), str)
        xml = spotnet.extract_xml_from_headers(headers)
        try:
            full = timed(seen, "parse_spot_xml", spotnet.parse_spot_xml, xml)
        except (ParseError, ValueError):   # onleesbaar: de app toont dan een melding (zie /api/spot)
            refused += 1
        else:
            read += 1
            assert isinstance(full, SpotFull) and 0 <= full.size < 10 ** spotnet.MAX_SIZE_DIGITS, full
            assert 0 <= full.created < 10 ** 10 and -1 <= full.hcat < 100, full
            assert all(isinstance(t, str) for t in (full.title, full.poster, full.tag, full.description, full.website,
                                                    full.image_url, *full.nzb_segments, *full.image_segments))
            assert _full_size(full) < 4 * len(xml) + 2048    # wat ervan onthouden wordt, groeit niet boven de invoer uit
        body = [mangle(rnd, line).encode("latin-1", "replace") for line in m["body"]]
        assert isinstance(timed(seen, "decode_text", spotnet.decode_text, body), str)
    assert seen[0] < SLOW, seen
    assert read > 500 and refused > 100, (read, refused)


def test_packed_files():
    """De NZB en de afbeelding van een spot staan ingepakt op Usenet: uitpakken geeft de inhoud of een gewone
    weigering, en nooit meer dan het maximum."""
    rnd = random.Random(SEED + 3)
    packed = [spotnet.special_zip(nzb()), spotnet.special_zip(png()), png(), zlib.compress(nzb()),
              spotnet.special_zip(b"x" * 300000)]
    seen, opened, refused = [0.0, "", []], 0, 0
    for _ in range(3000):
        data = bytearray(rnd.choice(packed))
        for _ in range(rnd.choice((0, 1, 1, 2, 8))):
            kind, at = rnd.randrange(4), rnd.randrange(len(data) + 1)
            if kind == 0:
                data[at:at + rnd.choice((1, 4, 64))] = b""
            elif kind == 1:
                data[at:at] = bytes(rnd.randrange(256) for _ in range(rnd.choice((1, 4, 64))))
            elif kind == 2 and data:
                data[min(at, len(data) - 1)] = rnd.randrange(256)
            else:
                data[at:] = b""
        raw = bytes(data)
        for name, fn, limit in (("unspecial_zip", spotnet.unspecial_zip, spotnet.MAX_NZB),
                                ("decode_image", spotnet.decode_image, spotnet.MAX_IMAGE)):
            try:
                out = timed(seen, name, fn, raw)
            except ValueError:
                refused += 1
            else:
                opened += 1
                got = out[0] if isinstance(out, tuple) else out
                assert isinstance(got, bytes) and len(got) <= max(limit, len(raw))
        try:
            assert timed(seen, "nzb_size", spotnet.nzb_size, raw) > 0
        except ValueError:
            pass
    assert seen[0] < SLOW, seen
    assert opened > 300 and refused > 300, (opened, refused)


def test_keys_and_signatures():
    rnd = random.Random(SEED + 4)
    key = {"n": 0xC5A1B7E3F1D2948B7A6C5D4E3F2A1B0C9D8E7F6A5B4C3D2E1F0A9B8C7D6E5F4A3B2C1D0E9F8A7B6C5D4E3F2A1B0C9D8E7F6B,
           "e": 65537}
    numbers = [0, 1, 2, 3, 65537, -1, key["n"], key["n"] - 1, key["n"] + 1, 1 << 384, (1 << 4096) + 1, (1 << 9000) + 7,
               (1 << 64) + 13, 1 << 70]
    seen = [0.0, "", []]
    for _ in range(4000):
        n, e = rnd.choice(numbers), rnd.choice(numbers)
        sig = bytes(rnd.randrange(256) for _ in range(rnd.choice((0, 1, 47, 48, 49, 512, 2000))))
        data = bytes(rnd.randrange(256) for _ in range(rnd.choice((0, 20, 200))))
        assert timed(seen, "verify", signing.verify, n, e, data, sig) in (True, False)
        text = mangle(rnd, signing.pubkey_xml(key))
        got = timed(seen, "parse_pubkey_xml", signing.parse_pubkey_xml, text)
        assert got is None or (len(got) == 2 and all(isinstance(x, int) for x in got))
        try:
            assert isinstance(signing.unspecial_b64(mangle(rnd, "ys8WSlqonQMWT8ubG0tAA2Q07P36E-pCJmb875wSR1XH7-s")),
                              bytes)
        except ValueError:
            pass
        assert signing.key_from_json({"n": text, "e": "65537", "d": "1", "p": "1", "q": text}) is None
    assert seen[0] < SLOW, seen


def test_filter_files_from_other_programs():
    """Een filterbestand van Spotweb of Spotnet dat iemand kiest bij Instellingen: voorstellen, of de gewone melding
    dat het geen filterbestand is."""
    rnd = random.Random(SEED + 5)
    seen, read, refused = [0.0, "", []], 0, 0
    for i in range(1500):
        if i % 2:
            data = mangle(rnd, SPOTWEB.decode("utf-8")).encode("utf-8", "replace")
        else:
            data = mangle(rnd, SPOTNET.decode("utf-16")).encode("utf-16", "replace")
        try:
            source, items = timed(seen, "filterimport.parse", filterimport.parse, data)
        except filterimport.ImportError_:
            refused += 1
        else:
            read += 1
            assert source in ("spotweb", "spotnet") and isinstance(items, list)
            json.dumps(items)
    assert seen[0] < SLOW, seen
    assert read > 100 and refused > 100, (read, refused)


# ---------- alles achter elkaar: ophalen van een server vol beschadigde berichten, en dan zoeken ----------
@pytest.fixture
def filled(tmp_path):
    rnd = random.Random(SEED + 6)
    bases = [m for m in stored_messages() if m["kind"] != "comments"] + [OLD_SPOT, CODED, MODERATOR]
    overview, good = [], []
    for num in range(100, 1700):
        if num % 4 == 0:  # een gewone spot tussen de rommel: die moet er altijd in komen
            mid = f"goed{num}@spot.net"
            good.append(mid)
            overview.append({"num": num, "subject": f"Goede Film {num} 1080p | tag",
                             "from": f"Henk <xyz@17a09d07z00.{num}000.10.{1790000000 + num}.1.NL.SIG>",
                             "date": "", "mid": mid})
            continue
        m = dict(rnd.choice(bases))
        for field in rnd.sample(("subject", "from", "date", "mid"), rnd.choice((1, 1, 2, 4))):
            m[field] = mangle(rnd, m[field])
        # Een server zet nooit een regeleinde midden in een regel van zijn overzicht; al het andere mag
        flat = {k: m[k].replace("\r", " ").replace("\n", " ") for k in ("subject", "from", "date", "mid")}
        overview.append({"num": num, **flat, "mid": flat["mid"].strip("<>")})
    srv = FakeNNTPServer("free.pt", overview, {}, {})
    db = DB(tmp_path / "vol.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    svc = SpotService(db, tmp_path / "cache")
    client = TestClient(create_app(db_path=str(tmp_path / "vol.db"), data_dir=str(tmp_path), service=svc,
                                   start_scheduler=False))
    yield srv, db, svc, client, good
    srv.close()


def test_fetching_from_a_server_full_of_mangled_messages(filled):
    srv, db, svc, client, good = filled
    added = svc.sync()
    assert not svc.status.error, svc.status.error
    assert added >= len(good) and all(db.get_spot(mid) is not None for mid in good)
    r = client.get("/api/spots?limit=1000")
    assert r.status_code == 200 and len(r.json()["groups"]) > 300
    for group in r.json()["groups"]:
        for s in group["variants"]:
            assert clean(s["title"]) and clean(s["poster"] or ""), s
    assert client.get("/api/status").status_code == 200 and client.get("/api/series").status_code == 200
    # Nog een keer ophalen verandert niets: er komt niets dubbel in en er gaat niets mis
    assert svc.sync() == 0 and not svc.status.error


def test_searching_takes_any_words(filled):
    """Wat iemand ook in het zoekveld typt (of een programma via Newznab vraagt): een antwoord, of de gewone melding
    dat de zoekopdracht te lang is. Nooit een fout van de database."""
    srv, db, svc, client, good = filled
    svc.sync()
    rnd = random.Random(SEED + 7)
    assert client.post("/api/settings", json={"newznab_enabled": True}).status_code == 200
    key = client.get("/api/newznab").json()["key"]
    assert len(key) == 32
    seen, found, asked = [0.0, "", []], 0, 0
    for i in range(700):
        words = rnd.choice(("Goede", "Film", "1080p", "Henk", "tag", "")) + " " + "".join(
            rnd.choice(JUNK[:60] + [" ", " ", " -", ' "', "* "]) for _ in range(rnd.randrange(0, 8)))
        try:
            rows = timed(seen, "query_spots", db.query_spots, None, words)
        except SearchError:
            rows = []
        found += bool(rows)
        if i % 10 == 0:
            r = client.get("/api/spots", params={"q": words, "limit": 50})
            assert r.status_code in (200, 400), (words, r.status_code, r.text[:300])
            r = client.get("/newznab/api", params={"t": "search", "q": words, "apikey": key})
            assert r.status_code == 200 and r.content.startswith(b"<?xml"), (words, r.status_code, r.content[:200])
            asked += 1
    assert seen[0] < SLOW, seen
    assert found > 100 and asked == 70, (found, asked)
