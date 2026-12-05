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
import zlib
from defusedxml import ElementTree as SafeET  # geen DTD's en entiteiten (XML van onbekende spotters)
from dataclasses import dataclass, field
from email.header import Header, decode_header, make_header
from email.utils import formatdate, parsedate_to_datetime

from . import signing
from .i18n import N_

SPOT_GROUP = "free.pt"
NZB_GROUP = "alt.binaries.ftd"
COMMENT_GROUP = "free.usenet"

HCAT_NAMES = {0: "Beeld", 1: "Geluid", 2: "Spellen", 3: "Applicaties"}

# Subcategorieën van hoofdcategorie 0 (Beeld) - de belangrijkste
FORMAT_A = {
    0: "DivX", 1: "WMV", 2: "MPG", 3: "DVD5", 4: "HD", 5: "ePub", 6: "Bluray",
    7: "HD-DVD", 8: "WMVHD", 9: "x264", 10: "DVD9", 11: "PDF", 12: "Bitmap",
    13: "Vector", 14: "3D", 15: "UHD",
}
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
TYPE_Z = {0: "Film", 1: "Serie", 2: "Boek", 3: "Erotiek", 4: "Afbeelding"}

# Categorie zoals de oude Spotnet-client ze toont
CATEGORIES = ["films", "series", "boeken", "muziek", "spellen", "applicaties", "erotiek"]
CATEGORY_LABELS = {
    "films": "Films", "series": "Series", "boeken": "Boeken", "muziek": "Muziek",
    "spellen": "Spellen", "applicaties": "Applicaties", "erotiek": "Erotiek",
}


def decode_mime(s: str) -> str:
    if "=?" not in s:
        return s
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        return s


def unspecial_string(s: str) -> str:
    """Spotnet-escape in headers: '/' en '+' worden als -s en -p geschreven."""
    return s.replace("-s", "/").replace("-p", "+")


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
    try:
        return int(parsedate_to_datetime(value or "").timestamp())
    except (TypeError, ValueError, IndexError, OverflowError):
        return 0


def comment_rating(messageid: str) -> int:
    """Spotnet zet de waardering (1-10) in het message-id van een reactie: <xxx.WAARDE.xxx.xxx@xxx>."""
    parts = strip_angle(messageid).split(".")
    if len(parts) == 5 and parts[1].isdigit() and 1 <= int(parts[1]) <= 10:
        return int(parts[1])
    return 0


# --- een reactie plaatsen, precies zoals Spotnet het doet (nagerekend op echte reacties) ---
COMMENT_DOMAIN = "spot.net"
COMMENT_MAX = 900    # tekens, zoals Spotnet Modern (zie ook COMMENT_MAX in app.js)
NAME_MAX = 30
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
                  now: float | None = None) -> tuple[str, bytes]:
    """(message-id, bericht) van een reactie op een spot, opgemaakt en ondertekend zoals Spotnet:
    de handtekening gaat over het message-id, en het adres in From bestaat uit de publieke sleutel
    en de handtekening. name en text komen uit clean_name en clean_comment."""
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
    if len(f0) < 2 or not f0[0].isdigit():
        return None
    hcat = int(f0[0]) - 1
    if hcat not in HCAT_NAMES:
        return None
    # f0 = <hoofdcat><keyid><subcats>; oudere spots hebben soms geen keyid-cijfer
    subcats = parse_subcats(f0[2:] if f0[1].isdigit() else f0[1:])
    size = int(fields[1]) if fields[1].isdigit() else 0
    stamp = 0
    try:
        stamp = int(parsedate_to_datetime(date).timestamp()) if date else 0
    except (TypeError, ValueError, IndexError):
        stamp = 0
    if not stamp:
        for fld in fields[2:4]:
            if fld.isdigit() and len(fld) >= 9:
                stamp = int(fld)
                break
    if "|" in subject:
        title, tag = subject.split("|", 1)
    else:
        title, tag = subject, ""
    mid = messageid.strip()
    if mid.startswith("<"):
        mid = mid[1:-1]
    return SpotHeader(messageid=mid, title=title.strip(), tag=tag.strip(), poster=poster,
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


def _signed_text(subject: str) -> str:
    """Titel zoals de handtekening hem ziet. Staan er RFC 2047-woorden in (=?...?=), dan eerst omzetten naar
    hun bytes, zoals Spotweb doet; anders blijft de titel zoals hij is."""
    if "=?" in subject and "?=" in subject:
        try:
            parts = decode_header(subject)
            return b"".join(p if isinstance(p, bytes) else p.encode("latin-1") for p, _ in parts).decode("latin-1")
        except (ValueError, LookupError, UnicodeError):
            pass
    return subject


def parse_withdrawal(subject: str, from_: str, date: str, messageid: str) -> Withdrawal | None:
    """Herkent een intrekbericht in free.pt en controleert de handtekening. Geeft None voor een gewone
    spot. Een bericht met sleutelnummer 2 is nooit een spot: dan altijd een Withdrawal, met spotter ""
    als er niets uit te voeren valt. subject en from_ moeten de onbewerkte headers zijn, als latin-1
    gelezen (zie NNTP.xover), want de handtekening gaat over de oorspronkelijke bytes."""
    parts = _address(from_)
    title = _signed_text(subject).split("|", 1)[0].strip(_PHP_WS)
    target = withdraw_target(title)
    fields = parts[2].split(".") if parts else []
    keyid = int(fields[0][1]) if fields and len(fields[0]) >= 2 and fields[0][1].isdigit() else -1
    if keyid != 2 and target is None:
        return None
    w = Withdrawal(target=target or "", messageid=strip_angle(messageid))
    try:
        w.stamp = int(parsedate_to_datetime(date).timestamp()) if date else 0
    except (TypeError, ValueError, IndexError):
        w.stamp = 0
    if not w.stamp and len(fields) > 3 and fields[3].isdigit():
        w.stamp = int(fields[3])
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
        modulus = signing.unspecial_b64(key)
        if signing.verify(int.from_bytes(modulus, "big"), 65537, signed, signature):
            w.spotter = spotter_id(modulus)
    except ValueError:  # ook UnicodeEncodeError en ongeldige base64
        pass
    return w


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
    s.size = int(txt("Size") or 0) if txt("Size").isdigit() else 0
    s.created = int(txt("Created")) if txt("Created").isdigit() else 0
    cat = p.find("Category")
    if cat is not None:
        head = (cat.text or "").strip()
        if head.isdigit():
            s.hcat = int(head) - 1 if int(head) >= 1 else int(head)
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


def genre_of(hcat: int, subcats: dict[str, list[int]]) -> str:
    d = subcats.get("d", [])
    if not d:
        return ""
    table = {0: GENRE_D, 1: GENRE_D_MUSIC, 2: GENRE_D_GAMES}.get(hcat, {})
    names = []
    for v in d:
        n = table.get(v)
        if n and n not in names:
            names.append(n)
    return ", ".join(names[:2])
