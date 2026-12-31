"""Overzetten naar een ander apparaat (sinds 9.3b3): de spotdatabase en de spotteridentiteit.

Database exporteren
    Een zip met database.sqlite (alleen de gewone tabellen: spots, intrekkingen, geblokkeerde afzenders,
    opgehaalde reacties, voorkeuren en desgewenst de downloadgeschiedenis; geen zoekindex en geen tellers),
    manifest.json (wat erin zit, van welke versie, grootte en SHA-256) en, alleen als je dat kiest,
    identity.json: je spotteridentiteit, versleuteld met een wachtwoord (zie hieronder). Nooit erin: je
    Usenet- en SABnzbd-gegevens (server, gebruikersnaam, wachtwoord, API-key) en andere instellingen die bij
    dit apparaat horen (DEVICE_SETTINGS).

Database importeren
    Eerst controleren: manifest, versie, grootte, SHA-256, PRAGMA quick_check en alleen bekende tabellen. Dan
    een nieuwe database opbouwen met het eigen schema van deze versie: elke rij gaat via INSERT ... SELECT met
    een vast type per kolom, zodat er niets uit het bestand zelf (triggers, views, een zoekindex) wordt
    gebruikt. Tellers, series en zoekindex rekenen de triggers van de app zelf uit. Ingetrokken spots blijven
    verborgen en worden niet gewist: de tabel met intrekkingen en de markering komen mee.
    Gewisseld wordt bij de volgende start (de app herstart daarvoor zelf, zie apply_pending), want de huidige
    database is open in meerdere processen. Wat bij dit apparaat hoort, blijft: de Usenet- en
    SABnzbd-gegevens en je spotteridentiteit (tenzij je die uit het bestand kiest). Een reservekopie van de
    huidige database is optioneel: dan wordt het oude bestand naar data/backup verplaatst in plaats van gewist.

Spotteridentiteit
    Een JSON-bestand met je spotternaam, spotter-ID en sleutelpaar, plus je eigen spots van de afgelopen 5
    dagen (zodat je die ook op het andere apparaat kunt intrekken). Altijd versleuteld met een wachtwoord dat
    je zelf kiest. Bij importeren: sleutelpaar en spotter-ID controleren; klopt iets niet, dan blijft alles
    zoals het was.

Versleuteling (seal/unseal)
    Python heeft zelf geen AES, en de app gebruikt bewust zo min mogelijk extra pakketten. Daarom een bekende
    opbouw uit standaardbouwstenen: Argon2id (argon2-cffi, ook voor het wachtwoord van de app) maakt uit het
    wachtwoord en een willekeurige salt van 16 bytes (per bestand nieuw) 64 bytes sleutelmateriaal: 32 om te
    versleutelen en 32 voor de controle. Versleutelen = XOR met HMAC-SHA256(sleutel, teller), de HMAC als
    pseudowillekeurige functie in tellermodus; omdat de sleutel per bestand nieuw is, wordt dezelfde
    sleutelstroom nooit twee keer gebruikt. Controle = HMAC-SHA256 over de kop en de versleutelde tekst
    (encrypt-then-MAC), vergeleken in constante tijd. Een fout wachtwoord en een gewijzigd bestand geven
    dezelfde melding; er wordt niets ontsleuteld voordat de controle klopt.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

from . import downloader as dl
from . import extlists
from . import filters as myfilters
from . import signing, spotnet
from .db import (CACHE_MB_BULK, DB, DEFAULT_SETTINGS, HIDE_BARE, HIDE_KEY, HIDE_LIST, HIDE_MASK, LISTS_TODO, SCHEMA_VERSION,
                 SECRET_KEYS, parse_settings)
from .i18n import N_
from .runtime import keep_private

log = logging.getLogger("spotapp")

# 2 (9.3b5): spotteridentiteit per spot + spot_keys; 3 (9.3b6): Mijn filters (tabel filters, mag ontbreken);
# 4 (9.6): mappen voor Mijn filters (filters.folder + tabel filter_folders, mogen ontbreken)
DB_FORMAT, DB_FORMAT_VERSION = "spotvervanger-database", 4
ID_FORMAT, ID_FORMAT_VERSION = "spotvervanger-identity", 1
CIPHER = "argon2id-hmac-sha256-ctr-etm"
KEY_TYPE = "rsa"                       # Spotnet: RSA van 384 bits (signing.KEY_BITS)
PROTOCOL = "spotnet"
# Argon2id voor het wachtwoord op een exportbestand: zwaarder dan bij inloggen (auth.py), want een bestand kan
# op straat belanden en dan zonder grens geprobeerd worden. Grenzen bij inlezen: een bestand mag de pc niet
# laten vastlopen met een absurde instelling.
KDF = {"m": 131072, "t": 3, "p": 4}    # 128 MiB, 3 rondes, 4 sporen
KDF_LIMITS = {"m": (8192, 1 << 20), "t": (1, 10), "p": (1, 16)}
MIN_PASSWORD, MAX_PASSWORD = 8, 1024
MAX_SEALED = 1 << 20                   # een identiteitsbestand is een paar kB
MAX_MANIFEST = 1 << 16
MAX_OWN = 1000                         # eigen spots in een identiteitsbestand
MEMBER_DB, MEMBER_MANIFEST, MEMBER_ID = "database.sqlite", "manifest.json", "identity.json"
CHUNK_ROWS = 50_000
RESULT_KEEP = 3600                     # zo lang meldt de interface na een herstart dat het importeren klaar is

# Instellingen die bij dit apparaat horen: nooit in een export, en bij importeren blijven die van dit apparaat.
DEVICE_SETTINGS = {"nntp_host", "nntp_port", "nntp_ssl", "nntp_user", "nntp_pass", "nntp_post_host", "sab_url",
                   "sab_apikey", "update_check",
                   "update_beta", "desc_search", "desc_days", "desc_connections",
                   # Sinds 9.5: het downloadprogramma (SABnzbd, NZBGet of een map) hoort ook bij het apparaat
                   "download_client", "nzbget_url", "nzbget_user", "nzbget_pass", "nzb_dir",
                   # ...met de categorie of submap per categorie van Spotvervanger (sinds 10.0b3 voor elke categorie)
                   *(key for kind in dl.CLIENTS for key in dl.category_settings(kind)),
                   # Sinds 9.6: de Newznab-API (met zijn eigen API-key) zet je per apparaat aan
                   "newznab_enabled", "newznab_ids",
                   # Sinds 9.6.4: of afbeeldingen ook van andere websites mogen komen, kies je per apparaat zelf
                   "images",
                   # Sinds 10.0: de ingebouwde SABnzbd staat op één pc (zie sabembed.py)
                   "sab_embedded", "sab_embedded_keep"} | SECRET_KEYS
IDENTITY_SETTINGS = ("spot_name", "comment_name")   # horen bij de spotteridentiteit
DEVICE_RUNTIME = ("notice_snooze", "notice_major_seen", extlists.NOTICE_KEY)
# Sinds 10.1b3 in de tabel state: je externe lijsten en wie je vertrouwt (extlists.export_state). Daar, en niet in een
# eigen tabel: een oudere versie leest er alleen uit wat hij kent, en kan het bestand dus gewoon blijven importeren.
LISTS_STATE = "lists"
# Deze redenen om een spot te verbergen komen niet uit het bestand: de app bepaalt ze na het importeren zelf
OWN_HIDE = HIDE_KEY | HIDE_LIST | HIDE_BARE
DATA_RUNTIME = ("withdraw_sweep",)                  # zegt iets over de spots zelf: gaat mee
SYNC_KEYS = (spotnet.SPOT_GROUP, spotnet.SPOT_GROUP + ":low", spotnet.SPOT_GROUP + ":lowstamp")

# Wat er in database.sqlite staat: per tabel de kolommen met hun type. "?" = mag leeg (NULL) zijn.
TABLES: dict[str, list[tuple[str, str]]] = {
    "spots": [("id", "INTEGER"), ("messageid", "TEXT"), ("artnum", "INTEGER"), ("title", "TEXT"),
              ("tag", "TEXT"), ("poster", "TEXT"), ("hcat", "INTEGER"), ("category", "TEXT"),
              ("subcats", "TEXT"), ("genre", "TEXT"), ("size", "INTEGER"), ("stamp", "INTEGER"),
              ("name", "TEXT"), ("namekey", "TEXT"), ("year", "INTEGER?"), ("kind", "TEXT"),
              ("season", "INTEGER?"), ("season_end", "INTEGER?"), ("episode", "INTEGER?"),
              ("episode_end", "INTEGER?"), ("is_pack", "INTEGER"), ("resolution", "INTEGER"),
              ("nlsub", "INTEGER"), ("rel", "TEXT"), ("hidden", "INTEGER"), ("key_id", "INTEGER?"), ("sig", "INTEGER")],
    # Sinds 9.3b5: sleutels van spotters (zonder het aantal spots: dat tellen de triggers bij het importeren)
    "spot_keys": [("id", "INTEGER"), ("fingerprint", "TEXT"), ("spotter", "TEXT"), ("modulus", "TEXT"),
                  ("first", "INTEGER"), ("last", "INTEGER"), ("name", "TEXT"), ("blocked", "INTEGER")],
    "withdrawn": [("messageid", "TEXT"), ("spotter", "TEXT"), ("stamp", "INTEGER")],
    "blocked": [("name", "TEXT"), ("at", "INTEGER?")],
    "comments": [("spot_id", "INTEGER"), ("id", "INTEGER"), ("artnum", "INTEGER"), ("rating", "INTEGER"),
                 ("poster", "TEXT?"), ("body", "TEXT?")],
    "comment_scans": [("spot_id", "INTEGER"), ("upto", "INTEGER"), ("done", "INTEGER"), ("at", "INTEGER")],
    "downloads": [("messageid", "TEXT"), ("title", "TEXT?"), ("sent_at", "INTEGER?"), ("nzo_id", "TEXT"),
                  ("namekey", "TEXT"), ("season", "INTEGER?"), ("episode", "INTEGER?"), ("category", "TEXT")],
    "own_spots": [("messageid", "TEXT"), ("title", "TEXT"), ("poster", "TEXT"), ("hcat", "INTEGER"),
                  ("subcats", "TEXT"), ("category", "TEXT"), ("size", "INTEGER"), ("posted_at", "INTEGER"),
                  ("demo", "INTEGER"), ("withdrawn_at", "INTEGER?"), ("withdraw_id", "TEXT"), ("spotter", "TEXT")],
    "settings": [("key", "TEXT"), ("value", "TEXT?")],
    "sync_state": [("grp", "TEXT"), ("last", "INTEGER")],
    "state": [("key", "TEXT"), ("value", "TEXT?")],   # runtime-waarden over de spots zelf (DATA_RUNTIME)
    # Sinds 9.3b6: Mijn filters (spec = JSON, bij importeren opnieuw nagekeken)
    "filters": [("id", "INTEGER"), ("name", "TEXT"), ("icon", "TEXT"), ("pos", "INTEGER"), ("spec", "TEXT"),
                ("show_new", "INTEGER"), ("folder", "INTEGER?")],
    # Sinds 9.6: mappen voor Mijn filters (naam en pictogram worden bij importeren opnieuw nagekeken)
    "filter_folders": [("id", "INTEGER"), ("name", "TEXT"), ("icon", "TEXT"), ("pos", "INTEGER")],
}
REQUIRED = ("spots", "withdrawn", "blocked", "settings", "state")
# Een export van 9.3b3/9.3b4 (formaat 1): spots zonder spotteridentiteit, geen spot_keys. Die blijft te importeren;
# de spots krijgen dan hun spotter-ID bij het aanvullen (service.SpotService._backfill).
V1_SPOT_COLUMNS = [c for c in TABLES["spots"] if c[0] not in ("key_id", "sig")]
# Een export van 9.3b6 t/m 9.5 (formaat 3): filters zonder map
V3_FILTER_COLUMNS = [c for c in TABLES["filters"] if c[0] != "folder"]


class TransferError(Exception):
    """Een melding voor de interface (Nederlands; app.py vertaalt hem)."""

    def __init__(self, text: str, status: int = 400, **values):
        super().__init__(text)
        self.status, self.values = status, values


class NeedConfirm(TransferError):
    """Op dit apparaat staat al een andere spotteridentiteit: eerst bevestigen."""


# ---------- versleuteling ----------

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text, limit: int) -> bytes:
    if not isinstance(text, str) or len(text) > limit * 4 // 3 + 8:
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger")) from None


def check_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise TransferError(N_("Kies een wachtwoord van minstens {n} tekens"), n=MIN_PASSWORD)
    if len(password) > MAX_PASSWORD:
        raise TransferError(N_("Dat wachtwoord is te lang"))
    return password


def _keys(password: str, salt: bytes, kdf: dict) -> tuple[bytes, bytes]:
    try:
        from argon2.low_level import Type, hash_secret_raw
    except ImportError:
        raise TransferError(N_("Versleutelen kan niet: het pakket argon2-cffi ontbreekt. Installeer de pakketten "
                               "opnieuw (pip install -r requirements.txt)."), 500) from None
    raw = hash_secret_raw(password.encode("utf-8"), salt, time_cost=kdf["t"], memory_cost=kdf["m"],
                          parallelism=kdf["p"], hash_len=64, type=Type.ID)
    return raw[:32], raw[32:]


def _stream(key: bytes, n: int) -> bytes:
    """Sleutelstroom: HMAC-SHA256(sleutel, teller) achter elkaar."""
    out = bytearray()
    for i in range(math.ceil(n / 32)):
        out += hmac.new(key, b"spotvervanger-stream" + i.to_bytes(8, "big"), hashlib.sha256).digest()
    return bytes(out[:n])


def _xor(a: bytes, b: bytes) -> bytes:
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


def _aad(box: dict) -> bytes:
    """Alles behalve de versleutelde tekst en de controle, in een vaste volgorde: ook de kop is beschermd."""
    head = {k: v for k, v in box.items() if k not in ("data", "tag")}
    return json.dumps(head, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def seal(plain: bytes, password: str, head: dict) -> dict:
    """Versleutelt `plain` met het wachtwoord. `head` (formaat, versie, ...) blijft leesbaar maar is beschermd."""
    check_password(password)
    salt = secrets.token_bytes(16)
    box = {**head, "cipher": CIPHER, "kdf": {"name": "argon2id", **KDF, "salt": _b64(salt)}}
    enc, mac = _keys(password, salt, KDF)
    data = _xor(plain, _stream(enc, len(plain)))
    tag = hmac.new(mac, _aad(box) + data, hashlib.sha256).digest()
    return {**box, "data": _b64(data), "tag": _b64(tag)}


def unseal(box: dict, password: str) -> bytes:
    if not isinstance(box, dict) or box.get("cipher") != CIPHER or not isinstance(box.get("kdf"), dict):
        raise TransferError(N_("Dit bestand is versleuteld op een manier die deze versie niet kent. Werk "
                               "Spotvervanger bij."))
    kdf = box["kdf"]
    try:
        params = {k: int(kdf[k]) for k in ("m", "t", "p")}
    except (KeyError, TypeError, ValueError):
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger")) from None
    if kdf.get("name") != "argon2id" or any(not lo <= params[k] <= hi for k, (lo, hi) in KDF_LIMITS.items()):
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
    salt = _unb64(kdf.get("salt"), 64)
    data, tag = _unb64(box.get("data"), MAX_SEALED), _unb64(box.get("tag"), 64)
    if len(salt) < 16 or len(tag) != 32 or not isinstance(password, str) or not password:
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
    enc, mac = _keys(password[:MAX_PASSWORD], salt, params)
    if not hmac.compare_digest(hmac.new(mac, _aad(box) + data, hashlib.sha256).digest(), tag):
        raise TransferError(N_("Het wachtwoord klopt niet, of het bestand is gewijzigd of beschadigd"))
    return _xor(data, _stream(enc, len(data)))


# ---------- spotteridentiteit ----------

def spotter_of(key: dict | None) -> str:
    return spotnet.key_spotter(key) if key else ""


def check_key(raw) -> dict:
    """Een sleutelpaar uit een bestand: hoort alles bij elkaar, en kan deze versie ermee ondertekenen?"""
    key = signing.key_from_json(raw if isinstance(raw, dict) else None)  # controleert ook p * q == n
    if key is None:
        raise TransferError(N_("De sleutel in het bestand is ongeldig: de onderdelen horen niet bij elkaar"))
    n, e, d, p, q = (key[k] for k in ("n", "e", "d", "p", "q"))
    if n.bit_length() != signing.KEY_BITS:
        raise TransferError(N_("Deze sleutel ({bits} bits) kan deze versie van Spotvervanger niet gebruiken. "
                               "Werk Spotvervanger bij."), bits=n.bit_length())
    lam = (p - 1) * (q - 1) // math.gcd(p - 1, q - 1)
    if (not 3 <= e < n or e % 2 == 0 or not 1 < d < n or (e * d) % lam != 1 or p == q
            or not signing._probably_prime(p, 24) or not signing._probably_prime(q, 24)):
        raise TransferError(N_("De sleutel in het bestand is ongeldig: de onderdelen horen niet bij elkaar"))
    probe = b"spotvervanger-sleutelcontrole-" + secrets.token_bytes(16)
    if not signing.verify(n, e, probe, signing.sign(key, probe)):
        raise TransferError(N_("De sleutel in het bestand is ongeldig: de onderdelen horen niet bij elkaar"))
    return key


def _clean_names(d: dict) -> dict:
    """Spotternaam (spots) en naam bij reacties uit een bestand; een naam die niet klopt, wordt overgeslagen."""
    out = {}
    for field, clean in (("spot_name", spotnet.clean_poster), ("comment_name", spotnet.clean_name)):
        value = d.get(field)
        if isinstance(value, str) and value.strip():
            try:
                out[field] = clean(value)
            except ValueError:
                pass
    return out


_OWN_FIELDS = [c for c, _ in TABLES["own_spots"]]


def _clean_own(rows) -> list[dict]:
    """Eigen spots uit een identiteitsbestand: alleen rijen die kloppen."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or len(out) >= MAX_OWN:
            continue
        try:
            row = {
                "messageid": str(r["messageid"])[:300], "title": str(r["title"])[:300],
                "poster": str(r.get("poster") or "")[:60], "hcat": int(r.get("hcat") or 0),
                "subcats": str(r.get("subcats") or "")[:200], "category": str(r.get("category") or "")[:30],
                "size": max(0, int(r.get("size") or 0)), "posted_at": int(r["posted_at"]),
                "demo": int(bool(r.get("demo"))),
                "withdrawn_at": int(r["withdrawn_at"]) if r.get("withdrawn_at") is not None else None,
                "withdraw_id": str(r.get("withdraw_id") or "")[:300], "spotter": str(r.get("spotter") or "")[:20],
            }
        except (KeyError, TypeError, ValueError):
            continue
        if row["messageid"] and row["title"] and re.fullmatch(r"[a-z0-9]*", row["subcats"]):
            out.append(row)
    return out


def identity_payload(key: dict, names: dict, own: list[dict]) -> dict:
    return {"key_type": KEY_TYPE, "bits": key["n"].bit_length(), "protocol": PROTOCOL,
            "spotter_id": spotter_of(key), **{k: v for k, v in names.items() if v},
            "key": signing.key_to_json(key), "own_spots": own,
            "created": int(time.time()), "app_version": _app_version()}


def seal_identity(payload: dict, password: str, context: str = "") -> str:
    head = {"format": ID_FORMAT, "version": ID_FORMAT_VERSION, "key_type": payload["key_type"]}
    if context:
        head["context"] = context  # in een database-export: de SHA-256 van de database ernaast
    plain = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return json.dumps(seal(plain, password, head), indent=1)


def identity_head(text) -> dict:
    """De leesbare kop van een identiteitsbestand, zonder te ontsleutelen."""
    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8-sig")
        if not isinstance(text, str) or len(text) > MAX_SEALED * 2:
            raise ValueError
        box = json.loads(text.lstrip("﻿"))
    except (ValueError, UnicodeDecodeError):
        raise TransferError(N_("Dit is geen spotteridentiteit van Spotvervanger")) from None
    if not isinstance(box, dict) or box.get("format") != ID_FORMAT:
        raise TransferError(N_("Dit is geen spotteridentiteit van Spotvervanger"))
    try:
        version = int(box.get("version"))
    except (TypeError, ValueError):
        raise TransferError(N_("Dit is geen spotteridentiteit van Spotvervanger")) from None
    if version > ID_FORMAT_VERSION:
        raise TransferError(N_("Dit bestand komt van een nieuwere versie van Spotvervanger. Werk eerst bij."))
    if box.get("key_type") != KEY_TYPE:
        raise TransferError(N_("Dit sleuteltype kent deze versie van Spotvervanger nog niet. Werk Spotvervanger "
                               "bij."))
    return box


def open_identity(text, password: str, context: str = "") -> dict:
    """Ontsleutelt en controleert een spotteridentiteit. Geeft {'key', 'spotter_id', 'names', 'own_spots'}."""
    box = identity_head(text)
    if context and box.get("context") != context:
        raise TransferError(N_("De spotteridentiteit hoort niet bij deze database"))
    try:
        payload = json.loads(unseal(box, password).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger")) from None
    if not isinstance(payload, dict) or payload.get("key_type") != box.get("key_type"):
        raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
    key = check_key(payload.get("key"))
    sid = spotter_of(key)
    if payload.get("spotter_id") != sid:
        raise TransferError(N_("Het spotter-ID in het bestand hoort niet bij de sleutel"))
    return {"key": key, "spotter_id": sid, "names": _clean_names(payload),
            "own_spots": _clean_own(payload.get("own_spots"))}


def _app_version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _norm_host(h) -> str:
    return str(h or "").strip().lower().rstrip(".")


def _free(folder: Path) -> int:
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return 1 << 62


def _gb(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{max(1, round(n / 1024 ** 2))} MB"


def _unlink(*paths: Path) -> None:
    for p in paths:
        for q in (p, p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm"), p.with_name(p.name + "-journal")):
            try:
                q.unlink()
            except FileNotFoundError:
                pass
            except OSError as e:
                log.warning("Kon %s niet weghalen: %s", q, e)


MAX_SETTING = 4000                     # tekens per voorkeur in een geïmporteerd bestand
MAX_LISTS_STATE = 4 << 20              # ...en van de lijsten en wie je vertrouwt (LISTS_STATE)
_PREF_CHOICES = {"theme": ("auto", "light", "dark"), "pref_resolution": (480, 720, 1080, 2160),
                 "pref_max_resolution": (480, 720, 1080, 2160)}
_PREF_RANGES = {"history_days": (0, 36500), "sync_interval_min": (0, 10080)}


def _clean_prefs(prefs: dict) -> dict:
    """Voorkeuren uit een geïmporteerd bestand (sinds 9.6.4): de soort waarde klopt al (db.parse_settings); hier
    ook de waarde zelf. Een keuze die de app niet kent of een getal buiten de grenzen wordt de standaardwaarde."""
    out = dict(prefs)
    for k, choices in _PREF_CHOICES.items():
        if out.get(k) not in choices:
            out[k] = DEFAULT_SETTINGS[k]
    for k, (low, high) in _PREF_RANGES.items():
        if not low <= out.get(k, low) <= high:
            out[k] = DEFAULT_SETTINGS[k]
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", out.get("language") or "xx"):
        out["language"] = ""
    return out


def _select(table: str, src: str, extra: dict | None = None) -> str:
    """SELECT met een vast type per kolom (zie TABLES): wat er ook in het bestand staat, de app krijgt
    getallen waar getallen horen en tekst waar tekst hoort."""
    cols = []
    for col, typ in TABLES[table]:
        if extra and col in extra:
            cols.append(extra[col])
            continue
        base, nullable = typ.rstrip("?"), typ.endswith("?")
        expr = f"CAST({src}.{col} AS {base})"
        cols.append(expr if nullable else f"IFNULL({expr}, {0 if base == 'INTEGER' else repr('')})")
    return ", ".join(cols)


def create_sql(table: str, schema: str = "", columns: list[tuple[str, str]] | None = None) -> str:
    """De tabel zoals de export hem maakt. Bij importeren moet sqlite_master precies dit bevatten: geen
    standaardwaarden, controles of berekende kolommen die SQLite zelf zou uitvoeren."""
    cols = ", ".join(f"{c} {typ.rstrip('?')}" for c, typ in (columns or TABLES[table]))
    return f"CREATE TABLE {schema + '.' if schema else ''}{table} ({cols})"


def _known_table(name: str, sql: str) -> bool:
    return name in TABLES and (sql == create_sql(name)
                               or (name == "spots" and sql == create_sql(name, columns=V1_SPOT_COLUMNS))
                               or (name == "filters" and sql == create_sql(name, columns=V3_FILTER_COLUMNS)))


def _import_keys(c: sqlite3.Connection) -> int:
    """Sleutels uit het bestand, elk opnieuw nagerekend: vingerafdruk en spotter-ID komen uit de sleutel zelf,
    niet uit het bestand. Een kapotte of dubbele sleutel valt weg (de spots ervan worden later opnieuw nagekeken)."""
    rows = []
    for kid, modulus, first, last, name, blocked in c.execute(
            "SELECT CAST(id AS INTEGER), CAST(modulus AS TEXT), IFNULL(CAST(first AS INTEGER), 0), "
            "IFNULL(CAST(last AS INTEGER), 0), IFNULL(CAST(name AS TEXT), ''), IFNULL(CAST(blocked AS INTEGER), 0) "
            "FROM imp.spot_keys WHERE typeof(id) = 'integer'"):
        try:
            key = base64.b64decode(modulus or "", validate=True)
        except (binascii.Error, ValueError):
            continue
        if not 64 <= int.from_bytes(key, "big").bit_length() <= spotnet.MAX_KEY_BITS:
            continue
        rows.append((kid, spotnet.key_fingerprint(key), spotnet.spotter_id(key), base64.b64encode(key).decode("ascii"),
                     first, last, name[:200], blocked))
    c.executemany("INSERT OR IGNORE INTO main.spot_keys(id, fingerprint, spotter, modulus, first, last, name, blocked) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def _columns(table: str) -> str:
    return ", ".join(c for c, _ in TABLES[table])


def _defensive(c: sqlite3.Connection) -> None:
    """Een databasebestand van buiten: geen functies uit het schema, en geen trucs met het bestand zelf."""
    c.execute("PRAGMA trusted_schema = OFF")
    if hasattr(c, "setconfig") and hasattr(sqlite3, "SQLITE_DBCONFIG_DEFENSIVE"):
        c.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)


# ---------- wisselen bij het opstarten ----------

def transfer_dir(data: Path) -> Path:
    return Path(data) / "transfer"


def apply_pending(data: Path, db_file: Path | None = None) -> dict | None:
    """Bij het opstarten, vóór de database open gaat: een klaargezette import (Database importeren) inzetten.
    De oude database gaat naar data/backup als je om een reservekopie vroeg, anders weg. Mislukt er iets, dan
    blijft (of komt terug) de oude."""
    folder = transfer_dir(data)
    marker = folder / "pending.json"
    if not marker.is_file():
        return None
    live = Path(db_file or Path(data) / "spots.db")
    ready = folder / "import" / "ready.sqlite"
    result: dict = {"at": int(time.time()), "ok": False}
    moved: Path | None = None
    try:
        info = json.loads(marker.read_text(encoding="utf-8"))
        result.update(spots=int(info.get("spots") or 0), identity=bool(info.get("identity")))
        c = sqlite3.connect(ready)
        try:
            ok = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='spots'").fetchone()
            ok = ok and c.execute("PRAGMA user_version").fetchone()[0] >= 1
        finally:
            c.close()
        if not ok:
            raise RuntimeError("klaargezette database is onvolledig")
        if live.exists():
            c = sqlite3.connect(live, timeout=30)
            try:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # alles uit het -wal-bestand erin
            finally:
                c.close()
            if info.get("backup"):
                (Path(data) / "backup").mkdir(exist_ok=True)
                keep_private(Path(data) / "backup")
                moved = Path(data) / "backup" / time.strftime("spots-voor-import-%Y%m%d-%H%M%S.db")
            else:
                moved = folder / "old-spots.db"
            _retry(lambda: os.replace(live, moved))
            keep_private(moved)
            _unlink_side(live)
        _retry(lambda: os.replace(ready, live))
        _unlink_side(ready)
        if moved and not info.get("backup"):
            _unlink(moved)
            moved = None
        result.update(ok=True, backup=str(moved) if moved else "")
        log.info("Geïmporteerde database ingezet (%s spots)%s", result["spots"],
                 f", reservekopie: {moved}" if moved else "")
    except Exception as e:  # noqa: BLE001
        log.exception("Geïmporteerde database inzetten mislukt")
        result["error"] = f"{type(e).__name__}: {e}"[:300]
        if moved and moved.exists() and not live.exists():
            try:
                os.replace(moved, live)  # de oude terug
            except OSError:
                log.exception("De oude database kon niet worden teruggezet: %s", moved)
                result["error"] += f" (oude database: {moved})"
    finally:
        try:
            marker.unlink()
        except OSError:
            pass
        try:
            (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
        except OSError:
            pass
    return result


def _unlink_side(p: Path) -> None:
    for suffix in ("-wal", "-shm"):
        try:
            p.with_name(p.name + suffix).unlink()
        except FileNotFoundError:
            pass


def _retry(fn, tries: int = 20) -> None:
    """Onder Windows kan een bestand nog even bezet zijn (het vorige proces sluit net af): even opnieuw proberen."""
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.5)


def restart_flag(data: Path, take: bool = False) -> bool:
    """Herstart om een import in te zetten: dan geen nieuw browservenster, en even wachten op de poort."""
    f = transfer_dir(data) / "restart.flag"
    if not take:
        return f.exists()
    try:
        f.unlink()
        return True
    except OSError:
        return False


# ---------- de taken ----------

class Transfer:
    """Database en spotteridentiteit overzetten. Eén taak tegelijk (exporteren, controleren of opbouwen), op de
    achtergrond; de interface vraagt de voortgang op via status()."""

    def __init__(self, db: DB, data: Path, svc):
        self.db, self.data, self.svc = db, Path(data), svc
        self.dir = transfer_dir(data)
        self.restart = None      # zie __main__.py: stopt de app met code 75, start.bat start hem dan opnieuw
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.job: dict | None = None
        self.checked: dict | None = None   # uitkomst van de controle van een geüpload bestand
        self._cleanup()

    # --- algemeen ---
    def _cleanup(self) -> None:
        """Restjes van een vorige keer: oude exports (ouder dan een dag) en een half geüpload bestand."""
        now = time.time()
        for p in (self.dir / "export").glob("*") if (self.dir / "export").is_dir() else []:
            try:
                if p.suffix != ".zip" or now - p.stat().st_mtime > 86400:
                    p.unlink()
            except OSError:
                pass
        imp = self.dir / "import"
        if imp.is_dir() and not (self.dir / "pending.json").exists():
            for p in imp.glob("*"):
                _unlink(p)
        try:
            (self.dir / "old-spots.db").unlink()
        except OSError:
            pass

    def busy(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _set(self, **kw) -> None:
        with self._lock:
            if self.job is not None:
                self.job.update(kw)

    def _run(self, kind: str, fn, *args) -> None:
        if self.busy():
            raise TransferError(N_("Er loopt al een export of import; wacht tot die klaar is"), 409)
        if self.pending():
            raise TransferError(N_("Er staat al een geïmporteerde database klaar. Start Spotvervanger opnieuw, of "
                                   "annuleer die eerst."), 409)
        self._cancel.clear()
        with self._lock:
            self.job = {"kind": kind, "state": "running", "phase": (N_("Bezig…"), {}), "pct": 0.0, "error": "",
                        "result": None, "started": int(time.time())}

        def work():
            try:
                result = fn(*args)
                self._set(state="done", pct=100.0, result=result)
            except TransferError as e:
                self._set(state="error", error=(str(e), e.values))
            except Exception as e:  # noqa: BLE001
                if self._cancel.is_set():
                    self._set(state="error", error=(N_("Geannuleerd"), {}))
                else:
                    log.exception("Overzetten mislukt (%s)", kind)
                    self._set(state="error", error=(N_("Mislukt: {err}"), {"err": f"{type(e).__name__}: {e}"}))
        self._thread = threading.Thread(target=work, name=f"overzetten-{kind}", daemon=True)
        self._thread.start()

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise TransferError(N_("Geannuleerd"))

    def cancel(self) -> None:
        """Stopt een lopende taak, of zet een klaargezette import weer weg."""
        self._cancel.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=30)
        try:
            (self.dir / "pending.json").unlink()
        except OSError:
            pass
        self.checked = None
        imp = self.dir / "import"
        if imp.is_dir():
            for p in imp.glob("*"):
                _unlink(p)
        with self._lock:
            if self.job and self.job["kind"] != "export":
                self.job = None

    def pending(self) -> dict | None:
        try:
            return json.loads((self.dir / "pending.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def last_result(self) -> dict | None:
        """Uitkomst van het inzetten bij de laatste start (apply_pending), een uur lang."""
        try:
            r = json.loads((self.dir / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return r if isinstance(r, dict) and time.time() - int(r.get("at") or 0) < RESULT_KEEP else None

    def can_restart(self) -> bool:
        return self.restart is not None

    def identity_info(self) -> dict:
        key = self.svc.current_key()
        s = self.db.settings()
        return {"exists": bool(key), "spotter_id": spotter_of(key),
                "name": s.get("spot_name") or s.get("comment_name") or ""}

    def _exports(self) -> list[tuple[Path, os.stat_result]]:
        """De klaarstaande export(s), nieuwste laatst. Een nieuwe export kan een oude net weghalen."""
        folder = self.dir / "export"
        out = []
        for p in folder.glob("*.zip") if folder.is_dir() else []:
            try:
                out.append((p, p.stat()))
            except OSError:
                pass
        return sorted(out, key=lambda x: x[1].st_mtime)

    def export_file(self) -> Path | None:
        files = self._exports()
        return files[-1][0] if files else None

    def status(self) -> dict:
        with self._lock:
            job = dict(self.job) if self.job else None
        files = [] if job and job["kind"] == "export" and job["state"] == "running" else self._exports()
        f, st = files[-1] if files else (None, None)
        out = {"job": job, "pending": self.pending(), "can_restart": self.can_restart(),
               "last_import": self.last_result(), "identity": self.identity_info(),
               "export": {"name": f.name, "size": st.st_size, "created": int(st.st_mtime)} if f else None,
               "checked": self.checked}
        return out

    # --- spotteridentiteit ---
    def _own_rows(self, since: int = 0) -> list[dict]:
        rows = self.db.conn().execute(f"SELECT {_columns('own_spots')} FROM own_spots WHERE posted_at >= ? "
                                      "ORDER BY posted_at DESC", (since,)).fetchall()
        return [dict(r) for r in rows]

    def export_identity(self, password: str) -> tuple[str, str]:
        """(bestandsnaam, inhoud) van een versleutelde spotteridentiteit."""
        check_password(password)
        key = self.svc.current_key()
        if not key:
            raise TransferError(N_("Er is nog geen spotteridentiteit op dit apparaat. Die maakt Spotvervanger bij "
                                   "je eerste reactie of spot."), 409)
        s = self.db.settings()
        sid = spotter_of(key)
        own = self._own_rows(int(time.time()) - spotnet.WITHDRAW_DAYS * 86400)
        for r in own:
            r["spotter"] = r["spotter"] or sid
        own = [r for r in own if r["spotter"] == sid]
        payload = identity_payload(key, {k: s.get(k) or "" for k in IDENTITY_SETTINGS}, own)
        log.info("Spotteridentiteit geëxporteerd (spotter-ID %s)", sid)
        return f"Spotvervanger-identiteit-{sid}-{time.strftime('%Y%m%d')}.json", seal_identity(payload, password)

    def import_identity(self, text, password: str, replace: bool = False) -> dict:
        """Zet een spotteridentiteit uit een bestand op dit apparaat. Een andere die er al staat, alleen met
        replace=True (eerst bevestigd in de interface). Bij een fout blijft alles zoals het was."""
        ident = open_identity(text, password)
        current = self.svc.current_key()
        cur = spotter_of(current)
        if cur and cur != ident["spotter_id"] and not replace:
            raise NeedConfirm(N_("Op dit apparaat staat al een andere spotteridentiteit (spotter-ID {current}). "
                                 "Die wordt vervangen door {new}."), 409, current=cur, new=ident["spotter_id"])
        out = {}

        def install(old: dict | None):
            if spotter_of(old) != cur:  # intussen veranderd (zou niet moeten): niet zomaar overschrijven
                raise TransferError(N_("De spotteridentiteit op dit apparaat is net veranderd. Probeer het "
                                       "nog eens."), 409)
            with self.db.conn() as c:
                out.update(self._install_identity(c, ident, cur))
        self.svc.replace_key(install)
        log.info("Spotteridentiteit geïmporteerd (spotter-ID %s%s)", ident["spotter_id"],
                 f", vervangt {cur}" if cur and cur != ident["spotter_id"] else "")
        return {**out, "spotter_id": ident["spotter_id"], "replaced": cur if cur != ident["spotter_id"] else "",
                "identity": self.identity_info()}

    @staticmethod
    def _install_identity(c: sqlite3.Connection, ident: dict, current: str, extra_own: list[dict] = ()) -> dict:
        """In één transactie: eigen spots van de vorige sleutel markeren, sleutel, namen en eigen spots erin."""
        if current:
            c.execute("UPDATE own_spots SET spotter = ? WHERE IFNULL(spotter, '') = ''", (current,))
        c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES ('comment_key', ?)",
                  (json.dumps(signing.key_to_json(ident["key"])),))
        for k, v in ident["names"].items():
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, json.dumps(v)))
        added = 0
        for r in [*extra_own, *ident["own_spots"]]:
            r = {**r, "spotter": r.get("spotter") or ident["spotter_id"]}
            cur = c.execute(f"INSERT OR IGNORE INTO own_spots({_columns('own_spots')}) VALUES "
                            f"({','.join('?' * len(_OWN_FIELDS))})", [r[f] for f in _OWN_FIELDS])
            added += cur.rowcount
        return {"own_spots": added, "names": ident["names"]}

    # --- database exporteren ---
    def start_export(self, history: bool = True, password: str = "") -> None:
        if password:
            check_password(password)
            if not self.svc.current_key():
                raise TransferError(N_("Er is nog geen spotteridentiteit op dit apparaat om mee te nemen."), 409)
        need = Path(self.db.path).stat().st_size + (500 << 20)
        self.dir.mkdir(parents=True, exist_ok=True)
        keep_private(self.dir)  # exports en een klaargezette import: alleen voor de eigen gebruiker
        if _free(self.dir) < need:
            raise TransferError(N_("Te weinig vrije schijfruimte voor de export: er is ongeveer {size} nodig"),
                                size=_gb(need))
        self._run("export", self._export, bool(history), password)

    def _export(self, history: bool, password: str) -> dict:
        folder = self.dir / "export"
        folder.mkdir(parents=True, exist_ok=True)
        for p in folder.glob("*"):  # één export tegelijk bewaren
            _unlink(p)
        tmp = folder / "database.sqlite.tmp"
        key = self.svc.current_key() if password else None
        sid = spotter_of(key)
        self._set(phase=(N_("Database lezen…"), {}), pct=0.0)
        src = sqlite3.connect(self.db.path, timeout=60)
        counts: dict[str, int] = {}
        try:
            src.execute("ATTACH DATABASE ? AS x", (str(tmp),))
            src.execute("PRAGMA x.journal_mode = OFF")
            src.execute("PRAGMA x.synchronous = OFF")
            src.execute("PRAGMA x.page_size = 8192")
            tables = [t for t in TABLES if (t != "downloads" or history) and (t != "own_spots" or key)]
            for t in tables:
                src.execute(create_sql(t, "x"))
            src.execute("BEGIN")  # één momentopname, ook als het ophalen intussen spots toevoegt
            total = src.execute("SELECT COUNT(*) FROM main.spots").fetchone()[0]
            done, last = 0, None
            while True:
                self._check_cancel()
                row = src.execute("SELECT id FROM main.spots WHERE id > ? ORDER BY id LIMIT 1 OFFSET ?",
                                  (last if last is not None else -(1 << 63), CHUNK_ROWS - 1)).fetchone()
                upper = row[0] if row else None
                cond = "id > ?" if last is not None else "1"
                args: list = [last] if last is not None else []
                if upper is not None:
                    cond += " AND id <= ?"
                    args.append(upper)
                n = src.execute(f"INSERT INTO x.spots SELECT {_select('spots', 'main.spots')} FROM main.spots "
                                f"WHERE {cond} ORDER BY id", args).rowcount
                done += max(n, 0)
                self._set(pct=round(70.0 * done / max(total, 1), 1),
                          phase=(N_("Database lezen: {n} van {total} spots"), {"n": done, "total": total}))
                if upper is None:
                    break
                last = upper
            counts["spots"] = done
            settings_rows = src.execute("SELECT key, value FROM main.settings").fetchall()
            keep = {k for k in DEFAULT_SETTINGS if k not in DEVICE_SETTINGS and k not in IDENTITY_SETTINGS}
            src.executemany("INSERT INTO x.settings(key, value) VALUES (?, ?)",
                            [(k, v) for k, v in settings_rows if k in keep])
            for t in ("spot_keys", "withdrawn", "blocked", "comments", "comment_scans", "downloads", "sync_state",
                      "own_spots", "filters", "filter_folders"):
                if t not in tables:
                    continue
                where = f" WHERE grp IN ({','.join('?' * len(SYNC_KEYS))})" if t == "sync_state" else ""
                extra = {"spotter": f"CASE WHEN IFNULL(spotter, '') = '' THEN {_sql_text(sid)} "
                                    "ELSE CAST(spotter AS TEXT) END"} if t == "own_spots" else None
                src.execute(f"INSERT INTO x.{t} SELECT {_select(t, 'main.' + t, extra)} FROM main.{t}{where}",
                            SYNC_KEYS if t == "sync_state" else ())
            for k in DATA_RUNTIME:
                row = src.execute("SELECT value FROM main.runtime WHERE key = ?", (k,)).fetchone()
                if row:
                    src.execute("INSERT INTO x.state(key, value) VALUES (?, ?)", (k, row[0]))
            src.execute("INSERT INTO x.state(key, value) VALUES (?, ?)",
                        (LISTS_STATE, json.dumps(extlists.export_state(src))))
            for t in tables:
                counts[t] = src.execute(f"SELECT COUNT(*) FROM x.{t}").fetchone()[0]
            newest, oldest = src.execute("SELECT MAX(stamp), MIN(stamp) FROM main.spots").fetchone()
            hidden = src.execute("SELECT COUNT(*) FROM main.spots WHERE hidden & 4").fetchone()[0]
            schema = src.execute("PRAGMA main.user_version").fetchone()[0]
            src.commit()
            src.execute("DETACH DATABASE x")
        except BaseException:
            src.close()
            _unlink(tmp)
            raise
        src.close()
        s = self.db.settings()
        manifest = {
            "format": DB_FORMAT, "version": DB_FORMAT_VERSION, "app_version": _app_version(),
            "schema": schema, "created": int(time.time()), "counts": counts,
            "newest": newest or 0, "oldest": oldest or 0, "withdrawn_hidden": hidden,
            "server": {"host": _norm_host(s.get("nntp_host")), "port": int(s.get("nntp_port") or 0),
                       "ssl": bool(s.get("nntp_ssl"))},
            "history": history, "identity": bool(key), "spotter_id": sid,
        }
        name = time.strftime("Spotvervanger-database-%Y%m%d-%H%M.zip")
        out = folder / (name + ".part")
        try:
            size = tmp.stat().st_size
            h = hashlib.sha256()
            done = 0
            with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as z:
                with open(tmp, "rb") as f, z.open(MEMBER_DB, "w", force_zip64=True) as w:
                    while chunk := f.read(1 << 20):
                        self._check_cancel()
                        h.update(chunk)
                        w.write(chunk)
                        done += len(chunk)
                        self._set(pct=70.0 + round(29.0 * done / max(size, 1), 1),
                                  phase=(N_("Inpakken: {pct}%"), {"pct": 100.0 * done / max(size, 1)}))
                manifest.update(db_size=size, db_sha256=h.hexdigest())
                if key:
                    s = self.db.settings()
                    own = [{**r, "spotter": r["spotter"] or sid}
                           for r in self._own_rows(int(time.time()) - spotnet.WITHDRAW_DAYS * 86400)]
                    payload = identity_payload(key, {k: s.get(k) or "" for k in IDENTITY_SETTINGS},
                                               [r for r in own if r["spotter"] == sid])
                    z.writestr(MEMBER_ID, seal_identity(payload, password, context=manifest["db_sha256"]))
                z.writestr(MEMBER_MANIFEST, json.dumps(manifest, indent=1))
            os.replace(out, folder / name)
        except BaseException:
            _unlink(out)
            raise
        finally:
            _unlink(tmp)
        log.info("Database geëxporteerd: %s (%s spots, %s)", name, counts["spots"], _gb((folder / name).stat().st_size))
        return {"name": name, "size": (folder / name).stat().st_size, "counts": counts, "identity": bool(key)}

    # --- database importeren ---
    def upload_path(self) -> Path:
        """Waar een geüpload bestand komt; een vorig geüpload bestand gaat weg."""
        if self.busy():
            raise TransferError(N_("Er loopt al een export of import; wacht tot die klaar is"), 409)
        if self.pending():
            raise TransferError(N_("Er staat al een geïmporteerde database klaar. Start Spotvervanger opnieuw, of "
                                   "annuleer die eerst."), 409)
        folder = self.dir / "import"
        folder.mkdir(parents=True, exist_ok=True)
        keep_private(self.dir)
        for p in folder.glob("*"):
            _unlink(p)
        self.checked = None
        return folder / "upload.zip"

    def free_space(self) -> int:
        self.dir.mkdir(parents=True, exist_ok=True)
        keep_private(self.dir)  # exports en een klaargezette import: alleen voor de eigen gebruiker
        return _free(self.dir)

    def start_check(self, upload: Path) -> None:
        self._run("check", self._check, upload)

    def _check(self, upload: Path) -> dict:
        self._set(phase=(N_("Bestand controleren…"), {}), pct=0.0)
        try:
            z = zipfile.ZipFile(upload)
        except (zipfile.BadZipFile, OSError):
            raise TransferError(N_("Dit is geen database-export van Spotvervanger")) from None
        with z:
            names = set(z.namelist())
            if MEMBER_MANIFEST not in names or MEMBER_DB not in names:
                raise TransferError(N_("Dit is geen database-export van Spotvervanger"))
            if z.getinfo(MEMBER_MANIFEST).file_size > MAX_MANIFEST:
                raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
            try:
                m = json.loads(z.read(MEMBER_MANIFEST).decode("utf-8"))
                version, schema = int(m["version"]), int(m["schema"])
                db_size, sha = int(m["db_size"]), str(m["db_sha256"])
            except (KeyError, TypeError, ValueError, UnicodeDecodeError, zipfile.BadZipFile):
                raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger")) from None
            if not isinstance(m, dict) or m.get("format") != DB_FORMAT:
                raise TransferError(N_("Dit is geen database-export van Spotvervanger"))
            if version > DB_FORMAT_VERSION or schema > SCHEMA_VERSION:
                raise TransferError(N_("Dit bestand komt van een nieuwere versie van Spotvervanger ({v}). Werk eerst "
                                       "bij."), v=str(m.get("app_version") or "?")[:20])
            info = z.getinfo(MEMBER_DB)
            if info.file_size != db_size or not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
            # Uitpakken (database.sqlite), straks nog een keer zo groot voor de nieuwe database en de zoekindex
            need = db_size * 3 + (500 << 20)
            if _free(self.dir) < need:
                raise TransferError(N_("Te weinig vrije schijfruimte om te importeren: er is ongeveer {size} nodig"),
                                    size=_gb(need))
            check = self.dir / "import" / "check.sqlite"
            h, done = hashlib.sha256(), 0
            try:
                with z.open(info) as r, open(check, "wb") as w:  # zipfile controleert ook de CRC
                    while chunk := r.read(1 << 20):
                        self._check_cancel()
                        done += len(chunk)
                        if done > db_size:
                            raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van "
                                                   "Spotvervanger"))
                        h.update(chunk)
                        w.write(chunk)
                        self._set(pct=round(60.0 * done / max(db_size, 1), 1),
                                  phase=(N_("Uitpakken: {pct}%"), {"pct": 100.0 * done / max(db_size, 1)}))
            except (zipfile.BadZipFile, OSError, EOFError) as e:
                raise TransferError(N_("Het bestand is beschadigd: {err}"), err=str(e)[:200]) from None
            if done != db_size or h.hexdigest() != sha:
                raise TransferError(N_("Het bestand is beschadigd: de controle (SHA-256) klopt niet"))
            identity = None
            if MEMBER_ID in names:
                if z.getinfo(MEMBER_ID).file_size > MAX_SEALED * 2:
                    raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
                identity = z.read(MEMBER_ID).decode("utf-8", "replace")
                identity_head(identity)  # leesbare kop: klopt het formaat?
                (self.dir / "import" / "identity.json").write_text(identity, encoding="utf-8")
        self._set(phase=(N_("Database nakijken…"), {}), pct=65.0)
        counts = self._inspect(check)
        self._check_cancel()
        upload.unlink(missing_ok=True)  # alleen database.sqlite is nog nodig
        s = self.db.settings()
        server = m.get("server") if isinstance(m.get("server"), dict) else {}
        host = _norm_host(server.get("host"))
        configured = bool(s.get("nntp_user"))
        same = bool(host) and (not configured or _norm_host(s.get("nntp_host")) == host)
        cur = spotter_of(self.svc.current_key())
        file_id = str(m.get("spotter_id") or "")[:20] if identity else ""
        result = {
            "created": int(m.get("created") or 0), "app_version": str(m.get("app_version") or "")[:20],
            "counts": counts, "newest": int(m.get("newest") or 0), "oldest": int(m.get("oldest") or 0),
            "server": host[:255], "same_server": same, "configured": configured, "history": "downloads" in counts,
            "port": _port(server.get("port")), "ssl": bool(server.get("ssl", True)),
            "identity": bool(identity), "identity_id": file_id, "current_id": cur, "sha256": sha,
        }
        self.checked = result
        return result

    def _inspect(self, path: Path) -> dict:
        """Een geüploade database: heel (quick_check), alleen bekende tabellen met de juiste kolommen, en
        verder niets (geen views, triggers of indexen). Geeft het aantal rijen per tabel."""
        try:
            c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        except sqlite3.Error as e:
            raise TransferError(N_("Het bestand is beschadigd: {err}"), err=str(e)[:200]) from None
        try:
            _defensive(c)
            try:
                objects = c.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
                quick = c.execute("PRAGMA quick_check").fetchall()
            except sqlite3.DatabaseError as e:
                raise TransferError(N_("Het bestand is beschadigd: {err}"), err=str(e)[:200]) from None
            if [r[0] for r in quick] != ["ok"]:
                raise TransferError(N_("Het bestand is beschadigd: de database is niet in orde"))
            names = set()
            for typ, name, sql in objects:
                if typ != "table" or not _known_table(name, sql):
                    raise TransferError(N_("Deze database is niet door Spotvervanger geëxporteerd (onbekend onderdeel: "
                                           "{name})"), name=str(name)[:60])
                names.add(name)
            if not set(REQUIRED) <= names:
                raise TransferError(N_("Het bestand is beschadigd of geen exportbestand van Spotvervanger"))
            counts = {}
            for t in sorted(names):
                counts[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            return counts
        finally:
            c.close()

    def start_import(self, backup: bool = False, use_identity: bool = False, password: str = "",
                     replace: bool = False, use_server: bool = False) -> None:
        checked = self.checked
        check = self.dir / "import" / "check.sqlite"
        if not checked or not check.is_file():
            raise TransferError(N_("Kies eerst een bestand en laat het controleren"), 409)
        ident = None
        if use_identity:
            if not checked.get("identity"):
                raise TransferError(N_("In dit bestand zit geen spotteridentiteit"))
            text = (self.dir / "import" / "identity.json").read_text(encoding="utf-8")
            ident = open_identity(text, password, context=checked["sha256"])
            cur = checked.get("current_id") or ""
            if cur and cur != ident["spotter_id"] and not replace:
                raise NeedConfirm(N_("Op dit apparaat staat al een andere spotteridentiteit (spotter-ID {current}). "
                                     "Die wordt vervangen door {new}."), 409, current=cur, new=ident["spotter_id"])
        self._run("import", self._build, check, bool(backup), ident, bool(use_server))

    def _build(self, check: Path, backup: bool, ident: dict | None, use_server: bool = False) -> dict:
        checked = self.checked or {}
        ready = check.with_name("ready.sqlite")
        _unlink(ready)
        self._set(phase=(N_("Nieuwe database opbouwen…"), {}), pct=0.0)
        new = DB(ready, cache_mb=CACHE_MB_BULK)  # het schema van deze versie, met triggers voor tellers, series en zoekindex
        c = new.conn()
        try:
            c.execute("PRAGMA synchronous = OFF")
            _defensive(c)
            c.execute("ATTACH DATABASE ? AS imp", (str(check),))
            have = {r[0] for r in c.execute("SELECT name FROM imp.sqlite_master WHERE type = 'table'")}
            if "spot_keys" in have:  # eerst de sleutels: de spots verwijzen ernaar
                with c:
                    _import_keys(c)
            # Spotteridentiteit: alleen met een sleutel die er (nagerekend) is; anders later opnieuw nakijken.
            # Verborgen omdat de spotter geblokkeerd is: volgt uit de geblokkeerde sleutels, niet uit het bestand.
            if "key_id" in {r[1] for r in c.execute("PRAGMA imp.table_info(spots)")}:
                known = "CAST(key_id AS INTEGER) IN (SELECT id FROM main.spot_keys)"
                id_cols = {"key_id": f"CASE WHEN {known} THEN CAST(key_id AS INTEGER) END",
                         "sig": f"CASE WHEN key_id IS NULL OR {known} THEN (CASE WHEN CAST(sig AS INTEGER) BETWEEN 0 AND 3 "
                                "THEN CAST(sig AS INTEGER) ELSE 0 END) ELSE 0 END",
                         "hidden": f"(IFNULL(CAST(hidden AS INTEGER), 0) & {HIDE_MASK & ~OWN_HIDE}) | CASE WHEN "
                                   "CAST(key_id AS INTEGER) IN (SELECT id FROM main.spot_keys WHERE blocked != 0) "
                                   f"THEN {HIDE_KEY} ELSE 0 END"}
            else:
                id_cols = {"key_id": "NULL", "sig": "0",
                         "hidden": f"IFNULL(CAST(hidden AS INTEGER), 0) & {HIDE_MASK & ~OWN_HIDE}"}
            # Sinds 9.6.4: de twee kolommen met JSON alleen als het JSON is; anders leeg. De app zoekt erin (filters op
            # subcategorie), en dat mag niet stuklopen op wat er in een bestand staat. Bij het lezen worden ze nog
            # een keer nagekeken (db.row_to_dict).
            for col in ("subcats", "rel"):
                id_cols[col] = f"CASE WHEN json_valid({col}) THEN CAST({col} AS TEXT) ELSE '{{}}' END"
            total = c.execute("SELECT COUNT(*) FROM imp.spots").fetchone()[0]
            done, last = 0, None
            while True:
                self._check_cancel()
                row = c.execute("SELECT id FROM imp.spots WHERE id > ? ORDER BY id LIMIT 1 OFFSET ?",
                                (last if last is not None else -(1 << 63), CHUNK_ROWS - 1)).fetchone()
                upper = row[0] if row else None
                cond = "CAST(id AS INTEGER) > ?" if last is not None else "1"
                args: list = [last] if last is not None else []
                if upper is not None:
                    cond += " AND CAST(id AS INTEGER) <= ?"
                    args.append(upper)
                with c:
                    n = c.execute(f"INSERT OR IGNORE INTO main.spots({_columns('spots')}) "
                                  f"SELECT {_select('spots', 'imp.spots', id_cols)} "
                                  f"FROM imp.spots WHERE typeof(id) = 'integer' AND {cond} "
                                  "AND messageid IS NOT NULL AND title IS NOT NULL ORDER BY id", args).rowcount
                done += max(n, 0)
                self._set(pct=round(90.0 * done / max(total, 1), 1),
                          phase=(N_("Nieuwe database opbouwen: {n} van {total} spots"), {"n": done, "total": total}))
                if upper is None:
                    break
                last = upper
            self._check_cancel()
            self._set(phase=(N_("Afronden…"), {}), pct=92.0)
            live = self.db.conn()
            with c:
                for t in ("withdrawn", "blocked", "comments", "comment_scans", "downloads"):
                    if t in have:
                        c.execute(f"INSERT OR IGNORE INTO main.{t}({_columns(t)}) SELECT {_select(t, 'imp.' + t)} "
                                  f"FROM imp.{t}")
                # Voorkeuren uit het bestand; wat bij dit apparaat hoort, van dit apparaat
                prefs = parse_settings(c.execute("SELECT CAST(key AS TEXT), CAST(value AS TEXT) FROM imp.settings "
                                                 "WHERE length(value) <= ?", (MAX_SETTING,)))
                mine = self.db.settings()
                values = {k: v for k, v in _clean_prefs(prefs).items()
                          if k not in DEVICE_SETTINGS and k not in IDENTITY_SETTINGS}
                values.update({k: mine[k] for k in DEVICE_SETTINGS})
                server = checked.get("server") or ""
                same_server = bool(checked.get("same_server"))
                if not checked.get("configured") and server:
                    # Nog niets ingesteld op dit apparaat: dezelfde Usenet-server als het andere apparaat (zonder
                    # gebruikersnaam en wachtwoord), zodat het ophalen aansluit op de geïmporteerde spots. Sinds
                    # 9.6.4 alleen als je dat bij het importeren hebt aangevinkt: het adres komt uit het bestand.
                    if use_server:
                        values.update(nntp_host=server, nntp_port=checked.get("port") or mine["nntp_port"],
                                      nntp_ssl=bool(checked.get("ssl", mine["nntp_ssl"])))
                    else:
                        same_server = False
                for k, v in values.items():
                    c.execute("INSERT OR REPLACE INTO main.settings(key, value) VALUES (?, ?)", (k, json.dumps(v)))
                if same_server and "sync_state" in have:
                    # Waar het ophalen gebleven was: alleen bij dezelfde server (artikelnummers verschillen per server)
                    c.execute(f"INSERT OR REPLACE INTO main.sync_state(grp, last) SELECT {_select('sync_state', 'imp.sync_state')} "
                              f"FROM imp.sync_state WHERE grp IN ({','.join('?' * len(SYNC_KEYS))})", SYNC_KEYS)
                for k in DATA_RUNTIME:
                    row = c.execute("SELECT CAST(value AS TEXT) FROM imp.state WHERE key = ?", (k,)).fetchone()
                    if row and row[0]:
                        c.execute("INSERT OR REPLACE INTO main.runtime(key, value) VALUES (?, ?)", (k, row[0]))
                # Externe lijsten en wie je vertrouwt: uit het bestand, of (van een oudere versie) van dit apparaat. Wat
                # erdoor verborgen wordt, volgt na de herstart: de lijsten worden dan opnieuw opgehaald.
                here = extlists.export_state(live)
                row = c.execute("SELECT CAST(value AS TEXT) FROM imp.state WHERE key = ? AND length(value) <= ?",
                                (LISTS_STATE, MAX_LISTS_STATE)).fetchone()
                try:
                    extlists.import_state(c, json.loads(row[0]) if row else here, here)
                except (ValueError, RecursionError):
                    extlists.import_state(c, here, here)
                c.execute("INSERT OR REPLACE INTO main.runtime(key, value) VALUES (?, '{\"from\": 0}')", (LISTS_TODO,))
                for k in DEVICE_RUNTIME:
                    row = live.execute("SELECT value FROM runtime WHERE key = ?", (k,)).fetchone()
                    if row:
                        c.execute("INSERT OR REPLACE INTO main.runtime(key, value) VALUES (?, ?)", (k, row[0]))
                if ident:
                    file_own = []
                    if "own_spots" in have:
                        file_own = [dict(zip(_OWN_FIELDS, r)) for r in c.execute(
                            f"SELECT {_select('own_spots', 'imp.own_spots')} FROM imp.own_spots")]
                    self._install_identity(c, ident, "", _clean_own(file_own))
                else:
                    # De spotteridentiteit van dit apparaat blijft: sleutel, namen en eigen spots
                    row = live.execute("SELECT value FROM runtime WHERE key = 'comment_key'").fetchone()
                    if row:
                        c.execute("INSERT OR REPLACE INTO main.runtime(key, value) VALUES ('comment_key', ?)", (row[0],))
                    for k in IDENTITY_SETTINGS:
                        if mine.get(k):
                            c.execute("INSERT OR REPLACE INTO main.settings(key, value) VALUES (?, ?)",
                                      (k, json.dumps(mine[k])))
                    sid = spotter_of(self.svc.current_key())
                    own = [{**r, "spotter": r["spotter"] or sid} for r in self._own_rows()]
                    c.executemany(f"INSERT OR IGNORE INTO main.own_spots({_columns('own_spots')}) VALUES "
                                  f"({','.join('?' * len(_OWN_FIELDS))})", [[r[f] for f in _OWN_FIELDS] for r in own])
                # Mijn filters (en sinds 9.6 hun mappen): die uit het bestand (elk opnieuw nagekeken), of anders
                # die van dit apparaat
                rows, folders = [], []
                if "filters" in have:
                    folder = ("CAST(folder AS INTEGER)" if "folder" in
                              {r[1] for r in c.execute("PRAGMA imp.table_info(filters)")} else "NULL")
                    rows = c.execute(f"SELECT CAST(name AS TEXT), CAST(icon AS TEXT), CAST(spec AS TEXT), "
                                     f"IFNULL(CAST(show_new AS INTEGER), 1), {folder} FROM imp.filters "
                                     "ORDER BY CAST(pos AS INTEGER), CAST(id AS INTEGER)").fetchall()
                    if "filter_folders" in have:
                        folders = c.execute("SELECT CAST(id AS INTEGER), CAST(name AS TEXT), CAST(icon AS TEXT) "
                                            "FROM imp.filter_folders ORDER BY CAST(pos AS INTEGER), "
                                            "CAST(id AS INTEGER)").fetchall()
                if not rows:
                    rows = live.execute("SELECT name, icon, spec, show_new, folder FROM filters "
                                        "ORDER BY pos, id").fetchall()
                    folders = live.execute("SELECT id, name, icon FROM filter_folders ORDER BY pos, id").fetchall()
                self._import_filters(new, rows, folders)
            spots = c.execute("SELECT COUNT(*) FROM main.spots").fetchone()[0]
            c.execute("DETACH DATABASE imp")
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except BaseException:
            new.close()
            _unlink(ready)
            raise
        new.close()
        self._check_cancel()
        info = {"created": int(time.time()), "spots": spots, "backup": bool(backup), "identity": bool(ident),
                "spotter_id": ident["spotter_id"] if ident else ""}
        (self.dir / "pending.json").write_text(json.dumps(info), encoding="utf-8")
        _unlink(check)
        log.info("Database klaargezet om te importeren: %s spots%s", spots,
                 " (met spotteridentiteit)" if ident else "")
        if self.restart:
            self._set(phase=(N_("Spotvervanger start opnieuw…"), {}), pct=100.0)
            threading.Timer(1.0, self._restart_now).start()
        return {**info, "restart": bool(self.restart)}

    @staticmethod
    def _import_filters(new: DB, rows: list, folders: list = ()) -> int:
        """Filters (en hun mappen) in de nieuwe database: alleen wat clean_filter en clean_folder goedkeuren (een
        kapot filter valt weg; een filter in een kapotte of onbekende map komt zonder map)."""
        ids: dict[int, int] = {}
        for fid, name, icon in list(folders)[:myfilters.MAX_FOLDERS]:
            try:
                ids[fid] = new.add_folder(myfilters.clean_folder({"name": name or "", "icon": icon or ""}),
                                          commit=False)
            except (ValueError, TypeError):
                log.warning("Map %r niet geïmporteerd: klopt niet", str(name)[:40])
        n = 0
        for name, icon, spec, show_new, folder in rows[:myfilters.MAX_FILTERS]:
            try:
                f = myfilters.clean_filter({"name": name or "", "icon": icon or "", "show_new": bool(show_new),
                                            "spec": json.loads(spec or "{}")})
            except (ValueError, TypeError):  # ook FilterError
                log.warning("Filter %r niet geïmporteerd: klopt niet", str(name)[:40])
                continue
            new.add_filter(f, commit=False, folder=ids.get(folder))
            n += 1
        return n

    def _restart_now(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            keep_private(self.dir)
            (self.dir / "restart.flag").write_text("import", encoding="utf-8")
        except OSError:
            pass
        if self.restart:
            self.restart()


def _port(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if 0 < n < 65536 else 0


def _sql_text(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"
