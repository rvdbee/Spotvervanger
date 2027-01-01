"""De ingebouwde SABnzbd (sinds 10.0, alleen Windows; spotapp/sabembed.py), hier met een nagemaakte SABnzbd
(tests/fake_sab.py) en een nagemaakte download, op welke computer de tests ook draaien. De echte SABnzbd.exe wordt
opgehaald en gestart in de test op Windows bij GitHub (tests/sab_embedded.py)."""
import hashlib
import io
import json
import os
import random
import socket
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp import downloader as dl
from spotapp import sabembed, update
from spotapp.app import create_app
from spotapp.db import DB, DEFAULT_SETTINGS
from spotapp.sab import SabError
from spotapp.sabembed import EmbedError, SabEmbed
from spotapp.service import SpotService
from spotapp.transfer import DEVICE_SETTINGS

import fake_sab

FAKE = Path(__file__).resolve().parent / "fake_sab.py"
os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")


def fake_zip(extra: dict | None = None, top: str = "SABnzbd") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{top}/", "")
        z.writestr(f"{top}/SABnzbd.exe", b"MZ nagemaakt")
        z.writestr(f"{top}/SABnzbd-console.exe", b"MZ nagemaakt")
        z.writestr(f"{top}/interfaces/Glitter/templates/main.tmpl", "x" * 1000)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def pin(data: bytes, version: str = "5.2.0") -> dict:
    return {"version": version, "file": f"SABnzbd-{version}-win64-bin.zip", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def free_base(count: int = 5) -> int:
    """Een rij poorten die nu vrij is (de tests gebruiken nooit de echte 8790)."""
    for _ in range(200):
        base = random.randint(20000, 45000)
        if all(sabembed.port_free(p) for p in range(base, base + count)):
            return base
    raise RuntimeError("geen vrije poorten gevonden")


def wait(emb: SabEmbed, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while emb.phase and time.monotonic() < deadline:
        time.sleep(0.05)
    if emb.phase:  # laten zien waar het op wacht: wat de app meldt en wat de nagemaakte SABnzbd zelf opschreef
        log = emb.root / "logs" / "sabnzbd.log"
        seen = log.read_text(encoding="utf-8") if log.is_file() else "(geen logboek: niet gestart)"
        pytest.fail(f"na {seconds:.0f} s nog bezig met {emb.phase!r}; melding: {emb.error!r}; poort {emb.port()} "
                    f"vrij: {sabembed.port_free(emb.port())}; logboek van de nagemaakte SABnzbd:\n{seen}")


def wait_for(check, seconds: float = 20) -> None:
    """Wachten tot check() klopt. SABnzbd schrijft sabnzbd.ini eerst leeg en dan vol: wie net dan leest, mist een
    sectie (LookupError) en kijkt nog eens. Blijft het zo, dan laat de laatste keer zien wat er mis is."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except LookupError:
            pass
        time.sleep(0.05)
    assert check()


def calls(emb: SabEmbed) -> list:
    return json.loads((emb.root / "admin" / "calls.json").read_text(encoding="utf-8"))


class Stranger:
    """Een ander programma dat op de poort van de ingebouwde SABnzbd is gaan luisteren en doet alsof het SABnzbd
    is: het antwoordt op alles zoals SABnzbd, en onthoudt wat het kreeg."""

    def __init__(self, port: int):
        got = self.got = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                got.append((self.command, self.path, self.rfile.read(length) if length else b""))
                data = json.dumps({"status": True, "version": "5.2.0", "categories": ["*"], "queue": {"slots": []},
                                   "config": {"servers": [], "misc": {}}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

        self.server = fake_sab.Server(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Rig:
    """Wat de tests in plaats van GitHub en SABnzbd.exe gebruiken."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.zips = {"5.2.0": fake_zip()}
        self.fetched: list[str] = []
        self.procs: list[subprocess.Popen] = []
        self.started: list[tuple[subprocess.Popen, Path, int]] = []  # (proces, 'SABnzbd.exe', poort bij het starten)
        self.broken: set[str] = set()   # versies die niet starten

    def fetch(self, url, dest, size, sha256, progress):
        self.fetched.append(url)
        version = url.split("/")[-2]
        data = self.zips[version]
        assert url == f"https://github.com/sabnzbd/sabnzbd/releases/download/{version}/SABnzbd-{version}-win64-bin.zip"
        assert (size, sha256) == (len(data), hashlib.sha256(data).hexdigest())
        dest.write_bytes(data)
        progress(size, size)

    def launch(self, exe: Path, ini: Path):
        assert exe.name == "SABnzbd.exe" and exe.is_file() and ini.name == "sabnzbd.ini"
        if exe.parent.name in self.broken:
            p = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(1)"])
        else:
            p = subprocess.Popen([sys.executable, str(FAKE), "-d", "-f", str(ini), "-b", "0"])
            self.started.append((p, exe, int(sabembed.read_ini(ini)["misc"]["port"])))
        self.procs.append(p)
        return p

    def owner(self, port: int) -> str:
        """Wat sabembed.listener_exe onder Windows uitzoekt: welk programma op deze poort luistert. Voor de
        nagemaakte SABnzbd is dat het 'SABnzbd.exe' waarvoor hij gestart is; voor al het andere niets. Onder
        Windows komt het proces dat luistert uit de echte tabel van Windows (sabembed._listeners), elders uit wat
        deze tests zelf gestart hebben."""
        alive = [(p, exe, at) for p, exe, at in self.started if p.poll() is None]
        if sys.platform == "win32":
            pids = sabembed._listeners(port)
            return next((str(exe) for p, exe, _ in alive if p.pid in pids), "")
        return next((str(exe) for _, exe, at in alive if at == port), "")

    def make(self, db: DB, data: Path | None = None) -> SabEmbed:
        emb = SabEmbed(db, data or self.tmp / "data", fetch=self.fetch, launch=self.launch,
                       downloads=lambda: self.tmp / "Downloads", owner=self.owner)
        emb.pinned = pin(self.zips["5.2.0"])
        return emb

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "embed_supported", lambda: True)   # doen alsof dit Windows is
    monkeypatch.setattr(sabembed, "FIRST_PORT", free_base())
    monkeypatch.setattr(sabembed, "PORTS", 5)
    monkeypatch.setattr(sabembed, "START_WAIT", 20)
    r = Rig(tmp_path)
    yield r
    r.close()


@pytest.fixture
def db(tmp_path):
    d = DB(tmp_path / "spots.db")
    d.save_settings({"nntp_host": "News.Example.nl", "nntp_user": "ikke", "nntp_pass": "geheim#1 é"})
    return d


@pytest.fixture
def emb(rig, db):
    e = rig.make(db)
    e.install("nl")
    wait(e)
    assert e.error == "", e.error
    return e


# ---------- het ini-bestand ----------
def test_new_ini_is_local_only_and_quiet(tmp_path):
    path = tmp_path / "sabnzbd.ini"
    path.write_text(sabembed.new_ini(8790, "nl", Path("C:\\Users\\Jan, Piet\\Downloads\\Spotvervanger")), encoding="utf-8")
    misc = sabembed.read_ini(path)["misc"]
    # De downloadmappen staan er meteen in, als één waarde (ook met een komma in het pad)
    assert misc["complete_dir"] == str(Path("C:\\Users\\Jan, Piet\\Downloads\\Spotvervanger") / "complete")
    assert misc["download_dir"] == str(Path("C:\\Users\\Jan, Piet\\Downloads\\Spotvervanger") / "incomplete")
    assert misc["host"] == "127.0.0.1" and misc["port"] == "8790" and misc["fixed_ports"] == "1"
    # Geen browser, geen pictogram, en SABnzbd kijkt niet zelf naar nieuwe versies (de app verzamelt niets)
    assert misc["auto_browser"] == "0" and misc["tray_icon"] == "0" and misc["check_new_rel"] == "0"
    assert len(misc["api_key"]) == 32 and len(misc["nzb_key"]) == 32 and misc["api_key"] != misc["nzb_key"]
    assert misc["language"] == "nl"
    other = sabembed.new_ini(8790, "fr", tmp_path)   # een taal die SABnzbd van ons niet krijgt: Engels
    assert "language = en" in other and f"api_key = {misc['api_key']}" not in other  # elke keer een nieuwe key


def test_read_ini_sections_quotes_and_missing_file(tmp_path):
    path = tmp_path / "sabnzbd.ini"
    path.write_text('__version__ = 19\n# opmerking\n[misc]\nport = 8791\napi_key = "abc,def"\ncomplete_dir = '
                    "C:\\Users\\Jan = Piet\\Downloads\n[servers]\n[[spotvervanger]]\nhost = news.example.nl\nport = 563\n"
                    "password = 'a\"b'\n[[tweede]]\nhost = x\n[categories]\n[[tv]]\n[[[diep]]]\nport = 1\n",
                    encoding="utf-8")
    ini = sabembed.read_ini(path)
    assert ini["misc"] == {"port": "8791", "api_key": "abc,def", "complete_dir": "C:\\Users\\Jan = Piet\\Downloads"}
    assert ini["servers"]["spotvervanger"] == {"host": "news.example.nl", "port": "563", "password": 'a"b'}
    assert ini["servers"]["tweede"] == {"host": "x"} and ini["categories"] == {"tv": {}}
    assert sabembed.read_ini(tmp_path / "bestaat-niet.ini") == {}


def test_set_port_only_touches_misc(tmp_path):
    path = tmp_path / "sabnzbd.ini"
    path.write_text("[misc]\nhost = 127.0.0.1\nport = 8790\nhttps_port = \"\"\n[servers]\n[[a]]\nport = 563\n",
                    encoding="utf-8")
    sabembed.set_port(path, 8793)
    ini = sabembed.read_ini(path)
    assert ini["misc"]["port"] == "8793" and ini["misc"]["https_port"] == "" and ini["servers"]["a"]["port"] == "563"
    path.write_text("[misc]\nhost = 127.0.0.1\n[servers]\n[[a]]\nport = 563\n", encoding="utf-8")  # geen poort
    sabembed.set_port(path, 8794)
    ini = sabembed.read_ini(path)
    assert ini["misc"]["port"] == "8794" and ini["servers"]["a"]["port"] == "563"


def test_password_as_sabnzbd_stores_it():
    assert sabembed.decode_password("gewoon") == "gewoon" and sabembed.decode_password("") == ""
    assert sabembed.decode_password("!!!encoded!!!6123622063") == "a#b c"
    assert sabembed.decode_password("!!!encoded!!!zz") == ""


def test_server_from_settings():
    s = dict(DEFAULT_SETTINGS, nntp_host=" news.example.nl ", nntp_user="ikke", nntp_pass="pw", nntp_port=563)
    want = sabembed.server_of(s)
    assert want == {"host": "news.example.nl", "port": 563, "ssl": 1, "username": "ikke", "password": "pw"}
    assert sabembed.server_of(dict(s, nntp_user="")) is None and sabembed.server_of(dict(s, nntp_host="")) is None
    assert sabembed.server_of(dict(s, nntp_ssl=False, nntp_port=0))["port"] == 119
    have = {"host": "NEWS.example.nl", "port": "563", "ssl": "1", "username": "ikke", "password": "pw", "connections": "30"}
    assert sabembed.same_server(have, want)
    for change in ({"host": "x"}, {"port": "119"}, {"ssl": "0"}, {"username": "jij"}, {"password": "anders"}, {"port": "x"}):
        assert not sabembed.same_server({**have, **change}, want)
    assert not sabembed.same_server(None, want)


# ---------- ophalen: alleen het vastgelegde bestand ----------
def test_pinned_download_is_the_official_package():
    p = sabembed.PINNED
    assert p["file"] == f"SABnzbd-{p['version']}-win64-bin.zip" and len(p["sha256"]) == 64 and p["size"] > 10 << 20
    assert sabembed.SOURCE == "https://github.com/sabnzbd/sabnzbd/releases/download/"


def test_download_checks_address_size_and_hash(tmp_path, monkeypatch):
    data = b"zip" * 1000
    url = sabembed.SOURCE + "5.2.0/SABnzbd-5.2.0-win64-bin.zip"
    served = {"data": data, "status": 200}
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(served["status"], content=served["data"]))))
    dest = tmp_path / "x.zip"
    seen = []
    sabembed.download(url, dest, len(data), hashlib.sha256(data).hexdigest(), lambda done, total: seen.append((done, total)))
    assert dest.read_bytes() == data and seen[-1] == (len(data), len(data))
    with pytest.raises(EmbedError, match="niet vertrouwd"):
        sabembed.download("https://example.com/SABnzbd.zip", dest, len(data), hashlib.sha256(data).hexdigest())
    with pytest.raises(EmbedError, match="niet vertrouwd"):  # ook niet een andere repository op GitHub
        sabembed.download("https://github.com/iemand/sabnzbd/releases/download/5.2.0/x.zip", dest, 1, "0" * 64)
    with pytest.raises(EmbedError, match="SHA-256"):
        sabembed.download(url, dest, len(data), "0" * 64)
    with pytest.raises(EmbedError, match="groter dan verwacht"):
        sabembed.download(url, dest, len(data) - 1, hashlib.sha256(data).hexdigest())
    with pytest.raises(EmbedError, match="onvolledig"):
        sabembed.download(url, dest, len(data) + 1, hashlib.sha256(data).hexdigest())
    served["status"] = 404
    with pytest.raises(EmbedError, match="HTTP 404"):
        sabembed.download(url, dest, len(data), hashlib.sha256(data).hexdigest())


def test_wrong_download_installs_nothing(rig, db):
    emb = rig.make(db)

    def tampered(url, dest, size, sha256, progress):
        raise EmbedError("Controlegetal (SHA-256) klopt niet, de download wordt niet gebruikt")
    emb._fetch = tampered
    emb.install("nl")
    wait(emb)
    assert "SHA-256" in emb.error and emb.installed() == "" and rig.procs == []
    assert not (emb.root / "program").exists() and not (emb.root / ".download").exists()
    assert db.settings()["sab_embedded"] is False  # niets gekozen zolang er niets staat


def test_extract_takes_the_program_folder_and_nothing_outside(tmp_path):
    z = tmp_path / "ok.zip"
    z.write_bytes(fake_zip({"LEESMIJ.txt": "buiten de map", "Anders/x.txt": "andere map"}, top="SABnzbd-5.2.0"))
    target = tmp_path / "uit"
    sabembed.extract(z, target)
    assert (target / "SABnzbd.exe").read_bytes() == b"MZ nagemaakt"
    assert (target / "interfaces" / "Glitter" / "templates" / "main.tmpl").is_file()
    assert sorted(p.name for p in target.iterdir()) == ["SABnzbd-console.exe", "SABnzbd.exe", "interfaces"]
    for bad in ("SABnzbd/../buiten.txt", "SABnzbd/C:/x.txt", "SABnzbd/a\\..\\..\\x.txt"):
        z.write_bytes(fake_zip({bad: "x"}))
        with pytest.raises(EmbedError, match="Ongeldig pad"):
            sabembed.extract(z, tmp_path / ("uit-" + str(abs(hash(bad)))))
    assert not (tmp_path / "buiten.txt").exists()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zz:
        zz.writestr("SABnzbd/README.txt", "geen programma")
    z.write_bytes(buf.getvalue())
    with pytest.raises(EmbedError, match="geen SABnzbd.exe"):
        sabembed.extract(z, tmp_path / "leeg")
    z.write_bytes(b"geen zip")
    with pytest.raises(EmbedError, match="uitgepakt"):
        sabembed.extract(z, tmp_path / "kapot")


# ---------- ophalen, instellen, starten ----------
def test_install_sets_everything_up(rig, db, emb, tmp_path):
    st = emb.status(True, True)
    assert st["available"] and st["enabled"] and st["installed"] == "5.2.0" and st["running"] and not st["update"]
    assert st["phase"] == "" and st["error"] == "" and st["server"] and st["keep"] is False
    assert st["url"] == f"http://127.0.0.1:{sabembed.FIRST_PORT}" and emb.status(True, False)["url"] == ""
    assert rig.fetched == [sabembed.SOURCE + "5.2.0/SABnzbd-5.2.0-win64-bin.zip"]
    assert (emb.root / "program" / "5.2.0" / "SABnzbd.exe").is_file() and not (emb.root / ".download").exists()
    ini = sabembed.read_ini(emb.ini)
    assert ini["misc"]["host"] == "127.0.0.1" and ini["misc"]["check_new_rel"] == "0"
    server = ini["servers"]["spotvervanger"]
    assert (server["host"], server["port"], server["ssl"], server["username"]) == ("news.example.nl", "563", "1", "ikke")
    assert sabembed.decode_password(server["password"]) == "geheim#1 é" and server["connections"] == "12"
    base = tmp_path / "Downloads" / "Spotvervanger"
    assert Path(ini["misc"]["complete_dir"]) == base / "complete" and Path(ini["misc"]["download_dir"]) == base / "incomplete"
    assert st["folder"] == str(base / "complete")
    s = db.settings()
    assert s["download_client"] == "sabnzbd" and s["sab_embedded"] is True
    # Je eigen instellingen voor een losse SABnzbd blijven zoals ze waren (voor als je terug wilt)
    assert s["sab_url"] == DEFAULT_SETTINGS["sab_url"] and s["sab_apikey"] == ""
    # De API-key en het wachtwoord gingen als formulier, nooit in het adres: de app stuurt alleen POST
    assert all(c["mode"] in ("get_cats", "set_config") for c in calls(emb))


def test_usenet_account_is_only_sent_when_it_changes(emb, db):
    def pushes():
        return [c for c in calls(emb) if c.get("section") == "servers"]
    assert len(pushes()) == 1 and pushes()[0]["connections"] == "12"
    emb.configure()
    emb.configure()
    assert len(pushes()) == 1  # staat er al zo: SABnzbd hoeft niet opnieuw te verbinden
    assert not [c for c in calls(emb) if c.get("section") == "misc"]  # de mappen stonden al in sabnzbd.ini
    db.save_settings({"nntp_pass": "nieuw wachtwoord"})
    emb.configure()
    assert len(pushes()) == 2 and "connections" not in pushes()[1]  # wat je zelf in SABnzbd instelde, blijft
    server = sabembed.read_ini(emb.ini)["servers"]["spotvervanger"]
    assert sabembed.decode_password(server["password"]) == "nieuw wachtwoord" and server["connections"] == "12"


# ---------- categorieën (sinds 10.0b3) ----------
@pytest.mark.parametrize("name,ok", [
    ("boeken", True), ("Films 4K", True), ("E-books", True), ("Muziek & Audio", True), ("é-boeken", True),
    ("", False), ("*", False), ("Default", False), ("none", False), ("..", False), ("a/b", False),
    ("C:\\Boeken", False), ("con", False), ("boeken.", False), (" boeken", False), ("[boeken]", False),
    ("a,b", False), ("a=b", False), ("a#b", False), ("jan's", False), ("x" * 41, False),
])
def test_only_a_plain_name_becomes_a_category(name, ok):
    """De app maakt in de ingebouwde SABnzbd alleen een categorie aan met een gewone naam: die wordt ook de naam van
    de map. Geen pad, niets wat in sabnzbd.ini iets betekent, en niet wat SABnzbd leest als 'geen categorie'."""
    assert sabembed.creatable(name) is ok


def test_filled_in_category_is_created_with_its_own_folder(emb, db, monkeypatch):
    """Een categorie die je bij Instellingen invult en die de ingebouwde SABnzbd nog niet kent, maakt de app aan, met
    een eigen map. SABnzbd slaat een categorie die hij niet kent stil over: zonder dit deed het veld niets."""
    def made():
        return [c for c in calls(emb) if c.get("section") == "categories"]

    def cats():
        return sabembed.read_ini(emb.ini)["categories"]
    assert not made() and list(cats()) == ["*", "movies", "tv", "audio", "software"]  # de voorbeelden van SABnzbd zelf
    asked = len(calls(emb))
    emb.configure()
    assert len(calls(emb)) == asked  # films en series staan er al: SABnzbd hoort niets
    db.save_settings({"sab_cat_boeken": "Boeken", "sab_cat_muziek": "AUDIO", "sab_cat_spellen": "a/b",
                      "sab_cat_erotiek": "boeken", "sab_cat_other": "Default"})
    emb.configure()
    # Eén nieuwe, ook al staat hij twee keer ingevuld: de naam in kleine letters, de map zoals jij hem schreef
    assert [(c["keyword"], c["dir"], c["order"]) for c in made()] == [("boeken", "Boeken", "5")]
    assert cats()["boeken"]["dir"] == "Boeken" and list(cats())[-1] == "boeken"
    # Wat er al was, blijft zoals het was (hoofdletters maken niet uit): audio heeft nog steeds geen eigen map
    assert cats()["audio"]["dir"] == "" and cats()["movies"]["dir"] == ""
    # Geen pad, en niet wat SABnzbd leest als 'geen categorie': dat maakt de app niet aan
    assert "a/b" not in cats() and "default" not in cats()
    asked = len(calls(emb))
    emb.configure()
    assert len(calls(emb)) == asked  # staat er nu: niets meer te vragen
    # Wat je daarna zelf in SABnzbd aan de categorie verandert, laat de app met rust
    emb._call({"mode": "set_config", "section": "categories", "keyword": "boeken", "dir": "D:\\Lezen"})
    emb.configure()
    assert cats()["boeken"]["dir"] == "D:\\Lezen" and len(made()) == 2
    # Staat een categorie niet in sabnzbd.ini, dan zegt SABnzbd zelf of hij er is, vóór de app iets aanmaakt
    real = sabembed.read_ini
    monkeypatch.setattr(sabembed, "read_ini", lambda path: {k: v for k, v in real(path).items() if k != "categories"})
    emb.configure()
    assert calls(emb)[-1]["mode"] == "get_cats" and len(made()) == 2
    monkeypatch.setattr(sabembed, "read_ini", real)
    assert cats()["boeken"]["dir"] == "D:\\Lezen" and cats()["movies"]["dir"] == ""


def test_spot_arrives_in_the_category_you_filled_in(emb, db, tmp_path):
    """Vóór het versturen zorgt de app dat de categorie er is (ook als Opslaan dat op de achtergrond nog niet deed):
    de download komt dan onder die categorie binnen, en niet zonder categorie."""
    svc = SpotService(db, tmp_path / "cache")
    svc.embedded = emb
    db.save_settings({"sab_cat_boeken": "Boeken"})
    emb.ensure()
    category = dl.category_for(db.settings(), "boeken")
    svc.sab().add_nzb(b"<nzb/>", "Een boek", category)
    svc.sab().add_nzb(b"<nzb/>", "Een film", dl.category_for(db.settings(), "films"))
    svc.sab().add_nzb(b"<nzb/>", "Iets anders", "bestaat-niet")
    slots = emb._call({"mode": "queue"})["queue"]["slots"]
    assert [(x["filename"], x["cat"]) for x in slots] == [("Een boek", "boeken"), ("Een film", "movies"),
                                                           ("Iets anders", "*")]


def test_changed_categories_follow_after_saving(rig, tmp_path):
    """Opslaan bij Instellingen geeft een nieuwe categorie door (op de achtergrond), en de testknop maakt wat nog
    ontbreekt meteen aan en noemt alleen wat de ingebouwde SABnzbd echt niet kent."""
    app, emb = _app(tmp_path, rig)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    pc.post("/api/settings", json={"nntp_host": "news.example.nl", "nntp_user": "ikke", "nntp_pass": "pw"})
    assert pc.post("/api/sabnzbd/install").status_code == 200
    wait(emb)
    assert pc.get("/api/test/sab").json()["unknown"] == []
    pc.post("/api/settings", json={"sab_cat_muziek": "Muziek"})
    wait_for(lambda: "muziek" in sabembed.read_ini(emb.ini)["categories"])
    pc.post("/api/settings", json={"sab_cat_boeken": "Strips", "sab_cat_spellen": "spel/len"})
    t = pc.get("/api/test/sab").json()
    assert t["ok"] and t["categories"][-2:] == ["muziek", "strips"] and t["unknown"] == ["spel/len"], t
    wait_for(lambda: sabembed.read_ini(emb.ini)["categories"]["strips"]["dir"] == "Strips")
    # Een andere instelling opslaan vraagt SABnzbd niets over categorieën
    wait_for(lambda: not any(th.name == "sabnzbd-instellingen" for th in threading.enumerate()))
    asked = len(calls(emb))
    pc.post("/api/settings", json={"hide_erotiek": False})
    time.sleep(0.3)
    assert len(calls(emb)) == asked


def test_no_account_yet_installs_and_follows_later(rig, tmp_path):
    db = DB(tmp_path / "leeg.db")
    emb = rig.make(db)
    emb.install("en")
    wait(emb)
    assert emb.error == "" and emb.running() and emb.status(True, True)["server"] is False
    assert "servers" not in sabembed.read_ini(emb.ini) or sabembed.read_ini(emb.ini)["servers"] == {}
    assert sabembed.read_ini(emb.ini)["misc"]["language"] == "en"
    old = db.settings()
    db.save_settings({"nntp_host": "news.example.nl", "nntp_user": "ikke", "nntp_pass": "pw"})
    emb.settings_changed(old, db.settings())
    wait_for(lambda: "spotvervanger" in (sabembed.read_ini(emb.ini).get("servers") or {}))


def test_spots_go_to_the_embedded_sabnzbd(emb, db, tmp_path):
    svc = SpotService(db, tmp_path / "cache")
    svc.embedded = emb
    sab = svc.sab()
    assert sab.url == f"http://127.0.0.1:{sabembed.FIRST_PORT}/api" and sab.version() == "5.2.0"
    assert sab.add_nzb(b"<nzb/>", "Een film") == "SABnzbd_nzo_1"
    assert [x["name"] for x in svc.downloader().queue()["slots"]] == ["Een film"]
    assert svc.sab() is sab  # dezelfde verbinding zolang adres en key gelijk blijven
    assert dl.configured(db.settings())
    # Zelf gestopt: bij het versturen van een spot start hij vanzelf weer
    assert emb.stop() and not emb.running() and emb.waiting_text() == sabembed.STOPPED
    svc.send([])
    assert emb.running()


def test_running_instance_is_adopted_not_started_twice(rig, emb, db):
    def never(exe, ini):
        raise AssertionError("er draait er al een")
    again = SabEmbed(db, emb.root.parent, launch=never, downloads=emb._downloads, owner=emb._owner)
    again.pinned = emb.pinned
    assert again.running()
    again.start()
    again.ensure()
    assert len(rig.procs) == 1


def test_ini_that_is_being_written_does_not_start_a_second_one(rig, emb, db, monkeypatch):
    """SABnzbd schrijft sabnzbd.ini eerst leeg en dan vol. Las de app het net dan, dan zag hij geen poort, dacht dat
    SABnzbd uit stond, zette een andere poort in het bestand en startte er een tweede naast (zo sinds 10.0, zeldzaam).
    Sinds 10.1.1 kijkt de app bij een leeg bestand kort opnieuw."""
    monkeypatch.setattr(sabembed, "INI_TRIES", 400)   # ruim: op een drukke testcomputer komt de inhoud soms laat terug
    port, text = emb.port(), emb.ini.read_bytes()

    def never(exe, ini):
        raise AssertionError("er draait er al een")

    def rewrite(empty: float = 0.15):
        emb.ini.write_bytes(b"")
        threading.Timer(empty, lambda: emb.ini.write_bytes(text)).start()
    again = SabEmbed(db, emb.root.parent, launch=never, downloads=emb._downloads, owner=emb._owner)
    again.pinned, emb._launch = emb.pinned, never
    for e in (again, emb):        # na een herstart van de app (nog niets gelezen), en in een app die al draaide
        rewrite()
        e.start()
        assert e.running() and e.port() == port and len(rig.procs) == 1
        rewrite()
        assert e.link()[0] == f"http://127.0.0.1:{port}"
        rewrite()
        e.ensure()
        wait_for(lambda: emb.ini.read_bytes() == text)
        assert int(sabembed.read_ini(emb.ini)["misc"]["port"]) == port and len(rig.procs) == 1


def test_empty_ini_is_looked_at_again_only_briefly(rig, db, tmp_path, monkeypatch):
    """Is het bestand echt leeg, dan kijkt de app een paar keer en onthoudt dat daarna (de app leest het bij elke
    stand van zaken, dus het mag niet elke keer wachten); staat er weer iets in, dan ziet de app dat meteen. Is er
    geen bestand, dan wacht de app nergens op."""
    reads, real = [], sabembed.read_ini
    monkeypatch.setattr(sabembed, "read_ini", lambda path: reads.append(path) or real(path))
    monkeypatch.setattr(sabembed, "INI_WAIT", 0)
    emb = rig.make(db)
    assert emb._ini() == {} and emb.port() == 0 and reads == []
    emb.root.mkdir(parents=True)
    emb.ini.write_bytes(b"")
    assert emb._ini() == {} and len(reads) == sabembed.INI_TRIES == 10
    assert emb._ini() == {} and emb.port() == 0 and len(reads) == 10
    emb.ini.write_text(sabembed.new_ini(8791, "nl", tmp_path / "Downloads"), encoding="utf-8")
    assert emb.port() == 8791 and emb._ini()["misc"]["api_key"] and len(reads) == 11


def test_port_taken_by_something_else_moves_to_the_next(rig, emb):
    first = sabembed.FIRST_PORT
    assert emb.stop()
    blocker = socket.socket()
    if sys.platform != "win32":  # de poort was net nog van de nagemaakte SABnzbd
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", first))
    blocker.listen(1)
    try:
        assert not emb.running()  # er luistert iets, maar het is niet onze SABnzbd
        emb.start()
        assert emb.port() == first + 1 and emb.running() and emb.link()[0] == f"http://127.0.0.1:{first + 1}"
    finally:
        blocker.close()


def test_another_program_on_the_port_gets_nothing(rig, emb, db, tmp_path):
    """Alleen onze eigen SABnzbd krijgt de API-key en de Usenet-gegevens. Een ander programma dat op zijn poort
    is gaan luisteren krijgt geen enkel verzoek, ook niet als het precies antwoordt zoals SABnzbd."""
    port = emb.port()
    assert emb.listening() and emb.ours()
    assert emb.stop() and not emb.ours()
    stranger = Stranger(port)
    try:
        assert not emb.ours() and not emb.listening() and not emb.ping() and not emb.running()
        with pytest.raises(EmbedError) as e:
            emb._call({"mode": "queue"})
        assert "ander programma" in str(e.value)
        db.save_settings({"nntp_pass": "een nieuw wachtwoord"})   # dat zou de app nu aan SABnzbd doorgeven
        with pytest.raises(EmbedError):
            emb.configure()
        emb.ask_to_stop()
        assert emb.stop()        # er valt niets te stoppen
        service = SpotService(db, tmp_path / "cache")
        service.embedded = emb
        db.save_settings({"download_client": "sabnzbd", "sab_embedded": True})
        with pytest.raises(EmbedError):
            service.queue()
        assert stranger.got == []
        emb.start()              # onze SABnzbd gaat naar een andere poort; het andere programma hoort nog steeds niets
        assert emb.port() != port and emb.running() and service.queue()["slots"] == []
        assert sabembed.decode_password(
            sabembed.read_ini(emb.ini)["servers"]["spotvervanger"]["password"]) == "een nieuw wachtwoord"
        assert stranger.got == []
    finally:
        stranger.close()


def test_own_program_is_the_file_itself_not_the_name(rig, emb, tmp_path):
    exe = emb.program(emb.installed()) / "SABnzbd.exe"
    other = tmp_path / "elders" / "SABnzbd.exe"
    other.parent.mkdir()
    other.write_bytes(exe.read_bytes())
    older = emb.root / "program" / "5.1.0" / "SABnzbd.exe"   # een vorige versie die nog draait, is ook van ons
    older.parent.mkdir()
    older.write_bytes(b"MZ")
    for seen, ours in ((str(exe), True), (str(exe.parent / ".." / exe.parent.name / "SABnzbd.exe"), True),
                       (str(older), True), (str(other), False), (str(tmp_path / "weg" / "SABnzbd.exe"), False),
                       (sys.executable, False), ("", False)):
        emb._owner = lambda port, seen=seen: seen
        assert emb.ours() is ours, seen
    emb._owner = rig.owner
    assert emb.ours()


def test_slow_starting_instance_is_waited_for_not_started_twice(rig, emb, db, monkeypatch):
    """Luistert onze SABnzbd al maar antwoordt hij nog niet (hij start nog, bijvoorbeeld na een herstart van de
    app), dan wacht de app daarop in plaats van er een tweede naast te starten."""
    exe, port = emb.program(emb.installed()) / "SABnzbd.exe", emb.port()
    assert emb.stop()
    monkeypatch.setenv("FAKE_SAB_SILENT", "2.5")
    rig.launch(exe, emb.ini)
    monkeypatch.delenv("FAKE_SAB_SILENT")
    # Pas verder als hij luistert én zijn sabnzbd.ini heeft bijgewerkt: wie dat leest terwijl hij schrijft, ziet niets
    wait_for(lambda: "antwoordt pas over" in (emb.root / "logs" / "sabnzbd.log").read_text(encoding="utf-8"))
    assert not sabembed.port_free(port)

    def never(exe, ini):
        raise AssertionError("er draait er al een")
    again = SabEmbed(db, emb.root.parent, launch=never, downloads=emb._downloads, owner=emb._owner)
    again.pinned = emb.pinned
    assert again.listening() and not again.ping(timeout=0.3)
    again.start()
    assert again.running() and again.port() == port and len(rig.procs) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="Windows zoekt uit welk programma op een poort luistert")
def test_windows_tells_which_program_listens():
    me = getattr(sys, "_base_executable", "") or sys.executable   # in een venv draait de Python waar die van is
    assert os.path.samefile(sabembed._image(os.getpid()), me)
    assert sabembed._image(0) == "" and sabembed._image(4) == ""   # het systeem zelf: niet op te vragen
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        assert sabembed._listeners(port) == []   # vastgelegd, maar luistert nog niet
        s.listen(1)
        assert sabembed._listeners(port) == [os.getpid()]
        assert os.path.samefile(sabembed.listener_exe(port), me)
    assert sabembed._listeners(port) == [] and sabembed.listener_exe(port) == ""


def test_listeners_are_picked_by_port_and_address():
    """De tabel van Windows met wat er luistert (zie sabembed._listening), hier nagemaakt: alleen wat op de gevraagde
    poort luistert, op 127.0.0.1 of op alle adressen, telt mee. Zo is de eigen SABnzbd ook te herkennen als iemand
    hem in SABnzbd zelf op alle adressen heeft laten luisteren."""
    def row(address: str, port: int, pid: int) -> bytes:   # toestand 2 = luistert; na de poort twee bytes die niets zeggen
        return (bytes([2, 0, 0, 0]) + socket.inet_aton(address) + port.to_bytes(2, "big") + b"\xaa\xbb" + bytes(8)
                + pid.to_bytes(4, "little"))
    rows = [row("127.0.0.1", 8790, 1111), row("0.0.0.0", 8790, 2222), row("192.168.1.20", 8790, 3333),
            row("127.0.0.1", 8791, 4444), row("0.0.0.0", 22050, 5555)]   # 22050 is 8790 met de twee bytes omgedraaid
    table = len(rows).to_bytes(4, "little") + b"".join(rows)
    assert sabembed._listening(table, 8790) == [1111, 2222]
    assert sabembed._listening(table, 8791) == [4444]
    assert sabembed._listening(table, 22050) == [5555]
    assert sabembed._listening(table, 8792) == []
    # Een tabel die meer rijen belooft dan erin staan: alleen de hele rijen tellen
    assert sabembed._listening((99).to_bytes(4, "little") + rows[1] + rows[0][:20], 8790) == [2222]
    assert sabembed._listening(b"", 8790) == [] and sabembed._listening(bytes(3), 8790) == []


def test_elsewhere_nothing_is_ours(tmp_path, monkeypatch):
    """Buiten Windows bestaat de ingebouwde SABnzbd niet; de app zoekt daar ook niet uit wat er luistert."""
    monkeypatch.setattr(sys, "platform", "linux")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        assert sabembed.listener_exe(s.getsockname()[1]) == ""


def test_start_failure_is_reported_with_the_log_file(rig, db):
    emb = rig.make(db)
    rig.broken.add("5.2.0")
    emb.install("nl")
    wait(emb)
    assert "start niet" in emb.error and "sabnzbd.log" in emb.error and not emb.running()
    assert emb.status(True, True)["error"] == emb.error
    with pytest.raises(SabError):
        emb.ensure()


def test_app_stop_restart_and_keep_running(emb, db):
    emb.app_stopping(restart=True)       # bijwerken van de app: SABnzbd draait door
    assert emb.running()
    db.save_settings({"sab_embedded_keep": True})
    emb.app_stopping()                   # 'laten doordraaien' aangevinkt
    assert emb.running()
    emb._closing()                       # het venster wordt gesloten: ook dan
    time.sleep(0.3)
    assert emb.running()
    db.save_settings({"sab_embedded_keep": False})
    emb.app_stopping()
    assert not emb.running()
    emb.start()
    emb._closing()                       # het zwarte venster wordt gesloten: alleen vragen te stoppen
    wait_for(lambda: not emb.running())


def test_restart_into_an_older_version_stops_it(emb, tmp_path, monkeypatch):
    """Teruggaan naar een versie van voor 10.0b2: die kent de ingebouwde SABnzbd niet en zou hem nooit stoppen."""
    app = tmp_path / "pakket" / "app"
    app.mkdir(parents=True)
    lay = update.Layout(app, "10.0b2")
    for nxt, knows in (("10.0b2", True), ("10.0", True), ("10.1b1", True), ("11.0", True), ("10.0b1", False),
                       ("9.6.4", False), ("", False), ("onzin", False)):
        lay.write("current.txt", nxt)
        assert sabembed.next_knows_embed(lay) is knows, nxt
    monkeypatch.setattr(sabembed, "next_knows_embed", lambda: True)
    emb.app_stopping(restart=True)
    assert emb.running()
    monkeypatch.setattr(sabembed, "next_knows_embed", lambda: False)
    emb.app_stopping(restart=True)
    assert not emb.running()


def test_app_start_brings_it_up_in_the_background(rig, emb, db):
    assert emb.stop()
    fresh = rig.make(db, emb.root.parent)
    fresh.app_started()
    wait_for(lambda: fresh.phase == "" and fresh.running())
    assert fresh.error == ""
    fresh.app_stopping()
    assert not fresh.running()
    db.save_settings({"sab_embedded": False})   # iets anders gekozen: dan start hij niet mee
    fresh.app_started()
    time.sleep(0.3)
    assert fresh.phase == "" and not fresh.running()


def test_switching_in_settings_starts_and_stops(emb, db):
    old = db.settings()
    db.save_settings({"download_client": "nzbget"})
    emb.settings_changed(old, db.settings())
    wait_for(lambda: not emb.running())
    assert not emb.enabled() and emb.installed() == "5.2.0"   # het programma blijft staan
    old = db.settings()
    db.save_settings({"download_client": "sabnzbd", "sab_embedded": True})
    emb.settings_changed(old, db.settings())
    wait_for(emb.running)


def test_upgrade_and_fall_back(rig, emb):
    new = fake_zip({"SABnzbd/nieuw.txt": "5.3.0"})
    rig.zips["5.3.0"] = new
    emb.pinned = pin(new, "5.3.0")
    assert emb.status(True, True)["update"] is True
    rig.broken.add("5.3.0")                      # de nieuwe start niet: terug naar de vorige
    emb.upgrade()
    wait(emb)
    assert "start niet" in emb.error and emb.installed() == "5.2.0" and emb.running()
    assert not (emb.root / "program" / "5.3.0").exists()
    rig.broken.clear()
    emb.upgrade()
    wait(emb)
    assert emb.error == "" and emb.installed() == "5.3.0" and emb.running()
    assert not (emb.root / "program" / "5.2.0").exists() and (emb.root / "program" / "5.3.0" / "nieuw.txt").is_file()
    assert "spotvervanger" in sabembed.read_ini(emb.ini)["servers"]   # instellingen en wachtrij blijven
    with pytest.raises(EmbedError, match="geen nieuwere"):
        emb.upgrade()


def test_remove_keeps_downloads_and_own_settings(emb, db, tmp_path):
    done = tmp_path / "Downloads" / "Spotvervanger" / "complete" / "Een film" / "film.mkv"
    done.parent.mkdir(parents=True)
    done.write_bytes(b"film")
    stray = emb.root / "Downloads" / "complete" / "oud.mkv"   # een map met downloads in de eigen map: blijft
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"oud")
    db.save_settings({"sab_url": "http://127.0.0.1:8081", "sab_apikey": "eigen-key"})
    emb.remove()
    wait(emb)
    assert emb.error == "" and emb.installed() == "" and not emb.running()
    assert done.read_bytes() == b"film" and stray.read_bytes() == b"oud"
    assert sorted(p.name for p in emb.root.iterdir()) == ["Downloads"]
    s = db.settings()
    assert s["sab_embedded"] is False and (s["sab_url"], s["sab_apikey"]) == ("http://127.0.0.1:8081", "eigen-key")
    with pytest.raises(EmbedError, match="nog niet opgehaald"):
        emb.link()


def test_one_thing_at_a_time(emb):
    emb._begin("download")
    for action in (emb.start_now, emb.stop_now, emb.remove, lambda: emb.install("nl")):
        with pytest.raises(EmbedError, match="al iets bezig"):
            action()
    with pytest.raises(EmbedError, match="al iets bezig"):
        emb.ensure()


# ---------- alleen onder Windows ----------
def test_only_on_windows(tmp_path, monkeypatch):
    s = dict(DEFAULT_SETTINGS, sab_embedded=True)
    monkeypatch.setattr(sys, "platform", "linux")
    assert not dl.embed_supported() and not dl.embedded(s) and not dl.configured(s)  # een map data van een Windows-pc
    monkeypatch.setattr(sys, "platform", "win32")
    assert dl.embed_supported() and dl.embedded(s) and dl.configured(s)
    assert not dl.embedded(dict(s, download_client="nzbget")) and not dl.embedded(dict(s, sab_embedded=False))
    monkeypatch.setattr(sys, "platform", "linux")
    db = DB(tmp_path / "l.db")
    db.save_settings({"sab_embedded": True})
    emb = SabEmbed(db, tmp_path / "data")
    assert not emb.available and not emb.enabled() and emb.status(True, True) == {"available": False}
    with pytest.raises(EmbedError, match="alleen onder Windows"):
        emb.install("nl")
    emb.app_started()
    emb.app_stopping()
    assert not (tmp_path / "data" / "sabnzbd").exists()
    monkeypatch.setattr(sys, "platform", "win32")
    assert not SabEmbed(db, tmp_path / "data", demo=True).available   # de demo verstuurt niets


def test_settings_belong_to_this_device():
    assert {"sab_embedded", "sab_embedded_keep"} <= DEVICE_SETTINGS
    assert DEFAULT_SETTINGS["sab_embedded"] is False and DEFAULT_SETTINGS["sab_embedded_keep"] is False


# ---------- via de API ----------
def _app(tmp_path, rig):
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path / "data"), start_scheduler=False)
    emb = app.state.sabembed
    emb._fetch, emb._launch, emb._downloads = rig.fetch, rig.launch, lambda: tmp_path / "Downloads"
    emb._owner = rig.owner
    emb.pinned = pin(rig.zips["5.2.0"])
    return app, emb


def test_api_install_use_stop_remove(rig, tmp_path):
    app, emb = _app(tmp_path, rig)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    phone = TestClient(app)  # via het netwerk, niet ingelogd
    assert pc.get("/api/status").json()["sab_embed"] is True
    info = pc.get("/api/sabnzbd").json()
    assert info["available"] and info["installed"] == "" and not info["enabled"] and info["can_manage"]
    assert info["pinned"] == "5.2.0" and info["size"] == len(rig.zips["5.2.0"])
    assert phone.get("/api/sabnzbd").json()["can_manage"] is False
    for method, path in (("POST", "/api/sabnzbd/install"), ("POST", "/api/sabnzbd/update"), ("DELETE", "/api/sabnzbd")):
        r = phone.request(method, path)
        assert r.status_code == 403 and "ingelogd" in r.json()["detail"], r.text
    assert rig.fetched == []
    assert pc.post("/api/sabnzbd/install", headers={"Origin": "https://evil.example"}).status_code == 403
    assert pc.post("/api/sabnzbd/start").status_code == 409   # er staat nog niets
    pc.post("/api/settings", json={"nntp_host": "news.example.nl", "nntp_user": "ikke", "nntp_pass": "pw"})
    r = pc.post("/api/sabnzbd/install")
    assert r.status_code == 200 and r.json()["phase"] in ("download", "unpack", "start", ""), r.text
    wait(emb)
    info = pc.get("/api/sabnzbd").json()
    assert info["installed"] == "5.2.0" and info["running"] and info["enabled"] and info["error"] == ""
    assert info["url"].startswith("http://127.0.0.1:") and phone.get("/api/sabnzbd").json()["url"] == ""
    s = pc.get("/api/settings").json()
    assert s["sab_embedded"] is True and s["download_client"] == "sabnzbd" and s["sab_apikey"] == ""
    assert pc.get("/api/status").json()["configured"]["download"] is True
    q = pc.get("/api/queue").json()
    assert q["ok"] and q["client"] == "sabnzbd" and q["slots"] == []
    t = pc.get("/api/test/sab").json()
    assert t["ok"] and t["version"] == "5.2.0" and "movies" in t["categories"]
    # Andere Usenet-gegevens opslaan: SABnzbd krijgt ze ook (op de achtergrond)
    pc.post("/api/settings", json={"nntp_pass": "anders"})
    wait_for(lambda: sabembed.decode_password(
        sabembed.read_ini(emb.ini)["servers"]["spotvervanger"]["password"]) == "anders")
    # Stoppen: de wachtrij en de testknop zeggen wat er aan de hand is
    assert pc.post("/api/sabnzbd/stop").status_code == 200
    wait(emb)
    q = pc.get("/api/queue").json()
    assert not q["ok"] and q["down"] and "start vanzelf" in q["error"]
    assert "start vanzelf" in pc.get("/api/test/sab").json()["error"]
    assert pc.post("/api/sabnzbd/start").status_code == 200
    wait(emb)
    assert pc.get("/api/sabnzbd").json()["running"]
    # Iets anders kiezen stopt hem; de ingebouwde kiezen start hem weer
    pc.post("/api/settings", json={"download_client": "folder", "sab_embedded": False, "nzb_dir": str(tmp_path)})
    wait_for(lambda: not emb.running())
    pc.post("/api/settings", json={"download_client": "sabnzbd", "sab_embedded": True})
    wait_for(emb.running)
    assert pc.delete("/api/sabnzbd").status_code == 200
    wait(emb)
    info = pc.get("/api/sabnzbd").json()
    assert info["installed"] == "" and not info["running"] and not info["enabled"] and info["error"] == ""
    assert pc.get("/api/settings").json()["sab_embedded"] is False


def test_operated_from_the_downloads_page(rig, tmp_path):
    """Sinds 10.1b3: bovenaan Downloads staat hoe het met de ingebouwde SABnzbd is, en het menu zegt dat er een
    nieuwere is, maar alleen tegen wie hem mag bijwerken."""
    app, emb = _app(tmp_path, rig)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    phone = TestClient(app)
    pc.post("/api/settings", json={"download_client": "sabnzbd", "sab_embedded": True})
    d = pc.get("/api/downloads").json()
    assert d["ok"] is False and d["sab"]["embedded"] and d["sab"]["installed"] == "" and "nog niet opgehaald" in d["error"]
    assert pc.get("/api/status").json()["sab_update"] is False
    pc.post("/api/sabnzbd/install")
    wait(emb)
    d = pc.get("/api/downloads").json()
    assert d["ok"] and d["sab"]["running"] and d["sab"]["installed"] == "5.2.0" and d["sab"]["update"] is False
    assert d["sab"]["url"].startswith("http://127.0.0.1:") and phone.get("/api/downloads").json()["sab"]["url"] == ""
    rig.zips["5.3.0"] = fake_zip({"SABnzbd/nieuw.txt": "5.3.0"})
    emb.pinned = pin(rig.zips["5.3.0"], "5.3.0")
    assert pc.get("/api/status").json()["sab_update"] is True and phone.get("/api/status").json()["sab_update"] is False
    pc.post("/api/sabnzbd/stop")
    wait(emb)
    d = pc.get("/api/downloads").json()
    assert d["ok"] is False and "start vanzelf" in d["error"] and d["sab"]["running"] is False and d["sab"]["update"] is True
    pc.post("/api/sabnzbd/update")
    wait(emb)
    assert pc.get("/api/status").json()["sab_update"] is False
    assert pc.get("/api/downloads").json()["sab"]["installed"] == "5.3.0"
    # Een ander downloadprogramma gekozen: dan gaat een nieuwe SABnzbd je niets aan
    emb.pinned = pin(rig.zips["5.3.0"], "5.4.0")
    pc.post("/api/settings", json={"download_client": "folder", "sab_embedded": False, "nzb_dir": str(tmp_path)})
    assert pc.get("/api/status").json()["sab_update"] is False


def test_api_messages_in_english(rig, tmp_path):
    app, emb = _app(tmp_path, rig)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    pc.post("/api/settings", json={"language": "en", "download_client": "sabnzbd", "sab_embedded": True})
    q = pc.get("/api/queue").json()
    assert not q["ok"] and q["down"] and "has not been downloaded yet" in q["error"], q
    r = pc.post("/api/sabnzbd/start")
    assert r.status_code == 409 and "has not been downloaded yet" in r.json()["detail"]
    emb._set(error="De ingebouwde SABnzbd start niet. In C:\\data\\sabnzbd\\logs\\sabnzbd.log staat wat er misging.")
    assert "C:\\data\\sabnzbd\\logs\\sabnzbd.log" in pc.get("/api/sabnzbd").json()["error"]
    assert "does not start" in pc.get("/api/sabnzbd").json()["error"]


def test_api_elsewhere_than_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "embed_supported", lambda: False)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path / "data"), start_scheduler=False)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    assert "sab_embed" not in pc.get("/api/status").json()
    assert pc.get("/api/sabnzbd").json() == {"available": False}
    for method, path in (("POST", "/api/sabnzbd/install"), ("POST", "/api/sabnzbd/start"), ("DELETE", "/api/sabnzbd")):
        assert pc.request(method, path).status_code == 404
    # De instelling van een Windows-pc doet hier niets: gewoon je eigen SABnzbd
    pc.post("/api/settings", json={"sab_embedded": True})
    assert pc.get("/api/status").json()["configured"]["download"] is False
    assert not (tmp_path / "data" / "sabnzbd").exists()


def test_demo_has_no_embedded_sabnzbd(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "embed_supported", lambda: True)
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path / "data"), start_scheduler=False, demo=True)
    pc = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    assert pc.get("/api/sabnzbd").json() == {"available": False} and "sab_embed" not in pc.get("/api/status").json()
