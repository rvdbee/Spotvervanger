"""Spotnet-protocol: headers van spots ontleden, de volledige spot-XML lezen en
de NZB uit de nieuwsgroep halen en decoderen.

Spots staan als berichten in `free.pt`. De categorie, subcategorieën en grootte
zitten gecodeerd in het e-mailadres van de From-header; de volledige spot staat
als XML in de X-XML headers van het bericht. De NZB zelf is gedeflate en met
een eenvoudige escape gecodeerd geplaatst in `alt.binaries.ftd`.
Reacties staan in `free.usenet` en worden ondertekend met de RSA-sleutel van de schrijver
(zie build_comment).
"""
from __future__ import annotations

import base64
import hashlib
import itertools
import re
import secrets
import string
import textwrap
import time
import zlib
from defusedxml import ElementTree as SafeET  # geen DTD's en entiteiten (XML van onbekende spotters)
from dataclasses import dataclass, field
from email.errors import HeaderParseError
from email.header import Header, decode_header, make_header
from email.utils import formatdate, parsedate_to_datetime

from . import signing
from .i18n import N_

SPOT_GROUP = "free.pt"
NZB_GROUP = "alt.binaries.ftd"
COMMENT_GROUP = "free.usenet"

HCAT_NAMES = {0: "Beeld", 1: "Geluid", 2: "Spellen", 3: "Applicaties"}

# Subcategorieën van hoofdcategorie 0 (Beeld) - de belangrijkste
GENRE_D = {
    0: "Actie", 1: "Avontuur", 2: "Animatie", 3: "Cabaret", 4: "Komedie",
    5: "Misdaad", 6: "Documentaire", 7: "Drama", 8: "Familie", 9: "Fantasie",
    10: "Filmhuis", 11: "Televisie", 12: "Horror", 13: "Muziek", 14: "Musical",
    15: "Mysterie", 16: "Romantiek", 17: "Science Fiction", 18: "Sport",
    19: "Korte film", 20: "Thriller", 21: "Oorlog", 22: "Western",
    23: "Erotiek (hetero)", 24: "Erotiek (homo)", 25: "Erotiek (lesbisch)", 26: "Erotiek (bi)",
    28: "Aziatisch", 29: "Anime", 30: "Cover", 31: "Stripboek", 32: "Cartoons", 33: "Jeugd",
    34: "Zakelijk", 35: "Computer", 36: "Hobby", 37: "Koken", 38: "Knutselen", 39: "Handwerk",
    40: "Gezondheid", 41: "Historie", 42: "Psychologie", 43: "Krant", 44: "Tijdschrift",
    45: "Wetenschap", 46: "Vrouw", 47: "Religie", 48: "Roman", 49: "Biografie", 50: "Detective",
    51: "Dieren", 52: "Humor", 53: "Reizen", 54: "Waargebeurd", 55: "Non-fictie", 56: "Politiek",
    57: "Poëzie", 58: "Sprookje", 59: "Techniek", 60: "Kunst",
    72: "Bi", 73: "Lesbisch", 74: "Homo", 75: "Hetero", 76: "Amateur", 77: "Groep", 78: "POV",
    79: "Solo", 80: "Jong", 81: "Soft", 82: "Fetisj", 83: "Oud", 84: "Dik", 85: "SM", 86: "Ruig",
    87: "Donker", 88: "Hentai", 89: "Buiten",
}
# Genres die erotiek betekenen (zoals Spotnet en Spotweb ze indelen); 27-71 zijn gewone genres
# (Aziatisch, Anime, boekgenres), die horen niet bij erotiek.
EROTIC_D = frozenset({23, 24, 25, 26, *range(72, 90)})
GENRE_D_MUSIC = {
    0: "Blues", 1: "Compilatie", 2: "Cabaret", 3: "Dance", 4: "Diversen",
    5: "Hardcore", 6: "Wereld", 7: "Jazz", 8: "Jeugd", 9: "Klassiek",
    10: "Kleinkunst", 11: "Nederlandstalig", 12: "New Age", 13: "Pop",
    14: "R&B", 15: "Hiphop", 16: "Reggae", 17: "Religieus", 18: "Rock",
    19: "Soundtracks", 20: "Overig", 21: "Hardstyle", 22: "Aziatisch",
    23: "Disco", 24: "Classics", 25: "Metal", 26: "Country", 27: "Dubstep",
    28: "Nederhop", 29: "DnB", 30: "Electro", 31: "Folk", 32: "Soul",
    33: "Trance", 34: "Balkan", 35: "Techno", 36: "Ambient", 37: "Latin", 38: "Live",
}
GENRE_D_GAMES = {i: n for i, n in enumerate(
    ["Actie", "Avontuur", "Strategie", "Rollenspel", "Simulatie", "Race",
     "Vliegen", "Shooter", "Platform", "Sport", "Kinder/jeugd", "Puzzel",
     "Overig", "Bordspel", "Kaarten", "Educatie", "Muziek", "Familie"])}
# Applicaties: het genre staat in b (bij spellen in c). Alle nummers, ook die bij nieuwe spots niet meer te kiezen zijn.
GENRE_B_APPS = {i: n for i, n in enumerate(
    ["Audio", "Video", "Grafisch", "Cd/dvd-tools", "Mediaspelers", "Rippers en encoders", "Plug-ins", "Databases",
     "E-mail", "Foto", "Schermbeveiligingen", "Skins", "Drivers", "Browsers", "Downloadmanagers", "Download",
     "Usenet", "RSS-lezers", "FTP", "Firewalls", "Antivirus", "Antispyware", "Optimalisatie", "Beveiliging",
     "Systeem", "Overig", "Educatief", "Kantoor", "Internet", "Communicatie", "Ontwikkeling", "Spotnet"])}
# Beeld, letter c: Nederlandse ondertitels (los, ingebakken, in te schakelen) en Nederlands gesproken of geschreven
NL_SUBS_C = frozenset({1, 2, 6})
NL_SPOKEN_C = 11

# Categorie zoals de oude Spotnet-client ze toont
CATEGORIES = ["films", "series", "boeken", "muziek", "spellen", "applicaties", "erotiek"]
CATEGORY_LABELS = {
    "films": "Films", "series": "Series", "boeken": "Boeken", "muziek": "Muziek",
    "spellen": "Spellen", "applicaties": "Applicaties", "erotiek": "Erotiek",
}
# Welke soort spot (POST_KINDS) bij een categorie hoort: daarvan komen de subcategorieën
CATEGORY_KIND = {"films": "film", "series": "serie", "boeken": "boek", "erotiek": "erotiek", "muziek": "muziek",
                 "spellen": "spel", "applicaties": "applicatie"}


MAX_HEADER = 8192       # een onderwerp of afzender is hooguit een paar honderd tekens; langer is nooit een spot


def decode_mime(s: str) -> str:
    if "=?" not in s or len(s) > MAX_HEADER:  # een lap tekst ontleden kost alleen rekentijd
        return s
    try:
        return str(make_header(decode_header(s)))
    except Exception:  # noqa: BLE001 - niet te ontcijferen: dan de tekst zoals hij binnenkwam
        return s


MAX_SIZE_DIGITS = 15     # grootte in bytes: tot 1 PB
MAX_STAMP = 10 ** 10     # tijdstempel: tot het jaar 2286


def number(s: str, digits: int) -> int | None:
    """Een getal uit een header of spot: alleen de cijfers 0-9 en hooguit `digits` lang, anders None."""
    return int(s) if 0 < len(s) <= digits and s.isascii() and s.isdigit() else None


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def clean_line(s: str) -> str:
    """Tekst voor één regel (titel, tag, afzender): stuurtekens worden een spatie."""
    return _CONTROL.sub(" ", s) if s else s


_UNSPECIAL_ZIP = {b"A": b"\x00", b"B": b"\r", b"C": b"\n", b"D": b"="}
MAX_NZB = 256 << 20    # uitgepakte NZB (die van een spot van 100 GB is zo'n 25 MB)
MAX_IMAGE = 32 << 20   # uitgepakte afbeelding


class TooLarge(ValueError):
    pass


def _inflate(raw: bytes, wbits: int, limit: int) -> bytes:
    """Zoals zlib.decompress, maar met een grens: een paar kB kan anders uitpakken tot vele gigabytes."""
    d = zlib.decompressobj(wbits)
    out = d.decompress(raw, limit + 1)
    if len(out) > limit:
        raise TooLarge(N_("Uitgepakt groter dan toegestaan"))
    if not d.eof:
        raise zlib.error("incomplete or truncated stream")
    return out


def unspecial_zip(data: bytes) -> bytes:
    """Decodeert een Spotnet NZB/afbeelding-body: escape terugdraaien en raw-deflate uitpakken."""
    raw = unspecial_bytes(data)
    for wbits in (-15, 15, 31):
        try:
            return _inflate(raw, wbits, MAX_NZB)
        except zlib.error:
            continue
    raise ValueError(N_("NZB kon niet worden uitgepakt"))


def unspecial_bytes(data: bytes) -> bytes:
    return re.sub(rb"=([ABCD])", lambda m: _UNSPECIAL_ZIP[m.group(1)], data)


def image_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    return None


def decode_image(raw: bytes) -> tuple[bytes, str]:
    """Spotnet-afbeeldingen staan met dezelfde escape als de NZB in de nieuwsgroep, soms ook
    gecomprimeerd. Probeer de varianten en herken het resultaat aan de eerste bytes."""
    unesc = unspecial_bytes(raw)
    candidates = [unesc, raw]
    for data in (unesc, raw):
        for wbits in (-15, 15, 31):
            try:
                candidates.append(_inflate(data, wbits, MAX_IMAGE))
                break
            except (zlib.error, TooLarge):
                continue
    for c in candidates:
        t = image_type(c)
        if t:
            return c, t
    raise ValueError(N_("Afbeelding heeft een onbekend formaat"))


def parse_date(value: str) -> int:
    """De datum uit een kop als tijdstempel. 0 als er geen bruikbare datum in staat: niet te lezen, of buiten wat de
    app als tijdstempel bewaart (zie MAX_STAMP). Op elke computer dezelfde uitkomst."""
    try:
        stamp = int(parsedate_to_datetime(value or "").timestamp())
    except (TypeError, ValueError, IndexError, OverflowError, OSError):
        return 0
    return stamp if 0 < stamp < MAX_STAMP else 0


def comment_rating(messageid: str) -> int:
    """Spotnet zet de waardering (1-10) in het message-id van een reactie: <xxx.WAARDE.xxx.xxx@xxx>."""
    parts = strip_angle(messageid).split(".")
    v = number(parts[1], 2) if len(parts) == 5 else None
    return v if v is not None and 1 <= v <= 10 else 0


# --- een reactie plaatsen, precies zoals Spotnet het doet (nagerekend op echte reacties) ---
COMMENT_DOMAIN = "spot.net"
COMMENT_MAX = 900    # tekens, zoals Spotnet Modern (zie ook COMMENT_MAX in app.js)
NAME_MAX = 30
# Spotnet 3.0 verbergt standaard reacties waarvan X-Newsreader niet precies "Spotnet <versie>" (vanaf 1.8.4) of
# "Spotlite <versie>" is ("Reacties van niet-herkende programma's blacklisten"). Met de instelling
# comment_spotnet_header (standaard aan) zetten we daarom deze waarde in X-Newsreader, en zeggen we in
# User-Agent eerlijk dat de reactie uit Spotvervanger komt; die kop leest Spotnet niet. Alleen voor reacties.
SPOTNET_NEWSREADER = "Spotnet 3.0"
_ALNUM = string.ascii_letters + string.digits
_NAME_OK = re.compile(r"[A-Za-z0-9 _.\-!?'&+*#$%=~^{}|/]+")
# Spotnet schrijft reacties in ISO-8859-1. Wat daar niet in past, wordt iets gewoons; een paar smileys
# worden de code waarmee Spotnet zijn eigen smiley toont.
_PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u201c": '"', "\u201d": '"',
                        "\u201e": '"', "\u201f": '"', "\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2014": "-",
                        "\u2212": "-", "\u2026": "...", "\u20ac": "EUR", "\u2022": "*", "\u200b": "", "\ufe0f": "",
                        "\U0001f60e": "[img=cool]", "\U0001f609": "[img=wink]", "\U0001f44f": "[img=klappen]"})


def clean_name(name: str) -> str:
    """De naam bij een reactie. Alleen eenvoudige tekens, zodat elk programma hem goed toont."""
    name = " ".join((name or "").split())
    if not name:
        raise ValueError(N_("Vul je naam in, die staat bij je reactie"))
    if len(name) > NAME_MAX or not _NAME_OK.fullmatch(name):
        raise ValueError(N_("Gebruik in je naam alleen letters zonder accenten, cijfers, spaties en "
                            "eenvoudige leestekens (hooguit 30 tekens)"))
    return name


def clean_comment(text: str) -> str:
    """De tekst zoals hij geplaatst wordt: alleen tekens die in ISO-8859-1 bestaan (andere worden een '?'),
    gewone regels, zonder witruimte aan begin en eind."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").translate(_PLAIN)
    text = "".join(ch for ch in text if ch in "\n\t" or (ch >= " " and not "\x7f" <= ch < "\xa0"))
    text = text.encode("latin-1", "replace").decode("latin-1")
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
    if len(text) < 2:
        raise ValueError(N_("Je reactie is te kort"))
    if len(text) > COMMENT_MAX:
        raise ValueError(N_("Je reactie is te lang: hooguit {n} tekens").format(n=COMMENT_MAX))
    return text


def comment_messageid(spot_mid: str, rating: int = 0) -> str:
    """Message-id van een nieuwe reactie: SPOT.WAARDERING.WILLEKEURIG.UNIEK@spot.net. Het begin is dat van
    de spot, en UNIEK wordt gezocht tot de SHA-1 van het geheel (met punthaken) met 0000 begint
    ('hashcash', tegen spam). Dat kost gemiddeld 65.536 pogingen: een fractie van een seconde."""
    local = strip_angle(spot_mid).split("@", 1)[0]
    tail = f"@{COMMENT_DOMAIN}>".encode()
    alnum = _ALNUM.encode()
    while True:
        head = f"<{local}.{int(rating)}.{''.join(secrets.choice(_ALNUM) for _ in range(17))}."
        base = hashlib.sha1(head.encode())
        for combo in itertools.product(alnum, repeat=4):
            h = base.copy()
            h.update(bytes(combo) + tail)
            if h.digest()[:2] == b"\0\0":
                return head[1:] + bytes(combo).decode() + tail[:-1].decode()


def _subject(title: str) -> str:
    subject = " ".join(("Re: " + (title or "")).split())[:400]
    return subject if subject.isascii() else Header(subject, "utf-8").encode(linesep="\r\n")


def build_comment(spot_mid: str, title: str, name: str, text: str, key: dict, newsreader: str,
                  now: float | None = None, user_agent: str = "") -> tuple[str, bytes]:
    """(message-id, bericht) van een reactie op een spot, opgemaakt en ondertekend zoals Spotnet:
    de handtekening gaat over het message-id, en het adres in From bestaat uit de publieke sleutel
    en de handtekening. name en text komen uit clean_name en clean_comment. user_agent (als die er is)
    komt als kop User-Agent direct na X-Newsreader (zie SPOTNET_NEWSREADER)."""
    spot_mid = strip_angle(spot_mid)
    mid = comment_messageid(spot_mid)
    sig = signing.special_b64(signing.sign(key, f"<{mid}>".encode("ascii")))
    modulus = signing.special_b64(key["n"].to_bytes((key["n"].bit_length() + 7) // 8, "big"))
    headers = [
        ("From", f"{name} <{modulus}.{sig}@{COMMENT_DOMAIN}>"),
        ("Subject", _subject(title)),
        ("Newsgroups", COMMENT_GROUP),
        ("Message-ID", f"<{mid}>"),
        ("References", f"<{spot_mid}>"),
        ("X-User-Signature", sig),
        ("X-User-Key", signing.pubkey_xml(key)),
        ("X-Newsreader", newsreader),
        *([("User-Agent", user_agent)] if user_agent else []),
        ("X-No-Archive", "Yes"),
        ("Content-Type", "text/plain; charset=ISO-8859-1"),
        ("Content-Transfer-Encoding", "8bit"),
        ("Date", formatdate(now, usegmt=True)),
    ]
    lines = []
    for line in text.split("\n"):  # regels van meer dan 998 tekens mogen niet op Usenet
        lines += textwrap.wrap(line, 900, break_on_hyphens=False) if len(line) > 900 else [line]
    head = "".join(f"{k}: {v}\r\n" for k, v in headers).encode("ascii")
    return mid, head + b"\r\n" + "\r\n".join(lines + [""]).encode("latin-1")


def verify_comment(headers: dict[str, str]) -> bool:
    """Klopt de handtekening van een reactie? headers: kopnamen in kleine letters."""
    key = signing.parse_pubkey_xml(headers.get("x-user-key", ""))
    try:
        sig = signing.unspecial_b64(headers.get("x-user-signature", ""))
    except ValueError:
        return False
    mid = strip_angle(headers.get("message-id", ""))
    return bool(key and mid) and signing.verify(key[0], key[1], f"<{mid}>".encode("ascii", "replace"), sig)


def references_of(value: str) -> list[str]:
    return [strip_angle(r) for r in (value or "").split() if r.strip()]


def poster_name(from_header: str) -> str:
    """'Henk <sig@x>' -> 'Henk'."""
    f = decode_mime(from_header or "")
    return (f[:f.find("<")].strip().strip('"') if "<" in f else f.strip())[:80]


def decode_text(lines: list[bytes]) -> str:
    raw = b"\n".join(lines)
    for enc in ("utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("latin-1")
    return text.replace("[br]", "\n").strip()


def special_zip(data: bytes) -> bytes:
    """Omgekeerde van unspecial_zip (voor tests en demo)."""
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    raw = c.compress(data) + c.flush()
    out = raw.replace(b"=", b"=D").replace(b"\n", b"=C").replace(b"\r", b"=B").replace(b"\x00", b"=A")
    return out


@dataclass
class SpotHeader:
    messageid: str
    title: str
    tag: str = ""
    poster: str = ""
    hcat: int = 0
    subcats: dict[str, list[int]] = field(default_factory=dict)  # {'a': [9], 'd': [7, 12]}
    size: int = 0
    stamp: int = 0
    artnum: int = 0
    owner: str = ""  # spotter-id uit de From-header (owner_of); alleen om intrekkingen te controleren
    key: bytes = b""  # sinds 9.3b5: eigen sleutel (modulus) uit de From-header, zie check_header
    sig: int = 0      # ...en of de handtekening klopt: SIG_TODO, SIG_VALID, SIG_INVALID of SIG_UNKNOWN

    @property
    def category(self) -> str:
        return categorize(self.hcat, self.subcats)


def parse_subcats(s: str) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    if s and len(s) % 3 == 0 and re.fullmatch(r"(?:[a-z]\d\d)+", s):
        parts = [(s[i], int(s[i + 1:i + 3])) for i in range(0, len(s), 3)]
    else:
        parts = [(m.group(1), int(m.group(2))) for m in re.finditer(r"([a-z])(\d+)", s or "")]
    for letter, val in parts:
        out.setdefault(letter, [])
        if val not in out[letter]:
            out[letter].append(val)
    return out


def categorize(hcat: int, subcats: dict[str, list[int]]) -> str:
    """Categorie zoals Spotnet die toont. Voor beeld (hcat 0) bepaalt het type (z) het:
    z0 film, z1 serie, z2 boek, z3 erotiek, z4 afbeelding. Een erotisch genre (of z3) gaat altijd
    voor, ook als de afzender er daarnaast 'film' bij zette."""
    if hcat == 1:
        return "muziek"
    if hcat == 2:
        return "spellen"
    if hcat == 3:
        return "applicaties"
    z = subcats.get("z", [])
    d = subcats.get("d", [])
    if 3 in z or any(g in EROTIC_D for g in d):
        return "erotiek"
    if 2 in z:
        return "boeken"
    if 1 in z:
        return "series"
    if z:
        return "films"
    # Oudere spots zonder type: afleiden zoals Spotnet dat deed
    a, b = subcats.get("a", []), subcats.get("b", [])
    if any(x in (5, 11) for x in a):  # ePub, PDF
        return "boeken"
    if 4 in b or 11 in d:  # bron tv, genre televisie
        return "series"
    return "films"


def parse_xover_header(subject: str, from_: str, date: str, messageid: str, artnum: int = 0) -> SpotHeader | None:
    """Ontleedt een XOVER-regel van free.pt naar een SpotHeader."""
    if len(subject) > MAX_HEADER or len(from_) > MAX_HEADER:
        return None
    subject = decode_mime(subject)
    from_ = decode_mime(from_)
    lt = from_.find("<")
    if lt < 0 or "@" not in from_[lt:]:
        return None
    poster = from_[:lt].strip().strip('"')
    addr = from_[lt + 1:].rstrip(">").strip()
    header = addr.split("@", 1)[1]
    fields = header.split(".")
    if len(fields) < 6:
        return None
    f0 = fields[0]
    head = number(f0[:1], 1)
    if len(f0) < 2 or head is None:
        return None
    hcat = head - 1
    if hcat not in HCAT_NAMES:
        return None
    # f0 = <hoofdcat><keyid><subcats>; oudere spots hebben soms geen keyid-cijfer
    subcats = parse_subcats(f0[2:] if number(f0[1], 1) is not None else f0[1:])
    size = number(fields[1], MAX_SIZE_DIGITS) or 0
    stamp = parse_date(date)
    if not stamp:  # geen bruikbare datum in de kop van het bericht: dan die uit de kop van de spot zelf
        for fld in fields[2:4]:
            if len(fld) >= 9 and number(fld, 10) is not None:
                stamp = int(fld)
                break
    if "|" in subject:
        title, tag = subject.split("|", 1)
    else:
        title, tag = subject, ""
    mid = messageid.strip()
    if mid.startswith("<"):
        mid = mid[1:-1]
    return SpotHeader(messageid=mid, title=clean_line(title).strip(), tag=clean_line(tag).strip(),
                      poster=clean_line(poster),
                      hcat=hcat, subcats=subcats, size=size, stamp=stamp, artnum=artnum)


# --- Intrekken: DISPOSE-berichten ---
# Wie een spot vervangt of weghaalt, plaatst in free.pt een bericht met als titel
# "DISPOSE <message-id van de spot> - <oude titel>" (ook "delete" of "remove") en sleutelnummer 2 in de
# From-header. De moderatoren van Spotnet doen hetzelfde om spam weg te halen. Zo'n bericht is nooit zelf
# een spot. Uitvoeren mag alleen als het ondertekend is: met de moderatorsleutel van Spotnet (geldt voor
# elke spot), of met een eigen sleutel in de From-header (geldt alleen voor een spot met diezelfde sleutel,
# en tot 5 dagen na die spot). Zo doen Spotweb en de nieuwere clients het; Spotnet zelf kent alleen de
# moderator. Een eigen sleutel kan iedereen maken, dus zonder die controles kon iedereen spots laten verdwijnen.
MODERATOR_KEY = int.from_bytes(signing.unspecial_b64(
    "ys8WSlqonQMWT8ubG0tAA2Q07P36E+CJmb875wSR1XH7IFhEi0CCwlUzNqBFhC+P"), "big")  # sleutel 2 van Spotnet
WITHDRAW_COMMANDS = ("dispose", "delete", "remove")
WITHDRAW_DAYS = 5
MODERATOR = "*"  # 'spotter' van een intrekking door de moderator
_PHP_WS = " \t\n\r\0\x0b"  # wat trim() in PHP weghaalt (Spotweb): de handtekening gaat over de getrimde titel


@dataclass
class Withdrawal:
    target: str        # message-id van de ingetrokken spot (zonder punthaken); "" als die ontbreekt
    messageid: str     # message-id van het intrekbericht zelf
    stamp: int = 0
    spotter: str = ""  # spotter-id van de sleutel waarmee het ondertekend is, MODERATOR, of "" (ongeldig)


def spotter_id(modulus: bytes) -> str:
    """Korte naam van een sleutel, zoals Spotweb hem berekent: CRC32 van de modulus, base64 zonder /+=."""
    crc = zlib.crc32(modulus).to_bytes(4, "little")
    return base64.b64encode(crc).decode("ascii").translate(str.maketrans("", "", "/+="))


def _address(from_: str) -> tuple[str, str, str] | None:
    """(afzender, deel voor de @, deel na de @) uit een From-header zoals Spotnet hem maakt."""
    lt, gt = from_.rfind("<"), from_.rfind(">")
    if lt < 0 or gt < lt:
        return None
    addr = from_[lt + 1:gt]
    at = addr.rfind("@")
    if at < 0:
        return None
    return from_[:lt].strip(_PHP_WS), addr[:at], addr[at + 1:]


def owner_of(from_: str) -> str:
    """Spotter-id van de eigen sleutel die nieuwere spots voor de @ in hun From-header meesturen,
    of "" als die er niet in staat (oudere spots)."""
    parts = _address(from_)
    key = parts[1].split(".", 1)[0] if parts else ""
    if len(key) <= 50:
        return ""
    try:
        return spotter_id(signing.unspecial_b64(key))
    except ValueError:
        return ""


def withdraw_target(title: str) -> str | None:
    """Message-id uit een titel als "DISPOSE abc@spot.net - ...", anders None."""
    words = title.split(None, 2)
    if len(words) < 2 or words[0].lower() not in WITHDRAW_COMMANDS or "@" not in words[1]:
        return None
    return strip_angle(words[1]) or None


def looks_like_dispose(title: str) -> bool:
    """Titel "DISPOSE <message-id> ...": zo trekt Spotnet in. Zonder sleutelnummer 2 is zo'n bericht een
    nagemaakt intrekbericht en geen spot. "Delete" en "Remove" tellen alleen mee met sleutelnummer 2:
    daarmee beginnen ook gewone spottitels, zoals "Delete iemand@voorbeeld.nl - uitleg" (#26)."""
    target = withdraw_target(title)
    return target is not None and title.split(None, 1)[0].lower() == "dispose"


def _signed_text(subject: str) -> str:
    """Titel zoals de handtekening hem ziet. Staan er RFC 2047-woorden in (=?...?=), dan eerst omzetten naar
    hun bytes, zoals Spotweb doet; anders blijft de titel zoals hij is."""
    if "=?" in subject and "?=" in subject and len(subject) <= MAX_HEADER:
        try:
            parts = decode_header(subject)
            return b"".join(p if isinstance(p, bytes) else p.encode("latin-1") for p, _ in parts).decode("latin-1")
        except (ValueError, LookupError, UnicodeError, HeaderParseError):
            pass
    return subject


def parse_withdrawal(subject: str, from_: str, date: str, messageid: str) -> Withdrawal | None:
    """Herkent een intrekbericht in free.pt en controleert de handtekening. Geeft None voor een gewone
    spot. Een bericht met sleutelnummer 2 is nooit een spot: dan altijd een Withdrawal, met spotter ""
    als er niets uit te voeren valt. Zonder sleutelnummer 2 alleen een (ongeldige) Withdrawal als het
    zich voordoet als DISPOSE-bericht; een spot als "Delete iemand@voorbeeld.nl - uitleg" blijft een spot. subject en from_ moeten de onbewerkte headers zijn, als latin-1
    gelezen (zie NNTP.xover), want de handtekening gaat over de oorspronkelijke bytes."""
    if len(subject) > MAX_HEADER or len(from_) > MAX_HEADER:
        return None  # geen intrekbericht (en ook geen spot: parse_xover_header weigert hem net zo)
    parts = _address(from_)
    title = _signed_text(subject).split("|", 1)[0].strip(_PHP_WS)
    target = withdraw_target(title)
    fields = parts[2].split(".") if parts else []
    keyid = number(fields[0][1:2], 1) if fields else None
    keyid = -1 if keyid is None else keyid
    if keyid != 2 and not looks_like_dispose(title):
        return None
    w = Withdrawal(target=target or "", messageid=strip_angle(messageid))
    w.stamp = parse_date(date)
    if not w.stamp:
        w.stamp = (number(fields[3], 10) or 0) if len(fields) > 3 else 0
    if keyid != 2 or target is None or len(fields) < 6:
        return w
    poster, local, header = parts
    key = local.split(".", 1)[0]
    try:
        signature = signing.unspecial_b64(fields[-1])
        signed = (title + header[:header.rfind(".")] + poster).encode("latin-1")
        if len(key) <= 50:  # geen eigen sleutel: dan moet het van de moderator komen
            if signing.verify(MODERATOR_KEY, 65537, signed, signature):
                w.spotter = MODERATOR
            return w
        # Eigen sleutel: eerst het rekenwerk (hashcash) dat Spotnet bij zo'n bericht vraagt, dan de handtekening
        if not hashlib.sha1(f"<{w.messageid}>".encode("latin-1")).hexdigest().startswith("0000"):
            return w
        own = _own_key(key)  # None bij een sleutel van een onbruikbare grootte (zie MAX_KEY_BITS)
        if own is not None and signing.verify(own[1], 65537, signed, signature):
            w.spotter = spotter_id(own[0])
    except ValueError:  # ook UnicodeEncodeError en ongeldige base64
        pass
    return w


# --- Spotteridentiteit (sinds 9.3b5) ---
# Nieuwere spots hebben een eigen sleutel (sleutelnummer 7): de From-header is dan
# "afzender <SLEUTEL.HANDTEKENING@KOP.KOPHANDTEKENING>". De kophandtekening gaat over de titel, de kop zonder
# laatste veld en de afzender, zoals Spotweb controleert. Veel programma's ondertekenen niet alleen de titel
# maar het hele onderwerp (titel + " | tag"): eerst de titel proberen, dan het hele onderwerp. Nagerekend op
# 100.000 echte koppen: zo klopt 99,9% van de spots met een eigen sleutel. Daarnaast het rekenwerk (hashcash)
# in het message-id, net als bij intrekberichten. Staat er achter de sleutel nog een handtekening
# (SLEUTEL.HANDTEKENING), dan gaat die over het message-id en moet die ook kloppen, zoals bij Spotweb en Spotnet
# (sinds 9.6b3). Oudere spots zijn ondertekend met een sleutel van Spotnet
# zelf (sleutelnummer 2, 3 of 4); die controleren we met de bekende publieke sleutel, maar ze hebben geen
# spotter-ID. Wat we niet kunnen nakijken (onbekend sleutelnummer, geen handtekening), is SIG_UNKNOWN.
SIG_TODO, SIG_VALID, SIG_INVALID, SIG_UNKNOWN = 0, 1, 2, 3
SERVER_KEYS = {k: int.from_bytes(signing.unspecial_b64(v), "big") for k, v in {
    2: "ys8WSlqonQMWT8ubG0tAA2Q07P36E+CJmb875wSR1XH7IFhEi0CCwlUzNqBFhC+P",
    3: "uiyChPV23eguLAJNttC/o0nAsxXgdjtvUvidV2JL+hjNzc4Tc/PPo2JdYvsqUsat",
    4: "1k6RNDVD6yBYWR6kHmwzmSud7JkNV4SMigBrs+jFgOK5Ldzwl17mKXJhl+su/GR9"}.items()}  # zoals in Spotweb
MAX_KEY_BITS = 4096  # Spotnet gebruikt 384 bits; een veel grotere sleutel kost alleen rekentijd


def key_fingerprint(modulus: bytes) -> str:
    """Vaste vingerafdruk van een sleutel: SHA-256 (hex) over de modulus zonder voorloopnullen. Langer en
    botsingsvrij, anders dan het korte spotter-ID (CRC32)."""
    n = int.from_bytes(modulus, "big")
    return hashlib.sha256(n.to_bytes((n.bit_length() + 7) // 8, "big")).hexdigest()


def _signed_by(n: int, signature: str, data: str) -> bool:
    """Is `signature` (base64 zoals in headers) de handtekening van sleutel n over `data`?"""
    try:
        return signing.verify(n, 65537, data.encode("latin-1"), signing.unspecial_b64(signature))
    except ValueError:  # ook UnicodeEncodeError en ongeldige base64
        return False


def _own_key(local: str) -> tuple[bytes, int, str] | None:
    """(modulus, sleutel als getal, handtekening over het message-id of "") uit het deel voor de @ van een
    From-header met een eigen sleutel: SLEUTEL of SLEUTEL.HANDTEKENING. None als de sleutel niet bruikbaar is."""
    key, _, rest = local.partition(".")
    modulus = signing.unspecial_b64(key)
    n = int.from_bytes(modulus, "big")
    if not 64 <= n.bit_length() <= MAX_KEY_BITS:
        return None
    return modulus, n, rest.split(".", 1)[0]


def check_header(subject: str, from_: str, messageid: str) -> tuple[bytes, int]:
    """(eigen sleutel of b"", status) van een spot. subject en from_ zijn de onbewerkte headers (latin-1, zie
    parse_withdrawal). Een eigen sleutel komt terug, ook als de handtekening niet klopt: dan zegt de status
    dat iemand zich als die spotter voordoet (of dat het bericht onderweg is veranderd)."""
    if len(subject) > MAX_HEADER or len(from_) > MAX_HEADER:
        return b"", SIG_UNKNOWN
    parts = _address(from_)
    if not parts:
        return b"", SIG_UNKNOWN
    poster, local, header = parts
    fields = header.split(".")
    if len(fields) < 6:
        return b"", SIG_UNKNOWN
    keyid = number(fields[0][1:2], 1)
    keyid = -1 if keyid is None else keyid
    mid = f"<{strip_angle(messageid)}>"
    try:
        if len(local.split(".", 1)[0]) > 50:
            own = _own_key(local)
            if own is None:
                return b"", SIG_INVALID
            modulus, n, mid_signature = own
        else:
            modulus, n, mid_signature = b"", SERVER_KEYS.get(keyid, 0), ""
            if not n:
                return b"", SIG_UNKNOWN
        signature = signing.unspecial_b64(fields[-1])
        if not signature:
            return modulus, SIG_INVALID
        if modulus and not hashlib.sha1(mid.encode("latin-1")).hexdigest().startswith("0000"):
            return modulus, SIG_INVALID
        text = _signed_text(subject)
        rest = (header[:header.rfind(".")] + poster).encode("latin-1")
        title = text.split("|", 1)[0].strip(_PHP_WS)
        whole = text.strip(_PHP_WS)
        if not signing.verify(n, 65537, title.encode("latin-1") + rest, signature) and not (
                whole != title and signing.verify(n, 65537, whole.encode("latin-1") + rest, signature)):
            return modulus, SIG_INVALID
        if mid_signature and not _signed_by(n, mid_signature, mid):
            return modulus, SIG_INVALID
        return modulus, SIG_VALID
    except ValueError:  # ook UnicodeEncodeError en ongeldige base64
        return b"", SIG_INVALID


def _user_key(value: str) -> int:
    """De sleutel (modulus als getal) uit een X-User-Key: het XML-formaat van .NET, of alleen de modulus zoals
    oudere programma's hem meesturen. 0 als hij onleesbaar is."""
    if "<" in value:
        parsed = signing.parse_pubkey_xml(value)
        return parsed[0] if parsed else 0
    try:
        return int.from_bytes(signing.unspecial_b64(value), "big")
    except ValueError:
        return 0


def check_message(headers: list[tuple[str, str]], messageid: str) -> tuple[bytes, int]:
    """(eigen sleutel of b"", status) van het bericht van een spot, uit al zijn headers (bij het openen van de
    spot). Aanvulling op check_header, voor spots met een eigen sleutel: het bericht draagt een handtekening
    over zijn eigen message-id, achter de sleutel in de From-header en in X-User-Signature (met de sleutel in
    X-User-Key), zoals Spotnet en Spotweb die nakijken.
    SIG_VALID: zo'n handtekening van de sleutel uit de From-header klopt, en niets spreekt dat tegen.
    SIG_INVALID: een handtekening klopt niet, of X-User-Key is een andere sleutel dan die in de From-header.
    SIG_UNKNOWN: geen eigen sleutel, of geen handtekening over het message-id (ook als X-User-Signature
    alleen de tekst van X-XML-Signature ondertekent, zoals oudere programma's deden)."""
    def get(name: str) -> str:
        return next((v for k, v in headers if k.lower() == name), "")

    parts = _address(get("from"))
    if not parts or len(parts[1].split(".", 1)[0]) <= 50:
        return b"", SIG_UNKNOWN
    try:
        own = _own_key(parts[1])
    except ValueError:
        own = None
    if own is None:
        return b"", SIG_INVALID
    modulus, n, mid_signature = own
    mid = f"<{strip_angle(messageid)}>"
    signed = False
    if mid_signature:
        if not _signed_by(n, mid_signature, mid):
            return modulus, SIG_INVALID
        signed = True
    user_key = get("x-user-key")
    if user_key and _user_key(user_key) != n:
        return modulus, SIG_INVALID
    user_signature = get("x-user-signature")
    if user_signature:
        if _signed_by(n, user_signature, mid):
            signed = True
        else:
            # Spotnet leest de tekst van X-XML-Signature zoals hij er staat, Spotweb met / en + teruggezet
            xml_signature = get("x-xml-signature")
            plain = xml_signature.replace("-s", "/").replace("-p", "+")
            plain += "=" * (-len(plain) % 4)
            if not xml_signature or not (_signed_by(n, user_signature, xml_signature)
                                         or _signed_by(n, user_signature, plain)):
                return modulus, SIG_INVALID
    return modulus, SIG_VALID if signed else SIG_UNKNOWN


def within_window(w: Withdrawal, spot_stamp: int) -> bool:
    """Kwam het intrekbericht hooguit WITHDRAW_DAYS dagen na de spot (met een uur speling voor klokken)?"""
    return -3600 <= w.stamp - spot_stamp <= WITHDRAW_DAYS * 86400


def withdrawal_applies(w: Withdrawal, owner: str, spot_stamp: int) -> bool:
    """Mag deze (geldige) intrekking deze spot verbergen? Die van de moderator altijd; die van een
    spotter alleen bij een spot met dezelfde sleutel (owner, zie owner_of) en binnen de termijn."""
    if w.spotter == MODERATOR:
        return True
    return bool(w.spotter) and w.spotter == owner and within_window(w, spot_stamp)


@dataclass
class SpotFull:
    title: str = ""
    poster: str = ""
    tag: str = ""
    description: str = ""
    website: str = ""
    size: int = 0
    created: int = 0
    hcat: int = 0
    subcats: dict[str, list[int]] = field(default_factory=dict)
    nzb_segments: list[str] = field(default_factory=list)
    image_segments: list[str] = field(default_factory=list)
    image_url: str = ""
    key: bytes = b""  # sinds 9.6b3: eigen sleutel uit de From-header van het bericht, zie check_message
    signed: int = 0   # ...en de status van het bericht: SIG_TODO (niet nagekeken), SIG_VALID, SIG_INVALID of SIG_UNKNOWN


def parse_spot_xml(xml: str) -> SpotFull:
    # Sommige spots bevatten losse & of ongeldige tekens
    xml = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", xml)
    xml = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml)
    root = SafeET.fromstring(xml, forbid_dtd=True)
    p = root.find("Posting") if root.tag != "Posting" else root
    if p is None:
        p = root
    s = SpotFull()

    def txt(tag: str) -> str:
        e = p.find(tag)
        return (e.text or "").strip() if e is not None else ""

    s.title = txt("Title")
    s.poster = txt("Poster")
    s.tag = txt("Tag")
    s.description = txt("Description").replace("[br]", "\n")
    s.website = txt("Website")
    s.size = number(txt("Size"), MAX_SIZE_DIGITS) or 0
    s.created = number(txt("Created"), 10) or 0
    cat = p.find("Category")
    if cat is not None:
        head = number((cat.text or "").strip(), 2)
        if head is not None:
            s.hcat = head - 1 if head >= 1 else head
        for sub in cat.findall("Sub"):
            m = re.search(r"([a-z])(\d+)$", (sub.text or "").strip())
            if m:
                s.subcats.setdefault(m.group(1), [])
                v = int(m.group(2))
                if v not in s.subcats[m.group(1)]:
                    s.subcats[m.group(1)].append(v)
    nzb = p.find("NZB")
    if nzb is not None:
        s.nzb_segments = [(e.text or "").strip() for e in nzb.findall("Segment") if (e.text or "").strip()]
    img = p.find("Image")
    if img is not None:
        segs = [(e.text or "").strip() for e in img.findall("Segment") if (e.text or "").strip()]
        if segs:
            s.image_segments = segs
        elif (img.text or "").strip().startswith("http"):
            s.image_url = img.text.strip()
    return s


def extract_xml_from_headers(headers: list[tuple[str, str]]) -> str:
    """Plakt alle X-XML headerregels aan elkaar."""
    return "".join(v for k, v in headers if k.lower() == "x-xml")


def strip_angle(mid: str) -> str:
    mid = mid.strip()
    return mid[1:-1] if mid.startswith("<") and mid.endswith(">") else mid


# Waar het genre staat, per hoofdcategorie: bij beeld en geluid in d, bij spellen in c en bij applicaties in b
_GENRE_FROM = {0: ("d", GENRE_D), 1: ("d", GENRE_D_MUSIC), 2: ("c", GENRE_D_GAMES), 3: ("b", GENRE_B_APPS)}


def genre_of(hcat: int, subcats: dict[str, list[int]]) -> str:
    letter, table = _GENRE_FROM.get(hcat, ("d", {}))
    names = []
    for v in subcats.get(letter, []):
        n = table.get(v)
        if n and n not in names:
            names.append(n)
    return ", ".join(names[:2])


def dutch_of(hcat: int, subcats: dict[str, list[int]]) -> tuple[bool, bool]:
    """(Nederlandse ondertitels, Nederlands gesproken of geschreven) volgens de categorie van een spot. Alleen bij
    beeld: daar is c de taal. Bij een boek betekent ook een code voor ondertitels 'Nederlandstalig': zo plaatst
    Spotnet een Nederlands boek (c2), en zo leest Spotweb het."""
    if hcat != 0:
        return False, False
    c = subcats.get("c") or ()
    subs, spoken = any(x in NL_SUBS_C for x in c), NL_SPOKEN_C in c
    if subs and categorize(hcat, subcats) == "boeken":
        return False, True
    return subs, spoken


# --- Spots plaatsen en eigen spots intrekken (sinds 9.1) ---
# Zoals Spotweb en de nieuwere Spotnet-clients: een 'zelf ondertekende' spot (sleutelnummer 7) met de eigen
# RSA-sleutel van de app (dezelfde als voor reacties) en rekenwerk (hashcash) in het message-id tegen spam.
# Eerst gaan de afbeelding en de NZB (ingepakt) als losse berichten naar alt.binaries.ftd; de spot zelf in
# free.pt noemt die berichten in zijn XML (X-XML-koppen). De From-header bevat de categorie, de grootte, de
# publieke sleutel en een handtekening over titel, header en afzender (zie parse_withdrawal, dezelfde regels).
# Intrekken: een DISPOSE-bericht met sleutelnummer 2, ondertekend met dezelfde sleutel, tot 5 dagen na de spot.
SELF_SIGNED = 7
POST_NAME_MAX = 22          # zoals Spotnet
POST_TITLE_MIN, POST_TITLE_MAX = 5, 300
POST_DESC_MIN, POST_DESC_MAX = 30, 9000   # zoals Spotweb
POST_TAG_MAX = 30
POST_WEBSITE_MAX = 450
POST_IMAGE_MAX = 1 << 20    # 1 MB, zoals Spotnet en Spotweb (de afbeelding gaat in één bericht)
POST_NZB_MAX = 32 << 20
BIN_CHUNK = (1 << 20) - 1   # hooguit zoveel bytes per bericht in alt.binaries.ftd (zoals Spotweb)
BIN_LINE = 900              # tekens per regel (Usenet: hooguit 998)
XML_LINE = 900              # tekens per X-XML-kop
_RESERVED = {"god", "mod", "modje", "spot", "spotje", "spotmod", "admin", "drazix", "moderator", "superuser",
             "supervisor", "spotnet", "spotned", "spotnetmod", "administrator"}  # weigert Spotnet ook
_POSTER_OK = re.compile(r"[A-Za-z0-9_.\-!?'&+*#$%=~^{}/]+")
_TAG_OK = re.compile(r"[A-Za-z0-9_.\-+#&!()]+")
_URL_OK = re.compile(r"https?://[\x21-\x7e]+")

# Wat je kunt kiezen, per soort spot: (letter, naam, keuzes {nummer: naam}, verplicht, namen vertalen).
# Alleen de keuzes die Spotnet en Spotweb bij nieuwe spots aanbieden; de nummers zijn die van Spotnet.
_VIDEO_A = {0: "DivX", 1: "WMV", 2: "MPG", 3: "DVD5", 6: "Blu-ray", 9: "x264", 10: "DVD9", 14: "3D", 15: "UHD"}
_VIDEO_B = {0: "CAM", 3: "Retail", 4: "TV", 7: "R5", 9: "Telesync", 11: "WEB-DL", 12: "WEBRip", 13: "HDRip"}
_VIDEO_C = {0: "Geen ondertitels", 1: "Nederlandse ondertitels (los)", 2: "Nederlandse ondertitels (ingebakken)",
            6: "Nederlandse ondertitels (in te schakelen)", 3: "Engelse ondertitels (los)",
            4: "Engelse ondertitels (ingebakken)", 7: "Engelse ondertitels (in te schakelen)",
            11: "Nederlands gesproken", 10: "Engels gesproken", 12: "Duits gesproken", 13: "Frans gesproken",
            14: "Spaans gesproken", 15: "Aziatisch gesproken"}
_VIDEO_D = {k: GENRE_D[k] for k in (*range(23), 28, 29, 41, 50, 51, 52, 54)}
_BOOK_A = {5: "ePub", 11: "PDF"}
_BOOK_B = {3: "Retail", 10: "Scan"}
_BOOK_C = {11: "Nederlandstalig", 10: "Engelstalig", 12: "Duitstalig", 13: "Franstalig", 14: "Spaanstalig",
           15: "Aziatische taal"}
_BOOK_D = {k: GENRE_D[k] for k in (1, 5, 7, 9, 15, 16, 17, 20, 21, *range(30, 54), 55, 57, 58, 59, 60)}
_EROTIC_D = {k: GENRE_D[k] for k in range(72, 90)}
_MUSIC_A = {0: "MP3", 1: "WMA", 2: "WAV", 3: "OGG", 4: "EAC", 5: "DTS", 6: "AAC", 7: "APE", 8: "FLAC"}
_MUSIC_B = {0: "CD", 1: "Radio", 3: "DVD", 5: "Vinyl", 6: "Stream"}
_MUSIC_C = {0: "Variabel", 1: "Minder dan 96 kbit/s", 2: "96 kbit/s", 3: "128 kbit/s", 4: "160 kbit/s",
            5: "192 kbit/s", 6: "256 kbit/s", 7: "320 kbit/s", 8: "Lossless", 9: "Overig"}
_MUSIC_D = {k: v for k, v in GENRE_D_MUSIC.items() if k not in (6, 10, 12, 17, 20, 21, 22)}
_MUSIC_Z = {0: "Album", 1: "Liveset", 2: "Podcast", 3: "Luisterboek"}
_GAME_A = {0: "Windows", 1: "Macintosh", 2: "Linux", 3: "PlayStation", 4: "PlayStation 2", 5: "PSP", 6: "Xbox",
           7: "Xbox 360", 8: "Game Boy Advance", 9: "GameCube", 10: "Nintendo DS", 11: "Nintendo Wii",
           12: "PlayStation 3", 13: "Windows Phone", 14: "iOS", 15: "Android", 16: "Nintendo 3DS",
           17: "PlayStation 4", 18: "Xbox One"}
_GAME_B = {1: "Rip", 2: "Retail", 3: "DLC", 5: "Patch", 6: "Crack"}
_GAME_C = {k: v for k, v in GENRE_D_GAMES.items() if k != 12}
_APP_A = {0: "Windows", 1: "Macintosh", 2: "Linux", 3: "OS/2", 4: "Windows Phone", 5: "Navigatiesystemen",
          6: "iOS", 7: "Android"}
_APP_B = {0: "Audio", 1: "Video", 2: "Grafisch", 15: "Download", 23: "Beveiliging", 24: "Systeem", 26: "Educatief",
          27: "Kantoor", 28: "Internet", 29: "Communicatie", 30: "Ontwikkeling", 31: "Spotnet"}
_VIDEO = [("a", "Formaat", _VIDEO_A, True, False), ("b", "Bron", _VIDEO_B, False, False),
          ("c", "Taal", _VIDEO_C, False, True), ("d", "Genre", _VIDEO_D, False, True)]
# soort: (hoofdcategorie, type z (None = geen of zelf kiezen), naam, velden)
POST_KINDS = {
    "film": (0, 0, "Film", _VIDEO),
    "serie": (0, 1, "Serie", _VIDEO),
    "boek": (0, 2, "Boek", [("a", "Formaat", _BOOK_A, True, False), ("b", "Bron", _BOOK_B, False, False),
                            ("c", "Taal", _BOOK_C, False, True), ("d", "Genre", _BOOK_D, False, True)]),
    "erotiek": (0, 3, "Erotiek", _VIDEO[:3] + [("d", "Genre", _EROTIC_D, False, True)]),
    "muziek": (1, None, "Muziek", [("a", "Formaat", _MUSIC_A, True, False), ("z", "Soort", _MUSIC_Z, True, True),
                                   ("b", "Bron", _MUSIC_B, False, False), ("c", "Bitrate", _MUSIC_C, False, True),
                                   ("d", "Genre", _MUSIC_D, False, True)]),
    "spel": (2, None, "Spel", [("a", "Platform", _GAME_A, True, False), ("b", "Formaat", _GAME_B, False, False),
                               ("c", "Genre", _GAME_C, False, True)]),
    "applicatie": (3, None, "Applicatie", [("a", "Platform", _APP_A, True, True), ("b", "Genre", _APP_B, False, True)]),
}


# Mijn filters (sinds 9.6.4). Wat je bij een nieuwe spot niet (meer) kunt kiezen maar wat wel gebruikt wordt, kan een
# filter erbij kiezen: soort -> letter -> {nummer: naam}.
FILTER_EXTRA = {
    "film": {"a": {4: "HD overig"}, "d": {32: GENRE_D[32], 33: GENRE_D[33]}},
    "serie": {"a": {4: "HD overig"}, "d": {32: GENRE_D[32], 33: GENRE_D[33]}},
    "erotiek": {"a": {4: "HD overig"}},
    "boek": {"d": {54: GENRE_D[54]}},
    "applicatie": {"b": {9: GENRE_B_APPS[9]}},
}
# Andere nummers die hetzelfde betekenen als een keuze; een filter telt ze mee, zoals Spotweb ze bij het inlezen omzet.
# Boeken: Spotnet plaatst een Nederlands boek als c2 en een Engels als c4 (bij films de codes voor ondertitels).
# Erotiek: de vier oude genres van vóór het eigen type erotiek.
FILTER_ALSO = {
    "boek": {"c": {11: (1, 2, 6), 10: (3, 4, 7)}},
    "erotiek": {"d": {75: (23,), 74: (24,), 73: (25,), 72: (26,)}},
}
# Een spot zonder deze letter telt als deze keuze: muziek zonder soort is een album (zo telt Spotweb het ook)
FILTER_IF_NONE = {"muziek": {"z": 0}}
# Bij het plaatsen: het nummer dat Spotnet zelf gebruikt (en waar zijn filters op zoeken), in plaats van onze keuze
_POST_AS = {"boek": {"c": {11: 2, 10: 4}}}

# Alle kenmerken van een geopende spot (sinds 10.1). Naast de keuzes van nu ook de nummers die bij een nieuwe spot
# niet meer te kiezen zijn, maar bij oudere spots wel voorkomen: soort -> letter -> {nummer: naam}. Voor het genre
# gelden de volledige lijsten hierboven (GENRE_D en de andere).
_SHOW_VIDEO = {"a": {4: "HD overig", 5: "ePub", 7: "HD-DVD", 8: "WMV-HD", 11: "PDF", 12: "Bitmap", 13: "Vector"},
               "b": {1: "(S)VCD", 2: "Promo", 6: "Satelliet", 8: "Telecine", 10: "Scan"}}
SHOW_EXTRA = {
    "film": _SHOW_VIDEO, "serie": _SHOW_VIDEO, "erotiek": _SHOW_VIDEO,
    "muziek": {"b": {2: "Compilatie", 4: "Overig"}},
    "spel": {"b": {0: "ISO"}},
}


def details_of(hcat: int, subcats: dict[str, list[int]]) -> list[tuple[str, list[str]]]:
    """[(kenmerk, namen)] van een spot, in de volgorde waarin ze getoond worden: wat de afzender bij het plaatsen
    aanvinkte (formaat, bron, taal, genre en dergelijke), in het Nederlands. Een nummer dat we niet kennen, blijft
    weg; een kenmerk zonder bekende naam ook. Anders dan in de lijst (genre_of) staan hier alle genres."""
    kind = CATEGORY_KIND[categorize(hcat, subcats)]
    also = FILTER_ALSO.get(kind, {})
    genre_letter, genres = _GENRE_FROM.get(hcat, ("", {}))
    out = []
    for letter, label, options, _, _ in sorted(POST_KINDS[kind][3], key=lambda f: f[1] == "Genre"):
        names = {**options, **SHOW_EXTRA.get(kind, {}).get(letter, {})}
        same = {}
        if letter == genre_letter:
            names = genres
        else:  # een ander nummer voor dezelfde keuze (bij boeken: Spotnet plaatst Nederlands als c2, Engels als c4)
            same = {old: choice for choice, olds in also.get(letter, {}).items() for old in olds}
        found = [names[v] for v in (same.get(x, x) for x in subcats.get(letter, [])) if v in names]
        if found:
            out.append((label, list(dict.fromkeys(found))))
    return out


def subcat_code(kind: str, chosen: dict) -> tuple[int, str]:
    """(hoofdcategorie, subcategorieën zoals in de From-header, bijv. 'a09b11c02d07z01') uit de gekozen nummers
    per letter. ValueError als er iets ontbreekt of niet bestaat."""
    if kind not in POST_KINDS:
        raise ValueError(N_("Kies wat voor spot het is"))
    hcat, z, _, fields = POST_KINDS[kind]
    parts = {}
    for letter, label, options, required, _ in fields:
        value = chosen.get(letter)
        if value in (None, ""):
            if required:
                raise ValueError(N_("Kies een waarde bij {veld}").replace("{veld}", label))
            continue
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = -1
        if value not in options:
            raise ValueError(N_("Ongeldige keuze bij {veld}").replace("{veld}", label))
        parts[letter] = _POST_AS.get(kind, {}).get(letter, {}).get(value, value)
    if z is not None:
        parts["z"] = z
    return hcat, "".join(f"{k}{parts[k]:02d}" for k in "abcdz" if k in parts)


def kind_of(hcat: int, subcats: str) -> str:
    """De soort (zie POST_KINDS) bij een categorie-code, voor de lijst met eigen spots."""
    return categorize(hcat, parse_subcats(subcats))


def clean_poster(name: str) -> str:
    """Afzender van een spot: zoals Spotnet zonder spaties, 3 tot 22 eenvoudige tekens, geen gereserveerde naam."""
    name = "".join((name or "").split())
    if len(name) < 3 or len(name) > POST_NAME_MAX or not _POSTER_OK.fullmatch(name):
        raise ValueError(N_("Gebruik als afzender 3 tot 22 letters zonder accenten, cijfers en eenvoudige "
                            "leestekens, zonder spaties"))
    if name.lower() in _RESERVED:
        raise ValueError(N_("Die naam is gereserveerd, kies een andere"))
    return name


def _latin(text: str) -> str:
    """Typografische tekens gewoon maken en stuurcodes weghalen."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").translate(_PLAIN)
    return "".join(ch for ch in text if ch == "\n" or (ch >= " " and not "\x7f" <= ch < "\xa0"))


def clean_title(title: str) -> str:
    """Titel van een spot: één regel in ISO-8859-1 (zo staat hij in de kop van het bericht), zonder '|' (dat
    scheidt de tag) en niet zo dat hij op een intrekbericht lijkt."""
    title = " ".join(_latin(title).replace("|", " ").split())
    if len(title) < POST_TITLE_MIN or len(title) > POST_TITLE_MAX:
        raise ValueError(N_("De titel moet 5 tot 300 tekens lang zijn"))
    try:
        title.encode("latin-1")
    except UnicodeEncodeError:
        raise ValueError(N_("De titel bevat tekens die Spotnet niet kan tonen; gebruik letters, cijfers en "
                            "gewone leestekens")) from None
    if "=?" in title or withdraw_target(title) is not None:
        raise ValueError(N_("Deze titel kan niet: hij lijkt op een opdracht aan Spotnet"))
    return title[:1].upper() + title[1:]


def clean_tag(tag: str) -> str:
    tag = "".join((tag or "").split())
    if tag and (len(tag) > POST_TAG_MAX or not _TAG_OK.fullmatch(tag)):
        raise ValueError(N_("De tag mag hooguit 30 tekens hebben: letters, cijfers en . _ - + # & ! ( )"))
    return tag


def clean_website(url: str) -> str:
    url = (url or "").strip()
    if url and (len(url) > POST_WEBSITE_MAX or not _URL_OK.fullmatch(url)):
        raise ValueError(N_("Vul bij website een volledig adres in dat met http:// of https:// begint"))
    return url


def clean_description(text: str) -> str:
    text = _latin(text).replace("\t", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
    if len(text) < POST_DESC_MIN:
        raise ValueError(N_("De beschrijving is te kort: minstens 30 tekens"))
    if len(text) > POST_DESC_MAX:
        raise ValueError(N_("De beschrijving is te lang: hooguit 9000 tekens"))
    return text


def image_size(data: bytes) -> tuple[str, int, int]:
    """(soort, breedte, hoogte) van een JPEG, PNG of GIF; ValueError bij iets anders."""
    kind = image_type(data)
    try:
        if kind == "image/png" and data[12:16] == b"IHDR":
            return kind, int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if kind == "image/gif" and len(data) >= 10:
            return kind, int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if kind == "image/jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    break
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                length = int.from_bytes(data[i + 2:i + 4], "big")
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    return kind, int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                i += 2 + length
    except (IndexError, ValueError):
        pass
    raise ValueError(N_("De afbeelding moet een JPG, PNG of GIF zijn"))


def check_image(data: bytes) -> tuple[bytes, int, int]:
    """De afbeelding zoals hij geplaatst wordt, met breedte en hoogte."""
    if not data:
        raise ValueError(N_("Kies een afbeelding"))
    if len(data) > POST_IMAGE_MAX:
        raise ValueError(N_("De afbeelding is groter dan 1 MB"))
    _, width, height = image_size(data)
    if not (0 < width <= 20000 and 0 < height <= 20000):
        raise ValueError(N_("De afbeelding moet een JPG, PNG of GIF zijn"))
    # Na het einde van het plaatje telt niets meer; witruimte daar zou een server van de laatste regel kunnen halen
    return data.rstrip(b" \t"), width, height


def nzb_size(data: bytes) -> int:
    """Totale grootte (bytes) volgens de NZB; ValueError als het geen bruikbare NZB is."""
    if not data:
        raise ValueError(N_("Kies een NZB-bestand"))
    if len(data) > POST_NZB_MAX:
        raise ValueError(N_("Het NZB-bestand is te groot"))
    try:
        root = SafeET.fromstring(data)  # een DOCTYPE mag (staat in veel NZB's), entiteiten niet
    except Exception:  # noqa: BLE001  ParseError, DTD- of entiteitenfouten van defusedxml
        raise ValueError(N_("Dit is geen geldig NZB-bestand")) from None
    local = lambda tag: tag.rsplit("}", 1)[-1]
    if local(root.tag) != "nzb":
        raise ValueError(N_("Dit is geen geldig NZB-bestand"))
    total = files = 0
    for f in root:
        if local(f.tag) != "file":
            continue
        files += 1
        for seg in f.iter():
            if local(seg.tag) == "segment":
                try:
                    total += max(int(seg.get("bytes") or 0), 0)
                except ValueError:
                    pass
    if not files or total <= 0:
        raise ValueError(N_("Dit is geen geldig NZB-bestand"))
    return total


def _deflate(data: bytes) -> bytes:
    """Raw deflate zoals Spotnet; het laatste byte mag geen spatie of tab zijn (zie _bin_lines)."""
    out = b""
    for level in (9, 8, 7, 6, 5, 4, 3, 2, 1):
        c = zlib.compressobj(level, zlib.DEFLATED, -15)
        out = c.compress(data) + c.flush()
        if out[-1:] not in (b" ", b"\t"):
            return out
    return out


def _bin_lines(data: bytes) -> list[bytes]:
    """De tekst van een bericht in alt.binaries.ftd: de escape van Spotnet (=A =B =C =D) en regels van hooguit
    BIN_LINE tekens. Een regel eindigt nooit op een spatie of tab: sommige servers halen die weg. Lezers plakken
    de regels weer aan elkaar (zonder regeleinden)."""
    esc = data.replace(b"=", b"=D").replace(b"\n", b"=C").replace(b"\r", b"=B").replace(b"\x00", b"=A")
    lines, i = [], 0
    while i < len(esc):
        j = min(i + BIN_LINE, len(esc))
        while j < len(esc) and j > i + 1 and esc[j - 1:j] in (b" ", b"\t"):
            j -= 1
        lines.append(esc[i:j])
        i = j
    return lines


def _xml_chunks(xml: str) -> list[str]:
    """De XML in stukken voor X-XML-koppen. Een stuk begint of eindigt nooit met witruimte (een kop verliest die)."""
    out, i = [], 0
    while i < len(xml):
        j = min(i + XML_LINE, len(xml))
        while j < len(xml) and j > i + 1 and (xml[j - 1] in " \t" or xml[j] in " \t"):
            j -= 1
        out.append(xml[i:j])
        i = j
    return out


def _xml_text(text: str) -> str:
    """Tekst in de spot-XML: alleen ASCII (zoals Spotnet eist); de rest als &#nummer;."""
    out = []
    for ch in text:
        if ch == "&":
            out.append("&amp;")
        elif ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif " " <= ch <= "~":
            out.append(ch)
        elif ord(ch) >= 0xA0:
            out.append(f"&#{ord(ch)};")
    return "".join(out)


def _random(n: int) -> str:
    return "".join(secrets.choice(_ALNUM) for _ in range(n))


def hashcash_messageid() -> str:
    """Message-id van een spot of intrekbericht: WILLEKEURIG@spot.net, waarbij het laatste stuk gezocht wordt tot de
    SHA-1 van het geheel (met punthaken) met 0000 begint (zoals comment_messageid)."""
    tail = f"@{COMMENT_DOMAIN}>".encode()
    alnum = _ALNUM.encode()
    while True:
        head = "<" + _random(20)
        base = hashlib.sha1(head.encode())
        for combo in itertools.product(alnum, repeat=4):
            h = base.copy()
            h.update(bytes(combo) + tail)
            if h.digest()[:2] == b"\0\0":
                return head[1:] + bytes(combo).decode() + tail[:-1].decode()


def _modulus(key: dict) -> bytes:
    return key["n"].to_bytes((key["n"].bit_length() + 7) // 8, "big")


def key_spotter(key: dict) -> str:
    """Spotter-id van een eigen sleutel: zo herkennen anderen (en owner_of) de spots die ermee geplaatst zijn."""
    return spotter_id(_modulus(key))


def binary_articles(data: bytes, poster: str, key: dict, newsreader: str, now: float | None = None,
                    compress: bool = False) -> list[tuple[str, bytes]]:
    """(message-id, bericht) voor een afbeelding (compress=False) of NZB (compress=True) in alt.binaries.ftd,
    in delen van hooguit BIN_CHUNK bytes, zoals Spotnet en Spotweb ze plaatsen."""
    data = _deflate(data) if compress else data
    sender = f"{poster} <{signing.special_b64(_modulus(key))}@{COMMENT_DOMAIN}>"
    out = []
    for start in range(0, len(data), BIN_CHUNK):
        mid = f"{_random(32)}@{COMMENT_DOMAIN}"
        headers = [("From", sender), ("Subject", secrets.token_hex(16)), ("Newsgroups", NZB_GROUP),
                   ("Message-ID", f"<{mid}>"), ("X-Newsreader", newsreader), ("X-No-Archive", "yes"),
                   ("Content-Type", "text/plain; charset=ISO-8859-1"), ("Content-Transfer-Encoding", "8bit"),
                   ("Date", formatdate(now, usegmt=True))]
        head = "".join(f"{k}: {v}\r\n" for k, v in headers).encode("ascii")
        out.append((mid, head + b"\r\n" + b"\r\n".join(_bin_lines(data[start:start + BIN_CHUNK]) + [b""])))
    return out


def spot_xml(title: str, poster: str, tag: str, description: str, website: str, size: int, created: int,
             hcat: int, subcats: str, image: tuple[int, int, list[str]], nzb: list[str]) -> str:
    """De XML van een spot, zoals Spotweb hem opbouwt (zonder CDATA; alles ASCII)."""
    cat = f"{hcat + 1:02d}"
    subs = "".join(f"<Sub>{cat}{subcats[i:i + 3]}</Sub>" for i in range(0, len(subcats), 3))
    width, height, image_segments = image
    parts = ["<Spotnet><Posting>", f"<Key>{SELF_SIGNED}</Key>", f"<Created>{int(created)}</Created>",
             f"<Poster>{_xml_text(poster)}</Poster>", f"<Size>{int(size)}</Size>"]
    if tag:
        parts.append(f"<Tag>{_xml_text(tag)}</Tag>")
    parts.append(f"<Title>{_xml_text(title)}</Title>")
    parts.append(f"<Description>{_xml_text(description.replace(chr(10), '[br]'))}</Description>")
    if website:
        parts.append(f"<Website>{_xml_text(website)}</Website>")
    parts.append(f"<Category>{cat}{subs}</Category>")
    parts.append(f'<Image Width="{int(width)}" Height="{int(height)}">'
                 + "".join(f"<Segment>{m}</Segment>" for m in image_segments) + "</Image>")
    parts.append("<NZB>" + "".join(f"<Segment>{m}</Segment>" for m in nzb) + "</NZB>")
    parts.append("</Posting></Spotnet>")
    return "".join(parts)


def _signed_from(poster: str, key: dict, mid: str, header: str, title: str) -> str:
    """From-header van een spot of intrekbericht: NAAM <SLEUTEL.HANDTEKENING@HEADER.HEADERHANDTEKENING>.
    De eerste handtekening gaat over het message-id, de tweede over titel + header + afzender."""
    user_sig = signing.special_b64(signing.sign(key, f"<{mid}>".encode("ascii")))
    header_sig = signing.special_b64(signing.sign(key, (title + header + poster).encode("latin-1")))
    return f"{poster} <{signing.special_b64(_modulus(key))}.{user_sig}@{header}.{header_sig}>"


def build_spot(title: str, poster: str, tag: str, description: str, website: str, hcat: int, subcats: str,
               size: int, image: tuple[int, int, list[str]], nzb: list[str], key: dict, newsreader: str,
               now: float | None = None) -> tuple[str, bytes]:
    """(message-id, bericht) van een spot in free.pt. title, poster enz. komen uit de clean_-functies."""
    stamp = int(now if now is not None else time.time())
    mid = hashcash_messageid()
    xml = spot_xml(title, poster, tag, description, website, size, stamp, hcat, subcats, image, nzb)
    header = f"{hcat + 1}{SELF_SIGNED}{subcats}.{int(size)}.10.{stamp}.{_random(4)}.{_random(3)}"
    headers = [("From", _signed_from(poster, key, mid, header, title)),
               ("Subject", title + (f" | {tag}" if tag else "")),
               ("Newsgroups", SPOT_GROUP),
               ("Message-ID", f"<{mid}>")]
    headers += [("X-XML", chunk) for chunk in _xml_chunks(xml)]
    headers += [("X-XML-Signature", signing.special_b64(signing.sign(key, xml.encode("ascii")))),
                ("X-User-Key", signing.pubkey_xml(key)),
                ("X-User-Signature", signing.special_b64(signing.sign(key, f"<{mid}>".encode("ascii")))),
                ("X-Newsreader", newsreader), ("X-No-Archive", "yes"),
                ("Content-Type", "text/plain; charset=ISO-8859-1"), ("Content-Transfer-Encoding", "8bit"),
                ("Date", formatdate(stamp, usegmt=True))]
    lines = []
    for line in description.split("\n"):
        lines += textwrap.wrap(line, 900, break_on_hyphens=False) if len(line) > 900 else [line]
    head = "".join(f"{k}: {v}\r\n" for k, v in headers).encode("latin-1")
    return mid, head + b"\r\n" + "\r\n".join(lines + [""]).encode("latin-1", "replace")


def build_withdrawal(spot_mid: str, title: str, poster: str, hcat: int, subcats: str, key: dict, newsreader: str,
                     now: float | None = None) -> tuple[str, bytes]:
    """(message-id, bericht) om een eigen spot in te trekken: "DISPOSE <spot> - <titel>" met sleutelnummer 2,
    ondertekend met de sleutel van de spot (zie parse_withdrawal)."""
    stamp = int(now if now is not None else time.time())
    mid = hashcash_messageid()
    subject = f"DISPOSE {strip_angle(spot_mid)} - {title}"
    header = f"{hcat + 1}2{subcats}.999.10.{stamp}.{_random(4)}.{_random(3)}"
    headers = [("From", _signed_from(poster, key, mid, header, subject.strip(_PHP_WS))),
               ("Subject", subject), ("Newsgroups", SPOT_GROUP), ("Message-ID", f"<{mid}>"),
               ("X-User-Key", signing.pubkey_xml(key)),
               ("X-User-Signature", signing.special_b64(signing.sign(key, f"<{mid}>".encode("ascii")))),
               ("X-Newsreader", newsreader), ("X-No-Archive", "yes"),
               ("Content-Type", "text/plain; charset=ISO-8859-1"), ("Content-Transfer-Encoding", "8bit"),
               ("Date", formatdate(stamp, usegmt=True))]
    head = "".join(f"{k}: {v}\r\n" for k, v in headers).encode("latin-1")
    return mid, head + b"\r\nIngetrokken door de plaatser / withdrawn by the poster\r\n"
