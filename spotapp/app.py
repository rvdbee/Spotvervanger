"""Web-interface en API."""
from __future__ import annotations

import base64
import binascii
import functools
import inspect
import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import threading
import time
import unicodedata
from urllib.parse import quote, urlsplit
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import auth as authmod
from . import downloader as dl
from . import i18n, runtime, spotnet, winshortcut, wintray
from .assets import Assets, Static
from .auth import COOKIE, IDLE_CHOICES, SESSION_DAYS, Auth, AuthError
from .compress import Compress
from .db import DB, DEFAULT_SETTINGS, SECRET_KEYS, SearchError, sort_rows
from .descindex import DescIndexer, norm_connections, norm_days
from .extlists import ExtLists, ListError
from . import filterimport
from . import filters as myfilters
from . import newznab
from .i18n import N_, tr, tr_msg
from .nntp import NNTPError, login_tip
from .nzbfolder import NzbFolder, clean_subdir
from .nzbget import clean_url as nzbget_url, split_login
from .releases import quality_label
from . import sabembed
from .sabembed import SabEmbed
from .series import group_variants, build_show, all_seasons_plan, season_suggestion, ep_label
from .service import SpotService, post_host
from .spotnet import CATEGORY_LABELS, SPOT_GROUP, genre_of
from .transfer import NeedConfirm, Transfer, TransferError, apply_pending
from .update import RESTART_CODE, Layout, UpdateError, Updater

log = logging.getLogger("spotapp")
STATIC = Path(__file__).parent / "static"
MASK = "••••••••"
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Zonder inloggen bereikbaar, ook als er een wachtwoord gevraagd wordt: de inlogpagina met wat die nodig heeft
# (vaste bestanden uit /static, de vertalingen) en inloggen zelf. Al het andere vraagt dan een geldige sessie.
PUBLIC = {("GET", "/login"), ("GET", "/api/auth"), ("POST", "/api/login"), ("POST", "/api/logout"),
          ("GET", "/api/lang"), ("POST", "/api/auth/setup"), ("GET", "/healthz")}
# Bij elk antwoord: geen scripts of stijlen van buiten, niet in een frame van een andere site, geen
# Referer naar buiten, en andere sites kunnen niets van de app insluiten (afbeeldingen, JSON).
# De Content-Security-Policy hangt af van de instelling voor afbeeldingen (zie content_security_policy).
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


# Afbeeldingen bij spots (Instellingen): alle, alleen van Usenet, of geen. Een plaatje op een andere website
# haalt de browser daar zelf op, en die website ziet dan je IP-adres en welke spot je opent. Een plaatje van
# Usenet haalt de app via je eigen provider.
IMAGE_MODES = ("all", "usenet", "none")


def nzb_headers(title: str) -> dict:
    """Content-Disposition voor een NZB, met de titel van de spot als bestandsnaam: alleen letters, cijfers en
    " .-_". Een header mag alleen latin-1 bevatten; een titel in een ander schrift (Cyrillisch, Chinees) gaat
    daarom mee als filename* (RFC 6266), met een eenvoudige naam ernaast voor programma's die dat niet kennen."""
    name = "".join(c for c in title if c.isalnum() or c in " .-_")[:150].strip() or "spot"
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").strip() or "spot"
    value = f'attachment; filename="{plain}.nzb"'
    if plain != name:
        value += "; filename*=UTF-8''" + quote(name + ".nzb", safe="")
    return {"Content-Disposition": value}


def image_mode(settings: dict) -> str:
    mode = str(settings.get("images") or "")
    return mode if mode in IMAGE_MODES else DEFAULT_SETTINGS["images"]


def content_security_policy(images: str) -> str:
    """Geen scripts en stijlen van buiten; afbeeldingen van andere websites alleen als die zijn toegestaan.
    Zo laadt de browser bij 'usenet' en 'none' ook geen extern plaatje als er ergens toch een in de pagina komt."""
    img = "'self' data: http: https:" if images == "all" else "'self' data:"
    return (f"default-src 'self'; script-src 'self'; style-src 'self'; img-src {img}; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def _hostname(netloc: str) -> str:
    """'127.0.0.1:8765' -> '127.0.0.1', '[::1]:8765' -> '::1', 'Mijn-PC' -> 'mijn-pc'."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[1:netloc.find("]")] if "]" in netloc else ""
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


@functools.cache
def pc_names() -> frozenset[str]:
    """De namen waaronder deze pc in het thuisnetwerk bekend is: de computernaam, met .local (mDNS) en de
    volledige naam die Windows kent (bijvoorbeeld mijn-pc.fritz.box)."""
    pc = socket.gethostname().lower().rstrip(".")
    short = pc.split(".")[0]
    names = {pc, short, short + ".local"}
    try:
        full = socket.getfqdn(pc).lower().rstrip(".")
        if full.split(".")[0] == short:
            names.add(full)
    except OSError:
        pass
    return frozenset(n for n in names if n and n != ".local")


def host_allowed(netloc: str, extra: set[str] | frozenset[str] = frozenset()) -> bool:
    """De app neemt alleen verzoeken aan die gericht zijn aan een IP-adres, localhost of precies de naam van
    deze pc (plus namen die je met --allow-host toestaat). Een website die je bezoekt kan de app dan niet via
    een eigen domeinnaam die naar jouw pc wijst (DNS-rebinding) uitlezen of bedienen."""
    name = _hostname(netloc).rstrip(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name == "localhost" or name.endswith(".localhost") or name in extra or name in pc_names()


def request_problem(host: str, origin: str | None, method: str,
                    extra: set[str] | frozenset[str] = frozenset(), path: str = "/",
                    fetch_site: str | None = None) -> str | None:
    """Reden om een verzoek te weigeren, of None als het in orde is. Tegen andere websites (CSRF): een
    wijziging (POST e.d.) moet van de app zelf komen (Origin), en de API mag niet door een andere site
    worden aangeroepen of ingesloten (Sec-Fetch-Site, dat browsers zelf meesturen). De pagina zelf mag je
    wel via een link openen."""
    if not host_allowed(host, extra):
        name = _hostname(host)
        name = name if re.fullmatch(r"[a-z0-9.-]{1,100}", name) else tr("naam")
        if runtime.docker():
            return tr("Geweigerd: Spotvervanger werkt alleen via een IP-adres of een naam die je toestaat. Wil je "
                      "hem via '{name}' openen, zet die naam dan in SPOTAPP_ALLOW_HOSTS (docker compose).", name=name)
        return tr("Geweigerd: Spotvervanger werkt alleen via 127.0.0.1, localhost of de naam van deze pc. "
                  "Wil je hem via '{name}' openen, start dan met --allow-host {name}", name=name)
    unsafe = method.upper() in _UNSAFE_METHODS
    if unsafe and origin is not None and urlsplit(origin).netloc.lower() != host.strip().lower():
        return tr("Geweigerd: dit verzoek kwam van een andere website.")
    if (unsafe or path.startswith("/api/")) and (fetch_site or "").lower() in ("cross-site", "same-site"):
        return tr("Geweigerd: dit verzoek kwam van een andere website.")
    return None


def secrets_to_forget(old: dict, new: dict) -> list[str]:
    """Een opgeslagen wachtwoord of API-key gaat alleen naar de server waarvoor hij is ingevuld. Verandert
    die server (of gaat bij Usenet de versleuteling uit), dan moet hij opnieuw worden ingevuld. Zo kan
    niemand die bij de instellingen kan, je wachtwoord naar een eigen server laten sturen."""
    def name(value) -> str:
        return str(value or "").strip().lower().rstrip(".")

    def sab(url) -> tuple:
        u = urlsplit(str(url or "").strip())
        try:
            port = u.port
        except ValueError:
            port = -1
        return u.scheme.lower(), name(u.hostname), port
    out = []
    if (name(old.get("nntp_host")) != name(new.get("nntp_host")) or name(post_host(old)) != name(post_host(new))
            or (bool(old.get("nntp_ssl")) and not bool(new.get("nntp_ssl")))):
        out.append("nntp_pass")
    if sab(old.get("sab_url")) != sab(new.get("sab_url")):
        out.append("sab_apikey")
    if sab(nzbget_url(old.get("nzbget_url"))[0]) != sab(nzbget_url(new.get("nzbget_url"))[0]):
        out.append("nzbget_pass")  # sinds 9.5: het wachtwoord van NZBGet net zo
    return out


def nzbget_login_to_fields(old: dict, clean: dict) -> None:
    """Sinds 9.6.4: staan naam en wachtwoord in het adres van NZBGet getypt (http://naam:wachtwoord@nas:6789), dan
    gaan ze naar hun eigen velden. Het adres staat leesbaar in Instellingen; een wachtwoord hoort daar niet in.
    Net ingetypt: dan gelden ze. Stond het adres er al zo, dan alleen als de eigen velden leeg zijn (pas dan
    gebruikte de app de inlog uit het adres). `clean` is wat er bewaard gaat worden."""
    url = clean.get("nzbget_url", old.get("nzbget_url"))
    bare, user, password = split_login(url)
    if not (user or password):
        return
    clean["nzbget_url"] = bare
    typed_now = str(url) != str(old.get("nzbget_url") or "")
    fields_empty = not (clean.get("nzbget_user", old.get("nzbget_user")) or clean.get("nzbget_pass", old.get("nzbget_pass")))
    if typed_now or fields_empty:
        if user or fields_empty:
            clean["nzbget_user"] = user
        if password or fields_empty:
            clean["nzbget_pass"] = password


def nzb_example() -> str:
    """Een voorbeeld van een map op dit soort computer, voor het veld 'Map voor de NZB-bestanden'."""
    if runtime.windows():
        return "C:\\Downloads\\NZB"
    if runtime.docker():
        return "/nzb"
    try:
        return str(Path.home() / "nzb")
    except (RuntimeError, KeyError, OSError):  # een gebruiker zonder thuismap (een eigen container, een dienst)
        return "/home/naam/nzb"


# Tekstvelden waar bij plakken makkelijk een spatie voor of achter komt (uit een wachtwoordmanager of een mail). De
# server weigert dan de inlog terwijl alles goed lijkt; bij het opslaan gaan die spaties eraf (sinds 9.5).
TRIMMED = ("nntp_host", "nntp_user", "nntp_pass", "nntp_post_host", "sab_url", "sab_apikey", "nzbget_url",
           "nzbget_user", "nzbget_pass", *dl.category_settings(dl.SABNZBD), *dl.category_settings(dl.NZBGET), "nzb_dir")
FORGOTTEN = (  # (instelling, voor het logboek, melding in de interface)
    ("nntp_pass", "Usenet-wachtwoord",
     N_("Je Usenet-wachtwoord is gewist, omdat de server is gewijzigd. Vul het opnieuw in.")),
    ("sab_apikey", "SABnzbd API-key",
     N_("De SABnzbd API-key is gewist, omdat het adres is gewijzigd. Vul hem opnieuw in.")),
    ("nzbget_pass", "NZBGet-wachtwoord",
     N_("Het wachtwoord van NZBGet is gewist, omdat het adres is gewijzigd. Vul het opnieuw in.")),
)


# Nieuwere FastAPI-versies kunnen zelf OpenTelemetry-gegevens bijhouden (verzoeken, foutmeldingen) en, met extra
# pakketten en instellingen op de pc (FASTAPI_OTEL_AUTO_CONFIGURE, OTEL_EXPORTER_*), naar een server sturen.
# Spotvervanger meet en verstuurt nooit iets: altijd uit, wat er ook op de pc is ingesteld of geïnstalleerd.
NO_TELEMETRY = {"tracing": False, "metrics": False, "logs": False, "operation_spans": False,
                "auto_configure": False}


def _fastapi_options() -> dict:
    """Extra opties voor FastAPI(); een oudere versie (vanaf de broncode) kent 'telemetry' nog niet."""
    return {"telemetry": dict(NO_TELEMETRY)} if "telemetry" in inspect.signature(FastAPI).parameters else {}


def fast_json(data) -> Response:
    """JSON zonder FastAPI's trage jsonable_encoder (scheelt tientallen ms bij grote lijsten)."""
    return Response(json.dumps(data, ensure_ascii=False, separators=(",", ":")), media_type="application/json")


def slim(s: dict, prefs=None) -> dict:
    """Compacte weergave van een spot voor de interface; lege velden worden weggelaten."""
    return {k: v for k, v in _slim(s, prefs).items() if v or k in ("messageid", "title")}


def _slim(s: dict, prefs=None) -> dict:
    rel = s.get("rel") or {}
    return {
        "artnum": s.get("artnum", 0), "messageid": s["messageid"], "title": s["title"], "poster": s["poster"],
        "tag": s.get("tag", ""), "comments": s.get("ncomments", 0),
        "category": s["category"], "genre": _genre(s), "size": s.get("size", 0),
        "stamp": s.get("stamp", 0), "name": s.get("name"), "namekey": s.get("namekey"), "year": s.get("year"),
        "kind": s.get("kind"), "season": s.get("season"), "season_end": s.get("season_end"),
        "episode": s.get("episode"), "episode_end": s.get("episode_end"), "is_pack": bool(s.get("is_pack")),
        "quality": quality_label(rel), "resolution": rel.get("resolution", 0), "nlsub": rel.get("nlsub", False),
        "hdr": rel.get("hdr", ""), "codec": rel.get("codec", ""), "source": rel.get("source", ""),
        "is_3d": rel.get("is_3d", False), "dutch": rel.get("dutch", False),
        "downloaded": bool(s.get("downloaded_at")),
        "desc": bool(s.get("via_desc")),  # alleen gevonden in de omschrijving (Ook zoeken in omschrijvingen)
        "ep": ep_label(s.get("season"), s.get("episode"), s.get("episode_end"), s.get("season_end"))
        if s.get("kind") == "serie" else "",
    }


def _genre(s: dict) -> str:
    # Uit de categorie-codes, zodat ook spots van vóór de verbeterde genrenamen goed worden getoond
    if isinstance(s.get("subcats"), dict):
        return genre_of(s.get("hcat") or 0, s["subcats"])
    return s.get("genre", "")


NO_PASSWORD_YET = N_("Op deze Spotvervanger is nog geen wachtwoord ingesteld. Stel er op de pc waar hij draait een "
                     "in bij Instellingen → Beveiliging; daarna kun je hier inloggen.")
NO_PASSWORD_YET_DOCKER = N_("Op deze Spotvervanger is nog geen wachtwoord ingesteld. Open de instellink uit het log "
                            "van de container (docker logs spotvervanger), of stel er een in met: docker exec -it "
                            "spotvervanger spotvervanger --set-password")


# Grenzen aan wat een verzoek mag bevatten (#26), zodat een apparaat in het netwerk (bij --host 0.0.0.0)
# de app niet met enorme verzoeken kan laten vastlopen. Ruim boven wat de interface ooit stuurt.
MAX_BODY = 1 << 20                       # 1 MB voor een gewoon verzoek
MAX_BODY_POST_SPOT = 48 << 20            # eigen spot: NZB tot 32 MB + afbeelding tot 1 MB, in base64
MAX_SEND = 5000                          # spots in één keer naar het downloadprogramma
THEMES = ("auto", "light", "dark")       # Instellingen > Ophalen en weergave > Thema
MAX_UPLOAD = 256 << 30                   # database importeren (zie transfer.py): vooral de vrije schijfruimte telt
BODY_LIMITS = {"/api/own-spots": MAX_BODY_POST_SPOT, "/api/transfer/upload": MAX_UPLOAD,
               "/api/filters/import/preview": 2 << 20}  # filterbestand tot 1 MB, in base64
MAX_COMMENT_IN = 20_000                  # tekens in een reactie vóór het opschonen (daarna hooguit 900)


class BodyLimit:
    """Weigert verzoeken die groter zijn dan MAX_BODY (413), ook zonder Content-Length (chunked)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = BODY_LIMITS.get(scope["path"], MAX_BODY)
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > limit):
            return await self._refuse(send)
        seen, started, refused = 0, False, False

        async def counted():
            nonlocal seen, started, refused
            if refused:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    # Meteen weigeren; voor de app is de verbinding dan weg, zijn antwoord gaat nergens heen
                    refused = True
                    if not started:
                        started = True
                        await self._refuse(send)
                    return {"type": "http.disconnect"}
            return msg

        async def tracked(msg):
            nonlocal started
            if refused:
                return
            started = started or msg["type"] == "http.response.start"
            await send(msg)

        await self.app(scope, counted, tracked)

    @staticmethod
    async def _refuse(send):
        body = tr("Verzoek te groot").encode("utf-8")
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class TrayReq(BaseModel):
    on: bool


class SendReq(BaseModel):
    messageids: list[str]


class SeasonReq(BaseModel):
    namekey: str
    season: int | None = None   # None = alle seizoenen


class PosterReq(BaseModel):
    name: str


class FilterReq(BaseModel):
    name: str = ""
    icon: str = ""
    show_new: bool = True
    spec: dict = {}
    folder: int | None = None   # sinds 9.6: map (id), None = geen map


class FolderReq(BaseModel):
    name: str = ""
    icon: str = ""


class ImportItemsReq(BaseModel):
    items: list = []


class MoveReq(BaseModel):
    step: int = 1


class KeyReq(BaseModel):
    fingerprint: str
    name: str = ""


class CommentReq(BaseModel):
    messageid: str
    body: str
    name: str


class JobReq(BaseModel):
    id: str = Field("", max_length=100)            # het nummer van een download in SABnzbd; leeg = de hele wachtrij


class ClearReq(BaseModel):
    category: str = ""


class ListReq(BaseModel):
    kind: str = Field("", max_length=10)           # black of white
    name: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)


class ListChangeReq(BaseModel):
    enabled: bool | None = None
    name: str | None = Field(None, max_length=200)
    url: str | None = Field(None, max_length=1000)


class ListNoticeReq(BaseModel):
    off: bool = False


class NoticeReq(BaseModel):
    kind: str


class SpotPostReq(BaseModel):
    kind: str
    title: str
    tag: str = ""
    description: str
    website: str = ""
    name: str
    sub: dict[str, int | str | None] = {}
    image: str = ""   # base64
    nzb: str = ""     # base64


class WithdrawReq(BaseModel):
    messageid: str


class ExportReq(BaseModel):
    history: bool = True                           # downloadgeschiedenis meenemen
    password: str = Field("", max_length=4096)     # alleen met spotteridentiteit (versleuteld)


class ImportReq(BaseModel):
    backup: bool = False                           # eerst een reservekopie van de huidige database
    identity: bool = False                         # ook de spotteridentiteit uit het bestand
    password: str = Field("", max_length=4096)
    replace: bool = False                          # een andere identiteit op dit apparaat vervangen (bevestigd)
    server: bool = False                           # het adres van de Usenet-server uit het bestand overnemen (aangevinkt)


class IdentityExportReq(BaseModel):
    password: str = Field("", max_length=4096)


class IdentityImportReq(BaseModel):
    file: str = Field(..., max_length=2 << 20)     # de inhoud van het bestand
    password: str = Field("", max_length=4096)
    replace: bool = False


class LoginReq(BaseModel):
    password: str = Field("", max_length=4096)


class SetupReq(BaseModel):
    """Het eerste wachtwoord via de instellink uit het log (Docker)."""
    token: str = Field("", max_length=200)
    password: str = Field("", max_length=4096)


class AuthSettingsReq(BaseModel):
    """Instellingen > Beveiliging. Alleen wat meegestuurd wordt, verandert."""
    current: str = Field("", max_length=4096)      # huidig wachtwoord (zie Auth.update)
    password: str = Field("", max_length=4096)     # nieuw wachtwoord
    remove: bool = False                           # wachtwoord verwijderen
    ask_local: bool | None = None
    ask_network: bool | None = None
    confirm: bool = False                          # "Ik begrijp het risico" (netwerk zonder wachtwoord)
    idle_min: int | None = None
    https: bool | None = None
    network: bool | None = None                    # ook bereikbaar via het netwerk (na herstart, alleen op de pc)


def sorted_groups(groups: list[dict], sort: str) -> list[dict]:
    """Samengevoegde versies bij een andere volgorde dan nieuwste eerst: op de versie die de lijst toont (de beste),
    niet op de versie die toevallig het eerst kwam. Anders staat bij 'grootste eerst' 17 GB boven 46 GB."""
    if sort == "new" or len(groups) < 2:
        return groups
    pos = {b["messageid"]: i for i, b in enumerate(sort_rows([g["variants"][0] for g in groups], sort))}
    return sorted(groups, key=lambda g: pos[g["variants"][0]["messageid"]])


def _quietly(job, *args):
    """Achtergrondwerk dat de app niet mag onderbreken: een fout gaat naar het logboek, en het werk komt bij de
    volgende start opnieuw aan de beurt."""
    try:
        job(*args)
    except Exception:
        log.exception("Achtergrondtaak mislukt")


def post_kinds() -> list[dict]:
    """Wat je bij een eigen spot kunt kiezen (zie spotnet.POST_KINDS), vertaald voor deze aanvraag.
    Genres op alfabet; de andere lijsten in de volgorde van Spotnet."""
    out = []
    for kind, (_, _, label, fields) in spotnet.POST_KINDS.items():
        rows = []
        for letter, name, options, required, translate in fields:
            opts = [{"value": v, "label": tr(o) if translate else o} for v, o in options.items()]
            if name == "Genre":
                opts.sort(key=lambda o: o["label"].casefold())
            rows.append({"letter": letter, "label": tr(name), "required": required, "options": opts})
        out.append({"kind": kind, "label": tr(label), "fields": rows})
    return out


def _b64(data: str, limit: int) -> bytes:
    """Een bestand uit de interface (base64). Te groot of onleesbaar: ValueError."""
    if len(data) > (limit + 2) // 3 * 4 + 4:
        raise ValueError(N_("Het bestand is te groot"))
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(N_("Het bestand kon niet worden gelezen")) from None


def create_app(db_path: str | None = None, data_dir: str | None = None, service: SpotService | None = None,
               start_scheduler: bool = True, demo: bool = False, layout: Layout | None = None,
               auth: Auth | None = None) -> FastAPI:
    data = Path(data_dir or os.environ.get("SPOTAPP_DATA", Path.cwd() / "data"))
    if not data.exists():  # een map die de app zelf aanmaakt is alleen van de eigen gebruiker; een bestaande blijft zoals hij is
        data.mkdir(parents=True, exist_ok=True)
        runtime.keep_private(data)
    authz = auth or Auth(data)  # wachtwoord en sessies: data/auth.db (zie auth.py)
    apply_pending(data, Path(db_path) if db_path else None)  # klaargezette import inzetten (zie transfer.py)
    db = DB(db_path or data / "spots.db")
    moved: dict = {}
    nzbget_login_to_fields(db.settings(), moved)  # een adres dat een eerdere versie met inlog erin bewaarde
    if moved:
        db.save_settings(moved)
    demo_added = 0
    if demo:
        from .demo import seed
        demo_added = seed(db)
    svc = service or SpotService(db, data / "nzb-cache")
    if demo:
        svc.demo = True  # eigen spots en intrekkingen gaan dan niet naar de server
    upd = Updater(db, layout)
    desc = DescIndexer(db, data, svc)  # zoeken in omschrijvingen: aparte zoekdatabase (zie descindex.py)
    desc.demo = demo
    xfer = Transfer(db, data, svc)     # database en spotteridentiteit overzetten (zie transfer.py)
    emb = SabEmbed(db, data, demo=demo)  # de ingebouwde SABnzbd (sinds 10.0, alleen Windows; zie sabembed.py)
    svc.embedded = emb
    lists = ExtLists(db)               # externe black- en whitelists (sinds 10.1b3, zie extlists.py)
    lists.demo = demo

    @asynccontextmanager
    async def lifespan(_app):
        if start_scheduler:
            threading.Thread(target=svc.drop_old_cache_files, name="cache-opruimen", daemon=True).start()
            # Eenmalig na het bijwerken (sinds 9.6.4): op de achtergrond, de app werkt intussen gewoon
            threading.Thread(target=_quietly, args=(db.rederive, 0.05), name="categorie-bijwerken", daemon=True).start()
            threading.Thread(target=_quietly, args=(db.catch_up, 0.05), name="regels-bijwerken", daemon=True).start()
            svc.start_scheduler()
            desc.start()
            if not demo:
                upd.start()
                lists.start()
            emb.app_started()  # de ingebouwde SABnzbd start mee (op de achtergrond)
        yield
        # Stopt de app alleen om opnieuw te starten (bijwerken, systeemvak), dan draait SABnzbd gewoon door
        emb.app_stopping(restart=getattr(_app.state, "exit_code", 0) == RESTART_CODE)
        upd.stop()
        lists.stop()
        desc.stop()
        svc.stop()
        if runtime.docker():  # in het log van de container: gestopt zonder iets af te breken
            log.info("Spotvervanger is netjes gestopt")

    app = FastAPI(title="Spotnet-vervanger", lifespan=lifespan, **_fastapi_options())
    app.add_middleware(BodyLimit)  # als eerste: binnen 'guard' en 'language', zodat die ook hierbij werken
    app.state.db, app.state.svc, app.state.demo_added, app.state.updater = db, svc, demo_added, upd
    app.state.desc, app.state.auth, app.state.transfer, app.state.sabembed = desc, authz, xfer, emb
    app.state.lists = lists
    # HTTPS en waarop de app luistert: ingevuld door __main__ (zie tlscert.py), voor Instellingen > Beveiliging
    app.state.https = {"on": False}
    app.state.listen = "local"
    app.state.host_arg = False  # gestart met --host: dat gaat voor de instelling 'network'
    # Namen waarmee je de app opent (--allow-host), en de namen voor het certificaat (Docker, zie tlscert.py)
    extra_hosts = {_hostname(h) for h in runtime.env_list("SPOTAPP_ALLOW_HOSTS") + runtime.env_list("SPOTAPP_HTTPS_NAMES")}
    app.state.extra_hosts = extra_hosts  # ook voor de doorverwijzing van http naar https (__main__)
    images = {"v": image_mode(db.settings())}  # bijgewerkt bij het opslaan van de instellingen

    def check_login(request: Request) -> Response | None:
        """Wachtwoord en CSRF (zie auth.py). Bewaart in request.state wie dit is, voor de functies hieronder.
        Geeft een weigering, of None als het verzoek door mag."""
        authz.refresh()
        client = request.client.host if request.client else ""
        here = authmod.from_this_pc(client, request.headers)
        # Het automatisch verversen van de pagina (X-Spotapp-Background) telt niet als gebruik
        sid = authz.session(request.cookies.get(COOKIE), touch=request.headers.get("x-spotapp-background") != "1")
        need = authz.required(here)
        st = request.state
        st.here, st.sid, st.need, st.client = here, sid, need, client
        method, path = request.method.upper(), request.url.path
        if need and not sid and not (path.startswith("/static/") or (method, path) in PUBLIC):
            if not path.startswith("/api/"):
                return RedirectResponse("/login", status_code=303)
            if authz.has_password:
                return JSONResponse({"detail": tr("Log eerst in"), "auth": "login"}, status_code=401)
            return JSONResponse({"detail": tr(NO_PASSWORD_YET_DOCKER if runtime.docker() else NO_PASSWORD_YET),
                                 "auth": "setup"}, status_code=401)
        if method in _UNSAFE_METHODS and not authz.csrf_ok(sid, request.headers.get("x-csrf-token")):
            log.warning("Geweigerd zonder geldig CSRF-token: %s %s", method, path)
            return JSONResponse({"detail": tr("Geweigerd: deze pagina is verouderd. Laad hem opnieuw."),
                                 "auth": "csrf"}, status_code=403)
        return None

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.rstrip("/") == newznab.PATH:
            # Newznab-API (sinds 9.6): Sonarr en dergelijke hebben geen browser, inlogsessie of CSRF-token, en
            # gebruiken vaak een eigen naam (in Docker de naam van de container). Toegang alleen met de eigen
            # API-key, die het antwoord zelf nakijkt; alleen GET (lezen). Een andere website kan zonder die key
            # niets, ook niet via een eigen domeinnaam (DNS-rebinding).
            if request.method.upper() not in ("GET", "HEAD"):
                resp = PlainTextResponse("Method not allowed", status_code=405)
            else:
                resp = await call_next(request)
            for k, v in SECURITY_HEADERS.items():
                resp.headers.setdefault(k, v)
            resp.headers.setdefault("Cache-Control", "no-store")
            return resp
        problem = request_problem(request.headers.get("host", ""), request.headers.get("origin"),
                                  request.method, extra_hosts, request.url.path,
                                  request.headers.get("sec-fetch-site"))
        if problem:
            log.warning("%s (%s %s)", problem, request.method, request.url.path)
            resp = PlainTextResponse(problem, status_code=403)
        else:
            resp = check_login(request) or await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        resp.headers.setdefault("Content-Security-Policy", content_security_policy(images["v"]))
        path = request.url.path
        if path.startswith("/api/"):  # niets uit de app in een cache (behalve wat zelf iets zegt)
            resp.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/static/") and resp.status_code in (200, 304):
            # Script en opmaak (sinds 10.0b3): de pagina vraagt ze met het kenmerk van hun inhoud in het adres
            # (zie assets.py). Klopt dat kenmerk met het bestand van nu, dan hoeft de browser een jaar lang niet
            # eens te vragen of het veranderd is: een ander bestand heeft een ander adres. Zonder (of met een oud)
            # kenmerk blijft het zoals het was: de browser vraagt het na.
            asked = request.query_params.get("v")
            if asked and asked == assets.token(path[len("/static/"):]):
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    # Taal van elk verzoek: de keuze in Instellingen, anders die van de browser (zie i18n.py).
    # Deze middleware staat buiten 'guard', zodat ook een weigering vertaald wordt.
    lang_choice = {"v": str(db.settings().get("language") or "")}

    @app.middleware("http")
    async def language(request: Request, call_next):
        token = i18n.use(i18n.resolve(lang_choice["v"], request.headers.get("accept-language")))
        try:
            return await call_next(request)
        finally:
            i18n.reset(token)

    # Nieuw (dikgedrukt) = alles wat erbij kwam sinds je de vorige keer keek. Dat blijft zo zolang
    # het programma draait, ook als er elk half uur nieuwe bij komen; pas bij opnieuw opstarten
    # schuift het op. 'last_seen' is het hoogste artikelnummer dat de geopende interface heeft gezien.
    if db.count():
        baseline = max(int(db.runtime_get("last_seen") or 0) or db.newest_artnum(),
                       db.artnum_at(int(time.time()) - 31 * 86400))  # hooguit een maand terug
    else:
        baseline = 1 << 62  # lege database (eerste keer): nog niets 'nieuw'
    # 'since' is het moment waarop je voor het laatst keek (sinds 9.6.2): een spot die daarna alsnog binnenkwam
    # met een artikelnummer onder de grens (de server gaf hem eerst niet, zie SpotService._fetch_late) is ook nieuw.
    seen = {"baseline": baseline, "stored": None, "stored_at": 0, "stored_late": (),
            "since": int(db.runtime_get("last_seen_at") or 0)}
    cache: dict = {}

    def late_new() -> tuple:
        """Artikelnummers onder de grens die toch nieuw zijn: alsnog binnengekomen sinds je voor het laatst keek."""
        if seen["baseline"] >= 1 << 62:
            return ()
        try:
            return db.late_since(seen["since"], seen["baseline"])
        except sqlite3.OperationalError:  # database even bezet: dan deze keer zonder
            return ()

    def cached(name: str, fn, late: tuple | None = None, total: int | None = None):
        """Onthoud een uitkomst tot er spots bijkomen (of verdwijnen). `late` en `total` (late_new() en
        db.count()) mag de aanroeper meegeven als hij ze al heeft: de status vraagt ze dan één keer op in plaats
        van voor elk onderdeel opnieuw."""
        late = late_new() if late is None else late
        key = (seen["baseline"], db.count() if total is None else total, late)
        # Eén keer uit de cache lezen: een ander verzoek kan hem op elk moment legen (cache.clear())
        hit = cache.get(name)
        if hit is None or hit[0] != key:
            hit = cache[name] = (key, fn(seen["baseline"], late))
        return hit[1]

    def new_counts() -> dict:
        return cached("counts", db.new_counts)

    @app.exception_handler(SearchError)
    async def search_refused(_request: Request, e: SearchError):
        """Een zoekopdracht met te veel woorden, of een die te lang duurde (zie db.py): een gewone melding."""
        return JSONResponse({"detail": tr(e.text, **{k: (i18n.num(v) if isinstance(v, int) else v)
                                                     for k, v in e.values.items()})}, status_code=400)

    # --- Mijn filters (sinds 9.3b6, zie filters.py) ---
    def filter_error(e: myfilters.FilterError) -> HTTPException:
        return HTTPException(400, tr(str(e), **{k: (i18n.num(v) if isinstance(v, int) else v)
                                                for k, v in e.values.items()}))

    def filter_rows() -> list[dict]:
        """De filters, met hun spec nagekeken (een kapotte spec wordt een leeg filter, de naam blijft)."""
        out = []
        for f in db.list_filters():
            try:
                f["spec"] = myfilters.clean_spec(f["spec"])
            except myfilters.FilterError:
                f["spec"], f["broken"] = dict(myfilters.EMPTY_SPEC), True
            out.append(f)
        return out

    def run_spec(spec: dict, q: str = "", *, days: int | None = None, min_res: int | None = None,
                 nlsub: bool | None = None, hide_dl: bool | None = None, use_desc: bool = False,
                 limit: int = 1000, new_after: int = 0, sort: str = "new", before: int = 0,
                 offset: int = 0, new_also: tuple = ()) -> list[dict]:
        """De lijst voor een filter, eventueel met extra zoekwoorden uit de zoekbalk. Periode, kwaliteit enz.
        komen uit de zijbalk (de interface zet die bij het openen op de waarden van het filter); zonder die
        waarden (tellers, voorbeeld) gelden die van het filter zelf."""
        cat = spec["category"] or None
        words = " ".join(x for x in (spec["q"], q.strip()) if x)
        return db.query_spots(
            cat, words, since_from_days(spec["days"] if days is None else days),
            spec["min_res"] if min_res is None else min_res, spec["nlsub"] if nlsub is None else nlsub,
            spec["hide_dl"] if hide_dl is None else hide_dl, excluded_cats(cat), limit, new_after=new_after,
            desc=desc if use_desc and words and desc.enabled() else None, extra=myfilters.spec_where(spec),
            sort=sort, before=before, offset=offset, new_also=new_also)

    def filter_list(late: tuple | None = None, total: int | None = None) -> list[dict]:
        """Voor de zijbalk: de filters met het aantal nieuwe spots (tot er spots bijkomen of een filter
        verandert onthouden; alleen nieuwe spots tellen is snel, een totaal per filter niet)."""
        def build(baseline: int, late: tuple) -> list[dict]:
            out = []
            for f in filter_rows():
                n = 0
                if f["show_new"] and not f.get("broken"):
                    try:
                        n = len(run_spec(f["spec"], limit=1000, new_after=baseline, new_also=late))
                    except (sqlite3.OperationalError, SearchError) as e:
                        log.warning("Nieuwe spots tellen voor filter %s lukte niet: %s", f["id"], e)
                out.append({**f, "new": n})
            return out
        return cached("filters", build, late, total)

    def remember_seen(newest: int, late: tuple = ()):
        """Onthoudt tot waar de geopende interface de spots heeft gezien, en wanneer. Het moment hooguit eens per
        minuut, behalve als er intussen een laatkomer bij is gekomen (sinds 9.6.4): die verandert het hoogste nummer
        niet, en zou na een herstart binnen die minuut anders nog een keer als nieuw tellen."""
        now = int(time.time())
        if newest and (newest != seen["stored"] or late != seen["stored_late"] or now - seen["stored_at"] >= 60):
            try:
                db.runtime_set("last_seen", newest)
                db.runtime_set("last_seen_at", now)
                seen["stored"], seen["stored_at"], seen["stored_late"] = newest, now, late
            except sqlite3.OperationalError:
                pass  # database even bezet door het ophalen: de volgende keer opnieuw

    @app.middleware("http")
    async def timing(request: Request, call_next):
        t0 = time.perf_counter()
        resp = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000
        resp.headers["Server-Timing"] = f"app;dur={ms:.0f}"
        if (ms > 500 and request.url.path.startswith("/api/") and request.method == "GET"
                and request.url.path not in ("/api/send", "/api/send/season")):
            # Sinds 9.6.4 alleen welke onderdelen er meegingen, niet hun waarde: het logboek gaat weleens mee in een
            # melding, en wat je zocht hoort daar niet in.
            log.warning("Trage aanvraag (%.0f ms): %s?%s", ms, request.url.path, "&".join(dict.fromkeys(request.query_params)))
        return resp


    def since_from_days(days: int) -> int:
        return int(time.time()) - days * 86400 if days else 0

    def excluded_cats(category: str | None) -> list[str]:
        s = db.settings()
        if s.get("hide_erotiek_all"):
            return ["erotiek"]  # nergens tonen, ook niet als iemand de categorie zelf kiest
        if category:
            return []
        return ["erotiek"] if s.get("hide_erotiek") else []

    def busy(e: sqlite3.OperationalError) -> Exception:
        """Database even bezet (het ophalen schrijft net): 503. Andere databasefouten niet verbergen."""
        if "locked" in str(e) or "busy" in str(e):
            return HTTPException(503, tr("Database is even bezet, probeer het zo nog eens ({err})", err=e))
        return e

    assets = Assets(STATIC)

    def page(name: str, request: Request) -> Response:
        """Een pagina uit static, met het CSRF-token erin (een meta-tag, geen inline script).
        De pagina is in het Nederlands geschreven. Alleen in een andere taal blijft hij onzichtbaar
        (i18n-wait) tot de vertalingen er zijn; in het Nederlands staat hij er meteen, met de zoekbalk."""
        html = (STATIC / name).read_text(encoding="utf-8")
        html = html.replace('<meta name="csrf-token" content="">',
                            f'<meta name="csrf-token" content="{authz.csrf(request.state.sid)}">', 1)
        # Script en opmaak met een kenmerk van hun inhoud in het adres: na een update haalt de browser ze
        # opnieuw op in plaats van de bewaarde oude te gebruiken (zie assets.py)
        html = assets.stamp(html).replace('<meta name="app-build" content="">',
                                          f'<meta name="app-build" content="{assets.build()}">', 1)
        if i18n.current() == i18n.BASE:
            html = html.replace('<body class="i18n-wait">', "<body>", 1)
        theme = db.settings().get("theme")
        if theme in ("light", "dark"):  # meteen goed, zonder eerst even de andere kleuren (zie style.css)
            html = html.replace('<html lang="nl">', f'<html lang="nl" data-theme="{theme}">', 1)
        return Response(html, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.get("/")
    def index(request: Request):
        return page("index.html", request)

    # --- inloggen en Instellingen > Beveiliging (zie auth.py) ---
    @app.get("/login")
    def login_page(request: Request):
        if not request.state.need or request.state.sid:  # niet nodig, of al ingelogd
            return RedirectResponse("/", status_code=303)
        return page("login.html", request)

    def failed(e: AuthError) -> JSONResponse:
        headers = {"Retry-After": str(e.wait)} if e.wait else {}
        return JSONResponse({"detail": tr(str(e), n=e.wait), "wait": e.wait}, status_code=e.status, headers=headers)

    def with_cookie(resp: Response, request: Request, token: str | None) -> Response:
        """Het sessiecookie: niet leesbaar voor scripts, niet mee met verzoeken van andere sites, en via HTTPS
        alleen over HTTPS. Zonder token: cookie weghalen."""
        secure = request.url.scheme == "https"
        if token:
            resp.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, path="/", httponly=True, samesite="lax",
                            secure=secure)
        else:
            resp.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=secure)
        return resp

    def auth_view(request: Request, sid: str | None) -> dict:
        st = request.state
        need = authz.required(st.here)
        out = {"required": need, "logged_in": bool(sid), "password": authz.has_password, "here": st.here,
               "csrf": authz.csrf(sid)}
        if runtime.docker():  # alleen in Docker, zodat het antwoord elders precies blijft wat het was
            out["docker"] = True
        if need and not sid:  # niet ingelogd: alleen wat de inlogpagina nodig heeft
            out["wait"] = authz.wait_for(authmod.client_key(st.client, st.here), not st.here)
            if runtime.docker():
                out["setup"] = authz.setup_pending  # er staat een geldige instellink in het log
            return out
        https = app.state.https
        out.update({
            "client": "" if st.here else st.client,
            "ask_local": authz.ask_local, "ask_network": authz.ask_network,
            "idle_min": authz.idle_min, "idle_choices": list(IDLE_CHOICES),
            "https": authz.https, "https_now": request.url.scheme == "https",
            "network": authz.network, "host_arg": app.state.host_arg,
            "can_restart": xfer.restart is not None,  # Nu herstarten (start.bat of het systeemvak start ons opnieuw)
            "https_info": {k: https.get(k) for k in ("on", "fingerprint", "self_made", "until", "error")},
            "sessions": len(authz.sessions),
            "trusted": st.here and not authz.ask_local,  # wijzigen zonder huidig wachtwoord (zie Auth.update)
            "available": authmod.available(), "listen": app.state.listen, "min_len": authmod.MIN_LEN,
        })
        return out

    @app.get("/api/auth")
    def auth_info(request: Request):
        return auth_view(request, request.state.sid)

    @app.post("/api/login")
    def login(req: LoginReq, request: Request):
        st = request.state
        try:
            authz.check(req.password, authmod.client_key(st.client, st.here), network=not st.here)
        except AuthError as e:
            if e.status == 401:
                log.warning("Inloggen mislukt vanaf %s", st.client or "?")
            return failed(e)
        authz.end(request.cookies.get(COOKIE))  # nooit een eerdere sessie verder gebruiken
        token = authz.new_session()
        if not st.here:
            log.info("Ingelogd vanaf %s", st.client or "?")
        return with_cookie(JSONResponse({"ok": True, "csrf": authz.csrf(authz.session(token))}), request, token)

    @app.post("/api/auth/setup")
    def auth_setup(req: SetupReq, request: Request):
        """Docker: het eerste wachtwoord instellen met de code uit de instellink (zie Auth.new_setup_link), en
        meteen ingelogd zijn."""
        if not runtime.docker():
            raise HTTPException(404, tr("Alleen in Docker"))
        st = request.state
        try:
            authz.use_setup_link(req.token, req.password, authmod.client_key(st.client, st.here))
        except AuthError as e:
            if e.status == 403:
                log.warning("Instellink geweigerd vanaf %s", st.client or "?")
            return failed(e)
        log.info("Wachtwoord ingesteld via de instellink, vanaf %s", st.client or "?")
        token = authz.new_session()
        return with_cookie(JSONResponse({"ok": True, "csrf": authz.csrf(authz.session(token))}), request, token)

    @app.get("/healthz")
    def healthz():
        """Voor de healthcheck van Docker (python -m spotapp --healthcheck) en eigen bewaking: zonder inloggen,
        zegt alleen 'ok' (geen versie of andere gegevens)."""
        return PlainTextResponse("ok")

    @app.post("/api/logout")
    def logout(request: Request):
        authz.end(request.cookies.get(COOKIE))
        return with_cookie(JSONResponse({"ok": True, "required": request.state.need}), request, None)

    @app.post("/api/auth/logout-all")
    def logout_all(request: Request):
        """Overal uitloggen: alle sessies, ook deze (bijvoorbeeld na inloggen op een ander apparaat)."""
        authz.end_all()
        log.info("Overal uitgelogd")
        return with_cookie(JSONResponse({"ok": True, "required": request.state.need}), request, None)

    def password_given(password: str, key: str) -> bool:
        """Klopt dit wachtwoord (meegestuurd via het netwerk)? Telt mee als poging, zoals bij inloggen."""
        if not password:
            return False
        try:
            authz.check(password, key, network=True)
        except AuthError:
            return False
        return True

    @app.post("/api/auth/settings")
    def auth_settings(req: AuthSettingsReq, request: Request):
        st = request.state
        changes = {k: v for k, v in req.model_dump(exclude={"current"}).items() if v is not None}
        key = authmod.client_key(st.client, st.here)
        try:
            changed, checked = authz.update(changes, req.current, trusted=st.here and not authz.ask_local, key=key,
                                            network=not st.here, keep=st.sid)
        except AuthError as e:
            return failed(e)
        what = [k for k in ("ask_local", "ask_network", "idle_min", "https", "network") if k in changes]
        what += ["wachtwoord verwijderd"] if req.remove else ["nieuw wachtwoord"] if req.password else []
        log.info("Beveiliging gewijzigd: %s", ", ".join(what) or "niets")  # nooit een waarde
        sid, token = authz.session(request.cookies.get(COOKIE)), None
        if authz.required(st.here) and not sid and authz.has_password:
            # Net zelf een wachtwoordvraag aangezet (of het wachtwoord gewijzigd). Op de pc blijf je ingelogd. Via
            # het netwerk alleen met het juiste wachtwoord in dit verzoek, net als bij inloggen; anders log je
            # daarna gewoon in.
            if st.here or checked or password_given(req.current, key):
                token = authz.new_session()
                sid = authz.session(token)
        out = auth_view(request, sid)
        out["changed"] = changed
        return with_cookie(JSONResponse(out), request, token) if token else JSONResponse(out)

    @app.get("/api/lang")
    def lang():
        """Taal van de interface met de vertalingen erbij (leeg voor Nederlands)."""
        code = i18n.current()
        t = i18n.table(code)
        return {"lang": code, "choice": lang_choice["v"], "languages": i18n.languages(),
                "locale": t.get("_locale", "nl-NL"), "dict": t}

    # Voor Instellingen > Downloadprogramma > NZB opslaan in een map: een voorbeeld van een map op dit soort
    # computer, en in Docker de uitleg dat de map als volume gekoppeld moet zijn.
    platform_hints = {"nzb_example": nzb_example()}
    if runtime.docker():
        platform_hints["docker"] = True
    if emb.available:  # Instellingen > Downloadprogramma biedt dan ook de ingebouwde SABnzbd aan
        platform_hints["sab_embed"] = True

    @app.get("/api/status")
    def status(request: Request):
        s = db.settings()
        late = late_new()
        remember_seen(db.newest_artnum(), late)  # de interface staat open: alles tot hier is gezien
        # De tellers en `late` één keer ophalen en doorgeven (sinds 10.0b3): elk onderdeel hieronder vroeg ze
        # eerder zelf nog eens op, en dit loopt om de paar seconden voor elk open tabblad.
        counts = db.category_counts()
        total = sum(counts.values())
        return {
            "total": total,
            "counts": counts,
            "new_after": seen["baseline"],
            "new_also": list(late),
            "new_counts": cached("counts", db.new_counts, late, total),
            "hidden": cached("hidden", lambda *_: db.hidden_counts()["total"], late, total),
            "labels": CATEGORY_LABELS,
            "sync": svc.sync_status(),
            # Wat er nog ontbreekt (welkomstmelding): Usenet, en wat het gekozen downloadprogramma nodig heeft
            "configured": {"nntp": bool(s["nntp_user"]), "download": dl.configured(s)},
            "download": dl.client_of(s),      # sabnzbd, nzbget of folder: de knoppen en meldingen volgen dit
            **platform_hints,
            "hide_erotiek": s["hide_erotiek"],
            "hide_erotiek_all": s["hide_erotiek_all"],
            "desc_search": desc.enabled(s),  # vinkje "Ook zoeken in omschrijvingen" in de zoekbalk
            # Afbeelding bij het aanwijzen van een titel (sinds 10.0b5, standaard uit): de lijst vraagt dan
            # /api/image voor de titel waar de muis op blijft staan. Met 'Geen afbeeldingen' gebeurt er niets.
            "hover_image": bool(s["hover_image"]) and image_mode(s) != "none",
            "update": upd.brief(),
            # Merkje 'update' bij Downloads in het menu (sinds 10.1): alleen voor wie de ingebouwde SABnzbd mag bijwerken
            "sab_update": emb.update_ready(s) and may_install(request),
            "lists_notice": lists.notice(),  # eenmalige melding: de externe lijsten staan aan (sinds 10.1b3)
            "build": assets.build(),  # kenmerk van pagina, script en opmaak: anders dan in de pagina = herladen
            "login": bool(request.state.sid),  # knop Uitloggen
            "imported": xfer.last_result(),   # na een herstart: de database is geïmporteerd (of niet)
            "filters": filter_list(late, total),  # Mijn filters (zijbalk), met het aantal nieuwe spots
            "folders": db.list_folders(),     # ...en hun mappen (sinds 9.6)
        }

    @app.get("/api/spots")
    def spots(category: str | None = None, q: str = "", days: int = 0, min_res: int = 0,
              nlsub: bool = False, hide_dl: bool = False, group: bool = True, limit: int = 1000,
              only_new: bool = False, desc_q: bool = False, filter: int = 0, spec: str = "",
              sort: str = "new", before: int = 0, offset: int = 0):
        prefs = svc.prefs()
        limit = min(max(limit, 1), 5000)
        if sort not in myfilters.SORTS:
            sort = "new"
        # Verder laden: bij nieuwste eerst vanaf de laatste spot (before), anders met offset
        before, offset = (max(0, before), 0) if sort == "new" else (0, min(max(0, offset), 100_000))
        new_after = seen["baseline"] if only_new else 0
        new_also = late_new() if only_new else ()
        fspec = None
        if filter or spec:
            if filter:
                f = db.get_filter(filter)
                if not f:
                    raise HTTPException(404, tr("Dit filter bestaat niet meer"))
                raw = f["spec"]
            else:
                raw = spec
            try:
                fspec = myfilters.clean_spec(raw)
            except myfilters.FilterError as e:
                raise filter_error(e) from None
        if fspec is not None:
            use_desc = (desc_q or fspec["desc"]) and desc.enabled()
            rows = run_spec(fspec, q, days=days, min_res=min_res, nlsub=nlsub, hide_dl=hide_dl, use_desc=use_desc,
                            limit=limit, new_after=new_after, sort=sort, before=before, offset=offset,
                            new_also=new_also)
            use_desc = use_desc and bool(" ".join((fspec["q"], q)).strip())
        else:
            use_desc = desc_q and bool(q.strip()) and desc.enabled()  # vinkje "Ook zoeken in omschrijvingen"
            rows = db.query_spots(category or None, q, since_from_days(days), min_res, nlsub, hide_dl,
                                  excluded_cats(category), limit, new_after=new_after,
                                  desc=desc if use_desc else None, sort=sort, before=before, offset=offset,
                                  new_also=new_also)
        if not group:
            groups = [{"key": r["messageid"], "variants": [slim(r)], "count": 1,
                       "downloaded": bool(r.get("downloaded_at"))} for r in rows]
        else:
            groups = [{"key": g["key"], "variants": [slim(v) for v in g["variants"]], "count": g["count"],
                       "downloaded": g["downloaded"]} for g in sorted_groups(group_variants(rows, prefs), sort)]
        out = {"groups": groups, "total": len(rows), "limit": limit, "new_after": seen["baseline"]}
        if len(rows) >= limit:  # er is (waarschijnlijk) meer: zo vraagt de interface de volgende bladzijde
            out["next"] = {"before": rows[-1]["id"]} if sort == "new" else {"offset": offset + len(rows)}
        if use_desc:
            st = desc.status()
            out["desc"] = {"complete": st["complete"], "pct": st["pct"], "error": desc.error,
                           "state": st["state"]}
        return fast_json(out)

    @app.get("/api/filters/options")
    def filter_options():
        return myfilters.options()

    @app.get("/api/filters/preview")
    def filter_preview(spec: str = ""):
        """Voor het venster: hoeveel spots het filter nu geeft (tot 1.000) en hoeveel daarvan nieuw zijn."""
        try:
            fs = myfilters.clean_spec(spec or "{}")
        except myfilters.FilterError as e:
            raise filter_error(e) from None
        rows = run_spec(fs, limit=1000)
        fresh = run_spec(fs, limit=1000, new_after=seen["baseline"], new_also=late_new())
        return {"spots": len(rows), "more": len(rows) >= 1000, "new": len(fresh)}

    def saved_filter(req: FilterReq) -> dict:
        try:
            return myfilters.clean_filter(req.model_dump())
        except myfilters.FilterError as e:
            raise filter_error(e) from None

    def filters_changed() -> dict:
        cache.pop("filters", None)
        return {"filters": filter_list(), "folders": db.list_folders()}

    def check_folder(folder: int | None) -> int | None:
        if folder and not any(f["id"] == folder for f in db.list_folders()):
            raise HTTPException(404, tr("Deze map bestaat niet meer"))
        return folder or None

    def room_for(filters_n: int = 0, folders_n: int = 0):
        if filters_n and len(db.list_filters()) + filters_n > myfilters.MAX_FILTERS:
            raise HTTPException(400, tr("Hooguit {n} filters", n=i18n.num(myfilters.MAX_FILTERS)))
        if folders_n and len(db.list_folders()) + folders_n > myfilters.MAX_FOLDERS:
            raise HTTPException(400, tr("Hooguit {n} mappen", n=i18n.num(myfilters.MAX_FOLDERS)))

    @app.post("/api/filters")
    def filter_add(req: FilterReq):
        f = saved_filter(req)
        room_for(1)
        fid = db.add_filter(f, folder=check_folder(req.folder))
        return {"id": fid, **filters_changed()}

    @app.put("/api/filters/{fid}")
    def filter_update(fid: int, req: FilterReq):
        f = saved_filter(req)
        folder = check_folder(req.folder) if "folder" in req.model_fields_set else ...
        if not db.update_filter(fid, f, folder=folder):
            raise HTTPException(404, tr("Dit filter bestaat niet meer"))
        return {"id": fid, **filters_changed()}

    @app.delete("/api/filters/{fid}")
    def filter_delete(fid: int):
        if not db.delete_filter(fid):
            raise HTTPException(404, tr("Dit filter bestaat niet meer"))
        return filters_changed()

    @app.post("/api/filters/{fid}/move")
    def filter_move(fid: int, req: MoveReq):
        if not db.move_filter(fid, req.step):
            raise HTTPException(404, tr("Dit filter bestaat niet meer"))
        return filters_changed()

    # --- mappen voor Mijn filters (sinds 9.6) ---
    def saved_folder(req: FolderReq) -> dict:
        try:
            return myfilters.clean_folder(req.model_dump())
        except myfilters.FilterError as e:
            raise filter_error(e) from None

    @app.post("/api/folders")
    def folder_add(req: FolderReq):
        f = saved_folder(req)
        room_for(folders_n=1)
        return {"id": db.add_folder(f), **filters_changed()}

    @app.put("/api/folders/{fid}")
    def folder_update(fid: int, req: FolderReq):
        if not db.update_folder(fid, saved_folder(req)):
            raise HTTPException(404, tr("Deze map bestaat niet meer"))
        return {"id": fid, **filters_changed()}

    @app.delete("/api/folders/{fid}")
    def folder_delete(fid: int, filters: str = "keep"):
        """filters=keep: de filters erin komen zonder map te staan; filters=delete: die gaan ook weg."""
        if filters not in ("keep", "delete"):
            raise HTTPException(400, tr("Kies wat er met de filters in de map moet gebeuren"))
        n = db.delete_folder(fid, with_filters=filters == "delete")
        if n is None:
            raise HTTPException(404, tr("Deze map bestaat niet meer"))
        return {"filters_in_folder": n, **filters_changed()}

    @app.post("/api/folders/{fid}/move")
    def folder_move(fid: int, req: MoveReq):
        if not db.move_folder(fid, req.step):
            raise HTTPException(404, tr("Deze map bestaat niet meer"))
        return filters_changed()

    @app.get("/api/filters/export")
    def filter_export():
        doc = myfilters.export_doc(filter_rows(), upd.brief().get("version", ""), db.list_folders())
        return Response(json.dumps(doc, ensure_ascii=False, indent=1), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="spotvervanger-filters.json"',
                                 "Cache-Control": "no-store"})

    def add_with_folders(items: list[dict], folders: list[dict]) -> int:
        """Filters toevoegen; een map met dezelfde naam als een bestaande wordt die map (geen dubbele mappen)."""
        ids: list[int | None] = []
        new = [f for f in folders if db.folder_named(f["name"]) is None]
        room_for(len(items), len({f["name"].casefold() for f in new}))
        for f in folders:
            ids.append(db.folder_named(f["name"]) or db.add_folder(f))
        for f in items:
            db.add_filter(f, folder=ids[f["folder"]] if f.get("folder") is not None else None)
        return len(items)

    @app.post("/api/filters/import")
    async def filter_import(request: Request):
        body = await request.body()
        if len(body) > 1 << 20:
            raise HTTPException(400, tr("Dit is geen filterbestand van Spotvervanger"))
        try:
            folders, items = myfilters.import_doc(json.loads(body))
        except ValueError as e:  # ook FilterError
            if isinstance(e, myfilters.FilterError):
                raise filter_error(e) from None
            raise HTTPException(400, tr("Dit is geen filterbestand van Spotvervanger")) from None
        return {"added": add_with_folders(items, folders), **filters_changed()}

    # --- filters overnemen uit Spotweb en Spotnet (sinds 9.6, zie filterimport.py) ---
    @app.post("/api/filters/import/preview")
    async def filter_import_preview(request: Request):
        """Het XML-bestand lezen en per filter laten zien wat er overkomt. Er wordt nog niets toegevoegd."""
        body = await request.body()
        try:
            data = base64.b64decode(json.loads(body)["b64"], validate=True)  # de interface stuurt het bestand zo
        except (ValueError, KeyError, TypeError, binascii.Error):
            raise HTTPException(400, tr("Dit is geen filterbestand van Spotweb of Spotnet")) from None
        try:
            source, items = filterimport.parse(data)
        except filterimport.ImportError_ as e:
            raise HTTPException(400, tr(str(e))) from None

        def text(note) -> str:
            msg, values = note
            return tr(msg, **{k: (tr(v) if k == "cat" else v) for k, v in values.items()})
        out = [{"name": it["name"], "icon": it["icon"], "folder": it["folder"], "show_new": it["show_new"],
                "spec": it["spec"], "on": it["on"], "notes": [text(n) for n in it["notes"]],
                "skip": text(it["skip"]) if it["skip"] else ""} for it in items[:myfilters.MAX_FILTERS]]
        return {"source": source, "items": out, "more": len(items) > myfilters.MAX_FILTERS}

    @app.post("/api/filters/import/apply")
    def filter_import_apply(req: ImportItemsReq):
        """De gekozen voorstellen toevoegen. Elk filter wordt hier opnieuw nagekeken (clean_filter), net als een
        filter dat je zelf maakt; een map heet zoals in Spotweb."""
        if len(req.items) > myfilters.MAX_FILTERS:
            raise HTTPException(400, tr("Hooguit {n} filters", n=i18n.num(myfilters.MAX_FILTERS)))
        folders: list[dict] = []
        items: list[dict] = []
        for raw in req.items:
            if not isinstance(raw, dict):
                raise HTTPException(400, tr("Ongeldig filter"))
            try:
                f = myfilters.clean_filter(raw)
                ref = None
                if raw.get("folder"):
                    folder = myfilters.clean_folder(raw["folder"])
                    ref = next((i for i, x in enumerate(folders) if x["name"].casefold() == folder["name"].casefold()),
                               None)
                    if ref is None:
                        folders.append(folder)
                        ref = len(folders) - 1
            except myfilters.FilterError as e:
                raise filter_error(e) from None
            items.append({**f, "folder": ref})
        return {"added": add_with_folders(items, folders), **filters_changed()}

    @app.get("/api/series")
    def series_list(q: str = "", days: int = 0):
        out = []
        fresh = cached("shows", db.new_show_keys)
        for sh in db.shows_list(q, since_from_days(days)):
            seasons, packs = [], []
            for r in sh["seasons"]:
                season = None if r["season"] == -1 else r["season"]
                if r["is_pack"]:
                    packs.append(ep_label(season, season_end=None if r["season_end"] == -1 else r["season_end"]))
                elif season is not None:
                    seasons.append({"season": season, "label": f"S{season:02d}", "episodes": r["eps"]})
            out.append({"namekey": sh["namekey"], "name": sh["name"], "latest": sh["latest"], "spots": sh["n"],
                        "seasons": seasons, "packs": sorted(set(packs)), "downloaded": sh["downloaded"],
                        "new": sh["namekey"] in fresh})
        return {"shows": out, "new_after": seen["baseline"]}

    @app.get("/api/series/{namekey}")
    def series_detail(namekey: str):
        prefs = svc.prefs()
        sp = db.spots_for_show(namekey)
        if not sp:
            raise HTTPException(404, tr("Serie niet gevonden"))
        show = build_show(sp, prefs, db.downloaded_episodes(namekey))
        for s in show["seasons"]:
            for e in s["episodes"]:
                e["best"] = slim(e["best"], prefs)
                e["variants"] = [slim(v, prefs) for v in e["variants"]]
            s["packs"] = [slim(p, prefs) for p in s["packs"]]
        show["multi_packs"] = [slim(p, prefs) for p in show["multi_packs"]]
        show["all_plan"] = all_seasons_plan(show, prefs)
        show["new_after"] = seen["baseline"]
        return show

    def _suggest(sent: list[str]) -> dict | None:
        prefs = svc.prefs()
        for mid in sent:
            s = db.get_spot(mid)
            if not s or s.get("kind") != "serie" or s.get("is_pack") or s.get("season") is None:
                continue
            show = build_show(db.spots_for_show(s["namekey"]), prefs, db.downloaded_episodes(s["namekey"]))
            downloaded = db.downloaded_ids()
            sug = season_suggestion(show, s["season"], set(sent) | downloaded)
            if sug:
                return sug
        return None

    def _send(mids: list[str], suggest: bool = True) -> dict:
        """suggest=False: geen voorstel voor de rest van het seizoen uitrekenen (een heel seizoen versturen wist het
        toch; bij een serie met één seizoen liep _suggest daarvoor alle afleveringen af)."""
        try:
            res = svc.send(mids)
        except (dl.DownloadError, NNTPError) as e:
            raise HTTPException(400, tr_msg(e))
        for r in res["results"]:
            if r.get("error"):
                r["error"] = tr_msg(r["error"])
        sent = [r["messageid"] for r in res["results"] if r["ok"]]
        res["suggestion"] = _suggest(sent) if suggest and sent else None
        return res

    @app.post("/api/send")
    def send(req: SendReq):
        if not req.messageids:
            raise HTTPException(400, tr("Niets geselecteerd"))
        if len(req.messageids) > MAX_SEND:
            raise HTTPException(400, tr("Te veel spots in één keer: hooguit {n}", n=MAX_SEND))
        return _send(req.messageids)

    @app.post("/api/send/season")
    def send_season(req: SeasonReq):
        prefs = svc.prefs()
        sp = db.spots_for_show(req.namekey)
        if not sp:
            raise HTTPException(404, tr("Serie niet gevonden"))
        show = build_show(sp, prefs, db.downloaded_episodes(req.namekey))
        downloaded = db.downloaded_ids()
        if req.season is None:
            plan = all_seasons_plan(show, prefs)
        else:
            s = next((x for x in show["seasons"] if x["season"] == req.season), None)
            if not s:
                raise HTTPException(404, tr("Seizoen niet gevonden"))
            plan = s["plan"]
        plan = [m for m in plan if m not in downloaded]
        if not plan:
            return {"sent": 0, "failed": 0, "results": [], "message": tr("Alles is al eerder verstuurd")}
        return _send(plan, suggest=False)

    @app.post("/api/sync")
    def sync():
        """De knop Vernieuwen. Met de instelling 'nieuw-markeringen wissen bij Vernieuwen' (sinds 9.5) begint
        'nieuw' hier opnieuw: wat er al stond is niet meer dikgedrukt en de +tellers gaan naar nul; alleen wat
        nu binnenkomt, is nieuw. Het automatische vernieuwen doet dat niet: dan zou je na een middag weg alleen
        het laatste half uur als nieuw zien."""
        s = db.settings()
        if not s.get("nntp_user"):
            raise HTTPException(400, tr("Vul eerst je Usenet-server en inloggegevens in bij Instellingen"))
        if s.get("new_reset_on_refresh"):
            newest = db.newest_artnum()
            if newest:
                seen["baseline"], seen["since"] = newest, int(time.time())
        svc.start_sync()
        return {**svc.sync_status(), "new_after": seen["baseline"]}

    def message_signed(full: spotnet.SpotFull, fingerprint: str) -> int:
        """Sinds 9.6b3: de uitslag van het bericht zelf (spotnet.check_message). De sleutel in het bericht moet die
        van de spot zijn."""
        same = bool(full.key) and spotnet.key_fingerprint(full.key) == fingerprint
        return full.signed if same or full.signed == spotnet.SIG_TODO else spotnet.SIG_INVALID

    @app.get("/api/spot/{messageid:path}")
    def spot_detail(messageid: str):
        s = db.get_spot(messageid)
        if not s:
            raise HTTPException(404, tr("Spot niet gevonden"))
        out = slim(s, svc.prefs())
        out.update(db.spot_identity(s))  # spotter-ID en of de handtekening klopt (sinds 9.3b5)
        if out.get("fingerprint"):       # op welke whitelist hij staat (sinds 10.1b3)
            out["white"] = [tr(name) for name in lists.white_names(out["fingerprint"])]
        # Alle kenmerken die de afzender aanvinkte (sinds 10.1), vertaald voor deze aanvraag. Uit de database: er wordt
        # niets extra voor opgehaald, en ze staan er dus ook als de server het bericht zelf niet (meer) heeft.
        if isinstance(s.get("subcats"), dict):
            out["details"] = [[tr(label), [tr(n) for n in names]]
                              for label, names in spotnet.details_of(s.get("hcat") or 0, s["subcats"])]
        try:
            full = svc.spot_full(messageid)
            if out.get("fingerprint"):  # sinds 9.6b3: ook het bericht zelf nagekeken (spotnet.check_message)
                out["signed"] = message_signed(full, out["fingerprint"])
            web = lambda u: u if (u or "").lower().startswith(("http://", "https://")) else ""  # geen javascript: e.d.
            # nzb (sinds 10.1b3): zit er een NZB bij? Alleen te zeggen als het bericht zelf gelezen is
            out.update(description=full.description, website=web(full.website), image="", nzb=bool(full.nzb_segments))
            if full.image_segments:  # op Usenet: de app haalt hem via de eigen provider
                if images["v"] != "none":
                    out["image"] = f"/api/image/{quote(messageid, safe='')}"
            elif web(full.image_url):  # op een andere website: de browser zou hem daar zelf ophalen
                if images["v"] == "all":
                    out["image"] = web(full.image_url)
                elif images["v"] == "usenet":
                    out["image_external"] = web(full.image_url)  # alleen als link, niet vanzelf laden
        except Exception as e:  # noqa: BLE001
            out["description_error"] = tr_msg(e)
        if demo and out.get("fingerprint"):  # voorbeeldspots staan niet op een server: er valt niets na te kijken
            out.setdefault("signed", out["sig"])
        return out

    @app.get("/api/image/{messageid:path}")
    def image(messageid: str):
        if images["v"] == "none":  # ook niets van Usenet ophalen
            raise HTTPException(404, tr("Afbeeldingen staan uit (Instellingen)"))
        if not db.get_spot(messageid):  # alleen voor spots die we kennen iets van de server halen (#25)
            raise HTTPException(404, tr("Spot niet gevonden"))
        try:
            img = svc.get_image(messageid)
        except Exception as e:  # noqa: BLE001
            log.warning("Afbeelding ophalen mislukt (%s): %s", messageid, e)
            raise HTTPException(502, tr("Afbeelding kon niet worden opgehaald"))
        if not img:
            raise HTTPException(404, tr("Geen afbeelding"))
        data, ctype = img
        return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=604800"})

    @app.get("/api/comments/{messageid:path}")
    def comments(messageid: str):
        """Wat er al bewaard is; vraagt niets aan de server."""
        try:
            return svc.stored_comments(messageid)
        except LookupError as e:
            raise HTTPException(404, tr_msg(e))

    @app.post("/api/comments/{messageid:path}")
    def fetch_comments(messageid: str):
        """Knop "Reacties ophalen": zoekt de reacties op deze ene spot op de server."""
        try:
            return svc.fetch_comments(messageid)
        except LookupError as e:
            raise HTTPException(404, tr_msg(e))
        except Exception as e:  # noqa: BLE001
            log.warning("Reacties ophalen mislukt (%s): %s", messageid, e)
            raise HTTPException(502, tr("Reacties konden niet worden opgehaald: {err}", err=tr_msg(e)))

    @app.post("/api/post-comment")
    def post_comment(req: CommentReq):
        """Een reactie plaatsen (openbaar, en niet meer te verwijderen)."""
        if len(req.body) > MAX_COMMENT_IN:  # niet eerst megabytes opschonen; daarna mag er hooguit 900 over zijn
            raise HTTPException(400, tr("Je reactie is te lang: hooguit {n} tekens", n=spotnet.COMMENT_MAX))
        try:
            return svc.post_comment(req.messageid, req.body, req.name)
        except LookupError as e:
            raise HTTPException(404, tr_msg(e))
        except ValueError as e:  # naam of tekst klopt niet
            raise HTTPException(400, tr_msg(e))
        except sqlite3.OperationalError as e:
            raise busy(e)
        except Exception as e:  # noqa: BLE001
            log.warning("Reactie plaatsen mislukt (%s): %s", req.messageid, e)
            raise HTTPException(502, tr("Reactie plaatsen mislukt: {err}", err=tr_msg(e)))

    # --- eigen spots plaatsen en intrekken (zie SpotService.post_spot) ---
    @app.get("/api/own-spots")
    def own_spots():
        s = db.settings()
        name = s.get("spot_name") or "".join(str(s.get("comment_name") or "").split())[:spotnet.POST_NAME_MAX]
        return {"items": svc.own_spots(), "kinds": post_kinds(), "name": name, "demo": bool(svc.demo),
                "withdraw_days": spotnet.WITHDRAW_DAYS}

    @app.post("/api/own-spots")
    def post_spot(req: SpotPostReq):
        """Een eigen spot plaatsen (openbaar; tot 5 dagen in te trekken)."""
        try:
            image = _b64(req.image, spotnet.POST_IMAGE_MAX) if req.image else b""
            nzb = _b64(req.nzb, spotnet.POST_NZB_MAX) if req.nzb else b""
            return svc.post_spot(req.kind, req.title, req.tag, req.description, req.website, req.name, req.sub,
                                 image, nzb)
        except ValueError as e:  # iets in het formulier klopt niet
            raise HTTPException(400, tr_msg(e))
        except sqlite3.OperationalError as e:
            raise busy(e)
        except Exception as e:  # noqa: BLE001
            log.warning("Spot plaatsen mislukt: %s", e)
            raise HTTPException(502, tr("Spot plaatsen mislukt: {err}", err=tr_msg(e)))

    @app.post("/api/own-spots/withdraw")
    def withdraw_spot(req: WithdrawReq):
        try:
            out = svc.withdraw_spot(req.messageid)
        except LookupError as e:
            raise HTTPException(404, tr_msg(e))
        except ValueError as e:
            raise HTTPException(400, tr_msg(e))
        except sqlite3.OperationalError as e:
            raise busy(e)
        except Exception as e:  # noqa: BLE001
            log.warning("Intrekken mislukt (%s): %s", req.messageid, e)
            raise HTTPException(502, tr("Intrekken mislukt: {err}", err=tr_msg(e)))
        cache.clear()
        return out

    @app.post("/api/purge/comments")
    def purge_comments():
        try:
            return {"deleted": db.purge_comments()}
        except sqlite3.OperationalError as e:
            raise busy(e)

    # --- afzenders blokkeren ---
    @app.get("/api/blocked")
    def blocked_list():
        return {"items": db.blocked_list(), "keys": db.blocked_keys(), "hidden": db.hidden_counts()}

    # --- spotters blokkeren op hun sleutel (sinds 9.3b5) ---
    @app.post("/api/blocked/key")
    def block_key(req: KeyReq):
        fp = req.fingerprint.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", fp):
            raise HTTPException(400, tr("Onbekende spotter"))
        try:
            hidden = db.block_key(fp, req.name.strip()[:80])
        except sqlite3.OperationalError as e:
            raise busy(e)
        if hidden < 0:
            raise HTTPException(404, tr("Onbekende spotter"))
        cache.clear()
        return {"fingerprint": fp, "hidden": hidden}

    @app.post("/api/unblock/key")
    def unblock_key(req: KeyReq):
        try:
            shown = db.unblock_key(req.fingerprint.strip().lower())
        except sqlite3.OperationalError as e:
            raise busy(e)
        cache.clear()
        return {"fingerprint": req.fingerprint.strip().lower(), "shown": shown}

    # --- je eigen whitelist en de externe black- en whitelists (sinds 10.1b3, zie extlists.py) ---
    def trust(req: KeyReq, on: bool) -> dict:
        fp = req.fingerprint.strip().lower()
        try:
            changed = db.trust_key(fp, on) if re.fullmatch(r"[0-9a-f]{64}", fp) else -1
        except sqlite3.OperationalError as e:
            raise busy(e)
        if changed < 0:
            raise HTTPException(404, tr("Onbekende spotter"))
        cache.clear()
        return {"fingerprint": fp, "changed": changed}

    @app.post("/api/trusted")
    def trust_key(req: KeyReq):
        return trust(req, True)

    @app.post("/api/untrust")
    def untrust_key(req: KeyReq):
        return trust(req, False)

    def list_view() -> dict:
        out = lists.view()
        for x in out["lists"]:
            x["name"], x["error"] = tr(x["name"]) if x["builtin"] else x["name"], tr_msg(x["error"])
        return out

    def list_do(action, *args, **kw) -> dict:
        try:
            action(*args, **kw)
        except ListError as e:
            raise HTTPException(400, tr_msg(e))
        except sqlite3.OperationalError as e:
            raise busy(e)
        cache.clear()
        return list_view()

    lists.on_change = cache.clear  # de spots volgden op de achtergrond: tellers en lijst opnieuw

    @app.get("/api/lists")
    def ext_lists():
        return list_view()

    @app.post("/api/lists")
    def ext_list_add(req: ListReq):
        return list_do(lists.add, req.kind, req.name, req.url)

    @app.post("/api/lists/refresh")
    def ext_list_refresh():
        return list_do(lists.refresh)

    @app.post("/api/lists/notice")
    def ext_list_notice(req: ListNoticeReq):
        return list_do(lists.seen, req.off)

    @app.post("/api/lists/{lid:int}")
    def ext_list_change(lid: int, req: ListChangeReq):
        return list_do(lists.change, lid, enabled=req.enabled, name=req.name, url=req.url)

    @app.delete("/api/lists/{lid:int}")
    def ext_list_remove(lid: int):
        return list_do(lists.remove, lid)

    @app.get("/api/lists/{lid:int}/spotters")
    def ext_list_spotters(lid: int):
        try:
            return lists.spotters(lid)
        except ListError as e:
            raise HTTPException(404, tr_msg(e))

    # --- spotteridentiteit van oudere spots aanvullen (sinds 9.3b5, zie SpotService._backfill) ---
    @app.get("/api/identity")
    def identity_status():
        return svc.backfill_status()

    @app.post("/api/identity/pause")
    def identity_pause():
        svc.set_backfill_paused(True)
        return svc.backfill_status()

    @app.post("/api/identity/resume")
    def identity_resume():
        svc.set_backfill_paused(False)
        return svc.backfill_status()

    @app.post("/api/blocked")
    def block(req: PosterReq):
        name = req.name.strip()
        if not name:
            raise HTTPException(400, tr("Geen afzender opgegeven"))
        try:
            hidden = db.block_poster(name)
        except sqlite3.OperationalError as e:
            raise busy(e)
        cache.clear()
        return {"name": name, "hidden": hidden}

    @app.post("/api/unblock")
    def unblock(req: PosterReq):
        try:
            shown = db.unblock_poster(req.name)
        except sqlite3.OperationalError as e:
            raise busy(e)
        cache.clear()
        return {"name": req.name.strip(), "shown": shown}

    @app.get("/api/nzb/{messageid:path}")
    def nzb(messageid: str, check: bool = False):
        """De NZB als bestand. check (sinds 10.1b3): alleen ophalen en klaarzetten. De pagina vraagt dat eerst: gaat het
        mis, dan staat er een melding, en opent de browser niet het antwoord hieronder als een kale pagina."""
        s = db.get_spot(messageid)
        if not s:
            raise HTTPException(404, tr("Spot niet gevonden"))
        try:
            data = svc.get_nzb(messageid)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, tr_msg(e))
        if check:
            return {"ok": True}
        return Response(data, media_type="application/x-nzb", headers=nzb_headers(s["title"]))

    # --- Newznab-API voor Sonarr, Radarr, Prowlarr enz. (sinds 9.6, zie newznab.py) ---
    lookup = newznab.Lookup(f"Spotvervanger/{upd.version}")  # alleen de app en zijn versie, niets over jou
    app.state.newznab_lookup = lookup  # de tests zetten hier een nep-internet in
    nz_fail = {"n": 0, "at": 0.0}

    def nz_xml(body: bytes) -> Response:
        return Response(body, media_type="application/xml; charset=utf-8")

    @app.get(newznab.PATH)
    @app.get(newznab.PATH + "/")
    def newznab_api(request: Request, t: str = "", apikey: str = "", q: str = "", cat: str = "", offset: int = 0,
                    limit: int = newznab.LIMIT, maxage: int = 0, season: str = "", ep: str = "", id: str = "",
                    imdbid: str = "", tvdbid: str = "", tvmazeid: str = "", rid: str = "", extended: int = 1):
        s = db.settings()
        if not s.get("newznab_enabled"):
            return nz_xml(newznab.xml_error(910))
        if not newznab.key_ok(apikey, str(s.get("newznab_key") or "")):
            if time.time() - nz_fail["at"] > 60:  # niet het hele logboek vol
                log.warning("Newznab: verzoek met een verkeerde API-key (van %s)",
                            request.client.host if request.client else "?")
            nz_fail["at"] = time.time()
            return nz_xml(newznab.xml_error(100))
        t = t.lower()
        hide_all, hide_in_all = bool(s.get("hide_erotiek_all")), bool(s.get("hide_erotiek"))
        if t == "caps":
            return nz_xml(newznab.caps(bool(s.get("newznab_ids")), not hide_all, upd.brief().get("version", "")))
        base = str(request.base_url).rstrip("/")
        key = str(s["newznab_key"])
        if t in ("get", "details"):
            spot = db.get_spot(id) if id else None
            if (not spot or spot.get("hidden") or (spot.get("category") == "erotiek" and hide_all)
                    or spot.get("sig") == spotnet.SIG_INVALID):
                return nz_xml(newznab.xml_error(300))
            if t == "details":
                return nz_xml(newznab.rss([spot], base, key, 0, 1))
            # Sinds 9.6.1b3 ook het bericht zelf, zoals bij het openen van de spot. Sinds 9.6.1b4: is dat niet na te
            # kijken (bijvoorbeeld omdat de server even niet bereikbaar is), dan ook niets leveren, ook geen bewaarde
            # NZB. Downloaden lukt dan meestal toch niet; Sonarr en Radarr proberen het later opnieuw.
            fingerprint = db.spot_identity(spot).get("fingerprint")
            if fingerprint:
                try:
                    signed = message_signed(svc.spot_full(spot["messageid"]), fingerprint)
                except Exception as e:  # noqa: BLE001
                    log.warning("Newznab: %s nu niet na te kijken: %s", spot["messageid"], e)
                    return nz_xml(newznab.xml_error(300, "NZB not available: " + tr_msg(e)[:200]))
                if signed in (spotnet.SIG_INVALID, spotnet.SIG_TODO):
                    log.info("Newznab: %s niet geleverd: de handtekening klopt niet", spot["messageid"])
                    return nz_xml(newznab.xml_error(300))
            try:
                data = svc.get_nzb(spot["messageid"])
            except Exception as e:  # noqa: BLE001
                log.warning("Newznab: NZB ophalen voor %s mislukt: %s", spot["messageid"], e)
                return nz_xml(newznab.xml_error(300, "NZB not available: " + tr_msg(e)[:200]))
            return Response(data, media_type="application/x-nzb", headers=nzb_headers(spot["title"]))
        if t not in ("search", "tvsearch", "tv-search", "movie", "music", "audio", "book"):
            return nz_xml(newznab.xml_error(202))
        t = {"tv-search": "tvsearch", "audio": "music"}.get(t, t)
        offset = max(0, min(offset, newznab.MAX_OFFSET))
        limit = max(1, min(limit, newznab.LIMIT))
        words = newznab.clean_query(q)
        # Een spot waarvan de handtekening niet klopt, gaat niet naar Sonarr of Radarr: die downloaden zelf
        where: list[str] = [f"s.sig != {spotnet.SIG_INVALID}"]
        args: list = []
        if not words and s.get("newznab_ids") and (imdbid or tvdbid or tvmazeid or rid):
            found = (lookup.show(tvdbid=tvdbid, tvmazeid=tvmazeid, imdbid=imdbid, rid=rid) if t == "tvsearch"
                     else lookup.movie(imdbid) if t == "movie" else None)
            if not found:
                return nz_xml(newznab.rss([], base, key, offset, 0))
            words = newznab.clean_query(found[0])
            if t == "movie" and found[1]:  # films: hetzelfde jaar (of een jaar ernaast), als de spot een jaar heeft
                where.append("(s.year IS NULL OR s.year BETWEEN ? AND ?)")
                args += [found[1] - 1, found[1] + 1]
        elif not words and (imdbid or tvdbid or tvmazeid or rid):
            return nz_xml(newznab.rss([], base, key, offset, 0))  # alleen een ID, en opzoeken staat uit
        cats = newznab.parse_cats(cat)
        if cats:
            cw = newznab.cat_where(cats, hide_all)
            if cw is None:
                return nz_xml(newznab.rss([], base, key, offset, 0))
            where += cw[0]
            args += cw[1]
            excluded = ["erotiek"] if hide_all else []
        elif t in newznab.DEFAULT_CATS:
            ours = newznab.DEFAULT_CATS[t]
            where.append(f"s.category IN ({','.join('?' * len(ours))})")
            args += ours
            excluded = []
        else:
            excluded = ["erotiek"] if hide_all or hide_in_all else []
        if t == "tvsearch":
            ew, ea = newznab.episode_where(season, ep)
            where += ew
            args += ea
        since = int(time.time()) - maxage * 86400 if maxage > 0 else 0
        try:
            rows = db.query_spots(None, words, since, exclude_categories=excluded, limit=limit + 1,
                                  extra=(where, args), offset=offset)
        except sqlite3.OperationalError as e:
            log.warning("Newznab: zoeken mislukt: %s", e)
            return nz_xml(newznab.xml_error(900, "Database busy, try again"))
        except SearchError as e:  # te veel woorden, of het zoeken duurde te lang (zie db.py)
            if e.slow:
                return nz_xml(newznab.xml_error(900, "Search took too long, use fewer or longer words"))
            return nz_xml(newznab.xml_error(201, "Too many search words"))
        more = len(rows) > limit
        rows = rows[:limit]
        return nz_xml(newznab.rss(rows, base, key, offset, offset + len(rows) + (limit if more else 0),
                                  extended=bool(extended)))

    @app.get("/api/newznab")
    def newznab_info():
        """Voor Instellingen: aan of uit, de API-key en wat je in Sonarr of Radarr invult."""
        s = db.settings()
        return {"enabled": bool(s.get("newznab_enabled")), "key": str(s.get("newznab_key") or ""),
                "ids": bool(s.get("newznab_ids")), "path": newznab.PATH.rsplit("/", 1)[0], "api_path": "/api"}

    @app.post("/api/newznab/key")
    def newznab_new_key():
        """Een nieuwe API-key: de oude werkt dan meteen niet meer (opnieuw invullen in Sonarr en dergelijke)."""
        db.save_settings({"newznab_key": newznab.new_key()})
        return newznab_info()

    # --- bijwerken (zie update.py) ---
    def local(request: Request) -> bool:
        """De pc zelf (127.0.0.1), niet via telefoon of een reverse proxy. Terugzetten naar de vorige versie, Nu
        herstarten en de snelkoppeling kunnen alleen hier."""
        client = request.client.host if request.client else ""
        return (authmod.from_this_pc(client, request.headers)
                and _hostname(request.headers.get("host", "")) in ("127.0.0.1", "localhost", "::1"))

    def may_install(request: Request) -> bool:
        """Sinds 9.6: een nieuwe versie installeren kan ook vanaf je telefoon of een andere pc, maar alleen als je
        met een wachtwoord bent ingelogd. Staat het netwerk open zonder wachtwoord, dan alleen op de pc zelf.
        Er komt nog steeds alleen een ondertekende versie van GitHub op, met eerst een proefstart."""
        return local(request) or bool(request.state.sid)

    def update_view(request: Request) -> dict:
        return upd.info(may_install(request), local(request))

    @app.get("/api/update")
    def update_info(request: Request):
        return update_view(request)

    @app.post("/api/update/check")
    def update_check(request: Request):
        upd.check()
        return update_view(request)

    @app.post("/api/update/install")
    def update_install(request: Request):
        try:
            upd.install(may_install(request))
        except UpdateError as e:
            raise HTTPException(409, str(e))
        if not local(request):
            log.info("Bijwerken gestart vanaf %s (ingelogd)", request.state.client or "?")
        return update_view(request)

    @app.post("/api/update/notice")
    def update_notice(req: NoticeReq):
        """Pop-up weggeklikt: 'security' = later herinneren (24 uur), 'major' = gezien."""
        if req.kind not in ("security", "major"):
            raise HTTPException(400, tr("Onbekende melding"))
        upd.dismiss(req.kind)
        return upd.brief()

    @app.post("/api/update/rollback")
    def update_rollback(request: Request):
        """Alleen op de pc zelf: vanaf het netwerk zou je anders een oudere versie met een bekend lek terugzetten."""
        if not local(request):
            raise HTTPException(409, tr("Teruggaan naar de vorige versie kan alleen op de pc waar Spotvervanger "
                                        "draait (via 127.0.0.1)"))
        try:
            upd.rollback(True)
        except UpdateError as e:
            raise HTTPException(409, str(e))
        return update_view(request)

    # --- Windows-integratie: snelkoppeling op het bureaublad (zie winshortcut.py) ---
    def install_root() -> Path | None:
        """De map met start.bat: die van de Windows-zip, of de broncode. Niet in de demo."""
        if demo:
            return None
        if layout is not None:
            return layout.root
        src = Path(__file__).resolve().parent.parent
        return src if (src / winshortcut.TARGET).is_file() else None

    @app.get("/api/windows")
    def windows_info(request: Request):
        root = install_root()
        out = {"available": winshortcut.supported() and root is not None, "local": local(request), "shortcut": "none"}
        if out["available"]:
            try:
                out["shortcut"] = winshortcut.state(root)
            except OSError as e:
                out["error"] = tr("Het bureaublad kon niet worden gelezen: {err}", err=str(e))
            # Systeemvak en starten bij aanmelden (vanaf 9.3b7, zie wintray.py)
            out.update(tray=wintray.load(data)["tray"], tray_now=wintray.is_child(), autostart="none",
                       can_restart=xfer.restart is not None)
            try:
                out["autostart"] = winshortcut.state(root, winshortcut.startup())
            except OSError as e:
                out["autostart_error"] = tr("De map Opstarten kon niet worden gelezen: {err}", err=str(e))
        return out

    def shortcut_root(request: Request) -> Path:
        root = install_root()
        if not winshortcut.supported() or root is None:
            raise HTTPException(404, tr("Alleen onder Windows"))
        if not local(request):  # zoals bijwerken: alleen vanaf de pc zelf, niet via telefoon of een proxy
            raise HTTPException(403, tr("Dit kan alleen op de pc waar Spotvervanger draait (via 127.0.0.1)"))
        return root

    @app.post("/api/windows/shortcut")
    def windows_shortcut(request: Request):
        """Snelkoppeling op het bureaublad maken. Geen paden of opdrachten van buiten: alles ligt vast."""
        root = shortcut_root(request)
        try:
            winshortcut.create(root)
        except winshortcut.ShortcutError as e:
            raise HTTPException(409, tr_msg(e))
        except OSError as e:
            raise HTTPException(500, tr("Snelkoppeling maken mislukt: {err}", err=str(e)))
        return windows_info(request)

    @app.delete("/api/windows/shortcut")
    def windows_shortcut_remove(request: Request):
        root = shortcut_root(request)
        try:
            winshortcut.remove(root)
        except winshortcut.ShortcutError as e:
            raise HTTPException(409, tr_msg(e))
        except OSError as e:
            raise HTTPException(500, tr("Snelkoppeling verwijderen mislukt: {err}", err=str(e)))
        return windows_info(request)

    @app.post("/api/windows/tray")
    def windows_tray(req: TrayReq, request: Request):
        """Pictogram in het systeemvak aan of uit. Geldt vanaf de volgende start (of Nu herstarten)."""
        shortcut_root(request)
        try:
            wintray.save(data, tray=req.on)
        except OSError as e:
            raise HTTPException(500, tr("Opslaan mislukt: {err}", err=str(e)))
        return windows_info(request)

    def autostart_folder() -> Path:
        folder = winshortcut.startup()
        if winshortcut.state(install_root(), folder) == "foreign":
            raise HTTPException(409, tr("Er staat al een andere snelkoppeling met de naam Spotvervanger in de map "
                                        "Opstarten van Windows; die blijft staan."))
        return folder

    @app.post("/api/windows/autostart")
    def windows_autostart(request: Request):
        """Starten bij het aanmelden in Windows: dezelfde snelkoppeling in de map Opstarten, zonder browser."""
        root = shortcut_root(request)
        try:
            winshortcut.create(root, autostart_folder(), args=wintray.AUTOSTART_ARGS)
        except winshortcut.ShortcutError as e:
            raise HTTPException(409, tr_msg(e))
        except OSError as e:
            raise HTTPException(500, tr("Snelkoppeling maken mislukt: {err}", err=str(e)))
        return windows_info(request)

    @app.delete("/api/windows/autostart")
    def windows_autostart_remove(request: Request):
        root = shortcut_root(request)
        try:
            winshortcut.remove(root, autostart_folder())
        except winshortcut.ShortcutError as e:
            raise HTTPException(409, tr_msg(e))
        except OSError as e:
            raise HTTPException(500, tr("Snelkoppeling verwijderen mislukt: {err}", err=str(e)))
        return windows_info(request)

    def restart_soon() -> dict:
        """Opnieuw starten (code 75), zonder nieuw browservenster. Alleen als iets ons opnieuw start: start.bat
        (Windows-zip of broncode) of het systeemvak."""
        if xfer.restart is None:
            raise HTTPException(409, tr("Opnieuw starten kan hier niet; sluit Spotvervanger en start hem opnieuw."))
        try:
            xfer.dir.mkdir(parents=True, exist_ok=True)
            (xfer.dir / "restart.flag").write_text("restart", encoding="utf-8")
        except OSError:
            pass
        threading.Timer(0.5, xfer.restart).start()
        return {"ok": True}

    @app.post("/api/windows/restart")
    def windows_restart(request: Request):
        """Nu herstarten, zodat de instelling voor het systeemvak meteen geldt."""
        shortcut_root(request)
        return restart_soon()

    @app.post("/api/restart")
    def restart_now(request: Request):
        """Nu herstarten, zodat netwerk of HTTPS (Beveiliging) meteen geldt. Alleen op de pc zelf, zoals teruggaan naar de vorige versie."""
        if not local(request):
            raise HTTPException(403, tr("Dit kan alleen op de pc waar Spotvervanger draait (via 127.0.0.1)"))
        return restart_soon()

    @app.get("/api/settings")
    def get_settings():
        s = db.settings()
        return {k: (MASK if k in SECRET_KEYS and v else v) for k, v in s.items()}

    @app.post("/api/settings")
    def set_settings(values: dict):
        clean = {k: v for k, v in values.items() if k in DEFAULT_SETTINGS and not (k in SECRET_KEYS and v == MASK)}
        if "language" in clean and not i18n.known(str(clean["language"] or "")):
            clean["language"] = ""  # automatisch (taal van de browser)
        if "images" in clean:
            clean["images"] = image_mode(clean)
        if "theme" in clean and clean["theme"] not in THEMES:
            clean["theme"] = "auto"
        if "download_client" in clean:
            clean["download_client"] = dl.client_of(clean)
        clean.pop("newznab_key", None)  # die maakt de app zelf (/api/newznab/key)
        if clean.get("newznab_enabled") is True and not db.settings().get("newznab_key"):
            clean["newznab_key"] = newznab.new_key()
        for k in dl.category_settings(dl.FOLDER):  # een submap is één naam, geen pad
            if k in clean:
                clean[k] = clean_subdir(clean[k])
        if "desc_days" in clean:
            clean["desc_days"] = norm_days(clean["desc_days"])
        if "desc_connections" in clean:
            clean["desc_connections"] = norm_connections(clean["desc_connections"])
        if clean.get("desc_search") in (True, "true", "on", "1") and not desc.available:
            clean["desc_search"] = False  # deze SQLite kan het niet (zie /api/desc)
        old = db.settings()
        nzbget_login_to_fields(old, clean)
        provided = set(clean)  # wat de interface echt meestuurde (een gemaskeerd wachtwoord zit er niet bij)
        for k in TRIMMED:  # spaties voor en achter weg; ook bij wat al bewaard was (een wachtwoord blijft gemaskeerd)
            value = clean.get(k, old.get(k))
            if isinstance(value, str) and value != value.strip():
                clean[k] = value.strip()
        forgotten = [k for k in secrets_to_forget(old, {**old, **clean}) if old.get(k) and k not in provided]
        for k in forgotten:  # niet opnieuw ingevuld: wissen, niet meesturen naar de nieuwe server
            clean[k] = ""
        db.save_settings(clean)
        saved = db.settings()
        lang_choice["v"] = str(saved.get("language") or "")
        images["v"] = image_mode(saved)
        svc.server_changed()  # mogelijk andere server of inlog
        desc.changed()        # zoeken in omschrijvingen aan of uit, andere periode of server
        emb.settings_changed(old, saved)  # ingebouwde SABnzbd aan of uit, of andere Usenet-gegevens (op de achtergrond)
        if ((int(old.get("history_days") or 0) != int(saved.get("history_days") or 0)
             or (saved.get("id_backfill") and not old.get("id_backfill"))) and saved.get("nntp_user") and start_scheduler):
            # Andere periode: meteen verder ophalen (langer) of opruimen (korter). Loopt het ophalen al, dan
            # leest dat de nieuwe instelling zelf tussendoor (zie SpotService.sync).
            svc.start_sync()
        try:  # 'nieuwe afzenders verbergen' meteen toepassen (of terugdraaien)
            if db.refresh_new_posters():
                cache.clear()
        except sqlite3.OperationalError as e:
            raise busy(e)
        out = get_settings()
        if forgotten:  # in het logboek alleen wat er gewist is, nooit een waarde
            log.info("Server gewijzigd: opgeslagen %s gewist", " en ".join(
                what for k, what, _ in FORGOTTEN if k in forgotten))
            out["forgotten"] = forgotten
            out["notice"] = " ".join(tr(m) for k, _, m in FORGOTTEN if k in forgotten)
        return out

    @app.get("/api/test/sab")
    def test_sab():
        try:
            if emb.enabled() and not emb.running():  # de ingebouwde: zeggen wat er aan de hand is, niet 'adres klopt niet'
                return {"ok": False, "error": tr_msg(emb.waiting_text())}
            if emb.enabled():  # een ingevulde categorie die hij nog niet kent, maakt de app nu aan (zie sabembed.py)
                emb.configure()
            sab = svc.sab()
            version, categories = sab.version(), sab.categories()
            # SABnzbd negeert een categorie die hij niet kent: de download komt dan zonder categorie binnen. De
            # testknop zegt het erbij (sinds 10.0b3), want anders merk je het pas aan waar je downloads terechtkomen.
            known = {str(c).lower() for c in categories} | set(sabembed.NO_CATEGORY)
            unknown = [name for name in dl.category_names(db.settings(), dl.SABNZBD)
                       if categories and name.lower() not in known]
            return {"ok": True, "version": version, "categories": categories, "unknown": unknown}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": tr_msg(e)}

    @app.get("/api/test/nzbget")
    def test_nzbget():
        try:
            nzbget = svc.nzbget()
            return {"ok": True, "version": nzbget.version(), "categories": nzbget.categories()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": tr_msg(e)}

    @app.get("/api/test/folder")
    def test_folder():
        try:
            where = NzbFolder(db.settings()["nzb_dir"]).prepare()
            return {"ok": True, "message": tr("OK, Spotvervanger kan schrijven in {path}", path=str(where))}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": tr_msg(e)}

    # --- De ingebouwde SABnzbd (sinds 10.0, alleen Windows; zie sabembed.py) ---
    def sab_view(request: Request) -> dict:
        out = emb.status(may_install(request), local(request))
        if out.get("error"):
            out["error"] = tr_msg(out["error"])
        return out

    def sab_do(request: Request, action, manage: bool = True) -> dict:
        """Ophalen, bijwerken en verwijderen (manage): zoals het bijwerken van de app zelf alleen op de pc zelf, of
        vanaf een ander apparaat als je met een wachtwoord bent ingelogd. Er komt een programma op de pc te staan
        dat de app daarna start; wat dat is, ligt vast in de app (versie en SHA-256), niets komt uit het verzoek."""
        if not emb.available:
            raise HTTPException(404, tr("De ingebouwde SABnzbd is er alleen onder Windows."))
        if manage and not may_install(request):
            raise HTTPException(403, tr("De ingebouwde SABnzbd ophalen, bijwerken of verwijderen kan alleen op de pc "
                                        "waar Spotvervanger draait (via 127.0.0.1), of vanaf je telefoon of een "
                                        "andere pc als je met een wachtwoord bent ingelogd (Instellingen > "
                                        "Beveiliging)."))
        try:
            action()
        except dl.DownloadError as e:
            raise HTTPException(409, tr_msg(e))
        return sab_view(request)

    @app.get("/api/sabnzbd")
    def sabnzbd_info(request: Request):
        return sab_view(request)

    @app.post("/api/sabnzbd/install")
    def sabnzbd_install(request: Request):
        lang = i18n.current()
        out = sab_do(request, lambda: emb.install(lang))
        log.info("Ingebouwde SABnzbd ophalen gestart%s", "" if local(request) else f" vanaf {request.state.client or '?'} (ingelogd)")
        return out

    @app.post("/api/sabnzbd/update")
    def sabnzbd_update(request: Request):
        return sab_do(request, emb.upgrade)

    @app.delete("/api/sabnzbd")
    def sabnzbd_remove(request: Request):
        return sab_do(request, emb.remove)

    @app.post("/api/sabnzbd/start")
    def sabnzbd_start(request: Request):
        return sab_do(request, emb.start_now, manage=False)

    @app.post("/api/sabnzbd/stop")
    def sabnzbd_stop(request: Request):
        return sab_do(request, emb.stop_now, manage=False)

    @app.get("/api/test/nntp")
    def test_nntp():
        try:
            with svc.nntp() as n:
                count, first, last = n.group(SPOT_GROUP)
            return {"ok": True, "message": tr("Verbonden. {group} bevat {n} berichten", group=SPOT_GROUP, n=i18n.num(count))}
        except Exception as e:  # noqa: BLE001
            tip = login_tip(e)  # inloggen geweigerd: een korte tip erbij (sinds 9.5)
            return {"ok": False, "error": tr_msg(e) + (" " + tr(tip) if tip else "")}

    def ask_downloader(s: dict, ask) -> dict:
        """Iets vragen aan het gekozen downloadprogramma. Lukt dat niet, dan een antwoord dat zegt waarom."""
        kind, embedded = dl.client_of(s), emb.enabled(s)
        if embedded and not emb.listening():
            # De ingebouwde SABnzbd staat uit, start nog of is nog niet opgehaald: zeggen wat er aan de hand is.
            # Sinds 10.0b3 zonder hem eerst apart iets te vragen: de wachtrij hieronder is zelf al de vraag.
            return {"ok": False, "client": kind, "error": tr_msg(emb.waiting_text()), "down": True}
        try:
            return {"ok": True, "client": kind, **ask()}
        except Exception as e:  # noqa: BLE001
            down = isinstance(e, dl.NotRunning)
            if embedded and (down or not emb.running()):
                # De ingebouwde luistert al maar antwoordt nog niet (hij start), of stopte net: dezelfde uitleg
                return {"ok": False, "client": kind, "error": tr_msg(emb.waiting_text()), "down": True}
            return {"ok": False, "client": kind, "error": tr_msg(e), "down": down}

    @app.get("/api/queue")
    def queue():
        """De wachtrij van het gekozen downloadprogramma, voor bovenin. Een map heeft er geen ('none')."""
        s = db.settings()
        if dl.client_of(s) == dl.FOLDER:
            return {"ok": True, "client": dl.FOLDER, "none": True}
        return ask_downloader(s, svc.queue)

    # --- downloads volgen (sinds 10.1): alleen met SABnzbd ---
    @app.get("/api/downloads")
    def downloads(request: Request):
        s = db.settings()
        if dl.client_of(s) != dl.SABNZBD:
            return {"ok": True, "client": dl.client_of(s), "none": True}
        out = ask_downloader(s, svc.downloads)
        for row in out.get("queue", []) + out.get("history", []):
            row["label"] = tr(row["label"])
        if emb.enabled(s):  # de balk bovenaan: hier bedien je de ingebouwde SABnzbd (sinds 10.1b3)
            out["sab"] = {"embedded": True, **sab_view(request)}
        else:
            # Je eigen SABnzbd: alleen hoe het ermee staat, en een link. Wijst het adres naar deze computer, dan werkt
            # die link nergens anders (en in Docker is localhost de container zelf).
            url = dl.web_url(s["sab_url"])
            reach = not dl.is_local(url) or (local(request) and not runtime.docker())
            out["sab"] = {"embedded": False, "address": url.rstrip("/"), "url": url if reach else ""}
        return out

    def steer(what: str, job: str) -> dict:
        if dl.client_of(db.settings()) != dl.SABNZBD:
            raise HTTPException(409, tr("Downloads volgen kan alleen met SABnzbd"))
        try:
            svc.steer(what, job)
        except dl.DownloadError as e:
            raise HTTPException(409, tr_msg(e))
        return {"ok": True}

    @app.post("/api/downloads/pause")
    def downloads_pause(req: JobReq):
        return steer("pause", req.id)

    @app.post("/api/downloads/resume")
    def downloads_resume(req: JobReq):
        return steer("resume", req.id)

    @app.post("/api/downloads/cancel")
    def downloads_cancel(req: JobReq):
        """Altijd één download: de hele wachtrij weggooien kan niet vanuit de app."""
        return steer("cancel", req.id)

    @app.post("/api/downloads/clear")
    def downloads_clear():
        """De lijst met laatste downloads leegmaken. De wachtrij en de bestanden blijven zoals ze zijn."""
        return steer("clear", "")

    @app.get("/api/history")
    def history():
        return {"items": db.history(), "counts": db.history_counts()}

    @app.post("/api/history/clear")
    def history_clear(req: ClearReq):
        """Geschiedenis van verstuurde spots wissen: alles (categorie leeg) of één categorie."""
        cat = req.category.strip()
        if cat and cat not in CATEGORY_LABELS:
            raise HTTPException(400, tr("Onbekende categorie"))
        try:
            n = svc.clear_history(cat or None)
        except sqlite3.OperationalError as e:
            raise busy(e)
        cache.clear()
        return {"deleted": n, "counts": db.history_counts()}

    # --- zoeken in omschrijvingen (zie descindex.py) ---
    @app.get("/api/desc")
    def desc_status():
        return desc.status()

    @app.post("/api/desc/pause")
    def desc_pause():
        try:
            desc.set_paused(True)
        except sqlite3.Error as e:
            raise HTTPException(503, tr("Zoekdatabase niet bereikbaar: {err}", err=str(e)))
        return desc.status()

    @app.post("/api/desc/resume")
    def desc_resume():
        try:
            desc.set_paused(False)
        except sqlite3.Error as e:
            raise HTTPException(503, tr("Zoekdatabase niet bereikbaar: {err}", err=str(e)))
        return desc.status()

    @app.post("/api/desc/wipe")
    def desc_wipe():
        """De zoekdatabase wissen (een apart bestand; de gewone database blijft zoals hij is). Zoeken in
        omschrijvingen gaat daarbij uit."""
        try:
            ok = desc.wipe()
        except sqlite3.OperationalError as e:
            raise busy(e)
        if not ok:
            raise HTTPException(409, tr("De zoekdatabase kon niet helemaal worden gewist. Probeer het na een "
                                        "herstart van Spotvervanger nog eens."))
        return desc.status()

    # --- database en spotteridentiteit overzetten (zie transfer.py) ---
    def transfer_allowed(request: Request) -> None:
        """Alleen op de pc zelf of na inloggen: nooit via het netwerk zonder wachtwoord. Een export bevat je
        downloadgeschiedenis en misschien je sleutel; importeren vervangt je database."""
        if not (request.state.here or request.state.sid):
            raise HTTPException(403, tr("Overzetten kan alleen op de pc waar Spotvervanger draait, of na inloggen "
                                        "(Instellingen > Beveiliging)"))

    def transfer_error(e: TransferError) -> JSONResponse:
        out = {"detail": tr(str(e), **{k: (i18n.num(v) if isinstance(v, int) else v) for k, v in e.values.items()})}
        if isinstance(e, NeedConfirm):
            out.update(confirm=True, current=e.values.get("current", ""), new=e.values.get("new", ""))
        return JSONResponse(out, status_code=e.status)

    def transfer_view() -> dict:
        out = xfer.status()
        job = out["job"]
        if job:
            job["phase"] = i18n.fmt(*job["phase"])
            job["error"] = i18n.fmt(*job["error"]) if job["error"] else ""
        return out

    @app.get("/api/transfer")
    def transfer_status(request: Request):
        transfer_allowed(request)
        return transfer_view()

    @app.post("/api/transfer/export")
    def transfer_export(req: ExportReq, request: Request):
        transfer_allowed(request)
        try:
            xfer.start_export(req.history, req.password)
        except TransferError as e:
            return transfer_error(e)
        return transfer_view()

    @app.get("/api/transfer/export/file")
    def transfer_export_file(request: Request):
        transfer_allowed(request)
        f = xfer.export_file()
        if not f:
            raise HTTPException(404, tr("Er is (nog) geen export"))
        return FileResponse(f, media_type="application/zip", filename=f.name)

    @app.post("/api/transfer/upload")
    async def transfer_upload(request: Request):
        """Een database-export uploaden (het bestand zelf als body); daarna controleert de app hem."""
        transfer_allowed(request)
        try:
            path = xfer.upload_path()
        except TransferError as e:
            return transfer_error(e)
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) * 4 + (500 << 20) > xfer.free_space():
            return JSONResponse({"detail": tr("Te weinig vrije schijfruimte om te importeren: er is ongeveer {size} "
                                              "nodig", size=f"{(int(length) * 4 + (500 << 20)) / 1024 ** 3:.1f} GB")},
                                status_code=507)
        size = 0
        try:
            with open(path, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    await run_in_threadpool(f.write, chunk)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        if not size:
            path.unlink(missing_ok=True)
            raise HTTPException(400, tr("Het bestand is leeg"))
        try:
            xfer.start_check(path)
        except TransferError as e:
            return transfer_error(e)
        return transfer_view()

    @app.post("/api/transfer/import")
    def transfer_import(req: ImportReq, request: Request):
        transfer_allowed(request)
        try:
            xfer.start_import(req.backup, req.identity, req.password, req.replace, req.server)
        except TransferError as e:
            return transfer_error(e)
        return transfer_view()

    @app.post("/api/transfer/cancel")
    def transfer_cancel(request: Request):
        transfer_allowed(request)
        xfer.cancel()
        return transfer_view()

    @app.post("/api/transfer/identity/export")
    def identity_export(req: IdentityExportReq, request: Request):
        transfer_allowed(request)
        try:
            name, content = xfer.export_identity(req.password)
        except TransferError as e:
            return transfer_error(e)
        return {"name": name, "content": content}

    @app.post("/api/transfer/identity/import")
    def identity_import(req: IdentityImportReq, request: Request):
        transfer_allowed(request)
        try:
            out = xfer.import_identity(req.file, req.password, req.replace)
        except TransferError as e:
            return transfer_error(e)
        except sqlite3.OperationalError as e:
            raise busy(e)
        return out

    app.mount("/static", Static(directory=STATIC), name="static")
    # Als buitenste laag: JSON, script en opmaak verkleinen voor apparaten via het netwerk (zie compress.py)
    app.add_middleware(Compress, skip_paths=(newznab.PATH,))
    return app
