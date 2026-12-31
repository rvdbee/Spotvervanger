"""Nagemaakte SABnzbd voor de tests van de ingebouwde SABnzbd (spotapp/sabembed.py, tests/test_sabembed.py).

Gedraagt zich zoals de echte SABnzbd 5.2 op de punten waar de app op rekent (nagekeken in de broncode van SABnzbd
en met een echte SABnzbd; de echte SABnzbd.exe wordt getest op Windows bij GitHub, zie tests/sab_embedded.py):

- starten met -d -f <sabnzbd.ini> -b 0; host, port, api_key en de downloadmappen komen uit [misc];
- is de poort bezet, dan stopt hij met code 2;
- /api met een formulier (POST) of in het adres: mode=version antwoordt iedereen, de rest alleen met de goede
  API-key (anders HTTP 403);
- set_config voor servers (aanmaken of bijwerken; een wachtwoord met bijzondere tekens bewaart hij gecodeerd) en
  voor misc; na elke wijziging schrijft hij sabnzbd.ini opnieuw, met een reservekopie ernaast;
- categorieën: bij de eerste start zijn eigen voorbeelden (*, movies, tv, audio, software, zonder map); set_config
  voor categories maakt er een aan of werkt hem bij, met de naam in kleine letters; get_cats geeft ze in volgorde;
  addfile met een categorie die hij niet kent, zet de download zonder categorie (*) in de wachtrij;
- queue, addfile, fullstatus en shutdown.

Wat hij kreeg, schrijft hij in admin/calls.json naast het ini-bestand, zodat een test dat kan nakijken.

Met FAKE_SAB_SILENT=<seconden> in de omgeving luistert hij meteen, maar antwoordt hij pas na die tijd: zoals een
SABnzbd die nog aan het starten is.
"""
import json
import os
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spotapp.sabembed import read_ini  # noqa: E402

VERSION = "5.2.0"
FIRST_CATEGORIES = ("*", "movies", "tv", "audio", "software")   # sabnzbd/config.py: get_categories
CATEGORY_KEYS = ("order", "pp", "script", "dir", "newzbin", "priority")


def encode_password(pw: str) -> str:
    """Zoals sabnzbd/config.py: alleen gecodeerd als er een # of een teken buiten 33-126 in zit."""
    if pw and any(c == "#" or not 33 <= ord(c) <= 126 for c in pw):
        return "!!!encoded!!!" + "".join("%2x" % ord(c) for c in pw)
    return pw


def quoted(value) -> str:
    text = str(value)
    if text == "" or "," in text or text != text.strip() or text[0] in "'\"":
        return '"' + text + '"'
    return text


class Server(ThreadingHTTPServer):
    """Zonder de naam van de computer op te zoeken. HTTPServer.server_bind doet dat (socket.getfqdn) nadat de poort
    is vastgelegd en voordat de server luistert; op de Macs van GitHub duurt dat opzoeken ruim een halve minuut, en
    al die tijd krijgt de app geen antwoord."""
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Fake:
    def __init__(self, ini: Path):
        self.ini = ini
        self.config = read_ini(ini)
        self.config.setdefault("misc", {})
        self.config.setdefault("servers", {})
        self.config.setdefault("categories", {})
        if "*" not in self.config["categories"]:
            for order, name in enumerate(FIRST_CATEGORIES):
                self.config["categories"][name] = self.new_category(name, order)
        self.lock = threading.Lock()
        self.calls: list = []
        self.queue: list = []
        self.server: Server | None = None
        (ini.parent / "admin").mkdir(exist_ok=True)
        (ini.parent / "logs").mkdir(exist_ok=True)
        self.started = time.monotonic()

    @staticmethod
    def new_category(name: str, order=0) -> dict:
        return {"name": name, "order": order, "pp": "3" if name == "*" else "", "script": "None" if name == "*" else "Default",
                "dir": "", "newzbin": "", "priority": 0 if name == "*" else -100}

    def category_names(self) -> list[str]:
        cats = self.config["categories"]
        return ["*"] + sorted((n for n in cats if n != "*"), key=lambda n: int(cats[n].get("order") or 0))

    def log(self, text: str):
        """Zoals de echte: logs/sabnzbd.log naast het ini-bestand (de app wijst daarnaar als starten mislukt)."""
        with open(self.ini.parent / "logs" / "sabnzbd.log", "a", encoding="utf-8") as f:
            f.write(f"{time.monotonic() - self.started:7.2f} s  {text}\n")

    def save(self):
        lines = ["__version__ = 19", "__encoding__ = utf-8", "[misc]"]
        lines += [f"{k} = {quoted(v)}" for k, v in self.config["misc"].items()]
        lines.append("[servers]")
        for name, server in self.config["servers"].items():
            lines.append(f"[[{name}]]")
            lines += [f"{k} = {quoted(v)}" for k, v in server.items()]
        lines.append("[categories]")
        for name in self.category_names():
            lines.append(f"[[{name}]]")
            lines += [f"{k} = {quoted(v)}" for k, v in self.config["categories"][name].items()]
        if self.ini.is_file():
            self.ini.with_name(self.ini.name + ".bak").write_bytes(self.ini.read_bytes())
        self.ini.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def note(self, params: dict):
        shown = {k: v for k, v in params.items() if k not in ("apikey", "output")}
        self.calls.append(shown)
        (self.ini.parent / "admin" / "calls.json").write_text(json.dumps(self.calls), encoding="utf-8")

    def handle(self, p: dict) -> tuple[int, dict]:
        mode = p.get("mode", "")
        if mode == "version":
            return 200, {"version": VERSION}
        if p.get("apikey") != self.config["misc"].get("api_key"):
            return 403, {"status": False, "error": "API Key Incorrect"}
        with self.lock:
            self.note(p)
            if mode == "get_cats":
                return 200, {"categories": self.category_names()}
            if mode == "queue":
                return 200, {"queue": {"speed": "0 ", "timeleft": "0:00:00", "paused": False, "status": "Idle",
                                       "slots": [{"filename": job["name"], "cat": job["cat"], "percentage": "0",
                                                  "timeleft": "0:10:00", "status": "Queued", "size": "1 GB"}
                                                 for job in self.queue]}}
            if mode == "history":
                return 200, {"history": {"slots": []}}
            if mode == "addfile":
                cat = p.get("cat", "").lower()
                if cat in ("", "none", "default") or cat not in self.config["categories"]:
                    cat = "*"  # sabnzbd/misc.py, cat_to_opts: "Ignore the input category if we don't know it"
                self.queue.append({"name": p.get("nzbname", "?"), "cat": cat})
                return 200, {"status": True, "nzo_ids": [f"SABnzbd_nzo_{len(self.queue)}"]}
            if mode == "set_config" and p.get("section") == "categories":
                name = (p.get("keyword") or p.get("name") or "").lower().strip("[]")
                if not name:
                    return 200, {"config": {"categories": []}}
                cats = self.config["categories"]
                cat = cats.setdefault(name, self.new_category(name))
                cat.update({k: p[k] for k in CATEGORY_KEYS if k in p})
                self.save()
                return 200, {"config": {"categories": [dict(cat)]}}
            if mode == "fullstatus":
                return 200, {"status": {"version": VERSION, "completedir": self.config["misc"].get("complete_dir", ""),
                                        "downloaddir": self.config["misc"].get("download_dir", "")}}
            if mode == "set_config" and p.get("section") == "servers":
                name = p.get("name") or p.get("keyword") or ""
                server = self.config["servers"].setdefault(name, {"connections": 1, "enable": 1})
                for k, v in p.items():
                    if k in ("host", "port", "ssl", "username", "connections", "displayname", "enable"):
                        server[k] = v.lower() if k == "host" else v
                    elif k == "password" and (v == "" or v.strip("*")):
                        server[k] = encode_password(v)
                self.save()
                return 200, {"config": {"servers": [{**server, "name": name, "password": "*" * 10}]}}
            if mode == "set_config" and p.get("section") == "misc":
                key, value = p.get("keyword", ""), p.get("value", "")
                if key in ("complete_dir", "download_dir"):
                    Path(value).mkdir(parents=True, exist_ok=True)  # SABnzbd maakt de map meteen aan
                self.config["misc"][key] = value
                self.save()
                return 200, {"config": {"misc": {key: value}}}
            if mode == "shutdown":
                self.save()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return 200, {"status": True}
        return 200, {"status": False, "error": "not implemented"}


def main(argv: list[str]) -> int:
    ini = Path(argv[argv.index("-f") + 1])
    assert "-d" in argv and argv[argv.index("-b") + 1] == "0", argv
    fake = Fake(ini)
    misc = fake.config["misc"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self):
            url = urlsplit(self.path)
            params = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            if "urlencoded" in (self.headers.get("Content-Type") or ""):
                params.update({k: v[-1] for k, v in parse_qs(body.decode("utf-8"), keep_blank_values=True).items()})
            if not url.path.rstrip("/").endswith("/api"):
                status, out = 404, {"status": False, "error": "not found"}
            else:
                status, out = fake.handle(params)
            data = json.dumps(out).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = answer

    fake.log(f"gestart, poort {misc.get('port')}")
    try:
        fake.server = Server((misc.get("host", "127.0.0.1"), int(misc["port"])), Handler)
    except OSError as e:
        fake.log(f"poort bezet: {e}")
        return 2  # zoals SABnzbd met -d als de poort bezet is
    for key in ("download_dir", "complete_dir"):  # SABnzbd maakt zijn mappen bij het starten zelf aan
        if misc.get(key):
            Path(misc[key]).mkdir(parents=True, exist_ok=True)
    fake.save()  # SABnzbd vult het ini-bestand bij de eerste start zelf aan
    fake.log("luistert")
    silent = float(os.environ.get("FAKE_SAB_SILENT") or 0)
    if silent:
        fake.log(f"antwoordt pas over {silent:g} s")
        time.sleep(silent)
    fake.server.serve_forever()
    fake.server.server_close()
    fake.log("gestopt")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
