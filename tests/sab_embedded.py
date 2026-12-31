"""De ingebouwde SABnzbd testen met de echte SABnzbd.exe, op Windows.

    python tests/sab_embedded.py dist/Spotvervanger-<versie>

Draait in GitHub Actions na het maken van de Windows-zip, met de app uit die zip en de Python die erin zit. Geen
pytest-bestand: het heeft Windows, het gebouwde pakket en internet nodig (de tests met een nagemaakte SABnzbd
staan in tests/test_sabembed.py en draaien overal).

Wat er gebeurt, precies zoals bij een gebruiker:
1. de app starten in een eigen zwart venster en Usenet-gegevens invullen;
2. 'SABnzbd ophalen en instellen': de app haalt het vastgelegde zip-pakket van het SABnzbd-team van GitHub en
   controleert grootte en SHA-256 (klopt wat in spotapp/sabembed.py staat niet met het echte bestand, dan faalt
   de test hier), pakt het uit, start SABnzbd.exe en stelt hem in;
3. nakijken: de handtekening van SABnzbd.exe (Authenticode), dat hij alleen op 127.0.0.1 luistert, dat de
   Usenet-server en de downloadmappen erin staan, dat hij niet zelf naar updates kijkt;
4. een categorie die je bij Instellingen invult en die SABnzbd nog niet kent: de app maakt hem aan met een eigen
   map, een categorie die er al is blijft zoals hij is, en een NZB komt onder de ingevulde categorie binnen;
5. een NZB in de wachtrij: de app laat die zien; stoppen en starten vanuit de app: de wachtrij is er nog;
6. een ander programma gaat op de poort van SABnzbd luisteren terwijl die uit staat, en antwoordt zoals SABnzbd:
   het krijgt geen enkel verzoek van de app (de app zoekt bij Windows op welk programma er luistert), en SABnzbd
   start daarna op een andere poort, met dezelfde wachtrij;
7. de app opnieuw starten zoals na bijwerken (code 75): SABnzbd draait door en wordt overgenomen;
8. het zwarte venster sluiten: SABnzbd stopt mee. Dat gaat met het gewone zwarte venster van Windows (conhost):
   start je een programma in een nieuw venster, dan geeft Windows 11 en Server 2025 het door aan Windows Terminal,
   en dat venster is van buitenaf niet te sluiten zoals een gebruiker het kruisje aanklikt;
9. de app weer starten: SABnzbd start vanzelf mee; daarna verwijderen: alles van SABnzbd weg, downloads blijven.
"""
import ctypes
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

APP_PORT = 8772
API = f"http://127.0.0.1:{APP_PORT}/api"
NZB = b"""<?xml version="1.0" encoding="UTF-8"?>
<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
 <file poster="test@example.invalid" date="1700000000" subject="&quot;proef.bin&quot; yEnc (1/1)">
  <groups><group>alt.binaries.test</group></groups>
  <segments><segment bytes="1000" number="1">proef-sab-embedded@example.invalid</segment></segments>
 </file>
</nzb>
"""


class Failed(Exception):
    pass


def step(text: str):
    print(f"--- {text}", flush=True)


def call(method: str, path: str, body: dict | None = None, timeout: float = 60):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if method != "GET":  # elke wijziging met het CSRF-token, zoals de browser
        headers["X-CSRF-Token"] = call("GET", "/auth")["csrf"]
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def wait_for(check, what: str, timeout: float = 120, every: float = 0.5):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = check()
            if last:
                return last
        except (OSError, ValueError, urllib.error.URLError) as e:
            last = e
        time.sleep(every)
    raise Failed(f"Na {timeout:.0f} seconden nog niet: {what} (laatste: {last!r})")


def read_misc(ini: Path) -> dict:
    """[misc] uit sabnzbd.ini (bewust los van de code van de app)."""
    out, inside = {}, False
    for raw in ini.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("["):
            inside = line == "[misc]"
        elif inside and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"')
    return out


def sab(ini: Path, **params) -> dict:
    """Rechtstreeks de API van de echte SABnzbd, zoals hij in sabnzbd.ini staat."""
    misc = read_misc(ini)
    data = urllib.parse.urlencode({**params, "apikey": misc["api_key"], "output": "json"}).encode()
    with urllib.request.urlopen(f"http://127.0.0.1:{misc['port']}/api", data=data, timeout=20) as r:
        return json.loads(r.read())


def add_nzb(ini: Path, name: str, category: str = "") -> str:
    """Een NZB rechtstreeks aan SABnzbd geven, gepauzeerd (er wordt niets opgehaald). Geeft het nummer in de
    wachtrij terug."""
    misc = read_misc(ini)
    boundary = "----proef"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"; filename=\"proef.nzb\"\r\n"
            f"Content-Type: application/x-nzb\r\n\r\n").encode() + NZB + f"\r\n--{boundary}--\r\n".encode()
    params = {"mode": "addfile", "apikey": misc["api_key"], "output": "json", "nzbname": name, "priority": "-2"}
    if category:
        params["cat"] = category
    req = urllib.request.Request(f"http://127.0.0.1:{misc['port']}/api?{urllib.parse.urlencode(params)}", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        added = json.loads(r.read())
    if not added.get("status") or not added.get("nzo_ids"):
        raise Failed(f"SABnzbd nam de NZB niet aan: {added}")
    return added["nzo_ids"][0]


def categories(ini: Path, said) -> None:
    """Een categorie die je bij Instellingen invult. said(tekst) = hoe vaak die tekst in het logboek van de app staat.
    Na afloop is de wachtrij van SABnzbd weer leeg."""
    def cats() -> dict:
        return {c["name"]: c for c in sab(ini, mode="get_config", section="categories")["config"]["categories"]}

    first = sab(ini, mode="get_cats")["categories"]
    print(f"een verse SABnzbd heeft: {first}", flush=True)
    if "*" not in first or "software" not in first or {"boeken", "muziek & audio"} & set(first):
        raise Failed(f"Een verse SABnzbd heeft andere categorieën dan verwacht: {first}")
    test = call("GET", "/test/sab")
    if test.get("categories") != first or test.get("unknown") != []:
        raise Failed(f"De testknop van de app noemt andere categorieën: {test}")
    pushes = said("gebruikt nu Usenet-server")

    # Opslaan bij Instellingen: de categorie die SABnzbd nog niet kent, komt erbij, met een eigen map
    call("POST", "/settings", {"sab_cat_muziek": "Muziek & Audio"})
    wait_for(lambda: "muziek & audio" in sab(ini, mode="get_cats")["categories"],
             "de categorie uit Instellingen staat in SABnzbd", 30)
    # De testknop maakt wat nog ontbreekt meteen aan, en noemt wat SABnzbd echt niet kent
    call("POST", "/settings", {"sab_cat_boeken": "Boeken", "sab_cat_spellen": "spel/len",
                               "sab_cat_applicaties": "SOFTWARE"})
    test = call("GET", "/test/sab")
    if not test["ok"] or test.get("unknown") != ["spel/len"] or test["categories"] != [*first, "muziek & audio", "boeken"]:
        raise Failed(f"De testknop van de app na het invullen van categorieën: {test}")
    now = cats()
    if (now["muziek & audio"]["dir"], now["boeken"]["dir"]) != ("Muziek & Audio", "Boeken"):
        raise Failed(f"De nieuwe categorieën hebben geen eigen map: {now['muziek & audio']}, {now['boeken']}")
    changed = [name for name in first if now[name]["dir"]]
    if changed:
        raise Failed(f"De app heeft een categorie veranderd die er al was: {[now[n] for n in changed]}")
    text = ini.read_text(encoding="utf-8", errors="replace")
    if "[[boeken]]" not in text or "[[muziek & audio]]" not in text or "spel/len" in text:
        raise Failed("De categorieën staan niet (of verkeerd) in sabnzbd.ini")

    # Wat je daarna zelf in SABnzbd verandert, blijft staan
    sab(ini, mode="set_config", section="categories", keyword="boeken", dir="Lezen")
    call("POST", "/settings", {"sab_cat_erotiek": "boeken"})
    test = call("GET", "/test/sab")
    if cats()["boeken"]["dir"] != "Lezen" or test.get("unknown") != ["spel/len"]:
        raise Failed(f"De app heeft een bestaande categorie overschreven: {cats()['boeken']}, {test}")
    made = said("heeft nu de categorie")
    if made != 2 or said("gebruikt nu Usenet-server") != pushes:
        raise Failed(f"{made} categorieën aangemaakt (verwacht 2), of de Usenet-gegevens zijn opnieuw doorgegeven")

    # Versturen met de naam zoals je hem invulde: de download komt onder die categorie binnen (hoofdletters maken
    # niet uit); een naam die SABnzbd niet kent, slaat hij over
    sent = {"Boeken": "boeken", "Muziek & Audio": "muziek & audio", "SOFTWARE": "software", "spel/len": "*", "": "*"}
    ids = {add_nzb(ini, f"Proef categorie {n}", category): want for n, (category, want) in enumerate(sent.items())}
    slots = wait_for(lambda: (lambda q: q if len(q) == len(ids) else None)(sab(ini, mode="queue")["queue"]["slots"]),
                     "de proef-NZB's staan in de wachtrij van SABnzbd", 30)
    got = {slot["nzo_id"]: slot["cat"] for slot in slots}
    if got != ids:
        raise Failed(f"De downloads kwamen onder een andere categorie binnen: {[(s['filename'], s['cat']) for s in slots]}")
    print(f"SABnzbd heeft nu: {list(cats())}; de downloads kwamen binnen onder {sorted(set(got.values()))}", flush=True)
    for nzo_id in ids:
        sab(ini, mode="queue", name="delete", value=nzo_id, del_files=1)
    wait_for(lambda: not sab(ini, mode="queue")["queue"]["slots"], "de wachtrij van SABnzbd is weer leeg", 30)


def follow(ini: Path) -> None:
    """Sinds 10.1: downloads volgen en sturen vanuit de app, met de echte SABnzbd. Er staat al een gepauzeerde download
    in de wachtrij. De hele wachtrij staat stil zolang de proefdownload loopt, dus er wordt niets opgehaald."""
    def rows() -> dict:
        d = call("GET", "/downloads")
        if not d.get("ok"):
            raise Failed(f"De app krijgt geen downloads: {d}")
        return d

    def proef() -> dict | None:
        return next((j for j in rows()["queue"] if j["id"] == job), None)

    call("POST", "/downloads/pause", {})
    job = add_nzb(ini, "Volgproef")
    d = wait_for(lambda: (lambda x: x if len(x["queue"]) == 2 else None)(rows()), "beide downloads staan in de app", 30)
    if not d["paused"] or d["count"] != 2 or proef()["name"] != "Volgproef" or not proef()["paused"]:
        raise Failed(f"De app ziet de wachtrij anders dan verwacht: {d}")
    call("POST", "/downloads/resume", {"id": job})
    if proef()["paused"] or proef()["status"] != "Queued":
        raise Failed(f"Hervatten van één download werkt niet: {proef()}")
    call("POST", "/downloads/pause", {"id": job})
    if not proef()["paused"]:
        raise Failed(f"Pauzeren van één download werkt niet: {proef()}")
    call("POST", "/downloads/cancel", {"id": job})
    wait_for(lambda: proef() is None, "de geannuleerde download is weg", 30)
    call("POST", "/downloads/resume", {})
    d = rows()
    if d["paused"] or [j["name"] for j in d["queue"]] != ["Proef van Spotvervanger"]:
        raise Failed(f"Na het annuleren klopt de wachtrij niet: {d}")
    # Sinds 10.1b3: de lijst met laatste downloads leegmaken laat de wachtrij staan, en de balk kent de versie
    call("POST", "/downloads/clear", {})
    d = rows()
    if d["history"] or [j["name"] for j in d["queue"]] != ["Proef van Spotvervanger"]:
        raise Failed(f"Na het leegmaken van de laatste downloads klopt de lijst niet: {d}")
    if not d["sab"]["embedded"] or not d["version"]:
        raise Failed(f"De balk bovenaan Downloads klopt niet: {d['version']} {d['sab']}")
    print("volgen, pauzeren, hervatten, annuleren en leegmaken werken met deze SABnzbd", flush=True)


def sab_pids() -> list[int]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SABnzbd.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return [int(m.group(1)) for m in re.finditer(r'"SABnzbd\.exe","(\d+)"', out)]


def listening(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as s:
        s.settimeout(3)
        return s.connect_ex((host, port)) == 0


def app_pid() -> int:
    """Het proces dat op de poort van de app luistert (de Python van de app)."""
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1] == f"127.0.0.1:{APP_PORT}" and parts[3].upper() == "LISTENING":
            return int(parts[4])
    return 0


def alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return f'"{pid}"' in out


def running(*names: str) -> list[str]:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout.lower()
    return [n for n in names if f'"{n.lower()}"' in out]


class Stranger:
    """Een ander programma op de poort van SABnzbd (hier: deze test zelf, dus python.exe). Het antwoordt op alles
    zoals SABnzbd zou doen en onthoudt wat het kreeg."""

    def __init__(self, port: int):
        got = self.got = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                got.append(f"{self.command} {self.path.split('?')[0]} ({length} bytes)")
                if length:
                    self.rfile.read(length)
                data = json.dumps({"status": True, "version": "5.2.0", "categories": ["*"], "queue": {"slots": []},
                                   "config": {"servers": [], "misc": {}}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

        class Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = False  # onder Windows zou de poort anders ook te delen zijn

        self.server = Server(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def lan_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # er wordt niets verstuurd; zo weet je het eigen adres
            return s.getsockname()[0]
    except OSError:
        return ""


class App:
    """De app uit het pakket, in een eigen zwart venster (zoals start.bat hem start)."""

    def __init__(self, root: Path, data: Path):
        version = (root / "app" / "current.txt").read_text(encoding="utf-8").strip()
        self.python = root / "app" / version / "python" / "python.exe"
        self.root, self.data, self.proc, self.pid = root, data, None, 0
        self.log = data.parent / "app.log"

    def start(self, how: str = "window"):
        """Een eigen venster (zoals bij start.bat); wat de app daarin zou schrijven, komt in app.log.
        how: "window" = een nieuw venster zoals Windows het zelf kiest; "conhost" = het gewone zwarte venster van
        Windows (conhost.exe rechtstreeks, dat geeft niets door aan Windows Terminal); "hidden" = een nieuw venster
        dat niet getoond wordt (ook dat blijft bij conhost)."""
        env = dict(os.environ, SPOTAPP_DATA=str(self.data), SPOTAPP_RESTART="1", PYTHONIOENCODING="utf-8")
        command = [str(self.python), "-m", "spotapp", "--no-browser", "--port", str(APP_PORT), "--data", str(self.data)]
        if how == "conhost":
            script = self.data.parent / "start-app.cmd"
            script.write_text(f'@{subprocess.list2cmdline(command)} >> "{self.log}" 2>&1\r\n', encoding="mbcs")
            conhost = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "conhost.exe"
            self.proc = subprocess.Popen([str(conhost), "cmd.exe", "/d", "/c", str(script)], cwd=str(self.root), env=env)
        else:
            info = subprocess.STARTUPINFO()
            if how == "hidden":
                info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                info.wShowWindow = subprocess.SW_HIDE
            with open(self.log, "ab") as out:
                self.proc = subprocess.Popen(command, cwd=str(self.root), env=env, stdout=out, stderr=subprocess.STDOUT,
                                             creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info)
        wait_for(lambda: call("GET", "/status", timeout=5)["total"] >= 0, "de app start", 90)
        self.pid = wait_for(app_pid, "het proces van de app is te vinden", 20)

    def said(self, text: str) -> int:
        """Hoe vaak deze tekst in het logboek van de app staat."""
        return self.log.read_text(encoding="utf-8", errors="replace").count(text)

    def pushes(self) -> int:
        """Hoe vaak de app de Usenet-gegevens aan SABnzbd heeft doorgegeven (dat schrijft hij in zijn logboek)."""
        return self.said("gebruikt nu Usenet-server")

    def window(self) -> tuple[int, str]:
        """Het venster waarin de app draait en de soort (bij het gewone zwarte venster ConsoleWindowClass)."""
        k32, u32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
        k32.GetConsoleWindow.restype = ctypes.c_void_p
        k32.AttachConsole.argtypes = [ctypes.c_uint]
        u32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        k32.FreeConsole()
        if not k32.AttachConsole(self.pid):
            print(f"AttachConsole mislukt (fout {ctypes.get_last_error()})", flush=True)
            return 0, ""
        hwnd = k32.GetConsoleWindow()
        k32.FreeConsole()  # anders krijgt deze test het sluiten zelf ook
        if not hwnd:
            return 0, ""
        name = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, name, 256)
        return hwnd, name.value or "?"

    def close_window(self) -> str:
        """Het zwarte venster sluiten zoals met het kruisje: Windows stuurt de app dan CTRL_CLOSE_EVENT. Geeft de
        soort venster terug, of "" als er geen venster is."""
        hwnd, kind = self.window()
        if not hwnd:
            print("Het venster van de app is niet gevonden", flush=True)
            return ""
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        if not u32.PostMessageW(hwnd, 0x0010, None, None):  # WM_CLOSE
            print(f"WM_CLOSE sturen mislukt (fout {ctypes.get_last_error()})", flush=True)
            return ""
        return kind

    def gone(self) -> bool:
        return not alive(self.pid) and not listening(APP_PORT)

    def kill(self):
        """Hard afbreken, alleen de app zelf (SABnzbd is een eigen proces en blijft dan draaien)."""
        if self.pid and alive(self.pid):
            subprocess.run(["taskkill", "/PID", str(self.pid), "/F"], capture_output=True)
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        if self.proc:
            self.proc.wait(20)
        wait_for(lambda: not self.pid or not alive(self.pid), "de app is gestopt", 20)


def run(built: Path) -> None:
    work = Path(tempfile.mkdtemp(prefix="sab-embedded-"))
    root = work / "Spotvervanger"
    shutil.copytree(built, root)  # een eigen kopie: de gebouwde map blijft zoals hij is
    data = work / "data"
    emb_dir = data / "sabnzbd"
    ini = emb_dir / "sabnzbd.ini"
    app = App(root, data)
    before = sab_pids()
    if before:
        raise Failed(f"Er draait al een SABnzbd.exe op deze computer: {before}")
    try:
        step("De app starten en Usenet-gegevens invullen")
        app.start()
        status = call("GET", "/status")
        if status.get("sab_embed") is not True:
            raise Failed("De app biedt de ingebouwde SABnzbd niet aan")
        info = call("GET", "/sabnzbd")
        if not info["available"] or info["installed"] or info["running"] or not info["can_manage"]:
            raise Failed(f"Onverwachte beginstand: {info}")
        pinned = info["pinned"]
        call("POST", "/settings", {"nntp_host": "news.example.invalid", "nntp_port": 563, "nntp_ssl": True,
                                   "nntp_user": "proef gebruiker", "nntp_pass": "Geheim #1, met 'tekens' é",
                                   "download_client": "sabnzbd", "sab_embedded": True})

        step(f"SABnzbd {pinned} ophalen, controleren, uitpakken, starten en instellen")
        started = time.monotonic()
        for attempt in range(3):  # een hapering bij GitHub: nog eens (een verkeerde download is geen hapering)
            call("POST", "/sabnzbd/install")
            info = wait_for(lambda: (lambda i: i if not i["phase"] else None)(call("GET", "/sabnzbd")),
                            "SABnzbd ophalen en starten", 600, 1)
            if "ophalen mislukt" not in info["error"] and "onvolledig" not in info["error"]:
                break
            print(f"poging {attempt + 1}: {info['error']}", flush=True)
            time.sleep(20)
        print(f"klaar na {time.monotonic() - started:.0f} s: {info}", flush=True)
        if info["error"] or info["installed"] != pinned or not info["running"] or not info["enabled"]:
            raise Failed(f"Ophalen of starten is mislukt: {info}")
        exe = emb_dir / "program" / pinned / "SABnzbd.exe"
        if not exe.is_file() or (emb_dir / ".download").exists():
            raise Failed("SABnzbd.exe staat niet waar hij hoort, of de download is niet opgeruimd")

        step("De handtekening van SABnzbd.exe (Authenticode)")
        ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:SAB_EXE; "
              "Write-Output ($s.Status.ToString() + '|' + $s.SignerCertificate.Subject)")
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, text=True, env=dict(os.environ, SAB_EXE=str(exe))).stdout.strip()
        print(out, flush=True)
        if not out.startswith("Valid|"):
            raise Failed(f"SABnzbd.exe heeft geen geldige handtekening: {out}")

        step("Nakijken hoe SABnzbd is ingesteld")
        misc = read_misc(ini)
        port = int(misc["port"])
        for key, want in (("host", "127.0.0.1"), ("auto_browser", "0"), ("check_new_rel", "0"), ("tray_icon", "0")):
            if misc.get(key) != want:
                raise Failed(f"sabnzbd.ini: {key} = {misc.get(key)!r}, verwacht {want!r}")
        if info["url"] != f"http://127.0.0.1:{port}":
            raise Failed(f"De app noemt een ander adres dan sabnzbd.ini: {info['url']} en poort {port}")
        version = sab(ini, mode="version")["version"]
        if version != pinned:
            raise Failed(f"Er draait SABnzbd {version}, niet {pinned}")
        lan = lan_address()
        if lan and not lan.startswith("127.") and listening(port, lan):
            raise Failed(f"SABnzbd luistert ook op {lan}; dat hoort alleen 127.0.0.1 te zijn")
        print(f"SABnzbd {version} luistert op 127.0.0.1:{port}" + (f", niet op {lan}" if lan else ""), flush=True)
        servers = sab(ini, mode="get_config", section="servers")["config"]["servers"]
        mine = [s for s in servers if s.get("name") == "spotvervanger"]
        if len(servers) != 1 or not mine:
            raise Failed(f"Onverwachte servers in SABnzbd: {[s.get('name') for s in servers]}")
        srv = mine[0]
        got = (srv["host"], int(srv["port"]), bool(int(srv["ssl"])), srv["username"], int(srv["connections"]), bool(int(srv["enable"])))
        if got != ("news.example.invalid", 563, True, "proef gebruiker", 12, True):
            raise Failed(f"De Usenet-server staat anders in SABnzbd: {got}")
        if "Geheim" in json.dumps(srv):
            raise Failed("SABnzbd geeft het wachtwoord terug via de API")
        text = ini.read_text(encoding="utf-8", errors="replace")
        if "[[spotvervanger]]" not in text:
            raise Failed("De server staat niet in sabnzbd.ini")
        folders = sab(ini, mode="fullstatus", skip_dashboard=1)["status"]
        done, busy = Path(folders["completedir"]), Path(folders["downloaddir"])
        if (done.name, done.parent.name, busy.name) != ("complete", "Spotvervanger", "incomplete") or not done.is_dir():
            raise Failed(f"De downloadmappen staan anders: {done} en {busy}")
        if os.path.normcase(info["folder"]) != os.path.normcase(str(done)):
            raise Failed(f"De app noemt een andere map dan SABnzbd: {info['folder']} en {done}")
        if (emb_dir / "Downloads").exists():
            raise Failed("SABnzbd heeft toch een map Downloads in de map data van de app gemaakt")
        print(f"downloads in {done}", flush=True)
        test = call("GET", "/test/sab")
        if not test["ok"] or test["version"] != pinned:
            raise Failed(f"De testknop van de app: {test}")

        step("Andere Usenet-gegevens komen aan; gelijke gegevens worden niet opnieuw gestuurd")
        if app.pushes() != 1:
            raise Failed(f"De Usenet-gegevens zijn {app.pushes()} keer doorgegeven, verwacht 1 keer")
        call("POST", "/settings", {"hide_erotiek": True})
        call("POST", "/settings", {"nntp_user": "andere gebruiker"})
        wait_for(lambda: sab(ini, mode="get_config", section="servers")["config"]["servers"][0]["username"]
                 == "andere gebruiker", "de nieuwe gebruikersnaam staat in SABnzbd", 30)
        if app.pushes() != 2:
            raise Failed(f"De Usenet-gegevens zijn {app.pushes()} keer doorgegeven, verwacht 2 keer")

        step("Een categorie uit Instellingen: de app maakt hem aan in SABnzbd, met een eigen map")
        categories(ini, app.said)

        step("Een NZB in de wachtrij, stoppen en starten vanuit de app")
        add_nzb(ini, "Proef van Spotvervanger")
        queue = wait_for(lambda: (lambda x: x if x.get("ok") and x.get("slots") else None)(call("GET", "/queue")),
                         "de NZB staat in de wachtrij van de app", 30)
        if [s["name"] for s in queue["slots"]] != ["Proef van Spotvervanger"]:
            raise Failed(f"Onverwachte wachtrij: {queue}")
        follow(ini)
        pid = sab_pids()
        if len(pid) != 1:
            raise Failed(f"Verwacht één SABnzbd.exe, gevonden: {pid}")
        call("POST", "/sabnzbd/stop")
        wait_for(lambda: not call("GET", "/sabnzbd")["phase"], "stoppen is klaar", 60)
        wait_for(lambda: not sab_pids(), "SABnzbd.exe is gestopt", 30)
        if listening(port):
            raise Failed("Na stoppen luistert er nog iets op de poort van SABnzbd")
        queue = call("GET", "/queue")
        if queue.get("ok") or not queue.get("down") or "start vanzelf" not in queue.get("error", ""):
            raise Failed(f"De wachtrij zegt niet dat SABnzbd gestopt is: {queue}")
        call("POST", "/sabnzbd/start")
        info = wait_for(lambda: (lambda i: i if not i["phase"] else None)(call("GET", "/sabnzbd")), "starten is klaar", 180)
        if not info["running"] or info["error"] or int(read_misc(ini)["port"]) != port:
            raise Failed(f"Opnieuw starten is mislukt: {info}, poort {read_misc(ini)['port']}")
        queue = wait_for(lambda: (lambda x: x if x.get("ok") else None)(call("GET", "/queue")), "de wachtrij is terug", 30)
        if [s["name"] for s in queue["slots"]] != ["Proef van Spotvervanger"]:
            raise Failed(f"De wachtrij is niet bewaard: {queue}")

        step("Een ander programma op de poort van SABnzbd krijgt niets; SABnzbd gaat naar een andere poort")
        call("POST", "/sabnzbd/stop")
        wait_for(lambda: not call("GET", "/sabnzbd")["phase"], "stoppen is klaar", 60)
        wait_for(lambda: not sab_pids() and not listening(port), "SABnzbd.exe is gestopt en de poort is vrij", 30)
        stranger = wait_for(lambda: Stranger(port), "de poort van SABnzbd is over te nemen", 20)
        try:
            if not listening(port):
                raise Failed("Het andere programma luistert niet op de poort van SABnzbd")
            queue, test, info = call("GET", "/queue"), call("GET", "/test/sab"), call("GET", "/sabnzbd")
            if queue.get("ok") or not queue.get("down") or test.get("ok") or info["running"]:
                raise Failed(f"De app ziet het andere programma aan voor SABnzbd: {queue}, {test}, {info}")
            # Andere Usenet-gegevens: die geeft de app door aan SABnzbd zodra die draait, niet aan iets anders
            call("POST", "/settings", {"nntp_user": "derde gebruiker", "nntp_pass": "Nog geheimer #2"})
            time.sleep(3)
            if stranger.got:
                raise Failed(f"Het andere programma kreeg verzoeken van de app: {stranger.got}")
            call("POST", "/sabnzbd/start")
            info = wait_for(lambda: (lambda i: i if not i["phase"] else None)(call("GET", "/sabnzbd")),
                            "starten naast het andere programma is klaar", 180)
            moved = int(read_misc(ini)["port"])
            if not info["running"] or info["error"] or moved == port or info["url"] != f"http://127.0.0.1:{moved}":
                raise Failed(f"SABnzbd is niet naar een andere poort gegaan: {info}, poort {moved} (was {port})")
            queue = wait_for(lambda: (lambda x: x if x.get("ok") else None)(call("GET", "/queue")),
                             "de wachtrij is terug op de nieuwe poort", 30)
            if [s["name"] for s in queue["slots"]] != ["Proef van Spotvervanger"]:
                raise Failed(f"De wachtrij is niet bewaard: {queue}")
            wait_for(lambda: sab(ini, mode="get_config", section="servers")["config"]["servers"][0]["username"]
                     == "derde gebruiker", "de nieuwe gebruikersnaam staat in de echte SABnzbd", 30)
            if stranger.got:
                raise Failed(f"Het andere programma kreeg verzoeken van de app: {stranger.got}")
            if len(sab_pids()) != 1 or app.pushes() != 3:
                raise Failed(f"Verwacht één SABnzbd.exe en 3 keer doorgeven: {sab_pids()}, {app.pushes()} keer")
            print(f"Het andere programma op poort {port} kreeg niets; SABnzbd luistert nu op poort {moved}", flush=True)
            port = moved
        finally:
            stranger.close()

        step("De app opnieuw starten zoals na bijwerken: SABnzbd draait door en wordt overgenomen")
        pid = sab_pids()
        call("POST", "/restart")
        code = app.proc.wait(60)
        if code != 75:
            raise Failed(f"De app stopte met code {code}, verwacht 75")
        time.sleep(2)
        if sab_pids() != pid or sab(ini, mode="version")["version"] != pinned:
            raise Failed(f"SABnzbd is gestopt bij het opnieuw starten van de app: {sab_pids()} (was {pid})")
        app.start()
        info = wait_for(lambda: (lambda i: i if i["running"] and not i["phase"] else None)(call("GET", "/sabnzbd")),
                        "de app neemt de draaiende SABnzbd over", 60)
        if sab_pids() != pid:
            raise Failed(f"Er is een tweede SABnzbd gestart: {sab_pids()} (was {pid})")

        step("Het zwarte venster sluiten: SABnzbd stopt mee")
        # De app draait nu in een venster zoals Windows het zelf kiest; dat kan Windows Terminal zijn, en dat is
        # van buitenaf niet te sluiten. Daarom de app hard afbreken (SABnzbd draait dan door en wordt weer
        # overgenomen) en opnieuw starten in het gewone zwarte venster.
        print(f"venster (window): {app.window()[1] or 'niet gevonden'}; draait: "
              f"{running('WindowsTerminal.exe', 'OpenConsole.exe', 'conhost.exe')}", flush=True)
        closed = ""
        for how in ("conhost", "hidden"):
            app.kill()
            if sab_pids() != pid:
                raise Failed(f"SABnzbd hoort door te draaien als de app hard wordt afgebroken: {sab_pids()} (was {pid})")
            app.start(how)
            wait_for(lambda: (lambda i: i if i["running"] and not i["phase"] else None)(call("GET", "/sabnzbd")),
                     "de app neemt de draaiende SABnzbd over", 60)
            kind = app.close_window()
            print(f"venster ({how}): {kind or 'niet gevonden'}; draait: "
                  f"{running('WindowsTerminal.exe', 'OpenConsole.exe', 'conhost.exe')}", flush=True)
            try:
                if kind:
                    wait_for(app.gone, "de app stopt na het sluiten van het venster", 20)
                    closed = how
                    break
            except Failed as e:
                print(e, flush=True)
        if not closed:
            raise Failed("De app draait nog na het sluiten van het venster")
        wait_for(lambda: not sab_pids(), "SABnzbd.exe stopt na het sluiten van het venster", 40)
        print(f"De app en SABnzbd zijn gestopt (venster: {closed})", flush=True)

        step("De app weer starten: SABnzbd start vanzelf mee, met dezelfde wachtrij")
        app.start()
        info = wait_for(lambda: (lambda i: i if i["running"] and not i["phase"] else None)(call("GET", "/sabnzbd")),
                        "SABnzbd start mee met de app", 180)
        if info["error"] or len(sab_pids()) != 1:
            raise Failed(f"Meestarten is mislukt: {info}, {sab_pids()}")
        queue = wait_for(lambda: (lambda x: x if x.get("ok") else None)(call("GET", "/queue")), "de wachtrij is terug", 30)
        if [s["name"] for s in queue["slots"]] != ["Proef van Spotvervanger"]:
            raise Failed(f"De wachtrij is niet bewaard: {queue}")
        # Stoppen, starten, overnemen en meestarten: de gegevens stonden er al, dus niets opnieuw gestuurd (bij elke
        # keer doorgeven verbindt SABnzbd opnieuw met de server)
        if app.pushes() != 3:
            raise Failed(f"De Usenet-gegevens zijn {app.pushes()} keer doorgegeven, verwacht 3 keer")

        step("Verwijderen: alles van SABnzbd weg, de downloadmap blijft")
        call("DELETE", "/sabnzbd")
        info = wait_for(lambda: (lambda i: i if not i["phase"] else None)(call("GET", "/sabnzbd")), "verwijderen is klaar", 120)
        if info["error"] or info["installed"] or info["running"] or info["enabled"]:
            raise Failed(f"Verwijderen is mislukt: {info}")
        if emb_dir.exists() and any(emb_dir.iterdir()):
            raise Failed(f"Er staat nog iets in {emb_dir}: {[p.name for p in emb_dir.iterdir()]}")
        if sab_pids() or not done.is_dir():
            raise Failed(f"Na verwijderen: SABnzbd.exe {sab_pids()}, downloadmap bestaat: {done.is_dir()}")
        if call("GET", "/settings")["sab_embedded"] is not False:
            raise Failed("De keuze voor de ingebouwde SABnzbd staat nog aan")
        print("OK: de ingebouwde SABnzbd werkt met de echte SABnzbd.exe", flush=True)
    except BaseException:
        for path in (app.log, emb_dir / "logs" / "sabnzbd.log", emb_dir / "logs" / "sabnzbd.error.log"):
            if path.is_file():
                print(f"----- {path.name} (laatste regels) -----")
                print("\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]), flush=True)
        raise
    finally:
        try:
            app.kill()
        except Failed as e:
            print(e, flush=True)
        for pid in sab_pids():  # alleen wat deze test zelf heeft gestart (vooraf draaide er geen)
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("Deze test draait alleen onder Windows")
    try:
        run(Path(sys.argv[1]).resolve())
    except Failed as e:
        sys.exit(f"MISLUKT: {e}")
