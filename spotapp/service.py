"""Bedrijfslogica: spots synchroniseren, NZB's ophalen en naar het downloadprogramma sturen."""
from __future__ import annotations

import bisect
import hashlib
import logging
import multiprocessing
import os
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path

from .db import CACHE_MB_BULK, DB, HIDE_WITHDRAWN, ID_MASK, POSTED_ARTNUM, spot_id
from .i18n import N_, fmt, tr
from .nntp import NNTP, NNTPError, login_tip
from .releases import Prefs
from . import downloader as dl
from .nzbfolder import NzbFolder
from .nzbget import NzbGet
from .sab import Sab, SabError
from . import signing, spotnet
from .spotnet import (SPOT_GROUP, COMMENT_GROUP, MODERATOR, Withdrawal, check_header, genre_of, owner_of,
                      parse_withdrawal, parse_xover_header, spotter_id, strip_angle, withdraw_target, within_window)

log = logging.getLogger("spotapp")
LOW_KEY = SPOT_GROUP + ":low"
LOW_STAMP_KEY = SPOT_GROUP + ":lowstamp"
_HASH_NAME = re.compile(r"[0-9a-f]{64}")  # naam van een bewaarde NZB of afbeelding sinds 9.2 (zie _safe)
FULL_CACHE_BYTES = 64 << 20  # geheugen voor de laatst geopende spots (omschrijving, NZB-verwijzingen)
SWEEP_KEY = "withdraw_sweep"  # eenmalig opruimen van intrekberichten die als spot zijn opgeslagen
# Spotteridentiteit van oudere spots aanvullen (sinds 9.3b5, zie SpotService._backfill)
BACKFILL_KEY = "id_backfill"        # voortgang; alleen het ophaalproces schrijft hierin
BACKFILL_PAUSE = "id_backfill_pause"  # gepauzeerd (tot Hervatten of de volgende start); alleen de interface
RECHECK = 500                       # zoveel artikelnummers onder de stand loopt elke ronde opnieuw na (sinds 9.6.2)
# De server meldt een lager nieuwste bericht dan waar het ophalen stond: dezelfde server die even achterloopt, of een
# andere server? (zie SpotService._same_server; sinds 9.6.4 met een derde uitkomst: niet te zeggen)
SAME, OTHER, UNSURE = "same", "other", "unsure"
CHECK_BACK = (500, 5000, 50000)     # behalve de nieuwste ook een spot zoveel nummers lager: die houdt een server
                                    # die achterloopt niet achter, en op een andere server staat daar iets anders
UNSURE_KEY = "sync_unsure"          # runtime: {"since": tijdstip, "rounds": n} zolang de server het antwoord schuldig blijft
UNSURE_ROUNDS = 3                   # na zoveel rondes zonder antwoord...
UNSURE_SECONDS = 3600               # ...en minstens zo lang: toch opnieuw beginnen (anders blijft het ophalen hangen)
SYNC_NOW = "sync_now"               # op Vernieuwen geklikt terwijl het aanvullen loopt: eerst nieuwe spots
BACKFILL_FORWARD = 300              # ...en anders zo vaak (seconden) tussendoor kijken naar nieuwe spots
# Reacties worden alleen op verzoek opgehaald, per spot: we zoeken in free.usenet naar berichten
# die naar de spot verwijzen, van een dag voor tot zoveel dagen na het plaatsen van de spot.
COMMENT_DAYS = 30
COMMENT_LEAD = 86400
MAX_MARKS = 4096                    # zoveel meetpunten (artikelnummer, datum) onthoudt de app om reacties snel te vinden
IMAGE_EXTS = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp"}


def _app_version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


NEWSREADER = ("Spotvervanger " + _app_version()).strip()  # in de kop X-Newsreader van eigen reacties


def post_host(settings: dict) -> str:
    """De server om reacties te plaatsen. Leeg bij Instellingen: bij Eweka post.eweka.nl (news.eweka.nl weigert
    plaatsen met '440 Posting Not Allowed'; Spotnet stelt het net zo in), anders dezelfde server als voor het
    lezen. Poort en inlog zijn dezelfde."""
    host = str(settings.get("nntp_post_host") or "").strip()
    if host:
        return host
    main = str(settings.get("nntp_host") or "").strip()
    return "post.eweka.nl" if main.lower().rstrip(".").endswith(".eweka.nl") else main


def _connection_problem(e: Exception) -> bool:
    return isinstance(e, OSError) or (isinstance(e, NNTPError) and e.code in (0, 400, 503))


def _unsupported(e: NNTPError) -> bool:
    """Foutcode op een commando terwijl de verbinding gewoon openblijft (bijv. 500, 501, 503)."""
    return e.code not in (0, 400)


def _dead(row: dict) -> bool:
    """Versie 3 bewaarde een reactie die niet meer op de server stond als lege tekst zonder afzender."""
    return row["body"] == "" and not row["poster"]


def _wildmat(mid: str) -> str:
    """Zoekpatroon voor XPAT: het message-id ergens in de header. Tekens met een speciale betekenis
    worden '?', een extra controle filtert daarna eventuele verkeerde treffers weg."""
    return "*" + re.sub(r"[*?\[\]\\\s]", "?", mid) + "*"


class MaybePosted(NNTPError):
    """Het laatste bericht is verstuurd, maar de server gaf geen antwoord: misschien is het toch geplaatst."""


class NNTPPool:
    """Een paar open verbindingen met de Usenet-server, zodat het openen van een spot niet
    telkens opnieuw hoeft te verbinden en in te loggen."""

    def __init__(self, factory, size: int = 3, idle_timeout: float = 50.0):
        self.factory = factory
        self.idle_timeout = idle_timeout
        self._idle: list[tuple[NNTP, float]] = []
        self._lock = threading.Lock()
        self._sem = threading.BoundedSemaphore(size)

    def _take(self, fresh: bool) -> NNTP:
        if not fresh:
            with self._lock:
                while self._idle:
                    n, since = self._idle.pop()
                    if time.monotonic() - since < self.idle_timeout:
                        return n
                    n.close()
        return self.factory().connect()

    def _give(self, n: NNTP):
        with self._lock:
            self._idle.append((n, time.monotonic()))

    def run(self, fn):
        """Voert fn(verbinding) uit. Is de bewaarde verbinding inmiddels verbroken, dan
        één keer opnieuw met een verse verbinding."""
        with self._sem:
            for attempt in (0, 1):
                n = self._take(fresh=attempt == 1)
                try:
                    result = fn(n)
                except (OSError, NNTPError) as e:
                    if _connection_problem(e):
                        n.close()
                        if attempt == 0:
                            continue
                    else:
                        self._give(n)
                    raise
                except BaseException:
                    # Iets anders ging mis (of de app stopt), misschien halverwege een antwoord: deze verbinding
                    # niet bewaren en niet open laten staan. Een provider staat er maar een paar tegelijk toe.
                    n.close()
                    raise
                self._give(n)
                return result

    def reset(self):
        with self._lock:
            idle, self._idle = self._idle, []
        for n, _ in idle:
            n.close()


class SyncStatus:
    """Voortgang van het ophalen. De melding wordt bewaard als Nederlands sjabloon met waarden
    (msg), zodat de interface hem in de eigen taal kan tonen; message is de Nederlandse tekst."""
    def __init__(self, on_change=None):
        self.running = False
        self.msg = (N_("Nog niet gesynchroniseerd"), {})
        self.message = self.msg[0]
        self.last_run = 0
        self.added = 0
        self.error = ""
        self.phase = ""        # "backfill" tijdens het aanvullen: dan mag het ophalen van omschrijvingen gewoon door;
        #                        "fetch" als er tijdens het aanvullen even nieuwe spots worden opgehaald
        self.forwards = 0      # zo vaak zijn er tijdens het aanvullen nieuwe spots opgehaald (voor de knop Vernieuwen)
        self.on_change = on_change
        self._last_push = 0.0

    def update(self, force: bool = False, msg: tuple[str, dict] | None = None, **kw):
        if msg is not None:
            self.msg = (msg[0], dict(msg[1]))
            self.message = fmt(*self.msg)
        for k, v in kw.items():
            setattr(self, k, v)
        now = time.monotonic()
        if self.on_change and (force or now - self._last_push > 0.7):
            self._last_push = now
            try:
                self.on_change(self.to_dict())
            except Exception:  # noqa: BLE001
                log.debug("status opslaan mislukt", exc_info=True)

    def to_dict(self):
        return dict(running=self.running, message=self.message, msg=list(self.msg), last_run=self.last_run,
                    added=self.added, error=self.error, phase=self.phase, forwards=self.forwards)


def _sync_child(db_path: str, cache_dir: str, stop_event) -> None:
    """Draait in een apart proces, zodat het ophalen en verwerken van spots de
    web-interface niet vertraagt."""
    from .wintray import child_log
    child_log()  # zonder venster (systeemvak, 9.3b7): meldingen naar het logboek
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db = DB(db_path, cache_mb=CACHE_MB_BULK)
    svc = SpotService(db, Path(cache_dir))
    svc._stop = stop_event
    svc.status.on_change = lambda d: db.runtime_set("sync", d)
    try:
        svc.sync()
    except KeyboardInterrupt:  # Ctrl+C in het venster: rustig stoppen, de voortgang is al opgeslagen
        pass


def _full_size(full: spotnet.SpotFull) -> int:
    """Ruwe schatting van het geheugen van een SpotFull: de lengte van de teksten erin."""
    texts = (full.title, full.poster, full.tag, full.description, full.website, full.image_url)
    return (sum(map(len, texts)) + sum(map(len, full.nzb_segments)) + sum(map(len, full.image_segments))
            + 64 * (len(full.nzb_segments) + len(full.image_segments)) + 1024)


class SpotService:
    def __init__(self, db: DB, cache_dir: Path, nntp_factory=None, sab_transport=None):
        self.db = db
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.status = SyncStatus()
        self._sync_lock = threading.Lock()
        self._nntp_factory = nntp_factory
        self._sab_transport = sab_transport
        self._sab: tuple[tuple[str, str], Sab] | None = None  # ((adres, API-key), koppeling), zie sab()
        self._sab_lock = threading.Lock()
        self._nzbget: tuple[tuple[str, str, str], NzbGet] | None = None  # ((adres, naam, wachtwoord), koppeling)
        self._queue_seen: tuple | None = None  # (koppeling, wanneer, antwoord) van de laatst opgevraagde wachtrij
        self._queue_lock = threading.Lock()
        self.embedded = None  # de ingebouwde SABnzbd (sabembed.SabEmbed, sinds 10.0); app.py zet hem, alleen Windows
        self._stop = threading.Event()
        self._ctx = multiprocessing.get_context("spawn")
        self._proc = None
        self._child_stop = None
        self._start_lock = threading.Lock()        # start_sync: kijken of hij loopt en starten horen bij elkaar
        self.pool = NNTPPool(self.nntp)
        self._marks: list[tuple[int, int]] = []   # (artikelnummer, datum) in free.usenet, van eerdere metingen
        self._marks_lock = threading.Lock()
        self._ref_mode: str | None = None          # hoe de server naar verwijzingen laat zoeken
        self._full_cache: OrderedDict[str, tuple[spotnet.SpotFull, int]] = OrderedDict()  # (spot, grootte)
        self._full_bytes = 0
        self._full_lock = threading.Lock()
        self._key_lock = threading.Lock()
        self._post_lock = threading.Lock()   # één spot of intrekking tegelijk: nooit dubbel plaatsen
        self.image_dir = self.cache_dir.parent / "image-cache"
        self._kept: dict[Path, list[int]] = {}   # per bewaarmap: [bytes, aantal bestanden], zie _keep
        self._kept_lock = threading.Lock()
        self.demo = False                    # demo: eigen spots en intrekkingen gaan niet naar de server

    # --- verbindingen ---
    def nntp(self, host: str | None = None) -> NNTP:
        """Verbinding met de Usenet-server uit Instellingen (of met `host`, met dezelfde poort en inlog)."""
        if self._nntp_factory:
            return self._nntp_factory()
        s = self.db.settings()
        if not s["nntp_host"] or not s["nntp_user"]:
            raise NNTPError(0, N_("Vul eerst je Usenet-server en inloggegevens in bij Instellingen"))
        return NNTP(host or s["nntp_host"], int(s["nntp_port"]), bool(s["nntp_ssl"]), s["nntp_user"], s["nntp_pass"])

    def sab(self) -> Sab:
        """De koppeling met SABnzbd. Zolang adres en API-key gelijk blijven steeds dezelfde, zodat de
        verbinding wordt hergebruikt in plaats van elke keer (elke 10 seconden de wachtrij) opnieuw opgezet."""
        s = self.db.settings()
        options = {}
        if self.embedded is not None and self.embedded.enabled(s):
            # De ingebouwde SABnzbd (sinds 10.0): adres en API-key uit zijn eigen sabnzbd.ini. Is hij nog niet
            # opgehaald, dan zegt de melding wat je moet doen. Altijd rechtstreeks, nooit via een ingestelde proxy.
            key = self.embedded.link()
            self.embedded.check_listener()  # luistert er een ander programma op die poort: dan krijgt het niets
            options["trust_env"] = False
        else:
            if not s["sab_apikey"]:
                raise SabError(N_("Vul eerst de SABnzbd API-key in bij Instellingen"))
            key = (s["sab_url"], s["sab_apikey"])
        with self._sab_lock:
            if self._sab is None or self._sab[0] != key:
                # De vorige niet sluiten: misschien loopt er nog een verzoek mee. Die ruimt Python zelf op.
                self._sab = (key, Sab(key[0], key[1], transport=self._sab_transport, **options))
            return self._sab[1]

    def nzbget(self) -> NzbGet:
        """De koppeling met NZBGet (sinds 9.5), op dezelfde manier hergebruikt als die met SABnzbd."""
        s = self.db.settings()
        key = (str(s["nzbget_url"]), str(s["nzbget_user"]), str(s["nzbget_pass"]))
        with self._sab_lock:
            if self._nzbget is None or self._nzbget[0] != key:
                self._nzbget = (key, NzbGet(*key, transport=self._sab_transport))
            return self._nzbget[1]

    def downloader(self):
        """De koppeling met het gekozen downloadprogramma (Instellingen > Downloadprogramma, zie downloader.py):
        SABnzbd, NZBGet of een map. Alle drie kennen version(), prepare() en add_nzb(); een map heeft geen
        wachtrij (has_queue)."""
        s = self.db.settings()
        kind = dl.client_of(s)
        if kind == dl.NZBGET:
            return self.nzbget()
        if kind == dl.FOLDER:
            return NzbFolder(s["nzb_dir"])
        return self.sab()

    def queue(self, max_age: float = 0.0) -> dict:
        """De wachtrij van het downloadprogramma. Met max_age mag het een antwoord van hooguit zoveel seconden
        oud zijn: de pagina vraagt de wachtrij elke 10 seconden op, en het ophalen van omschrijvingen (dat wacht
        zolang er gedownload wordt) hoeft dat dan niet zelf nog eens te doen."""
        target = self.downloader()
        with self._queue_lock:
            seen = self._queue_seen
        if max_age and seen is not None and seen[0] is target and time.monotonic() - seen[1] <= max_age:
            return seen[2]
        try:
            out = target.queue()
        except Exception:
            with self._queue_lock:
                self._queue_seen = None  # niet bereikbaar: een ouder antwoord zegt dan niets meer
            raise
        with self._queue_lock:
            self._queue_seen = (target, time.monotonic(), out)
        return out

    def downloads(self) -> dict:
        """De downloads in SABnzbd voor de pagina Downloads (sinds 10.1), zie Sab.downloads."""
        return self.sab().downloads()

    def steer(self, what: str, job: str = "") -> None:
        """Een download in SABnzbd pauzeren, hervatten of annuleren; zonder nummer (alleen pauzeren en hervatten) de
        hele wachtrij. Met clear gaat de lijst met laatste downloads leeg. Wat we van de wachtrij wisten, klopt
        daarna niet meer."""
        sab = self.sab()
        try:
            if what == "clear":
                sab.clear_history()
            else:
                {"pause": sab.pause, "resume": sab.resume, "cancel": sab.cancel}[what](job)
        finally:
            with self._queue_lock:
                self._queue_seen = None

    def prefs(self) -> Prefs:
        s = self.db.settings()
        return Prefs(resolution=int(s["pref_resolution"]), max_resolution=int(s["pref_max_resolution"]),
                     prefer_nlsub=bool(s["pref_nlsub"]), require_nlsub=bool(s["pref_require_nlsub"]),
                     prefer_hdr=bool(s["pref_hdr"]), avoid_3d=bool(s["pref_avoid_3d"]))

    # --- synchronisatie ---
    def sync(self, chunk: int = 10000) -> int:
        """Haalt eerst nieuwe spots op en vult daarna de geschiedenis aan (achteruit,
        hervat waar hij gebleven was). Zo staan nieuwe spots er altijd snel in."""
        if not self._sync_lock.acquire(blocking=False):
            return 0
        st = self.status
        st.update(force=True, running=True, error="", added=0, forwards=0, msg=(N_("Verbinden met Usenet-server..."), {}))
        try:
            days, cutoff = self._history_cutoff()
            with self.nntp() as n:
                _, first, last = n.group(SPOT_GROUP)
                done_upto = self.db.get_last(SPOT_GROUP)
                unsure = self.db.runtime_get(UNSURE_KEY)
                if done_upto > last >= first:
                    # De server meldt een lager nieuwste bericht dan waar we al waren. Dat doet dezelfde server
                    # soms even (sinds 9.6.2 herkend): dan daar verder, zonder de hele geschiedenis opnieuw.
                    which = self._same_server(n, last, first)
                    if which == UNSURE and not self._waited_enough(unsure):
                        # Geen van de controleberichten gaf antwoord (sinds 9.6.4): dat zegt niets over de server.
                        # Er valt deze ronde toch niets nieuws te halen, dus de volgende ronde opnieuw kijken.
                        log.warning("De server meldt %d als nieuwste bericht in %s, het ophalen stond al op %d, en hij "
                                    "geeft geen van de controleberichten: de volgende ronde opnieuw", last, SPOT_GROUP,
                                    done_upto)
                        st.update(msg=(N_("De Usenet-server loopt even achter: straks opnieuw"), {}))
                        return 0
                    if which == SAME:
                        log.warning("De server meldt %d als nieuwste bericht in %s, het ophalen stond al op %d: daar "
                                    "verder", last, SPOT_GROUP, done_upto)
                        self.db.set_last(SPOT_GROUP, last)
                        done_upto = last
                if unsure:
                    self.db.runtime_set(UNSURE_KEY, None)
                if not done_upto or done_upto < first or done_upto > last:
                    # Eerste keer: vanaf de nieuwste spot achteruit werken. Ook als de stand niet bij deze
                    # server past (hoger dan zijn nieuwste bericht, en onder onze nummers staan daar andere
                    # berichten): anders zou er nooit meer iets nieuws komen.
                    self.db.set_last(SPOT_GROUP, last)
                    self.db.set_last(LOW_KEY, last + 1)
                    self.db.set_last(LOW_STAMP_KEY, 0)
                else:
                    self._forward(n, done_upto, last, chunk)
                try:
                    self._sweep_withdrawals(n)
                except (NNTPError, OSError):
                    raise  # verbinding weg: de volgende keer verder waar hij was
                except Exception:  # noqa: BLE001 - een fout hierin mag het ophalen van spots nooit tegenhouden
                    log.exception("Opruimen van intrekberichten mislukt")
                    self.db.runtime_set(SWEEP_KEY, {"done": True, "failed": True})
                low = self.db.get_last(LOW_KEY)
                low_stamp = self.db.get_last(LOW_STAMP_KEY)
                if not low:  # database van een oudere versie
                    low, low_stamp = self.db.oldest()
                    low = low or last + 1
                rounds = 0
                while low > first and (not cutoff or not low_stamp or low_stamp > cutoff) and not self._stop.is_set():
                    start = max(first, low - chunk)
                    hdrs = n.xover(start, low - 1)
                    added, oldest = self._store(hdrs, n)
                    st.added += added
                    low = start
                    if oldest and (not low_stamp or oldest < low_stamp):
                        low_stamp = oldest
                    self.db.set_last(LOW_KEY, low)
                    self.db.set_last(LOW_STAMP_KEY, low_stamp)
                    pct = 100 * (last - low) / max(1, last - first)
                    st.update(msg=(N_("Geschiedenis ophalen: terug tot {date} · {n} spots erbij · {pct}%"),
                                   {"date": low_stamp, "n": st.added, "pct": float(pct)}))
                    rounds += 1
                    # De periode kan tussendoor veranderen (Instellingen): korter = hier stoppen en straks
                    # opruimen, langer of alles = gewoon doorgaan. Zo is er geen herstart nodig.
                    days, cutoff = self._history_cutoff()
                    if rounds % 25 == 0:  # tussendoor nieuwe spots meenemen
                        _, _, last2 = n.group(SPOT_GROUP)
                        self._forward(n, self.db.get_last(SPOT_GROUP), last2, chunk)
                        self._refresh_hidden()
                history_done = not self._stop.is_set()  # de lus stopt alleen eerder als de app afsluit
                if days and self.db.prune(days + 7):
                    # Teruggezette markering, zodat een latere langere periode weer aansluit
                    low, low_stamp = self.db.oldest()
                    if low:
                        self.db.set_last(LOW_KEY, low)
                        self.db.set_last(LOW_STAMP_KEY, low_stamp)
                if history_done:  # geschiedenis compleet: nu de spotteridentiteit van oudere spots aanvullen
                    self._refresh_hidden()
                    self._backfill(n, first, last, chunk)
            self._refresh_hidden()
            done = N_("Gestopt: {n} nieuwe spots") if self._stop.is_set() else N_("Klaar: {n} nieuwe spots")
            st.update(msg=(done, {"n": st.added}))
            return st.added
        except Exception as e:  # noqa: BLE001
            log.exception("sync mislukt")
            st.update(error=str(e), msg=(N_("Synchroniseren mislukt: {err}"), {"err": str(e)}))
            return st.added
        finally:
            st.update(force=True, running=False, phase="", last_run=int(time.time()))
            self._sync_lock.release()

    def _history_cutoff(self) -> tuple[int, int]:
        """(dagen, tijdstempel) van 'Geschiedenis ophalen'; 0 = alles. Steeds opnieuw gelezen: het ophalen draait
        in een eigen proces, en de instelling kan intussen in de interface veranderen."""
        days = max(0, int(self.db.settings().get("history_days") or 0))
        return days, (int(time.time()) - days * 86400 if days else 0)

    def _refresh_hidden(self):
        """Wie inmiddels genoeg spots heeft (of lang genoeg actief is), is geen nieuwe afzender meer."""
        try:
            self.db.refresh_new_posters()
        except sqlite3.OperationalError as e:  # database even bezet: de volgende keer
            log.warning("Nieuwe afzenders bijwerken lukte niet: %s", e)

    def _same_server(self, n: NNTP, upto: int, first: int = 1) -> str:
        """Hoort de stand van het ophalen bij deze server? SAME als hij onder een artikelnummer dat wij kennen
        hetzelfde bericht heeft (artikelnummers verschillen per server), OTHER als daar andere berichten staan, en
        UNSURE als hij op geen van die nummers antwoord geeft. We vragen de nieuwste spots die we hebben, en een paar
        veel lagere nummers erbij: een server die achterloopt, houdt juist de nieuwste nog even achter."""
        known = self.db.newest_known(upto)
        for back in CHECK_BACK:
            if upto - back >= first:
                known += self.db.newest_known(upto - back, limit=2)
        known = list(dict.fromkeys(known))
        heads = n.xover_each([num for num, _ in known]) if known else []
        answers = [strip_angle(h["messageid"]) == mid for (_, mid), h in zip(known, heads) if h]
        return SAME if any(answers) else OTHER if answers else UNSURE

    def _waited_enough(self, unsure) -> bool:
        """Telt een ronde waarin niet te zeggen was of dit dezelfde server is. True als dat al zo vaak en zo lang
        zo is dat we er niet meer op wachten: dan begint het ophalen op deze server opnieuw, zoals bij een andere
        server. Zonder die grens zou er op een echt andere server nooit meer iets nieuws komen."""
        now = int(time.time())
        ok = isinstance(unsure, dict) and isinstance(unsure.get("since"), int) and isinstance(unsure.get("rounds"), int)
        since, rounds = (unsure["since"], unsure["rounds"] + 1) if ok and unsure["since"] <= now else (now, 1)
        if rounds >= UNSURE_ROUNDS and now - since >= UNSURE_SECONDS:
            return True
        self.db.runtime_set(UNSURE_KEY, {"since": since, "rounds": rounds})
        return False

    def _forward(self, n: NNTP, done_upto: int, last: int, chunk: int):
        # Eerst de laatste nummers onder de stand nog eens, ook als de server niets nieuws meldt (sinds 9.6.2):
        # een server meldt soms al een nieuwste bericht terwijl hij de berichten zelf nog niet geeft.
        upto = min(done_upto, last)
        self.status.added += self._fetch_late(n, max(1, upto - RECHECK + 1), upto)
        top = self.db.newest_artnum()
        start = done_upto + 1
        while start <= last:
            end = min(start + chunk - 1, last)
            self.status.update(msg=(N_("Nieuwe spots ophalen ({n} van {total})"), {"n": end - done_upto, "total": last - done_upto}))
            # Onder het hoogste nummer dat we al hebben (na een stap terug van de server): als laatkomers
            self.status.added += (self._fetch_late if start <= top else self._fetch_range)(n, start, end)
            self.db.set_last(SPOT_GROUP, end)
            start = end + 1

    def _fetch_range(self, n: NNTP, start: int, end: int) -> int:
        added, _ = self._store(n.xover(start, end), n)
        return added

    def _fetch_late(self, n: NNTP, start: int, end: int) -> int:
        """Een bereik dat we al gehad hebben nog eens nalopen. Wat er al staat, slaan we over; wat de server nu wel
        geeft, komt er alsnog bij. Zo'n spot heeft een nummer onder dat van spots die je al zag: db.add_late
        onthoudt hem, zodat hij toch als nieuw telt."""
        if start > end:
            return 0
        hdrs = n.xover(start, end)
        have = self.db.spots_by_messageid([strip_angle(h["messageid"]) for h in hdrs])
        fresh = [h for h in hdrs if strip_angle(h["messageid"]) not in have]
        if not fresh:
            return 0
        added, _ = self._store(fresh, n)
        if added:
            got = self.db.spots_by_messageid([strip_angle(h["messageid"]) for h in fresh])
            self.db.add_late([r["artnum"] for r in got.values()])
            log.info("%d spots alsnog opgehaald in %s (de server gaf ze eerder niet)", added, SPOT_GROUP)
        return added

    def _store(self, hdrs: list[dict], n: NNTP | None = None) -> tuple[int, int]:
        spots = []
        withdrawals: list[Withdrawal] = []
        oldest = 0
        skipped: list[str] = []
        for h in hdrs:
            # Een kop die niet te verwerken is, wordt overgeslagen: de rest van de partij gaat gewoon door
            try:
                subject, from_ = h.get("subject_raw", h["subject"]), h.get("from_raw", h["from"])
                w = parse_withdrawal(subject, from_, h["date"], h["messageid"])
                if w is not None:  # intrekbericht: nooit een spot
                    if w.spotter:
                        withdrawals.append(w)
                    continue
                sp = parse_xover_header(h["subject"], h["from"], h["date"], h["messageid"], h["num"])
                if sp is None:
                    continue
                sp.key, sp.sig = check_header(subject, from_, h["messageid"])
                sp.owner = spotter_id(sp.key) if sp.key else ""
            except Exception as e:  # noqa: BLE001
                skipped.append(f"{h.get('messageid', '?')} ({type(e).__name__})")
                continue
            spots.append(sp)
            if sp.stamp and (not oldest or sp.stamp < oldest):
                oldest = sp.stamp
        if skipped:
            log.warning("%d berichten in %s overgeslagen (niet te verwerken): %s", len(skipped), SPOT_GROUP,
                        ", ".join(skipped[:5]))
        # Eerst de intrekkingen bewaren: een spot uit deze zelfde partij is dan meteen verborgen
        self.db.add_withdrawals(withdrawals)
        added = 0
        for i in range(0, len(spots), 2500):  # korte schrijfacties: de interface hoeft nooit lang te wachten
            added += self._add_spots(spots[i:i + 2500])
        if withdrawals:
            self._withdraw(n, withdrawals)
        return added, oldest

    def _add_spots(self, spots: list) -> int:
        """Spots bewaren. Lukt dat niet door een waarde in één spot, dan één voor één, zonder die spot. Een bezette
        database (sqlite3.OperationalError) gaat gewoon naar boven: dan later opnieuw."""
        try:
            return self.db.add_spots(spots, genre_of)
        except (ValueError, OverflowError, TypeError, sqlite3.IntegrityError):
            pass
        added = 0
        for sp in spots:
            try:
                added += self.db.add_spots([sp], genre_of)
            except (ValueError, OverflowError, TypeError, sqlite3.IntegrityError) as e:
                log.warning("Spot %s overgeslagen (niet op te slaan): %s", sp.messageid, type(e).__name__)
        return added

    # --- intrekkingen (DISPOSE, zie spotnet.parse_withdrawal) ---
    def _withdraw(self, n: NNTP | None, ws: list[Withdrawal]) -> int:
        """Verbergt de spots die al in de database stonden en geldig zijn ingetrokken: door de moderator,
        of door de spotter zelf (zelfde sleutel als de spot, binnen 5 dagen). Wie de spot plaatste, staat
        in de From-header van de spot; die vragen we aan de server. Geeft het aantal verborgen spots."""
        targets = self.db.spots_by_messageid([w.target for w in ws])
        hide: set[str] = set()
        check: dict[str, list[Withdrawal]] = {}
        for w in ws:
            t = targets.get(w.target)
            if t is None or t["hidden"] & HIDE_WITHDRAWN:
                continue
            if w.spotter == MODERATOR:
                hide.add(w.target)
            elif within_window(w, t["stamp"]):
                check.setdefault(w.target, []).append(w)
        if check:
            # Wie de spot plaatste, staat sinds 9.3b5 bij de spot; alleen voor spots die nog niet nagekeken zijn
            # (sig 0, van een oudere versie) vragen we de From-header opnieuw aan de server.
            owners = {mid: targets[mid]["spotter"] for mid in check if targets[mid]["sig"]}
            ask = {mid: targets[mid]["artnum"] for mid in check if mid not in hide and mid not in owners}
            if ask:
                owners.update(self._owners(n, ask))
            hide |= {mid for mid, lst in check.items() if any(w.spotter == owners.get(mid) for w in lst)}
        return self.db.hide_withdrawn(sorted(hide))

    def _reread(self, n: NNTP | None, wanted: dict[str, int]) -> dict[str, dict]:
        """Headers van berichten in free.pt opnieuw ophalen: {message-id: {subject_raw, from_raw, date}}.
        Eerst op artikelnummer (XOVER, compact); wat daar niet (meer) klopt, op message-id (HEAD)."""
        out: dict[str, dict] = {}
        if n is None or not wanted:
            return out
        by_num = [(mid, num) for mid, num in wanted.items() if 0 < num < POSTED_ARTNUM]
        for (mid, _), h in zip(by_num, n.xover_each([num for _, num in by_num])):
            if h and strip_angle(h["messageid"]) == mid:
                out[mid] = h
        rest = [mid for mid in wanted if mid not in out]
        for mid, head in zip(rest, n.heads_raw(rest) if rest else []):
            if head:
                out[mid] = {"subject_raw": head.get("subject", ""), "from_raw": head.get("from", ""),
                            "date": head.get("date", ""), "messageid": head.get("message-id", f"<{mid}>")}
        return out

    def _owners(self, n: NNTP | None, wanted: dict[str, int]) -> dict[str, str]:
        """Spotter-id van de sleutel waarmee deze spots geplaatst zijn ("" als die onbekend is)."""
        return {mid: owner_of(h["from_raw"]) for mid, h in self._reread(n, wanted).items()}

    def _sweep_withdrawals(self, n: NNTP, batch: int = 500) -> None:
        """Eenmalig: versies voor 9.0 sloegen intrekberichten op als spot (titel "DISPOSE ..."). Die gaan
        eruit, en wat er geldig in staat, wordt alsnog uitgevoerd. In porties; hervat waar hij bleef."""
        state = self.db.runtime_get(SWEEP_KEY) or {}
        if state.get("done"):
            return
        after = int(state.get("after") or 0)
        removed, hidden = int(state.get("removed") or 0), int(state.get("hidden") or 0)
        lo, hi = self.db.id_range()
        while not self._stop.is_set():
            rows = self.db.withdraw_candidates(after, batch)
            if not rows:
                if removed:
                    self.db.rebuild_posters()
                    log.info(tr("Ingetrokken spots opgeruimd: {removed} intrekberichten weg, {hidden} spots verborgen",
                                removed=removed, hidden=hidden))
                self.db.runtime_set(SWEEP_KEY, {"done": True, "removed": removed, "hidden": hidden})
                return
            after = rows[-1]["id"]
            rows = [r for r in rows if withdraw_target(r["title"])]  # niet: een spot die "Remove ..." heet
            heads = self._reread(n, {r["messageid"]: r["artnum"] for r in rows})
            ws, gone = [], []
            for r in rows:
                h = heads.get(r["messageid"])
                w = parse_withdrawal(h["subject_raw"], h["from_raw"], h["date"], h["messageid"]) if h else None
                # Alleen weg wat ook bij het ophalen nooit een spot is (parse_withdrawal); een gewone spot als
                # "Delete iemand@voorbeeld.nl - uitleg" blijft (#26). Staat het bericht niet meer op de server,
                # dan beslist de titel: alleen "DISPOSE ..." gaat weg.
                if w is not None or (h is None and spotnet.looks_like_dispose(r["title"])):
                    gone.append(r["id"])
                if w is not None and w.spotter:
                    ws.append(w)
            self.db.add_withdrawals(ws)
            removed += self.db.delete_spots(gone)
            if ws:
                hidden += self._withdraw(n, ws)
            self.db.runtime_set(SWEEP_KEY, {"after": after, "removed": removed, "hidden": hidden})
            pct = 100 * (after - lo) / max(1, hi - lo)
            self.status.update(msg=(N_("Ingetrokken spots opruimen (eenmalig): {pct}%"), {"pct": float(pct)}))

    # --- spotteridentiteit van oudere spots aanvullen (sinds 9.3b5) ---
    # Spots van vóór 9.3b5 hebben nog geen spotter-ID en status. Alles wat ervoor nodig is, staat in de From-header,
    # en die geeft XOVER al: geen HEAD per spot. Na het gewone ophalen (nieuwe spots en geschiedenis gaan voor) loopt
    # het ophaalproces free.pt nog één keer door, van nieuw naar oud, in porties van `chunk` berichten, met dezelfde
    # ene verbinding. Elke portie is één korte schrijfactie. Tussendoor komen nieuwe spots binnen (op Vernieuwen
    # meteen, anders elke paar minuten). Het ophalen van omschrijvingen hoeft er niet op te wachten. Uit te zetten
    # (Instellingen) en te pauzeren; de voortgang blijft bewaard. Wat niet meer op de server staat, wordt
    # "niet na te kijken". Daarna kijkt elke ronde alleen nog of er spots zonder status bij zijn gekomen.
    def backfill_wanted(self) -> bool:
        return bool(self.db.settings().get("id_backfill")) and not self.db.runtime_get(BACKFILL_PAUSE)

    def _backfill(self, n: NNTP, first: int, last: int, chunk: int) -> None:
        state = self.db.runtime_get(BACKFILL_KEY) or {}
        if state.get("done"):
            top = int(state.get("top") or 0)
            if not self.db.identity_todo_after(top):
                newest = self.db.newest_artnum()
                if newest > top:
                    self.db.runtime_set(BACKFILL_KEY, {**state, "top": newest})
                return
            state = {}  # spots zonder status bijgekomen (bijv. na terugvallen op een oudere versie): opnieuw
        if not self.backfill_wanted():
            return
        st = self.status
        if not state.get("todo"):
            st.update(force=True, phase="backfill", msg=(N_("Spotteridentiteit aanvullen: tellen…"), {}))
            todo, oldest = self.db.identity_backlog()
            if not todo:
                self.db.runtime_set(BACKFILL_KEY, {"done": True, "top": self.db.newest_artnum(), "at": int(time.time())})
                return
            # Vanaf het nieuwste bericht op de server, niet vanaf het hoogste artikelnummer in de database: een
            # geïmporteerde database kan van een andere server komen, met andere nummers. Het herkennen gaat op
            # message-id; de oudste datum zegt wanneer we klaar zijn.
            state = {"todo": todo, "oldest": oldest, "low": last + 1, "checked": 0, "started": int(time.time())}
            self.db.runtime_set(BACKFILL_KEY, state)
        st.update(force=True, phase="backfill")  # meteen: het ophalen van omschrijvingen hoeft niet meer te wachten
        low = min(int(state["low"]), last + 1)  # (een andere server kan lagere nummers hebben)
        last_forward = time.monotonic()
        try:
            while low > first and not self._stop.is_set():
                if not self.backfill_wanted():
                    return
                ask = self.db.runtime_get(SYNC_NOW) or 0
                if ask or time.monotonic() - last_forward > BACKFILL_FORWARD:
                    if ask:
                        self.db.runtime_set(SYNC_NOW, 0)
                    st.update(force=True, phase="fetch")  # de knop Vernieuwen staat dan even op Bezig
                    _, _, last2 = n.group(SPOT_GROUP)
                    self._forward(n, self.db.get_last(SPOT_GROUP), last2, chunk)
                    self._refresh_hidden()
                    st.forwards += 1
                    st.update(force=True, phase="backfill")
                    last_forward = time.monotonic()
                start = max(first, low - chunk)
                hdrs = n.xover(start, low - 1)
                todo = self.db.identity_todo([strip_angle(h["messageid"]) for h in hdrs])
                found: dict[str, tuple[bytes, int, int, str]] = {}
                newest = 0
                for h in hdrs:
                    stamp = spotnet.parse_date(h["date"]) if h["date"] else 0
                    newest = max(newest, stamp)
                    mid = strip_angle(h["messageid"])
                    if mid not in todo:
                        continue
                    key, sig = check_header(h.get("subject_raw", h["subject"]), h.get("from_raw", h["from"]), mid)
                    found[mid] = (key, sig, stamp, spotnet.poster_name(h["from"]))
                items = list(found.items())
                for i in range(0, len(items), 2500):  # korte schrijfacties, net als bij het ophalen
                    state["checked"] = int(state.get("checked") or 0) + self.db.set_identity(dict(items[i:i + 2500]))
                low = state["low"] = start
                self.db.runtime_set(BACKFILL_KEY, state)
                pct = 100.0 * state["checked"] / max(1, state["todo"])
                st.update(phase="backfill", msg=(N_("Spotteridentiteit aanvullen: {n} van {total} spots ({pct}%)"),
                                                 {"n": state["checked"], "total": state["todo"], "pct": min(pct, 99.9)}))
                if newest and state.get("oldest") and newest < int(state["oldest"]) - 86400:
                    break  # alles hieronder is ouder dan de oudste spot die nog moest
            if self._stop.is_set():
                return
            unknown = self.db.identity_finish()
            log.info(tr("Spotteridentiteit aangevuld: {n} spots nagekeken, {u} niet meer op de server",
                        n=state.get("checked", 0), u=unknown))
            self.db.runtime_set(BACKFILL_KEY, {"done": True, "top": self.db.newest_artnum(), "at": int(time.time()),
                                               "checked": state.get("checked", 0), "unknown": unknown})
        except (NNTPError, OSError, sqlite3.OperationalError) as e:  # verbinding weg of database even bezet:
            log.warning("Aanvullen van spotteridentiteit onderbroken: %s", e)  # de volgende keer verder
        except Exception:  # noqa: BLE001 - een fout hierin mag het ophalen van spots nooit tegenhouden
            log.exception("Aanvullen van spotteridentiteit mislukt")
        finally:
            st.update(force=True, phase="")

    def backfill_status(self) -> dict:
        """Voor Instellingen: is er (nog) iets aan te vullen, en hoe ver is het?"""
        s = self.db.settings()
        state = self.db.runtime_get(BACKFILL_KEY) or {}
        sync = self.db.runtime_get("sync") or {}
        out = {"enabled": bool(s.get("id_backfill")), "paused": bool(self.db.runtime_get(BACKFILL_PAUSE)),
               "done": bool(state.get("done")), "todo": int(state.get("todo") or 0),
               "checked": int(state.get("checked") or 0),
               "running": self.sync_running() and sync.get("phase") in ("backfill", "fetch")}
        if not out["done"] and not out["todo"]:
            # Nog niet begonnen (eerste keer na bijwerken): is er überhaupt iets te doen?
            now = time.monotonic()
            cached = getattr(self, "_todo_probe", None)
            if cached is None or now - cached[0] > 60:
                cached = self._todo_probe = (now, self.db.identity_any_todo())
            out["done"] = not cached[1]
        out["pct"] = round(min(99.9, 100.0 * out["checked"] / out["todo"]), 1) if out["todo"] and not out["done"] else (
            100.0 if out["done"] else 0.0)
        return out

    def set_backfill_paused(self, paused: bool) -> None:
        self.db.runtime_set(BACKFILL_PAUSE, bool(paused))
        if not paused and self.db.settings().get("nntp_user"):
            self.start_sync()

    def sync_phase(self) -> str:
        """Waar het ophaalproces mee bezig is ("backfill" = aanvullen, "fetch" = tijdens het aanvullen nieuwe spots
        ophalen, anders ""), of "" als het niet loopt."""
        if not self.sync_running():
            return ""
        return str((self.status.to_dict() if self.status.running else self.db.runtime_get("sync") or {}).get("phase") or "")

    # --- synchroniseren in een apart proces ---
    def sync_running(self) -> bool:
        return bool(self._proc and self._proc.is_alive()) or self.status.running

    def start_sync(self) -> bool:
        """Start het ophalen van spots op de achtergrond (apart proces). False als hij al loopt; is hij aan het
        aanvullen, dan haalt hij eerst de nieuwe spots op."""
        # Onder een slot (sinds 10.0b3): de knop Vernieuwen, Opslaan bij Instellingen en de planner kunnen dit
        # tegelijk aanroepen, en zonder slot zagen ze dan alle drie 'loopt niet' en startten elk een eigen proces.
        with self._start_lock:
            if self.sync_running():
                if self.sync_phase() == "backfill":
                    self.db.runtime_set(SYNC_NOW, int(time.time()))
                return False
            self._child_stop = self._ctx.Event()
            self._proc = self._ctx.Process(target=_sync_child, name="spot-sync", daemon=True,
                                           args=(self.db.path, str(self.cache_dir), self._child_stop))
            self._proc.start()
            return True

    def sync_status(self) -> dict:
        """Voortgang voor de interface, met de melding in de taal van het verzoek."""
        if self.status.running:  # synchroon in dit proces (tests)
            d = self.status.to_dict()
        else:
            d = self.db.runtime_get("sync") or self.status.to_dict()
            alive = bool(self._proc and self._proc.is_alive())
            stored_running = bool(d.get("running"))
            if alive and not stored_running:  # proces net gestart, nog geen eigen status
                d.update(msg=[N_("Bezig met starten..."), {}], error="", added=0)
            elif not alive and stored_running:  # proces gestopt zonder af te ronden
                d["interrupted"] = True
            d["running"] = alive
        msg = d.pop("msg", None)
        if isinstance(msg, (list, tuple)) and len(msg) == 2:  # (oudere versies bewaarden alleen de tekst)
            d["message"] = fmt(msg[0], msg[1])
        if d.pop("interrupted", False):
            d["message"] = tr("Onderbroken: {msg}", msg=d.get("message", ""))
        tip = login_tip(d.get("error"))
        if tip and not d.get("running"):  # inloggen geweigerd: een korte tip erbij (sinds 9.5)
            d["message"] = (d.get("message") or "").rstrip() + " " + tr(tip)
        return d

    def start_scheduler(self):
        """Haalt bij het opstarten meteen nieuwe spots op en daarna elke `sync_interval_min` minuten."""
        self.db.runtime_set(BACKFILL_PAUSE, False)  # pauzeren van het aanvullen geldt tot de volgende start
        def loop():
            at_start = True
            while not self._stop.is_set():
                s = self.db.settings()
                interval = int(s.get("sync_interval_min") or 0)
                last = (self.db.runtime_get("sync") or {}).get("last_run", 0)
                due = at_start or (interval and time.time() - last >= interval * 60)
                if due and s.get("nntp_user") and not self.sync_running():
                    self.start_sync()
                at_start = False
                self._stop.wait(30)
        threading.Thread(target=loop, daemon=True, name="sync-scheduler").start()

    def stop(self):
        self._stop.set()
        self.pool.reset()
        if self._child_stop is not None:
            self._child_stop.set()
        if self._proc and self._proc.is_alive():
            self._proc.join(timeout=5)
            if self._proc.is_alive():
                self._proc.terminate()

    # --- spot-details, afbeelding, reacties en NZB ---
    def spot_full(self, messageid: str, n: NNTP | None = None) -> spotnet.SpotFull:
        with self._full_lock:
            if messageid in self._full_cache:
                self._full_cache.move_to_end(messageid)
                return self._full_cache[messageid][0]
        headers = n.head(messageid) if n is not None else self.pool.run(lambda c: c.head(messageid))
        xml = spotnet.extract_xml_from_headers(headers)
        if not xml:
            raise NNTPError(0, N_("Spot bevat geen Spotnet-XML"))
        full = spotnet.parse_spot_xml(xml)
        full.key, full.signed = spotnet.check_message(headers, messageid)
        size = _full_size(full)
        with self._full_lock:
            if messageid in self._full_cache:
                self._full_bytes -= self._full_cache.pop(messageid)[1]
            self._full_cache[messageid] = (full, size)
            self._full_bytes += size
            # Hooguit 500 spots en FULL_CACHE_BYTES: een spot kan tot 16 MB aan XML hebben (#26)
            while len(self._full_cache) > 1 and (len(self._full_cache) > 500 or self._full_bytes > FULL_CACHE_BYTES):
                self._full_bytes -= self._full_cache.popitem(last=False)[1][1]
        return full

    @staticmethod
    def _safe(messageid: str) -> str:
        """Bestandsnaam voor de bewaarde NZB of afbeelding van een spot: een hash van de message-id. Vroeger
        werden de tekens zelf gebruikt, maar dan kregen bijvoorbeeld a@b.c en a-b-c hetzelfde bestand en kon
        een spot de NZB of afbeelding van een andere krijgen (#24). Oude bestanden worden gewoon niet meer
        gebruikt; wat nodig is, wordt opnieuw opgehaald."""
        return hashlib.sha256(strip_angle(messageid).encode("utf-8", "surrogatepass")).hexdigest()

    def drop_old_cache_files(self) -> int:
        """Bewaarde NZB's en afbeeldingen met een naam van voor 9.2 (zie _safe) worden niet meer gebruikt:
        weg ermee, anders blijven ze voor altijd ruimte innemen. Geeft het aantal verwijderde bestanden."""
        n = 0
        for d in (self.cache_dir, self.image_dir):
            if not d.is_dir():
                continue
            for p in d.iterdir():
                stem = p.name.split(".", 1)[0]
                if p.is_file() and not _HASH_NAME.fullmatch(stem):
                    try:
                        p.unlink()
                        n += 1
                    except OSError:
                        pass  # in gebruik of geen rechten: de volgende keer opnieuw
        return n

    # Sinds 9.6.4: de mappen met bewaarde NZB's en afbeeldingen hebben een maximum. Daarboven gaan de oudste
    # bestanden weg tot er weer ruimte is; wat nodig is, wordt gewoon opnieuw opgehaald.
    KEEP_MAX_BYTES = 1 << 30   # per map
    KEEP_MAX_FILES = 20000
    KEEP_AFTER = 0.8           # na opruimen blijft hooguit dit deel van het maximum staan

    def _keep(self, path: Path, data: bytes) -> None:
        """Een bestand in een bewaarmap zetten (NZB, afbeelding of 'geen afbeelding'), en opruimen als de map te
        vol raakt. De stand per map wordt één keer geteld en daarna bijgehouden."""
        path.write_bytes(data)
        folder = path.parent
        with self._kept_lock:
            used = self._kept.get(folder)
            if used is None:
                used = self._kept[folder] = self._trim(folder, keep_all=True)
            else:
                used[0] += len(data)
                used[1] += 1
            if used[0] > self.KEEP_MAX_BYTES or used[1] > self.KEEP_MAX_FILES:
                self._kept[folder] = self._trim(folder)

    def _trim(self, folder: Path, keep_all: bool = False) -> list[int]:
        """De map tellen en, tenzij keep_all, de oudste bestanden weghalen tot hij onder de grens zit.
        Geeft [bytes, aantal] van wat er staat."""
        files = []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        if e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            files.append((st.st_mtime, e.path, st.st_size))
                    except OSError:
                        pass
        except OSError:
            return [0, 0]
        size, count = sum(f[2] for f in files), len(files)
        if keep_all:
            return [size, count]
        max_bytes, max_files = self.KEEP_MAX_BYTES * self.KEEP_AFTER, self.KEEP_MAX_FILES * self.KEEP_AFTER
        removed = 0
        for _, name, length in sorted(files):
            if size <= max_bytes and count <= max_files:
                break
            try:
                os.unlink(name)
            except OSError:
                continue  # in gebruik of geen rechten: de volgende keer opnieuw
            size, count, removed = size - length, count - 1, removed + 1
        if removed:
            log.info("Map %s opgeruimd: %d oudste bestanden weg", folder.name, removed)
        return [size, count]

    MAX_IMAGE_SEGMENTS = 40   # een afbeelding staat meestal in 1 tot 3 delen
    MAX_NZB_SEGMENTS = 200    # een NZB meestal in 1 tot 10 delen (van ruim een halve MB)

    def get_image(self, messageid: str) -> tuple[bytes, str] | None:
        """De afbeelding van een spot (uit de nieuwsgroep), bewaard op schijf. None als er geen is."""
        self.image_dir.mkdir(parents=True, exist_ok=True)
        base = self.image_dir / self._safe(messageid)
        for ctype, ext in IMAGE_EXTS.items():
            p = base.with_name(base.name + ext)
            if p.exists():
                return p.read_bytes(), ctype
        none_marker = base.with_name(base.name + ".none")
        if none_marker.exists():
            return None
        full = self.spot_full(messageid)
        if not full.image_segments or len(full.image_segments) > self.MAX_IMAGE_SEGMENTS:
            self._keep(none_marker, b"")
            return None
        parts = self.pool.run(lambda c: c.bodies(full.image_segments))
        if any(p is None for p in parts):
            return None  # (nog) niet beschikbaar; later opnieuw proberen
        raw = b"".join(b"".join(p) for p in parts)
        try:
            data, ctype = spotnet.decode_image(raw)
        except ValueError:
            # Niet onthouden: met een nieuwere versie lukt het misschien wel
            log.warning("Afbeelding van %s niet herkend (begint met %s)", messageid, raw[:16].hex())
            return None
        self._keep(base.with_name(base.name + IMAGE_EXTS[ctype]), data)
        return data, ctype

    # --- reacties: alleen op verzoek, per spot ---
    def server_changed(self):
        """Andere server of inlog: open verbindingen en wat we over de server weten vergeten."""
        self.pool.reset()
        with self._marks_lock:
            self._marks = []
        self._ref_mode = None

    def stored_comments(self, messageid: str) -> dict:
        """De bewaarde reacties van een spot (zonder de server te vragen)."""
        spot = self.db.get_spot(messageid)
        if not spot:
            raise LookupError(N_("Spot niet gevonden"))
        rows = self.db.comments_for(spot["id"])
        scan = self.db.comment_scan(spot["id"])
        return {
            "comments": [{"poster": r["poster"] or "", "stamp": r["id"] >> 20, "rating": r["rating"],
                          "body": r["body"]} for r in rows if r["body"] is not None and not _dead(r)],
            "pending": sum(r["body"] is None for r in rows),  # alleen bekend uit een oudere versie, nog zonder tekst
            "fetched_at": scan["at"] if scan else 0,
            "complete": bool(scan and scan["done"]),
        }

    def fetch_comments(self, messageid: str) -> dict:
        """Zoekt de reacties op één spot op de server en bewaart ze. Reacties staan in free.usenet en
        verwijzen (References) naar de spot. We zoeken van een dag voor tot COMMENT_DAYS dagen na de
        spot. Bij een oudere spot ook de laatste COMMENT_DAYS dagen, voor een nieuwe reactie op een oude
        spot (zoals je eigen); wat daartussen ligt slaan we over, zodat het snel blijft. Een volgende
        keer alleen verder vanaf waar de vorige keer ophield."""
        spot = self.db.get_spot(messageid)
        if not spot:
            raise LookupError(N_("Spot niet gevonden"))
        sid, mid = spot["id"], strip_angle(messageid)
        scan = self.db.comment_scan(sid)
        rows = self.db.comments_for(sid)
        legacy = {r["artnum"]: r["id"] for r in rows if r["body"] is None}
        now = time.time()
        window_end = spot["stamp"] + COMMENT_DAYS * 86400
        closed = window_end < now - 3600  # de eerste periode na de spot is voorbij
        done = bool(scan and scan["done"])

        def work(c: NNTP):
            _, first, last = c.group(COMMENT_GROUP)
            if done:
                start = scan["upto"] + 1
            else:
                start = self._bracket(c, first, last, spot["stamp"] - COMMENT_LEAD)[0]
                if scan:
                    start = max(start, scan["upto"] + 1)
            ranges = []
            if start <= last:
                if not closed:
                    ranges.append((start, last))
                else:
                    if not done:  # eerst de periode na de spot
                        end = min(last, self._bracket(c, first, last, window_end)[1] - 1)
                        ranges.append((start, end))
                        start = max(start, end + 1)
                    recent = self._bracket(c, first, last, now - COMMENT_DAYS * 86400)[0]
                    ranges.append((max(start, recent), last))
            nums = [n for a, b in ranges if a <= b for n in self._find_refs(c, a, b, mid)]
            want = sorted(set(nums) | set(legacy))
            return last, list(zip(want, c.articles(want))) if want else []

        end, arts = self.pool.run(work)
        found, gone = [], [r["id"] for r in rows if _dead(r)]
        for num, art in arts:
            headers = {k.lower(): v for k, v in art[0]} if art else {}
            if not art or mid not in spotnet.references_of(headers.get("references", "")):
                if num in legacy:  # verlopen, of het nummer hoort bij een ander bericht
                    gone.append(legacy[num])
                continue
            cmid = strip_angle(headers.get("message-id", "")) or f"{num}@{COMMENT_GROUP}"
            found.append((spot_id(spotnet.parse_date(headers.get("date", "")), cmid), num,
                          spotnet.comment_rating(cmid), spotnet.poster_name(headers.get("from", "")),
                          spotnet.decode_text(art[1])))
        # Een eigen reactie die de server met een andere datum bewaarde: de gevonden versie telt
        posted = {r["id"] & ID_MASK: r["id"] for r in rows if r["artnum"] == POSTED_ARTNUM}
        gone += [posted[f[0] & ID_MASK] for f in found if posted.get(f[0] & ID_MASK, f[0]) != f[0]]
        self.db.save_comments(sid, found, gone, upto=end, done=closed)
        return self.stored_comments(messageid)

    # --- een reactie plaatsen ---
    def comment_key(self) -> dict:
        """De eigen RSA-sleutel voor reacties. De eerste keer wordt hij gemaakt en in de database bewaard
        (niet bij de instellingen, zodat hij nooit in de interface komt)."""
        with self._key_lock:
            key = signing.key_from_json(self.db.runtime_get("comment_key"))
            if key is None:
                key = signing.generate_key()
                self.db.runtime_set("comment_key", signing.key_to_json(key))
            return key

    def current_key(self) -> dict | None:
        """De eigen sleutel als die er al is (zonder er een te maken), voor Overzetten (transfer.py)."""
        with self._key_lock:
            return signing.key_from_json(self.db.runtime_get("comment_key"))

    def replace_key(self, install) -> None:
        """Een andere spotteridentiteit op dit apparaat zetten (transfer.py). `install(oude sleutel)` schrijft
        de nieuwe sleutel; zolang dat bezig is, kan comment_key() er niet tussendoor een nieuwe maken."""
        with self._key_lock, self._post_lock:
            install(signing.key_from_json(self.db.runtime_get("comment_key")))

    def post_comment(self, messageid: str, text: str, name: str) -> dict:
        """Plaatst een reactie op een spot in free.usenet, opgemaakt en ondertekend zoals Spotnet, en
        bewaart hem meteen bij de reacties van die spot."""
        spot = self.db.get_spot(messageid)
        if not spot:
            raise LookupError(N_("Spot niet gevonden"))
        name, text = spotnet.clean_name(name), spotnet.clean_comment(text)
        mid, now = strip_angle(messageid), int(time.time())
        # Standaard met de kop die Spotnet 3.0 herkent, anders verbergt het de reactie (spotnet.SPOTNET_NEWSREADER)
        if self.db.settings().get("comment_spotnet_header", True):
            newsreader, agent = spotnet.SPOTNET_NEWSREADER, NEWSREADER
        else:
            newsreader, agent = NEWSREADER, ""
        cmid, article = spotnet.build_comment(mid, spot["title"], name, text, self.comment_key(), newsreader, now,
                                              user_agent=agent)
        # Alleen de demo-modus slaat het plaatsen over. Niet de message-id: die kiest wie de spot plaatst (#23).
        demo = self.demo
        if not demo:
            # Een eigen verbinding, zonder automatisch opnieuw proberen: zo kan een reactie nooit dubbel komen
            try:
                with self.nntp(post_host(self.db.settings())) as c:
                    c.post(article)
            except NNTPError as e:
                if e.code == 440:  # deze server laat niet plaatsen
                    raise NNTPError(440, N_("De server staat plaatsen niet toe. Vul bij Instellingen onder Reacties "
                                            "de server voor plaatsen in") + ": " + e.msg) from e
                raise
            log.info("Reactie geplaatst op %s: %s", mid, cmid)
        try:
            self.db.save_settings({"comment_name": name})
            self.db.add_posted_comment(spot["id"], spot_id(now, cmid), name, text)
        except sqlite3.OperationalError as e:  # geplaatst is geplaatst; bij Reacties ophalen komt hij alsnog
            log.warning("Reactie geplaatst, maar nog niet bewaard: %s", e)
        return {**self.stored_comments(messageid), "posted": cmid, "demo": demo}

    def _probe(self, c: NNTP, num: int, last: int) -> tuple[int, int] | None:
        """(nummer, datum) van het eerste bericht vanaf num. Als datum de middelste van een klein blok,
        zodat een enkel bericht met een verkeerde klok de zoektocht niet in de war stuurt."""
        span = 32
        while num <= last:
            hdrs = c.xover(num, min(last, num + span - 1))
            stamps = sorted(t for t in (spotnet.parse_date(h["date"]) for h in hdrs) if t)
            if stamps:
                mark = (hdrs[0]["num"], stamps[len(stamps) // 2])
                with self._marks_lock:
                    i = bisect.bisect_left(self._marks, mark)
                    if i == len(self._marks) or self._marks[i][0] != mark[0]:
                        self._marks.insert(i, mark)
                        if len(self._marks) > MAX_MARKS:  # om en om: het blijft een goede steekproef van de groep
                            del self._marks[1::2]
                return mark
            num += span
            span *= 4
        return None

    def _bracket(self, c: NNTP, first: int, last: int, target: int, tolerance: int = 2000) -> tuple[int, int]:
        """Zoekt tijdstip `target` op in de gekozen groep: (lo, hi), waarbij berichten vóór lo ouder
        zijn en vanaf hi nieuwer, en hi - lo hooguit `tolerance`. Met een handvol steekproeven
        (schatten op het tempo van binnenkomst, af en toe halveren) in plaats van alles te lezen."""
        lo, lo_t, hi, hi_t = first, None, last + 1, None
        with self._marks_lock:
            marks = list(self._marks)
        for n, t in marks:  # wat eerdere zoektochten al opleverden
            if first <= n <= last and t < target:
                lo, lo_t = n, t
        for n, t in marks:
            if lo < n <= last and t >= target:
                hi, hi_t = n, t
                break
        if lo_t is None:
            p = self._probe(c, first, last)
            if p is None:
                return last + 1, last + 1  # lege groep
            if p[1] >= target:
                return first, p[0]
            lo, lo_t = p
        if hi_t is None:
            p = self._probe(c, max(lo + 1, last - 63), last)
            if p is None or p[1] < target:
                return (p[0] if p else lo), last + 1  # alles is ouder
            hi, hi_t = p
        rounds = 0
        while hi - lo > tolerance and rounds < 40:
            rounds += 1
            span = hi - lo
            if rounds % 3 == 0 or hi_t <= lo_t:
                guesses = [(lo + hi) // 2]
            else:
                g = lo + int((target - lo_t) * span / (hi_t - lo_t))
                d = max(tolerance // 4, span // 20)
                guesses = [g - d, g + d]
            for g in guesses:
                g = min(max(g, lo + 1), hi - 1)
                if not lo < g < hi:
                    continue
                p = self._probe(c, g, hi - 1)
                if p is None:  # tussen g en hi staat niets
                    hi = g
                elif p[1] < target:
                    lo, lo_t = p
                else:
                    hi, hi_t = g, p[1]
        return lo, hi

    def _pick_ref_mode(self, c: NNTP, start: int, end: int) -> str | None:
        """Eenmalig per server: kan de server zelf zoeken (XPAT), of anders alleen de verwijzingen
        geven (XHDR)? Getest op een bericht waarvan we het antwoord al weten."""
        sample = next(((h["num"], spotnet.references_of(h["references"])) for h in c.xover(max(start, end - 63), end)
                       if spotnet.references_of(h["references"])), None)
        if sample is None:
            return None
        num, refs = sample
        tries = (("xpat", lambda: c.xpat("References", num, num, _wildmat(refs[0]))),
                 ("xhdr", lambda: c.xhdr("References", num, num)))
        for mode, fn in tries:
            try:
                rows = fn()
            except NNTPError as e:
                if not _unsupported(e):
                    raise
                continue
            if any(n == num and refs[0] in spotnet.references_of(v) for n, v in rows):
                return mode
        return "xover"

    def _find_refs(self, c: NNTP, start: int, end: int, mid: str) -> list[int]:
        """Artikelnummers tussen start en end die naar spot `mid` verwijzen."""
        if self._ref_mode is None:
            self._ref_mode = self._pick_ref_mode(c, start, end)
        mode = self._ref_mode or "xhdr"
        size = {"xpat": 500_000, "xhdr": 100_000, "xover": 25_000}
        out, a = [], start
        while a <= end:
            b = min(end, a + size[mode] - 1)
            try:
                if mode == "xpat":
                    rows = c.xpat("References", a, b, _wildmat(mid))
                elif mode == "xhdr":
                    rows = c.xhdr("References", a, b)
                else:
                    rows = [(h["num"], h["references"]) for h in c.xover(a, b)]
            except NNTPError as e:
                if not _unsupported(e) or mode == "xover":
                    raise
                mode = self._ref_mode = "xhdr" if mode == "xpat" else "xover"  # kent de server niet: eenvoudiger
                continue
            out += [n for n, refs in rows if mid in spotnet.references_of(refs)]
            a = b + 1
        return out

    def get_nzb(self, messageid: str, n: NNTP | None = None) -> bytes:
        path = self.cache_dir / f"{self._safe(messageid)}.nzb"
        if path.exists():
            return path.read_bytes()

        def fetch(c: NNTP) -> bytes:
            full = self.spot_full(messageid, c)
            if not full.nzb_segments:
                raise NNTPError(0, N_("Spot verwijst niet naar een NZB"))
            if len(full.nzb_segments) > self.MAX_NZB_SEGMENTS:
                raise NNTPError(500, N_("Spot verwijst naar te veel NZB-delen"))
            parts = c.bodies(full.nzb_segments)
            if any(p is None for p in parts):
                raise NNTPError(430, N_("NZB is niet (meer) beschikbaar op de server"))
            return b"".join(b"".join(p) for p in parts)

        data = fetch(n) if n is not None else self.pool.run(fetch)
        nzb = spotnet.unspecial_zip(data)
        self._keep(path, nzb)
        return nzb

    def clear_history(self, category: str | None = None) -> int:
        """Geschiedenis van verstuurde spots wissen (alles of één categorie), en de bewaarde NZB-bestanden:
        die verraden ook wat er verstuurd is. Ze worden gewoon opnieuw opgehaald als dat nodig is."""
        n = self.db.clear_history(category)
        for p in self.cache_dir.glob("*.nzb"):
            try:
                p.unlink()
            except OSError:
                pass
        with self._kept_lock:
            self._kept.pop(self.cache_dir, None)  # opnieuw tellen bij het volgende bestand
        return n

    # --- eigen spots plaatsen en intrekken (sinds 9.1, zie spotnet.build_spot) ---
    WITHDRAW_MARGIN = 3600  # intrekken tot een uur voor het einde van de termijn: klokken lopen niet gelijk

    def own_spots(self) -> list[dict]:
        """De spots die met deze app geplaatst zijn, nieuwste eerst, met of ze nog in te trekken zijn."""
        rows = self.db.own_spots()
        known = self.db.spots_by_messageid([r["messageid"] for r in rows])
        key = self.current_key()
        mine = spotnet.key_spotter(key) if key else ""
        now = int(time.time())
        out = []
        for r in rows:
            until = r["posted_at"] + spotnet.WITHDRAW_DAYS * 86400 - self.WITHDRAW_MARGIN
            other = bool(r.get("spotter")) and r["spotter"] != mine  # met een andere spotteridentiteit geplaatst
            out.append({**r, "demo": bool(r["demo"]), "withdraw_until": until, "other_key": other,
                        "can_withdraw": not r["withdrawn_at"] and now < until and not other,
                        "known": r["messageid"] in known})
        return out

    def _post_articles(self, articles: list[bytes], what: str) -> None:
        """Plaatst berichten na elkaar over één eigen verbinding, zonder automatisch opnieuw proberen (zoals bij
        reacties: zo komt er nooit iets dubbel). what: "spot" of "intrekking", voor de foutmelding."""
        done = 0
        try:
            with self.nntp(post_host(self.db.settings())) as c:
                for article in articles:
                    c.post(article)
                    done += 1
        except NNTPError as e:
            if e.code == 440:  # deze server laat niet plaatsen
                raise NNTPError(440, N_("De server staat plaatsen niet toe. Vul bij Instellingen onder Reacties "
                                        "de server voor plaatsen in") + ": " + e.msg) from e
            if e.code == 0 and done == len(articles) - 1:  # het laatste bericht is verstuurd, maar kwam het aan?
                raise MaybePosted(0, N_("Geen antwoord van de server na het versturen van de spot. Kijk na Vernieuwen "
                                        "of hij in de lijst staat") if what == "spot" else
                                  N_("Geen antwoord van de server na het versturen. Probeer het nog eens: een "
                                     "tweede intrekbericht kan geen kwaad")) from e
            raise

    def post_spot(self, kind: str, title: str, tag: str, description: str, website: str, name: str,
                  sub: dict, image: bytes, nzb: bytes) -> dict:
        """Plaatst een eigen spot (openbaar): eerst de afbeelding en de NZB in alt.binaries.ftd, dan de spot in
        free.pt, ondertekend met de eigen sleutel van de app (dezelfde als voor reacties). In de demo gaat er
        niets naar de server. Geeft het message-id en de lijst met eigen spots."""
        poster = spotnet.clean_poster(name)
        title = spotnet.clean_title(title)
        tag, website = spotnet.clean_tag(tag), spotnet.clean_website(website)
        description = spotnet.clean_description(description)
        hcat, subcats = spotnet.subcat_code(kind, sub or {})
        image, width, height = spotnet.check_image(image)
        size = spotnet.nzb_size(nzb)
        if not self._post_lock.acquire(blocking=False):
            raise ValueError(N_("Er wordt al een spot geplaatst of ingetrokken; wacht tot dat klaar is"))
        try:
            key, now = self.comment_key(), int(time.time())
            images = spotnet.binary_articles(image, poster, key, NEWSREADER, now)
            nzbs = spotnet.binary_articles(nzb, poster, key, NEWSREADER, now, compress=True)
            mid, article = spotnet.build_spot(title, poster, tag, description, website, hcat, subcats, size,
                                              (width, height, [m for m, _ in images]), [m for m, _ in nzbs],
                                              key, NEWSREADER, now)
            category = spotnet.categorize(hcat, spotnet.parse_subcats(subcats))
            spotter = spotnet.key_spotter(key)  # met welke spotteridentiteit (zie transfer.py)
            try:
                if not self.demo:
                    self._post_articles([a for _, a in images + nzbs] + [article], "spot")
                    log.info("Spot geplaatst: %s (%d berichten met afbeelding en NZB)", mid, len(images) + len(nzbs))
            except MaybePosted:  # misschien toch geplaatst: bewaren, zodat je hem kunt intrekken
                self.db.add_own_spot(mid, title, poster, hcat, subcats, category, size, now, spotter=spotter)
                raise
            self.db.add_own_spot(mid, title, poster, hcat, subcats, category, size, now, demo=self.demo,
                                 spotter=spotter)
        finally:
            self._post_lock.release()
        try:
            self.db.save_settings({"spot_name": poster})
        except sqlite3.OperationalError:
            pass
        return {"messageid": mid, "title": title, "demo": self.demo, "items": self.own_spots()}

    def withdraw_spot(self, messageid: str) -> dict:
        """Trekt een eigen spot in: een DISPOSE-bericht in free.pt, ondertekend met dezelfde sleutel, tot 5 dagen
        na het plaatsen (later voeren andere programma's het niet meer uit). Hier meteen verborgen."""
        mid = strip_angle(messageid)
        own = self.db.own_spot(mid)
        if not own:
            raise LookupError(N_("Alleen spots die je met Spotvervanger hebt geplaatst, kun je intrekken"))
        if own["withdrawn_at"]:
            raise ValueError(N_("Deze spot is al ingetrokken"))
        now = int(time.time())
        if now >= own["posted_at"] + spotnet.WITHDRAW_DAYS * 86400 - self.WITHDRAW_MARGIN:
            raise ValueError(N_("Intrekken kan tot 5 dagen na het plaatsen; die termijn is voorbij"))
        if not self._post_lock.acquire(blocking=False):
            raise ValueError(N_("Er wordt al een spot geplaatst of ingetrokken; wacht tot dat klaar is"))
        try:
            key = self.comment_key()
            if own.get("spotter") and own["spotter"] != spotnet.key_spotter(key):
                # Geplaatst met een andere spotteridentiteit (vóór het overzetten van een andere): een intrekking
                # met deze sleutel zou niemand uitvoeren, en hier zou de spot ten onrechte verdwijnen.
                raise ValueError(N_("Deze spot is geplaatst met een andere spotteridentiteit. Intrekken kan alleen "
                                    "op het apparaat met die identiteit"))
            wmid, article = spotnet.build_withdrawal(mid, own["title"], own["poster"], own["hcat"], own["subcats"],
                                                     key, NEWSREADER, now)
            if not own["demo"]:
                self._post_articles([article], "intrekking")
                log.info("Spot ingetrokken: %s (%s)", mid, wmid)
        finally:
            self._post_lock.release()
        self.db.add_withdrawals([Withdrawal(target=mid, messageid=wmid, stamp=now, spotter=spotnet.key_spotter(key))])
        self.db.hide_withdrawn([mid])
        self.db.mark_own_withdrawn(mid, wmid, now)
        return {"withdrawn": wmid, "demo": bool(own["demo"]), "items": self.own_spots()}

    def send(self, messageids: list[str]) -> dict:
        """Stuurt spots naar het gekozen downloadprogramma (SABnzbd, NZBGet of een map). Geeft per spot het
        resultaat terug."""
        s = self.db.settings()
        # Alleen de demo-modus verstuurt niets echt. Niet op de message-id letten: die kiest wie de spot
        # plaatst, dus een spot met "@demo.spot" zou anders stil niet verstuurd worden (#23).
        if not self.demo and self.embedded is not None and self.embedded.enabled(s):
            self.embedded.ensure()  # de ingebouwde SABnzbd staat uit (zelf gestopt): eerst starten
        target = None if self.demo else self.downloader()
        if target is not None:
            target.prepare()  # een map die niet bestaat: één duidelijke melding, niet één per spot
        results = []
        for mid in messageids:
            spot = self.db.get_spot(mid)
            if not spot:
                results.append({"messageid": mid, "ok": False, "error": N_("Spot niet gevonden")})
                continue
            if self.demo:
                self.db.mark_downloaded(spot, "demo")
                results.append({"messageid": mid, "ok": True, "title": spot["title"], "nzo_id": "demo", "demo": True})
                continue
            try:
                nzb = self.get_nzb(mid)
                nzo = target.add_nzb(nzb, spot["title"], dl.category_for(s, spot["category"]))
                self.db.mark_downloaded(spot, nzo)
                results.append({"messageid": mid, "ok": True, "title": spot["title"], "nzo_id": nzo})
            except (NNTPError, dl.DownloadError, ValueError, OSError) as e:
                log.warning("versturen mislukt voor %s: %s", mid, e)
                results.append({"messageid": mid, "ok": False, "title": spot["title"], "error": str(e)})
        return {"sent": sum(r["ok"] for r in results), "failed": sum(not r["ok"] for r in results), "results": results}
