"""Het downloadprogramma kiezen (sinds 9.5): SABnzbd, NZBGet of NZB opslaan in een map.

- NZBGet praat JSON-RPC op <adres>/jsonrpc en leest JSON met een eigen, eenvoudige lezer: "params" moet het laatste
  zijn en letters met accenten moeten gewone UTF-8 zijn. De nep-NZBGet hieronder weigert alles wat een echte
  NZBGet ook niet begrijpt. Staat het programma nzbget op deze computer, dan draait test_real_nzbget ook tegen een
  echte.
- Een map: de bestandsnaam komt uit de titel van een spot (die schrijft iemand anders) en mag nooit buiten de
  gekozen map uitkomen; een bestaand bestand wordt nooit overschreven.
- Het wachtwoord van NZBGet is een geheim zoals de API-key van SABnzbd: gemaskeerd in Instellingen, niet in een
  export, nooit in een melding en gewist als het adres verandert.
"""
import base64
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp import __main__ as main
from spotapp import downloader as dl
from spotapp import i18n, runtime, transfer
from spotapp.app import MASK, create_app
from spotapp.db import DB, DEFAULT_SETTINGS, SECRET_KEYS
from spotapp.nntp import LOGIN_TIP, login_tip
from spotapp.nzbfolder import FolderError, NzbFolder, clean_subdir
from spotapp.nzbget import NzbGet, NzbGetError, NzbGetNotRunning, clean_url
from spotapp.sab import Sab
from spotapp.service import SpotService
from spotapp.spotnet import special_zip

from fake_nntp import FakeNNTPServer
from fake_sab_jobs import KEY, SECOND, JobsSab

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")

NZB = b'<?xml version="1.0"?>\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"><file subject="test"></file></nzb>\n'
PW = "geheim-Wachtwoord1"
AUTO = object()  # FakeNzbGet.next_id: gewoon doortellen


class FakeNzbGet:
    """NZBGet nagedaan: /jsonrpc, inloggen met de Authorization-kop, en net zo kieskeurig over de JSON."""

    def __init__(self, user="nzbget", password=PW):
        self.user, self.password = user, password
        self.requests: list[httpx.Request] = []
        self.calls: list[tuple[str, list]] = []
        self.added: list[dict] = []
        self.restricted = False     # de gebruiker mag alleen toevoegen (AddUsername)
        self.next_id = AUTO         # wat append teruggeeft (0 of false = niet aangenomen)
        self.status = {"DownloadRate": 0, "RemainingSizeLo": 0, "RemainingSizeHi": 0, "DownloadPaused": False}
        self.groups: list[dict] = []
        self.config = [{"Name": "MainDir", "Value": "/downloads"}, {"Name": "Category1.Name", "Value": "Movies"},
                       {"Name": "Category1.DestDir", "Value": ""}, {"Name": "Category2.Name", "Value": "Series"},
                       {"Name": "Category3.Name", "Value": ""}]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if not req.url.path.endswith("/jsonrpc") or req.method != "POST":
            return httpx.Response(404, text="not found")
        wanted = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        if req.headers.get("authorization") != wanted:
            return httpx.Response(401, text="Access denied")
        raw = req.content.decode("utf-8")
        body = json.loads(raw)
        # De lezer van NZBGet: "params" als laatste, en geen \u-codes (die maakt hij stuk)
        assert list(body)[-1] == "params" and "\\u" not in raw, raw[:200]
        method, params = body["method"], body["params"]
        self.calls.append((method, params))
        if self.restricted and method != "append" and method != "version":
            return httpx.Response(200, json={"version": "1.1", "error": {"name": "JSONRPCError", "code": 401,
                                                                       "message": "Access denied"}})
        if method == "version":
            result = "21.0"
        elif method == "config":
            result = self.config
        elif method == "status":
            result = self.status
        elif method == "listgroups":
            result = self.groups
        elif method == "append":
            if len(params) != 9:
                return httpx.Response(200, json={"version": "1.1", "error": {
                    "name": "JSONRPCError", "code": 2, "message": "Invalid parameter (Parameters)"}})
            name, content, category, priority, top, paused, dupekey, dupescore, dupemode = params
            assert (top, paused, dupekey, dupescore, dupemode) == (False, False, "", 0, "SCORE")
            self.added.append({"name": name, "nzb": base64.b64decode(content), "category": category,
                               "priority": priority})
            result = len(self.added) if self.next_id is AUTO else self.next_id
        else:
            return httpx.Response(200, json={"version": "1.1", "error": {"name": "JSONRPCError", "code": 1,
                                                                       "message": "Invalid procedure"}})
        return httpx.Response(200, json={"version": "1.1", "result": result},
                              headers={"Set-Cookie": "Auth-Token=abc123; path=/"})


def _refused(request):
    raise httpx.ConnectError("[Errno 111] Connection refused", request=request)


@pytest.fixture
def dutch():
    """Meldingen die buiten een verzoek om vertaald worden (het venster, het log van Docker): hier Nederlands."""
    token = i18n.use("nl")
    yield
    i18n.reset(token)


# ---------- keuze en instellingen ----------
def test_client_choice_and_what_is_needed():
    assert dl.client_of({}) == dl.client_of({"download_client": ""}) == dl.SABNZBD
    assert dl.client_of({"download_client": " NZBGet "}) == dl.NZBGET
    assert dl.client_of({"download_client": "iets-uit-een-nieuwere-versie"}) == dl.SABNZBD
    # SABnzbd blijft de standaard: wie niets verandert, merkt niets
    assert DEFAULT_SETTINGS["download_client"] == "sabnzbd" and DEFAULT_SETTINGS["new_reset_on_refresh"] is False
    assert not dl.configured({}) and dl.configured({"sab_apikey": "K"})
    assert dl.configured({"download_client": "nzbget", "nzbget_url": "http://nas:6789"})
    assert not dl.configured({"download_client": "nzbget", "nzbget_url": " ", "sab_apikey": "K"})
    assert dl.configured({"download_client": "folder", "nzb_dir": "/nzb"})
    assert not dl.configured({"download_client": "folder", "nzb_dir": "", "sab_apikey": "K"})
    s = {"sab_cat_films": "movies", "sab_cat_series": "tv", "sab_cat_other": "", "nzbget_cat_films": "Movies",
         "nzbget_cat_series": "Series", "nzbget_cat_other": "Rest", "nzb_dir_films": "films", "nzb_dir_series": ""}
    assert [dl.category_for(s, c) for c in ("films", "series", "muziek")] == ["movies", "tv", ""]
    s["download_client"] = "nzbget"
    assert [dl.category_for(s, c) for c in ("films", "series", "muziek")] == ["Movies", "Series", "Rest"]
    s["download_client"] = "folder"
    assert [dl.category_for(s, c) for c in ("films", "series", "muziek")] == ["films", "", ""]


def test_every_category_has_its_own_field():
    """Sinds 10.0b3 heeft elke categorie van Spotvervanger een eigen veld, bij SABnzbd, NZBGet en de map. Leeg laten
    doet wat het altijd deed: boeken, muziek, spellen, applicaties en erotiek volgen 'overig' (bij een map: geen
    submap), en bij films en series is leeg gewoon leeg."""
    from spotapp import spotnet
    assert dl.SPOT_CATEGORIES == tuple(spotnet.CATEGORIES)
    for kind, prefix, other in (("sabnzbd", "sab_cat_", True), ("nzbget", "nzbget_cat_", True), ("folder", "nzb_dir_", False)):
        keys = dl.category_settings(kind)
        assert keys == tuple(prefix + c for c in spotnet.CATEGORIES) + ((prefix + "other",) if other else ())
        for key in keys:  # elk veld bestaat als instelling, en de nieuwe zijn leeg: na bijwerken verandert er niets
            assert key in DEFAULT_SETTINGS and key in transfer.DEVICE_SETTINGS, key
            if not key.endswith(("_films", "_series")):
                assert DEFAULT_SETTINGS[key] == "", key
        base = dict(DEFAULT_SETTINGS, download_client=kind)
        was = {"sabnzbd": ["movies", "tv", ""], "nzbget": ["Movies", "Series", ""], "folder": ["", "", ""]}[kind]
        assert [dl.category_for(base, c) for c in ("films", "series", "muziek")] == was
        s = {**base, prefix + "other": "Rest", prefix + "boeken": " Boeken ", prefix + "erotiek": "18+",
             prefix + "films": "", prefix + "series": "TV"}
        rest = "Rest" if other else ""
        got = {c: dl.category_for(s, c) for c in spotnet.CATEGORIES}
        assert got == {"films": "", "series": "TV", "boeken": "Boeken", "muziek": rest, "spellen": rest,
                       "applicaties": rest, "erotiek": "18+"}, (kind, got)
        assert dl.category_for(s, "iets-nieuws") == rest  # een categorie uit een nieuwere versie: zoals overig
        # De ingevulde namen, elk één keer, in de volgorde van het scherm
        twice = {**s, prefix + "muziek": "boeken", prefix + "spellen": "  "}
        assert dl.category_names(twice, kind) == ["TV", "Boeken", "18+"] + (["Rest"] if other else [])


def test_nzbget_password_is_a_secret():
    assert "nzbget_pass" in SECRET_KEYS
    # Alles van het downloadprogramma hoort bij het apparaat: nooit in een export van de database
    for key in DEFAULT_SETTINGS:
        if key.startswith(("nzbget_", "nzb_dir")) or key == "download_client":
            assert key in transfer.DEVICE_SETTINGS, key


@pytest.mark.parametrize("name,expected", [
    ("Film.2026.2160p.NLsubs", "Film.2026.2160p.NLsubs"),
    ("../../etc/passwd", "etc passwd"),
    ("..\\..\\Windows\\System32\\x", "Windows System32 x"),
    ("C:\\Users\\x", "C Users x"),
    ('a<b>c:d"e|f?g*h', "a b c d e f g h"),
    ("  Titel met   spaties.  ", "Titel met spaties"),
    ("regel\r\nnog een\ttab\x00", "regel nog een tab"),
    ("Café Müller – één", "Café Müller – één"),
    ("", "spot"), ("...", "spot"), ("/", "spot"),
    ("CON", "spot CON"), ("nul.txt", "spot nul.txt"), ("com1", "spot com1"), ("Console", "Console"),
])
def test_safe_name(name, expected):
    out = dl.safe_name(name)
    assert out == expected
    assert not set(out) & set('\\/:*?"<>|') and out == out.strip(" .") and out


def test_safe_name_length():
    assert len(dl.safe_name("a" * 500)) == 200 and len(dl.safe_name("a" * 500, 150)) == 150
    assert dl.safe_name("a" * 199 + ". b") == "a" * 199  # geen punt of spatie aan het eind na het afkappen


@pytest.mark.parametrize("url,api,user,password", [
    ("", "http://localhost:6789/jsonrpc", "", ""),
    ("localhost:6789", "http://localhost:6789/jsonrpc", "", ""),
    (" http://nas:6789/ ", "http://nas:6789/jsonrpc", "", ""),
    ("http://nas:6789/jsonrpc", "http://nas:6789/jsonrpc", "", ""),
    ("http://nas:6789/xmlrpc", "http://nas:6789/jsonrpc", "", ""),
    ("https://nas.example.nl/nzbget/", "https://nas.example.nl/nzbget/jsonrpc", "", ""),
    ("http://nas:6789/?x=1#y", "http://nas:6789/jsonrpc", "", ""),
    # Naam en wachtwoord in het adres: eruit, want het adres komt in meldingen te staan
    ("http://piet:geheim@nas:6789", "http://nas:6789/jsonrpc", "piet", "geheim"),
    ("192.168.1.5:6789", "http://192.168.1.5:6789/jsonrpc", "", ""),
])
def test_nzbget_address(url, api, user, password):
    assert clean_url(url) == (api, user, password)


# ---------- NZBGet ----------
def test_nzbget_request_as_nzbget_wants_it():
    fake = FakeNzbGet()
    n = NzbGet("http://localhost:6789", "nzbget", PW, transport=httpx.MockTransport(fake))
    assert n.version() == "21.0" and n.categories() == ["Movies", "Series"]
    assert n.add_nzb(NZB, "Café Müller – één: twee/drie", "Movies") == "1"
    req = fake.requests[-1]
    # Bij localhost meteen naar 127.0.0.1 (geen 2 seconden wachten op IPv6), met dezelfde Host-kop
    assert (req.url.host, req.url.port, req.url.path, req.headers["host"]) == ("127.0.0.1", 6789, "/jsonrpc",
                                                                             "localhost:6789")
    assert req.headers["connection"] == "close" and req.headers["content-type"] == "application/json"
    assert "cookie" not in req.headers  # het inlogcookie van NZBGet wordt niet bewaard
    # Het wachtwoord alleen in de Authorization-kop, nooit in het adres of de inhoud
    assert PW not in str(req.url) and PW.encode() not in req.content
    assert fake.added == [{"name": "Café Müller – één twee drie.nzb", "nzb": NZB, "category": "Movies", "priority": 0}]
    assert "Café Müller – één".encode("utf-8") in req.content  # gewone UTF-8, geen \u-codes
    assert n.add_nzb(NZB, "Tweede", "", priority=50) == "2" and fake.added[1]["priority"] == 50


def test_nzbget_login_from_the_address():
    fake = FakeNzbGet(user="piet", password="pw-in-adres")
    n = NzbGet("http://piet:pw-in-adres@nas:6789", transport=httpx.MockTransport(fake))
    assert n.version() == "21.0" and n.url == "http://nas:6789/jsonrpc"
    # De velden Gebruikersnaam en Wachtwoord gaan voor
    n = NzbGet("http://piet:oud@nas:6789", "piet", "pw-in-adres", transport=httpx.MockTransport(fake))
    assert n.version() == "21.0"
    # Zonder inlog (NZBGet zonder wachtwoord): geen Authorization-kop
    seen = []
    n = NzbGet("http://nas:6789", "", "", transport=httpx.MockTransport(
        lambda r: (seen.append(r.headers.get("authorization")), httpx.Response(200, json={"result": "24.5"}))[1]))
    assert n.version() == "24.5" and seen == [None]


def test_nzbget_messages_never_show_the_password():
    def run(handler, call=lambda n: n.queue(), kind=NzbGetError) -> str:
        n = NzbGet("http://nas.local:6789", "nzbget", PW, transport=httpx.MockTransport(handler))
        with pytest.raises(kind) as e:
            call(n)
        assert PW not in str(e.value), str(e.value)
        return str(e.value)

    def down(request):
        raise httpx.ConnectTimeout(f"geen verbinding met {request.url} ({PW})", request=request)

    fake = FakeNzbGet(password="iets-anders")
    assert "weigert de gebruikersnaam of het wachtwoord" in run(fake)
    assert "HTTP 500" in run(lambda r: httpx.Response(500, text=f"fout {PW}"))
    assert "Onverwacht antwoord" in run(lambda r: httpx.Response(200, text=f"<html>{PW}</html>"))
    assert "Onverwacht antwoord" in run(lambda r: httpx.Response(200, json=[1, 2]))
    assert "bestaat niet" in run(lambda r: httpx.Response(200, json={"error": {"code": 1, "message": f"{PW} bestaat niet"}}))
    assert "niet bereikbaar op http://nas.local:6789/jsonrpc" in run(down)
    msg = run(_refused, kind=NzbGetNotRunning)
    assert "NZBGet draait niet" in msg and "http://nas.local:6789/jsonrpc" in msg
    # Een gebruiker die alleen mag toevoegen (AddUsername): versie en toevoegen werken, de rest krijgt een nette melding
    limited = FakeNzbGet()
    limited.restricted = True
    assert "staat dit niet toe" in run(limited)
    n = NzbGet("http://nas.local:6789", "nzbget", PW, transport=httpx.MockTransport(limited))
    assert n.version() == "21.0" and n.categories() == [] and n.add_nzb(NZB, "Film") == "1"
    # NZBGet neemt de NZB niet aan (0 of false): niet als verstuurd tellen
    for refused in (0, -1, False, None, "1"):
        bad = FakeNzbGet()
        bad.next_id = refused
        assert "niet aangenomen" in run(bad, lambda n: n.add_nzb(NZB, "Film"))


def test_nzbget_not_running_is_recognised():
    with socket.socket() as s:  # een poort waar zeker niets luistert
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    n = NzbGet(f"http://127.0.0.1:{port}", "nzbget", PW)
    with pytest.raises(NzbGetNotRunning, match="NZBGet draait niet"):
        n.version()
    with pytest.raises(NzbGetNotRunning):  # ook bij de categorieën: 'draait niet' gaat voor een lege lijst
        n.categories()


def test_nzbget_localhost_in_docker_explains(monkeypatch):
    monkeypatch.setenv(runtime.ENV, "docker")
    n = NzbGet("http://localhost:6789", "nzbget", PW, transport=httpx.MockTransport(_refused))
    with pytest.raises(NzbGetError, match="de container zelf") as e:
        n.version()
    assert not isinstance(e.value, NzbGetNotRunning)
    other = NzbGet("http://192.168.1.5:6789", "nzbget", PW, transport=httpx.MockTransport(_refused))
    with pytest.raises(NzbGetNotRunning):
        other.version()


def test_nzbget_queue_in_the_shape_of_sabnzbd():
    fake = FakeNzbGet()
    n = NzbGet("http://nas:6789", "nzbget", PW, transport=httpx.MockTransport(fake))
    assert n.queue() == {"speed": "0 ", "timeleft": "0:00:00", "paused": False, "status": "Idle", "count": 0,
                         "slots": []}
    fake.status = {"DownloadRate": 5 << 20, "RemainingSizeLo": 300 << 20, "RemainingSizeHi": 0,
                   "DownloadPaused": False}
    fake.groups = [{"NZBName": "Film.2026", "FileSizeMB": 400, "RemainingSizeMB": 100, "Status": "DOWNLOADING"},
                   {"NZBName": "Serie.S01", "FileSizeMB": 2048, "RemainingSizeMB": 2048, "Status": "QUEUED"}]
    q = n.queue()
    assert (q["speed"], q["timeleft"], q["status"], q["count"]) == ("5.0 M", "0:01:00", "Downloading", 2)
    assert q["slots"][0] == {"name": "Film.2026", "percentage": "75", "timeleft": "0:00:20", "status": "Downloading",
                             "size": "400 MB"}
    assert q["slots"][1]["size"] == "2.0 GB" and q["slots"][1]["status"] == "Queued"
    fake.status["DownloadPaused"] = True
    assert n.queue()["status"] == "Paused" and n.queue()["paused"] is True
    fake.groups = [{"NZBName": f"n{i}", "FileSizeMB": 1, "RemainingSizeMB": 1, "Status": "QUEUED"} for i in range(30)]
    q = n.queue()
    assert q["count"] == 30 and len(q["slots"]) == 20  # de teller telt alles, de lijst blijft kort
    assert fake.calls[-1] == ("listgroups", [0])


# ---------- een map ----------
def test_folder_writes_safely(tmp_path):
    base = tmp_path / "nzb"
    base.mkdir()
    f = NzbFolder(str(base))
    assert f.prepare() == base and not list(base.iterdir())  # de schrijftest ruimt zichzelf op
    assert f.add_nzb(NZB, "Film.2026.2160p") == "Film.2026.2160p.nzb"
    assert (base / "Film.2026.2160p.nzb").read_bytes() == NZB
    # Nooit overschrijven: een tweede keer krijgt een nummer
    (base / "Film.2026.2160p.nzb").write_bytes(b"van iemand anders")
    assert f.add_nzb(NZB, "Film.2026.2160p") == "Film.2026.2160p (2).nzb"
    assert f.add_nzb(NZB, "Film.2026.2160p") == "Film.2026.2160p (3).nzb"
    assert (base / "Film.2026.2160p.nzb").read_bytes() == b"van iemand anders"
    # Een titel kan nooit een andere map aanwijzen, en een submap is één naam in de gekozen map
    assert f.add_nzb(NZB, "../../buiten") == "buiten.nzb" and (base / "buiten.nzb").is_file()
    assert f.add_nzb(NZB, "Aflevering", "series") == "Aflevering.nzb" and (base / "series" / "Aflevering.nzb").is_file()
    assert f.add_nzb(NZB, "Elders", "../../weg") == "Elders.nzb" and (base / "weg" / "Elders.nzb").is_file()
    assert f.add_nzb(NZB, "Café Müller – één") == "Café Müller – één.nzb"
    if sys.platform != "win32":  # (onder Windows kan het hele pad in de testmap dan te lang worden)
        assert len(f.add_nzb(NZB, "x" * 400)) == 154
    everything = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert all(base in p.parents and p.suffix == ".nzb" for p in everything), everything  # ook geen .tmp over


@pytest.mark.parametrize("name,expected", [("films", "films"), (" Films/ ", "Films"), ("../x", "x"), ("a\\b", "a b"),
                                           ("", ""), (" ", ""), ("..", ""), ("/", ""), (None, "")])
def test_subfolder_is_one_name(name, expected):
    assert clean_subdir(name) == expected


def test_folder_problems_say_what_to_do(tmp_path, monkeypatch):
    with pytest.raises(FolderError, match="Kies eerst een map"):
        NzbFolder("").prepare()
    with pytest.raises(FolderError, match="volledige map"):
        NzbFolder("downloads/nzb").prepare()
    with pytest.raises(FolderError, match="volledige map"):
        NzbFolder("nzb").add_nzb(NZB, "Film")
    missing = tmp_path / "bestaat-niet"
    with pytest.raises(FolderError, match="bestaat niet. Maak hem eerst aan"):
        NzbFolder(str(missing)).prepare()
    with pytest.raises(FolderError, match="bestaat niet"):
        NzbFolder(str(missing)).add_nzb(NZB, "Film")
    assert not missing.exists()  # de app maakt de map niet zelf aan: een tikfout zou anders stil een map maken
    a_file = tmp_path / "bestand.txt"
    a_file.write_text("x")
    with pytest.raises(FolderError, match="is geen map"):
        NzbFolder(str(a_file)).prepare()
    base = tmp_path / "nzb"
    base.mkdir()

    def refuse(self, data):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "write_bytes", refuse)
    with pytest.raises(FolderError, match="kan niet schrijven in .*Permission denied"):
        NzbFolder(str(base)).prepare()
    with pytest.raises(FolderError, match="kan niet schrijven"):
        NzbFolder(str(base)).add_nzb(NZB, "Film")
    # In Docker: de map moet een volume zijn, en bij rechten staat erbij als welke gebruiker de container draait
    monkeypatch.setenv(runtime.ENV, "docker")
    with pytest.raises(FolderError, match="bestaat niet in de container.*volume"):
        NzbFolder(str(missing)).prepare()
    if hasattr(os, "getuid"):
        with pytest.raises(FolderError, match=f"gebruiker {os.getuid()}:{os.getgid()}"):
            NzbFolder(str(base)).prepare()


# ---------- via de app, met een nep-Usenet-server ----------
@pytest.fixture
def env(tmp_path):
    now = time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime())
    spots = [("Show.S01E01.2160p.WEB-DL.NLsubs", "e1", 1, "17a09d07"), ("Whalefall.2026.2160p.WEB.NLsubs", "w1", 0, "17a09d07"),
             ("Een: Album / Artiest?", "m1", 0, "27a00")]
    overview, heads, bodies = [], {}, {}
    for i, (title, mid, z, cats) in enumerate(spots, start=100):
        cat = cats[0]
        overview.append({"num": i, "subject": title, "from": f"Bart <k@{cats}z0{z}.1000.1.1700000000.0.S>",
                         "date": now, "mid": f"{mid}@spot.net"})
        xml = (f"<Spotnet><Posting><Title>{title}</Title><Category>0{cat}<Sub>0{cat}a09</Sub></Category>"
               f"<NZB><Segment>{mid}-nzb@spot.net</Segment></NZB></Posting></Spotnet>")
        heads[f"{mid}@spot.net"] = ["Subject: " + title, "X-XML: " + xml[:60], "X-XML: " + xml[60:]]
        bodies[f"{mid}-nzb@spot.net"] = special_zip(NZB)
    srv = FakeNNTPServer("free.pt", overview, heads, bodies)
    fake = FakeNzbGet()
    sab_calls = []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/jsonrpc"):
            return fake(req)
        sab_calls.append(req)
        mode = req.url.params.get("mode")
        if mode == "addfile":
            return httpx.Response(200, json={"status": True, "nzo_ids": [f"SABnzbd_nzo_{len(sab_calls)}"]})
        if mode == "queue":
            return httpx.Response(200, json={"queue": {"speed": "10 M", "timeleft": "0:01:00", "slots": []}})
        return httpx.Response(200, json={"version": "4.5.1"})

    db = DB(tmp_path / "t.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "sab_apikey": "KEY", "sab_url": "http://sab.local:8080",
                      "nzbget_url": "http://nas.local:6789", "nzbget_user": "nzbget", "nzbget_pass": PW})
    svc = SpotService(db, tmp_path / "cache", sab_transport=httpx.MockTransport(handler))
    app = create_app(db_path=str(tmp_path / "t.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    client = TestClient(app)
    assert svc.sync() == 3, svc.status.message
    fake.nntp = srv
    yield client, svc, fake, sab_calls
    srv.close()


def _choose(client, kind, **more):
    r = client.post("/api/settings", json={**client.get("/api/settings").json(), "download_client": kind, **more})
    assert r.status_code == 200, r.text
    return r.json()


def test_sabnzbd_stays_the_default(env):
    client, svc, fake, sab_calls = env
    st = client.get("/api/status").json()
    assert st["download"] == "sabnzbd" and st["configured"] == {"nntp": True, "download": True}
    r = client.post("/api/send", json={"messageids": ["w1@spot.net"]}).json()
    assert r["sent"] == 1 and len(sab_calls) == 1 and not fake.requests
    assert sab_calls[0].url.params["cat"] == "movies"
    q = client.get("/api/queue").json()
    assert q["ok"] and q["client"] == "sabnzbd" and q["speed"] == "10 M"


@pytest.fixture
def jobs(tmp_path):
    """De app met een nagemaakte SABnzbd waar downloads in staan (zie fake_sab_jobs)."""
    sab = JobsSab()
    db = DB(tmp_path / "t.db")
    db.save_settings({"sab_apikey": KEY, "sab_url": "http://sab.local:8080"})
    svc = SpotService(db, tmp_path / "cache", sab_transport=httpx.MockTransport(sab))
    app = create_app(db_path=str(tmp_path / "t.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    yield TestClient(app), svc, sab


def test_downloads_of_sabnzbd(jobs):
    """Sinds 10.1: de wachtrij met voortgang, en wat er klaar is of misging."""
    client, svc, sab = jobs
    d = client.get("/api/downloads").json()
    assert d["ok"] and d["client"] == "sabnzbd" and d["count"] == 3 and d["speed"] == "10.5 M" and d["paused"] is False
    assert d["left"] == 950 << 20 and d["timeleft"] == "0:02:30"
    assert d["queue"][0] == {"id": "SABnzbd_nzo_aaa", "name": "Eerste download", "status": "Downloading",
                             "label": "Wordt gedownload", "paused": False, "percentage": 60, "size": 1000 << 20,
                             "left": 400 << 20, "timeleft": "0:01:40"}
    # SABnzbd noemt de tweede ook Downloading, maar die is nog niet aan de beurt
    assert [(j["label"], j["paused"]) for j in d["queue"][1:]] == [("Wacht", False), ("Gepauzeerd", True)]
    assert [(h["label"], h["busy"], h["failed"], h["error"]) for h in d["history"]] == [
        ("Uitpakken", True, False, ""), ("Mislukt", False, True, "Aborted, cannot be completed"), ("Klaar", False, False, "")]
    assert "geheim-wachtwoord" not in json.dumps(d) and KEY not in json.dumps(d)
    en = client.get("/api/downloads", headers={"Accept-Language": "en"}).json()
    assert [j["label"] for j in en["queue"]] == ["Downloading", "Waiting", "Paused"]
    # De hele wachtrij gepauzeerd: dan gaat alleen iets met voorrang door
    sab.paused = True
    sab.jobs[1].update(priority="Force", status="Downloading")
    d = client.get("/api/downloads").json()
    assert d["paused"] is True and [j["label"] for j in d["queue"]] == ["Wacht", "Wordt gedownload", "Gepauzeerd"]


def test_downloads_long_queue_and_strange_answers(jobs):
    client, svc, sab = jobs
    sab.jobs = [sab.job(f"n{i}", f"Download {i}", 100, 100) for i in range(130)]
    d = client.get("/api/downloads").json()
    assert d["count"] == 130 and len(d["queue"]) == 100
    q = client.get("/api/queue").json()     # bovenin stond hooguit 20 (zoveel vragen we er)
    assert q["count"] == 130 and len(q["slots"]) == 20
    # Een nieuwere SABnzbd met een andere stand, en een antwoord waar van alles aan ontbreekt
    slots = [{"status": "Iets nieuws", "mb": "geen getal", "mbleft": None, "percentage": "nan"}, {}]
    done = [{"status": "Failed", "fail_message": f"Fout met apikey={KEY} " + "x" * 900}, {}]
    sab.answer = lambda p: {"queue": {"slots": slots}} if p["mode"] == "queue" else {"history": {"slots": done}}
    d = client.get("/api/downloads").json()
    assert d["ok"] and d["queue"][0]["name"] == "?" and d["queue"][0]["percentage"] == 0 and d["queue"][0]["size"] == 0
    assert len(d["history"][0]["error"]) <= 300 and KEY not in json.dumps(d), d["history"]


def test_steering_downloads(jobs):
    client, svc, sab = jobs
    job = lambda i: client.get("/api/downloads").json()["queue"][i]
    post = lambda what, ident="": client.post(f"/api/downloads/{what}", json={"id": ident})
    client.get("/api/queue")
    assert post("pause", "SABnzbd_nzo_aaa").json() == {"ok": True} and job(0)["paused"] is True
    assert post("resume", "SABnzbd_nzo_aaa").json() == {"ok": True} and job(0)["paused"] is False
    assert post("cancel", SECOND).status_code == 200
    assert [j["name"] for j in client.get("/api/downloads").json()["queue"]] == ["Eerste download", "Derde download"]
    assert client.get("/api/queue").json()["count"] == 2    # bovenin meteen goed, niet pas na een paar seconden
    assert post("pause").status_code == 200 and sab.paused is True
    assert post("resume").status_code == 200 and sab.paused is False
    assert sab.steered()[2] == ("queue", "delete", SECOND, "1")
    # Intussen klaar of al weg: een gewone melding
    r = post("cancel", SECOND)
    assert r.status_code == 409 and r.json()["detail"] == "Deze download staat niet meer in de wachtrij van SABnzbd"
    # Nooit meer dan één download tegelijk weg: all, komma's en andere dingen gaan niet naar SABnzbd
    before = len(sab.calls)
    for bad in ("", "all", "ALL", "SABnzbd_nzo_aaa,SABnzbd_nzo_ccc", f"{SECOND},all", "SABnzbd_nzo_aaa ", "SABnzbd_nzo_aaa\n", "../x",
                "SABnzbd_nzo_é"):
        assert post("cancel", bad).status_code == 409, bad
    assert client.post("/api/downloads/cancel", json={"id": "SABnzbd_nzo_" + "a" * 200}).status_code == 422
    assert len(sab.calls) == before and len(sab.jobs) == 2
    # SABnzbd staat uit of weigert de sleutel: zeggen wat er is
    sab.off = True
    out = client.get("/api/downloads").json()
    assert out["ok"] is False and out["down"] is True and "SABnzbd draait niet" in out["error"]
    r = post("pause")
    assert r.status_code == 409 and "SABnzbd draait niet" in r.json()["detail"]
    sab.off = False
    client.post("/api/settings", json={"sab_apikey": "andere"})
    out = client.get("/api/downloads").json()
    assert out["ok"] is False and out["down"] is False and "andere" not in json.dumps(out), out


def test_clear_the_list_of_downloads(jobs):
    """Sinds 10.1b3: de lijst met laatste downloads leegmaken. Nooit de bestanden, en nooit de wachtrij."""
    client, svc, sab = jobs
    assert client.post("/api/downloads/clear").json() == {"ok": True}
    assert sab.steered() == [("history", "delete", "all", None)]   # geen del_files
    d = client.get("/api/downloads").json()
    assert [h["name"] for h in d["history"]] == ["Wordt uitgepakt"] and len(d["queue"]) == 3
    assert client.post("/api/downloads/clear", headers={"Origin": "https://evil.example"}).status_code == 403
    sab.off = True
    r = client.post("/api/downloads/clear")
    assert r.status_code == 409 and "SABnzbd draait niet" in r.json()["detail"]


def test_downloads_says_how_your_own_sabnzbd_is(jobs):
    """De balk bovenaan Downloads bij een eigen SABnzbd: versie, adres en een link die ook echt werkt."""
    client, svc, sab = jobs
    pc = TestClient(client.app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    look = lambda c: c.get("/api/downloads").json()
    d = look(client)
    assert d["version"] == "5.2.1"
    assert d["sab"] == {"embedded": False, "address": "http://sab.local:8080", "url": "http://sab.local:8080/"}
    assert client.get("/api/status").json()["sab_update"] is False
    # Op deze computer: de link werkt alleen op deze computer zelf
    svc.db.save_settings({"sab_url": "http://gebruiker:geheim@localhost:8080/sabnzbd/api"})
    assert look(pc)["sab"]["url"] == "http://localhost:8080/sabnzbd"
    assert look(client)["sab"] == {"embedded": False, "address": "http://localhost:8080/sabnzbd", "url": ""}
    svc.db.save_settings({"sab_url": "javascript:alert(1)"})
    assert look(pc)["sab"]["url"] == ""
    svc.db.save_settings({"sab_url": "http://sab.local:8080"})
    sab.off = True
    d = look(client)
    assert d["ok"] is False and d["down"] is True and d["sab"]["address"] == "http://sab.local:8080"


@pytest.mark.parametrize("url,out", [
    ("http://localhost:8080", "http://localhost:8080/"), ("https://nas.lan/sabnzbd/", "https://nas.lan/sabnzbd"),
    ("http://10.0.0.2:8080/sabnzbd/api?apikey=x#y", "http://10.0.0.2:8080/sabnzbd"), ("http://[::1]:8080", "http://[::1]:8080/"),
    ("ftp://nas", ""), ("javascript:alert(1)", ""), ("nas:8080", ""), ("", ""), ("http://", "")])
def test_address_to_open_in_the_browser(url, out):
    assert dl.web_url(url) == out


@pytest.mark.parametrize("kind", ["nzbget", "folder"])
def test_downloads_only_with_sabnzbd(jobs, kind):
    client, svc, sab = jobs
    _choose(client, kind)
    before = len(sab.calls)
    assert client.get("/api/downloads").json() == {"ok": True, "client": kind, "none": True}
    for what in ("pause", "resume", "cancel"):
        assert client.post(f"/api/downloads/{what}", json={"id": "SABnzbd_nzo_aaa"}).status_code == 409
    assert client.post("/api/downloads/clear").status_code == 409
    assert len(sab.calls) == before


def test_send_to_nzbget(env):
    client, svc, fake, sab_calls = env
    assert _choose(client, "NZBGet")["download_client"] == "nzbget"  # hoofdletters maken niet uit
    st = client.get("/api/status").json()
    assert st["download"] == "nzbget" and st["configured"]["download"] is True
    r = client.post("/api/send", json={"messageids": ["e1@spot.net", "w1@spot.net", "m1@spot.net"]}).json()
    assert r["sent"] == 3 and r["failed"] == 0 and not sab_calls
    assert [(a["name"], a["category"], a["nzb"]) for a in fake.added] == [
        ("Show.S01E01.2160p.WEB-DL.NLsubs.nzb", "Series", NZB), ("Whalefall.2026.2160p.WEB.NLsubs.nzb", "Movies", NZB),
        ("Een Album Artiest.nzb", "", NZB)]
    assert [x["nzo_id"] for x in r["results"]] == ["1", "2", "3"]
    assert svc.db.downloaded_ids() >= {"e1@spot.net", "w1@spot.net", "m1@spot.net"}
    # Eigen categorieën voor NZBGet, los van die van SABnzbd
    _choose(client, "nzbget", nzbget_cat_films=" Films ", nzbget_cat_other="Overig")
    client.post("/api/send", json={"messageids": ["w1@spot.net", "m1@spot.net"]})
    assert [a["category"] for a in fake.added[3:]] == ["Films", "Overig"]
    test = client.get("/api/test/nzbget").json()
    assert test == {"ok": True, "version": "21.0", "categories": ["Movies", "Series"]}
    # Sinds 10.0b3: een eigen categorie voor muziek (en elke andere categorie); spaties eromheen gaan eraf
    out = _choose(client, "nzbget", nzbget_cat_muziek="  Muziek ")
    assert out["nzbget_cat_muziek"] == "Muziek"
    client.post("/api/send", json={"messageids": ["w1@spot.net", "m1@spot.net"]})
    assert [a["category"] for a in fake.added[5:]] == ["Films", "Muziek"]
    q = client.get("/api/queue").json()
    assert q["ok"] and q["client"] == "nzbget" and q["status"] == "Idle" and q["count"] == 0
    assert svc.nzbget() is svc.nzbget() and svc.downloader() is svc.nzbget()  # één koppeling, hergebruikt


def test_nzbget_problems_reach_the_page_without_the_password(env):
    client, svc, fake, _ = env
    _choose(client, "nzbget")
    fake.password = "veranderd-in-NZBGet"
    for path in ("/api/test/nzbget", "/api/queue"):
        out = client.get(path).json()
        assert out["ok"] is False and "weigert" in out["error"] and PW not in json.dumps(out), out
    assert client.get("/api/queue").json()["down"] is False
    r = client.post("/api/send", json={"messageids": ["w1@spot.net"]}).json()
    assert r["sent"] == 0 and r["failed"] == 1 and "weigert" in r["results"][0]["error"] and PW not in json.dumps(r)
    assert "w1@spot.net" not in svc.db.downloaded_ids()  # niet verstuurd = niet als verstuurd gemarkeerd
    en = client.get("/api/test/nzbget", headers={"Accept-Language": "en"}).json()
    assert "NZBGet" in en["error"] and "weigert" not in en["error"]
    # NZBGet staat uit: de wachtrij zegt 'draait niet' (down), zoals bij SABnzbd
    svc._sab_transport = httpx.MockTransport(_refused)
    svc._nzbget = None
    out = client.get("/api/queue").json()
    assert out["ok"] is False and out["down"] is True and "NZBGet draait niet" in out["error"]


def test_send_to_a_folder(env, tmp_path):
    client, svc, fake, sab_calls = env
    base = tmp_path / "nzb-map"
    base.mkdir()
    out = _choose(client, "folder", nzb_dir=f"  {base}  ", nzb_dir_films="films", nzb_dir_series="../Series/")
    assert (out["nzb_dir"], out["nzb_dir_films"], out["nzb_dir_series"]) == (str(base), "films", "Series")
    st = client.get("/api/status").json()
    assert st["download"] == "folder" and st["configured"]["download"] is True and st["nzb_example"]
    r = client.post("/api/send", json={"messageids": ["e1@spot.net", "w1@spot.net", "m1@spot.net"]}).json()
    assert r["sent"] == 3 and not sab_calls and not fake.requests
    files = sorted(str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*") if p.is_file())
    assert files == ["Een Album Artiest.nzb", "Series/Show.S01E01.2160p.WEB-DL.NLsubs.nzb",
                     "films/Whalefall.2026.2160p.WEB.NLsubs.nzb"]
    assert all(p.read_bytes() == NZB for p in base.rglob("*.nzb"))
    assert [x["nzo_id"] for x in r["results"]][1] == "Whalefall.2026.2160p.WEB.NLsubs.nzb"
    assert svc.db.downloaded_ids() >= {"e1@spot.net", "w1@spot.net", "m1@spot.net"}
    # Nog een keer dezelfde spot: het eerste bestand blijft staan
    client.post("/api/send", json={"messageids": ["w1@spot.net"]})
    assert (base / "films" / "Whalefall.2026.2160p.WEB.NLsubs (2).nzb").is_file()
    assert client.get("/api/queue").json() == {"ok": True, "client": "folder", "none": True}
    test = client.get("/api/test/folder").json()
    assert test["ok"] is True and str(base) in test["message"]
    # Sinds 10.0b3: ook een submap voor muziek (en elke andere categorie); het blijft één naam in de map, geen pad
    out = _choose(client, "folder", nzb_dir_muziek="..\\..\\Muziek/")
    assert out["nzb_dir_muziek"] == "Muziek"
    client.post("/api/send", json={"messageids": ["m1@spot.net"]})
    assert (base / "Muziek" / "Een Album Artiest.nzb").read_bytes() == NZB
    assert not (tmp_path / "Muziek").exists() and not (tmp_path.parent / "Muziek").exists()


def test_sabnzbd_category_per_category_and_unknown_names(env):
    """Sinds 10.0b3: een eigen categorie van SABnzbd voor elke categorie van Spotvervanger. SABnzbd slaat een
    categorie die hij niet kent stil over; de testknop noemt daarom de ingevulde namen die SABnzbd niet heeft."""
    client, svc, fake, sab_calls = env
    client.post("/api/send", json={"messageids": ["m1@spot.net"]})
    assert "cat" not in sab_calls[-1].url.params  # zoals altijd: muziek volgt overig, en dat is leeg
    _choose(client, "sabnzbd", sab_cat_other="rest")
    client.post("/api/send", json={"messageids": ["m1@spot.net"]})
    assert sab_calls[-1].url.params["cat"] == "rest"
    _choose(client, "sabnzbd", sab_cat_muziek="Audio", sab_cat_boeken="Boeken", sab_cat_erotiek="default")
    client.post("/api/send", json={"messageids": ["m1@spot.net", "w1@spot.net"]})
    assert [c.url.params["cat"] for c in sab_calls[-2:]] == ["Audio", "movies"]
    # De SABnzbd van deze test noemt geen categorieën: dan valt er niets te vergelijken en meldt de test niets
    assert client.get("/api/test/sab").json() == {"ok": True, "version": "4.5.1", "categories": [], "unknown": []}

    def with_categories(req: httpx.Request):
        if req.url.params.get("mode") == "get_cats":
            return httpx.Response(200, json={"categories": ["*", "movies", "tv", "audio", "software"]})
        return httpx.Response(200, json={"version": "4.5.1"})
    svc._sab_transport = httpx.MockTransport(with_categories)
    svc._sab = None
    test = client.get("/api/test/sab").json()
    # Hoofdletters maken voor SABnzbd niet uit; 'default' leest SABnzbd als geen categorie
    assert test["ok"] and test["unknown"] == ["Boeken", "rest"], test


def test_folder_missing_gives_one_clear_message(env, tmp_path):
    client, svc, _, _ = env
    _choose(client, "folder", nzb_dir=str(tmp_path / "weg"))
    r = client.post("/api/send", json={"messageids": ["e1@spot.net", "w1@spot.net"]})
    assert r.status_code == 400 and "bestaat niet" in r.json()["detail"]
    assert not svc.db.downloaded_ids() & {"e1@spot.net", "w1@spot.net"}
    test = client.get("/api/test/folder").json()
    assert test["ok"] is False and "bestaat niet" in test["error"]
    en = client.get("/api/test/folder", headers={"Accept-Language": "en"}).json()
    assert "does not exist" in en["error"] and str(tmp_path / "weg") in en["error"]
    # Nog geen map gekozen: de welkomstmelding weet dat er iets ontbreekt
    _choose(client, "folder", nzb_dir="")
    assert client.get("/api/status").json()["configured"]["download"] is False
    r = client.post("/api/send", json={"messageids": ["e1@spot.net"]})
    assert r.status_code == 400 and "Kies eerst een map" in r.json()["detail"]


def test_what_is_still_missing_follows_the_choice(env):
    """De welkomstmelding noemt alleen wat echt ontbreekt: wie NZBGet of een map gebruikt, hoeft geen API-key
    van SABnzbd in te vullen."""
    client, svc, _, _ = env
    svc.db.save_settings({"sab_apikey": ""})
    assert client.get("/api/status").json()["configured"] == {"nntp": True, "download": False}
    _choose(client, "nzbget")
    assert client.get("/api/status").json()["configured"] == {"nntp": True, "download": True}
    _choose(client, "nzbget", nzbget_url="")
    assert client.get("/api/status").json()["configured"]["download"] is False
    _choose(client, "folder", nzb_dir="/nzb" if not runtime.windows() else "C:\\nzb")
    assert client.get("/api/status").json()["configured"]["download"] is True
    assert _choose(client, "iets-onbekends")["download_client"] == "sabnzbd"


def test_nzbget_password_masked_and_forgotten_with_the_address(env):
    client, svc, _, _ = env
    db = svc.db

    def save(**changes):
        db.save_settings({"nzbget_url": "http://nas.local:6789", "nzbget_pass": PW})
        out = client.post("/api/settings", json={**client.get("/api/settings").json(), **changes}).json()
        return out, db.settings()["nzbget_pass"]

    assert client.get("/api/settings").json()["nzbget_pass"] == MASK
    for same in ({}, {"nzbget_url": " HTTP://NAS.local:6789/ "}, {"nzbget_url": "nas.local:6789/jsonrpc"},
                 {"nzbget_user": "ander"}, {"download_client": "nzbget"}):
        out, pw = save(**same)
        assert pw == PW and "notice" not in out, same
    for other in ("http://evil.example:6789", "http://nas.local:6790", "https://nas.local:6789"):
        out, pw = save(nzbget_url=other)
        assert pw == "" and out["forgotten"] == ["nzbget_pass"] and "NZBGet" in out["notice"], other
        assert PW not in json.dumps(out)
    out, pw = save(nzbget_url="http://ander:6789", nzbget_pass="nieuw-wachtwoord")
    assert pw == "nieuw-wachtwoord" and "notice" not in out
    en = client.post("/api/settings", json={**client.get("/api/settings").json(), "nzbget_url": "http://x:1"},
                     headers={"Accept-Language": "en"}).json()
    assert "NZBGet password" in en["notice"]


def test_spaces_around_login_are_removed(env):
    """Bij plakken komt er makkelijk een spatie mee; de server weigert dan de inlog terwijl alles goed lijkt."""
    client, svc, fake, _ = env
    db, sent = svc.db, fake.nntp.commands
    form = {**client.get("/api/settings").json(), "nntp_user": "  gebruiker ", "nntp_pass": " geheim\t",
            "nntp_host": " 127.0.0.1 ", "sab_apikey": " KEY\n", "nzbget_user": " nzbget ", "nzbget_pass": f" {PW} "}
    assert client.post("/api/settings", json=form).status_code == 200
    s = db.settings()
    assert (s["nntp_user"], s["nntp_pass"], s["nntp_host"]) == ("gebruiker", "geheim", "127.0.0.1")
    assert (s["sab_apikey"], s["nzbget_user"], s["nzbget_pass"]) == ("KEY", "nzbget", PW)
    del sent[:]
    assert client.get("/api/test/nntp").json()["ok"]
    assert [c for c in sent if c.startswith("AUTHINFO")] == ["AUTHINFO USER gebruiker", "AUTHINFO PASS geheim"]
    # Een wachtwoord dat al mét spatie bewaard was (uit een oudere versie): bij de eerstvolgende keer opslaan weg,
    # ook al stuurt het formulier het gemaskeerd mee
    db.save_settings({"nntp_pass": " geheim", "nzbget_pass": " " + PW})
    svc.server_changed()
    del sent[:]
    client.get("/api/test/nntp")
    assert "AUTHINFO PASS  geheim" in sent  # zo ging het mis: de spatie ging mee naar de server
    out = client.post("/api/settings", json=client.get("/api/settings").json()).json()
    assert (db.settings()["nntp_pass"], db.settings()["nzbget_pass"]) == ("geheim", PW) and "notice" not in out
    del sent[:]
    assert client.get("/api/test/nntp").json()["ok"] and "AUTHINFO PASS geheim" in sent
    # Een spatie midden in een wachtwoord blijft
    client.post("/api/settings", json={**client.get("/api/settings").json(), "nntp_pass": " twee woorden "})
    assert db.settings()["nntp_pass"] == "twee woorden"
    # Verandert de server, dan wordt een bewaard wachtwoord nog steeds gewist; ook een dat een spatie had
    db.save_settings({"nntp_pass": "geheim "})
    out = client.post("/api/settings", json={**client.get("/api/settings").json(),
                                             "nntp_host": "news.evil.example"}).json()
    assert db.settings()["nntp_pass"] == "" and out["forgotten"] == ["nntp_pass"]


def test_tip_after_a_refused_login(env):
    client, svc, _, _ = env
    assert login_tip("481 Inloggen mislukt: Authentication failed") == LOGIN_TIP
    assert login_tip("Inloggen mislukt: nope") == LOGIN_TIP
    # Te veel verbindingen ligt niet aan de inlog, en andere fouten ook niet
    for other in ("502 Inloggen mislukt: Too many connections", "481 Inloggen mislukt: connection limit reached",
                  "Verbinding verbroken", "", None):
        assert login_tip(other) == "", other
    svc.db.save_settings({"nntp_pass": "fout"})
    svc.server_changed()
    out = client.get("/api/test/nntp").json()
    assert out["ok"] is False and "Inloggen mislukt" in out["error"] and "niet je e-mailadres" in out["error"]
    en = client.get("/api/test/nntp", headers={"Accept-Language": "en"}).json()
    assert "Login failed" in en["error"] and "not your email address" in en["error"]
    assert svc.sync() == 0
    status = client.get("/api/status").json()["sync"]
    assert "Inloggen mislukt" in status["error"] and "niet je e-mailadres" in status["message"]


# ---------- de API-key van SABnzbd niet in het logboek ----------
def test_sab_key_not_in_the_log(caplog):
    """httpx schreef elk verzoek met het hele adres (met apikey=...) in het logboek, om de tien seconden."""
    key = "geheimeAPIkey1234567890"
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"version": "4.5.1"}))
    assert logging.getLogger("httpx").level == logging.WARNING == logging.getLogger("httpcore").level
    caplog.set_level(logging.INFO)  # zoals de app zelf logt (logging.basicConfig INFO)
    Sab("http://sab.local:8080", key, transport=transport).version()
    assert key not in caplog.text and "HTTP Request" not in caplog.text
    # Ter controle dat deze test iets meet: zonder de instelling staat de key er wél in
    try:
        logging.getLogger("httpx").setLevel(logging.INFO)
        Sab("http://sab.local:8080", key, transport=transport).version()
    finally:
        logging.getLogger("httpx").setLevel(logging.WARNING)
    assert key in caplog.text


# ---------- het zwarte venster ----------
def test_window_says_what_to_do(dutch):
    text = main.running_text("9.5", "http://127.0.0.1:8765")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    assert lines[0] == "Spotvervanger 9.5 draait."
    assert any(line.endswith("http://127.0.0.1:8765") and "browser" in line for line in lines)
    assert any("Laat dit venster open" in line for line in lines) and any("Ctrl+C" in line for line in lines)
    assert max(len(line) for line in text.splitlines()) < 100  # past in een gewoon opdrachtvenster


# ---------- Docker: bestanden in /data van een andere gebruiker ----------
needs_uid = pytest.mark.skipif(not hasattr(os, "getuid"), reason="alleen waar gebruikersnummers bestaan (Docker)")


@needs_uid
def test_docker_finds_files_of_another_user(tmp_path, monkeypatch, dutch):
    monkeypatch.setenv(runtime.ENV, "docker")
    data = tmp_path / "data"
    (data / "nzb-cache").mkdir(parents=True)
    (data / "https").mkdir()
    for name in ("spots.db", "spots.db-wal", "auth.db", "descriptions.db", "nzb-cache/x.nzb", "https/key.pem"):
        (data / name).write_bytes(b"x")
    assert main.foreign_files(data) is None and main.data_problem(data) is None
    real = os.access
    blocked: set[Path] = set()
    monkeypatch.setattr(main.os, "access", lambda p, mode, **kw: Path(p) not in blocked and real(p, mode, **kw))
    for name in ("spots.db", "spots.db-wal", "auth.db", "descriptions.db", "nzb-cache"):
        blocked.clear()
        blocked.add(data / name)
        msg = main.data_problem(data)
        st = (data / name).stat()
        assert f" {name} (van gebruiker {st.st_uid}:{st.st_gid})" in msg, msg
        assert f"sudo chown -R {os.getuid()}:{os.getgid()} " in msg and "user:" in msg
    # Alleen de eigen bestanden van de app tellen: wat een NAS er zelf bij zet (lost+found, @eaDir) niet
    blocked.clear()
    for name in ("lost+found", "@eaDir", ".zfs"):
        (data / name).mkdir()
        (data / name / "iets").write_bytes(b"x")
        blocked.update({data / name, data / name / "iets"})
    (data / "notities.txt").write_bytes(b"x")
    # ...en een eigen certificaat in data/https dat alleen te lezen is, ook niet
    blocked.update({data / "notities.txt", data / "https", data / "https" / "key.pem"})
    assert main.data_problem(data) is None


@needs_uid
def test_docker_says_which_user_it_runs_as(dutch):
    """Sinds 10.1: altijd één regel met de gebruiker, en een uitleg als PUID, PGID of een verkeerd geplaatste user:
    iets anders vraagt. De container kan dat zelf niet doen: hij start nooit als root."""
    uid, gid = os.getuid(), os.getgid()
    here = f"De container draait als gebruiker {uid}:{gid}."
    assert main.user_lines({}) == [here]
    # Zelfde nummer, een naam (zet een computer zelf), root of onzin: niets te melden
    for env in ({"PUID": str(uid), "PGID": str(gid)}, {"USER": "richard", "GID": "users"}, {"PUID": "0", "PGID": "0"},
                {"user": "1026:users", "PUID": ""}, {"UID": f" {uid} "}):
        assert main.user_lines(env) == [here], env
    a, b = uid + 26, gid + 27
    for env, want, names in (({"PUID": str(a), "PGID": str(b)}, f"{a}:{b}", "PGID, PUID"), ({"PUID": str(a)}, f"{a}:{gid}", "PUID"),
                             ({"user": f"{a}:{b}"}, f"{a}:{b}", "user"), ({"GID": str(b)}, f"{uid}:{b}", "GID"),
                             ({"TZ": "Europe/Amsterdam", "USER": str(a)}, f"{a}:{gid}", "USER")):
        first, text = main.user_lines(env)
        assert first == here and text.startswith(f"Let op: {names} als omgevingsvariabele"), text
        assert f'user: "{want}"' in text and f"--user {want} " in text and "environment:" in text, text


@needs_uid
def test_docker_start_puts_the_user_in_the_log(tmp_path, monkeypatch, capsys, dutch):
    # (dutch zet na afloop de taal terug: main() kiest die van de computer, en dat gold anders ook voor de tests erna)
    monkeypatch.setenv(runtime.ENV, "docker")
    monkeypatch.setenv("PUID", str(os.getuid() + 5))
    monkeypatch.setattr(main, "data_problem", lambda data: "kan niet schrijven")
    monkeypatch.setenv("SPOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(main.sys, "argv", ["spotapp"])
    with pytest.raises(SystemExit) as stop:
        main.main()
    out, err = capsys.readouterr()
    assert stop.value.code == 1 and "kan niet schrijven" in err
    assert f"{os.getuid()}:{os.getgid()}" in out and "PUID" in out   # ook als starten mislukt: daar zoek je het


@needs_uid
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root mag overal bij")
def test_docker_finds_a_file_it_really_cannot_open(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    db = data / "spots.db"
    db.write_bytes(b"x")
    db.chmod(0o000)
    try:
        assert "spots.db" in main.foreign_files(data)
    finally:
        db.chmod(0o600)
    assert main.foreign_files(data) is None


# ---------- tegen een echte NZBGet (als die op deze computer staat) ----------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def real_nzbget(tmp_path):
    exe = shutil.which("nzbget")
    if not exe:
        pytest.skip("nzbget staat niet op deze computer")
    port, main_dir = _free_port(), tmp_path / "nzbget"
    main_dir.mkdir()
    # Zonder instellingenbestand (-n) moeten alle mappen genoemd zijn: anders loopt NZBGet 21 vast bij append
    options = {"MainDir": main_dir, **{k: main_dir / k[:-3].lower() for k in ("DestDir", "InterDir", "NzbDir", "QueueDir",
                                                                            "TempDir", "ScriptDir")},
               "ControlIP": "127.0.0.1", "ControlPort": port, "ControlUsername": "nzbget",
               "ControlPassword": PW, "AddUsername": "alleenadd", "AddPassword": "add-" + PW,
               "LogFile": main_dir / "nzbget.log", "LockFile": main_dir / "nzbget.lock", "OutputMode": "loggable",
               "Category1.Name": "Movies", "Category2.Name": "Series"}
    cmd = [exe, "-n", "-s"] + [x for k, v in options.items() for x in ("-o", f"{k}={v}")]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=main_dir)
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 15
        while True:
            try:
                NzbGet(url, "nzbget", PW).version()
                break
            except NzbGetError:
                if proc.poll() is not None or time.time() > deadline:
                    pytest.skip("nzbget start hier niet")
                time.sleep(0.2)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _full_nzb(n: int) -> bytes:
    """Een NZB met een bestand erin; elke keer anders, want NZBGet zet twee dezelfde als dubbel opzij."""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
<file poster="a@example.org" date="1700000000" subject="proef{n}.bin (1/1)">
<groups><group>alt.binaries.test</group></groups>
<segments><segment bytes="100" number="1">proef-{n}@example.org</segment></segments>
</file>
</nzb>
'''.encode()


def test_real_nzbget(real_nzbget):
    n = NzbGet(real_nzbget, "nzbget", PW)
    assert n.version()[0].isdigit() and n.categories() == ["Movies", "Series"]
    assert n.queue()["count"] == 0
    first = n.add_nzb(_full_nzb(1), "Café Müller – één: twee/drie", "Movies")
    second = n.add_nzb(_full_nzb(2), "Tweede.Film.2026", "")
    assert int(second) > int(first) > 0
    deadline = time.time() + 10
    while n.queue()["count"] < 2 and time.time() < deadline:
        time.sleep(0.2)
    q = n.queue()
    # De titel komt heel aan (accenten en streepje), en de wachtrij heeft de vorm die de pagina kent
    assert [x["name"] for x in q["slots"]] == ["Café Müller – één twee drie", "Tweede.Film.2026"], q
    assert q["count"] == 2 and all(set(x) == {"name", "percentage", "timeleft", "status", "size"} for x in q["slots"])
    with pytest.raises(NzbGetError, match="weigert de gebruikersnaam of het wachtwoord") as e:
        NzbGet(real_nzbget, "nzbget", "fout-wachtwoord").version()
    assert "fout-wachtwoord" not in str(e.value)
    for _ in range(3):  # na een geweigerde inlog werkt de volgende aanroep gewoon
        assert n.version()
    limited = NzbGet(real_nzbget, "alleenadd", "add-" + PW)
    assert limited.version() and limited.categories() == [] and int(limited.add_nzb(_full_nzb(3), "Derde")) > 0
    with pytest.raises(NzbGetError, match="staat dit niet toe"):
        limited.queue()
