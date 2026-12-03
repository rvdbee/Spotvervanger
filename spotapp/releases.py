"""Herkenning van releasenamen: serie/seizoen/aflevering, kwaliteit en een
genormaliseerde naam waarmee varianten van dezelfde titel gegroepeerd worden."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict

# --- Serie-patronen --------------------------------------------------------

_SEP = r"[ ._\-\[\(]"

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
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"^(the|de|het|a) ", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def _clean_name(raw: str) -> str:
    s = re.sub(r"[._]+", " ", raw)
    s = re.sub(r"[\[\(\{]\s*$", "", s)
    s = re.sub(r"\s+-\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -([{")
    return s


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
                elif RE_COMPLETE_SERIES.search(t):
                    r.kind, r.is_pack = "serie", True
                    cut = RE_COMPLETE_SERIES.search(t).start()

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
    if re.search(r"2160p|(?<![a-z])4k(?![a-z])|(?<![a-z])uhd(?![a-z])", low):
        r.resolution = 2160
    elif re.search(r"1080[pi]", low):
        r.resolution = 1080
    elif "720p" in low:
        r.resolution = 720
    elif re.search(r"576p|480p|(?<![a-z])sd(?![a-z])|dvdrip|xvid|divx", low):
        r.resolution = 480

    if "remux" in low:
        r.source = "remux"
    elif re.search(r"blu-?ray|bdrip|brrip|bdmv|(?<![a-z])bd(?![a-z])", low):
        r.source = "bluray"
    elif re.search(r"web[ ._-]?dl", low):
        r.source = "web-dl"
    elif re.search(r"web[ ._-]?rip", low) or re.search(r"(?<![a-z])web(?![a-z])", low):
        r.source = "webrip"
    elif "hdtv" in low:
        r.source = "hdtv"
    elif "dvd" in low:
        r.source = "dvd"

    if re.search(r"x265|h[ .]?265|hevc", low):
        r.codec = "x265"
    elif re.search(r"x264|h[ .]?264|(?<![a-z])avc(?![a-z])", low):
        r.codec = "x264"
    elif re.search(r"(?<![a-z])av1(?![a-z])", low):
        r.codec = "av1"

    if re.search(r"dolby[ ._]?vision|(?<![a-z])dovi(?![a-z])|(?<![a-z])dv(?![a-z])", low):
        r.hdr = "dv"
    elif re.search(r"hdr10\+|hdr10plus", low):
        r.hdr = "hdr10+"
    elif "hdr" in low:
        r.hdr = "hdr"

    if "atmos" in low:
        r.audio = "atmos"
    elif "truehd" in low:
        r.audio = "truehd"
    elif re.search(r"dts[ ._-]?(hd|x)", low):
        r.audio = "dts-hd"
    elif re.search(r"ddp|dd\+|e-?ac-?3", low):
        r.audio = "ddp"
    elif "dts" in low:
        r.audio = "dts"

    r.nlsub = bool(re.search(r"nl[ ._-]?subs?|nlsubs?|ondertiteld|nl[ ._-]?ondertiteling", low))
    r.dutch = bool(re.search(r"(?<![a-z])dutch(?![a-z])|(?<![a-z])nl[ ._-]?gesproken|vlaams", low))
    r.is_3d = bool(re.search(r"(?<![a-z0-9])3d(?![a-z])", low))
    if re.search(r"(?<![a-z])(proper|repack)(?![a-z])", low):
        r.tags.append("proper")
    if re.search(r"(?<![a-z])complete(?![a-z])", low) and r.kind == "film":
        r.tags.append("complete-disc")
    return r


def quality_label(r: Release | dict) -> str:
    d = r if isinstance(r, dict) else r.to_dict()
    parts = []
    if d.get("resolution"):
        parts.append({2160: "2160p", 1080: "1080p", 720: "720p", 480: "SD"}.get(d["resolution"], ""))
    if d.get("hdr"):
        parts.append({"dv": "DV", "hdr10+": "HDR10+", "hdr": "HDR"}[d["hdr"]])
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
