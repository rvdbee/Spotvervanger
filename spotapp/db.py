"""SQLite-opslag voor spots, verzonden downloads en instellingen.

Ontworpen voor miljoenen spots:
- `spots.id` is chronologisch (tijdstempel << 20 | hash), zodat "nieuwste eerst"
  gewoon de primaire sleutel achteruit leest en de zoekindex vroeg kan stoppen.
- Een FTS5-zoekindex (met prefix-index) voor zoeken op woorden en woorddelen.
- Tellers per categorie en een series-overzicht worden door triggers bijgehouden,
  zodat die schermen niet alle spots hoeven door te lopen.
- Spots van geblokkeerde (en desgewenst nieuwe) afzenders krijgen een markering `hidden`;
  lijst, zoeken, tellers en series laten alleen zichtbare spots zien.
"""
from __future__ import annotations

import base64
import functools
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zlib
from pathlib import Path

from . import extlists
from .i18n import N_, tr
from .releases import clean_rel, parse_release, normalize_key
from .runtime import keep_private
from .spotnet import (SIG_VALID, SpotHeader, CATEGORIES, categorize, Withdrawal, dutch_of, genre_of, key_fingerprint, spotter_id,
                      withdrawal_applies)

SCHEMA_VERSION = 5
log = logging.getLogger("spotapp")
ID_BITS = 20

# Volgorde van de lijst (sinds 9.3b6: op een kolomkop klikken). Altijd met id als tweede sleutel, zodat verder
# laden (offset) niets overslaat of dubbel geeft. Titel = de naam die de lijst toont (film/serie), anders de titel.
_TITLE = "COALESCE(NULLIF(s.name, ''), s.title) COLLATE NOCASE"
SORT_SQL = {
    "new": "s.id DESC", "old": "s.id ASC",
    "title": f"{_TITLE} ASC, s.id DESC", "title_desc": f"{_TITLE} DESC, s.id DESC",
    "genre": "s.genre = '', s.genre COLLATE NOCASE ASC, s.id DESC",
    "genre_desc": "s.genre = '', s.genre COLLATE NOCASE DESC, s.id DESC",
    "poster": "s.poster COLLATE NOCASE ASC, s.id DESC", "poster_desc": "s.poster COLLATE NOCASE DESC, s.id DESC",
    "size": "s.size DESC, s.id DESC", "size_asc": "s.size ASC, s.id DESC",
}


def sort_rows(rows: list[dict], sort: str) -> list[dict]:
    """Zelfde volgorde als SORT_SQL, voor rijen uit twee bronnen (zoeken met omschrijvingen erbij)."""
    rows = sorted(rows, key=lambda d: d["id"], reverse=sort != "old")
    title = lambda d: (d.get("name") or d.get("title") or "").lower()  # noqa: E731
    keys = {"title": (title, False), "title_desc": (title, True),
            "genre": (lambda d: (d.get("genre") or "").lower(), False),
            "genre_desc": (lambda d: (d.get("genre") or "").lower(), True),
            "poster": (lambda d: (d.get("poster") or "").lower(), False),
            "poster_desc": (lambda d: (d.get("poster") or "").lower(), True),
            "size": (lambda d: d.get("size") or 0, True), "size_asc": (lambda d: d.get("size") or 0, False)}
    if sort in keys:
        fn, rev = keys[sort]
        rows.sort(key=fn, reverse=rev)
        if sort.startswith("genre"):
            rows.sort(key=lambda d: not d.get("genre"))  # zonder genre achteraan
    return rows
ID_MASK = (1 << ID_BITS) - 1
POSTED_ARTNUM = 1 << 62  # eigen reactie die we nog niet op de server zagen (staat dan onderaan)
# Sinds 9.6.4 leidt de app meer af uit de categorie-codes van een spot (Nederlands, genre van spellen en applicaties).
# Voor de spots die er al waren gebeurt dat één keer, op de achtergrond (DB.rederive); dit onthoudt dat het gedaan is.
DERIVED_KEY = "derived"     # runtime: het nummer hieronder zodra deze database is doorgerekend
DERIVED_VERSION = 2         # 1: Nederlands en genre (9.6.4); 2: spots met maar één kenmerk (10.1b3)
LISTS_TODO = "lists_todo"   # runtime: {"from": tijdstempel of null, "nr": n}: spots moeten de lijsten nog volgen
RULES_KEY = "rules_upto"    # runtime: tot en met dit artikelnummer zijn BARE en de externe lijsten toegepast...
RULES_LOW = "rules_from"    # ...en vanaf dit (sinds 10.1.1): samen wat deze versie zelf opsloeg of nakeek
DERIVED_SPAN = 30 * 86400   # zoveel tijd aan spots per stap: kort, zodat ophalen en de lijst gewoon doorgaan
LATE_KEY = "late_spots"     # runtime: [[artikelnummer, tijdstip], ...] van alsnog binnengekomen spots (sinds 9.6.2)
LATE_KEEP = 31 * 86400      # zo lang onthouden (nieuw gaat hooguit een maand terug)
LATE_MAX = 2000             # en hooguit zoveel
LATE_ASK = 500              # hooguit zoveel in één zoekvraag


def _late_row(r) -> bool:
    return isinstance(r, list) and len(r) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in r)


# Redenen om een spot te verbergen (bits in spots.hidden)
HIDE_BLOCKED = 1   # afzender geblokkeerd
HIDE_NEW = 2       # nieuwe afzender (alleen met de optie 'hide_new_posters')
HIDE_WITHDRAWN = 4  # ingetrokken door de spotter zelf of door een moderator (DISPOSE, zie spotnet.py)
HIDE_KEY = 8       # spotter geblokkeerd (op zijn sleutel, sinds 9.3b5; anders dan HIDE_BLOCKED gaat dat niet op naam)
HIDE_LIST = 16      # spotter staat op een externe blacklist die aan staat (sinds 10.1b3, zie extlists.py)
HIDE_BARE = 32      # film of serie met maar één kenmerk: Spotnet neemt die niet op (sinds 10.1b3, zie BARE)
HIDE_MASK = HIDE_BLOCKED | HIDE_NEW | HIDE_WITHDRAWN | HIDE_KEY | HIDE_LIST | HIDE_BARE
# Spots in Beeld (films, series, boeken, erotiek) met precies één subcategorie. Spotnet neemt ze niet op; het zijn
# testberichten en proeven op andere programma's. Alleen spots met een eigen sleutel: bij spots van voor maart 2011
# komt het gewoon voor. In de database staat dan één getal, dus geen komma, bijvoorbeeld {"a":[1]}.
LISTED = "IFNULL(key_id, 0) IN (SELECT id FROM spot_keys WHERE listed != 0)"   # spots waar HIDE_LIST bij hoort
BARE = "hcat = 0 AND key_id IS NOT NULL AND instr(subcats, ',') = 0 AND subcats GLOB '*[0-9]*'"
NEW_POSTER_SPOTS = 10   # nieuw = minder spots dan dit...
NEW_POSTER_DAYS = 30    # ...of korter actief dan dit aantal dagen

SCHEMA = """
CREATE TABLE IF NOT EXISTS spots (
    id          INTEGER PRIMARY KEY,      -- stamp << 20 | crc32(messageid) & 0xFFFFF
    messageid   TEXT NOT NULL UNIQUE,
    artnum      INTEGER DEFAULT 0,
    title       TEXT NOT NULL,
    tag         TEXT DEFAULT '',
    poster      TEXT DEFAULT '',
    hcat        INTEGER DEFAULT 0,
    category    TEXT DEFAULT 'films',
    subcats     TEXT DEFAULT '{}',
    genre       TEXT DEFAULT '',
    size        INTEGER DEFAULT 0,
    stamp       INTEGER DEFAULT 0,
    name        TEXT DEFAULT '',
    namekey     TEXT DEFAULT '',
    year        INTEGER,
    kind        TEXT DEFAULT 'film',
    season      INTEGER,
    season_end  INTEGER,
    episode     INTEGER,
    episode_end INTEGER,
    is_pack     INTEGER DEFAULT 0,
    resolution  INTEGER DEFAULT 0,
    nlsub       INTEGER DEFAULT 0,
    rel         TEXT DEFAULT '{}',
    hidden      INTEGER NOT NULL DEFAULT 0, -- 0 = zichtbaar, anders de redenen (HIDE_BLOCKED, HIDE_NEW enz.) opgeteld
    key_id      INTEGER,                    -- sinds 9.3b5: eigen sleutel van de spotter (spot_keys.id), of NULL
    sig         INTEGER NOT NULL DEFAULT 0  -- ...en de handtekening: 0 nog niet nagekeken, 1 klopt, 2 klopt niet,
                                            -- 3 niet na te kijken (spotnet.SIG_*)
);
CREATE INDEX IF NOT EXISTS ix_spots_cat ON spots(category);
-- Artikelnummer = volgorde van binnenkomst op de server: daarmee bepalen we wat 'nieuw' is
CREATE INDEX IF NOT EXISTS ix_spots_art ON spots(artnum, category);
-- Series: alles wat het series-overzicht nodig heeft zit in de index, dus opnieuw tellen (na blokkeren
-- of opschonen) hoeft de spots zelf niet te lezen
CREATE INDEX IF NOT EXISTS ix_spots_series ON spots(namekey, hidden, season, season_end, is_pack, episode)
    WHERE kind = 'serie';
-- Spots per afzender (hoofdletters maken niet uit): blokkeren gaat daarmee meteen
CREATE INDEX IF NOT EXISTS ix_spots_poster ON spots(poster COLLATE NOCASE);
-- Alleen de verborgen spots: om ze weer te tonen en om ze uit de tellers voor 'nieuw' te halen
CREATE INDEX IF NOT EXISTS ix_spots_hidden ON spots(artnum, category, hidden) WHERE hidden != 0;

CREATE TABLE IF NOT EXISTS cat_counts (category TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS shows (
    namekey TEXT PRIMARY KEY, name TEXT, latest INTEGER, n INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_shows_latest ON shows(latest);
CREATE TABLE IF NOT EXISTS show_seasons (
    namekey TEXT, season INTEGER, season_end INTEGER, is_pack INTEGER,
    eps INTEGER DEFAULT 0, n INTEGER DEFAULT 0, latest INTEGER,
    PRIMARY KEY (namekey, season, season_end, is_pack)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS show_eps (
    namekey TEXT, season INTEGER, episode INTEGER,
    PRIMARY KEY (namekey, season, episode)) WITHOUT ROWID;

-- Tellers en series-overzicht gaan alleen over zichtbare spots
CREATE TRIGGER IF NOT EXISTS spots_count_ai AFTER INSERT ON spots WHEN new.hidden = 0 BEGIN
  INSERT INTO cat_counts(category, n) VALUES (new.category, 1)
    ON CONFLICT(category) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS spots_count_ad AFTER DELETE ON spots WHEN old.hidden = 0 BEGIN
  UPDATE cat_counts SET n = n - 1 WHERE category = old.category;
END;
CREATE TRIGGER IF NOT EXISTS spots_count_au AFTER UPDATE OF hidden ON spots
WHEN (old.hidden = 0) != (new.hidden = 0) BEGIN
  INSERT INTO cat_counts(category, n) VALUES (new.category, CASE WHEN new.hidden = 0 THEN 1 ELSE -1 END)
    ON CONFLICT(category) DO UPDATE SET n = n + excluded.n;
END;
CREATE TRIGGER IF NOT EXISTS spots_show_ai AFTER INSERT ON spots
WHEN new.kind = 'serie' AND new.namekey != '' AND (new.season IS NOT NULL OR new.is_pack = 1) AND new.hidden = 0 BEGIN
  INSERT INTO shows(namekey, name, latest, n) VALUES (new.namekey, new.name, new.stamp, 1)
    ON CONFLICT(namekey) DO UPDATE SET n = n + 1,
      name = CASE WHEN excluded.latest >= latest THEN excluded.name ELSE name END,
      latest = MAX(latest, excluded.latest);
  INSERT INTO show_seasons(namekey, season, season_end, is_pack, n, latest)
    VALUES (new.namekey, IFNULL(new.season, -1), IFNULL(new.season_end, -1), new.is_pack, 1, new.stamp)
    ON CONFLICT(namekey, season, season_end, is_pack) DO UPDATE SET n = n + 1, latest = MAX(latest, excluded.latest);
  INSERT OR IGNORE INTO show_eps(namekey, season, episode)
    SELECT new.namekey, new.season, new.episode WHERE new.episode IS NOT NULL AND new.is_pack = 0;
END;
CREATE TRIGGER IF NOT EXISTS show_eps_ai AFTER INSERT ON show_eps BEGIN
  UPDATE show_seasons SET eps = eps + 1
   WHERE namekey = new.namekey AND season = new.season AND season_end = -1 AND is_pack = 0;
END;

-- Per afzender: eerste spot (tijdstempel) en aantal spots, voor 'nieuwe afzenders verbergen'
CREATE TABLE IF NOT EXISTS posters (
    name TEXT COLLATE NOCASE PRIMARY KEY, first INTEGER NOT NULL, n INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS spots_poster_ai AFTER INSERT ON spots BEGIN
  INSERT INTO posters(name, first, n) VALUES (IFNULL(new.poster, ''), new.id >> 20, 1)
    ON CONFLICT(name) DO UPDATE SET n = n + 1, first = MIN(first, excluded.first);
END;
CREATE TABLE IF NOT EXISTS blocked (name TEXT COLLATE NOCASE PRIMARY KEY, at INTEGER) WITHOUT ROWID;

-- Geldige intrekkingen (DISPOSE): welke spot, door wie ('*' = moderator, anders spotter-id) en wanneer.
-- Ook voor spots die (nog) niet in de database staan: de geschiedenis komt van nieuw naar oud binnen.
CREATE TABLE IF NOT EXISTS withdrawn (
    messageid TEXT NOT NULL, spotter TEXT NOT NULL, stamp INTEGER NOT NULL,
    PRIMARY KEY (messageid, spotter)) WITHOUT ROWID;

-- Reacties, alleen van spots waarbij je op "Reacties ophalen" klikte.
CREATE TABLE IF NOT EXISTS comments (
    spot_id     INTEGER NOT NULL,
    id          INTEGER NOT NULL,         -- stamp << 20 | crc32(messageid) & 0xFFFFF
    artnum      INTEGER NOT NULL,         -- nummer in free.usenet
    rating      INTEGER NOT NULL DEFAULT 0,
    poster      TEXT,
    body        TEXT,                     -- NULL = alleen verwijzing (uit versie 3), tekst nog niet opgehaald
    PRIMARY KEY (spot_id, id)
) WITHOUT ROWID;
-- Tot welk artikelnummer in free.usenet al naar reacties op een spot is gezocht
CREATE TABLE IF NOT EXISTS comment_scans (
    spot_id     INTEGER PRIMARY KEY,
    upto        INTEGER NOT NULL,
    done        INTEGER NOT NULL DEFAULT 0,  -- 1 = de zoekperiode is voorbij, niets meer te zoeken
    at          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS downloads (
    messageid   TEXT PRIMARY KEY,
    title       TEXT,
    sent_at     INTEGER,
    nzo_id      TEXT DEFAULT '',
    namekey     TEXT DEFAULT '',
    season      INTEGER,
    episode     INTEGER,
    category    TEXT DEFAULT ''           -- sinds 9.1: om de geschiedenis per categorie te kunnen wissen
);
-- Eigen spots, geplaatst vanuit de app (sinds 9.1): om ze terug te zien en binnen 5 dagen in te trekken
CREATE TABLE IF NOT EXISTS own_spots (
    messageid   TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    poster      TEXT DEFAULT '',
    hcat        INTEGER DEFAULT 0,
    subcats     TEXT DEFAULT '',          -- zoals in de From-header, bijv. a09b11c02d07z01
    category    TEXT DEFAULT '',
    size        INTEGER DEFAULT 0,
    posted_at   INTEGER NOT NULL,
    demo        INTEGER NOT NULL DEFAULT 0,
    withdrawn_at INTEGER,                 -- NULL = niet ingetrokken
    withdraw_id TEXT DEFAULT '',          -- message-id van het intrekbericht
    spotter     TEXT DEFAULT ''           -- sinds 9.3b3: spotter-ID van de sleutel waarmee hij geplaatst is
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sync_state (grp TEXT PRIMARY KEY, last INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runtime (key TEXT PRIMARY KEY, value TEXT);
"""

# Sinds 9.3b5: de eigen sleutels van spotters, elk één keer (een spot verwijst ernaar met key_id). Na de kolom
# key_id (die een bestaande database er in _migrate bij krijgt), want de triggers gebruiken hem.
KEY_SCHEMA = """
CREATE TABLE IF NOT EXISTS spot_keys (
    id          INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,         -- SHA-256 van de modulus (spotnet.key_fingerprint)
    spotter     TEXT NOT NULL,                -- spotter-ID zoals Spotweb en Spotnet het tonen (CRC32, kort)
    modulus     TEXT NOT NULL,                -- de publieke sleutel (base64); exponent is altijd 65537
    first       INTEGER NOT NULL DEFAULT 0,   -- oudste en nieuwste spot (tijdstempel)
    last        INTEGER NOT NULL DEFAULT 0,
    name        TEXT NOT NULL DEFAULT '',     -- afzender bij de nieuwste spot
    n           INTEGER NOT NULL DEFAULT 0,   -- aantal spots (via triggers)
    blocked     INTEGER NOT NULL DEFAULT 0,   -- 0, of wanneer je deze spotter blokkeerde
    trusted     INTEGER NOT NULL DEFAULT 0,   -- sinds 10.1b3: 0, of wanneer je zei dat je deze spotter vertrouwt
    listed      INTEGER NOT NULL DEFAULT 0    -- ...en 1 als hij op een externe blacklist staat die aan staat, en jij
                                              -- hem niet vertrouwt: zijn spots krijgen dan HIDE_LIST
);
CREATE TRIGGER IF NOT EXISTS spots_key_ai AFTER INSERT ON spots WHEN new.key_id IS NOT NULL BEGIN
  UPDATE spot_keys SET n = n + 1 WHERE id = new.key_id;
END;
CREATE TRIGGER IF NOT EXISTS spots_key_au AFTER UPDATE OF key_id ON spots WHEN old.key_id IS NOT new.key_id BEGIN
  UPDATE spot_keys SET n = n - 1 WHERE id = old.key_id;
  UPDATE spot_keys SET n = n + 1 WHERE id = new.key_id;
END;
CREATE TRIGGER IF NOT EXISTS spots_key_ad AFTER DELETE ON spots WHEN old.key_id IS NOT NULL BEGIN
  UPDATE spot_keys SET n = n - 1 WHERE id = old.key_id;
END;
-- Sinds 9.3b6: Mijn filters (zie filters.py). spec = JSON, altijd nagekeken voordat hij hier komt.
CREATE TABLE IF NOT EXISTS filters (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    icon        TEXT NOT NULL DEFAULT '',
    pos         INTEGER NOT NULL DEFAULT 0,   -- volgorde in de zijbalk
    spec        TEXT NOT NULL DEFAULT '{}',
    show_new    INTEGER NOT NULL DEFAULT 1,   -- aantal nieuwe spots (+) in de zijbalk tonen
    created     INTEGER NOT NULL DEFAULT 0,
    updated     INTEGER NOT NULL DEFAULT 0,
    folder      INTEGER                       -- sinds 9.6: map (filter_folders.id), NULL = geen map
);
-- Sinds 10.1b3: externe black- en whitelists (zie extlists.py). Van de sleutels op zo'n lijst bewaren we alleen de
-- vingerafdruk (als in spot_keys), niet de naam die erbij staat.
CREATE TABLE IF NOT EXISTS ext_lists (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,                -- 'black' of 'white'
    builtin     TEXT NOT NULL DEFAULT '',     -- een lijst die de app zelf al kent (extlists.BUILTIN), of ''
    name        TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 0,
    checked     INTEGER NOT NULL DEFAULT 0,   -- wanneer voor het laatst geprobeerd...
    updated     INTEGER NOT NULL DEFAULT 0,   -- ...en wanneer het voor het laatst lukte
    error       TEXT NOT NULL DEFAULT ''      -- waarom het de laatste keer niet lukte
);
CREATE TABLE IF NOT EXISTS ext_keys (
    fingerprint TEXT NOT NULL,
    list        INTEGER NOT NULL,             -- ext_lists.id
    PRIMARY KEY (fingerprint, list)
) WITHOUT ROWID;
-- Sinds 9.6: mappen voor Mijn filters (één niveau)
CREATE TABLE IF NOT EXISTS filter_folders (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    icon        TEXT NOT NULL DEFAULT '',
    pos         INTEGER NOT NULL DEFAULT 0
);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS spots_fts USING fts5(
    title, poster, tag, content='spots', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2', prefix='2 3 4', detail='none');
CREATE TRIGGER IF NOT EXISTS spots_fts_ai AFTER INSERT ON spots BEGIN
  INSERT INTO spots_fts(rowid, title, poster, tag) VALUES (new.id, new.title, new.poster, new.tag);
END;
CREATE TRIGGER IF NOT EXISTS spots_fts_ad AFTER DELETE ON spots BEGIN
  INSERT INTO spots_fts(spots_fts, rowid, title, poster, tag) VALUES ('delete', old.id, old.title, old.poster, old.tag);
END;
"""

INSERT_SQL = (
    "INSERT OR IGNORE INTO spots(id, messageid, artnum, title, tag, poster, hcat, category, subcats, genre, "
    "size, stamp, name, namekey, year, kind, season, season_end, episode, episode_end, is_pack, "
    "resolution, nlsub, rel, hidden, key_id, sig) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")

DEFAULT_SETTINGS = {
    "nntp_host": "news.eweka.nl",
    "nntp_port": 563,
    "nntp_ssl": True,
    "nntp_user": "",
    "nntp_pass": "",
    "sab_url": "http://localhost:8080",
    "sab_apikey": "",
    "sab_cat_films": "movies",
    "sab_cat_series": "tv",
    "sab_cat_other": "",
    # Sinds 10.0b3: ook de andere categorieën van Spotvervanger hebben een eigen veld ("" = wat bij overig staat;
    # zie downloader.category_for). Hetzelfde bij NZBGet en, als submap, bij 'NZB opslaan in een map'.
    "sab_cat_boeken": "",
    "sab_cat_muziek": "",
    "sab_cat_spellen": "",
    "sab_cat_applicaties": "",
    "sab_cat_erotiek": "",
    "sab_embedded": False,          # de ingebouwde SABnzbd gebruiken (sinds 10.0, alleen Windows; zie sabembed.py)
    "sab_embedded_keep": False,     # ...en die laten doordraaien als Spotvervanger stopt
    "download_client": "sabnzbd",   # waar spots naartoe gaan: "sabnzbd", "nzbget" of "folder" (downloader.py, sinds 9.5)
    "nzbget_url": "http://localhost:6789",
    "nzbget_user": "nzbget",        # ControlUsername van NZBGet (dit is zijn standaardwaarde)
    "nzbget_pass": "",              # ControlPassword
    "nzbget_cat_films": "Movies",   # de categorieën die NZBGet zelf al heeft
    "nzbget_cat_series": "Series",
    "nzbget_cat_other": "",
    "nzbget_cat_boeken": "",
    "nzbget_cat_muziek": "",
    "nzbget_cat_spellen": "",
    "nzbget_cat_applicaties": "",
    "nzbget_cat_erotiek": "",
    "nzb_dir": "",                  # NZB opslaan in een map: de map (volledig pad)
    "nzb_dir_films": "",            # ...met een submap voor films ("" = geen submap)
    "nzb_dir_series": "",           # ...en voor series
    "nzb_dir_boeken": "",           # ...en sinds 10.0b3 voor elke andere categorie
    "nzb_dir_muziek": "",
    "nzb_dir_spellen": "",
    "nzb_dir_applicaties": "",
    "nzb_dir_erotiek": "",
    "history_days": 0,          # zoveel dagen geschiedenis ophalen, 0 = alles wat de server heeft
    "sync_interval_min": 30,    # 0 = alleen bij het opstarten en handmatig
    "pref_resolution": 2160,
    "pref_max_resolution": 2160,
    "pref_nlsub": True,
    "pref_require_nlsub": False,
    "pref_hdr": True,
    "pref_avoid_3d": True,
    "hide_erotiek": True,       # erotiek niet onder "Alles", wel onder Erotiek
    "hide_erotiek_all": False,  # erotiek helemaal niet tonen
    "hide_new_posters": False,  # spots van nieuwe afzenders verbergen (geblokkeerde staan in tabel 'blocked')
    "language": "",             # taal van de interface: "" = die van de browser, of "nl", "en", ...
    "comment_name": "",         # naam bij je eigen reacties
    "spot_name": "",            # afzender bij je eigen spots (zonder spaties, zie spotnet.clean_poster)
    "nntp_post_host": "",       # server om reacties te plaatsen; "" = automatisch (zie service.post_host)
    "comment_spotnet_header": True,  # reacties met X-Newsreader "Spotnet", zodat Spotnet 3.0 ze toont (spotnet.SPOTNET_NEWSREADER)
    "update_check": True,       # bij het opstarten en elke dag kijken of er een nieuwe versie is (update.py)
    "update_beta": False,       # ook bètaversies aanbieden
    "images": "usenet",         # afbeeldingen bij spots: "all", "usenet" (geen andere websites) of "none" (app.py)
    "hover_image": False,       # afbeelding tonen als de muis in de lijst op een titel blijft staan (sinds 10.0b5)
    "theme": "auto",            # licht of donker: "auto" (zoals Windows of de telefoon), "light" of "dark"
    "new_reset_on_refresh": False,  # nieuw-markeringen (dikgedrukt, +tellers) wissen bij de knop Vernieuwen (9.5)
    "desc_search": False,       # zoeken in omschrijvingen (aparte zoekdatabase, zie descindex.py)
    "desc_days": 90,            # ...zoveel dagen terug (30, 90, 365, 1095, 1825, 3650; 0 = alles)
    "desc_connections": 2,      # ...met zoveel eigen verbindingen met de Usenet-server
    "id_backfill": True,        # spotteridentiteit van oudere spots aanvullen (service.SpotService._backfill)
    "newznab_enabled": False,   # Newznab-API voor Sonarr, Radarr enz. (sinds 9.6, zie newznab.py)
    "newznab_key": "",          # ...met deze API-key (maakt de app zelf)
    "newznab_ids": False,       # ...en zoeken op ID: titel opzoeken bij TVMaze of IMDb (alleen het ID gaat naar buiten)
}

SECRET_KEYS = {"nntp_pass", "sab_apikey", "nzbget_pass", "newznab_key"}


_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def fold(name: str) -> str:
    """Naam vergelijkbaar maken zoals SQLite's NOCASE doet (alleen A-Z worden kleine letters)."""
    return (name or "").translate(_FOLD)


def parse_settings(rows) -> dict:
    """Instellingen uit rijen (key, value) van de tabel settings, aangevuld met de standaardwaarden."""
    out = dict(DEFAULT_SETTINGS)
    for key, value in rows:
        if key not in DEFAULT_SETTINGS:
            continue  # instelling uit een oudere versie
        try:
            value = json.loads(value)
        except Exception:  # noqa: BLE001 - geen JSON: dan de waarde zoals hij er staat
            pass
        out[key] = _typed(DEFAULT_SETTINGS[key], value)
    return out


def _typed(default, value):
    """Een instelling met de soort waarde van zijn standaard (aan/uit, getal of tekst), wat er ook bewaard is
    (sinds 9.6.4): de rest van de app rekent daarop. Past het echt niet, dan geldt de standaardwaarde."""
    if isinstance(default, bool):
        if isinstance(value, str) and value.lower() in ("0", "1", "true", "false"):
            return value.lower() in ("1", "true")
        return value if isinstance(value, bool) else bool(value) if type(value) is int and value in (0, 1) else default
    if isinstance(default, int):
        if isinstance(value, bool):
            return default
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, str) and re.fullmatch(r"-?\d{1,9}", value.strip()):
            value = int(value)
        return value if isinstance(value, int) and abs(value) < 1 << 31 else default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value if isinstance(value, str) else default


def spot_id(stamp: int, messageid: str) -> int:
    return (max(int(stamp or 0), 0) << ID_BITS) | (zlib.crc32(messageid.encode("utf-8", "replace")) & ID_MASK)


def _compact_rel(d: dict) -> dict:
    """Alleen ingevulde kwaliteitsvelden bewaren (scheelt veel ruimte bij miljoenen spots)."""
    skip = {"name", "key", "year", "kind", "season", "season_end", "episode", "episode_end", "is_pack"}
    return {k: v for k, v in d.items() if v and k not in skip}


def _fts_terms(word: str) -> list[str]:
    return [t for t in re.split(r"[\W_]+", word) if t]


# --- grenzen aan een zoekopdracht (sinds 10.0b3) ---
# Een gewone zoekopdracht kost een paar honderdsten van een seconde, ook met miljoenen spots. Voor het uitzonderlijke
# geval dat het zoeken veel langer zou duren, zijn er een maximum aan woorden en een tijdsgrens. Beide ruim: wie
# gewoon zoekt, komt er nooit aan.
SEARCH_SECONDS = 30.0       # zo lang mag het zoeken in titel, afzender en tag duren
MAX_SEARCH_TERMS = 50       # uit zoveel woorden mag een zoekopdracht bestaan (een geplakte releasenaam telt er ~20)
TOO_SLOW = N_("Deze zoekopdracht duurt te lang en is gestopt. Zoek met minder woorden, of met langere woorden.")
TOO_MANY = N_("Te veel zoekwoorden: een zoekopdracht mag uit hooguit {n} woorden bestaan.")


class SearchError(Exception):
    """Een zoekopdracht die de app niet (verder) uitvoert. `text` is een melding voor de interface (Nederlands;
    app.py vertaalt hem), `values` wat daarin wordt ingevuld. `slow`: afgebroken omdat het te lang duurde."""

    def __init__(self, text: str, slow: bool = False, **values):
        super().__init__(text)
        self.text, self.slow, self.values = text, slow, values


def search_terms(q: str) -> tuple[list[str], list[str]]:
    """De woorden van een zoekopdracht zoals de zoekindex ze ziet: (moeten erin staan, mogen er niet in staan).
    Elk woord één keer (hoofdletters maken niet uit): hetzelfde woord nog eens vragen verandert de uitkomst niet."""
    pos: dict[str, str] = {}
    neg: dict[str, str] = {}
    for w in q.split():
        minus = w.startswith("-") and len(w) > 1
        for t in _fts_terms(w[1:] if minus else w):
            (neg if minus else pos).setdefault(t.casefold(), t)
    return list(pos.values()), list(neg.values())


def check_search(q: str) -> None:
    """SearchError als de zoekopdracht uit te veel woorden bestaat."""
    pos, neg = search_terms(q)
    if max(len(pos) + len(neg), len(q.split())) > MAX_SEARCH_TERMS:
        raise SearchError(TOO_MANY, n=MAX_SEARCH_TERMS)


class Watch:
    """Breekt af wat er op een verbinding loopt als dat langer duurt dan `seconds`:

        with Watch(conn, 20) as watch:
            rows = conn.execute(...).fetchall()   # sqlite3.OperationalError ("interrupted") als het te lang duurt

    `hit` zegt daarna of de tijd om was. Dit gaat via interrupt() van SQLite, vanuit een eigen draadje. Een
    voortgangsfunctie (set_progress_handler) is hier niet genoeg: die komt alleen tussen de stappen van een
    opdracht aan de beurt, en een zware zoekopdracht zit soms seconden lang in één stap van de zoekindex.
    Buiten het with-blok gebeurt er niets meer: een opdracht die daarna op dezelfde verbinding loopt, wordt nooit
    afgebroken (interrupt() doet niets als er op dat moment geen opdracht loopt)."""

    def __init__(self, conn: sqlite3.Connection, seconds: float):
        self.conn, self.hit = conn, False
        self._on = True
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    def _fire(self) -> None:
        with self._lock:
            if self._on:
                self.hit = True
                self.conn.interrupt()

    def __enter__(self) -> "Watch":
        self._timer.start()
        return self

    def __exit__(self, *exc) -> bool:
        with self._lock:
            self._on = False
        self._timer.cancel()
        return False


CACHE_MB = 16        # geheugen voor pagina's per verbinding in de app zelf; lezen gaat vooral via MMAP_BYTES
CACHE_MB_BULK = 64   # voor het proces dat spots ophaalt en voor importeren: daar wordt veel geschreven
# Zoveel van het databasebestand leest SQLite rechtstreeks uit het geheugen van het besturingssysteem, zonder de
# pagina's eerst naar zijn eigen cache te kopiëren. Tot 10.0b2 de eerste 512 MB; een database met een paar miljoen
# spots is groter, en sorteren op titel of grootte las de rest dan via de (veel kleinere) cache. Nu het hoogste wat
# SQLite toestaat (ruim 2 GB, zo is hij gebouwd); een groter getal vragen verandert niets.
MMAP_BYTES = 0x7FFF0000


class _Held:
    """De verbinding van één draad (zie DB.conn). Eindigt de draad, dan ruimt Python dit object meteen op en gaat de
    verbinding dicht. Zonder dit bleef zo'n verbinding open, met zijn cache, tot de vuilophaler van Python hem vond:
    een sqlite3-verbinding verwijst naar zichzelf en verdwijnt dus niet vanzelf als niemand hem meer gebruikt."""
    __slots__ = ("conn",)

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __del__(self):
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001 - opruimen geeft zelf nooit een fout
            pass


class DB:
    def __init__(self, path: str | Path, cache_mb: int = CACHE_MB):
        self.path = str(path)
        self.cache_mb = cache_mb
        self.local = threading.local()
        self.fts = False
        c = self.conn()
        self._migrate(c)
        # In de database staan ook je instellingen: alleen voor de eigen gebruiker (SQLite geeft de bestanden ernaast
        # daarna vanzelf dezelfde rechten)
        keep_private(self.path, self.path + "-wal", self.path + "-shm")

    def conn(self) -> sqlite3.Connection:
        """De verbinding van deze draad: elke draad heeft zijn eigen, en houdt die tot hij eindigt."""
        held = getattr(self.local, "held", None)
        if held is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            held = self.local.held = _Held(c)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute(f"PRAGMA cache_size=-{int(self.cache_mb) << 10}")
            c.execute(f"PRAGMA mmap_size={MMAP_BYTES}")
            c.execute("PRAGMA temp_store=MEMORY")
        return held.conn

    def close(self) -> None:
        """De verbinding van deze draad sluiten. Een volgende conn() maakt een nieuwe."""
        held = getattr(self.local, "held", None)
        if held is not None:
            self.local.held = None
            held.conn.close()

    # --- schema / migratie ---
    # Een migratie voegt alleen iets toe (kolom, tabel, index), zodat een vorige versie de database
    # nog kan gebruiken als je na bijwerken terugvalt (zie update.py). Ervoor komt een reservekopie.
    def _backup(self, c: sqlite3.Connection, version: int):
        """Reservekopie vóór het ombouwen: data/backup/spots-schema<oud nummer>.db (alleen de laatste)."""
        db_file = Path(self.path)
        folder = db_file.parent / "backup"
        dest = folder / f"spots-schema{version}.db"
        tmp = dest.with_suffix(".tmp")
        try:
            folder.mkdir(exist_ok=True)
            keep_private(folder)
            need = db_file.stat().st_size + 200 * 1024 * 1024
            if shutil.disk_usage(folder).free < need:
                log.warning(tr("Te weinig schijfruimte voor een reservekopie van de database"))
                return
            log.info(tr("Reservekopie van de database maken: {path}", path=dest))
            out = sqlite3.connect(tmp)
            try:
                c.backup(out)
            finally:
                out.close()
            keep_private(tmp)
            os.replace(tmp, dest)
            for old in folder.glob("spots-schema*.db"):
                if old != dest:
                    old.unlink()
        except (OSError, sqlite3.Error) as e:
            log.warning(tr("Reservekopie van de database mislukt: {err}", err=e))
            try:
                tmp.unlink()
            except OSError:
                pass

    def _migrate(self, c: sqlite3.Connection):
        version = c.execute("PRAGMA user_version").fetchone()[0]
        has_spots = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='spots'").fetchone()
        old_rows: list = []
        if has_spots and version < SCHEMA_VERSION:
            log.info(tr("Database bijwerken naar de nieuwe versie (eenmalig, dat kan even duren)..."))
            self._backup(c, version)
        elif version > SCHEMA_VERSION:
            # Van een nieuwere versie (je bent teruggegaan naar een oudere). Migraties voegen alleen
            # iets toe, dus deze versie kan er gewoon mee werken; het nummer blijft staan.
            log.info(tr("Database is van een nieuwere versie van Spotvervanger"))
        c.execute("BEGIN IMMEDIATE")
        try:
            if has_spots and version == 3:
                # Het aantal reacties per spot wordt voortaan bij het tonen geteld (spots.comments blijft
                # ongebruikt staan); zo is het wissen van alle reacties een kwestie van een tel.
                c.execute("DROP TRIGGER IF EXISTS comments_ai")
                c.execute("DROP TRIGGER IF EXISTS comments_ad")
            elif has_spots and version < 2:
                # Versie 1: spots bewaren, tabel opnieuw opbouwen in het nieuwe formaat
                old_rows = c.execute(
                    "SELECT messageid, artnum, title, tag, poster, hcat, subcats, size, stamp FROM spots").fetchall()
                for stmt in ("DROP TRIGGER IF EXISTS spots_ai", "DROP TRIGGER IF EXISTS spots_ad",
                             "DROP TABLE IF EXISTS spots_fts", "DROP TABLE spots"):
                    c.execute(stmt)
            if has_spots and 2 <= version < 5:
                # Versie 5: spots kunnen verborgen zijn. Tellers en series tellen alleen zichtbare spots,
                # dus die triggers worden hieronder (SCHEMA) in hun nieuwe vorm aangemaakt.
                if "hidden" not in {r[1] for r in c.execute("PRAGMA table_info(spots)")}:
                    c.execute("ALTER TABLE spots ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
                for trig in ("spots_count_ai", "spots_count_ad", "spots_show_ai"):
                    c.execute(f"DROP TRIGGER IF EXISTS {trig}")
                c.execute("DROP INDEX IF EXISTS ix_spots_show")  # vervangen door ix_spots_series
            for stmt in _split_sql(SCHEMA):
                c.execute(stmt)
            if "category" not in {r[1] for r in c.execute("PRAGMA table_info(downloads)")}:
                # 9.1: categorie bij de geschiedenis (alleen iets toevoegen, zie boven: geen nieuw schemanummer)
                c.execute("ALTER TABLE downloads ADD COLUMN category TEXT DEFAULT ''")
                c.execute("UPDATE downloads SET category = IFNULL((SELECT s.category FROM spots s "
                          "WHERE s.messageid = downloads.messageid), '')")
            spot_cols = {r[1] for r in c.execute("PRAGMA table_info(spots)")}
            if "key_id" not in spot_cols:
                # 9.3b5: spotteridentiteit per spot. Alleen kolommen erbij (meteen klaar, ook bij miljoenen spots);
                # oudere spots krijgen hun sleutel en status later, bij het aanvullen (zie service.py).
                c.execute("ALTER TABLE spots ADD COLUMN key_id INTEGER")
            if "sig" not in spot_cols:
                c.execute("ALTER TABLE spots ADD COLUMN sig INTEGER NOT NULL DEFAULT 0")
            has_lists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ext_lists'").fetchone()
            for stmt in _split_sql(KEY_SCHEMA):
                c.execute(stmt)
            for col in ("trusted", "listed"):
                if col not in {r[1] for r in c.execute("PRAGMA table_info(spot_keys)")}:  # 10.1b3
                    c.execute(f"ALTER TABLE spot_keys ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            if not has_lists:
                extlists.seed(c)  # de lijsten van Spotnet: die staan standaard aan
            if "folder" not in {r[1] for r in c.execute("PRAGMA table_info(filters)")}:
                # 9.6: filters in mappen (alleen een kolom erbij: 9.5 kan de database nog gewoon gebruiken)
                c.execute("ALTER TABLE filters ADD COLUMN folder INTEGER")
            if "spotter" not in {r[1] for r in c.execute("PRAGMA table_info(own_spots)")}:
                # 9.3b3: met welke sleutel een eigen spot geplaatst is. Na het overzetten van een andere
                # spotteridentiteit kan een spot van de vorige sleutel niet meer worden ingetrokken. Leeg = de
                # sleutel van dit apparaat (alles van vóór 9.3b3).
                c.execute("ALTER TABLE own_spots ADD COLUMN spotter TEXT DEFAULT ''")
            try:
                for stmt in _split_sql(FTS_SCHEMA):
                    c.execute(stmt)
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False  # SQLite zonder FTS5: terugvallen op LIKE
            if old_rows:
                from .spotnet import genre_of
                headers = []
                for r in old_rows:
                    try:
                        subcats = json.loads(r["subcats"] or "{}")
                    except ValueError:
                        subcats = {}
                    headers.append(SpotHeader(messageid=r["messageid"], title=r["title"], tag=r["tag"] or "",
                                              poster=r["poster"] or "", hcat=r["hcat"] or 0, subcats=subcats,
                                              size=r["size"] or 0, stamp=r["stamp"] or 0, artnum=r["artnum"] or 0))
                self._insert(c, headers, genre_of)
            if has_spots and 2 <= version < 4:
                self._recategorize(c)
            if has_spots and version < 5:
                self._migrate_v5(c, fill_posters=version >= 2)
            c.execute(f"PRAGMA user_version = {max(version, SCHEMA_VERSION)}")
            c.commit()
        except Exception:
            c.rollback()
            raise

    def _recategorize(self, c: sqlite3.Connection):
        """Versie 4: tot nu toe werd elk genre vanaf d23 als erotiek gezien, maar d27-d71 zijn gewone
        genres (Aziatisch, Anime, boekgenres). Die spots komen terug in hun eigen categorie."""
        known: dict[tuple, str] = {}
        changes = []
        for sid, hcat, raw, season, is_pack in c.execute(
                "SELECT id, hcat, subcats, season, is_pack FROM spots WHERE category = 'erotiek'"):
            cat = known.get((hcat, raw))
            if cat is None:  # veel spots delen dezelfde codes: één keer uitrekenen
                try:
                    subcats = json.loads(raw or "{}")
                except ValueError:
                    subcats = {}
                cat = known[(hcat, raw)] = categorize(hcat or 0, subcats)
            if cat == "erotiek":
                continue
            if cat == "films" and (season is not None or is_pack):  # titel is een serie (zoals bij invoegen)
                cat = "series"
            changes.append((cat, "serie" if cat == "series" else ("film" if cat == "films" else "overig"), sid))
        if not changes:
            return
        # Series-overzicht bijwerken voor spots die nu een serie zijn: dezelfde stappen als bij invoegen
        show_ai = next(st for st in _split_sql(SCHEMA) if "TRIGGER IF NOT EXISTS spots_show_ai" in st)
        head = "CREATE TRIGGER IF NOT EXISTS spots_show_ai AFTER INSERT ON spots\nWHEN "
        assert show_ai.startswith(head)
        c.execute("CREATE TEMP TRIGGER recat_show AFTER UPDATE OF kind ON main.spots\n"
                  "WHEN old.kind != 'serie' AND " + show_ai[len(head):])
        try:
            c.executemany("UPDATE spots SET category = ?, kind = ? WHERE id = ?", changes)
        finally:
            c.execute("DROP TRIGGER temp.recat_show")
        moved: dict[str, int] = {}
        for cat, _, _ in changes:
            moved[cat] = moved.get(cat, 0) + 1
        c.executemany("INSERT INTO cat_counts(category, n) VALUES (?, ?) "
                      "ON CONFLICT(category) DO UPDATE SET n = n + excluded.n", list(moved.items()))
        c.execute("UPDATE cat_counts SET n = n - ? WHERE category = 'erotiek'", (len(changes),))

    def _migrate_v5(self, c: sqlite3.Connection, fill_posters: bool):
        """Versie 5: afzenders bijhouden en de oude instelling 'Afzenders negeren' (namen met komma's)
        omzetten naar de lijst met geblokkeerde afzenders."""
        if fill_posters:  # bij versie 1 deden de triggers dit al tijdens het opnieuw invoegen
            c.execute("DELETE FROM posters")
            c.execute("INSERT INTO posters(name, first, n) SELECT poster, MIN(id) >> 20, COUNT(*) "
                      "FROM spots INDEXED BY ix_spots_poster GROUP BY poster COLLATE NOCASE")
        row = c.execute("SELECT value FROM settings WHERE key = 'blocked_posters'").fetchone()
        if row:
            try:
                old = json.loads(row[0])
            except ValueError:
                old = row[0]
            names = [p.strip() for p in str(old or "").split(",") if p.strip()]
            c.executemany("INSERT OR IGNORE INTO blocked(name, at) VALUES (?, ?)",
                          [(name, int(time.time())) for name in names])
            if names:
                self._set_hidden(c, HIDE_BLOCKED, True, "poster COLLATE NOCASE IN (SELECT name FROM blocked)")
            c.execute("DELETE FROM settings WHERE key = 'blocked_posters'")

    def rebuild_summaries(self):
        """Tellers, series-overzicht en afzenders opnieuw berekenen (na het opschonen van oude spots)."""
        c = self.conn()
        with c:
            self._rebuild_summaries(c)

    def _rebuild_summaries(self, c: sqlite3.Connection, only: str | None = None):
        """Alles opnieuw berekenen uit de zichtbare spots, of met `only` (een SELECT van namekeys)
        alleen het series-overzicht van die series."""
        cond = "hidden = 0 AND kind = 'serie' AND namekey != '' AND (season IS NOT NULL OR is_pack = 1)"
        if only is None:
            c.execute("DELETE FROM cat_counts")
            c.execute("INSERT INTO cat_counts(category, n) SELECT category, COUNT(*) FROM spots WHERE hidden = 0 "
                      "GROUP BY category")
            c.execute("DELETE FROM posters")
            c.execute("INSERT INTO posters(name, first, n) SELECT poster, MIN(id) >> 20, COUNT(*) "
                      "FROM spots INDEXED BY ix_spots_poster GROUP BY poster COLLATE NOCASE")
            for table in ("shows", "show_seasons", "show_eps"):
                c.execute(f"DELETE FROM {table}")
        else:
            for table in ("shows", "show_seasons", "show_eps"):
                c.execute(f"DELETE FROM {table} WHERE namekey IN ({only})")
            cond += f" AND namekey IN ({only})"
        # Alleen uit de index ix_spots_series (id >> 20 = tijdstempel); de naam komt van de nieuwste spot
        c.execute(f"""INSERT INTO shows(namekey, name, latest, n)
            SELECT namekey, (SELECT x.name FROM spots x WHERE x.id = top), top >> 20, n
            FROM (SELECT namekey, MAX(id) AS top, COUNT(*) AS n FROM spots WHERE {cond} GROUP BY namekey)""")
        c.execute(f"""INSERT INTO show_eps(namekey, season, episode)
            SELECT DISTINCT namekey, season, episode FROM spots
            WHERE {cond} AND is_pack = 0 AND season IS NOT NULL AND episode IS NOT NULL""")
        c.execute(f"""INSERT INTO show_seasons(namekey, season, season_end, is_pack, n, latest, eps)
            SELECT namekey, IFNULL(season, -1), IFNULL(season_end, -1), is_pack, COUNT(*), MAX(id) >> 20,
                   CASE WHEN is_pack = 0 THEN COUNT(DISTINCT episode) ELSE 0 END
            FROM spots WHERE {cond} GROUP BY namekey, season, season_end, is_pack""")

    # --- instellingen ---
    def settings(self) -> dict:
        return parse_settings((row["key"], row["value"]) for row in self.conn().execute("SELECT key, value FROM settings"))

    def save_settings(self, values: dict):
        c = self.conn()
        with c:
            for k, v in values.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                default = DEFAULT_SETTINGS[k]
                if isinstance(default, bool):
                    v = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "on", "ja")
                elif isinstance(default, int) and not isinstance(default, bool):
                    v = int(v or 0)
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, json.dumps(v)))

    # --- sync-state ---
    def get_last(self, grp: str) -> int:
        row = self.conn().execute("SELECT last FROM sync_state WHERE grp=?", (grp,)).fetchone()
        return row["last"] if row else 0

    def set_last(self, grp: str, last: int):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO sync_state(grp, last) VALUES (?, ?)", (grp, last))

    # --- gedeelde status tussen processen ---
    def runtime_get(self, key: str):
        row = self.conn().execute("SELECT value FROM runtime WHERE key=?", (key,)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def runtime_set(self, key: str, value):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    # --- spots ---
    @staticmethod
    def _row(s: SpotHeader, genre_fn) -> tuple:
        r = parse_release(s.title)
        cat = s.category
        if cat == "films" and r.kind == "serie":
            cat = "series"
        kind = "serie" if cat == "series" else ("film" if cat == "films" else "overig")
        stamp = s.stamp or int(time.time())
        return (
            spot_id(stamp, s.messageid), s.messageid, s.artnum, s.title, s.tag, s.poster, s.hcat, cat,
            json.dumps(s.subcats, separators=(",", ":")), genre_fn(s.hcat, s.subcats), s.size, stamp,
            r.name, r.key, r.year, kind, r.season, r.season_end, r.episode, r.episode_end,
            # Nederlands: uit de titel, of (sinds 9.6.4) uit de categorie
            int(r.is_pack), r.resolution, int(r.nlsub or r.dutch or any(dutch_of(s.hcat, s.subcats))),
            # vars(r): de velden zelf. to_dict() maakt eerst een diepe kopie, en dit loopt over elke opgehaalde spot.
            json.dumps(_compact_rel(vars(r)), separators=(",", ":")),
        )

    def _insert(self, c: sqlite3.Connection, spots: list[SpotHeader], genre_fn) -> int:
        rows = [self._row(s, genre_fn) for s in spots]
        if not rows:
            return 0
        keys = self._key_ids(c, [(s.key, s.stamp, s.poster) for s in spots])
        by_key = self._key_flags(c) if keys else {}
        trusted = self._trusted_keys(c) if keys else set()
        flags = []
        for a, b, s in zip(self._hide_flags(c, rows), self._withdrawn_flags(c, spots), spots):
            kid = keys.get(s.key)
            if a & HIDE_NEW and s.sig == SIG_VALID and kid in trusted:
                a &= ~HIDE_NEW  # nieuw, maar jij vertrouwt hem
            bare = HIDE_BARE if kid is not None and s.hcat == 0 and sum(map(len, s.subcats.values())) == 1 else 0
            flags.append(a | b | by_key.get(kid, 0) | bare)
        rows = [r + (flag, keys.get(s.key), s.sig) for r, flag, s in zip(rows, flags, spots)]
        added = max(c.executemany(INSERT_SQL, rows).rowcount, 0)
        nums = [s.artnum for s in spots if s.artnum and s.artnum > 0]
        self._rules_upto(c, max(nums, default=0), min(nums, default=0))
        if added < len(rows):
            # Overgeslagen: al aanwezig (normaal) of, heel zelden, een botsende id -> opnieuw met id+1
            mids = [r[1] for r in rows]
            present = set()
            for i in range(0, len(mids), 500):
                part = mids[i:i + 500]
                present |= {x[0] for x in c.execute(
                    f"SELECT messageid FROM spots WHERE messageid IN ({','.join('?' * len(part))})", part)}
            for r in rows:
                if r[1] in present:
                    continue
                for bump in range(1, 50):
                    if c.execute(INSERT_SQL, (r[0] + bump,) + r[1:]).rowcount:
                        added += 1
                        break
        return added

    def rederive(self, pause: float = 0.0) -> int:
        """Eén keer na het bijwerken naar 9.6.4 (en na het importeren van een database): bij de spots die er al
        waren opnieuw uitrekenen wat de app uit de categorie-codes afleidt en bewaart. Dat is het vinkje voor
        Nederlands (nlsub: nu ook volgens de categorie) en het genre van spellen en applicaties (waarop de lijst
        sorteert). Sinds 10.1b3 ook: spots met maar één kenmerk verbergen (BARE). In korte stappen, zodat het op de
        achtergrond kan terwijl de app gewoon werkt; alleen spots waar iets verandert worden aangeraakt. Geeft het
        aantal gewijzigde spots."""
        done = self.runtime_get(DERIVED_KEY)
        if done == DERIVED_VERSION:
            return 0
        c = self.conn()

        @functools.lru_cache(maxsize=50_000)  # veel spots delen dezelfde codes
        def codes(raw):
            try:
                return clean_subcats(json.loads(raw or "{}"))
            except (TypeError, ValueError):
                return {}

        c.create_function("spot_dutch", 1, lambda raw: int(any(dutch_of(0, codes(raw)))), deterministic=True)
        c.create_function("spot_genre", 2, lambda hcat, raw: genre_of(hcat, codes(raw)), deterministic=True)
        changed = 0
        lo = c.execute("SELECT MIN(id) FROM spots").fetchone()[0]
        while lo is not None:
            hi = lo + (DERIVED_SPAN << ID_BITS)
            with c:
                if done != 1:  # van voor 9.6.4, of net geïmporteerd
                    changed += c.execute("UPDATE spots SET nlsub = 1 WHERE id >= ? AND id < ? AND nlsub = 0 AND hcat = 0 "
                                         "AND spot_dutch(subcats)", (lo, hi)).rowcount
                    changed += c.execute("UPDATE spots SET genre = spot_genre(hcat, subcats) WHERE id >= ? AND id < ? "
                                         "AND hcat IN (2, 3) AND genre IS NOT spot_genre(hcat, subcats)", (lo, hi)).rowcount
                changed += self._set_hidden(c, HIDE_BARE, True, f"id >= ? AND id < ? AND {BARE}", (lo, hi))
            lo = c.execute("SELECT MIN(id) FROM spots WHERE id >= ?", (hi,)).fetchone()[0]
            if pause:
                time.sleep(pause)
        self.runtime_set(DERIVED_KEY, DERIVED_VERSION)
        if changed:
            log.info(tr("Categorieën van eerder opgehaalde spots bijgewerkt: {n}", n=changed))
        return changed

    def add_spots(self, spots: list[SpotHeader], genre_fn) -> int:
        c = self.conn()
        with c:
            return self._insert(c, spots, genre_fn)

    # --- spotteridentiteit (sinds 9.3b5) ---
    @staticmethod
    def _key_ids(c: sqlite3.Connection, items: list[tuple[bytes, int, str]]) -> dict[bytes, int]:
        """{sleutel: spot_keys.id} voor (sleutel, tijdstempel, afzender) van een partij spots. Nieuwe sleutels
        komen erbij; van bekende worden de oudste en nieuwste spot en de afzender bijgewerkt."""
        found: dict[bytes, list] = {}  # sleutel -> [vingerafdruk, eerste, laatste, naam]
        for key, stamp, poster in items:
            if not key:
                continue
            e = found.get(key)
            if e is None:
                found[key] = [key_fingerprint(key), stamp, stamp, poster or ""]
            else:
                e[1] = min(e[1], stamp)
                if stamp > e[2]:
                    e[2], e[3] = stamp, poster or ""
        if not found:
            return {}
        c.executemany(
            "INSERT INTO spot_keys(fingerprint, spotter, modulus, first, last, name, listed) "
            f"VALUES (?1, ?2, ?3, ?4, ?5, ?6, {extlists.ON_BLACKLIST.format('?1')}) "
            "ON CONFLICT(fingerprint) DO UPDATE SET first = MIN(first, excluded.first), "
            "name = CASE WHEN excluded.last >= last THEN excluded.name ELSE name END, last = MAX(last, excluded.last)",
            [(fp, spotter_id(key), base64.b64encode(key).decode("ascii"), first, last, name)
             for key, (fp, first, last, name) in found.items()])
        by_fp = {e[0]: key for key, e in found.items()}
        fps = list(by_fp)
        out: dict[bytes, int] = {}
        for i in range(0, len(fps), 500):
            part = fps[i:i + 500]
            for kid, fp in c.execute(f"SELECT id, fingerprint FROM spot_keys WHERE fingerprint IN "
                                     f"({','.join('?' * len(part))})", part):
                out[by_fp[fp]] = kid
        return out

    @staticmethod
    def _key_flags(c: sqlite3.Connection) -> dict[int, int]:
        """{spot_keys.id: verberg-redenen}: door jou geblokkeerd (HIDE_KEY), op een externe blacklist (HIDE_LIST)."""
        return {r[0]: (HIDE_KEY if r[1] else 0) | (HIDE_LIST if r[2] else 0) for r in c.execute(
            "SELECT id, blocked, listed FROM spot_keys WHERE blocked != 0 OR listed != 0")}

    @staticmethod
    def _trusted_keys(c: sqlite3.Connection) -> set[int]:
        return {r[0] for r in c.execute("SELECT id FROM spot_keys WHERE trusted != 0")}

    def _rules_upto(self, c: sqlite3.Connection, artnum: int, low: int = 0) -> None:
        """Onthoudt welke artikelnummers deze versie zelf heeft opgeslagen: het hoogste, en met low (sinds 10.1.1) ook
        het laagste (zie catch_up)."""
        row = c.execute("SELECT CAST(value AS INTEGER) FROM runtime WHERE key = ?", (RULES_KEY,)).fetchone()
        if artnum > (row[0] if row else 0):
            c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES (?, ?)", (RULES_KEY, json.dumps(artnum)))
        if low > 0:
            # Alleen verlagen. Staat er nog niets, dan zet catch_up het bij de volgende start: die ziet wat er al was.
            c.execute("UPDATE runtime SET value = ? WHERE key = ? AND CAST(value AS INTEGER) > ?",
                      (json.dumps(low), RULES_LOW, low))

    def catch_up(self, pause: float = 0.0) -> int:
        """Ben je tussendoor teruggegaan naar een versie van voor 10.1b3, dan heeft die spots opgeslagen zonder te
        letten op de externe lijsten en op spots met maar één kenmerk. Dat hier alsnog, bij het starten. Snel: alleen
        de spots buiten wat deze versie zelf opsloeg of al nakeek. Dat zijn nieuwe spots (een hoger artikelnummer) en,
        sinds 10.1.1, ook oudere geschiedenis (een lager nummer): een oudere versie haalt die verder op waar deze
        gebleven was. 10.1 hield alleen het hoogste nummer bij; de eerste start daarna kijkt daarom één keer alles na
        (alleen lezen, tenzij er iets verandert). In korte stappen, zodat ophalen en de lijst gewoon doorgaan. Geeft
        het aantal spots dat erdoor verborgen werd."""
        c = self.conn()
        upto, low = self.runtime_get(RULES_KEY), self.runtime_get(RULES_LOW)
        # Van welke tot welke spot (id, dus tijdstip) lopen die? Alleen uit de index: ook bij miljoenen spots meteen klaar
        span = "SELECT MIN(id), MAX(id) FROM spots"
        spans = []
        if isinstance(upto, int) and not isinstance(low, int):
            spans.append(c.execute(span).fetchone())  # voor het eerst na 10.1: wat er onder ligt is niet aan te wijzen
        else:
            if isinstance(upto, int):
                spans.append(c.execute(span + " INDEXED BY ix_spots_art WHERE artnum > ?", (upto,)).fetchone())
            if isinstance(low, int):
                spans.append(c.execute(span + " INDEXED BY ix_spots_art WHERE artnum > 0 AND artnum < ?", (low,)).fetchone())
        spans = [(lo, top) for lo, top in spans if lo is not None]
        n = 0
        if spans:
            with c:
                extlists.mark(c)  # ook spotters die nieuw waren
        for lo, top in spans:
            while lo is not None and lo <= top:
                hi = lo + (DERIVED_SPAN << ID_BITS)
                with c:
                    n += self._set_hidden(c, HIDE_BARE, True, f"id >= ? AND id < ? AND {BARE}", (lo, hi))
                    n += self._set_hidden(c, HIDE_LIST, True, f"id >= ? AND id < ? AND {LISTED}", (lo, hi))
                lo = c.execute("SELECT MIN(id) FROM spots WHERE id >= ?", (hi,)).fetchone()[0]
                if pause:
                    time.sleep(pause)
        if spans or not isinstance(low, int):
            # Pas als alles is nagekeken (stopt de app halverwege, dan de volgende keer opnieuw). Ook bij een nieuwe
            # database en bij een database van voor 10.1b3: die kijken rederive en de lijsten zelf helemaal na (beide
            # maken hun werk af, ook na een herstart). Nog geen spots: dan een grens waar elk nummer onder ligt; het
            # opslaan verlaagt hem.
            with c:
                bottom = c.execute("SELECT MIN(artnum) FROM spots INDEXED BY ix_spots_art WHERE artnum > 0").fetchone()[0]
                self._rules_upto(c, c.execute("SELECT MAX(artnum) FROM spots").fetchone()[0] or 0)
                c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES (?, ?)",
                          (RULES_LOW, json.dumps(bottom or 1 << 62)))
        if n:
            log.info(tr("Spots van een oudere versie van Spotvervanger nagekeken: {n} verborgen", n=n))
        return n

    def set_identity(self, found: dict[str, tuple[bytes, int, int, str]]) -> int:
        """Aanvullen (zie SpotService._backfill): {message-id: (sleutel, status, tijdstempel, afzender)} bij spots
        die nog niet nagekeken waren. Spots van een geblokkeerde spotter worden meteen verborgen. Geeft het aantal
        bijgewerkte spots."""
        if not found:
            return 0
        c = self.conn()
        with c:
            keys = self._key_ids(c, [(k, stamp, poster) for k, _, stamp, poster in found.values()])
            n = c.executemany("UPDATE spots SET key_id = ?, sig = ? WHERE messageid = ? AND sig = 0",
                              [(keys.get(k), sig, mid) for mid, (k, sig, _, _) in found.items()]).rowcount
            by_key = self._key_flags(c) if keys else {}
            for bit in (HIDE_KEY, HIDE_LIST):
                self._hide_mids(c, bit, [mid for mid, (k, _, _, _) in found.items() if by_key.get(keys.get(k), 0) & bit])
            own = [mid for mid, (k, _, _, _) in found.items() if k]
            for i in range(0, len(own), 500):
                part = own[i:i + 500]
                self._hide_mids(c, HIDE_BARE, [r[0] for r in c.execute(
                    f"SELECT messageid FROM spots WHERE messageid IN ({','.join('?' * len(part))}) AND {BARE}", part)])
            return max(n, 0)

    def _hide_mids(self, c: sqlite3.Connection, bit: int, mids: list[str]) -> None:
        if mids:
            c.execute("CREATE TEMP TABLE IF NOT EXISTS id_mids(m TEXT PRIMARY KEY) WITHOUT ROWID")
            c.execute("DELETE FROM temp.id_mids")
            c.executemany("INSERT OR IGNORE INTO temp.id_mids VALUES (?)", [(m,) for m in mids])
            self._set_hidden(c, bit, True, "messageid IN (SELECT m FROM temp.id_mids)")

    def identity_todo(self, messageids: list[str]) -> set[str]:
        """Welke van deze spots zijn er en nog niet nagekeken (sig = 0)?"""
        out: set[str] = set()
        for i in range(0, len(messageids), 500):
            part = messageids[i:i + 500]
            out |= {r[0] for r in self.conn().execute(
                f"SELECT messageid FROM spots WHERE messageid IN ({','.join('?' * len(part))}) AND sig = 0", part)}
        return out

    def identity_backlog(self) -> tuple[int, int]:
        """(aantal, oudste tijdstempel) van de spots die nog niet nagekeken zijn. Leest de hele tabel: alleen aan
        het begin van het aanvullen."""
        row = self.conn().execute("SELECT COUNT(*), MIN(stamp) FROM spots WHERE sig = 0").fetchone()
        return int(row[0] or 0), int(row[1] or 0)

    def identity_todo_after(self, artnum: int) -> bool:
        """Zijn er spots met een hoger artikelnummer die nog niet nagekeken zijn (bijv. opgehaald door een oudere
        versie na terugvallen)? Snel: alleen de spots van na dat nummer."""
        return self.conn().execute("SELECT 1 FROM spots INDEXED BY ix_spots_art WHERE artnum > ? AND sig = 0 LIMIT 1",
                                   (int(artnum),)).fetchone() is not None

    def identity_any_todo(self) -> bool:
        return self.conn().execute("SELECT 1 FROM spots WHERE sig = 0 LIMIT 1").fetchone() is not None

    def identity_finish(self, step: int = 1 << 40) -> int:
        """Aan het eind van het aanvullen: wat niet (meer) op de server stond, is niet na te kijken (status 3).
        In stukken op id, zodat de database nooit lang bezet is."""
        lo, hi = self.id_range()
        n, at = 0, lo - 1
        while at < hi:
            with self.conn() as c:
                n += c.execute("UPDATE spots SET sig = 3 WHERE id > ? AND id <= ? AND sig = 0", (at, at + step)).rowcount
            at += step
        return n

    def spot_identity(self, spot: dict) -> dict:
        """Spotter-ID, vingerafdruk en status van een spot voor de interface."""
        out = {"sig": int(spot.get("sig") or 0)}
        if spot.get("key_id") is not None:
            row = self.conn().execute("SELECT fingerprint, spotter, n, blocked, trusted FROM spot_keys WHERE id = ?",
                                      (spot["key_id"],)).fetchone()
            if row:
                out.update(fingerprint=row["fingerprint"], spotter=row["spotter"], spotter_spots=row["n"],
                           spotter_blocked=bool(row["blocked"]), spotter_trusted=bool(row["trusted"]))
        return out

    def block_key(self, fingerprint: str, name: str = "") -> int:
        """Blokkeert een spotter op zijn sleutel: al zijn spots verdwijnen, ook onder een andere afzendernaam.
        Geeft het aantal verborgen spots (-1 als de sleutel onbekend is)."""
        c = self.conn()
        with c:
            row = c.execute("SELECT id FROM spot_keys WHERE fingerprint = ?", (fingerprint,)).fetchone()
            if not row:
                return -1
            c.execute("UPDATE spot_keys SET blocked = ?, name = CASE WHEN ? != '' THEN ? ELSE name END "
                      "WHERE id = ? AND blocked = 0", (int(time.time()), name, name, row[0]))
            if c.execute("UPDATE spot_keys SET trusted = 0 WHERE id = ? AND trusted != 0", (row[0],)).rowcount:
                self._relist(c, row[0])  # hij stond op je eigen whitelist: een externe blacklist geldt nu weer
            return self._set_hidden(c, HIDE_KEY, True, "key_id = ?", (row[0],))

    def unblock_key(self, fingerprint: str) -> int:
        """Haalt een spotter van de blokkeerlijst. Geeft het aantal spots dat weer zichtbaar is."""
        c = self.conn()
        with c:
            row = c.execute("SELECT id FROM spot_keys WHERE fingerprint = ?", (fingerprint,)).fetchone()
            if not row:
                return 0
            c.execute("UPDATE spot_keys SET blocked = 0 WHERE id = ?", (row[0],))
            return self._set_hidden(c, HIDE_KEY, False, "key_id = ?", (row[0],))

    # --- externe black- en whitelists (sinds 10.1b3, zie extlists.py) ---
    def change_lists(self, change) -> None:
        """Voert change(verbinding) uit: een wijziging van de lijsten. In dezelfde transactie komt bij elke spotter te
        staan of er nu een blacklist voor hem geldt, en dat de spots nog moeten volgen (apply_lists)."""
        c = self.conn()
        with c:
            change(c)
            n, first = extlists.mark(c)
            if n:
                row = c.execute("SELECT value FROM runtime WHERE key = ?", (LISTS_TODO,)).fetchone()
                had = json.loads(row[0]) if row else {"from": None, "nr": 0}
                # nr: zo ziet apply_lists dat er onder het werk nog iets bij kwam, ook als "from" gelijk blijft
                todo = {"from": min((x for x in (first, had["from"]) if x is not None), default=None), "nr": had.get("nr", 0) + 1}
                c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES (?, ?)", (LISTS_TODO, json.dumps(todo)))

    def apply_lists(self, pause: float = 0.0) -> int:
        """De spots laten volgen na change_lists: van wie niet meer op een blacklist staat, komen ze meteen terug
        (die staan in een index); die van wie er net op staat verdwijnen in korte stappen, vanaf zijn eerste spot.
        Geeft het aantal spots dat veranderde."""
        todo = self.runtime_get(LISTS_TODO)
        if not isinstance(todo, dict):
            return 0
        c = self.conn()
        with c:
            n = self._set_hidden(c, HIDE_LIST, False, f"NOT {LISTED}")
        first = todo.get("from")
        lo = (first << ID_BITS) if isinstance(first, int) else None
        while lo is not None:
            lo = c.execute("SELECT MIN(id) FROM spots WHERE id >= ?", (lo,)).fetchone()[0]
            if lo is None:
                break
            hi = lo + (DERIVED_SPAN << ID_BITS)
            with c:
                n += self._set_hidden(c, HIDE_LIST, True, f"id >= ? AND id < ? AND {LISTED}", (lo, hi))
            lo = hi
            if pause:
                time.sleep(pause)
        with c:  # intussen nog iets gewijzigd: dan blijft staan wat er nog moet
            c.execute("DELETE FROM runtime WHERE key = ? AND value = ?", (LISTS_TODO, json.dumps(todo)))
        return n

    def hidden_by_key(self) -> dict[int, int]:
        """{spot_keys.id: aantal spots} dat door een externe blacklist verborgen is (zonder de ingetrokken spots)."""
        return {r[0]: r[1] for r in self.conn().execute(
            f"SELECT key_id, COUNT(*) FROM spots WHERE hidden != 0 AND hidden & {HIDE_LIST | HIDE_WITHDRAWN} = {HIDE_LIST} "
            "GROUP BY key_id")}

    # --- je eigen whitelist (sinds 10.1b3): spotters die je vertrouwt. Gaat voor een externe blacklist, en hun spots
    # vallen niet onder 'nieuwe afzenders verbergen'. Net als blokkeren op de sleutel, want een naam kan iedereen nemen.
    def _relist(self, c: sqlite3.Connection, kid: int) -> int:
        """Opnieuw bepalen of de externe blacklists voor deze spotter gelden. Geeft hoeveel spots erdoor veranderen."""
        extlists.mark(c, "id = ?", (kid,))
        on = bool(c.execute("SELECT listed FROM spot_keys WHERE id = ?", (kid,)).fetchone()[0])
        return self._set_hidden(c, HIDE_LIST, on, "key_id = ?", (kid,))

    def trust_key(self, fingerprint: str, on: bool = True) -> int:
        """Zet een spotter op je eigen whitelist, of haalt hem eraf. Had je hem geblokkeerd, dan is dat voorbij. Geeft
        het aantal spots dat erdoor zichtbaar werd of juist verdween (-1 als de sleutel onbekend is)."""
        c = self.conn()
        with c:
            row = c.execute("SELECT id FROM spot_keys WHERE fingerprint = ?", (fingerprint,)).fetchone()
            if not row:
                return -1
            c.execute("UPDATE spot_keys SET trusted = ? WHERE id = ?", (int(time.time()) if on else 0, row[0]))
            n = self._relist(c, row[0])
            if on:
                c.execute("UPDATE spot_keys SET blocked = 0 WHERE id = ?", (row[0],))
                n += self._set_hidden(c, HIDE_KEY, False, "key_id = ?", (row[0],))
                n += self._set_hidden(c, HIDE_NEW, False, f"key_id = ? AND sig = {SIG_VALID}", (row[0],))
        if not on and self.settings().get("hide_new_posters"):
            n += self.refresh_new_posters(True)
        return n

    def trusted_keys(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT fingerprint, spotter, name, n AS spots, trusted AS at FROM spot_keys WHERE trusted != 0 "
            "ORDER BY name COLLATE NOCASE, spotter")]

    def blocked_keys(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT fingerprint, spotter, name, n AS spots, blocked AS at FROM spot_keys WHERE blocked != 0 "
            "ORDER BY spotter")]

    # --- verbergen: geblokkeerde en nieuwe afzenders ---
    def _hide_flags(self, c: sqlite3.Connection, rows: list[tuple]) -> list[int]:
        """Verberg-reden per nieuwe spot (rij uit _row): afzender geblokkeerd en/of nieuw."""
        names: dict[str, list[int]] = {}  # afzender -> [aantal in deze partij, eerste tijdstempel]
        for r in rows:
            e = names.setdefault(fold(r[5]), [0, r[0] >> ID_BITS])
            e[0] += 1
            e[1] = min(e[1], r[0] >> ID_BITS)
        flags = dict.fromkeys(names, 0)
        for (name,) in c.execute("SELECT name FROM blocked"):
            if fold(name) in flags:
                flags[fold(name)] |= HIDE_BLOCKED
        if self.settings().get("hide_new_posters"):
            known: dict[str, tuple[int, int]] = {}
            keys = list(names)
            for i in range(0, len(keys), 500):
                part = keys[i:i + 500]
                for name, first, n in c.execute(
                        f"SELECT name, first, n FROM posters WHERE name IN ({','.join('?' * len(part))})", part):
                    known[fold(name)] = (first, n)
            cutoff = self._new_cutoff(c)
            for k, (count, first) in names.items():
                first0, n0 = known.get(k, (first, 0))
                if n0 + count < NEW_POSTER_SPOTS or min(first0, first) > cutoff:
                    flags[k] |= HIDE_NEW
        return [flags[fold(r[5])] for r in rows]

    def _new_cutoff(self, c: sqlite3.Connection) -> int:
        """Wie na dit tijdstip zijn eerste spot plaatste, geldt als nieuwe afzender. Staat er minder dan
        twee maanden geschiedenis in de database, dan schuift dat op (en telt anders alleen het aantal)."""
        now = int(time.time())
        oldest = c.execute("SELECT MIN(id) FROM spots").fetchone()[0]
        start = (oldest >> ID_BITS) if oldest else now
        return max(now - NEW_POSTER_DAYS * 86400, start + NEW_POSTER_DAYS * 86400)

    def _withdrawn_flags(self, c: sqlite3.Connection, spots: list[SpotHeader]) -> list[int]:
        """HIDE_WITHDRAWN voor nieuwe spots die al geldig zijn ingetrokken (bij de geschiedenis komt het
        intrekbericht eerder binnen dan de oudere spot zelf)."""
        if not spots or not c.execute("SELECT 1 FROM withdrawn LIMIT 1").fetchone():
            return [0] * len(spots)
        found: dict[str, list[Withdrawal]] = {}
        mids = [s.messageid for s in spots]
        for i in range(0, len(mids), 500):
            part = mids[i:i + 500]
            for mid, spotter, stamp in c.execute(
                    f"SELECT messageid, spotter, stamp FROM withdrawn WHERE messageid IN ({','.join('?' * len(part))})",
                    part):
                found.setdefault(mid, []).append(Withdrawal(target=mid, messageid="", stamp=stamp, spotter=spotter))
        now = int(time.time())
        return [HIDE_WITHDRAWN if any(withdrawal_applies(w, s.owner, s.stamp or now) for w in found.get(s.messageid, ()))
                else 0 for s in spots]

    def add_withdrawals(self, ws: list[Withdrawal]) -> None:
        """Bewaart geldige intrekkingen (ook als de spot er nog niet is)."""
        rows = [(w.target, w.spotter, w.stamp) for w in ws if w.target and w.spotter]
        if rows:
            with self.conn() as c:
                c.executemany("INSERT OR IGNORE INTO withdrawn(messageid, spotter, stamp) VALUES (?, ?, ?)", rows)

    def spots_by_messageid(self, mids: list[str]) -> dict[str, dict]:
        """{message-id: {id, artnum, stamp, hidden, sig, spotter}} van de spots die er zijn. spotter is het
        spotter-ID van de eigen sleutel ("" zonder), maar alleen zinvol als sig niet 0 is (nagekeken)."""
        out: dict[str, dict] = {}
        mids = list(dict.fromkeys(mids))
        for i in range(0, len(mids), 500):
            part = mids[i:i + 500]
            for r in self.conn().execute(f"SELECT s.id, s.messageid, s.artnum, s.stamp, s.hidden, s.sig, "
                                         f"IFNULL(k.spotter, '') AS spotter FROM spots s "
                                         f"LEFT JOIN spot_keys k ON k.id = s.key_id "
                                         f"WHERE s.messageid IN ({','.join('?' * len(part))})", part):
                out[r["messageid"]] = dict(r)
        return out

    def hide_withdrawn(self, mids: list[str]) -> int:
        """Verbergt deze spots als ingetrokken. Geeft het aantal dat nu (ook) daarom verborgen is."""
        if not mids:
            return 0
        c = self.conn()
        with c:
            c.execute("CREATE TEMP TABLE IF NOT EXISTS withdraw_mids(m TEXT PRIMARY KEY) WITHOUT ROWID")
            c.execute("DELETE FROM temp.withdraw_mids")
            c.executemany("INSERT OR IGNORE INTO temp.withdraw_mids VALUES (?)", [(m,) for m in mids])
            return self._set_hidden(c, HIDE_WITHDRAWN, True, "messageid IN (SELECT m FROM temp.withdraw_mids)")

    def withdraw_candidates(self, after_id: int, limit: int) -> list[dict]:
        """Spots (op volgorde van id, na after_id) waarvan de titel begint met dispose, delete of remove:
        mogelijk intrekberichten die een oudere versie als spot opsloeg (zie SpotService._sweep_withdrawals)."""
        return [dict(r) for r in self.conn().execute(
            "SELECT id, messageid, artnum, title FROM spots WHERE id > ? AND (title LIKE 'dispose %' "
            "OR title LIKE 'delete %' OR title LIKE 'remove %') ORDER BY id LIMIT ?", (int(after_id), int(limit)))]

    def id_range(self) -> tuple[int, int]:
        row = self.conn().execute("SELECT MIN(id), MAX(id) FROM spots").fetchone()
        return (row[0] or 0, row[1] or 0)

    def delete_spots(self, ids: list[int]) -> int:
        """Haalt rijen weg die geen spot zijn (intrekberichten). Tellers en zoekindex volgen via triggers;
        het series-overzicht wordt bijgewerkt voor de series waar ze (ten onrechte) bij hoorden."""
        if not ids:
            return 0
        c = self.conn()
        with c:
            c.execute("CREATE TEMP TABLE IF NOT EXISTS dirty_shows(namekey TEXT PRIMARY KEY) WITHOUT ROWID")
            c.execute("DELETE FROM temp.dirty_shows")
            n = 0
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                q = ",".join("?" * len(part))
                c.execute(f"INSERT OR IGNORE INTO temp.dirty_shows SELECT namekey FROM spots WHERE id IN ({q}) "
                          f"AND kind = 'serie' AND namekey != ''", part)
                n += c.execute(f"DELETE FROM spots WHERE id IN ({q})", part).rowcount
            if c.execute("SELECT 1 FROM temp.dirty_shows LIMIT 1").fetchone():
                self._rebuild_summaries(c, only="SELECT namekey FROM temp.dirty_shows")
            return n

    def rebuild_posters(self) -> None:
        """Aantal spots per afzender opnieuw tellen (na het weghalen van rijen die geen spot waren)."""
        with self.conn() as c:
            c.execute("DELETE FROM posters")
            c.execute("INSERT INTO posters(name, first, n) SELECT poster, MIN(id) >> 20, COUNT(*) "
                      "FROM spots INDEXED BY ix_spots_poster GROUP BY poster COLLATE NOCASE")

    def _set_hidden(self, c: sqlite3.Connection, bit: int, on: bool, where: str, args: tuple = ()) -> int:
        """Zet (on=True) of wist verberg-reden `bit` bij de spots die aan `where` voldoen. De tellers volgen
        via een trigger; het series-overzicht wordt hier bijgewerkt voor de series die erdoor veranderen."""
        c.execute("CREATE TEMP TABLE IF NOT EXISTS dirty_shows(namekey TEXT PRIMARY KEY) WITHOUT ROWID")
        c.execute("DELETE FROM temp.dirty_shows")
        # In een trigger mag de tabel geen voorvoegsel (temp.) hebben; dirty_shows bestaat alleen als TEMP-tabel
        c.execute("CREATE TEMP TRIGGER IF NOT EXISTS hidden_dirty AFTER UPDATE OF hidden ON main.spots "
                  "WHEN new.kind = 'serie' AND new.namekey != '' AND (old.hidden = 0) != (new.hidden = 0) BEGIN "
                  "INSERT OR IGNORE INTO dirty_shows VALUES (new.namekey); END")
        try:
            if on:
                sql = f"UPDATE spots SET hidden = hidden | {bit} WHERE hidden & {bit} = 0 AND ({where})"
            else:
                sql = f"UPDATE spots SET hidden = hidden & ~{bit} WHERE hidden != 0 AND hidden & {bit} != 0 AND ({where})"
            n = c.execute(sql, args).rowcount
        finally:
            c.execute("DROP TRIGGER IF EXISTS temp.hidden_dirty")
        if n and c.execute("SELECT 1 FROM temp.dirty_shows LIMIT 1").fetchone():
            self._rebuild_summaries(c, only="SELECT namekey FROM temp.dirty_shows")
        return n

    def block_poster(self, name: str) -> int:
        """Blokkeert een afzender (hoofdletters maken niet uit). Geeft het aantal verborgen spots."""
        name = (name or "").strip()
        if not name:
            return 0
        c = self.conn()
        with c:
            c.execute("INSERT OR IGNORE INTO blocked(name, at) VALUES (?, ?)", (name, int(time.time())))
            return self._set_hidden(c, HIDE_BLOCKED, True, "poster = ? COLLATE NOCASE", (name,))

    def unblock_poster(self, name: str) -> int:
        """Haalt een afzender van de blokkeerlijst. Geeft het aantal spots dat weer zichtbaar is."""
        name = (name or "").strip()
        c = self.conn()
        with c:
            c.execute("DELETE FROM blocked WHERE name = ?", (name,))
            return self._set_hidden(c, HIDE_BLOCKED, False, "poster = ? COLLATE NOCASE", (name,))

    def blocked_list(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT b.name, b.at, IFNULL(p.n, 0) AS spots FROM blocked b LEFT JOIN posters p ON p.name = b.name "
            "ORDER BY b.name")]

    def hidden_counts(self) -> dict:
        """Aantal verborgen spots: door blokkeren (op naam of op sleutel) of als nieuwe afzender (total, blocked,
        new, keys), en apart de ingetrokken spots (withdrawn), die je in Spotnet ook niet ziet. Sinds 10.1b3 ook apart:
        door een externe blacklist (lists) en films en series met maar één kenmerk (bare). Wat ingetrokken is, telt
        daar niet nog eens in mee."""
        row = self.conn().execute(
            f"SELECT TOTAL(hidden & {HIDE_BLOCKED | HIDE_NEW | HIDE_KEY} != 0), "
            f"TOTAL(hidden & {HIDE_BLOCKED | HIDE_KEY} != 0), TOTAL(hidden & {HIDE_NEW} != 0), "
            f"TOTAL(hidden & {HIDE_WITHDRAWN} != 0), TOTAL(hidden & {HIDE_KEY} != 0), "
            f"TOTAL(hidden & {HIDE_LIST | HIDE_WITHDRAWN} = {HIDE_LIST}), "
            f"TOTAL(hidden & {HIDE_BARE | HIDE_WITHDRAWN} = {HIDE_BARE}) "
            f"FROM spots WHERE hidden != 0").fetchone()
        return {"total": int(row[0]), "blocked": int(row[1]), "new": int(row[2]), "withdrawn": int(row[3]),
                "keys": int(row[4]), "lists": int(row[5]), "bare": int(row[6])}

    def refresh_new_posters(self, on: bool | None = None) -> int:
        """Spots van nieuwe afzenders verbergen, en weer tonen zodra een afzender niet meer nieuw is of
        de optie uit staat. Na elke keer ophalen en bij het aan- of uitzetten van de optie."""
        if on is None:
            on = bool(self.settings().get("hide_new_posters"))
        c = self.conn()
        with c:
            if not on:
                return self._set_hidden(c, HIDE_NEW, False, "1")
            c.execute("CREATE TEMP TABLE IF NOT EXISTS new_posters(name TEXT COLLATE NOCASE PRIMARY KEY) WITHOUT ROWID")
            c.execute("DELETE FROM temp.new_posters")
            c.execute("INSERT INTO temp.new_posters SELECT name FROM posters WHERE n < ? OR first > ?",
                      (NEW_POSTER_SPOTS, self._new_cutoff(c)))
            # Wie je vertrouwt (en alleen met een kloppende handtekening), valt er niet onder
            mine = f"(sig = {SIG_VALID} AND IFNULL(key_id, 0) IN (SELECT id FROM spot_keys WHERE trusted != 0))"
            n = self._set_hidden(c, HIDE_NEW, False,
                                 f"poster COLLATE NOCASE NOT IN (SELECT name FROM temp.new_posters) OR {mine}")
            return n + self._set_hidden(c, HIDE_NEW, True, "poster COLLATE NOCASE IN (SELECT name FROM temp.new_posters) "
                                                           f"AND NOT {mine}")

    def oldest(self) -> tuple[int, int]:
        """(laagste artikelnummer, oudste tijdstempel) in de database."""
        row = self.conn().execute("SELECT MIN(artnum), MIN(stamp) FROM spots WHERE artnum > 0").fetchone()
        return (row[0] or 0, row[1] or 0)

    def count(self) -> int:
        return sum(self.category_counts().values())

    def category_counts(self) -> dict:
        out = {c: 0 for c in CATEGORIES}
        for row in self.conn().execute("SELECT category, n FROM cat_counts"):
            out[row["category"]] = row["n"]
        return out

    def fts_match(self, q: str, prefix: bool = True) -> str | None:
        """Zet een zoekopdracht om naar een FTS5-expressie: alle woorden moeten voorkomen
        (met prefix=True ook als begin van een langer woord), woorden met een - ervoor niet."""
        if not self.fts:
            return None
        pos, neg = search_terms(q)
        if not pos:
            return None
        quote = lambda t: '"' + t.replace('"', '""') + '"'
        expr = " AND ".join(quote(t) + ("*" if prefix else "") for t in pos)
        if neg:
            expr = f"({expr}) NOT ({' OR '.join(quote(t) + '*' for t in neg)})"
        return expr

    @staticmethod
    def _like_sql(q: str) -> tuple[list[str], list]:
        sql, args = [], []
        for word in q.split():
            neg = word.startswith("-") and len(word) > 1
            w = word[1:] if neg else word
            if neg:
                sql.append("(s.title NOT LIKE ? AND s.poster NOT LIKE ? AND s.tag NOT LIKE ?)")
            else:
                sql.append("(s.title LIKE ? OR s.poster LIKE ? OR s.tag LIKE ?)")
            args += [f"%{w}%"] * 3
        return sql, args

    def get_spot(self, messageid: str) -> dict | None:
        row = self.conn().execute("SELECT * FROM spots WHERE messageid=?", (messageid,)).fetchone()
        return row_to_dict(row) if row else None

    def query_spots(self, category: str | None = None, q: str = "", since: int = 0,
                    min_res: int = 0, nlsub: bool = False, hide_downloaded: bool = False,
                    exclude_categories: list[str] | None = None,
                    limit: int = 1000, new_after: int = 0, desc=None, extra: tuple[list, list] | None = None,
                    sort: str = "new", before: int = 0, offset: int = 0, new_also: tuple = ()) -> list[dict]:
        """Spots voor de lijst, nieuwste eerst. Met `desc` (zie descindex.DescIndexer: het vinkje "Ook zoeken in
        omschrijvingen") komen er spots uit de aparte zoekdatabase bij; die krijgen via_desc = True. Zonder
        `desc` is dit precies het gewone zoeken.
        Sinds 9.3b6: `extra` = voorwaarden van een eigen filter (filters.spec_where); `sort` = volgorde (zie
        SORT_SQL; standaard nieuwste eerst); verder laden met `before` (id van de laatste spot, bij nieuwste eerst)
        of `offset` (bij een andere volgorde).
        Sinds 9.6.2: `new_also` = artikelnummers die bij `new_after` ook als nieuw tellen (zie late_since)."""
        if q.strip():
            check_search(q)  # te veel woorden: SearchError
        where: list[str] = ["s.hidden = 0"]  # geblokkeerde en (desgewenst) nieuwe afzenders niet
        args: list = []
        if extra:
            where += extra[0]
            args += extra[1]
        if sort not in SORT_SQL:
            sort = "new"
        if before and sort == "new":
            where.append("s.id < ?")
            args.append(int(before))
        min_id = (int(since) << ID_BITS) if since else 0
        if new_after:
            new_also = tuple(new_also)[:LATE_ASK]
            floor = self.new_id_floor(new_after, new_also)
            if floor is None:
                return []
            if new_also:
                where.append(f"(s.artnum > ? OR s.artnum IN ({','.join('?' * len(new_also))}))")
                args += [int(new_after), *new_also]
            else:
                where.append("s.artnum > ?")
                args.append(int(new_after))
            min_id = max(min_id, floor)
        if min_id:
            # Ondergrens op id (= datum): de lijst en de zoekindex hoeven niet verder terug te kijken
            where.append("s.id >= ?")
            args.append(min_id)
        if category:
            where.append("s.category = ?")
            args.append(category)
        if exclude_categories:
            where.append(f"s.category NOT IN ({','.join('?' * len(exclude_categories))})")
            args += exclude_categories
        if min_res:
            where.append("s.resolution >= ?")
            args.append(min_res)
        if nlsub:
            where.append("s.nlsub = 1")
        if hide_downloaded:
            where.append("d.messageid IS NULL")
        cols = ("s.*, d.sent_at AS downloaded_at, "
                "(SELECT COUNT(*) FROM comments c WHERE c.spot_id = s.id) AS ncomments")
        filters = (list(where), list(args))  # zonder de zoekwoorden: ook voor de omschrijvingen
        if sort != "new" and desc is not None and q.strip():
            # Andere volgorde met omschrijvingen erbij: beide delen tot en met deze bladzijde ophalen, samen sorteren
            upto = min(offset + limit, 10_000)
            rows = self._query_main(q, cols, where, args, min_id, upto, sort)
            rows = self._with_desc(rows, desc, q, cols, *filters, min_id, upto, sort)
            return rows[offset:offset + limit]
        rows = self._query_main(q, cols, where, args, min_id, limit, sort, offset, before)
        if desc is not None and q.strip():
            rows = self._with_desc(rows, desc, q, cols, *filters, min_id, limit, before=before)
        return rows

    def _query_main(self, q: str, cols: str, where: list[str], args: list, min_id: int, limit: int,
                    sort: str = "new", offset: int = 0, before: int = 0) -> list[dict]:
        """Het gewone zoeken: in titel, afzender en tag (of zonder zoekwoorden: de nieuwste spots). Met zoekwoorden
        hooguit SEARCH_SECONDS lang (dan SearchError); zonder zoekwoorden is er geen grens (een andere volgorde over
        alle spots mag op een trage schijf best even duren)."""
        if not q.strip():
            return self._search(q, cols, where, args, min_id, limit, sort, offset, before, None)
        with Watch(self.conn(), SEARCH_SECONDS) as watch:
            try:
                return self._search(q, cols, where, args, min_id, limit, sort, offset, before, watch)
            except sqlite3.OperationalError:
                if watch.hit:
                    raise SearchError(TOO_SLOW, slow=True) from None
                raise

    def _search(self, q: str, cols: str, where: list[str], args: list, min_id: int, limit: int,
                sort: str, offset: int, before: int, watch: Watch | None) -> list[dict]:
        def late() -> None:  # de tijd liep af tussen twee opdrachten in: dan niet aan de volgende beginnen
            if watch is not None and watch.hit:
                raise SearchError(TOO_SLOW, slow=True)
        order = SORT_SQL.get(sort, SORT_SQL["new"])
        page = f" LIMIT ? OFFSET {int(offset)}" if offset else " LIMIT ?"
        exact = self.fts_match(q, prefix=False) if q.strip() else None
        if exact:
            # Zoekindex van nieuw naar oud doorlopen en stoppen zodra er genoeg zijn. Eerst op hele
            # woorden (dat kan de index het snelst); levert dat te weinig op, dan ook woorddelen. Bij een
            # andere volgorde moeten alle treffers toch gesorteerd worden: dan meteen met woorddelen.
            upper = f" AND f.rowid < {int(before)}" if before else ""
            sql = (f"SELECT {cols} FROM spots_fts f CROSS JOIN spots s ON s.id = f.rowid "
                   f"LEFT JOIN downloads d ON d.messageid = s.messageid "
                   f"WHERE f.spots_fts MATCH ? AND f.rowid >= ?{upper} {''.join(' AND ' + w for w in where)} "
                   f"ORDER BY {'f.rowid DESC' if sort == 'new' else order}{page}")
            try:
                rows = []
                if sort == "new":
                    rows = self.conn().execute(sql, [exact, min_id] + args + [limit]).fetchall()
                if len(rows) < limit:
                    late()
                    rows = self.conn().execute(sql, [self.fts_match(q, prefix=True), min_id] + args + [limit]).fetchall()
                return [row_to_dict(r) for r in rows]
            except sqlite3.OperationalError:
                if watch is not None and watch.hit:
                    raise  # te lang bezig: niet nog eens proberen met het tragere LIKE
                # ongeldige zoekexpressie: val terug op LIKE
            late()
        if q.strip():
            ls, la = self._like_sql(q)
            where = where + ls
            args = args + la
        sql = (f"SELECT {cols} FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid "
               f"{'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY {order}{page}")
        return [row_to_dict(r) for r in self.conn().execute(sql, args + [limit])]

    def _with_desc(self, rows: list[dict], desc, q: str, cols: str, where: list[str], args: list,
                   min_id: int, limit: int, sort: str = "new", before: int = 0) -> list[dict]:
        """Voegt spots toe waarvan de omschrijving (met titel, afzender en tag) alle zoekwoorden bevat. Met
        dezelfde filters, nieuwste eerst; samen hooguit `limit`. Gaat er iets mis (geen zoekdatabase, kapot,
        te traag), dan blijft het gewone resultaat staan en zegt desc.error wat er was."""
        desc.error = ""
        expr = desc.match(q)
        if not expr:
            return rows
        upper = f" AND f.rowid < {int(before)}" if before else ""
        sql = (f"SELECT {cols} FROM {desc.SCHEMA}.desc_fts f CROSS JOIN spots s ON s.id = f.rowid "
               f"LEFT JOIN downloads d ON d.messageid = s.messageid "
               f"WHERE f.desc_fts MATCH ? AND f.rowid >= ?{upper} {''.join(' AND ' + w for w in where)} "
               f"ORDER BY {'f.rowid DESC' if sort == 'new' else SORT_SQL[sort]} LIMIT ?")
        try:
            found = desc.run(sql, [expr, min_id] + args + [limit])
        except sqlite3.Error as e:
            desc.error = "slow" if getattr(e, "too_slow", False) else "failed"
            log.warning("Zoeken in omschrijvingen mislukt: %s", e)
            return rows
        if not found:
            return rows
        have = {r["messageid"] for r in rows}
        skip = desc.negative_prefixes(q)
        extra = []
        for r in found:
            d = row_to_dict(r)
            if d["messageid"] not in have and not desc.excluded(d, skip):
                d["via_desc"] = True
                extra.append(d)
        if not extra:
            return rows
        return sort_rows(rows + extra, sort)[:limit]

    # --- nieuw sinds de vorige keer ---
    # 'Nieuw' gaat op volgorde van binnenkomst (artikelnummer), niet op de datum in de spot:
    # een spot die later binnenkomt dan zijn datum doet vermoeden, is toch nieuw.
    def newest_artnum(self) -> int:
        return self.conn().execute("SELECT MAX(artnum) FROM spots").fetchone()[0] or 0

    def artnum_at(self, stamp: int) -> int:
        """Artikelnummer van (ongeveer) de eerste spot vanaf dit tijdstip."""
        row = self.conn().execute("SELECT artnum FROM spots WHERE id >= ? AND artnum > 0 ORDER BY id LIMIT 1",
                                  (int(stamp) << ID_BITS,)).fetchone()
        return row[0] if row else 0

    def newest_known(self, upto: int, limit: int = 20) -> list[tuple[int, str]]:
        """(artikelnummer, message-id) van de nieuwste spots met een artikelnummer t/m `upto`."""
        return [(r[0], r[1]) for r in self.conn().execute(
            "SELECT artnum, messageid FROM spots INDEXED BY ix_spots_art WHERE artnum > 0 AND artnum <= ? "
            "ORDER BY artnum DESC LIMIT ?", (int(upto), int(limit)))]

    # Sinds 9.6.2: een spot die later binnenkomt dan zijn artikelnummer doet vermoeden (de server gaf hem eerst
    # niet, zie SpotService._fetch_late) heeft een nummer onder de grens van 'nieuw'. Die nummers staan hier, met
    # het moment van binnenkomst, zodat ze toch als nieuw tellen.
    def add_late(self, artnums: list[int], now: int | None = None) -> None:
        now = int(time.time()) if now is None else int(now)
        rows = [r for r in (self.runtime_get(LATE_KEY) or []) if _late_row(r) and r[1] > now - LATE_KEEP]
        have = {r[0] for r in rows}
        rows += [[int(a), now] for a in dict.fromkeys(artnums) if a and int(a) not in have]
        self.runtime_set(LATE_KEY, rows[-LATE_MAX:])

    def late_since(self, since: int, upto: int) -> tuple[int, ...]:
        """Artikelnummers t/m `upto` van spots die vanaf `since` (tijdstip) alsnog binnenkwamen, oplopend."""
        rows = self.runtime_get(LATE_KEY)
        if not rows:
            return ()
        return tuple(sorted({r[0] for r in rows if _late_row(r) and r[1] >= since and 0 < r[0] <= upto}))[-LATE_ASK:]

    def new_counts(self, after: int, also: tuple = ()) -> dict:
        out = {c: 0 for c in CATEGORIES}
        for row in self.conn().execute(  # alleen de index (artnum, category): snel, ook bij veel nieuwe spots
                "SELECT category, COUNT(*) n FROM spots INDEXED BY ix_spots_art WHERE artnum > ? GROUP BY category",
                (int(after),)):
            out[row["category"]] = row["n"]
        for row in self.conn().execute(  # verborgen spots er weer af (meestal weinig: eigen kleine index)
                "SELECT category, COUNT(*) n FROM spots INDEXED BY ix_spots_hidden WHERE hidden != 0 AND artnum > ? "
                "GROUP BY category", (int(after),)):
            out[row["category"]] = out.get(row["category"], 0) - row["n"]
        also = tuple(a for a in also if a <= after)[:LATE_ASK]  # (hoger dan de grens: hierboven al geteld)
        if also:
            for row in self.conn().execute(
                    f"SELECT category, COUNT(*) n FROM spots WHERE artnum IN ({','.join('?' * len(also))}) "
                    f"AND hidden = 0 GROUP BY category", also):
                out[row["category"]] = out.get(row["category"], 0) + row["n"]
        return out

    def new_id_floor(self, after: int, also: tuple = ()) -> int | None:
        """Laagste id (datum) onder de nieuwe spots, hooguit een maand terug. None als er niets nieuw is."""
        low = self.conn().execute("SELECT MIN(id) FROM spots INDEXED BY ix_spots_art WHERE artnum > ?",
                                  (int(after),)).fetchone()[0]
        also = tuple(also)[:LATE_ASK]
        if also:
            late = self.conn().execute(
                f"SELECT MIN(id) FROM spots WHERE artnum IN ({','.join('?' * len(also))})", also).fetchone()[0]
            if late is not None:
                low = late if low is None else min(low, late)
        if low is None:
            return None
        return max(low, (int(time.time()) - 31 * 86400) << ID_BITS)

    def new_show_keys(self, after: int, also: tuple = ()) -> set[str]:
        """De series met een nieuwe spot (voor het series-overzicht)."""
        also = tuple(also)[:LATE_ASK]
        floor = self.new_id_floor(after, also)
        if floor is None:
            return set()
        # Via de index op artikelnummer, dus alleen langs de nieuwe spots (sinds 10.0b3). Zonder die aanwijzing koos
        # SQLite de index op serienaam en liep het daarmee alle spots van de database langs.
        sql = ("SELECT DISTINCT namekey FROM spots INDEXED BY ix_spots_art WHERE {new} AND id >= ? AND kind = 'serie' "
               "AND namekey != '' AND hidden = 0")
        c = self.conn()
        keys = {r[0] for r in c.execute(sql.format(new="artnum > ?"), (int(after), floor))}
        if also:
            late = f"artnum IN ({','.join('?' * len(also))})"
            keys |= {r[0] for r in c.execute(sql.format(new=late), (*also, floor))}
        return keys

    # --- Mijn filters (sinds 9.3b6, zie filters.py); mappen sinds 9.6 ---
    def list_filters(self) -> list[dict]:
        out = []
        for r in self.conn().execute("SELECT id, name, icon, pos, spec, show_new, folder FROM filters "
                                     "ORDER BY pos, id"):
            d = dict(r)
            try:
                d["spec"] = json.loads(d["spec"])
            except ValueError:
                d["spec"] = {}
            d["show_new"] = bool(d["show_new"])
            out.append(d)
        return out

    def get_filter(self, fid: int) -> dict | None:
        return next((f for f in self.list_filters() if f["id"] == fid), None)

    def _folder_or_none(self, c: sqlite3.Connection, folder) -> int | None:
        """Een bestaande map, of None (geen map). Een map die niet (meer) bestaat: geen map."""
        if folder in (None, 0, ""):
            return None
        row = c.execute("SELECT id FROM filter_folders WHERE id = ?", (int(folder),)).fetchone()
        return row[0] if row else None

    def add_filter(self, f: dict, commit: bool = True, folder: int | None = None) -> int:
        """f = filters.clean_filter(...). Achteraan in de zijbalk (in zijn map). commit=False: binnen een lopende
        transactie."""
        c = self.conn()
        now = int(time.time())
        pos = (c.execute("SELECT MAX(pos) FROM filters").fetchone()[0] or 0) + 1
        cur = c.execute("INSERT INTO filters(name, icon, pos, spec, show_new, created, updated, folder) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (f["name"], f["icon"], pos, json.dumps(f["spec"], ensure_ascii=False),
                         int(f["show_new"]), now, now, self._folder_or_none(c, folder)))
        if commit:
            c.commit()
        return cur.lastrowid

    def update_filter(self, fid: int, f: dict, folder=...) -> bool:
        """folder: weglaten = map blijft; None = geen map; anders het id van een map (komt dan achteraan)."""
        c = self.conn()
        with c:
            n = c.execute("UPDATE filters SET name = ?, icon = ?, spec = ?, show_new = ?, updated = ? WHERE id = ?",
                          (f["name"], f["icon"], json.dumps(f["spec"], ensure_ascii=False), int(f["show_new"]),
                           int(time.time()), int(fid))).rowcount
            if n and folder is not ...:
                new = self._folder_or_none(c, folder)
                old = c.execute("SELECT folder FROM filters WHERE id = ?", (int(fid),)).fetchone()[0]
                if new != old:
                    pos = (c.execute("SELECT MAX(pos) FROM filters").fetchone()[0] or 0) + 1
                    c.execute("UPDATE filters SET folder = ?, pos = ? WHERE id = ?", (new, pos, int(fid)))
        return n > 0

    def delete_filter(self, fid: int) -> bool:
        c = self.conn()
        with c:
            return c.execute("DELETE FROM filters WHERE id = ?", (int(fid),)).rowcount > 0

    def move_filter(self, fid: int, step: int) -> bool:
        """Een plek omhoog (step -1) of omlaag (+1) in de zijbalk, binnen zijn eigen map (of zonder map)."""
        c = self.conn()
        with c:
            row = c.execute("SELECT folder FROM filters WHERE id = ?", (int(fid),)).fetchone()
            if not row:
                return False
            ids = [r[0] for r in c.execute("SELECT id FROM filters WHERE folder IS ? ORDER BY pos, id", (row[0],))]
            i = ids.index(int(fid))
            j = max(0, min(len(ids) - 1, i + (1 if step > 0 else -1)))
            ids[i], ids[j] = ids[j], ids[i]
            # Alleen de plekken van deze groep onderling wisselen; de andere filters houden hun nummer
            slots = sorted(r[0] for r in c.execute(
                f"SELECT pos FROM filters WHERE id IN ({','.join('?' * len(ids))})", ids))
            if len(set(slots)) != len(slots):  # dubbele nummers (oud): eerst alles opnieuw nummeren
                order = [r[0] for r in c.execute("SELECT id FROM filters ORDER BY pos, id")]
                c.executemany("UPDATE filters SET pos = ? WHERE id = ?", [(p + 1, x) for p, x in enumerate(order)])
                slots = sorted(r[0] for r in c.execute(
                    f"SELECT pos FROM filters WHERE id IN ({','.join('?' * len(ids))})", ids))
            c.executemany("UPDATE filters SET pos = ? WHERE id = ?", list(zip(slots, ids)))
        return True

    def list_folders(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT id, name, icon, pos FROM filter_folders ORDER BY pos, id")]

    def add_folder(self, f: dict, commit: bool = True) -> int:
        """f = filters.clean_folder(...). Onderaan de mappen."""
        c = self.conn()
        pos = (c.execute("SELECT MAX(pos) FROM filter_folders").fetchone()[0] or 0) + 1
        cur = c.execute("INSERT INTO filter_folders(name, icon, pos) VALUES (?, ?, ?)", (f["name"], f["icon"], pos))
        if commit:
            c.commit()
        return cur.lastrowid

    def folder_named(self, name: str) -> int | None:
        row = self.conn().execute("SELECT id FROM filter_folders WHERE name = ? COLLATE NOCASE ORDER BY pos, id",
                                  (name,)).fetchone()
        return row[0] if row else None

    def update_folder(self, fid: int, f: dict) -> bool:
        c = self.conn()
        with c:
            return c.execute("UPDATE filter_folders SET name = ?, icon = ? WHERE id = ?",
                             (f["name"], f["icon"], int(fid))).rowcount > 0

    def delete_folder(self, fid: int, with_filters: bool = False) -> int | None:
        """Map weg. De filters erin gaan naar 'geen map' (achteraan), of met with_filters ook weg. Geeft het
        aantal filters dat erin stond, of None als de map niet bestaat."""
        c = self.conn()
        with c:
            if not c.execute("SELECT 1 FROM filter_folders WHERE id = ?", (int(fid),)).fetchone():
                return None
            ids = [r[0] for r in c.execute("SELECT id FROM filters WHERE folder = ? ORDER BY pos, id", (int(fid),))]
            if with_filters:
                c.execute("DELETE FROM filters WHERE folder = ?", (int(fid),))
            else:
                top = c.execute("SELECT MAX(pos) FROM filters").fetchone()[0] or 0
                c.executemany("UPDATE filters SET folder = NULL, pos = ? WHERE id = ?",
                              [(top + 1 + i, x) for i, x in enumerate(ids)])
            c.execute("DELETE FROM filter_folders WHERE id = ?", (int(fid),))
        return len(ids)

    def move_folder(self, fid: int, step: int) -> bool:
        c = self.conn()
        with c:
            ids = [r[0] for r in c.execute("SELECT id FROM filter_folders ORDER BY pos, id")]
            if int(fid) not in ids:
                return False
            i = ids.index(int(fid))
            j = max(0, min(len(ids) - 1, i + (1 if step > 0 else -1)))
            ids[i], ids[j] = ids[j], ids[i]
            c.executemany("UPDATE filter_folders SET pos = ? WHERE id = ?", [(p + 1, x) for p, x in enumerate(ids)])
        return True

    # --- reacties ---
    def comments_for(self, spot_id: int) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT id, artnum, rating, poster, body FROM comments WHERE spot_id = ? ORDER BY artnum, id", (spot_id,))]

    def comment_count(self, spot_id: int) -> int:
        return self.conn().execute("SELECT COUNT(*) FROM comments WHERE spot_id = ?", (spot_id,)).fetchone()[0]

    def comment_scan(self, spot_id: int) -> dict | None:
        row = self.conn().execute("SELECT upto, done, at FROM comment_scans WHERE spot_id = ?", (spot_id,)).fetchone()
        return dict(row) if row else None

    def save_comments(self, spot_id: int, found: list[tuple[int, int, int, str, str]], gone: list[int],
                      upto: int, done: bool):
        """found: (reactie-id, artikelnummer, waardering, afzender, tekst); gone: reactie-id's die niet
        (meer) bestaan. Onthoudt ook tot waar gezocht is."""
        with self.conn() as c:
            if gone:
                c.executemany("DELETE FROM comments WHERE spot_id = ? AND id = ?", [(spot_id, i) for i in gone])
            # Verwijzingen uit versie 3 (zonder tekst) maken plaats voor de volledige reactie
            c.executemany("DELETE FROM comments WHERE spot_id = ? AND artnum = ? AND body IS NULL AND id != ?",
                          [(spot_id, num, cid) for cid, num, *_ in found])
            c.executemany(
                "INSERT INTO comments(spot_id, id, artnum, rating, poster, body) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(spot_id, id) DO UPDATE SET artnum = excluded.artnum, rating = excluded.rating, "
                "poster = excluded.poster, body = excluded.body",
                [(spot_id, cid, num, rating, poster, body) for cid, num, rating, poster, body in found])
            c.execute("INSERT OR REPLACE INTO comment_scans(spot_id, upto, done, at) VALUES (?,?,?,?)",
                      (spot_id, int(upto), int(bool(done)), int(time.time())))

    def add_posted_comment(self, spot_id: int, comment_id: int, poster: str, body: str):
        """Een zojuist geplaatste eigen reactie, meteen te zien. Zodra 'Reacties ophalen' hem op de server
        vindt, krijgt hij daar zijn echte artikelnummer (zelfde id)."""
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO comments(spot_id, id, artnum, rating, poster, body) VALUES (?,?,?,?,?,?)",
                      (spot_id, comment_id, POSTED_ARTNUM, 0, poster, body))

    def purge_comments(self) -> int:
        """Alle bewaarde reacties wissen (ook de verwijzingen die versie 3 bij het ophalen verzamelde)."""
        with self.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM comments").fetchone()[0]
            c.execute("DELETE FROM comments")  # zonder triggers: SQLite leegt de tabel in één keer
            c.execute("DELETE FROM comment_scans")
            c.execute("DELETE FROM sync_state WHERE grp LIKE 'free.usenet%'")  # stand van het ophalen in versie 3
        return n

    def shows_list(self, q: str = "", since: int = 0, limit: int = 400) -> list[dict]:
        """Series-overzicht uit de bijgehouden samenvatting (snel, ook bij miljoenen spots)."""
        where, args = [], []
        if since:
            where.append("latest >= ?")
            args.append(since)
        for w in q.split():
            key = normalize_key(w) or w.lower()
            where.append("(namekey LIKE ? OR name LIKE ?)")
            args += [f"%{key}%", f"%{w}%"]
        c = self.conn()
        shows = [dict(r) for r in c.execute(
            f"SELECT namekey, name, latest, n FROM shows {'WHERE ' + ' AND '.join(where) if where else ''} "
            f"ORDER BY latest DESC LIMIT ?", args + [limit])]
        if not shows:
            return []
        keys = [s["namekey"] for s in shows]
        ph = ",".join("?" * len(keys))
        seasons: dict[str, list] = {}
        for r in c.execute(f"SELECT * FROM show_seasons WHERE namekey IN ({ph}) ORDER BY namekey, season", keys):
            seasons.setdefault(r["namekey"], []).append(dict(r))
        dl = {r[0]: r[1] for r in c.execute(
            f"SELECT namekey, COUNT(*) FROM downloads WHERE namekey IN ({ph}) GROUP BY namekey", keys)}
        for s in shows:
            s["seasons"] = seasons.get(s["namekey"], [])
            s["downloaded"] = dl.get(s["namekey"], 0)
        return shows

    def spots_for_show(self, namekey: str) -> list[dict]:
        rows = self.conn().execute(
            "SELECT s.*, d.sent_at AS downloaded_at FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid "
            "WHERE s.namekey = ? AND s.kind = 'serie' AND s.hidden = 0 ORDER BY s.id DESC", (namekey,))
        return [row_to_dict(r) for r in rows]

    def prune(self, older_than_days: int) -> int:
        cutoff = int(time.time()) - older_than_days * 86400
        with self.conn() as c:
            n = c.execute("DELETE FROM spots WHERE id < ? AND messageid NOT IN (SELECT messageid FROM downloads)",
                          (cutoff << ID_BITS,)).rowcount
            c.execute("DELETE FROM comments WHERE spot_id < ? AND spot_id NOT IN (SELECT id FROM spots WHERE id < ?)",
                      (cutoff << ID_BITS, cutoff << ID_BITS))
            c.execute("DELETE FROM comment_scans WHERE spot_id < ? AND spot_id NOT IN (SELECT id FROM spots WHERE id < ?)",
                      (cutoff << ID_BITS, cutoff << ID_BITS))
        if n:
            self.rebuild_summaries()
        return n

    # --- downloads ---
    def mark_downloaded(self, spot: dict, nzo_id: str = ""):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO downloads(messageid, title, sent_at, nzo_id, namekey, season, episode, "
                      "category) VALUES (?,?,?,?,?,?,?,?)",
                      (spot["messageid"], spot["title"], int(time.time()), nzo_id,
                       spot.get("namekey", ""), spot.get("season"), spot.get("episode"), spot.get("category", "")))

    def history(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT * FROM downloads ORDER BY sent_at DESC LIMIT ?", (limit,))]

    def history_counts(self) -> dict[str, int]:
        """Aantal verstuurde spots per categorie ("" = onbekend: de spot stond niet meer in de database)."""
        return {r[0] or "": r[1] for r in self.conn().execute(
            "SELECT category, COUNT(*) FROM downloads GROUP BY category")}

    def clear_history(self, category: str | None = None) -> int:
        """Wist de geschiedenis van verstuurde spots: alles, of één categorie. Met secure_delete, zodat de
        titels ook niet meer los in het databasebestand te vinden zijn. Daarna weet de app niet meer wat er
        verstuurd is (geen vinkje meer, en series bieden het opnieuw aan)."""
        c = self.conn()
        before = c.execute("PRAGMA secure_delete").fetchone()[0]
        c.execute("PRAGMA secure_delete = ON")
        try:
            with c:
                if category is None:
                    n = c.execute("DELETE FROM downloads WHERE 1").rowcount
                else:
                    n = c.execute("DELETE FROM downloads WHERE category = ?", (category,)).rowcount
        finally:
            c.execute(f"PRAGMA secure_delete = {int(before)}")
        try:  # ook de oude versies van de pagina's uit het WAL-bestand halen (lukt niet als er net iemand leest)
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        except sqlite3.OperationalError:
            pass
        return max(n, 0)

    # --- eigen spots (geplaatst vanuit de app) ---
    def add_own_spot(self, messageid: str, title: str, poster: str, hcat: int, subcats: str, category: str,
                     size: int, posted_at: int, demo: bool = False, spotter: str = ""):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO own_spots(messageid, title, poster, hcat, subcats, category, size, "
                      "posted_at, demo, spotter) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (messageid, title, poster, hcat, subcats, category, size, posted_at, int(demo), spotter))

    def own_spots(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute("SELECT * FROM own_spots ORDER BY posted_at DESC")]

    def own_spot(self, messageid: str) -> dict | None:
        row = self.conn().execute("SELECT * FROM own_spots WHERE messageid = ?", (messageid,)).fetchone()
        return dict(row) if row else None

    def mark_own_withdrawn(self, messageid: str, withdraw_id: str, at: int):
        with self.conn() as c:
            c.execute("UPDATE own_spots SET withdrawn_at = ?, withdraw_id = ? WHERE messageid = ?",
                      (at, withdraw_id, messageid))

    def downloaded_ids(self) -> set[str]:
        return {r[0] for r in self.conn().execute("SELECT messageid FROM downloads")}

    def downloaded_episodes(self, namekey: str) -> set[tuple[int, int]]:
        return {(r["season"], r["episode"]) for r in self.conn().execute(
            "SELECT season, episode FROM downloads WHERE namekey=? AND season IS NOT NULL", (namekey,))}


def _split_sql(script: str) -> list[str]:
    """Splitst een SQL-script in losse statements (triggers bevatten zelf ';')."""
    out, buf, in_trigger = [], [], False
    for line in script.strip().splitlines():
        if not line.strip() or line.strip().startswith("--"):
            continue
        buf.append(line)
        up = line.strip().upper()
        if up.startswith("CREATE TRIGGER"):
            in_trigger = True
        if (in_trigger and up == "END;") or (not in_trigger and up.endswith(";")):
            out.append("\n".join(buf))
            buf, in_trigger = [], False
    if buf:
        out.append("\n".join(buf))
    return out


def clean_subcats(value) -> dict:
    """De subcategorieën van een spot zoals de rest van de app ze verwacht: per letter een lijst getallen. Wat er ook
    in de database staat (sinds 9.6.4, zie releases.clean_rel)."""
    if not isinstance(value, dict):
        return {}
    for k, codes in value.items():
        if not (isinstance(k, str) and type(codes) is list and all(type(n) is int for n in codes)):
            break
    else:
        return value  # zo hoort het: niets te doen
    return {k: [n for n in codes if type(n) is int] for k, codes in value.items()
            if isinstance(k, str) and len(k) == 1 and isinstance(codes, list)}


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k, clean in (("subcats", clean_subcats), ("rel", clean_rel)):
        if isinstance(d.get(k), str):
            try:
                d[k] = clean(json.loads(d[k]))
            except Exception:  # noqa: BLE001 - onleesbaar: dan leeg
                d[k] = {}
    if d.get("hcat") == 0 and isinstance(d.get("subcats"), dict) and isinstance(d.get("rel"), dict):
        # Nederlands volgens de categorie (sinds 9.6.4) telt net zo als Nederlands in de titel: voor het label in de
        # lijst en voor de voorkeur bij het kiezen van een versie
        subs, spoken = dutch_of(0, d["subcats"])
        if subs:
            d["rel"]["nlsub"] = True
        if spoken:
            d["rel"]["dutch"] = True
    return d
