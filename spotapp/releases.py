"""Herkenning van releasenamen: serie/seizoen/aflevering, kwaliteit en een
genormaliseerde naam waarmee varianten van dezelfde titel gegroepeerd worden."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict

# --- Serie-patronen --------------------------------------------------------

# S01E01, S01E01E02, S01E01-E03, S01E01-03
RE_SXXEYY = re.compile(
    r"(?<![a-z0-9])s(\d{1,2})[ ._]?e(\d{1,3})(?:(?:[ ._]?-?[ ._]?e|-)(\d{1,3}))?(?![0-9])", re.I)
# 1x01
RE_NXNN = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![0-9p])", re.I)
# S01-S05, S01-05, S01 t/m S05
RE_SEASON_RANGE = re.compile(
    r"(?<![a-z0-9])s(\d{1,2})[ ._]?(?:-|t[ ./]?m|to|tot)[ ._]?s?(\d{1,2})(?![0-9e])", re.I)
# Seasons 1-5 / Seizoen 1-5 / Season 1 to 5
RE_SEASONS_WORD_RANGE = re.compile(
    r"(?<![a-z])(?:seasons?|seizoenen|seizoen|series)[ ._]?(\d{1,2})[ ._]?(?:-|to|t[ ./]?m|tot)[ ._]?(\d{1,2})(?![0-9])", re.I)
# Season 2 / Seizoen 2 / S02 (zonder E)
RE_SEASON_WORD = re.compile(r"(?<![a-z])(?:season|seizoen|saison|staffel)[ ._]?(\d{1,2})(?![0-9])", re.I)
RE_SEASON_ONLY = re.compile(r"(?<![a-z0-9])s(\d{1,2})(?![0-9]|[ ._]?e\d)", re.I)
RE_COMPLETE_SERIES = re.compile(r"complete[ ._](?:series|serie|collection|box[ ._]?set)|integrale", re.I)

RE_YEAR = re.compile(r"(?<![0-9])((?:19[2-9]|20[0-4])\d)(?![0-9])")

# Woorden die het einde van de naam markeren (alles hierna is release-info)
_STOPWORDS = (
    r"2160p|1080p|1080i|720p|576p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|remux|web[ ._-]?dl|webrip|web|hdtv|"
    r"dvdrip|dvd|x264|x265|h[ .]?264|h[ .]?265|hevc|avc|xvid|divx|hdr|hdr10|dv|dolby|atmos|dts|truehd|"
    r"ddp?5[ .]1|aac|nlsubs?|nl[ ._]subs?|dutch|multi|complete|proper|repack|internal|extended|"
    r"unrated|remastered|criterion|3d|amzn|nf|dsnp|hmax|atvp"
)
RE_STOP = re.compile(r"(?<![a-z0-9])(?:" + _STOPWORDS + r")(?![a-z0-9])", re.I)

# Naam opschonen en kwaliteit herkennen. Vooraf gecompileerd (sinds 9.6.1): parse_release loopt bij het ophalen over
# elke titel, en re.search met een losse tekst zoekt het patroon elke keer opnieuw op. De kwaliteitspatronen krijgen
# de titel in kleine letters.
_RE_NOT_ALNUM = re.compile(r"[^a-z0-9]+")
_RE_ARTICLE = re.compile(r"^(the|de|het|a) ")
_RE_SPACES = re.compile(r"\s+")
_RE_DOTS = re.compile(r"[._]+")
_RE_OPEN_END = re.compile(r"[\[\(\{]\s*$")
_RE_DASH_END = re.compile(r"\s+-\s*$")
_RE_2160 = re.compile(r"2160p|(?<![a-z])4k(?![a-z])|(?<![a-z])uhd(?![a-z])")
_RE_1080 = re.compile(r"1080[pi]")
_RE_SD = re.compile(r"576p|480p|(?<![a-z])sd(?![a-z])|dvdrip|xvid|divx")
_RE_BLURAY = re.compile(r"blu-?ray|bdrip|brrip|bdmv|(?<![a-z])bd(?![a-z])")
_RE_WEBDL = re.compile(r"web[ ._-]?dl")
_RE_WEBRIP = re.compile(r"web[ ._-]?rip|(?<![a-z])web(?![a-z])")
_RE_X265 = re.compile(r"x265|h[ .]?265|hevc")
_RE_X264 = re.compile(r"x264|h[ .]?264|(?<![a-z])avc(?![a-z])")
_RE_AV1 = re.compile(r"(?<![a-z])av1(?![a-z])")
_RE_DV = re.compile(r"dolby[ ._]?vision|(?<![a-z])dovi(?![a-z])|(?<![a-z])dv(?![a-z])")
_RE_HDR10P = re.compile(r"hdr10\+|hdr10plus")
_RE_DTSHD = re.compile(r"dts[ ._-]?(hd|x)")
_RE_DDP = re.compile(r"ddp|dd\+|e-?ac-?3")
_RE_NLSUB = re.compile(r"nl[ ._-]?subs?|nlsubs?|ondertiteld|nl[ ._-]?ondertiteling")
_RE_DUTCH = re.compile(r"(?<![a-z])dutch(?![a-z])|(?<![a-z])nl[ ._-]?gesproken|vlaams")
_RE_3D = re.compile(r"(?<![a-z0-9])3d(?![a-z])")
_RE_PROPER = re.compile(r"(?<![a-z])(proper|repack)(?![a-z])")
_RE_COMPLETE = re.compile(r"(?<![a-z])complete(?![a-z])")


@dataclass
class Release:
    name: str = ""            # nette weergavenaam ("The Night Driver")
    key: str = ""             # genormaliseerd ("the night driver")
    year: int | None = None
    kind: str = "film"        # film | serie
    season: int | None = None
    season_end: int | None = None   # bij S01-S05 pakketten
    episode: int | None = None
    episode_end: int | None = None
    is_pack: bool = False     # heel seizoen / meerdere seizoenen
    resolution: int = 0       # 2160, 1080, 720, 480, 0 = onbekend
    source: str = ""          # remux | bluray | web-dl | webrip | hdtv | dvd
    codec: str = ""           # x264 | x265 | av1
    hdr: str = ""             # dv | hdr10+ | hdr
    audio: str = ""           # atmos | truehd | dts-hd | ddp | ...
    nlsub: bool = False
    dutch: bool = False       # Nederlands gesproken / DUTCH release
    is_3d: bool = False
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ")
    s = _RE_NOT_ALNUM.sub(" ", s)
    s = _RE_ARTICLE.sub("", s.strip())
    return _RE_SPACES.sub(" ", s).strip()


def _clean_name(raw: str) -> str:
    # Eerst van elke reeks witruimte één spatie maken: dan zijn de twee patronen daarna ook snel klaar met een titel
    # die uit duizenden spaties bestaat
    s = _RE_SPACES.sub(" ", _RE_DOTS.sub(" ", raw))
    s = _RE_OPEN_END.sub("", s)
    s = _RE_DASH_END.sub("", s)
    return s.strip(" -([{")


def parse_release(title: str) -> Release:
    r = Release()
    t = title.strip()
    low = t.lower()
    cut = len(t)

    m = RE_SXXEYY.search(t)
    if m:
        r.kind = "serie"
        r.season = int(m.group(1))
        r.episode = int(m.group(2))
        if m.group(3):
            end = int(m.group(3))
            if end > r.episode:
                r.episode_end = end
        cut = m.start()
    else:
        m = RE_SEASON_RANGE.search(t) or RE_SEASONS_WORD_RANGE.search(t)
        if m and int(m.group(2)) > int(m.group(1)):
            r.kind, r.is_pack = "serie", True
            r.season, r.season_end = int(m.group(1)), int(m.group(2))
            cut = m.start()
        else:
            m = RE_NXNN.search(t)
            if m and not RE_YEAR.fullmatch(m.group(0)):
                r.kind = "serie"
                r.season, r.episode = int(m.group(1)), int(m.group(2))
                cut = m.start()
            else:
                m = RE_SEASON_WORD.search(t) or RE_SEASON_ONLY.search(t)
                if m:
                    r.kind, r.is_pack = "serie", True
                    r.season = int(m.group(1))
                    cut = m.start()
                else:
                    m = RE_COMPLETE_SERIES.search(t)
                    if m:
                        r.kind, r.is_pack = "serie", True
                        cut = m.start()

    head = t[:cut]
    # Jaar: eerste jaartal in de naam (niet aan het begin, "2012" kan een titel zijn)
    for ym in RE_YEAR.finditer(head if r.kind == "serie" else t):
        if ym.start() == 0:
            continue
        r.year = int(ym.group(1))
        if r.kind == "film":
            cut = min(cut, ym.start())
        else:
            head = head[: ym.start()]
        break
    if r.kind == "film":
        head = t[:cut]
    sm = RE_STOP.search(head)
    if sm and sm.start() > 0:
        head = head[: sm.start()]
    r.name = _clean_name(head) or _clean_name(t)
    r.key = normalize_key(r.name)

    # --- Kwaliteit ---
    if _RE_2160.search(low):
        r.resolution = 2160
    elif _RE_1080.search(low):
        r.resolution = 1080
    elif "720p" in low:
        r.resolution = 720
    elif _RE_SD.search(low):
        r.resolution = 480

    if "remux" in low:
        r.source = "remux"
    elif _RE_BLURAY.search(low):
        r.source = "bluray"
    elif _RE_WEBDL.search(low):
        r.source = "web-dl"
    elif _RE_WEBRIP.search(low):
        r.source = "webrip"
    elif "hdtv" in low:
        r.source = "hdtv"
    elif "dvd" in low:
        r.source = "dvd"

    if _RE_X265.search(low):
        r.codec = "x265"
    elif _RE_X264.search(low):
        r.codec = "x264"
    elif _RE_AV1.search(low):
        r.codec = "av1"

    if _RE_DV.search(low):
        r.hdr = "dv"
    elif _RE_HDR10P.search(low):
        r.hdr = "hdr10+"
    elif "hdr" in low:
        r.hdr = "hdr"

    if "atmos" in low:
        r.audio = "atmos"
    elif "truehd" in low:
        r.audio = "truehd"
    elif _RE_DTSHD.search(low):
        r.audio = "dts-hd"
    elif _RE_DDP.search(low):
        r.audio = "ddp"
    elif "dts" in low:
        r.audio = "dts"

    r.nlsub = bool(_RE_NLSUB.search(low))
    r.dutch = bool(_RE_DUTCH.search(low))
    r.is_3d = bool(_RE_3D.search(low))
    if _RE_PROPER.search(low):
        r.tags.append("proper")
    if _RE_COMPLETE.search(low) and r.kind == "film":
        r.tags.append("complete-disc")
    return r


# Wat er per spot aan kwaliteit bewaard wordt (kolom rel, zie db._compact_rel): elk veld met zijn soort waarde.
_REL_FLAGS = ("nlsub", "dutch", "is_3d")
_REL_WORDS = ("source", "codec", "hdr", "audio")
_REL_WORD = re.compile(r"[a-z0-9+.\-]{1,12}")
HDR_LABELS = {"dv": "DV", "hdr10+": "HDR10+", "hdr": "HDR"}


def clean_rel(rel) -> dict:
    """Sinds 9.6.4: de bewaarde kwaliteit van een spot zoals de rest van de app hem verwacht, wat er ook in de
    database staat (een geïmporteerde database komt van een ander apparaat): alleen de bekende velden, elk met de
    juiste soort waarde. Al het andere valt weg."""
    if not isinstance(rel, dict):
        return {}
    out = {}
    res = rel.get("resolution")
    if type(res) is int and 0 < res <= 10000:
        out["resolution"] = res
    for k in _REL_FLAGS:
        if rel.get(k) is True or rel.get(k) == 1:
            out[k] = True
    for k in _REL_WORDS:
        v = rel.get(k)
        if isinstance(v, str) and _REL_WORD.fullmatch(v) and (k != "hdr" or v in HDR_LABELS):
            out[k] = v
    tags = rel.get("tags")
    if isinstance(tags, list):
        tags = [t for t in tags[:20] if isinstance(t, str) and len(t) <= 40]
        if tags:
            out["tags"] = tags
    return out


def quality_label(r: Release | dict) -> str:
    d = r if isinstance(r, dict) else r.to_dict()
    parts = []
    if d.get("resolution"):
        parts.append({2160: "2160p", 1080: "1080p", 720: "720p", 480: "SD"}.get(d["resolution"], ""))
    if d.get("hdr"):
        parts.append(HDR_LABELS.get(d["hdr"], ""))
    if d.get("source"):
        parts.append(d["source"].upper() if d["source"] != "bluray" else "BluRay")
    if d.get("nlsub"):
        parts.append("NLsub")
    return " ".join(p for p in parts if p)


@dataclass
class Prefs:
    resolution: int = 1080          # gewenste resolutie
    max_resolution: int = 2160
    prefer_nlsub: bool = True
    require_nlsub: bool = False
    prefer_hdr: bool = False
    avoid_3d: bool = True
    max_size_gb: float = 0          # 0 = geen limiet


def score(r: Release | dict, prefs: Prefs, size: int = 0) -> float:
    """Hoe beter een release bij de voorkeuren past, hoe hoger de score."""
    d = r if isinstance(r, dict) else r.to_dict()
    s = 0.0
    res = d.get("resolution") or 0
    if res == prefs.resolution:
        s += 100
    elif res and res <= prefs.max_resolution:
        s += 60 - abs(res - prefs.resolution) / 40
    elif res > prefs.max_resolution:
        s -= 50
    else:
        s += 20
    if d.get("nlsub"):
        s += 40 if prefs.prefer_nlsub else 5
    elif prefs.require_nlsub:
        s -= 200
    s += {"remux": 12, "bluray": 14, "web-dl": 16, "webrip": 10, "hdtv": 4, "dvd": 0}.get(d.get("source") or "", 2)
    s += {"x265": 6, "x264": 5, "av1": 4}.get(d.get("codec") or "", 0)
    if d.get("hdr"):
        s += 10 if prefs.prefer_hdr else 1
    if d.get("is_3d") and prefs.avoid_3d:
        s -= 80
    if "proper" in (d.get("tags") or []):
        s += 3
    if prefs.max_size_gb and size > prefs.max_size_gb * 1024 ** 3:
        s -= 60
    return s
