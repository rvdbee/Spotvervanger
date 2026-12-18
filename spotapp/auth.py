"""Beveiliging van de webinterface (vanaf 9.3b2): wachtwoord, sessies, CSRF en bescherming tegen raden.

Uitgangspunten
- Op de pc zelf (127.0.0.1) blijft alles zoals het was: geen wachtwoord, tenzij je dat zelf aanzet.
- Via het netwerk (telefoon, laptop, een reverse proxy, later Docker) vraagt de app standaard om het wachtwoord.
  Is er nog geen wachtwoord, dan krijgt het netwerk geen toegang tot je er op de pc een instelt. Uitzetten kan,
  maar alleen na een duidelijke waarschuwing. Verplicht is het dus nergens.
- Alles staat in een eigen bestand, data/auth.db, los van de spotdatabase: het wachtwoord alleen als
  Argon2id-hash, een sessie alleen als SHA-256 van het cookie. Wachtwoord vergeten: op de pc zelf een nieuw
  instellen (als daar geen wachtwoord gevraagd wordt), of één keer starten met --reset-password.
- Geen gebruikersnamen: één wachtwoord voor de hele app.
- In Docker (sinds 9.4) is er geen 'pc zelf' (zie runtime.local_pc): alles geldt als netwerk. Het eerste wachtwoord
  stel je in via een eenmalige instellink in het log van de container, met --set-password of met een Docker secret
  (SPOTAPP_PASSWORD_FILE).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import math
import secrets
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

from . import runtime
from .i18n import N_

try:  # argon2-cffi (requirements.txt). Ontbreekt het (oude .venv bij de broncode), dan kan er geen wachtwoord op.
    from argon2 import PasswordHasher, Type
    from argon2.exceptions import InvalidHashError, VerificationError
    # Argon2id met de aanbevolen instelling uit RFC 9106 voor weinig geheugen: 64 MiB, 3 rondes, 4 sporen.
    # Vast vastgelegd (niet de standaard van het pakket), zodat een nieuwe versie van argon2-cffi niets verandert.
    # Kost op een gewone pc zo'n 0,06 seconde per poging; check_needs_rehash werkt oudere hashes bij.
    HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)
except ImportError:  # pragma: no cover - alleen bij een onvolledige installatie
    HASHER = None

log = logging.getLogger("spotapp")

COOKIE = "spotvervanger_session"
SESSION_DAYS = 30                    # hoe lang een sessie hooguit geldt (ook als je de app blijft gebruiken)
MAX_SESSIONS = 50                    # daarboven valt de langst niet gebruikte af
IDLE_CHOICES = (0, 15, 60, 480, 1440, 10080)  # automatisch uitloggen na zoveel minuten niet gebruikt; 0 = nooit
TOUCH_EVERY = 60                     # 'laatst gebruikt' hooguit eens per minuut opslaan
MIN_LEN, MAX_LEN = 8, 1024
# Raden afremmen: per adres (IPv6 per /64) FREE_FAILS mislukte pogingen zonder wachten, daarna steeds twee keer zo
# lang wachten (1 minuut, 2, 4, ... tot een uur). Mislukte pogingen tellen een dag mee (een gelukte wist ze): wie
# blijft raden, komt zo op hooguit één poging per uur. Over alle netwerkadressen samen hooguit GLOBAL_FAILS per uur,
# tegen raden vanaf veel adressen tegelijk. Op de pc zelf geldt die laatste grens niet, zodat iemand die van buiten
# raadt jou op je eigen pc niet buitensluit.
FREE_FAILS = 5
FIRST_WAIT, MAX_WAIT = 60, 3600
WINDOW = 86400
GLOBAL_FAILS = 100
GLOBAL_WINDOW = 3600
MAX_TRACKED = 10_000                 # zoveel adressen onthouden (geheugen begrenzen)
VERIFY_SLOTS = 2                     # zoveel wachtwoordcontroles tegelijk (elk 64 MiB geheugen)
SETUP_SECONDS = 3600                 # zo lang werkt een instellink (Docker), en maar één keer
# Headers die een reverse proxy meestuurt. Een browser stuurt ze zelf nooit: wie ze meestuurt, komt via de proxy
# (of doet alsof) en geldt als netwerk, ook al komt het verzoek van 127.0.0.1.
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host", "x-forwarded-proto")

# Wachtwoorden die als eerste geprobeerd worden. Niet volledig (dat kan geen lijst zijn), wel de ergste.
COMMON = {
    "12345678", "123456789", "1234567890", "password", "password1", "password123", "wachtwoord", "wachtwoord1",
    "qwertyuiop", "qwerty123", "qwertyui", "11111111", "00000000", "87654321", "abcd1234", "iloveyou",
    "welkom01", "welkom123", "welcome1", "welcome123", "sunshine", "princess", "football", "letmein1",
    "admin123", "administrator", "spotvervanger", "spotnet1", "spotnet123", "usenet123", "sabnzbd1",
}

DEFAULTS = {
    "password": "",       # Argon2id-hash, of leeg: geen wachtwoord
    "ask_local": False,   # ook op de pc zelf (127.0.0.1) om het wachtwoord vragen
    "ask_network": True,  # via het netwerk om het wachtwoord vragen (uitzetten alleen na een waarschuwing)
    "idle_min": 0,        # automatisch uitloggen na zoveel minuten niet gebruikt; 0 = nooit
    "https": False,       # HTTPS gebruiken (na herstart; zie tlscert.py)
    "network": False,     # ook bereikbaar vanaf andere apparaten (0.0.0.0; na herstart; --host gaat voor; 9.3b9)
    "https_self": {},     # gegevens van het certificaat dat de app zelf maakte (tlscert.ensure)
    "setup": {},          # instellink voor het eerste wachtwoord (Docker): SHA-256 van de code en tot wanneer
}


class AuthError(Exception):
    """Een Nederlandse melding (vertaald in de API) met de HTTP-status; bij 'te vaak' ook het aantal seconden."""

    def __init__(self, message: str, status: int = 400, wait: int = 0):
        super().__init__(message)
        self.status, self.wait = status, wait


def available() -> bool:
    return HASHER is not None


def normalize(password: str) -> str:
    """Hetzelfde wachtwoord moet op elk apparaat hetzelfde zijn, ook als een telefoon é anders codeert."""
    return unicodedata.normalize("NFC", password or "")


def password_problem(password: str) -> str | None:
    """Reden om een nieuw wachtwoord te weigeren, of None. Lang is belangrijker dan ingewikkeld."""
    pw = normalize(password)
    if len(pw) < MIN_LEN:
        return N_("Kies een wachtwoord van minstens 8 tekens")
    if len(pw) > MAX_LEN:
        return N_("Dat wachtwoord is te lang")
    if pw.strip() != pw:
        return N_("Een wachtwoord mag niet met een spatie beginnen of eindigen")
    if pw.lower() in COMMON or len(set(pw)) <= 2:
        return N_("Dit wachtwoord is te makkelijk te raden. Kies een ander, bijvoorbeeld een paar losse woorden")
    return None


def ip_of(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address((host or "").split("%")[0])
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def from_this_pc(client_host: str, headers) -> bool:
    """Komt het verzoek van de pc zelf? Alleen 127.0.0.1/::1, en niet via een reverse proxy (zie PROXY_HEADERS).
    Uvicorn zet het adres bij een proxy op 127.0.0.1 al om naar dat van de echte bezoeker (X-Forwarded-For).
    In Docker nooit (zie runtime.local_pc)."""
    if not runtime.local_pc():
        return False
    ip = ip_of(client_host)
    if ip is None or not ip.is_loopback:
        return False
    return not any(h in headers for h in PROXY_HEADERS)


def client_key(client_host: str, here: bool) -> str:
    """Waarop mislukte pogingen geteld worden: het adres, bij IPv6 de /64 (één aansluiting heeft er miljarden)."""
    if here:
        return "pc"
    ip = ip_of(client_host)
    if ip is None:
        return "?" + (client_host or "")[:60]
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _sid(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class Auth:
    """Instellingen, wachtwoord en sessies in data/auth.db. Eén object per app; veilig vanuit meerdere threads."""

    def __init__(self, data_dir: str | Path, clock=time.time):
        self.path = Path(data_dir) / "auth.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self._lock = threading.RLock()
        self._slots = threading.BoundedSemaphore(VERIFY_SLOTS)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        try:  # alleen voor jezelf leesbaar (Linux, later Docker); onder Windows regelt de map dat
            self.path.chmod(0o600)
        except OSError:
            pass
        with self._lock, self._conn as c:
            c.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, created INTEGER, seen INTEGER)")
            if not c.execute("SELECT 1 FROM config WHERE key='secret'").fetchone():
                c.execute("INSERT INTO config VALUES ('secret', ?)", (json.dumps(secrets.token_hex(32)),))
        self._fails: dict[str, list[float]] = {}
        self._all_fails: list[float] = []
        self._version = None
        self._checked = 0.0
        self._load()

    # --- opslag ---
    def _load(self):
        with self._lock:
            cfg = dict(DEFAULTS)
            for key, value in self._conn.execute("SELECT key, value FROM config"):
                try:
                    cfg[key] = json.loads(value)
                except ValueError:
                    pass
            self.cfg = cfg
            self.secret = bytes.fromhex(cfg["secret"])
            self.sessions = {sid: {"created": created, "seen": seen, "stored": seen}
                             for sid, created, seen in self._conn.execute("SELECT id, created, seen FROM sessions")}
            self._version = self._conn.execute("PRAGMA data_version").fetchone()[0]

    def refresh(self):
        """Gewijzigd door een ander proces (python -m spotapp --reset-password terwijl de app draait)? Dan opnieuw
        inlezen. Hooguit eens per seconde gekeken; kost dan een paar microseconden."""
        now = time.monotonic()
        if now - self._checked < 1:
            return
        with self._lock:
            self._checked = now
            if self._conn.execute("PRAGMA data_version").fetchone()[0] != self._version:
                self._load()

    def _save(self, **values):
        with self._lock, self._conn as c:
            for k, v in values.items():
                c.execute("INSERT OR REPLACE INTO config(key, value) VALUES (?, ?)", (k, json.dumps(v)))
                self.cfg[k] = v

    def close(self):
        with self._lock:
            self._conn.close()

    # --- instellingen ---
    @property
    def has_password(self) -> bool:
        return bool(self.cfg["password"])

    @property
    def ask_local(self) -> bool:
        return bool(self.cfg["ask_local"]) and self.has_password

    @property
    def ask_network(self) -> bool:
        return bool(self.cfg["ask_network"])

    @property
    def idle_min(self) -> int:
        v = self.cfg["idle_min"]
        return v if v in IDLE_CHOICES else 0

    @property
    def https(self) -> bool:
        return bool(self.cfg["https"])

    @property
    def network(self) -> bool:
        return bool(self.cfg["network"])

    def remember_cert(self, info: dict):
        """Welk certificaat de app zelf maakte (tlscert.ensure): alleen dat vervangt hij later zelf."""
        self._save(https_self=info)

    def required(self, here: bool) -> bool:
        """Moet dit verzoek ingelogd zijn? Via het netwerk ook als er nog geen wachtwoord is: dan kan inloggen
        niet en blijft het netwerk dicht tot er een wachtwoord is (of tot je dat bewust uitzet)."""
        return self.ask_local if here else self.ask_network

    # --- wachtwoord ---
    def _hash(self, password: str) -> str:
        if HASHER is None:
            raise AuthError(N_("Er kan geen wachtwoord worden ingesteld: het pakket argon2-cffi ontbreekt. "
                               "Installeer de pakketten opnieuw (pip install -r requirements.txt)."), 500)
        return HASHER.hash(normalize(password))

    def _matches(self, password: str) -> bool:
        stored = self.cfg["password"]
        if not stored or HASHER is None or not password or len(password) > MAX_LEN * 4:
            return False
        if not self._slots.acquire(timeout=15):  # niet tientallen controles van 64 MiB tegelijk
            raise AuthError(N_("Even te druk, probeer het zo nog eens"), 503)
        try:
            HASHER.verify(stored, normalize(password))
        except (VerificationError, InvalidHashError):
            return False
        finally:
            self._slots.release()
        if HASHER.check_needs_rehash(stored):
            self._save(password=HASHER.hash(normalize(password)))
        return True

    def set_password(self, password: str) -> None:
        problem = password_problem(password)
        if problem:
            raise AuthError(problem)
        self._save(password=self._hash(password), setup={})

    def sync_password(self, password: str) -> bool:
        """Het wachtwoord uit een bestand (SPOTAPP_PASSWORD_FILE, een Docker secret): instellen als het nog niet
        klopt, en dan iedereen uitloggen. Geeft True als het gewijzigd is. Alleen de hash wordt bewaard."""
        password = password.rstrip("\r\n")
        if self._matches(password):
            return False
        self.set_password(password)
        self.end_all()
        return True

    # --- eerste wachtwoord via een instellink (Docker) ---
    def new_setup_link(self) -> str:
        """Een nieuwe eenmalige code voor /login#setup=<code>, een uur geldig; een eerdere vervalt. Alleen de
        SHA-256 wordt bewaard, net als bij sessies."""
        token = secrets.token_urlsafe(24)
        self._save(setup={"hash": _sid(token), "until": int(self.clock()) + SETUP_SECONDS})
        return token

    @property
    def setup_pending(self) -> bool:
        s = self.cfg.get("setup") or {}
        return not self.has_password and bool(s.get("hash")) and s.get("until", 0) > self.clock()

    def use_setup_link(self, token: str, password: str, key: str) -> None:
        """Het eerste wachtwoord instellen met de code uit de instellink. Daarna werkt de link niet meer."""
        if self.has_password:
            raise AuthError(N_("Er is al een wachtwoord ingesteld"), 409)
        started = self._attempt(key, network=True)
        s = self.cfg.get("setup") or {}
        if not (token and len(token) < 200 and s.get("hash") and s.get("until", 0) > self.clock()
                and hmac.compare_digest(_sid(token), s["hash"])):
            raise AuthError(N_("Deze instellink klopt niet of is verlopen. Herstart de container: in het log staat "
                               "dan een nieuwe."), 403)
        self._succeeded(key, True, started)  # de code klopt: een te zwak wachtwoord telt niet als raden
        problem = password_problem(password)
        if problem:
            raise AuthError(problem)
        self._save(password=self._hash(password), setup={})
        self.end_all()

    def remove_password(self) -> None:
        self._save(password="", ask_local=False)
        self.end_all()

    # --- raden afremmen ---
    def _recent(self, key: str, now: float) -> list[float]:
        fails = [t for t in self._fails.get(key, ()) if t > now - WINDOW]
        if fails:
            self._fails[key] = fails
        else:
            self._fails.pop(key, None)
        return fails

    def wait_for(self, key: str, network: bool) -> int:
        """Zoveel seconden moet dit adres nog wachten voordat het weer mag proberen (0 = nu)."""
        with self._lock:
            now = self.clock()
            fails = self._recent(key, now)
            wait = 0.0
            if len(fails) >= FREE_FAILS:
                wait = fails[-1] + min(FIRST_WAIT * 2 ** (len(fails) - FREE_FAILS), MAX_WAIT) - now
            if network:
                self._all_fails = [t for t in self._all_fails if t > now - GLOBAL_WINDOW]
                if len(self._all_fails) >= GLOBAL_FAILS:
                    wait = max(wait, self._all_fails[-GLOBAL_FAILS] + GLOBAL_WINDOW - now)
            return max(0, math.ceil(wait))

    def _attempt(self, key: str, network: bool) -> float:
        """Een poging begint: eerst als mislukt geteld (ook gelijktijdige pogingen tellen zo meteen mee)."""
        with self._lock:
            wait = self.wait_for(key, network)
            if wait:
                raise AuthError(N_("Te veel mislukte pogingen. Probeer het over {n} seconden opnieuw."), 429, wait)
            now = self.clock()
            if key not in self._fails and len(self._fails) >= MAX_TRACKED:
                oldest = min(self._fails, key=lambda k: self._fails[k][-1])
                self._fails.pop(oldest)
            self._fails.setdefault(key, []).append(now)
            del self._fails[key][:-50]
            if network:
                self._all_fails.append(now)
                del self._all_fails[:-GLOBAL_FAILS * 2]
            return now

    def _succeeded(self, key: str, network: bool, started: float):
        with self._lock:
            self._fails.pop(key, None)
            if network and started in self._all_fails:
                self._all_fails.remove(started)

    def check(self, password: str, key: str, network: bool) -> None:
        """Het wachtwoord controleren, met afremmen bij raden. AuthError als het niet klopt of te vaak."""
        if not self.has_password:
            raise AuthError(N_("Er is nog geen wachtwoord ingesteld"), 409)
        started = self._attempt(key, network)
        if not self._matches(password):
            raise AuthError(N_("Onjuist wachtwoord"), 401)
        self._succeeded(key, network, started)

    # --- sessies ---
    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = int(self.clock())
        with self._lock, self._conn as c:
            sid = _sid(token)
            c.execute("INSERT INTO sessions(id, created, seen) VALUES (?, ?, ?)", (sid, now, now))
            self.sessions[sid] = {"created": now, "seen": now, "stored": now}
            if len(self.sessions) > MAX_SESSIONS:
                for old in sorted(self.sessions, key=lambda s: self.sessions[s]["seen"])[:-MAX_SESSIONS]:
                    self._drop(old)
        return token

    def _drop(self, sid: str):
        with self._lock, self._conn as c:
            self.sessions.pop(sid, None)
            c.execute("DELETE FROM sessions WHERE id=?", (sid,))

    def session(self, token: str | None, touch: bool = True) -> str | None:
        """De sessie bij een cookie, of None als die niet (meer) geldt. 'touch': dit verzoek telt als gebruik
        (het automatisch verversen van de pagina niet, anders zou automatisch uitloggen nooit gebeuren)."""
        if not token or len(token) > 200:
            return None
        sid = _sid(token)
        with self._lock:
            s = self.sessions.get(sid)
            if s is None:
                return None
            now = int(self.clock())
            idle = self.idle_min
            if now - s["created"] > SESSION_DAYS * 86400 or (idle and now - s["seen"] > idle * 60):
                self._drop(sid)
                return None
            if touch:
                s["seen"] = now
                if now - s["stored"] >= TOUCH_EVERY:
                    try:
                        with self._conn as c:
                            c.execute("UPDATE sessions SET seen=? WHERE id=?", (now, sid))
                        s["stored"] = now
                    except sqlite3.OperationalError:
                        pass  # even bezet: de volgende keer
            return sid

    def end(self, token: str | None):
        if token:
            self._drop(_sid(token))

    def end_all(self, keep: str | None = None):
        """Alle sessies beëindigen (behalve 'keep', de sessie van wie het wachtwoord net wijzigde)."""
        with self._lock:
            for sid in list(self.sessions):
                if sid != keep:
                    self._drop(sid)

    def csrf(self, sid: str | None) -> str:
        """Het CSRF-token voor deze sessie (of voor wie niet ingelogd is). Een andere website kan het niet lezen,
        en zonder dat token weigert de app elke wijziging (zie app.py)."""
        return hmac.new(self.secret, b"csrf:" + (sid or "-").encode(), hashlib.sha256).hexdigest()

    def csrf_ok(self, sid: str | None, value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(self.csrf(sid), value)

    # --- wijzigen vanuit Instellingen > Beveiliging ---
    def update(self, changes: dict, current: str, trusted: bool, key: str, network: bool,
               keep: str | None) -> tuple[bool, bool]:
        """Beveiligingsinstellingen wijzigen. Voor alles wat de beveiliging zwakker maakt of het wachtwoord raakt,
        is het huidige wachtwoord nodig, behalve op de pc zelf als daar geen wachtwoord gevraagd wordt ('trusted':
        zo stel je een vergeten wachtwoord opnieuw in). Geeft (wachtwoord gewijzigd of gewist, huidig wachtwoord
        nagekeken en goed)."""
        new_pw = changes.get("password") or ""
        remove = bool(changes.get("remove"))
        weaker = (remove or bool(new_pw)
                  or (changes.get("network") is True and not self.network)
                  or (changes.get("ask_network") is False and self.ask_network)
                  or (changes.get("ask_local") is False and self.ask_local)
                  or (changes.get("https") is False and self.https)
                  or ("idle_min" in changes and _idle_longer(changes["idle_min"], self.idle_min)))
        if new_pw:
            problem = password_problem(new_pw)
            if problem:
                raise AuthError(problem)
            if HASHER is None:
                self._hash(new_pw)  # meldt wat er ontbreekt
        if "network" in changes and network:  # zoals bijwerken: alleen op de pc zelf
            raise AuthError(N_("Dit kan alleen op de pc waar Spotvervanger draait (via 127.0.0.1)"), 403)
        if new_pw and not self.has_password and network:
            # Het eerste wachtwoord: op de pc zelf, of in Docker met --set-password (of de instellink)
            raise AuthError(N_("Het eerste wachtwoord stel je in met: docker exec -it spotvervanger spotvervanger "
                               "--set-password") if runtime.docker()
                            else N_("Het eerste wachtwoord stel je in op de pc waar Spotvervanger draait "
                                    "(via 127.0.0.1)"), 403)
        if changes.get("ask_network") is False and self.ask_network and not changes.get("confirm"):
            raise AuthError(N_("Bevestig eerst dat je het risico begrijpt"))
        if changes.get("ask_local") and not (new_pw or (self.has_password and not remove)):
            raise AuthError(N_("Stel eerst een wachtwoord in"))
        if "idle_min" in changes and changes["idle_min"] not in IDLE_CHOICES:
            raise AuthError(N_("Ongeldige keuze"))
        checked = False
        if weaker and self.has_password and not trusted:
            if not current:
                raise AuthError(N_("Vul je huidige wachtwoord in"), 403)
            try:
                self.check(current, key, network)
            except AuthError as e:
                if e.status == 401:
                    raise AuthError(N_("Je huidige wachtwoord klopt niet"), 403) from None
                raise
            checked = True
        out = {k: changes[k] for k in ("ask_network", "ask_local", "idle_min", "https", "network") if k in changes}
        if remove:
            out.update(password="", ask_local=False)
        elif new_pw:
            out["password"] = self._hash(new_pw)
        self._save(**out)
        if remove or new_pw:
            self.end_all(keep=None if remove else keep)
            return True, checked
        return False, checked


def _idle_longer(new, current: int) -> bool:
    """Langer ingelogd blijven dan nu (0 = nooit automatisch uitloggen)?"""
    if new not in IDLE_CHOICES or new == current:
        return False
    return new == 0 or (current != 0 and new > current)


def selftest() -> None:
    """Voor python -m spotapp --selftest: werkt Argon2 met deze Python? (Een snelle hash met weinig geheugen.)"""
    if HASHER is None:
        raise RuntimeError("argon2-cffi ontbreekt")
    quick = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1, type=Type.ID)
    quick.verify(quick.hash("selftest"), "selftest")
