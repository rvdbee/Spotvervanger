"""Ingebouwde SABnzbd (sinds 10.0, alleen onder Windows).

Wie nog geen SABnzbd heeft, hoeft hem niet meer zelf te installeren en in te stellen. Bij Instellingen >
Downloadprogramma kies je 'Ingebouwde SABnzbd'; Spotvervanger haalt dan de officiële SABnzbd voor Windows op, stelt
hem in met je Usenet-gegevens, en start en stopt hem samen met de app. Een eigen SABnzbd (of NZBGet, of een map)
blijft gewoon werken zoals het was; dit is een keuze erbij.

Wat er wordt opgehaald ligt vast (PINNED): de versie, de bestandsnaam, de grootte en de SHA-256 van het zip-pakket
dat het SABnzbd-team zelf uitbrengt (github.com/sabnzbd/sabnzbd, hetzelfde bestand als op sabnzbd.org). Die
gegevens staan in deze code, en deze code komt alleen binnen via een ondertekende versie van Spotvervanger. Klopt
de grootte of de SHA-256 van de download niet, dan wordt er niets uitgepakt of gestart. Een nieuwere SABnzbd komt
dus met een nieuwe versie van Spotvervanger mee (knop 'SABnzbd bijwerken'); SABnzbd kijkt niet zelf naar updates
(check_new_rel = 0) en opent zelf geen browser.

Waar alles staat (in de map data van Spotvervanger, dus bijwerken van de app komt er niet aan):

    data\\sabnzbd\\
        program\\<versie>\\   SABnzbd.exe en wat erbij hoort, precies zoals in het zip-pakket
        sabnzbd.ini          de instellingen van deze SABnzbd (daarna beheert SABnzbd dit bestand zelf)
        admin\\, logs\\        wachtrij, geschiedenis en logboek van SABnzbd
        embed.json           welke versie er staat

Downloads komen in de map Downloads van Windows, in Spotvervanger\\complete (en onderweg in
Spotvervanger\\incomplete). Dat zet de app één keer in sabnzbd.ini, bij het aanmaken; daarna is het aan jou (in
SABnzbd zelf te wijzigen).

SABnzbd luistert alleen op 127.0.0.1 (deze pc), op een eigen poort (vanaf 8790, zodat een SABnzbd die je al had
op 8080 er geen last van heeft), met een API-key die de app zelf maakt. Adres en API-key van de ingebouwde SABnzbd
leest de app uit sabnzbd.ini; je eigen instellingen voor een losse SABnzbd (sab_url, sab_apikey) blijven bewaard
voor als je terug wilt.

Starten: SABnzbd.exe -d -f <sabnzbd.ini> -b 0. Met -d toont SABnzbd geen pictogram in het systeemvak en geen
foutvensters. Draait hij al (hij mocht doordraaien, of de app is opnieuw gestart), dan neemt de app hem over.
Stoppen gaat via de API van SABnzbd (mode=shutdown), zodat hij zijn wachtrij netjes bewaart.

Categorieën (sinds 10.0b3): bij Instellingen vul je per categorie van Spotvervanger in onder welke categorie van
SABnzbd een spot binnenkomt. SABnzbd negeert een categorie die hij niet kent (de download komt dan zonder categorie
binnen). Daarom maakt de app een ingevulde categorie die de ingebouwde SABnzbd nog niet kent zelf aan, met een eigen
map onder de map voor klare downloads. Een categorie die er al is, blijft zoals hij is.

Overnemen doet de app alleen bij zijn eigen SABnzbd (sinds 10.0b3). Vóór er iets naar de poort gaat, kijkt de app
welk programma daar luistert: alleen als dat SABnzbd.exe uit de eigen map program is, krijgt het de API-key en je
Usenet-gegevens. Luistert er iets anders (of is niet vast te stellen wat), dan krijgt het niets, en start de
ingebouwde SABnzbd op een andere poort.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import httpx

from . import downloader as dl
from . import update
from .i18n import N_, tr
from .sab import SabError

log = logging.getLogger("spotapp.sabembed")

# De SABnzbd die de app ophaalt. Bijwerken naar een nieuwere: alle vier de waarden vervangen (grootte en SHA-256
# staan bij de release op GitHub), en nakijken of INI_VERSION nog klopt (CONFIG_VERSION in sabnzbd/constants.py).
# De test op Windows bij GitHub (tests/sab_embedded.py) haalt precies dit bestand op en start het.
PINNED = {
    "version": "5.2.1",
    "file": "SABnzbd-5.2.1-win64-bin.zip",
    "size": 41000278,
    "sha256": "f3c6af40887d2f1a3b7c393356080f76b106d5fd07d2fbc41ecdb7caf3e54a03",
}
SOURCE = "https://github.com/sabnzbd/sabnzbd/releases/download/"   # alleen hiervandaan
INI_VERSION = 19
EXE = "SABnzbd.exe"
FOLDER, PROGRAM, INI, STATE, WORK = "sabnzbd", "program", "sabnzbd.ini", "embed.json", ".download"
# Wat 'Verwijderen' weghaalt: alleen wat van de ingebouwde SABnzbd zelf is, nooit een map met downloads
OWN = (PROGRAM, "admin", "logs", INI, INI + ".bak", STATE, WORK)
FIRST_PORT, PORTS = 8790, 100
SERVER = "spotvervanger"     # de Usenet-server die de app in SABnzbd beheert (de rest van SABnzbd is van jou)
CONNECTIONS = 12             # bij het aanmaken; daarna in SABnzbd zelf te wijzigen
MAX_UNPACKED = 600 << 20
MAX_FILES = 20_000
START_WAIT = 90              # zo lang mag het starten duren (een virusscanner bekijkt een nieuw programma eerst)
STOP_WAIT = 20
INI_TRIES, INI_WAIT = 10, 0.05   # een leeg sabnzbd.ini: SABnzbd schrijft het net; zo vaak en zo lang opnieuw kijken
SINCE = "10.0b2"             # de eerste versie van Spotvervanger die de ingebouwde SABnzbd kent
FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"
_VERSION = re.compile(r"[0-9][0-9A-Za-z.]{0,30}")
# Een categorie die de app zelf in SABnzbd aanmaakt: een gewone naam, want hij wordt ook de naam van een map
_CATEGORY = re.compile(r"\w[\w .&+-]{0,39}")
NO_CATEGORY = ("*", "default", "none")   # wat SABnzbd leest als 'geen categorie'

NOT_INSTALLED = N_("De ingebouwde SABnzbd is nog niet opgehaald. Ga naar Instellingen > Downloadprogramma en klik "
                   "op 'SABnzbd ophalen en instellen'.")
FOREIGN = N_("Op de poort van de ingebouwde SABnzbd luistert een ander programma. Start de ingebouwde SABnzbd bij "
             "Downloads: hij kiest dan een andere poort.")
BUSY = N_("Er is al iets bezig met de ingebouwde SABnzbd. Wacht tot dat klaar is.")
STARTING = N_("De ingebouwde SABnzbd start nog. Even geduld.")
STOPPED = N_("De ingebouwde SABnzbd is gestopt. Hij start vanzelf als je een spot verstuurt.")


class EmbedError(SabError):
    """Een melding voor de interface (Nederlands; app.py vertaalt hem), zoals elke SabError."""


def _nl(text: str, **values) -> str:
    """Een Nederlandse melding met de waarden ingevuld (i18n.tr_msg herkent hem daarna aan het sjabloon)."""
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# --- sabnzbd.ini lezen en schrijven ---
def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def read_ini(path: Path) -> dict:
    """sabnzbd.ini als {"misc": {"port": "8790", ...}, "servers": {"spotvervanger": {"host": ...}}}. Alleen wat
    de app nodig heeft: secties, één laag eronder ([[naam]]) en sleutel = waarde. Een bestand dat er niet is of
    niet te lezen: leeg."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict = {}
    section: dict | None = None
    sub: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"(\[+)\s*(.*?)\s*(\]+)", line)
        if m and len(m.group(1)) == len(m.group(3)):
            name = _unquote(m.group(2))
            if len(m.group(1)) == 1:
                section, sub = out.setdefault(name, {}), None
            elif len(m.group(1)) == 2 and section is not None:
                made = section.setdefault(name, {})
                sub = made if isinstance(made, dict) else {}
            else:
                sub = {}  # dieper dan de app nodig heeft
            continue
        key, eq, value = line.partition("=")
        target = sub if sub is not None else section
        if eq and target is not None:
            target[key.strip()] = _unquote(value)
    return out


def new_ini(port: int, language: str, downloads: Path) -> str:
    """De instellingen waarmee de ingebouwde SABnzbd voor het eerst start. De rest vult SABnzbd zelf aan.
    downloads: de map waarin 'complete' (klaar) en 'incomplete' (onderweg) komen; SABnzbd maakt ze zelf aan."""
    return "\n".join([
        f"__version__ = {INI_VERSION}",
        "__encoding__ = utf-8",
        "[misc]",
        "host = 127.0.0.1",          # alleen deze pc
        f"port = {port}",
        "fixed_ports = 1",           # de app kiest de poort, SABnzbd wijkt niet zelf uit
        f"api_key = {secrets.token_hex(16)}",
        f"nzb_key = {secrets.token_hex(16)}",
        "auto_browser = 0",          # geen browser openen
        "check_new_rel = 0",         # niet zelf naar updates kijken: een nieuwe versie komt met Spotvervanger mee
        "tray_icon = 0",
        f"language = {language if language in ('nl', 'en') else 'en'}",
        # Tussen aanhalingstekens: zo leest SABnzbd een pad met een komma erin als één waarde
        f'download_dir = "{downloads / "incomplete"}"',
        f'complete_dir = "{downloads / "complete"}"',
        ""])


def set_port(path: Path, port: int) -> None:
    """Een andere poort in [misc] zetten (alleen als SABnzbd niet draait: bij het stoppen schrijft hij zelf)."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    in_misc, done = False, False
    for i, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("["):
            if in_misc and not done:
                lines.insert(i, f"port = {port}")
                done = True
                break
            in_misc = line.replace(" ", "").lower() == "[misc]"
        elif in_misc and re.match(r"port\s*=", line):
            lines[i] = f"port = {port}"
            done = True
            break
    if not done:
        lines += ([] if in_misc else ["[misc]"]) + [f"port = {port}"]
    update._put(path, ("\n".join(lines) + "\n").encode("utf-8"))


def decode_password(value: str) -> str:
    """SABnzbd bewaart een wachtwoord met bijzondere tekens als '!!!encoded!!!' met daarna twee hexcijfers per
    teken; een gewoon wachtwoord staat er letterlijk."""
    prefix = "!!!encoded!!!"
    if not value.startswith(prefix):
        return value
    out = []
    for i in range(len(prefix), len(value) - 1, 2):
        try:
            out.append(chr(int(value[i:i + 2], 16)))
        except ValueError:
            return ""
    return "".join(out)


def server_of(settings: dict) -> dict | None:
    """De Usenet-server uit de instellingen van de app, zoals SABnzbd hem krijgt. None zolang hij niet is ingevuld."""
    host = str(settings.get("nntp_host") or "").strip()
    user = str(settings.get("nntp_user") or "").strip()
    if not host or not user:
        return None
    try:
        port = int(settings.get("nntp_port") or 0)
    except (TypeError, ValueError):
        port = 0
    use_ssl = bool(settings.get("nntp_ssl"))
    return {"host": host, "port": port or (563 if use_ssl else 119), "ssl": 1 if use_ssl else 0,
            "username": user, "password": str(settings.get("nntp_pass") or "")}


def same_server(have: dict | None, want: dict) -> bool:
    """Staat deze server al zo in sabnzbd.ini? Dan hoeft SABnzbd niets te horen (elke wijziging laat hem opnieuw
    verbinden)."""
    if not isinstance(have, dict):
        return False
    try:
        port = int(str(have.get("port") or 0))
    except ValueError:
        return False
    return (str(have.get("host") or "").strip().lower() == want["host"].lower() and port == want["port"]
            and (str(have.get("ssl") or "").strip().lower() in ("1", "true", "yes")) == bool(want["ssl"])
            and str(have.get("username") or "") == want["username"]
            and decode_password(str(have.get("password") or "")) == want["password"])


# --- ophalen en uitpakken ---
def creatable(name: str) -> bool:
    """Mag de app deze categorie in de ingebouwde SABnzbd aanmaken? Alleen een gewone naam, die ook als map kan
    bestaan: geen pad, geen tekens die in sabnzbd.ini iets betekenen, geen naam die Windows niet toestaat, en niet
    wat SABnzbd leest als 'geen categorie'."""
    return (bool(_CATEGORY.fullmatch(name)) and name.lower() not in NO_CATEGORY
            and dl.safe_name(name) == name)


def download(url: str, dest: Path, size: int, sha256: str, progress=lambda done, total: None) -> None:
    """Het zip-pakket van SABnzbd ophalen. Alleen van de releases van het SABnzbd-team op GitHub, en alleen als
    grootte en SHA-256 precies kloppen met wat in deze versie van Spotvervanger vastligt."""
    if not url.startswith(SOURCE):
        raise EmbedError(_nl(N_("Downloadadres niet vertrouwd: {url}"), url=url))
    h, done = hashlib.sha256(), 0
    try:
        with update._client(60) as c, c.stream("GET", url) as r:
            if r.status_code != 200:
                raise EmbedError(_nl(N_("SABnzbd ophalen mislukt (HTTP {status})"), status=r.status_code))
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    done += len(chunk)
                    if done > size:
                        raise EmbedError(N_("De download is groter dan verwacht"))
                    h.update(chunk)
                    f.write(chunk)
                    progress(done, size)
    except httpx.HTTPError as e:
        raise EmbedError(_nl(N_("SABnzbd ophalen mislukt: {err}"), err=str(e) or type(e).__name__)) from None
    if done != size:
        raise EmbedError(N_("De download is onvolledig"))
    if h.hexdigest() != sha256:
        raise EmbedError(N_("Controlegetal (SHA-256) klopt niet, de download wordt niet gebruikt"))


def extract(zpath: Path, target: Path) -> None:
    """De programmamap uit het zip-pakket (de ene map bovenin, met SABnzbd.exe erin) uitpakken naar target. Paden
    die buiten de map wijzen: geweigerd."""
    try:
        with zipfile.ZipFile(zpath) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise EmbedError(N_("Onverwachte grootte van de download"))
            names = {i.filename for i in infos}
            tops = {n.split("/", 1)[0] for n in names if "/" in n}
            prefix = next((t + "/" for t in sorted(tops) if t + "/" + EXE in names), None)
            if prefix is None:
                raise EmbedError(N_("In de download van SABnzbd zit geen SABnzbd.exe"))
            target.mkdir(parents=True)
            for info in infos:
                if info.is_dir() or not info.filename.startswith(prefix):
                    continue
                dest = target.joinpath(*update._parts(info.filename[len(prefix):], info.filename))
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
    except update.UpdateError as e:
        raise EmbedError(_nl(e.text, **e.values)) from None
    except (zipfile.BadZipFile, NotImplementedError) as e:
        raise EmbedError(_nl(N_("De download van SABnzbd kan niet worden uitgepakt: {err}"), err=str(e))) from None


# --- Windows ---
def downloads_folder() -> Path:
    """De map Downloads van deze gebruiker (ook als die is verplaatst naar een andere schijf)."""
    if sys.platform == "win32":
        try:
            from . import winshortcut
            return winshortcut._known_folder(FOLDERID_DOWNLOADS)
        except Exception:  # noqa: BLE001 - dan de gebruikelijke plek
            pass
    return Path.home() / "Downloads"


def port_free(port: int) -> bool:
    """Luistert er nog niets op deze poort van deze pc? Zonder verbinding te maken (onder Windows duurt een
    geweigerde verbinding ruim een seconde)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # ook bezet als iets op 0.0.0.0 luistert
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


_lookup_failed = -60.0  # wanneer het opzoeken voor het laatst mislukte (zie listener_exe)


def _tcp_table() -> bytes:
    """De tabel van Windows met alles wat op deze pc op een TCP-poort luistert (IPv4), met per rij het proces
    (MIB_TCPTABLE_OWNER_PID). Alleen Windows."""
    import ctypes
    from ctypes import wintypes
    get = ctypes.WinDLL("iphlpapi", use_last_error=True).GetExtendedTcpTable
    get.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG, ctypes.c_int,
                    wintypes.ULONG]
    get.restype = wintypes.DWORD
    family, listeners_with_pid, too_small = 2, 3, 122  # AF_INET, TCP_TABLE_OWNER_PID_LISTENER, ERROR_INSUFFICIENT_BUFFER
    size = wintypes.DWORD(0)
    get(None, ctypes.byref(size), False, family, listeners_with_pid, 0)  # zegt hoeveel ruimte er nodig is
    for _ in range(5):  # de tabel kan tussen twee aanroepen groeien
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buf))
        err = get(buf, ctypes.byref(size), False, family, listeners_with_pid, 0)
        if err == 0:
            return buf.raw
        if err != too_small:
            raise OSError(err, "GetExtendedTcpTable")
    raise OSError(too_small, "GetExtendedTcpTable")


def _listening(table: bytes, port: int) -> list[int]:
    """Uit die tabel: de processen (process-id's) die op deze poort luisteren, op 127.0.0.1 of op alle adressen
    (daarlangs praat de app met SABnzbd). Wat alleen op een ander adres van de pc luistert, telt niet."""
    # Eerst het aantal rijen, dan per rij zes getallen van 4 bytes: toestand, lokaal adres (0 = alle adressen),
    # lokale poort (in de eerste twee bytes, hoogste eerst), adres en poort van de andere kant, en het process-id
    count = min(int.from_bytes(table[:4], "little"), max(0, len(table) - 4) // 24)
    pids = []
    for i in range(count):
        row = table[4 + 24 * i:28 + 24 * i]
        if int.from_bytes(row[8:10], "big") == port and row[4:8] in (b"\x7f\x00\x00\x01", b"\x00\x00\x00\x00"):
            pids.append(int.from_bytes(row[20:24], "little"))
    return pids


def _listeners(port: int) -> list[int]:
    """De processen (process-id's) die op deze pc op deze TCP-poort luisteren. Alleen Windows."""
    return _listening(_tcp_table(), port)


def _image(pid: int) -> str:
    """Het programma (volledig pad) van een proces, of "" als dat niet op te vragen is (bijvoorbeeld een proces
    van een andere gebruiker). Alleen Windows."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        k32.CloseHandle(handle)


def listener_exe(port: int) -> str:
    """Het programma (volledig pad) dat op deze pc op deze poort luistert. "" als er niets luistert, als niet
    vast te stellen is welk programma het is, of als er meer dan één programma luistert."""
    global _lookup_failed
    if sys.platform != "win32":
        return ""
    try:
        found = {_image(pid) for pid in _listeners(port)}
    except Exception:  # noqa: BLE001 - niet vast te stellen: dan geldt het als een ander programma
        if time.monotonic() - _lookup_failed > 60:  # de app vraagt dit vaak: niet elke keer in het logboek
            _lookup_failed = time.monotonic()
            log.exception("Niet vast te stellen welk programma op poort %s luistert", port)
        return ""
    return found.pop() if len(found) == 1 else ""


def launch_exe(exe: Path, ini: Path):
    """SABnzbd.exe starten, los van het venster van Spotvervanger. Niets van buiten in de opdracht: het programma
    en de map liggen vast. De omgeving van de app (SPOTAPP_..., PYTHON...) gaat niet mee."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SPOTAPP_", "PYTHON"))}
    return subprocess.Popen([str(exe), "-d", "-f", str(ini), "-b", "0"], cwd=str(exe.parent), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0), close_fds=True)


def next_knows_embed(lay=None) -> bool:
    """Start hierna een versie van Spotvervanger die de ingebouwde SABnzbd kent? Alleen dan mag SABnzbd bij een
    herstart doorlopen: een oudere versie (teruggaan naar de vorige) zou hem nooit meer stoppen."""
    lay = lay if lay is not None else update.layout()
    if lay is None:
        return True  # broncode: dezelfde code start opnieuw
    nxt, since = update.parse_version(lay.read("current.txt")), update.parse_version(SINCE)
    return bool(nxt) and nxt >= since


class ConsoleClose:
    """Het zwarte venster wordt gesloten (kruisje), of Windows meldt je af: Windows breekt de app dan meteen af,
    zonder dat die zelf netjes kan stoppen. Deze afhandeling krijgt nog een paar seconden: genoeg om de
    ingebouwde SABnzbd te vragen te stoppen. Ctrl+C en Afsluiten in het systeemvak stoppen de app gewoon netjes;
    die lopen hier niet langs."""
    EVENTS = (2, 5, 6)  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT

    def __init__(self, callback):
        self.callback, self._fn, self._kernel32 = callback, None, None

    def _handle(self, kind: int) -> int:
        if kind in self.EVENTS:
            try:
                self.callback()
            except Exception:  # noqa: BLE001 - de app stopt hoe dan ook
                pass
        return 0  # niet afgehandeld: Windows gaat verder zoals altijd

    def install(self) -> bool:
        if sys.platform != "win32" or self._fn is not None:
            return False
        import ctypes
        kind = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.SetConsoleCtrlHandler.argtypes = [kind, ctypes.c_int]
        self._kernel32.SetConsoleCtrlHandler.restype = ctypes.c_int
        fn = kind(self._handle)
        if not self._kernel32.SetConsoleCtrlHandler(fn, 1):
            return False
        self._fn = fn  # bewaren: Windows roept hem later aan
        return True

    def remove(self) -> None:
        if self._fn is not None:
            self._kernel32.SetConsoleCtrlHandler(self._fn, 0)
            self._fn = None


class SabEmbed:
    """De ingebouwde SABnzbd van één installatie van Spotvervanger (één map data)."""

    def __init__(self, db, data: Path, demo: bool = False, fetch=None, launch=None, downloads=None, owner=None):
        self.db = db
        self.root = Path(data) / FOLDER
        self.ini = self.root / INI
        self.demo = demo
        self.pinned = dict(PINNED)
        self._fetch = fetch or download         # de tests geven hier een nagemaakte download en SABnzbd
        self._launch = launch or launch_exe
        self._downloads = downloads or downloads_folder
        self._owner = owner or listener_exe     # welk programma luistert op een poort (zie ours)
        self.language = "nl"
        self.lock = threading.Lock()
        self.phase = ""                         # "", "download", "unpack", "start", "stop" of "remove"
        self.progress = 0
        self.error = ""                         # Nederlandse melding van de laatste poging
        self._proc_lock = threading.RLock()     # starten en stoppen nooit door elkaar
        self._config_lock = threading.Lock()    # instellen één tegelijk (Opslaan en de testknop kort na elkaar)
        self._proc = None
        self._ini_seen: tuple | None = None     # (kenmerk van het bestand, inhoud)
        self._client: httpx.Client | None = None
        self._console: ConsoleClose | None = None

    # --- wat er staat ---
    @property
    def available(self) -> bool:
        """Bestaat de ingebouwde SABnzbd hier? Alleen onder Windows (64 bits), en niet in de demo."""
        return dl.embed_supported() and not self.demo

    def enabled(self, settings: dict | None = None) -> bool:
        """Is bij Instellingen de ingebouwde SABnzbd gekozen?"""
        return self.available and dl.embedded(self.db.settings() if settings is None else settings)

    def state(self) -> dict:
        try:
            data = json.loads((self.root / STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_state(self, state: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        update._put(self.root / STATE, json.dumps(state).encode("utf-8"))

    def program(self, version: str) -> Path:
        return self.root / PROGRAM / version

    def installed(self) -> str:
        """De versie die er staat, of "" als er geen (complete) staat."""
        version = str(self.state().get("version") or "")
        if not _VERSION.fullmatch(version) or not (self.program(version) / EXE).is_file():
            return ""
        return version

    def _ini(self) -> dict:
        """sabnzbd.ini, alleen opnieuw gelezen als het bestand veranderd is. SABnzbd schrijft het eerst leeg en dan
        vol. Wie net dan las, zag geen poort: de app dacht dat SABnzbd uit stond, koos een andere poort en startte er
        een tweede naast (zeldzaam; zo sinds 10.0). Sinds 10.1.1 kijkt de app bij een leeg bestand kort opnieuw,
        hooguit INI_TRIES keer. Blijft het leeg, dan is het leeg, en dat wordt onthouden tot het bestand verandert."""
        ini: dict = {}
        for attempt in range(INI_TRIES):
            try:
                st = self.ini.stat()
            except OSError:
                self._ini_seen = None
                return {}
            seen, had = (st.st_mtime_ns, st.st_size), self._ini_seen
            if had is not None and had[0] == seen:
                return had[1]
            ini = read_ini(self.ini)
            if ini:
                break
            if attempt < INI_TRIES - 1:
                time.sleep(INI_WAIT)
        self._ini_seen = (seen, ini)
        return ini

    def port(self) -> int:
        try:
            port = int((self._ini().get("misc") or {}).get("port") or 0)
        except ValueError:
            port = 0
        return port if 0 < port < 65536 else 0

    def link(self) -> tuple[str, str]:
        """Adres en API-key van de ingebouwde SABnzbd, uit zijn eigen sabnzbd.ini."""
        if not self.installed():
            raise EmbedError(NOT_INSTALLED)
        port, key = self.port(), str((self._ini().get("misc") or {}).get("api_key") or "")
        if not port or not key:
            raise EmbedError(NOT_INSTALLED)
        return f"http://127.0.0.1:{port}", key

    def folder(self) -> str:
        """Waar klare downloads komen (zoals het in sabnzbd.ini staat)."""
        value = str((self._ini().get("misc") or {}).get("complete_dir") or "")
        if not value:
            return ""
        path = Path(value)
        return str(path if path.is_absolute() else self.root / path)

    # --- praten met SABnzbd ---
    def ours(self) -> bool:
        """Is wat er op onze poort luistert onze eigen SABnzbd: SABnzbd.exe uit de map program van deze
        installatie (welke versie maakt niet uit)? Een ander programma dat de poort pakte terwijl SABnzbd uit
        stond, krijgt zo nooit de API-key of je Usenet-gegevens. Vergeleken wordt het bestand zelf, niet hoe het
        pad geschreven is."""
        port = self.port()
        exe = self._owner(port) if port else ""
        if not exe:
            return False
        try:
            return any(os.path.samefile(exe, folder / EXE) for folder in (self.root / PROGRAM).iterdir()
                       if (folder / EXE).is_file())
        except OSError:
            return False

    def listening(self) -> bool:
        """Luistert onze eigen SABnzbd op zijn poort? Zonder hem iets te vragen (zie running)."""
        port = self.port()
        return bool(port and self.installed()) and not port_free(port) and self.ours()

    def check_listener(self) -> None:
        """Vóór er iets met de API-key naar de poort gaat: luistert daar een ander programma, dan niet."""
        port = self.port()
        if port and not port_free(port) and not self.ours():
            raise EmbedError(FOREIGN)

    def _call(self, data: dict, timeout: float = 15) -> dict:
        """Eén aanroep van de API. Altijd als formulier (POST): de API-key en het wachtwoord van je Usenet-server
        staan dan nooit in een adres, dus ook niet in een logboek. Rechtstreeks naar 127.0.0.1, nooit via een
        proxy die op de pc is ingesteld. En alleen naar onze eigen SABnzbd (zie ours)."""
        url, key = self.link()
        self.check_listener()
        if self._client is None:
            self._client = httpx.Client(trust_env=False)
        try:
            r = self._client.post(url + "/api", data={**data, "apikey": key, "output": "json"}, timeout=timeout)
        except httpx.HTTPError as e:
            raise EmbedError(_nl(N_("De ingebouwde SABnzbd geeft geen antwoord ({err})"), err=type(e).__name__)) from None
        if r.status_code != 200:
            raise EmbedError(_nl(N_("SABnzbd gaf een fout (HTTP {status})"), status=r.status_code))
        try:
            out = r.json()
        except ValueError:
            raise EmbedError(_nl(N_("Onverwacht antwoord van SABnzbd (HTTP {status}). Klopt het adres?"),
                                 status=r.status_code)) from None
        if isinstance(out, dict) and out.get("status") is False:
            raise EmbedError("SABnzbd: " + str(out.get("error") or N_("onbekende fout")).replace(key, "***"))
        return out if isinstance(out, dict) else {}

    def ping(self, timeout: float = 3) -> bool:
        """Antwoordt op onze poort onze SABnzbd, met onze API-key? (mode=version zegt dat niet: die antwoordt
        iedereen.)"""
        try:
            return "categories" in self._call({"mode": "get_cats"}, timeout)
        except EmbedError:
            return False

    def running(self) -> bool:
        """Draait onze SABnzbd, en antwoordt hij (één aanroep van zijn API)?"""
        return self.listening() and self.ping()

    # --- starten en stoppen ---
    def _set(self, **kw) -> None:
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def _begin(self, phase: str) -> None:
        with self.lock:
            if self.phase:
                raise EmbedError(BUSY)
            self.phase, self.progress, self.error = phase, 0, ""

    def _prepare_ini(self) -> None:
        if not self.ini.is_file():
            port = next((p for p in range(FIRST_PORT, FIRST_PORT + PORTS) if port_free(p)), FIRST_PORT)
            self.root.mkdir(parents=True, exist_ok=True)
            text = new_ini(port, self.language, self._downloads() / "Spotvervanger")
            update._put(self.ini, text.encode("utf-8"))
            self._ini_seen = None

    def _pick_port(self) -> int:
        """De poort uit sabnzbd.ini, of een andere als daar intussen iets anders op luistert (SABnzbd zou anders
        met een fout stoppen)."""
        port = self.port()
        for _ in range(8):  # net gestopt: Windows geeft de poort soms een tel later vrij
            if port and port_free(port):
                return port
            time.sleep(0.25)
        for cand in range(FIRST_PORT, FIRST_PORT + PORTS):
            if cand != port and port_free(cand):
                set_port(self.ini, cand)
                self._ini_seen = None
                log.info(tr("Poort {old} is bezet; de ingebouwde SABnzbd gebruikt nu poort {new}", old=port, new=cand))
                return cand
        raise EmbedError(_nl(N_("De ingebouwde SABnzbd start niet: geen vrije poort gevonden tussen {a} en {b}."),
                             a=FIRST_PORT, b=FIRST_PORT + PORTS - 1))

    def start(self, wait: float | None = None) -> None:
        """Zorgt dat de ingebouwde SABnzbd draait en je Usenet-gegevens heeft. Draait hij al, dan neemt de app
        hem over."""
        wait = START_WAIT if wait is None else wait
        version = self.installed()
        if not version:
            raise EmbedError(NOT_INSTALLED)
        with self._proc_lock:
            self._prepare_ini()
            if not self.running():
                if self.listening():
                    # Onze SABnzbd luistert wel, maar antwoordt (nog) niet: wachten, geen tweede ernaast starten
                    self._wait_up(wait)
                else:
                    self._pick_port()
                    log.info(tr("De ingebouwde SABnzbd {v} starten...", v=version))
                    try:
                        self._proc = self._launch(self.program(version) / EXE, self.ini)
                    except OSError as e:
                        raise EmbedError(_nl(N_("De ingebouwde SABnzbd start niet: {err}"), err=str(e))) from None
                    self._wait_up(wait)
            self.configure()

    def _wait_up(self, wait: float) -> None:
        deadline = time.monotonic() + wait
        while True:
            if self.running():
                return
            code = self._proc.poll() if self._proc is not None else None
            if code is not None and not self.listening():
                break  # al gestopt, en op de poort luistert niets (of iets anders dan onze SABnzbd)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.4)
        raise EmbedError(_nl(N_("De ingebouwde SABnzbd start niet. In {path} staat wat er misging."),
                             path=str(self.root / "logs" / "sabnzbd.log")))

    def stop(self, wait: float | None = None) -> bool:
        """Netjes stoppen via de API van SABnzbd. True als hij daarna niet meer draait."""
        wait = STOP_WAIT if wait is None else wait
        with self._proc_lock:
            if not self.listening():
                return True
            log.info(tr("De ingebouwde SABnzbd stoppen..."))
            try:
                self._call({"mode": "shutdown"}, timeout=5)
            except EmbedError:
                pass
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                gone = self._proc is None or self._proc.poll() is not None
                if gone and not self.listening():
                    self._proc = None
                    return True
                time.sleep(0.3)
            return not self.listening()

    def ask_to_stop(self) -> None:
        """Alleen vragen te stoppen, zonder te wachten (het venster wordt gesloten en Windows wacht niet)."""
        try:
            if self.listening():
                self._call({"mode": "shutdown"}, timeout=3)
        except EmbedError:
            pass

    def configure(self) -> None:
        """Je Usenet-gegevens aan SABnzbd geven, alleen als ze er nog niet zo staan, en de categorieën aanmaken die
        je bij Instellingen hebt ingevuld en die SABnzbd nog niet kent. Wat je verder zelf in SABnzbd instelt,
        blijft zoals het is."""
        with self._config_lock:
            settings = self.db.settings()
            want = server_of(settings)
            self._ini_seen = None
            ini = self._ini()
            have = (ini.get("servers") or {}).get(SERVER)
            if want and not same_server(have, want):
                data = {"mode": "set_config", "section": "servers", "name": SERVER, **want}
                if not isinstance(have, dict):
                    data.update(connections=CONNECTIONS, displayname="Spotvervanger", enable=1)
                self._call(data)
                log.info(tr("De ingebouwde SABnzbd gebruikt nu Usenet-server {host}", host=want["host"]))
            self._categories(settings, ini)
            self._ini_seen = None

    def _categories(self, settings: dict, ini: dict) -> None:
        """Een ingevulde categorie die SABnzbd nog niet kent, aanmaken met een eigen map (onder de map voor klare
        downloads). Staan ze allemaal al in sabnzbd.ini, dan hoort SABnzbd niets. Vóór er iets wordt aangemaakt,
        zegt SABnzbd zelf welke categorieën hij heeft: een categorie die er al is, verandert de app nooit."""
        known = {str(name).lower() for name in (ini.get("categories") or {})}
        missing = [name for name in dl.category_names(settings, dl.SABNZBD)
                   if name.lower() not in known and creatable(name)]
        if not missing:
            return
        have = [str(c).lower() for c in self._call({"mode": "get_cats"}).get("categories") or []]
        for name in missing:
            if name.lower() in have:
                continue
            self._call({"mode": "set_config", "section": "categories", "keyword": name.lower(), "dir": name,
                        "order": len(have)})
            have.append(name.lower())
            log.info(tr("De ingebouwde SABnzbd heeft nu de categorie {name}, met een eigen map", name=name))

    # --- vanuit de app ---
    def ensure(self) -> None:
        """Vóór het versturen van een spot: staat hij uit, dan nu starten."""
        with self.lock:
            phase = self.phase
        if phase in ("download", "unpack", "remove"):
            raise EmbedError(BUSY)
        self.start()

    def waiting_text(self) -> str:
        """Voor de wachtrij bovenin, zolang de ingebouwde SABnzbd niet antwoordt."""
        if not self.installed():
            return NOT_INSTALLED
        with self.lock:
            phase = self.phase
        return STARTING if phase in ("download", "unpack", "start") else STOPPED

    def _run(self, phase: str, work, name: str) -> None:
        """Iets wat even duurt, op de achtergrond; het paneel bij Instellingen volgt phase, progress en error."""
        self._begin(phase)

        def job():
            try:
                work()
                self._set(phase="", progress=0)
            except Exception as e:  # noqa: BLE001
                text = str(e) if isinstance(e, SabError) else _nl(N_("Dat is niet gelukt: {err}"),
                                                                  err=f"{type(e).__name__}: {e}")
                log.warning("Ingebouwde SABnzbd: %s", text)
                self._set(phase="", progress=0, error=text)
        threading.Thread(target=job, daemon=True, name=name).start()

    def _get(self) -> None:
        """De vastgelegde versie ophalen en uitpakken naar program\\<versie> (als die er nog niet staat)."""
        pin = self.pinned
        target = self.program(pin["version"])
        if (target / EXE).is_file():
            return
        work = self.root / WORK
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            zpath = work / pin["file"]
            log.info(tr("SABnzbd {v} ophalen...", v=pin["version"]))
            self._fetch(SOURCE + pin["version"] + "/" + pin["file"], zpath, pin["size"], pin["sha256"],
                        lambda done, total: self._set(progress=int(done * 100 / max(total, 1))))
            self._set(phase="unpack", progress=100)
            shutil.rmtree(target, ignore_errors=True)   # een halve van een eerdere poging
            fresh = work / "program"
            extract(zpath, fresh)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(fresh, target)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def install(self, language: str = "nl") -> None:
        """Ophalen (als hij er nog niet staat), instellen, kiezen als downloadprogramma en starten."""
        if not self.available:
            raise EmbedError(N_("De ingebouwde SABnzbd is er alleen onder Windows."))
        self.language = language

        def work():
            self._get()
            state = self.state()
            state["version"] = self.pinned["version"]
            self._save_state(state)
            self.db.save_settings({"download_client": dl.SABNZBD, "sab_embedded": True})
            self._set(phase="start")
            self.start()
            log.info(tr("De ingebouwde SABnzbd {v} draait", v=self.pinned["version"]))
        self._run("download", work, "sabnzbd-ophalen")

    def upgrade(self) -> None:
        """Naar de versie die bij deze Spotvervanger hoort. Start die niet, dan terug naar de vorige."""
        old, new = self.installed(), self.pinned["version"]
        if not old or old == new:
            raise EmbedError(N_("Er is geen nieuwere SABnzbd"))

        def work():
            self._get()
            self._set(phase="start")
            if not self.stop():
                raise EmbedError(N_("De ingebouwde SABnzbd stopt niet. Sluit SABnzbd.exe via Taakbeheer en probeer "
                                    "het opnieuw."))
            state = self.state()
            self._save_state({**state, "version": new})
            try:
                self.start()
            except EmbedError:
                self.stop()
                self._save_state({**state, "version": old})
                shutil.rmtree(self.program(new), ignore_errors=True)
                try:
                    self.start()
                except EmbedError:
                    pass
                raise
            shutil.rmtree(self.program(old), ignore_errors=True)
            log.info(tr("De ingebouwde SABnzbd is bijgewerkt naar {v}", v=new))
        self._run("download", work, "sabnzbd-bijwerken")

    def start_now(self) -> None:
        if not self.installed():
            raise EmbedError(NOT_INSTALLED)
        self._run("start", self.start, "sabnzbd-starten")

    def stop_now(self) -> None:
        def work():
            if not self.stop():
                raise EmbedError(N_("De ingebouwde SABnzbd stopt niet. Sluit SABnzbd.exe via Taakbeheer en probeer "
                                    "het opnieuw."))
        self._run("stop", work, "sabnzbd-stoppen")

    def remove(self) -> None:
        """Stoppen en alles van de ingebouwde SABnzbd weghalen: het programma, zijn instellingen, wachtrij en
        geschiedenis. Je downloads blijven staan, en je eigen instellingen voor een losse SABnzbd ook."""
        def work():
            if not self.stop():
                raise EmbedError(N_("De ingebouwde SABnzbd stopt niet. Sluit SABnzbd.exe via Taakbeheer en probeer "
                                    "het opnieuw."))
            self.db.save_settings({"sab_embedded": False})
            for name in OWN:
                path = self.root / name
                for attempt in range(40):  # SABnzbd.exe is nog even bezig met afsluiten
                    try:
                        if path.is_dir():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        break
                    except FileNotFoundError:
                        break
                    except OSError as e:
                        if attempt == 39:
                            raise EmbedError(_nl(N_("SABnzbd verwijderen mislukt: {err}"), err=str(e))) from None
                        time.sleep(0.5)
            try:
                self.root.rmdir()  # alleen als er verder niets in staat
            except OSError:
                pass
            self._ini_seen = None
            log.info(tr("De ingebouwde SABnzbd is verwijderd"))
        self._run("remove", work, "sabnzbd-verwijderen")

    def settings_changed(self, old: dict, new: dict) -> None:
        """Na Opslaan bij Instellingen: aangezet (dan starten), uitgezet (dan stoppen), of andere Usenet-gegevens
        of categorieën (dan doorgeven). Op de achtergrond: Opslaan wacht er niet op."""
        was, now = self.enabled(old), self.enabled(new)
        if not self.installed() or (not was and not now):
            return
        if was and not now:
            work = self.stop
        elif not was:
            work = self.start
        elif (server_of(old) != server_of(new)
              or dl.category_names(old, dl.SABNZBD) != dl.category_names(new, dl.SABNZBD)):
            work = lambda: self.configure() if self.running() else None  # noqa: E731
        else:
            return
        threading.Thread(target=self._quiet, args=(work,), daemon=True, name="sabnzbd-instellingen").start()

    def _quiet(self, work) -> None:
        try:
            work()
            self._set(error="")
        except SabError as e:
            log.warning("Ingebouwde SABnzbd: %s", e)
            self._set(error=str(e))
        except Exception:  # noqa: BLE001
            log.exception("Ingebouwde SABnzbd")

    def app_started(self) -> None:
        """De app is gestart: de ingebouwde SABnzbd ook (op de achtergrond), als die gekozen is en er staat."""
        if not self.available:
            return
        if self._console is None:  # ook als hij er nog niet staat: je kunt hem straks ophalen en dan het venster sluiten
            self._console = ConsoleClose(self._closing)
            self._console.install()
        if not self.enabled() or not self.installed():
            return

        def work():
            try:
                self._begin("start")
            except EmbedError:
                return
            try:
                self._quiet(self.start)
            finally:
                self._set(phase="", progress=0)
        threading.Thread(target=work, daemon=True, name="sabnzbd-starten").start()

    def keep(self) -> bool:
        return bool(self.db.settings().get("sab_embedded_keep"))

    def _closing(self) -> None:
        if self.enabled() and self.installed() and not self.keep():
            self.ask_to_stop()

    def app_stopping(self, restart: bool = False) -> None:
        """De app stopt. De ingebouwde SABnzbd stopt mee, behalve als de app alleen opnieuw start (bijwerken) of
        als je hebt gekozen dat hij mag doordraaien. Start hierna een oudere versie die hem niet kent (teruggaan
        naar de vorige), dan stopt hij wel: die versie zou hem laten draaien zonder dat je het ziet."""
        if self._console is not None:
            self._console.remove()
            self._console = None
        if not self.available or not self.installed():
            return
        if restart and next_knows_embed():
            return
        try:
            if self.enabled() and not self.keep():
                self.stop(wait=10)
        except Exception:  # noqa: BLE001 - de app stopt hoe dan ook
            log.exception("Ingebouwde SABnzbd stoppen")
        if self._client is not None:
            self._client.close()
            self._client = None

    def update_ready(self, settings: dict | None = None) -> bool:
        """Hoort er bij deze Spotvervanger een andere SABnzbd dan die er staat? Voor het merkje in het menu."""
        installed = self.installed() if self.enabled(settings) else ""
        return bool(installed) and installed != self.pinned["version"]

    def status(self, manage: bool, local: bool) -> dict:
        """Voor het scherm Downloads en het paneel bij Instellingen. manage: mag dit verzoek ophalen, bijwerken en verwijderen (de pc zelf,
        of ingelogd met een wachtwoord). local: de pc zelf (alleen daar werkt de link naar SABnzbd)."""
        if not self.available:
            return {"available": False}
        with self.lock:
            phase, progress, error = self.phase, self.progress, self.error
        installed = self.installed()
        running = bool(installed) and phase not in ("download", "unpack", "remove") and self.running()
        out = {
            "available": True, "enabled": self.enabled(), "installed": installed, "pinned": self.pinned["version"],
            "size": self.pinned["size"], "update": bool(installed) and installed != self.pinned["version"],
            "running": running, "phase": phase, "progress": progress, "error": error, "can_manage": manage,
            "local": local, "server": server_of(self.db.settings()) is not None, "keep": self.keep(),
            "folder": self.folder() if installed else "", "url": "",
        }
        if installed and local and self.port():
            out["url"] = f"http://127.0.0.1:{self.port()}"
        return out
