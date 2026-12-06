"""Beveiliging (naar aanleiding van een beveiligingsreview van 9.0b1): grenzen aan wat er van Usenet komt,
geen commando's via message-id's, veilige XML, wachtwoorden niet naar een gewijzigde server, en wat de
webserver meestuurt en weigert. Het ondertekend bijwerken staat in test_update.py."""
import os
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import nntp, spotnet
from spotapp.app import MASK, create_app
from spotapp.nntp import NNTP, NNTPError, valid_messageid
from spotapp.service import SpotService

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")


# ---------- NNTP ----------
class Wire:
    """NNTP-verbinding met een 'server' aan de andere kant van een socketpair: antwoorden van tevoren klaarzetten,
    en daarna nakijken welke commando's de app stuurde."""

    def __init__(self):
        self.app_side, self.server = socket.socketpair()
        self.n = NNTP("example.invalid")
        self.n.sock, self.n.f = self.app_side, self.app_side.makefile("rb")

    def reply(self, data: bytes):
        self.server.sendall(data)

    def sent(self) -> list[str]:
        self.server.setblocking(False)
        out = b""
        try:
            while chunk := self.server.recv(65536):
                out += chunk
        except BlockingIOError:
            pass
        self.server.setblocking(True)
        return out.decode().splitlines()


def test_messageid_check():
    good = ["abc.def@spot.net", "<abc.def@spot.net>", "Ab1-x_y+z=w@free.pt", "a@[127.0.0.1]"]
    bad = ["", "geen-apenstaartje", "a@b\r\nPOST", "a b@c", "<a@b", "a<b@c", "a@b>", "a@b\0", "é@x",
           "a@" + "x" * 250, "@x", "x@"]
    assert all(valid_messageid(m) for m in good), [m for m in good if not valid_messageid(m)]
    assert not any(valid_messageid(m) for m in bad), [m for m in bad if valid_messageid(m)]


def test_no_second_command_via_a_messageid():
    """Een message-id uit een spot (XML van een onbekende) met een regeleinde erin mag geen eigen commando
    worden, bijvoorbeeld POST op jouw account."""
    w = Wire()
    with pytest.raises(NNTPError) as e:
        w.n._send("BODY <a@b>\r\nPOST")
    assert e.value.code == 501 and w.sent() == []
    with pytest.raises(NNTPError):
        w.n.body("a@b>\r\nPOST\r\n<c@d")
    assert w.sent() == []
    # Bij een reeks: de ongeldige worden niet verstuurd en geven None, de rest gewoon
    w.reply(b"222 0 <ok1@x>\r\nregel 1\r\n.\r\n222 0 <ok2@x>\r\nregel 2\r\n.\r\n")
    out = w.n.bodies(["ok1@x", "kwaad@x>\r\nPOST\r\n<y@z", "geen-id", "ok2@x"])
    assert out == [[b"regel 1"], None, None, [b"regel 2"]]
    assert w.sent() == ["BODY <ok1@x>", "BODY <ok2@x>"]


def test_limits_on_what_the_server_sends(monkeypatch):
    monkeypatch.setattr(nntp, "MAX_LINE", 100)
    w = Wire()
    w.reply(b"222 0 <a@b>\r\n" + b"x" * 200 + b"\r\n.\r\n")
    with pytest.raises(NNTPError, match="Te lange regel") as e:
        w.n.body("a@b")
    assert e.value.code == 0  # verbinding niet meer bruikbaar: de pool maakt een nieuwe

    monkeypatch.setattr(nntp, "MAX_ARTICLE", 50)
    w = Wire()
    w.reply(b"222 0 <a@b>\r\n" + b"0123456789\r\n" * 10 + b".\r\n")
    with pytest.raises(NNTPError, match="Te groot"):
        w.n.body("a@b")

    # Een reeks berichten samen: hooguit MAX_BATCH
    monkeypatch.setattr(nntp, "MAX_ARTICLE", 1000)
    monkeypatch.setattr(nntp, "MAX_BATCH", 100)
    w = Wire()
    w.reply((b"222 0 <a@b>\r\n" + b"0123456789\r\n" * 6 + b".\r\n") * 2)
    with pytest.raises(NNTPError, match="Te groot"):
        w.n.bodies(["a@b", "c@d"])


def test_decompression_has_a_limit(monkeypatch):
    nzb = b"<nzb>" + b"<file/>" * 1000 + b"</nzb>"
    assert spotnet.unspecial_zip(spotnet.special_zip(nzb)) == nzb
    monkeypatch.setattr(spotnet, "MAX_NZB", 1 << 20)
    bomb = spotnet.special_zip(b"\0" * (4 << 20))  # 4 MB nullen worden een paar kB
    assert len(bomb) < 10_000
    with pytest.raises(ValueError, match="groter dan toegestaan"):
        spotnet.unspecial_zip(bomb)
    with pytest.raises(ValueError, match="kon niet worden uitgepakt"):
        spotnet.unspecial_zip(spotnet.special_zip(nzb)[:-20])  # afgekapt
    monkeypatch.setattr(spotnet, "MAX_IMAGE", 1 << 20)
    with pytest.raises(ValueError):  # te groot uitgepakt: geen afbeelding
        spotnet.decode_image(spotnet.special_zip(b"\x89PNG\r\n\x1a\n" + b"\0" * (4 << 20)))


def test_xml_without_dtd_or_entities():
    ok = "<Spotnet><Posting><Title>Gewoon</Title></Posting></Spotnet>"
    assert spotnet.parse_spot_xml(ok).title == "Gewoon"
    laughs = ('<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>'
              "<Spotnet><Posting><Title>&lol2;</Title></Posting></Spotnet>")
    external = ('<!DOCTYPE x [<!ENTITY e SYSTEM "file:///c:/windows/win.ini">]>'
                "<Spotnet><Posting><Title>&e;</Title></Posting></Spotnet>")
    for xml in (laughs, external, "<!DOCTYPE Spotnet><Spotnet/>"):
        with pytest.raises(ValueError):
            spotnet.parse_spot_xml(xml)


def test_too_many_nzb_parts(tmp_path, monkeypatch):
    class Conn:
        def connect(self):
            return self

        def close(self):
            pass
    from spotapp.db import DB
    svc = SpotService(DB(tmp_path / "s.db"), tmp_path / "cache", nntp_factory=Conn)
    many = spotnet.SpotFull(nzb_segments=[f"deel{i}@x" for i in range(SpotService.MAX_NZB_SEGMENTS + 1)])
    monkeypatch.setattr(svc, "spot_full", lambda mid, n=None: many)
    with pytest.raises(NNTPError, match="te veel"):
        svc.get_nzb("spot@x")


# ---------- webserver ----------
@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path), start_scheduler=False)
    return app, TestClient(app, base_url="http://127.0.0.1:8765")


def test_security_headers(client):
    app, c = client
    for r in (c.get("/"), c.get("/api/status"), c.get("/static/app.js"),
              c.get("/api/status", headers={"host": "evil.example"})):
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["cross-origin-resource-policy"] == "same-origin"


def test_page_has_no_inline_script_or_style():
    """Met script-src 'self' en style-src 'self' werkt inline code niet: die mag er dus niet in staan."""
    import re
    static = Path(__file__).resolve().parent.parent / "spotapp" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and "<style" not in html
    for text in (html, js):
        assert not re.search(r"""\son[a-z]+\s*=\s*["']""", text), re.search(r"""\son[a-z]+\s*=\s*["'].{0,40}""", text)
        assert not re.search(r"""\sstyle\s*=\s*["']""", text), re.search(r"""\sstyle\s*=\s*["'].{0,40}""", text)


def test_other_websites_cannot_use_the_api(client):
    app, c = client
    assert c.get("/api/settings").status_code == 200
    assert c.get("/api/settings", headers={"sec-fetch-site": "same-origin"}).status_code == 200
    assert c.get("/api/settings", headers={"sec-fetch-site": "none"}).status_code == 200  # zelf ingetypt
    for site in ("cross-site", "same-site"):  # bijv. <img src="http://127.0.0.1:8765/api/..."> op een website
        assert c.get("/api/settings", headers={"sec-fetch-site": site}).status_code == 403
        assert c.post("/api/sync", headers={"sec-fetch-site": site}).status_code == 403
    # De pagina zelf mag je wel via een link op een andere site openen
    assert c.get("/", headers={"sec-fetch-site": "cross-site"}).status_code == 200


def test_secrets_not_sent_to_a_changed_server(client):
    app, c = client
    db = app.state.db
    base = {"nntp_host": "news.eweka.nl", "nntp_port": 563, "nntp_ssl": True, "nntp_user": "u", "nntp_post_host": "",
            "sab_url": "http://localhost:8080"}

    def reset():
        db.save_settings({**base, "nntp_pass": "geheim", "sab_apikey": "sleutel"})

    def save(**changes):
        reset()
        form = {**c.get("/api/settings").json(), **changes}  # zoals het formulier: geheimen als MASK
        r = c.post("/api/settings", json=form)
        assert r.status_code == 200
        s = db.settings()
        return r.json(), s["nntp_pass"], s["sab_apikey"]

    reset()
    assert c.get("/api/settings").json()["nntp_pass"] == MASK
    # Niets aan de server veranderd (ook niet aan hoofdletters en spaties): alles blijft
    for same in ({}, {"nntp_host": " News.Eweka.NL. "}, {"nntp_port": 443}, {"sab_url": "http://LOCALHOST:8080/sabnzbd"},
                 {"nntp_post_host": "post.eweka.nl"}, {"nntp_user": "ander"}):
        out, pw, key = save(**same)
        assert (pw, key) == ("geheim", "sleutel") and "notice" not in out, same
    # Andere server voor lezen of plaatsen, of versleuteling uit: wachtwoord weg
    for other in ({"nntp_host": "news.evil.example"}, {"nntp_post_host": "post.evil.example"}, {"nntp_ssl": False}):
        out, pw, key = save(**other)
        assert (pw, key) == ("", "sleutel") and out["forgotten"] == ["nntp_pass"], other
        assert "wachtwoord is gewist" in out["notice"] and out["nntp_pass"] == ""
    # Ander adres voor SABnzbd (andere pc, poort of http/https): API-key weg
    for other in ("http://evil.example:8080", "http://localhost:9090", "https://localhost:8080"):
        out, pw, key = save(sab_url=other)
        assert (pw, key) == ("geheim", "") and out["forgotten"] == ["sab_apikey"] and "API-key" in out["notice"]
    # Bij het wijzigen meteen het nieuwe wachtwoord ingevuld: dat blijft natuurlijk
    out, pw, key = save(nntp_host="news.newshosting.com", nntp_pass="nieuw", sab_url="http://nas:8080",
                        sab_apikey="nieuwe-sleutel")
    assert (pw, key) == ("nieuw", "nieuwe-sleutel") and "notice" not in out
    en = c.post("/api/settings", json={**c.get("/api/settings").json(), "nntp_host": "x.example"},
                headers={"Accept-Language": "en"}).json()
    assert "password" in en["notice"].lower()


# ---------- SABnzbd: de API-key nooit in een melding (CodeQL, sinds 9.1) ----------
def test_sab_key_never_in_messages(tmp_path):
    import httpx
    from spotapp.sab import Sab, SabError

    key = "geheimeAPIkey1234567890"

    def run(handler) -> str:
        sab = Sab("http://sab.local:8080", key, transport=httpx.MockTransport(handler))
        with pytest.raises(SabError) as e:
            sab.queue()
        return str(e.value)

    def down(request):
        raise httpx.ConnectError(f"geen verbinding met {request.url}", request=request)

    for handler, part in ((lambda r: httpx.Response(500, text=f"fout bij {r.url}"), "HTTP 500"),
                          (lambda r: httpx.Response(404), "HTTP 404"),
                          (lambda r: httpx.Response(403), "weigert de API-key"),
                          (lambda r: httpx.Response(200, text=f"<html>{r.url}</html>"), "Onverwacht antwoord"),
                          (lambda r: httpx.Response(200, json={"status": False, "error": f"key {key} onbekend"}),
                           "onbekend"),
                          (down, "niet bereikbaar")):
        msg = run(handler)
        assert part in msg and key not in msg, msg
    # Via de API (wachtrij rechtsboven en Test SABnzbd) dus ook niet
    from spotapp.db import DB
    db = DB(tmp_path / "s.db")
    db.save_settings({"sab_apikey": key, "sab_url": "http://sab.local:8080"})
    svc = SpotService(db, tmp_path / "c", sab_transport=httpx.MockTransport(down))
    app = create_app(db_path=str(tmp_path / "s.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    for path in ("/api/queue", "/api/test/sab"):
        out = c.get(path).json()
        assert out["ok"] is False and "niet bereikbaar" in out["error"] and key not in out["error"]
