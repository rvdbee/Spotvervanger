"""Externe black- en whitelists (sinds 10.1b3), en hoe ze samengaan met je eigen lijsten.

Een lijst is een bestand op een website met sleutels van spotters, in de vorm die Spotnet gebruikt:

    <Keys><Key Name="naam">sleutel in base64</Key> ... </Keys>

Wie op een blacklist staat: zijn spots zie je niet meer (db.HIDE_LIST). Verborgen, niet gewist: zet je de lijst uit,
dan zijn ze er meteen weer. Wie op een whitelist staat, krijgt in het spotvenster een merkje; verder verandert er niets.

Voorrang: eerst wat je zelf kiest (blokkeren of vertrouwen bij een spot), dan de externe blacklists, dan de externe
whitelists. Staat iemand op allebei, dan telt dus de blacklist, behalve als jij hem vertrouwt.

Vergelijken gaat op de hele sleutel, niet op naam: een naam kan iedereen gebruiken. De namen in een lijst bewaren we
niet; van de sleutels alleen de vingerafdruk (spotnet.key_fingerprint).

Ophalen: de twee lijsten van Spotnet staan standaard aan, een lijst die je zelf toevoegt pas als je hem aanzet. Alleen
van een lijst die aan staat haalt de app elke 24 uur een nieuwe versie op: een gewone aanvraag voor het bestand, zonder
cookies of iets anders over jou of de app. Ook geen If-None-Match of If-Modified-Since: daarmee geef je terug wat de
website eerder stuurde, en dat kan voor elke bezoeker anders zijn. Lukt het niet, of is wat er terugkomt geen lijst of
een lege, dan blijft de vorige versie gelden.

De sleutels staan in de database (ext_keys), zodat ook het ophaalproces nieuwe spots meteen kan beoordelen. In
spot_keys staat bij elke spotter het resultaat (listed). Verandert dat, dan gaan de spots zelf mee in korte stappen
(DB.apply_lists); wat nog moet, staat in de database, zodat afsluiten halverwege niets overslaat."""
from __future__ import annotations

import base64
import binascii
import logging
import sqlite3
import threading
import time

import httpx
from defusedxml import ElementTree as SafeET

from . import runtime
from .i18n import N_
from .spotnet import MAX_KEY_BITS, key_fingerprint

log = logging.getLogger("spotapp")

BLACK, WHITE = "black", "white"
# De lijsten die de app zelf kent: soort, naam en adres. Het adres kun je wijzigen; weghalen kan niet, uitzetten wel.
BUILTIN = {
    "spotnet-black": (BLACK, N_("Blacklist van Spotnet"), "https://spotlist.store/spotnet/blacklist.xml"),
    "spotnet-white": (WHITE, N_("Whitelist van Spotnet"), "https://spotlist.store/spotnet/whitelist.xml"),
}
EVERY = 24 * 3600         # zo vaak een nieuwe versie ophalen...
RETRY = 3600              # ...en na een mislukte poging: zo lang wachten
MAX_BYTES = 10 << 20      # de lijsten van Spotnet zijn 75 tot 90 kB
MAX_SECONDS = 60          # zo lang mag het ophalen van één lijst hooguit duren
MAX_LISTS, MAX_NAME, MAX_URL = 20, 60, 500
MAX_REDIRECTS = 3
SHOWN = 300               # zoveel spotters van een lijst op de pagina
NOTICE_KEY = "lists_notice"   # runtime: je hebt de melding over de lijsten gezien

# Staat deze sleutel op een externe blacklist die aan staat? {} = de kolom of parameter met de vingerafdruk
ON_BLACKLIST = ("EXISTS (SELECT 1 FROM ext_keys e JOIN ext_lists l ON l.id = e.list "
                "WHERE e.fingerprint = {} AND l.kind = 'black' AND l.enabled != 0)")
_WANTED = f"(trusted = 0 AND {ON_BLACKLIST.format('spot_keys.fingerprint')})"


class ListError(Exception):
    """Een melding voor de interface (Nederlands, al ingevuld; app.py vertaalt hem)."""


def _nl(text: str, **values) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# --- in de database (binnen de transactie van de aanroeper) ---
def seed(c: sqlite3.Connection) -> None:
    """De lijsten die de app zelf kent, in een database die ze nog niet heeft."""
    c.executemany("INSERT INTO ext_lists(kind, builtin, url, enabled) VALUES (?, ?, ?, 1)",
                  [(kind, key, url) for key, (kind, _, url) in BUILTIN.items()])


def mark(c: sqlite3.Connection, where: str = "1", args: tuple = ()) -> tuple[int, int | None]:
    """Zet bij de spotters (spot_keys) of er een externe blacklist voor ze geldt. Geeft hoeveel er veranderden, en de
    oudste spot (tijdstempel) van wie er nu op staat en eerst niet (None = niemand)."""
    first = c.execute(f"SELECT MIN(first) FROM spot_keys WHERE ({where}) AND listed = 0 AND {_WANTED}", args).fetchone()[0]
    n = c.execute(f"UPDATE spot_keys SET listed = {_WANTED} WHERE ({where}) AND listed != {_WANTED}", args).rowcount
    return max(n, 0), first


def export_state(c: sqlite3.Connection) -> dict:
    """Je lijsten en wie je vertrouwt, voor een export (transfer.py). De sleutels op de lijsten niet: die haalt het
    andere apparaat zelf op."""
    return {"lists": [dict(zip(("kind", "builtin", "name", "url", "enabled"), r)) for r in c.execute(
                "SELECT kind, builtin, name, url, enabled FROM ext_lists ORDER BY id")],
            "trusted": [r[0] for r in c.execute("SELECT fingerprint FROM spot_keys WHERE trusted != 0 ORDER BY id")]}


def import_state(c: sqlite3.Connection, state, here: dict) -> None:
    """Zet die in een nieuwe database, elk opnieuw nagekeken. Een lijst met een adres dat dit apparaat nog niet
    gebruikt (here: export_state van nu) komt erbij, maar staat uit: het adres komt uit het bestand."""
    if not isinstance(state, dict):
        return
    known = {(x["kind"], x["url"]) for x in here["lists"] if x["enabled"]} | {(k, u) for k, _, u in BUILTIN.values()}
    for x in state.get("lists") if isinstance(state.get("lists"), list) else []:
        if not isinstance(x, dict):
            continue
        builtin = x.get("builtin") if isinstance(x.get("builtin"), str) and x.get("builtin") in BUILTIN else ""
        kind = BUILTIN[builtin][0] if builtin else x.get("kind")
        try:
            url = check_url(x.get("url"))
            name = "" if builtin else clean_name(x.get("name"))
        except ListError:
            continue
        on = int(bool(x.get("enabled")) and (kind, url) in known)
        if builtin:
            c.execute("UPDATE ext_lists SET url = ?, enabled = ? WHERE builtin = ?", (url, on, builtin))
        elif kind in (BLACK, WHITE) and c.execute("SELECT COUNT(*) FROM ext_lists").fetchone()[0] < MAX_LISTS:
            c.execute("INSERT INTO ext_lists(kind, name, url, enabled) SELECT ?, ?, ?, ? WHERE NOT EXISTS "
                      "(SELECT 1 FROM ext_lists WHERE kind = ? AND url = ?)", (kind, name, url, on, kind, url))
    trusted = state.get("trusted")
    c.executemany("UPDATE spot_keys SET trusted = ? WHERE fingerprint = ? AND blocked = 0",
                  [(int(time.time()), fp) for fp in (trusted if isinstance(trusted, list) else []) if isinstance(fp, str)])


# --- een lijst ophalen en lezen ---
def check_url(url) -> str:
    url = str(url or "").strip()
    try:
        u = httpx.URL(url)
        ok = u.scheme == "https" and bool(u.host) and not u.userinfo and len(url) <= MAX_URL and url.isprintable()
    except (httpx.InvalidURL, ValueError):
        ok = False
    if not ok:
        raise ListError(N_("Vul het adres van de lijst in; het begint met https://"))
    return url


def clean_name(name) -> str:
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in str(name or "")).split())[:MAX_NAME].strip()
    if not name:
        raise ListError(N_("Geef de lijst een naam"))
    return name


def fetch(url: str, transport: httpx.BaseTransport | None = None) -> bytes:
    """Haalt een lijst op. Alleen https, ook na een doorverwijzing, niet meer dan MAX_BYTES, en alles bij elkaar niet
    langer dan MAX_SECONDS (plus hooguit één keer wachten op de server)."""
    host = httpx.URL(url).host
    end = time.monotonic() + MAX_SECONDS
    more = {"transport": transport} if transport else {"verify": runtime.ssl_context()}

    def slow() -> ListError:
        return ListError(_nl(N_("{host} antwoordt te langzaam"), host=host))
    try:
        for _ in range(MAX_REDIRECTS + 1):
            url = check_url(url)
            left = end - time.monotonic()
            if left <= 0:  # de tijd loopt over de doorverwijzingen heen (sinds 10.1.1)
                raise slow()
            # Elke keer een nieuwe client: dan gaat er ook na een doorverwijzing geen cookie mee
            with (httpx.Client(timeout=min(20.0, left), headers={"User-Agent": "Spotvervanger"}, **more) as c,
                  c.stream("GET", url) as r):
                if r.has_redirect_location:
                    url = str(r.url.join(r.headers["location"]))
                    continue
                if r.status_code != 200:
                    raise ListError(_nl(N_("{host} gaf een fout (HTTP {status})"), host=host, status=r.status_code))
                raw = bytearray()
                # Elk stukje zoals het binnenkomt (sinds 10.1.1). Met een vaste grootte kwam er pas iets na 64 kB: een
                # server die druppelt, hield het ophalen dan vast tot ver voorbij de grens, en daarmee alle lijsten.
                for part in r.iter_bytes():
                    raw += part
                    if len(raw) > MAX_BYTES:
                        raise ListError(N_("De lijst is te groot"))
                    if time.monotonic() > end:
                        raise slow()
                return bytes(raw)
    except (httpx.HTTPError, httpx.InvalidURL, OSError) as e:
        if isinstance(e, httpx.TimeoutException) and time.monotonic() >= end:
            raise slow() from None
        log.info("Lijst ophalen bij %s: %s", host, e)
        raise ListError(_nl(N_("{host} is niet bereikbaar"), host=host)) from None
    raise ListError(_nl(N_("{host} verwijst te vaak door"), host=host))


def parse(raw: bytes) -> tuple[set[str], int]:
    """(vingerafdrukken, aantal onleesbare regels). ListError als het geen lijst is, of als er niets in staat."""
    try:
        root = SafeET.fromstring(raw)
    except Exception:  # noqa: BLE001 - geen XML, of met een DTD of entiteiten (die weigert defusedxml)
        raise ListError(N_("Op dit adres staat geen lijst zoals die van Spotnet")) from None
    found, bad = set(), 0
    for el in root.iter("Key"):
        try:
            modulus = base64.b64decode("".join((el.text or "").split()), validate=True)
        except (binascii.Error, ValueError):
            modulus = b""
        if 64 <= int.from_bytes(modulus, "big").bit_length() <= MAX_KEY_BITS:
            found.add(key_fingerprint(modulus))
        else:
            bad += 1
    if not found:
        raise ListError(N_("Op dit adres staat geen lijst zoals die van Spotnet") if root.tag != "Keys"
                        else N_("Deze lijst is leeg"))
    return found, bad


class ExtLists:
    """Houdt de lijsten bij: ophalen, aan- en uitzetten, en de spots laten volgen. Eén klus tegelijk, op de achtergrond;
    de interface ziet aan busy dat er iets loopt."""

    WAIT = 1.5   # zoveel seconden wacht een klik op zo'n klus: meestal is hij dan klaar

    def __init__(self, db, on_change=None):
        self.db = db
        self.on_change = on_change or (lambda: None)
        self.fetch = fetch            # de tests zetten hier een nep-internet in
        self.demo = False             # voorbeeldspots: niets ophalen, geen melding
        self._job = threading.Lock()
        self._jobs, self._count = 0, threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- op de achtergrond ---
    def start(self, delay: float = 5.0) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, args=(delay,), name="lijsten", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self, delay: float) -> None:
        while not self._stop.wait(delay):
            self._run(self._due)
            delay = 300

    def _due(self) -> None:
        self._apply()  # wat er nog lag van een vorige keer
        now = time.time()
        for x in self._rows():
            last = max(x["checked"], x["updated"])
            wait = RETRY if x["error"] else EVERY
            # (last > now: de klok is teruggezet; dan ook gewoon weer ophalen)
            if x["enabled"] and not self._stop.is_set() and (last > now or now - last >= wait):
                self._refresh(x)

    def _run(self, job, *args) -> None:
        with self._count:
            self._jobs += 1
        try:
            with self._job:
                job(*args)
        except Exception as e:  # noqa: BLE001 - op de achtergrond: de volgende ronde opnieuw
            log.warning("Lijsten bijwerken mislukt: %s", e)
        finally:
            with self._count:
                self._jobs -= 1

    def _soon(self, job, *args) -> None:
        t = threading.Thread(target=self._run, args=(job, *args), name="lijst-klus", daemon=True)
        t.start()
        t.join(self.WAIT)

    @property
    def busy(self) -> bool:
        return self._jobs > 0

    def _apply(self) -> None:
        if self.db.apply_lists(0.02):
            self.on_change()

    # --- ophalen ---
    def _rows(self) -> list[dict]:
        return [dict(r) for r in self.db.conn().execute("SELECT * FROM ext_lists ORDER BY id")]

    def _row(self, lid: int) -> dict:
        row = self.db.conn().execute("SELECT * FROM ext_lists WHERE id = ?", (int(lid),)).fetchone()
        if not row:
            raise ListError(N_("Deze lijst is er niet (meer)"))
        return dict(row)

    def _load(self, url: str) -> set[str]:
        if self.demo:
            raise ListError(N_("In de demo haalt Spotvervanger geen lijsten op"))
        keys, bad = parse(self.fetch(url))
        if bad:
            log.info("Lijst %s: %s sleutels, %s onleesbaar (overgeslagen)", url, len(keys), bad)
        return keys

    def _refresh(self, x: dict) -> None:
        """Eén lijst ophalen. Lukt het niet, dan blijft wat we hadden."""
        try:
            keys = self._load(x["url"])
        except ListError as e:
            with self.db.conn() as c:
                c.execute("UPDATE ext_lists SET checked = ?, error = ? WHERE id = ? AND url = ?",
                          (int(time.time()), str(e), x["id"], x["url"]))
            return
        self._store(x["id"], x["url"], keys)
        self._apply()

    @staticmethod
    def _put(c: sqlite3.Connection, lid: int, url: str, keys: set[str]) -> None:
        """De sleutels van één lijst vervangen door wat er net is opgehaald, binnen een wijziging (DB.change_lists)."""
        now = int(time.time())
        # Intussen verwijderd of een ander adres gekregen: dan hoort dit er niet meer bij
        if not c.execute("UPDATE ext_lists SET checked = ?, updated = ?, error = '' WHERE id = ? AND url = ?",
                         (now, now, lid, url)).rowcount:
            return
        have = {r[0] for r in c.execute("SELECT fingerprint FROM ext_keys WHERE list = ?", (lid,))}
        c.executemany("DELETE FROM ext_keys WHERE fingerprint = ? AND list = ?", [(k, lid) for k in have - keys])
        c.executemany("INSERT INTO ext_keys(fingerprint, list) VALUES (?, ?)", [(k, lid) for k in keys - have])

    def _store(self, lid: int, url: str, keys: set[str]) -> None:
        self.db.change_lists(lambda c: self._put(c, lid, url, keys))

    def refresh(self) -> None:
        """Nu bijwerken: elke lijst die aan staat."""
        def job():
            for x in self._rows():
                if x["enabled"] and not self._stop.is_set():
                    self._refresh(x)
        self._soon(job)

    # --- wijzigen ---
    def _same(self, kind: str, url: str, but: int = 0) -> None:
        if self.db.conn().execute("SELECT 1 FROM ext_lists WHERE kind = ? AND url = ? AND id != ?",
                                  (kind, url, but)).fetchone():
            raise ListError(N_("Deze lijst staat er al"))

    def add(self, kind: str, name: str, url: str) -> int:
        """Een eigen lijst erbij. Eerst ophalen, zodat meteen blijkt of het adres klopt; hij staat nog uit."""
        if kind not in (BLACK, WHITE):
            raise ListError(N_("Kies of het een blacklist of een whitelist is"))
        name, url = clean_name(name), check_url(url)
        self._same(kind, url)
        if len(self._rows()) >= MAX_LISTS:
            raise ListError(_nl(N_("Er kunnen hooguit {n} lijsten zijn"), n=MAX_LISTS))
        keys = self._load(url)
        new = []

        def change(c):  # de lijst en zijn sleutels in één keer (sinds 10.1.1): nooit een lijst die leeg lijkt
            new.append(c.execute("INSERT INTO ext_lists(kind, name, url) VALUES (?, ?, ?)", (kind, name, url)).lastrowid)
            self._put(c, new[0], url, keys)
        self.db.change_lists(change)
        return new[0]

    def change(self, lid: int, enabled: bool | None = None, name: str | None = None, url: str | None = None) -> None:
        x = self._row(lid)
        if name is not None and not x["builtin"] and clean_name(name) != x["name"]:
            with self.db.conn() as c:
                c.execute("UPDATE ext_lists SET name = ? WHERE id = ?", (clean_name(name), x["id"]))
        if url is not None and x["builtin"] and not url.strip():
            url = BUILTIN[x["builtin"]][2]  # leeg = terug naar het gewone adres
        if url is not None and check_url(url) != x["url"]:
            url = check_url(url)
            self._same(x["kind"], url, x["id"])
            keys = self._load(url)  # lukt dat niet, dan blijft het oude adres staan

            def change(c):  # het adres en zijn sleutels in één keer (sinds 10.1.1): nooit het nieuwe adres met de oude
                c.execute("UPDATE ext_lists SET url = ? WHERE id = ?", (url, x["id"]))
                self._put(c, x["id"], url, keys)
            self.db.change_lists(change)
        if enabled is not None and bool(enabled) != bool(x["enabled"]):
            self.db.change_lists(lambda c: c.execute("UPDATE ext_lists SET enabled = ? WHERE id = ?",
                                                     (int(bool(enabled)), x["id"])))
        self._soon(self._due)  # de spots laten volgen, en een lijst die net aan ging zo nodig eerst ophalen

    def remove(self, lid: int) -> None:
        x = self._row(lid)
        if x["builtin"]:
            raise ListError(N_("Deze lijst kun je uitzetten, maar niet verwijderen"))

        def change(c):
            c.execute("DELETE FROM ext_lists WHERE id = ?", (x["id"],))
            c.execute("DELETE FROM ext_keys WHERE list = ?", (x["id"],))
        self.db.change_lists(change)
        self._soon(self._apply)

    # --- voor de interface ---
    def notice(self) -> bool:
        """Moet de melding er komen dat deze lijsten aan staan (één keer, met een knop om ze uit te zetten)?"""
        c = self.db.conn()
        return (not self.demo and not c.execute("SELECT 1 FROM runtime WHERE key = ?", (NOTICE_KEY,)).fetchone()
                and c.execute("SELECT 1 FROM ext_lists WHERE builtin != '' AND enabled != 0").fetchone() is not None)

    def seen(self, off: bool = False) -> None:
        self.db.runtime_set(NOTICE_KEY, int(time.time()))
        if off:
            self.db.change_lists(lambda c: c.execute("UPDATE ext_lists SET enabled = 0 WHERE builtin != ''"))
            self._soon(self._apply)

    def view(self) -> dict:
        hidden = self.db.hidden_by_key()
        out = []
        for x in self._rows():
            ids = [r[0] for r in self.db.conn().execute(
                "SELECT k.id FROM ext_keys e JOIN spot_keys k ON k.fingerprint = e.fingerprint WHERE e.list = ?", (x["id"],))]
            n = self.db.conn().execute("SELECT COUNT(*) FROM ext_keys WHERE list = ?", (x["id"],)).fetchone()[0]
            out.append({k: x[k] for k in ("id", "kind", "url", "checked", "updated", "error")} | {
                "builtin": bool(x["builtin"]), "name": BUILTIN[x["builtin"]][1] if x["builtin"] in BUILTIN else x["name"],
                "enabled": bool(x["enabled"]), "keys": n, "known": len(ids),
                "hidden": sum(hidden.get(i, 0) for i in ids) if x["kind"] == BLACK and x["enabled"] else 0})
        return {"lists": out, "trusted": self.db.trusted_keys(), "busy": self.busy, "demo": self.demo}

    def spotters(self, lid: int) -> dict:
        """Wie er van deze lijst in je database voorkomt, met het aantal spots dat daardoor verborgen is."""
        x = self._row(lid)
        hidden = self.db.hidden_by_key()
        rows = [dict(r) for r in self.db.conn().execute(
            "SELECT k.id, k.fingerprint, k.spotter, k.name, k.n AS spots, k.trusted, k.blocked FROM ext_keys e "
            "JOIN spot_keys k ON k.fingerprint = e.fingerprint WHERE e.list = ?", (x["id"],))]
        for r in rows:
            r.update(hidden=hidden.get(r.pop("id"), 0), trusted=bool(r["trusted"]), blocked=bool(r["blocked"]))
        rows.sort(key=lambda r: (-r["hidden"], -r["spots"], r["name"].lower()))
        return {"id": x["id"], "kind": x["kind"], "count": len(rows), "items": rows[:SHOWN]}

    def white_names(self, fingerprint: str) -> list[str]:
        """Op welke whitelists die aan staan staat deze spotter? Niet als ook een blacklist voor hem geldt."""
        return [BUILTIN[r["builtin"]][1] if r["builtin"] in BUILTIN else r["name"] for r in self.db.conn().execute(
            "SELECT l.builtin, l.name FROM ext_keys e JOIN ext_lists l ON l.id = e.list JOIN spot_keys k "
            "ON k.fingerprint = e.fingerprint WHERE e.fingerprint = ? AND l.kind = 'white' AND l.enabled != 0 "
            "AND k.listed = 0 ORDER BY l.id", (fingerprint,))]
