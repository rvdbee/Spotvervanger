"""Zoeken in omschrijvingen (sinds 9.3b1): een aparte zoekdatabase met de omschrijvingen van spots.

Standaard uit; aan te zetten in Instellingen. Opzet:
- Eigen bestand data/descriptions.db, los van de gewone database (spots.db). Die wordt hiervoor niet aangepast:
  het ophaalproces opent spots.db alleen om te lezen. Wissen = dit ene bestand weg; uit de gewone database
  verdwijnt dan niets.
- Een FTS5-zoekindex zonder eigen kopie van de tekst (contentless, met contentless_delete=1 om spots er weer uit
  te kunnen halen), accentongevoelig (unicode61 remove_diacritics 2) en met detail=none: klein, en zoeken op
  hele woorden en op het begin van een woord (seizoen*) gaat snel. Per spot staan titel, afzender, tag en
  omschrijving erin, zodat "naam + woord uit de omschrijving" ook vindt. De rij heeft het id van de spot
  (chronologisch), dus "nieuwste eerst" is gewoon achteruit lezen, net als bij de gewone zoekindex.
- Tabel done: welke spots verwerkt zijn (in de index, niet meer bij de provider, zonder leesbare omschrijving of
  ingetrokken). Wat er niet meer is, wordt onthouden en niet steeds opnieuw gevraagd.
- Antwoordt de server bij één spot niet (te lang stil, verbinding weg of een vreemd antwoord), dan mag die ene
  spot het ophalen niet stilzetten (sinds 9.6.3): de portie gaat dan spot voor spot en zo'n spot gaat apart
  (Worker.waiting, bewaard in meta). Hij wordt later opnieuw gevraagd (RETRY) en telt pas als niet beschikbaar
  als hij GIVE_UP lang geen antwoord gaf terwijl de server andere spots wel beantwoordde. Alleen wachttijd
  tussen twee pogingen waarbij dat zo was telt mee; een storing, een onbereikbare server of een app die uit
  stond niet (zie _park). Is niet te zeggen of het aan de spot of aan de server ligt, dan wachten en later
  opnieuw, zonder iets te onthouden.
- "Bestaat niet" (430) is bij een spot jonger dan FRESH nog niet definitief: een nieuw bericht staat niet meteen
  op alle servers van een provider. Zo'n spot gaat ook apart en wordt later opnieuw gevraagd.
- Klaar is het pas als er geen spots meer apart staan (anders toestand "waiting").
- Ophalen gebeurt in een apart proces met lage prioriteit (processor en schijf), met eigen verbindingen met de
  Usenet-server (standaard 2), nieuwste spots eerst, in porties. Het wacht zolang het gewone ophalen van spots
  loopt of SABnzbd aan het downloaden is (dat bepaalt het hoofdproces, zie DescIndexer). Pauzeren wordt in de
  zoekdatabase bewaard, dus het blijft gepauzeerd na een herstart; anders gaat het na een herstart vanzelf verder.
- Alleen tekst: alleen de koppen van een spot (HEAD, daarin staat de Spotnet-XML), geen afbeeldingen of NZB's.
- Het gewone zoeken verandert niet: alleen met het vinkje "Ook zoeken in omschrijvingen" komt er een tweede
  zoekopdracht bij (zie DB.query_spots). Gaat daarin iets mis of duurt het te lang, dan blijft het gewone
  resultaat staan.
"""
from __future__ import annotations

import json
import logging
import multiprocessing
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_all
from itertools import zip_longest
from pathlib import Path

from .db import DEFAULT_SETTINGS, HIDE_WITHDRAWN, ID_BITS, Watch, parse_settings
from .i18n import N_, tr_msg
from .nntp import NNTP, NNTPError
from . import runtime, spotnet

log = logging.getLogger("spotapp")

FILE_NAME = "descriptions.db"
SCHEMA_VERSION = 1
SCHEMA = "descdb"            # naam van de zoekdatabase als hij bij de gewone database wordt gevoegd (ATTACH)
PERIODS = (30, 90, 365, 1095, 1825, 3650, 0)   # dagen; 0 = alles
DEFAULT_DAYS = 90
MAX_CONNECTIONS = 8
BATCH_PER_CONNECTION = 200   # spots per verbinding per portie (de server krijgt ze 40 tegelijk, zie NNTP)
MAX_TEXT = 32_000            # tekens per spot in de index (een spot mag tot 16 MB XML hebben)
CPU_SHARE = 0.5              # het verwerken (lezen en indexeren) gebruikt hooguit ongeveer de helft van de tijd
SEARCH_SECONDS = 3.0         # langer mag een zoekopdracht in de omschrijvingen niet duren
PROGRESS_STEPS = 20_000      # ...gecontroleerd na zoveel stappen van SQLite
RECHECK = 6 * 3600           # ook zonder nieuwe spots af en toe nalopen of er iets ontbreekt
ORPHANS_EVERY = 24 * 3600    # spots die uit de gewone database zijn verdwenen ook hier weghalen
TIMEOUT = 30.0               # seconden wachten op de server voordat een verbinding als vastgelopen geldt
UNEXPECTED_WAIT = 30.0       # na een fout waar de code niet op rekende: zo lang wachten, elke keer dubbel zo lang...
UNEXPECTED_MAX = 3600.0      # ...tot hooguit een uur
RETRY = (900, 3600, 6 * 3600)   # een spot die apart staat opnieuw vragen na 15 min, 1 uur, en dan elke 6 uur
GIVE_UP = 48 * 3600          # zoveel getelde wachttijd zonder antwoord: dan pas niet beschikbaar (zie _park)
FRESH = 24 * 3600            # een spot jonger dan dit kan nog onderweg zijn: "bestaat niet" is dan niet definitief
STRIKES = 5                  # zo vaak achter elkaar onduidelijk of het aan de spot of de server ligt: dan apart
PROBES = 3                   # hooguit zoveel andere spots vragen om te zien of de server wel antwoordt
MAX_WAITING = 2000           # staan er meer spots apart, dan ligt het aan de server: wachten, niets erbij zetten
LOGIN_CODES = (480, 481, 482, 502)   # inloggen geweigerd: geldt voor alles, nooit voor één spot
SESSION_CODES = LOGIN_CODES + (400, 483)   # ook als antwoord op één spot gaat dit over de verbinding zelf
ANSWERED = (221, 430, 423)   # de server gaf een gewoon antwoord (de koppen, of: bestaat niet)

# Status per spot in tabel done
INDEXED, MISSING, EMPTY, WITHDRAWN = 1, 2, 3, 4
# Waarom het ophalen wacht (DescIndexer zet dit, het ophaalproces leest het)
HOLD_NONE, HOLD_SYNC, HOLD_SAB = 0, 1, 2

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS done (id INTEGER PRIMARY KEY, status INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS desc_fts USING fts5(
    body, content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2', detail='none');
"""

_BBCODE = re.compile(r"\[/?[a-z*]{1,10}(?:=[^\]\n]{0,300})?\]", re.I)
_TERMS = re.compile(r"[\W_]+")


# --- zoeken ---
def match(q: str) -> str | None:
    """Zoekopdracht -> FTS5-expressie voor de omschrijvingen: alle woorden moeten erin staan, als heel woord
    (snel en precies); met een * erachter ook als begin van een woord (seizoen* vindt seizoenen). Woorden met
    een - ervoor juist niet. None als er geen woord is om op te zoeken."""
    pos, neg = [], []
    for word in q.split():
        minus = word.startswith("-") and len(word) > 1
        if minus:
            word = word[1:]
        star = word.endswith("*")
        terms = [t for t in _TERMS.split(word) if t]
        if not terms:
            continue
        quoted = ['"' + t.replace('"', '""') + '"' for t in terms]
        if star:
            quoted[-1] += "*"
        (neg if minus else pos).extend(quoted)
    if not pos:
        return None
    expr = " AND ".join(pos)
    return f"({expr}) NOT ({' OR '.join(neg)})" if neg else expr


def negative_prefixes(q: str) -> list[str]:
    """De woorden met een - ervoor (kleine letters), zoals het gewone zoeken ze uitsluit: ook als begin van een
    woord in titel, afzender of tag. Zo laat 'Ook zoeken in omschrijvingen' niets zien wat het gewone zoeken
    met -woord juist weglaat."""
    out = []
    for word in q.split():
        if word.startswith("-") and len(word) > 1:
            out += [t.lower() for t in _TERMS.split(word[1:]) if t]
    return out


def excluded(row: dict, prefixes: list[str]) -> bool:
    if not prefixes:
        return False
    words = _TERMS.split(f"{row.get('title', '')} {row.get('poster', '')} {row.get('tag', '')}".lower())
    return any(w.startswith(p) for w in words if w for p in prefixes)


def supported() -> bool:
    """Kan deze SQLite de zoekindex maken? (FTS5 met contentless_delete: SQLite 3.43 of nieuwer)"""
    try:
        c = sqlite3.connect(":memory:")
        try:
            c.execute("CREATE VIRTUAL TABLE t USING fts5(x, content='', contentless_delete=1)")
        finally:
            c.close()
        return True
    except sqlite3.Error:
        return False


def cutoff_id(days: int, now: float | None = None) -> int:
    """Laagste spot-id binnen de gekozen periode (0 = alles)."""
    if not days:
        return 0
    return max(int((now or time.time()) - days * 86400), 0) << ID_BITS


def clean_text(*parts: str) -> str:
    """Tekst voor de index: BBCode-codes ([b], [url=...]) eruit, hooguit MAX_TEXT tekens."""
    text = "\n".join(p for p in parts if p)
    return _BBCODE.sub(" ", text)[:MAX_TEXT]


def norm_days(v) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return v if v in PERIODS else DEFAULT_DAYS


def norm_connections(v) -> int:
    try:
        return min(max(int(v), 1), MAX_CONNECTIONS)
    except (TypeError, ValueError):
        return int(DEFAULT_SETTINGS["desc_connections"])


def _uri(path: Path | str, readonly: bool) -> str:
    return Path(path).resolve().as_uri() + ("?mode=ro" if readonly else "")


# --- de zoekdatabase zelf ---
class Store:
    """Schrijven in de zoekdatabase (alleen het ophaalproces, en DescIndexer voor pauzeren)."""

    def __init__(self, path: Path | str, main_path: Path | str | None = None):
        self.path = Path(path)
        c = sqlite3.connect(_uri(self.path, False), uri=True, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        new = not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone()
        if new:
            # Vrijgekomen ruimte (na wissen van oude spots) kan weer terug naar de schijf (incremental_vacuum)
            c.execute("PRAGMA auto_vacuum = INCREMENTAL")
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA cache_size=-16384")    # 16 MB: dit proces hoeft geen groot geheugen
        c.execute("PRAGMA temp_store=MEMORY")
        with c:
            for stmt in DDL.strip().split(";\n"):
                if stmt.strip():
                    c.execute(stmt)
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('version', ?)", (str(SCHEMA_VERSION),))
        if main_path is not None:  # de gewone database, alleen om te lezen
            c.execute("ATTACH DATABASE ? AS m", (_uri(main_path, True),))
        self.c = c

    def close(self):
        try:
            self.c.close()
        except sqlite3.Error:
            pass

    def get(self, key: str, default=None):
        row = self.c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except ValueError:
            return default

    def put(self, key: str, value, commit: bool = True):
        self.c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, json.dumps(value)))
        if commit:
            self.c.commit()

    def counts(self, low: int) -> dict[int, int]:
        """Aantal verwerkte spots per status, vanaf spot-id low."""
        return {r[0]: r[1] for r in self.c.execute(
            "SELECT status, COUNT(*) FROM done WHERE id >= ? GROUP BY status", (int(low),))}

    def save(self, docs: list[tuple[int, str]], marks: list[tuple[int, int]], progress: dict | None = None,
             meta: dict | None = None):
        """Eén portie: (spot-id, tekst) in de index, (spot-id, status) in done, en de voortgang erbij
        (en wat er verder in meta hoort, in één keer bewaard)."""
        with self.c:
            if docs:
                self.c.executemany("INSERT OR REPLACE INTO desc_fts(rowid, body) VALUES (?, ?)", docs)
            if marks:
                self.c.executemany("INSERT OR REPLACE INTO done(id, status) VALUES (?, ?)", marks)
            if progress is not None:
                self.put("progress", progress, commit=False)
            for key, value in (meta or {}).items():
                self.put(key, value, commit=False)

    def remove(self, ids: list[int], status: int | None = None) -> int:
        """Haalt spots uit de index; met status blijven ze als zodanig in done staan (bijv. ingetrokken),
        anders gaan ze ook uit done (buiten de periode, of uit de gewone database verdwenen)."""
        if not ids:
            return 0
        with self.c:
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                q = ",".join("?" * len(part))
                indexed = [r[0] for r in self.c.execute(
                    f"SELECT id FROM done WHERE id IN ({q}) AND status = {INDEXED}", part)]
                if indexed:
                    self.c.executemany("DELETE FROM desc_fts WHERE rowid = ?", [(x,) for x in indexed])
                if status is None:
                    self.c.execute(f"DELETE FROM done WHERE id IN ({q})", part)
                else:
                    self.c.executemany("INSERT OR REPLACE INTO done(id, status) VALUES (?, ?)",
                                       [(x, status) for x in part])
        return len(ids)

    def compact(self):
        """Na veel weghalen: de index opnieuw samenvoegen en vrije ruimte teruggeven aan de schijf."""
        with self.c:
            self.c.execute("INSERT INTO desc_fts(desc_fts) VALUES ('optimize')")
        self.c.execute("PRAGMA incremental_vacuum")
        self.c.commit()


def read_meta(path: Path | str) -> dict:
    """meta van de zoekdatabase zonder hem aan te maken of te veranderen ({} als hij er niet is)."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        c = sqlite3.connect(_uri(p, True), uri=True, timeout=5)
        try:
            out = {}
            for k, v in c.execute("SELECT key, value FROM meta"):
                try:
                    out[k] = json.loads(v)
                except ValueError:
                    pass
            return out
        finally:
            c.close()
    except sqlite3.Error:
        return {}


def db_size(path: Path | str) -> int:
    total = 0
    for suffix in ("", "-wal"):
        try:
            total += os.path.getsize(f"{path}{suffix}")
        except OSError:
            pass
    return total


# --- ophalen (apart proces) ---
def _background_priority():
    """Dit proces stoort de rest van de computer zo min mogelijk: onder Windows de achtergrondmodus (lagere
    prioriteit voor processor, schijf en geheugen), elders een lagere processorprioriteit (nice)."""
    try:
        if runtime.windows():
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.SetPriorityClass.restype = wintypes.BOOL
            me = k.GetCurrentProcess()
            if not k.SetPriorityClass(me, 0x00100000):    # PROCESS_MODE_BACKGROUND_BEGIN
                k.SetPriorityClass(me, 0x00004000)        # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - lukt het niet, dan gewoon met normale prioriteit
        log.debug("Lagere prioriteit lukte niet", exc_info=True)


def _desc_child(main_path: str, desc_path: str, stop_event, hold) -> None:
    from .wintray import child_log
    child_log()  # zonder venster (systeemvak, 9.3b7): meldingen naar het logboek
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    _background_priority()
    w = Worker(main_path, desc_path, stop=stop_event, hold=lambda: hold.value)
    try:
        w.run()
    except KeyboardInterrupt:
        pass
    finally:
        w.close()


class NoConnection(Exception):
    """Verbinden of inloggen lukte niet. Dat ligt aan de server of het netwerk, nooit aan één spot."""

    def __init__(self, error: Exception):
        super().__init__(str(error))
        self.error = error


class _Connections:
    """Een paar eigen verbindingen met de Usenet-server, elk in een eigen thread."""

    def __init__(self, factory, size: int):
        self.factory = factory
        self.size = size
        self.conns: list[NNTP | None] = [None] * size
        self.pool = ThreadPoolExecutor(size, thread_name_prefix="omschrijvingen")

    def heads(self, mids: list[str]) -> list[tuple[int, list | None]]:
        parts = [mids[i::self.size] for i in range(self.size)]   # om en om verdelen
        futures = [self.pool.submit(self._one, i, part) for i, part in enumerate(parts) if part]
        # Eerst wachten tot alle verbindingen klaar zijn (sinds 10.0b3). Anders kwam de fout van de ene al naar
        # boven terwijl de andere nog bezig was, en ruimde de rest van de code verbindingen op die nog in gebruik
        # waren.
        wait_all(futures)
        results = [f.result() for f in futures]  # een fout (verbinding weg) komt hier naar boven
        out: list = [None] * len(mids)
        for i, res in enumerate(results):
            out[i::self.size] = res
        return out

    def _one(self, i: int, mids: list[str]):
        c = self.conns[i]
        if c is None:
            try:
                c = self.conns[i] = self.factory().connect()
            except (OSError, NNTPError) as e:
                raise NoConnection(e) from e
        try:
            return c.heads(mids)
        except BaseException:  # ook een fout waar niemand op rekende: halverwege een antwoord is hij onbruikbaar
            c.close()
            self.conns[i] = None
            raise

    def close(self):
        for i, c in enumerate(self.conns):
            if c is not None:
                c.close()
                self.conns[i] = None

    def shutdown(self):
        self.close()
        self.pool.shutdown(wait=False)


class Worker:
    """Haalt de omschrijvingen op en zet ze in de zoekdatabase. Draait in een eigen proces (zie _desc_child);
    de tests roepen step() zelf aan."""

    def __init__(self, main_path: str, desc_path: str, stop=None, hold=lambda: HOLD_NONE):
        self.main_path, self.desc_path = main_path, desc_path
        self.stop = stop or threading.Event()
        self.hold = hold
        self.store = Store(desc_path, main_path)
        self.conns: _Connections | None = None
        self.conn_key = None
        self.hi = None              # de lopende ronde gaat verder onder dit spot-id (None = geen ronde bezig)
        self.pass_started = 0.0
        self.last_sync = None       # tijdstip van het laatste gewone ophalen: daarna een nieuwe ronde
        self.recent = (0, 0)        # de nieuwste spots bij het begin van de ronde (zie _recent)
        self.counts: dict[int, int] = {}
        self.total = 0
        self.rate = 0.0
        self._tick, self._tick_rows = 0.0, 0   # begin en grootte van de vorige ronde, voor de snelheid
        self.state = "starting"
        self.error = ""
        self.backoff = 0.0          # tot dit moment (monotonic) niets proberen na een fout
        self.backoff_delay = 0.0
        self.held_since = 0.0
        self.counted_at = 0.0
        self.orphans_at = float(self.store.get("orphans_at", 0) or 0)
        self.last_written = 0.0
        self.careful_low: int | None = None   # tot dit spot-id spot voor spot ophalen (zie _batch)
        self.strikes = (0, 0)                 # (spot-id, zo vaak) onduidelijk: de spot of de server? (zie _batch)
        # Spots die de server (nog) niet gaf en die later opnieuw gevraagd worden, per spot-id:
        # clock = getelde wachttijd zonder antwoord in seconden, fails = zo vaak geen antwoord terwijl de server
        # verder werkte, gone = eerste keer "bestaat niet" bij een nieuwe spot (0 = niet), tries = pogingen,
        # next = volgende poging, last = vorige poging, wait = wachttijd die bij de volgende poging mag
        # meetellen (0 = geen: de vorige poging telde niet, of de server had sindsdien een storing; zie _park)
        self.waiting_host, self.waiting = self._load_waiting()
        self.waiting_dirty = False
        self.open = 0   # deze ronde opengelaten zonder apart te zetten (wachtlijst vol, zie _gone)

    def close(self):
        if self.conns:
            self.conns.shutdown()
        self.store.close()

    # --- gegevens uit de gewone database (alleen lezen) ---
    def settings(self) -> dict:
        return parse_settings(self.store.c.execute("SELECT key, value FROM m.settings"))

    def _sync_run(self) -> int:
        row = self.store.c.execute("SELECT value FROM m.runtime WHERE key = 'sync'").fetchone()
        try:
            return int(json.loads(row[0]).get("last_run") or 0) if row else 0
        except (ValueError, AttributeError, TypeError):
            return 0

    def _count_period(self, low: int) -> int:
        c = self.store.c
        total = c.execute("SELECT COUNT(*) FROM m.spots WHERE id >= ?", (low,)).fetchone()[0]
        gone = c.execute(f"SELECT COUNT(*) FROM m.spots INDEXED BY ix_spots_hidden "
                         f"WHERE hidden != 0 AND hidden & {HIDE_WITHDRAWN} != 0 AND id >= ?", (low,)).fetchone()[0]
        return total - gone

    def _recent(self) -> tuple[int, int]:
        """Aantal en nieuwste van de spots van de laatste dag voor het begin van de ronde, en later. Is dat in
        rust anders dan bij het begin van de ronde, dan zijn er spots bijgekomen (zie _idle). Kost bijna niets:
        alleen de nieuwste spots tellen mee, niet de hele periode."""
        since = max(int(self.pass_started - FRESH), 0) << ID_BITS
        n, top = self.store.c.execute("SELECT COUNT(*), MAX(id) FROM m.spots WHERE id >= ?", (since,)).fetchone()
        return n, top or 0

    def _recount(self, low: int):
        self.total = self._count_period(low)
        self.counts = self.store.counts(low)
        self.counted_at = time.monotonic()

    # --- voortgang ---
    def progress(self) -> dict:
        return {"state": self.state, "error": self.error, "total": self.total,
                "indexed": self.counts.get(INDEXED, 0), "missing": self.counts.get(MISSING, 0),
                "empty": self.counts.get(EMPTY, 0), "waiting": len(self.waiting) + self.open,
                "rate": round(self.rate, 1),
                "at": int(time.time()), "pid": os.getpid()}

    def _set_state(self, state: str, error: str = ""):
        changed = (state, error) != (self.state, self.error)
        self.state, self.error = state, error
        if changed or time.monotonic() - self.last_written > 5:
            self.last_written = time.monotonic()
            self.store.put("progress", self.progress())

    # --- de lus ---
    def run(self):
        fails = 0
        while not self.stop.is_set():
            try:
                wait = self.step()
                fails = 0
            except Exception as e:  # noqa: BLE001
                # Een fout waar step() niet op rekende. Tot 10.0b2 stopte hier het hele proces, en startte de
                # bewaking het steeds later opnieuw (tot een uur ertussen) zonder dat je zag waarom. Nu: in het
                # logboek, in het paneel bij Instellingen, even wachten en verder.
                fails += 1
                wait = min(UNEXPECTED_WAIT * 2 ** (fails - 1), UNEXPECTED_MAX)
                log.exception("Omschrijvingen ophalen: onverwachte fout (%d keer achter elkaar), over %d s verder",
                              fails, wait)
                self._unexpected(e)
            if wait:
                self.stop.wait(wait)
        self._set_state("stopped")

    def _unexpected(self, e: Exception) -> None:
        try:
            if self.conns:
                self.conns.close()  # in welke staat ze zijn is niet meer te zeggen
            self._set_state("error", N_("Onverwachte fout bij het ophalen van omschrijvingen") + ": "
                            + type(e).__name__)
        except Exception:  # noqa: BLE001 - ook dit mag de lus niet stoppen
            log.exception("Omschrijvingen ophalen: de fout kon niet worden bewaard")

    def step(self) -> float:
        """Eén stap: een portie ophalen, of opruimen, of wachten. Geeft het aantal seconden om te wachten."""
        s = self.settings()
        days = norm_days(s.get("desc_days"))
        low = cutoff_id(days)
        if self.store.get("days") != days:
            # Andere periode: korter = de oudere spots eruit; langer = de nieuwe ronde vult aan
            self.store.put("days", days)
            self.hi = None
        if self.hi is None:
            return self._start_pass(low)
        hold = self.hold()
        if hold != HOLD_NONE:
            if self.state in ("done", "waiting"):
                return 10.0  # niets te doen: gewoon klaar blijven
            if not self.held_since:
                self.held_since = time.monotonic()
            elif self.conns and time.monotonic() - self.held_since > 30:
                self.conns.close()  # niet onnodig verbindingen openhouden
            self._set_state("wait_sync" if hold == HOLD_SYNC else "wait_sab")
            return 2.0
        self.held_since = 0.0
        if self.backoff and time.monotonic() < self.backoff:
            return min(5.0, self.backoff - time.monotonic())
        key = (s.get("nntp_host"), s.get("nntp_port"), s.get("nntp_ssl"), s.get("nntp_user"), s.get("nntp_pass"),
               norm_connections(s.get("desc_connections")))
        if not s.get("nntp_host") or not s.get("nntp_user"):
            self._set_state("error", N_("Vul eerst je Usenet-server en inloggegevens in bij Instellingen"))
            return 30.0
        server = str(s.get("nntp_host") or "").lower()
        if server != self.waiting_host:
            # Een andere Usenet-server krijgt gewoon alles opnieuw gevraagd wat de vorige niet gaf
            had, self.waiting, self.waiting_host = bool(self.waiting), {}, server
            if had:
                self._save_waiting()
                self.hi = None   # nieuwe ronde: die spots staan nog open
                return 0.0
        if key != self.conn_key or self.conns is None:
            if self.conns:
                self.conns.shutdown()
            host, port, ssl, user, password, size = key
            self.conns = _Connections(lambda: NNTP(host, int(port), bool(ssl), user, password, timeout=TIMEOUT),
                                      size)
            self.conn_key = key
        if self._sync_run() != self.last_sync:
            self.hi = None  # er is net opgehaald: opnieuw vanaf de nieuwste spot, dan verder waar hij was
            return 0.0
        if time.monotonic() - self.counted_at > 300 and self.state not in ("done", "waiting"):
            self._recount(low)   # in rust niet: tot de volgende ronde komt er niets bij, en die telt zelf opnieuw
        return self._batch(low)

    def _start_pass(self, low: int) -> float:
        """Begin van een ronde: oude en ingetrokken spots eruit, tellen, en dan van nieuw naar oud."""
        self._set_state("cleanup")
        removed = self._trim(low)
        removed += self._drop_withdrawn(low)
        if time.time() - self.orphans_at > ORPHANS_EVERY:
            removed += self._drop_orphans()
            self.orphans_at = time.time()
            self.store.put("orphans_at", self.orphans_at)
        if removed > 50_000 or removed > 0.1 * max(self.counts.get(INDEXED, 0), 1):
            self._set_state("compacting")
            self.store.compact()
        self._prune_waiting(low)
        self._recount(low)
        self.open = 0
        self.hi = 1 << 62
        self.pass_started = time.time()
        self.last_sync = self._sync_run()
        self.recent = self._recent()
        self._set_state("running")
        return 0.0

    def _trim(self, low: int) -> int:
        """Spots van voor de gekozen periode eruit (ook als de periode gewoon verder schuift)."""
        n = 0
        while low and not self.stop.is_set():
            ids = [r[0] for r in self.store.c.execute("SELECT id FROM done WHERE id < ? LIMIT 5000", (low,))]
            if not ids:
                break
            n += self.store.remove(ids)
        return n

    def _drop_withdrawn(self, low: int) -> int:
        """Ingetrokken spots (DISPOSE) horen niet in de zoekdatabase. In de gewone database blijven ze staan
        (verborgen), daar komt dit niet aan."""
        ids = [r[0] for r in self.store.c.execute(
            f"SELECT s.id FROM m.spots s INDEXED BY ix_spots_hidden WHERE s.hidden != 0 "
            f"AND s.hidden & {HIDE_WITHDRAWN} != 0 AND s.id >= ? AND EXISTS "
            f"(SELECT 1 FROM done d WHERE d.id = s.id AND d.status != {WITHDRAWN})", (low,))]
        return self.store.remove(ids, status=WITHDRAWN)

    def _drop_orphans(self) -> int:
        """Spots die niet meer in de gewone database staan (opgeschoond) ook hier weg."""
        ids = [r[0] for r in self.store.c.execute(
            "SELECT d.id FROM done d WHERE NOT EXISTS (SELECT 1 FROM m.spots s WHERE s.id = d.id)")]
        return self.store.remove(ids)

    def _batch(self, low: int) -> float:
        # Spot voor spot na een portie die vastliep; anders een portie per verbinding
        careful = self.careful_low is not None
        size = 1 if careful else self.conns.size * BATCH_PER_CONNECTION
        rows = self.store.c.execute(
            "SELECT s.id, s.messageid, s.title, s.poster, s.tag, s.hidden FROM m.spots s "
            "WHERE s.id < ? AND s.id >= ? AND NOT EXISTS (SELECT 1 FROM done d WHERE d.id = s.id) "
            "ORDER BY s.id DESC LIMIT ?", (self.hi, low, size + PROBES if careful else size)).fetchall()
        if not rows:
            return self._idle(low)
        spares, rows = rows[size:], rows[:size]   # spares: de volgende in de rij, om de server te toetsen
        # Snelheid over de hele ronde (ophalen, verwerken, opslaan en rusten), zodat de resterende tijd klopt.
        # Na een langere pauze (sync of download ging voor) begint de meting opnieuw.
        now = time.monotonic()
        if self._tick and now - self._tick < 60:
            inst = self._tick_rows / (now - self._tick)
            self.rate = inst if not self.rate else 0.8 * self.rate + 0.2 * inst
        self._tick, self._tick_rows = now, len(rows)
        wall = time.time()
        marks = [(r["id"], WITHDRAWN) for r in rows if r["hidden"] & HIDE_WITHDRAWN]
        for sid, _ in marks:
            self._unpark(sid)
        # Een spot die apart staat komt pas weer mee als hij aan de beurt is
        fetch = [r for r in rows if not r["hidden"] & HIDE_WITHDRAWN and not self._parked(r["id"], wall)]
        if not fetch and not marks:
            self._moved(rows[-1]["id"])
            return 0.0
        failure = None
        try:
            heads = self.conns.heads([r["messageid"] for r in fetch]) if fetch else []
        except NoConnection as e:
            return self._trouble(e.error, down=True)
        except (OSError, NNTPError) as e:
            if isinstance(e, NNTPError) and e.code in SESSION_CODES:
                return self._trouble(e, down=True)
            if len(fetch) > 1:
                # Eén spot kan een hele portie laten vastlopen (de server blijft stil of verbreekt de
                # verbinding). Deze portie daarom spot voor spot, tot en met de oudste spot erin.
                self.careful_low = rows[-1]["id"]
                return self._trouble(e)
            heads, failure = [(-1, None)], e   # geen antwoord op deze ene spot
        session = [code for code, headers in heads if headers is None and code in SESSION_CODES]
        if session:
            # "Eerst inloggen", "geen toegang", "dienst niet beschikbaar": dat zegt de server over de verbinding,
            # ook als het het antwoord op één spot is. Wachten en opnieuw, niets onthouden (zoals 9.6.2)
            return self._trouble(NNTPError(session[0], N_("Onverwacht antwoord van de server")), down=True)
        bad = [(r, code) for r, (code, headers) in zip(fetch, heads)
               if headers is None and code not in (430, 423, 0)]
        counted = True
        if bad:
            err = failure or NNTPError(bad[0][1], N_("Onverwacht antwoord van de server"))
            if not any(code in ANSWERED for code, _ in heads) and not self._server_answers(spares):
                # Niets in deze portie kreeg een gewoon antwoord, en een andere spot ook niet: dan is niet te
                # zeggen of het aan deze spots ligt of aan de server. Wachten en opnieuw, zonder iets te
                # onthouden. Blijft het zo bij dezelfde spot, dan gaat hij apart zonder dat het meetelt en
                # gaat de rest door (een spot die al apart stond meteen).
                key = fetch[0]["id"]
                self.strikes = (key, self.strikes[1] + 1 if self.strikes[0] == key else 1)
                if len(fetch) > 1:
                    self.careful_low = rows[-1]["id"]
                    return self._trouble(err, down=True)
                if self.strikes[1] < STRIKES and key not in self.waiting:
                    return self._trouble(err, down=True)
                counted = False
            if len(self.waiting) + sum(1 for r, _ in bad if r["id"] not in self.waiting) > MAX_WAITING:
                return self._trouble(err, down=True)   # zoveel spots zonder antwoord: dat ligt aan de server
        t1, wall = time.monotonic(), time.time()   # het wachten op de server kan lang geduurd hebben
        docs, recovered = [], False
        for r, (code, headers) in zip(fetch, heads):
            sid = r["id"]
            if headers is None and code not in (430, 423, 0):
                why = str(failure) or type(failure).__name__ if code < 0 else str(code)
                if self._park(r, wall, counted, why):
                    marks.append((sid, MISSING))
                continue
            was = self.waiting.get(sid)
            if was is not None and was["tries"] and (not was["gone"] or was["fails"]):
                recovered = True   # een spot die eerst geen antwoord gaf, krijgt het nu wel
            if headers is None:
                # Ongeldig message-id (0), of bestaat niet (meer) bij deze provider. Dat laatste is bij een
                # nieuwe spot nog niet definitief (zie _gone)
                if code == 0 or self._gone(r, wall):
                    self._unpark(sid)
                    marks.append((sid, MISSING))
                continue
            self._unpark(sid)
            text = ""
            try:
                xml = spotnet.extract_xml_from_headers(headers)
                if xml:
                    text = spotnet.parse_spot_xml(xml).description
            except Exception:  # noqa: BLE001 - onleesbare spot: zonder omschrijving
                text = ""
            if not text:
                marks.append((sid, EMPTY))
                continue
            docs.append((sid, clean_text(r["title"], r["poster"], r["tag"], text)))
            marks.append((sid, INDEXED))
        if recovered:
            # De server geeft weer antwoord: wat verder nog zonder antwoord apart staat meteen opnieuw vragen
            # (de volgende ronde, zie _idle). Mislukt dat, dan telt die extra poging niet mee (zie _park).
            for e in self.waiting.values():
                if e["next"] > wall and (not e["gone"] or e["fails"]):
                    e["rush"], e["next"] = e["next"], wall   # rush: wanneer hij eigenlijk aan de beurt was
            self.waiting_dirty = True
        self.strikes = (0, 0)
        for _, status in marks:
            self.counts[status] = self.counts.get(status, 0) + 1
        self._moved(rows[-1]["id"])
        if counted:
            self.backoff = self.backoff_delay = 0.0
            self.state, self.error = "running", ""
        self.last_written = time.monotonic()
        meta = {"waiting": self._waiting_doc()} if self.waiting_dirty else None
        self.waiting_dirty = False
        self.store.save(docs, marks, self.progress(), meta)
        if not counted:
            # De spot staat apart, maar de server gaf niets bruikbaars: eerst wachten, dan pas de volgende
            return self._trouble(err, down=True)
        # Processor en schijf sparen: na het verwerken even rusten (het wachten op de server telt niet mee)
        work = time.monotonic() - t1
        return min(work * (1 - CPU_SHARE) / CPU_SHARE, 2.0)

    def _moved(self, spot_id: int):
        """De ronde gaat verder onder spot_id; voorbij de portie die vastliep weer in gewone porties."""
        self.hi = spot_id
        if self.careful_low is not None and spot_id <= self.careful_low:
            self.careful_low = None

    def _server_answers(self, spares) -> bool:
        """Geeft de server een gewoon antwoord op een andere spot? Om en om een spot die eerder lukte en de
        volgende in de rij, hooguit PROBES stuks: ook zo'n spot kan zelf stil blijven. Antwoordt er geen, dan
        is niet te zeggen dat het aan die ene spot ligt."""
        known = [r[0] for r in self.store.c.execute(
            f"SELECT s.messageid FROM done d JOIN m.spots s ON s.id = d.id WHERE d.status = {INDEXED} "
            f"ORDER BY d.id DESC LIMIT 2")]
        other = [r["messageid"] for r in spares
                 if r["id"] not in self.waiting and not r["hidden"] & HIDE_WITHDRAWN][:2]
        mids = [m for pair in zip_longest(known, other) for m in pair if m][:PROBES]
        for mid in mids:
            try:
                if self.conns.heads([mid])[0][0] in ANSWERED:
                    return True
            except NoConnection:
                return False   # niet eens verbinding: de server of het netwerk
            except (OSError, NNTPError):
                continue       # ook deze blijft stil: de volgende proberen
        return False

    # --- spots die apart staan: later opnieuw vragen ---
    def _load_waiting(self) -> tuple[str, dict[int, dict]]:
        raw = self.store.get("waiting")
        out: dict[int, dict] = {}
        try:
            for sid, (clock, fails, gone, tries, nxt, last, wait) in (raw.get("spots") or {}).items():
                out[int(sid)] = {"clock": int(clock), "fails": int(fails), "gone": float(gone),
                                 "tries": int(tries), "next": float(nxt), "last": float(last), "wait": int(wait)}
            return str(raw.get("host") or ""), out
        except (AttributeError, TypeError, ValueError):   # er staat (nog) niets, of iets onleesbaars
            return "", {}

    def _waiting_doc(self) -> dict:
        return {"host": self.waiting_host,
                "spots": {str(sid): [e["clock"], e["fails"], int(e["gone"]), e["tries"], int(e["next"]),
                                     int(e["last"]), e["wait"]] for sid, e in self.waiting.items()}}

    def _save_waiting(self):
        self.waiting_dirty = False
        self.store.put("waiting", self._waiting_doc())

    def _parked(self, sid: int, wall: float) -> bool:
        """Staat deze spot apart en is hij nog niet aan de beurt?"""
        e = self.waiting.get(sid)
        return e is not None and e["next"] > wall

    def _unpark(self, sid: int):
        if self.waiting.pop(sid, None) is not None:
            self.waiting_dirty = True

    def _entry(self, sid: int) -> dict:
        self.waiting_dirty = True
        return self.waiting.setdefault(sid, {"clock": 0, "fails": 0, "gone": 0.0, "tries": 0, "next": 0.0,
                                             "last": 0.0, "wait": 0})

    def _park(self, row, wall: float, counted: bool, why: str) -> bool:
        """De server gaf op deze spot geen antwoord (te lang stil, verbinding weg, een vreemd antwoord). De spot
        gaat apart en wordt later opnieuw gevraagd: na 15 minuten, 1 uur en dan elke 6 uur (RETRY).
        True: nu opgeven en als niet beschikbaar onthouden. Dat gebeurt pas als de klok van de spot op GIVE_UP
        staat. Die klok telt alleen wachttijd waarvan we weten dat het aan de spot lag:
        - een poging telt alleen (counted) als de server op dat moment andere spots wel beantwoordde;
        - meetellen mag alleen de wachttijd tussen twee pogingen die allebei zo telden;
        - en nooit meer dan gepland was (wait). Kwam de poging later, omdat de app uit stond of de server
          onbereikbaar was, dan telt die extra tijd dus niet;
        - liet de server in de tussentijd een storing zien, dan telt die wachttijd helemaal niet (_trouble).
        Zo schrijft een storing, hoe lang ook, nooit een spot af."""
        e = self._entry(row["id"])
        if "rush" in e:
            # Extra poging omdat een andere spot weer lukte: telt niet mee en verschuift niets
            was = e.pop("rush")
            e["next"] = was if was > wall else wall + RETRY[0]
            return False
        e["tries"] += 1
        delay = RETRY[min(e["tries"], len(RETRY)) - 1]
        if counted:
            e["clock"] += int(min(max(wall - e["last"], 0), e["wait"]))
            e["fails"] += 1
            if e["clock"] >= GIVE_UP:
                del self.waiting[row["id"]]
                log.warning("Omschrijvingen ophalen: spot %s gaf %d keer geen antwoord (%s), verspreid over "
                            "%d uur waarin de server verder wel werkte: niet beschikbaar",
                            row["messageid"], e["fails"], why, GIVE_UP // 3600)
                return True
            delay = min(delay, max(GIVE_UP - e["clock"], 60))   # de laatste poging valt op het eindpunt
        e["last"], e["wait"], e["next"] = wall, (delay if counted else 0), wall + delay
        log.warning("Omschrijvingen ophalen: geen antwoord op spot %s (%s); later opnieuw (poging %d%s)",
                    row["messageid"], why, e["tries"], "" if counted else ", telt niet mee")
        return False

    def _gone(self, row, wall: float) -> bool:
        """De server zegt dat hij deze spot niet heeft (430). True: dat is definitief. Bij een spot jonger
        dan FRESH nog niet: een nieuw bericht staat niet meteen op alle servers van een provider. Die gaat
        apart en wordt opnieuw gevraagd (RETRY), voor het laatst als hij FRESH oud is. Bij een datum in de
        toekomst telt de tijd vanaf de eerste keer dat de server dit zei. Is de wachtlijst vol, dan blijft
        zo'n spot gewoon open staan: de volgende ronde vraagt hem opnieuw (zie _idle)."""
        sid = row["id"]
        e = self.waiting.get(sid)
        since = (e["gone"] if e else 0.0) or wall
        born = min(sid >> ID_BITS, since)
        if wall - born >= FRESH:
            return True
        if e is None and len(self.waiting) >= MAX_WAITING:
            self.open += 1
            return False
        e = self._entry(sid)
        e.pop("rush", None)
        e["clock"], e["fails"], e["wait"] = 0, 0, 0   # de server gaf nu wel antwoord: die klok begint opnieuw
        e["gone"], e["last"] = since, wall
        e["tries"] += 1
        e["next"] = min(wall + RETRY[min(e["tries"], len(RETRY)) - 1], born + FRESH)
        log.info("Omschrijvingen ophalen: nieuwe spot %s staat nog niet bij de provider; later opnieuw",
                 row["messageid"])
        return False

    def _prune_waiting(self, low: int):
        """Aan het begin van een ronde: spots die apart staan maar er niet meer bij horen (buiten de periode,
        ingetrokken, uit de gewone database verdwenen of intussen verwerkt) tellen niet langer mee."""
        if not self.waiting:
            return
        ids, keep = list(self.waiting), set()
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            q = ",".join("?" * len(part))
            keep.update(r[0] for r in self.store.c.execute(
                f"SELECT s.id FROM m.spots s WHERE s.id IN ({q}) AND s.id >= ? AND s.hidden & {HIDE_WITHDRAWN} = 0 "
                f"AND NOT EXISTS (SELECT 1 FROM done d WHERE d.id = s.id)", (*part, low)))
        if len(keep) != len(ids):
            self.waiting = {sid: e for sid, e in self.waiting.items() if sid in keep}
            self._save_waiting()

    def _idle(self, low: int) -> float:
        """Alles in de periode is langs geweest. Nieuwe ronde (vanaf de nieuwste spot) na het gewone ophalen,
        na RECHECK, als de periode verandert (zie step), als een spot die apart staat aan de beurt is, of als er
        tussendoor spots zijn bijgekomen (zie _recent). Tot dan is het rust: er wordt niets nagelopen of geteld.
        Klaar is het pas als er niets meer apart staat; anders "waiting"."""
        self.careful_low = None
        wall = time.time()
        # Was een spot voor deze ronde al aan de beurt en kwam hij toch niet langs, dan hoort hij er niet meer
        # bij. Zo kan zo'n spot nooit steeds opnieuw een ronde starten.
        stale = [sid for sid, e in self.waiting.items() if e["next"] < self.pass_started]
        for sid in stale:
            del self.waiting[sid]
        if stale or self.waiting_dirty:
            self._save_waiting()
        state = "waiting" if self.waiting or self.open else "done"
        if self.state != state:
            self._recount(low)
            self._set_state(state)
        if self.conns and wall - self.pass_started > 60:
            self.conns.close()
        if wall - self.pass_started > RECHECK or any(e["next"] <= wall for e in self.waiting.values()) \
                or (self.open and wall - self.pass_started >= RETRY[0]):
            self.hi = None
            return 0.0
        if self._recent() != self.recent:
            # Spots bijgekomen zonder dat het gewone ophalen klaar is (tijdens het aanvullen haalt het tussendoor
            # nieuwe spots op): ook dan een nieuwe ronde
            self.hi = None
            return 0.0
        self._set_state(state)
        # Tot de volgende ronde valt er niets meer na te kijken. Zonder dit zocht _batch elke halve minuut
        # opnieuw alle spots in de periode af, ook als alles al verwerkt was (tot en met 10.1)
        self.hi = low
        return 30.0

    def _trouble(self, e: Exception, down: bool = False) -> float:
        """Verbinding weg of een fout van de server: later opnieuw, steeds iets langer wachten (tot 5 minuten).
        down: het ligt aan de server zelf (geen verbinding, inloggen geweigerd, geen bruikbaar antwoord). Voor
        wat apart staat telt de lopende wachttijd dan niet mee (zie _park)."""
        log.warning("Omschrijvingen ophalen: %s", e)
        if down and any(x["wait"] for x in self.waiting.values()):
            for x in self.waiting.values():
                x["wait"] = 0
            self._save_waiting()
        if self.conns:
            self.conns.close()
        delay = min(max(self.backoff_delay * 2, 5.0), 300.0)
        if isinstance(e, NNTPError) and e.code in LOGIN_CODES:  # inloggen geweigerd: niet blijven proberen
            delay = 300.0
        self.backoff_delay = delay
        self.backoff = time.monotonic() + delay
        msg = e.msg if isinstance(e, NNTPError) else str(e)
        self._set_state("error", f"{e.code} {msg}" if isinstance(e, NNTPError) and e.code else msg)
        return min(delay, 5.0)


# --- in het hoofdproces ---
class DescIndexer:
    """Stuurt het ophaalproces aan (starten, stoppen, pauzeren, wachten op het gewone ophalen en SABnzbd),
    geeft de voortgang voor de interface en zoekt in de zoekdatabase."""

    SCHEMA = SCHEMA
    negative_prefixes = staticmethod(negative_prefixes)
    excluded = staticmethod(excluded)

    def __init__(self, db, data_dir: Path | str, svc=None):
        self.db = db
        self.path = Path(data_dir) / FILE_NAME
        self.svc = svc
        self.available = supported()
        self.demo = False                    # demo: geen Usenet, dus niets op te halen
        self._ctx = multiprocessing.get_context("spawn")
        self._proc = None
        self._child_stop = None
        self._hold = self._ctx.Value("i", HOLD_NONE)
        self._proc_lock = threading.RLock()  # starten, stoppen en wissen niet door elkaar
        self._read_lock = threading.Lock()   # de verbinding om te zoeken (en wissen: dan moet die dicht)
        self._reader: sqlite3.Connection | None = None
        self._tl = threading.local()         # per verzoek: ging er iets mis bij het zoeken (zie error)
        self._stop = threading.Event()
        self._watching = False
        self._sab_checked = 0.0
        self._sab_busy = False
        self._fails: list[float] = []        # wanneer het ophaalproces onverwacht stopte
        self._started_at = 0.0

    # --- instellingen ---
    def enabled(self, s: dict | None = None) -> bool:
        s = s or self.db.settings()
        return self.available and bool(s.get("desc_search"))

    def paused(self) -> bool:
        return bool(read_meta(self.path).get("paused"))

    # --- het ophaalproces ---
    def start(self, delay: float = 15.0):
        """Bewaking starten: na het opstarten (eerst krijgen de pagina en het ophalen van spots de ruimte)
        en daarna elke paar seconden: proces starten of stoppen, en zeggen of het moet wachten."""
        self._watching = True

        def loop():
            if self._stop.wait(delay):
                return
            while not self._stop.is_set():
                try:
                    self.ensure()
                except Exception:  # noqa: BLE001 - de bewaking mag nooit stoppen
                    log.exception("Bewaking van het ophalen van omschrijvingen")
                self._stop.wait(3)
        threading.Thread(target=loop, daemon=True, name="omschrijvingen-bewaking").start()

    def running(self) -> bool:
        return bool(self._proc and self._proc.is_alive())

    def should_run(self, s: dict | None = None) -> bool:
        s = s or self.db.settings()
        return (self.enabled(s) and not self.demo and bool(s.get("nntp_user")) and not self.paused()
                and not self._stop.is_set())

    def ensure(self):
        s = self.db.settings()
        want = self.should_run(s)
        if want:  # buiten de locks: SABnzbd vragen kan even duren
            self._hold.value = self._hold_reason(s)
        with self._proc_lock:
            if want and not self.running():
                if self._proc is not None:  # onverwacht gestopt: niet eindeloos snel opnieuw
                    self._proc = None
                    if time.monotonic() - self._started_at < 120:
                        self._fails.append(time.monotonic())
                    else:
                        self._fails = []
                if self._fails and time.monotonic() - self._fails[-1] < min(60 * 5 ** (len(self._fails) - 1), 3600):
                    return
                self._spawn()
            elif not want and self.running():
                self._end()

    def _hold_reason(self, s: dict) -> int:
        """Het gewone ophalen van spots en downloads in SABnzbd of NZBGet gaan voor."""
        if self.svc is None:
            return HOLD_NONE
        if self.svc.sync_running() and self.svc.sync_phase() != "backfill":  # aanvullen (9.3b5) mag tegelijk
            return HOLD_SYNC
        from . import downloader  # hier pas: het ophaalproces (dat deze module ook laadt) heeft httpx niet nodig
        if downloader.configured(s) and downloader.client_of(s) != downloader.FOLDER:  # een map heeft geen wachtrij
            if time.monotonic() - self._sab_checked > 20:
                self._sab_checked = time.monotonic()
                try:
                    q = self.svc.queue(max_age=15)  # staat de pagina open, dan is dit antwoord er al
                    self._sab_busy = (not q.get("paused") and (q.get("status") == "Downloading" or any(
                        x.get("status") == "Downloading" for x in q.get("slots") or [])))
                except Exception:  # noqa: BLE001 - downloadprogramma niet bereikbaar: dan downloadt het ook niet
                    self._sab_busy = False
            if self._sab_busy:
                return HOLD_SAB
        return HOLD_NONE

    def _spawn(self):
        self._child_stop = self._ctx.Event()
        self._proc = self._ctx.Process(target=_desc_child, name="omschrijvingen", daemon=True,
                                       args=(self.db.path, str(self.path), self._child_stop, self._hold))
        self._proc.start()
        self._started_at = time.monotonic()

    def _end(self, timeout: float = 10.0):
        proc, stop = self._proc, self._child_stop
        self._proc = None
        if stop is not None:
            stop.set()
        if proc is not None:
            proc.join(timeout)
            if proc.is_alive():
                proc.terminate()
                proc.join(5)

    def stop(self):
        """Bij afsluiten van de app."""
        self._stop.set()
        with self._proc_lock:
            self._end(5.0)
        with self._read_lock:
            self._close_reader()

    def changed(self):
        """Na opslaan van de instellingen: meteen starten of stoppen (als de bewaking loopt)."""
        self._sab_checked = 0.0
        self._fails = []
        if self._watching:
            self.ensure()

    def set_paused(self, paused: bool):
        """Pauzeren of hervatten. Wordt bewaard in de zoekdatabase, dus het blijft zo na een herstart."""
        with self._proc_lock:
            st = Store(self.path)
            try:
                st.put("paused", bool(paused))
            finally:
                st.close()
            self._fails = []
            if paused:
                self._end()
        if not paused and self._watching:
            self.ensure()

    def wipe(self) -> bool:
        """De zoekdatabase helemaal weg (een eigen bestand: de gewone database blijft zoals hij is).
        Zoeken in omschrijvingen gaat daarbij uit. False als een bestand niet weg kon."""
        with self._proc_lock:
            self.db.save_settings({"desc_search": False})
            self._end()
            with self._read_lock:
                self._close_reader()
                ok = True
                for suffix in ("", "-wal", "-shm", "-journal"):
                    p = Path(f"{self.path}{suffix}")
                    for _ in range(40):
                        try:
                            p.unlink(missing_ok=True)
                            break
                        except PermissionError:  # Windows: het ophaalproces laat het bestand net los
                            time.sleep(0.25)
                    else:
                        ok = False
            return ok

    # --- voortgang voor de interface ---
    def status(self) -> dict:
        s = self.db.settings()
        meta = read_meta(self.path)
        prog = dict(meta.get("progress") or {})
        days = norm_days(s.get("desc_days"))
        enabled, paused, running = self.enabled(s), bool(meta.get("paused")), self.running()
        total = int(prog.get("total") or 0)
        indexed, missing, empty, waiting = (int(prog.get(k) or 0) for k in ("indexed", "missing", "empty", "waiting"))
        done = indexed + missing + empty
        if total:
            done = min(done, total)
        rate = float(prog.get("rate") or 0)
        if not self.available:
            state = "unavailable"
        elif not enabled:
            state = "off"
        elif paused:
            state = "paused"
        elif self.demo:
            state = "demo"
        elif not s.get("nntp_user"):
            state = "no_server"
        elif not running:
            state = "starting"   # de bewaking start het ophaalproces binnen een paar seconden
        else:
            state = str(prog.get("state") or "starting")
            if state in ("done", "waiting") and norm_days(meta.get("days", days)) != days:
                state = "cleanup"  # net een andere periode gekozen: wordt zo bijgewerkt
        left = max(total - done, 0)
        # Klaar is het pas als er ook geen spots meer apart staan die later opnieuw gevraagd worden
        complete = not waiting and (state == "done" or (total > 0 and left == 0))
        # Naar beneden afgerond, en nooit 100 zolang het niet klaar is (7.499 van 7.500 is 99,9%)
        pct = (1000 * done // total) / 10 if total else (100.0 if state == "done" else 0.0)
        if not complete:
            pct = min(pct, 99.9)
        return {"available": self.available, "enabled": enabled, "paused": paused, "running": running,
                "exists": self.path.exists(), "size": db_size(self.path), "days": days,
                "connections": norm_connections(s.get("desc_connections")), "state": state,
                "total": total, "indexed": indexed, "missing": missing, "empty": empty, "waiting": waiting,
                "done": done,
                "pct": pct,
                "rate": round(rate) if state == "running" else 0,
                "eta": int(left / rate) if state == "running" and rate > 0 else 0,
                "complete": complete,
                "error": tr_msg(prog.get("error") or "") if state == "error" else ""}

    # --- zoeken (zie DB.query_spots) ---
    @staticmethod
    def match(q: str) -> str | None:
        return match(q)

    @property
    def error(self) -> str:
        """Na een zoekopdracht in dezelfde thread: "" (goed), "slow" (te traag, afgebroken) of "failed"."""
        return getattr(self._tl, "error", "")

    @error.setter
    def error(self, value: str):
        self._tl.error = value

    def _close_reader(self):
        if self._reader is not None:
            try:
                self._reader.close()
            except sqlite3.Error:
                pass
            self._reader = None

    def run(self, sql: str, args: list) -> list[sqlite3.Row]:
        """Een zoekopdracht in de omschrijvingen, via een eigen verbinding met de gewone database met de
        zoekdatabase erbij (beide alleen om te lezen). Hooguit SEARCH_SECONDS lang (dan TooSlow)."""
        with self._read_lock:
            if not self.path.exists():
                self._close_reader()
                return []
            deadline = time.monotonic() + SEARCH_SECONDS
            try:
                if self._reader is None:
                    c = sqlite3.connect(_uri(self.db.path, True), uri=True, timeout=5, check_same_thread=False)
                    c.row_factory = sqlite3.Row
                    c.execute("PRAGMA cache_size=-16384")
                    c.execute(f"ATTACH DATABASE ? AS {SCHEMA}", (_uri(self.path, True),))
                    self._reader = c
                self._reader.set_progress_handler(lambda: int(time.monotonic() > deadline), PROGRESS_STEPS)
                try:
                    # Ook van buitenaf afbreken (sinds 10.0b3): de voortgangsfunctie komt alleen tussen de stappen
                    # van een opdracht aan de beurt, en de zoekindex zit soms lang in één stap (zie db.Watch)
                    with Watch(self._reader, SEARCH_SECONDS):
                        return self._reader.execute(sql, args).fetchall()
                finally:
                    self._reader.set_progress_handler(None, 0)
            except sqlite3.Error as e:
                if time.monotonic() > deadline:
                    raise TooSlow(str(e)) from e
                self._close_reader()  # kapot of net weggehaald bestand: de volgende keer opnieuw openen
                raise


class TooSlow(sqlite3.OperationalError):
    """Zoeken in de omschrijvingen afgebroken: het duurde te lang."""
    too_slow = True
