"""Newznab-API (sinds 9.6): Spotvervanger als indexer voor Sonarr, Radarr, Lidarr, Prowlarr en NZBHydra2.

Aan te zetten in Instellingen (standaard uit) en altijd met een eigen API-key, ook als de webinterface geen
wachtwoord vraagt. Adres in Sonarr en dergelijke: http(s)://<adres van deze pc of container>:8765/newznab, API-pad
/api (de standaard). De programma's vragen dan /newznab/api?t=...&apikey=... op:

- t=caps: wat deze indexer kan (zoeksoorten en categorieën);
- t=search, tvsearch, movie, music, book: zoeken in de spots (op tekst; voor series ook seizoen en aflevering);
- t=get&id=<message-id>: de NZB (die haalt de app zelf van Usenet, net als bij versturen);
- t=details&id=<message-id>: één spot.

Spotnet-categorieën worden de standaardcategorieën van Newznab (CATEGORIES hieronder). Ingetrokken spots, spots van
geblokkeerde afzenders of spotters en (met die optie) van nieuwe afzenders komen niet in de resultaten: dezelfde
regel als de lijst in de app (spots.hidden = 0). Erotiek volgt de instellingen: helemaal verbergen geldt ook hier;
"niet onder Alles" betekent hier: alleen als erom gevraagd wordt (categorie 6000).

Zoeken op ID (IMDb, TVDB, TVMaze) is een aparte optie, standaard uit: dan zoekt de app bij TVMaze (series) of IMDb
(films) de titel bij dat ID op. Er gaat alleen het ID naar buiten. Zonder die optie zeggen we in t=caps dat we
alleen op tekst zoeken; Sonarr en Radarr sturen dan gewoon de titel.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timezone
from urllib.parse import quote
from xml.sax import saxutils

import httpx

# Tekens die in XML 1.0 niet mogen (stuurtekens en dergelijke): eruit, anders is het hele antwoord ongeldig
_NOT_XML = re.compile("[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def escape(s: str) -> str:
    return saxutils.escape(_NOT_XML.sub("", s))


def quoteattr(s: str) -> str:
    return saxutils.quoteattr(_NOT_XML.sub("", s))


log = logging.getLogger("spotapp")

PATH = "/newznab/api"
LIMIT = 100              # hooguit zoveel resultaten per aanvraag (Sonarr en Radarr vragen er 100)
MAX_OFFSET = 5000        # verder terug bladeren heeft geen zin en kost alleen tijd
NS = "http://www.newznab.com/DTD/2010/feeds/attributes/"

# Newznab-categorieën: (id, naam, subcategorieën)
CATEGORIES = [
    (2000, "Movies", [(2030, "SD"), (2040, "HD"), (2045, "UHD")]),
    (5000, "TV", [(5030, "SD"), (5040, "HD"), (5045, "UHD")]),
    (3000, "Audio", [(3010, "MP3"), (3030, "Audiobook"), (3040, "Lossless")]),
    (7000, "Books", [(7020, "Ebook")]),
    (1000, "Console", []),
    (4000, "PC", [(4030, "Mac"), (4050, "Games"), (4060, "Mobile-iOS"), (4070, "Mobile-Android")]),
    (6000, "XXX", []),
]
# Welke Spotnet-categorie bij een Newznab-hoofdcategorie hoort
PARENT = {2000: "films", 5000: "series", 3000: "muziek", 7000: "boeken", 1000: "spellen", 6000: "erotiek"}
# Standaard per zoeksoort, als er geen categorie wordt meegestuurd
DEFAULT_CATS = {"tvsearch": ["series"], "movie": ["films"], "music": ["muziek"], "book": ["boeken"]}
VIDEO_CATS = {"films": 2000, "series": 5000}

ERRORS = {100: "Incorrect user credentials", 200: "Missing parameter", 201: "Incorrect parameter",
          202: "No such function", 300: "No such item", 900: "Unknown error", 910: "API disabled"}


def new_key() -> str:
    return secrets.token_hex(16)


def key_ok(given: str, key: str) -> bool:
    return bool(key) and secrets.compare_digest(str(given or "").encode(), key.encode())


def xml_error(code: int, text: str = "") -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<error code="{code}" '
            f'description={quoteattr(text or ERRORS.get(code, "Error"))}/>\n').encode("utf-8")


def caps(ids: bool, erotiek: bool, version: str) -> bytes:
    tv = "q,season,ep" + (",tvdbid,tvmazeid,imdbid,rid" if ids else "")
    movie = "q" + (",imdbid" if ids else "")
    cats = []
    for cid, name, subs in CATEGORIES:
        if cid == 6000 and not erotiek:
            continue
        inner = "".join(f'<subcat id="{s}" name="{n}"/>' for s, n in subs)
        cats.append(f'<category id="{cid}" name="{name}">{inner}</category>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<caps>'
        f'<server version="1.0" title="Spotvervanger" strapline="Spotnet" appversion={quoteattr(version)}/>'
        f'<limits max="{LIMIT}" default="{LIMIT}"/>'
        '<registration available="no" open="no"/>'
        '<searching>'
        '<search available="yes" supportedParams="q"/>'
        f'<tv-search available="yes" supportedParams="{tv}"/>'
        f'<movie-search available="yes" supportedParams="{movie}"/>'
        '<audio-search available="yes" supportedParams="q"/>'
        '<book-search available="yes" supportedParams="q"/>'
        '</searching>'
        f'<categories>{"".join(cats)}</categories></caps>\n').encode("utf-8")


def _subcats(s: dict) -> dict:
    sub = s.get("subcats") or {}
    if isinstance(sub, str):
        try:
            sub = json.loads(sub)
        except ValueError:
            sub = {}
    return sub if isinstance(sub, dict) else {}


def categories_of(s: dict) -> list[int]:
    """Newznab-categorieën van een spot: de precieze en de hoofdcategorie."""
    cat, res, sub = s.get("category"), int(s.get("resolution") or 0), _subcats(s)
    if cat in VIDEO_CATS:
        base = VIDEO_CATS[cat]
        exact = base + (45 if res >= 2160 else 40 if res >= 720 else 30 if res > 0 else 0)
    elif cat == "muziek":
        base = 3000
        a, c, z = sub.get("a", []), sub.get("c", []), sub.get("z", [])
        exact = 3030 if 3 in z else 3040 if any(x in (2, 4, 7, 8) for x in a) or 8 in c else 3010
    elif cat == "boeken":
        base, exact = 7000, 7020
    elif cat == "spellen":
        pc = any(x in (0, 1, 2) for x in sub.get("a", []))
        base, exact = (4000, 4050) if pc else (1000, 1000)
    elif cat == "applicaties":
        a = sub.get("a", [])
        base = 4000
        exact = 4030 if 1 in a else 4060 if 6 in a else 4070 if 7 in a else 4000
    elif cat == "erotiek":
        base = exact = 6000
    else:
        base = exact = 8000
    return [exact, base] if exact != base else [base]


def cat_where(cats: list[int], hide_all_erotiek: bool) -> tuple[list[str], list] | None:
    """Voorwaarde voor de gevraagde Newznab-categorieën. Bij films en series ook de kwaliteit (SD, HD, UHD); bij
    de rest alleen de hoofdcategorie. None: niets van wat gevraagd is, hebben wij (dan geen resultaten)."""
    parts, args = [], []
    for c in cats:
        parent = c - c % 1000
        if c in (4000,) or parent == 4000:
            ours = "spellen" if c == 4050 else "applicaties" if c in (4030, 4060, 4070) else None
            if ours:
                parts.append("s.category = ?")
                args.append(ours)
            else:
                parts.append("s.category IN ('applicaties', 'spellen')")
            continue
        ours = PARENT.get(parent)
        if not ours or (ours == "erotiek" and hide_all_erotiek):
            continue
        rest = c % 1000
        if ours in VIDEO_CATS and rest in (30, 40, 45):
            lo, hi = {30: (1, 720), 40: (720, 2160), 45: (2160, 1 << 30)}[rest]
            parts.append("(s.category = ? AND s.resolution >= ? AND s.resolution < ?)")
            args += [ours, lo, hi]
        else:
            parts.append("s.category = ?")
            args.append(ours)
    if not parts:
        return None
    return [f"({' OR '.join(parts)})"], args


def parse_cats(text: str) -> list[int]:
    out = []
    for x in (text or "").split(","):
        x = x.strip()
        if x.isdigit() and 1000 <= int(x) <= 9999 and int(x) not in out:
            out.append(int(x))
    return out[:40]


def episode_where(season: str, ep: str) -> tuple[list[str], list]:
    """Seizoen (en aflevering) voor tvsearch. Een seizoenspakket telt mee als het seizoen erin zit."""
    where, args = [], []
    if not season.strip():
        return where, args
    m = re.fullmatch(r"s?(\d{1,4})", season.strip(), re.I)
    if not m:
        return ["0"], []  # datum of iets anders dat we niet kennen: dan niets (liever dan alles)
    sn = int(m.group(1))
    e = re.fullmatch(r"e?(\d{1,4})", ep.strip(), re.I) if ep.strip() else None
    if ep.strip() and not e:
        return ["0"], []
    if e:
        en = int(e.group(1))
        where.append("(s.season = ? AND s.is_pack = 0 AND s.episode <= ? AND IFNULL(s.episode_end, s.episode) >= ?)")
        args += [sn, en, en]
    else:
        where.append("(s.season <= ? AND IFNULL(s.season_end, s.season) >= ?)")
        args += [sn, sn]
    return where, args


def _date(stamp: int) -> str:
    try:
        return format_datetime(datetime.fromtimestamp(max(int(stamp or 0), 0), timezone.utc))
    except (OverflowError, ValueError, OSError):
        return format_datetime(datetime.fromtimestamp(0, timezone.utc))


def rss(items: list[dict], base: str, apikey: str, offset: int, total: int, extended: bool = True) -> bytes:
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n',
           f'<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:newznab="{NS}">',
           '<channel><title>Spotvervanger</title><description>Spotnet</description>',
           f'<link>{escape(base)}/</link>',
           f'<newznab:response offset="{offset}" total="{total}"/>']
    for s in items:
        mid = s["messageid"]
        link = f"{base}{PATH}?t=get&id={quote(mid, safe='')}&apikey={apikey}"
        size = int(s.get("size") or 0)
        cats = categories_of(s)
        out.append("<item>")
        out.append(f"<title>{escape(s['title'])}</title>")
        out.append(f'<guid isPermaLink="false">{escape(mid)}</guid>')
        out.append(f"<link>{escape(link)}</link>")
        out.append(f"<pubDate>{_date(s.get('stamp'))}</pubDate>")
        out.append(f"<category>{escape(str(s.get('category') or ''))}</category>")
        out.append(f"<description>{escape(s['title'])}</description>")
        out.append(f'<enclosure url={quoteattr(link)} length="{size}" type="application/x-nzb"/>')
        for c in cats:
            out.append(f'<newznab:attr name="category" value="{c}"/>')
        out.append(f'<newznab:attr name="size" value="{size}"/>')
        out.append(f'<newznab:attr name="guid" value={quoteattr(mid)}/>')
        if extended:
            if s.get("poster"):
                out.append(f'<newznab:attr name="poster" value={quoteattr(str(s["poster"]))}/>')
            out.append(f'<newznab:attr name="usenetdate" value="{_date(s.get("stamp"))}"/>')
            if s.get("season") is not None:
                out.append(f'<newznab:attr name="season" value="S{int(s["season"]):02d}"/>')
            if s.get("episode") is not None and not s.get("is_pack"):
                out.append(f'<newznab:attr name="episode" value="E{int(s["episode"]):02d}"/>')
            if s.get("year"):
                out.append(f'<newznab:attr name="year" value="{int(s["year"])}"/>')
        out.append("</item>")
    out.append("</channel></rss>\n")
    return "".join(out).encode("utf-8")


class Lookup:
    """Titel bij een ID (alleen met de optie 'zoeken op ID'). TVMaze voor series, IMDb voor films. Onthoudt de
    uitkomst een dag, zodat Sonarr die elke paar minuten zoekt niet steeds een vraag naar buiten veroorzaakt."""

    def __init__(self, user_agent: str, client=None):
        self.ua = user_agent
        self.client = client  # voor de tests: een httpx.Client met een nep-transport
        self.cache: dict[str, tuple[float, tuple[str, int | None] | None]] = {}
        self.lock = threading.Lock()

    def _get(self, url: str):
        headers = {"User-Agent": self.ua, "Accept": "application/json"}
        if self.client is not None:
            return self.client.get(url, headers=headers)
        with httpx.Client(timeout=10, follow_redirects=True) as c:
            return c.get(url, headers=headers)

    def _cached(self, key: str, fn) -> tuple[str, int | None] | None:
        now = time.time()
        with self.lock:
            hit = self.cache.get(key)
            if hit and now - hit[0] < 86400:
                return hit[1]
        try:
            value = fn()
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as e:
            log.warning("Newznab: titel bij %s opzoeken lukte niet: %s", key, e)
            return None  # niet onthouden: de volgende keer opnieuw proberen
        with self.lock:
            if len(self.cache) > 2000:
                self.cache.clear()
            self.cache[key] = (now, value)
        return value

    def show(self, tvdbid: str = "", tvmazeid: str = "", imdbid: str = "", rid: str = "") -> tuple[str, int | None] | None:
        if tvmazeid.isdigit():
            key, url = f"tvmaze:{tvmazeid}", f"https://api.tvmaze.com/shows/{int(tvmazeid)}"
        elif tvdbid.isdigit():
            key, url = f"tvdb:{tvdbid}", f"https://api.tvmaze.com/lookup/shows?thetvdb={int(tvdbid)}"
        elif imdb := _imdb(imdbid):
            key, url = f"imdb-tv:{imdb}", f"https://api.tvmaze.com/lookup/shows?imdb={imdb}"
        elif rid.isdigit():
            key, url = f"tvrage:{rid}", f"https://api.tvmaze.com/lookup/shows?tvrage={int(rid)}"
        else:
            return None

        def fetch():
            r = self._get(url)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            d = r.json()
            name = str(d["name"]).strip()
            year = str(d.get("premiered") or "")[:4]
            return (name, int(year) if year.isdigit() else None) if name else None
        return self._cached(key, fetch)

    def movie(self, imdbid: str) -> tuple[str, int | None] | None:
        imdb = _imdb(imdbid)
        if not imdb:
            return None

        def fetch():
            r = self._get(f"https://v2.sg.media-imdb.com/suggestion/t/{imdb}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            for d in r.json().get("d", []):
                if d.get("id") == imdb and d.get("l"):
                    y = d.get("y")
                    return str(d["l"]).strip(), int(y) if isinstance(y, int) else None
            return None
        return self._cached(f"imdb:{imdb}", fetch)


def _imdb(value: str) -> str:
    m = re.fullmatch(r"(?:tt)?(\d{1,10})", (value or "").strip(), re.I)
    return f"tt{int(m.group(1)):07d}" if m else ""


def clean_query(q: str) -> str:
    """Zoekwoorden uit Sonarr en dergelijke: leestekens weg (die kent de zoekindex toch niet), hooguit 200 tekens."""
    q = re.sub(r"[^\w\s]", " ", (q or "").replace("'", ""), flags=re.U)
    return " ".join(q.split())[:200]
