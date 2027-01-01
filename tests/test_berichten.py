"""Sinds 10.0b3: berichten zoals ze op Usenet staan als testmateriaal, en het hulpje dat ze verzamelt.

Bijna alle andere tests maken hun berichten zelf, met de code van de app. Dat zegt niet of de app leest wat andere
programma's (Spotnet, Spotweb) schrijven. In tests/fixtures/berichten staan daarom berichten als bestand, in de vorm
waarin het hulpje tools/eigen_berichten.py ze verzamelt: daarmee haalt iemand alleen zijn eigen spots, reacties en
intrekberichten nog een keer op bij zijn Usenet-server. Elk bestand in die map wordt hier gelezen met de onderdelen
van de app zelf, en nog een keer opgehaald via een nagemaakte server, zoals bij een gebruiker.

Het hulpje zelf wordt hier ook getest, tegen een nagemaakte server: wat het meeneemt, en vooral wat niet. Zie
tests/fixtures/berichten/LEESMIJ.md voor wat er in die map mag staan."""
import hashlib
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import nntp, signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB, HIDE_WITHDRAWN
from spotapp.service import SpotService
from spotapp.spotnet import SIG_VALID

from fake_nntp import FakeNNTPServer
from test_post import DESC, form

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
ROOT = Path(__file__).resolve().parent.parent
STORED = Path(__file__).resolve().parent / "fixtures" / "berichten"

# De koppen die in zo'n bestand mogen staan. Hier nog een keer, los van het hulpje: wordt het hulpje ruimer, dan valt
# dat hier op. Wat er niet onder valt (Path, X-Trace, NNTP-Posting-Host, Organization, ...) kan iemands provider of
# verbinding verraden.
ALLOWED = {"from", "subject", "date", "message-id", "newsgroups", "references", "content-type",
           "content-transfer-encoding", "mime-version", "lines", "x-newsreader", "user-agent", "x-no-archive"}
ALLOWED_PREFIX = ("x-xml", "x-user-", "x-info")
NEVER = {"x-user-gravatar"}

USER, PASSWORD, SAB_KEY = "klant-4711", "wachtwoord-zeer-geheim", "sab-sleutel-0123456789abcdef"
PROVIDER = ["Path: news.provider.example!not-for-mail", "X-Trace: 1790000000 203.0.113.7 (proef)",
            "NNTP-Posting-Host: 203.0.113.7", "Organization: Provider BV",
            "Xref: news.provider.example free.pt:101", "X-Complaints-To: abuse@provider.example",
            "X-User-Gravatar: 0123456789abcdef0123456789abcdef"]


def helper():
    spec = importlib.util.spec_from_file_location("eigen_berichten", ROOT / "tools" / "eigen_berichten.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def put(srv: FakeNNTPServer, article: bytes) -> None:
    """Een bericht op de nagemaakte server zetten, zoals een ander programma het plaatst."""
    lines = article.split(b"\r\n")
    if lines and lines[-1] == b"":
        lines.pop()
    assert srv.store_post(lines).startswith(b"240")


def scenario(tmp_path) -> dict:
    """Iemand die met Spotvervanger twee spots plaatste, op de eerste reageerde en de tweede introk. Op dezelfde
    server staan ook berichten van anderen: een spot en een reactie onder een andere naam, en een spot van iemand
    anders die toevallig dezelfde naam gebruikt."""
    srv = FakeNNTPServer("free.pt", [], {}, {}, groups={"alt.binaries.ftd": [], "free.usenet": []})
    data = tmp_path / "data"
    data.mkdir()
    db = DB(data / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": USER,
                      "nntp_pass": PASSWORD, "comment_name": "Proef Zender", "sab_url": "http://127.0.0.1:8080",
                      "sab_apikey": SAB_KEY})
    svc = SpotService(db, tmp_path / "cache")
    client = TestClient(create_app(db_path=str(data / "spots.db"), data_dir=str(data), service=svc,
                                   start_scheduler=False))
    kept = client.post("/api/own-spots", json=form()).json()["messageid"]
    gone = client.post("/api/own-spots", json=form(title="Proefserie S01E02 2160p")).json()["messageid"]
    stranger = signing.generate_key()
    other, article = spotnet.build_spot("Andere Film 2026 1080p", "Vreemde", "", "Tekst van een ander", "", 0,
                                        "a09d07z00", 5000, (0, 0, []), ["nzb-ander@spot.net"], stranger, "Spotnet 3.0")
    put(srv, article)
    namesake, article = spotnet.build_spot("Film Van Een Naamgenoot 2026", "Proefzender", "", "Ook van een ander", "",
                                           0, "a09d07z00", 6000, (0, 0, []), ["nzb-naam@spot.net"], stranger,
                                           "Spotnet 3.0")
    put(srv, article)
    assert svc.sync() == 4
    r = client.post("/api/post-comment", json={"messageid": kept, "body": "Eigen reactie op de proefspot",
                                               "name": "Proef Zender"})
    assert r.status_code == 200, r.text
    own_comment = r.json()["posted"]
    other_comment, article = spotnet.build_comment(kept, "Proefserie S01E01 2160p", "Iemand Anders",
                                                   "Reactie van een ander", stranger, "Spotnet 3.0")
    put(srv, article)
    assert len(client.post(f"/api/comments/{kept}").json()["comments"]) == 2
    assert client.post("/api/own-spots/withdraw", json={"messageid": gone}).status_code == 200
    withdrawal = srv.groups["free.pt"][-1]["mid"]
    for mid in (kept, gone, own_comment, withdrawal):  # wat een echte server er zelf bij zet
        srv.heads[mid] = srv.heads[mid] + PROVIDER
    return {"srv": srv, "data": data, "db": db, "svc": svc, "kept": kept, "gone": gone, "other": other,
            "namesake": namesake, "own_comment": own_comment, "other_comment": other_comment,
            "withdrawal": withdrawal}


# ---------- een bericht uit zo'n bestand lezen met de app zelf ----------
def raw_value(head: list[str], name: str) -> str:
    """De waarde van een kop zoals hij in het bericht staat (vervolgregels erbij), zoals een server hem in zijn
    overzicht zet."""
    want, out, inside = name.lower() + ":", [], False
    for line in head:
        if line[:1] in (" ", "\t"):
            if inside:
                out.append(line.strip())
            continue
        if inside:
            break
        if line.lower().startswith(want):
            out.append(line[len(want):].strip())
            inside = True
    return " ".join(out)


def overview_of(msg: dict, num: int = 0) -> dict:
    """De overzichtsregel zoals de app hem bij het ophalen leest: de regel van de server als die in het bestand
    staat, anders opgebouwd uit de koppen."""
    line = msg.get("overview")
    if line is None:
        head = msg["head"]
        line = "\t".join([str(num), *(raw_value(head, n) for n in ("subject", "from", "date", "message-id",
                                                                    "references")), "0", "0"])
    h = nntp._overview(line.encode("latin-1"))
    assert h is not None, line
    return h


def headers_of(msg: dict) -> list[tuple[str, str]]:
    return nntp.parse_headers([line.encode("latin-1") for line in msg["head"]])


def read_spot(msg: dict) -> dict:
    h = overview_of(msg)
    assert spotnet.parse_withdrawal(h["subject_raw"], h["from_raw"], h["date"], h["messageid"]) is None, h
    sp = spotnet.parse_xover_header(h["subject"], h["from"], h["date"], h["messageid"], h["num"])
    assert sp is not None, h
    key, sig = spotnet.check_header(h["subject_raw"], h["from_raw"], h["messageid"])
    headers = headers_of(msg)
    full = spotnet.parse_spot_xml(spotnet.extract_xml_from_headers(headers))
    full_key, full_sig = spotnet.check_message(headers, sp.messageid)
    assert full_key == key, sp.messageid
    return {"messageid": sp.messageid, "title": sp.title, "tag": sp.tag, "poster": sp.poster,
            "category": sp.category, "size": sp.size, "stamp": sp.stamp, "header": sig, "message": full_sig,
            "spotter": spotnet.spotter_id(key) if key else "", "xml_title": full.title,
            "description": full.description, "website": full.website, "nzb": len(full.nzb_segments),
            "image": bool(full.image_segments or full.image_url)}


def read_comment(msg: dict) -> dict:
    get = {k.lower(): v for k, v in headers_of(msg)}
    mid = spotnet.strip_angle(get.get("message-id", ""))
    return {"messageid": mid, "poster": spotnet.poster_name(get.get("from", "")),
            "spot": spotnet.references_of(get.get("references", "")), "rating": spotnet.comment_rating(mid),
            "stamp": spotnet.parse_date(get.get("date", "")), "signed": spotnet.verify_comment(get),
            "body": spotnet.decode_text([line.encode("latin-1") for line in msg["body"]])}


def read_withdrawal(msg: dict) -> dict:
    h = overview_of(msg)
    w = spotnet.parse_withdrawal(h["subject_raw"], h["from_raw"], h["date"], h["messageid"])
    assert w is not None, h
    return {"messageid": w.messageid, "target": w.target, "spotter": w.spotter, "stamp": w.stamp, "found": w}


def check_doc(doc: dict) -> dict:
    """Leest elk bericht uit zo'n bestand met de app. Wat voor elk bericht geldt, wordt hier nagekeken; staat er bij
    een bericht 'expect' (wat het programma dat hem plaatste er zelf van laat zien), dan moet de app precies dat
    lezen. Geeft terug wat er gelezen is."""
    assert doc["format"] == 1 and set(doc) >= {"spots", "comments", "withdrawals"}
    out = {"spots": [], "comments": [], "withdrawals": []}

    def expected(msg: dict, read: dict) -> None:
        for name, want in (msg.get("expect") or {}).items():
            assert read[name] == want, (read["messageid"], name, read[name], want)

    for msg in doc["spots"]:
        read = read_spot(msg)
        assert read["title"] and read["poster"] and 0 < read["stamp"] < spotnet.MAX_STAMP, read
        if msg.get("sig"):  # wat de app van de inzender er bij het ophalen van vond: dat blijft zo
            assert read["header"] == msg["sig"], read
        expected(msg, read)
        out["spots"].append(read)
    for msg in doc["comments"]:
        read = read_comment(msg)
        assert read["poster"] and read["stamp"] > 0 and msg["spot"] in read["spot"], read
        expected(msg, read)
        out["comments"].append(read)
    by_mid = {s["messageid"]: s for s in out["spots"]}
    for msg in doc["withdrawals"]:
        read = read_withdrawal(msg)
        w = read.pop("found")
        # Een eigen intrekbericht is ondertekend: zonder geldige handtekening is er geen spotter
        assert read["target"] and read["spotter"] and read["stamp"] > 0, read
        spot = by_mid.get(read["target"])
        if spot:  # de spot staat in hetzelfde bestand: het intrekbericht hoort erbij en mag worden uitgevoerd
            assert read["spotter"] == spot["spotter"], (read, spot)
            assert spotnet.withdrawal_applies(w, spot["spotter"], spot["stamp"]), (read, spot)
        expected(msg, read)
        out["withdrawals"].append(read)
    return out


def serve(doc: dict) -> FakeNNTPServer:
    """Een nagemaakte server waar precies de berichten uit het bestand op staan, byte voor byte."""
    groups = {"free.pt": [], "free.usenet": []}
    srv = FakeNNTPServer("free.pt", groups["free.pt"], {}, {}, groups={"free.usenet": groups["free.usenet"]})
    for group, msgs in (("free.pt", doc["spots"] + doc["withdrawals"]), ("free.usenet", doc["comments"])):
        for num, msg in enumerate(sorted(msgs, key=lambda m: spotnet.parse_date(raw_value(m["head"], "date"))),
                                  start=100):
            h = overview_of(msg, num)
            mid = spotnet.strip_angle(h["messageid"])
            groups[group].append({"num": num, "subject": h["subject_raw"], "from": h["from_raw"], "date": h["date"],
                                  "mid": mid, "refs": h["references"], "latin1": True})
            srv.heads[mid] = list(msg["head"])
            srv.raw_heads.add(mid)
            srv.body_lines[mid] = [line.encode("latin-1") for line in msg["body"]]
            srv.bodies[mid] = b"\r\n".join(srv.body_lines[mid])
    return srv


def replay(doc: dict, tmp_path) -> None:
    """Haalt de berichten op zoals een gebruiker dat doet (spots ophalen, spot openen, reacties ophalen) en kijkt of
    er hetzelfde uit komt als bij het los lezen."""
    read = check_doc(doc)
    srv = serve(doc)
    try:
        db = DB(tmp_path / "terug.db")
        db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                          "nntp_pass": "geheim"})
        svc = SpotService(db, tmp_path / "terug-cache")
        svc.sync()
        withdrawn = {w["target"] for w in read["withdrawals"]}
        for spot in read["spots"]:
            row = db.get_spot(spot["messageid"])
            assert row is not None, spot["messageid"]
            assert (row["title"], row["poster"], row["sig"]) == (spot["title"], spot["poster"], spot["header"]), row
            assert bool(row["hidden"] & HIDE_WITHDRAWN) == (spot["messageid"] in withdrawn), row
            full = svc.spot_full(spot["messageid"])
            assert (full.description, full.signed) == (spot["description"], spot["message"]), spot["messageid"]
            mine = sorted((c["poster"], c["body"]) for c in read["comments"] if spot["messageid"] in c["spot"])
            got = svc.fetch_comments(spot["messageid"])["comments"]
            assert sorted((c["poster"], c["body"]) for c in got) == mine, spot["messageid"]
    finally:
        srv.close()


# ---------- het hulpje ----------
def test_helper_takes_only_your_own_messages_and_nothing_private(tmp_path):
    made = scenario(tmp_path)
    srv, data = made["srv"], made["data"]
    try:
        files = [p for p in (data / "spots.db", data / "spots.db-wal") if p.exists()]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        asked, posted = len(srv.commands), len(srv.posted)
        target = tmp_path / "eigen-berichten.json"
        said: list[str] = []
        result = helper().run(data, target, [], say=said.append)

        # Alleen lezen: de database is niet aangeraakt, en naar de server ging niets anders dan opvragen
        assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in files] == before
        assert len(srv.posted) == posted
        assert {c.split()[0].upper() for c in srv.commands[asked:]} <= {"AUTHINFO", "GROUP", "XOVER", "ARTICLE", "QUIT"}

        text = target.read_text(encoding="utf-8")
        assert json.loads(text) == result and result["format"] == 1
        # Wat erin staat: de twee eigen spots, de eigen reactie en het eigen intrekbericht. Een spot van iemand
        # anders onder dezelfde naam komt ook mee (het hulpje kan dat niet zien) en staat er als zodanig in: daarom
        # wordt elk bestand nagekeken voordat het in de map met testmateriaal komt.
        why = {spotnet.strip_angle(raw_value(s["head"], "message-id")): s["why"] for s in result["spots"]}
        assert why == {made["kept"]: "zelf geplaatst met Spotvervanger", made["gone"]: "zelf geplaatst met Spotvervanger",
                       made["namesake"]: "zelfde naam"}
        assert [spotnet.strip_angle(raw_value(c["head"], "message-id")) for c in result["comments"]] == [made["own_comment"]]
        assert [spotnet.strip_angle(raw_value(w["head"], "message-id")) for w in result["withdrawals"]] == [made["withdrawal"]]
        assert result["comments"][0]["spot"] == made["kept"]
        assert any("Eigen reactie op de proefspot" in line for line in result["comments"][0]["body"])
        # Wat er niet in staat: berichten van anderen onder een andere naam
        for absent in (made["other"], made["other_comment"], "Reactie van een ander", "Andere Film", "Iemand Anders"):
            assert absent not in text, absent
        # ...de gegevens van de Usenet-server en het downloadprogramma, en de eigen sleutel
        secret = signing.key_to_json(made["svc"].comment_key())
        for absent in (USER, PASSWORD, SAB_KEY, str(srv.port), secret["d"], secret["p"], secret["q"]):
            assert absent not in text, absent
        # ...en alles waaruit de provider of de verbinding blijkt: van zo'n kop staat alleen de naam erin
        for absent in ("provider.example", "203.0.113.7", "Provider BV", "0123456789abcdef0123456789abcdef"):
            assert absent not in text, absent
        for msg in result["spots"][:2] + result["comments"] + result["withdrawals"]:
            assert {"path", "x-trace", "nntp-posting-host", "organization", "xref", "x-complaints-to",
                    "x-user-gravatar"} <= set(msg["dropped"]), msg["dropped"]
        only_allowed(result)

        # De eigen berichten zijn precies wat de app geplaatst heeft: ze kloppen helemaal
        read = check_doc(result)
        own = {s["messageid"]: s for s in read["spots"]}
        for mid, title in ((made["kept"], "Proefserie S01E01 2160p"), (made["gone"], "Proefserie S01E02 2160p")):
            assert (own[mid]["title"], own[mid]["poster"], own[mid]["category"]) == (title, "Proefzender", "series")
            assert (own[mid]["header"], own[mid]["message"]) == (SIG_VALID, SIG_VALID), own[mid]
            assert own[mid]["description"] == DESC and own[mid]["website"] == "https://example.org/info"
        assert read["comments"][0]["signed"] and read["comments"][0]["poster"] == "Proef Zender"
        assert read["comments"][0]["body"] == "Eigen reactie op de proefspot"
        assert read["withdrawals"][0]["target"] == made["gone"]
        assert read["withdrawals"][0]["spotter"] == own[made["gone"]]["spotter"]
        assert any("spot:" in line for line in said) and any("reactie:" in line for line in said)
    finally:
        srv.close()
    replay(result, tmp_path)


def test_helper_knows_your_name_with_an_accent(tmp_path):
    """Sinds 10.1.1 leest het hulpje de naam in een bericht zoals de app dat doet. Spotvervanger zelf plaatst alleen
    namen zonder accenten, maar een ander programma zet 'José' als UTF-8 of als MIME-woord in de kop; het hulpje las
    dat teken voor teken ('JosÃ©'), vond de naam niet terug en sloeg die berichten over."""
    mod = helper()
    assert [mod.sender(v) for v in ("Jos\xe9 <a@b>", "Jos\xc3\xa9 <a@b>", "=?UTF-8?B?Sm9zw6k=?= <a@b>",
                                    "=?iso-8859-1?Q?Jos=E9?= <a@b>", '"Proef Zender" <a@b>', "=?onzin <a@b>",
                                    "Ren\x81e <a@b>")] == ["josé"] * 4 + ["proef zender", "=?onzin", "ren\ufffde"]
    srv = FakeNNTPServer("free.pt", [], {}, {}, groups={"alt.binaries.ftd": [], "free.usenet": []})
    try:
        data = tmp_path / "data"
        data.mkdir()
        db = DB(data / "spots.db")
        db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": USER,
                          "nntp_pass": PASSWORD})
        svc = SpotService(db, tmp_path / "cache")
        client = TestClient(create_app(db_path=str(data / "spots.db"), data_dir=str(data), service=svc,
                                       start_scheduler=False))
        key = signing.generate_key()
        # Zoals het op Usenet staat: de bytes van de naam, hier als tekst met één teken per byte
        names = {"Windows-1252": "Jos\xe9", "UTF-8": "José".encode().decode("latin-1"), "MIME": "=?UTF-8?B?Sm9zw6k=?="}
        mids = {}
        for n, (form_, name) in enumerate(names.items()):
            mids[form_], article = spotnet.build_spot(f"Proeffilm {form_} 2026 1080p", name, "", "Omschrijving", "", 0,
                                                      "a09d07z00", 5000 + n, (0, 0, []), [f"nzb-{n}@spot.net"], key,
                                                      "Spotnet 3.0")
            put(srv, article)
        stranger, article = spotnet.build_spot("Van Een Ander 2026 1080p", "Josefien", "", "Omschrijving", "", 0,
                                               "a09d07z00", 6000, (0, 0, []), ["nzb-x@spot.net"], key, "Spotnet 3.0")
        put(srv, article)
        assert svc.sync() == 4
        assert {s["title"]: (s["poster"], s["sig"]) for s in db.query_spots()} == {
            "Van Een Ander 2026 1080p": ("Josefien", SIG_VALID), **{f"Proeffilm {f} 2026 1080p": ("José", SIG_VALID) for f in names}}
        # (de handtekening van een reactie gaat over het message-id, niet over de naam)
        comment, article = spotnet.build_comment(mids["UTF-8"], "Proeffilm UTF-8 2026 1080p", "Jose",
                                                 "Een eigen reactie", key, "Spotnet 3.0")
        assert article.count(b"From: Jose <") == 1
        put(srv, article.replace(b"From: Jose <", "From: José <".encode()))
        assert [c["poster"] for c in client.post(f"/api/comments/{mids['UTF-8']}").json()["comments"]] == ["José"]
        result = mod.run(data, tmp_path / "uit.json", ["José"], say=lambda *a: None)
    finally:
        srv.close()
    got = {spotnet.strip_angle(raw_value(s["head"], "message-id")): s["why"] for s in result["spots"]}
    assert got == {mid: "zelfde naam" for mid in mids.values()}, (got, result["notes"])
    assert [spotnet.strip_angle(raw_value(c["head"], "message-id")) for c in result["comments"]] == [comment]
    assert result["notes"] == [] and stranger not in json.dumps(result)
    only_allowed(result)


def test_helper_explains_what_is_missing(tmp_path):
    """Geen database, geen eigen spots of geen Usenet-server ingesteld: een gewone melding, geen foutenlijst."""
    mod = helper()
    with pytest.raises(mod.Stop, match="Geen database gevonden"):
        mod.run(tmp_path, tmp_path / "uit.json", [], say=lambda *a: None)
    db = DB(tmp_path / "spots.db")
    db.save_settings({"comment_name": "Proef Zender"})
    with pytest.raises(mod.Stop, match="geen eigen spots"):
        mod.run(tmp_path, tmp_path / "uit.json", [], say=lambda *a: None)
    assert not (tmp_path / "uit.json").exists()
    assert mod.main(["eigen_berichten.py", str(tmp_path / "bestaat-niet")]) == 1


# ---------- de bewaarde berichten ----------
def only_allowed(doc: dict) -> None:
    for msg in doc["spots"] + doc["comments"] + doc["withdrawals"]:
        for line in msg["head"]:
            if line[:1] in (" ", "\t"):
                continue  # vervolg van de kop erboven
            name = line.split(":", 1)[0].strip().lower()
            assert name not in NEVER and (name in ALLOWED or name.startswith(ALLOWED_PREFIX)), line[:60]


def stored() -> list[Path]:
    return sorted(STORED.glob("*.json"))


def test_there_are_stored_messages():
    assert "nagemaakt.json" in [p.name for p in stored()]


@pytest.mark.parametrize("path", stored(), ids=lambda p: p.name)
def test_stored_messages_hold_only_what_may_be_public(path):
    """Alleen de koppen van de lijst hierboven, en niets wat een Usenet-server er zelf bij zet."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    only_allowed(doc)
    assert set(doc) <= {"format", "made", "source", "spots", "comments", "withdrawals", "notes"}, set(doc)
    for msg in doc["spots"] + doc["comments"] + doc["withdrawals"]:
        assert set(msg) <= {"why", "hidden", "sig", "spot", "head", "body", "dropped", "overview", "expect"}, set(msg)


@pytest.mark.parametrize("path", stored(), ids=lambda p: p.name)
def test_app_reads_the_stored_messages(path, tmp_path):
    """Los gelezen en via een nagemaakte server opgehaald: de app leest elk bewaard bericht, en precies zoals erbij
    staat."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    read = check_doc(doc)
    assert read["spots"], "een bestand zonder spots zegt niets"
    replay(doc, tmp_path)


@pytest.mark.parametrize("path", stored(), ids=lambda p: p.name)
def test_stored_messages_stay_readable_as_they_age(path, tmp_path, monkeypatch):
    """Over tien jaar leest de app dezelfde berichten nog precies zo: er hangt niets af van de datum van vandaag (de
    bewaarde berichten worden vanzelf elk jaar ouder, en de test moet dan niet omvallen)."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 10 * 365 * 86400)
    replay(doc, tmp_path)
