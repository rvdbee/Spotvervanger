"""Mijn filters (sinds 9.3b6): opgeslagen zoekopdrachten met een naam en een pictogram.

Een filter is een `spec`: een klein woordenboek met wat er in de lijst moet staan. Hier wordt hij nagekeken
(clean_spec: alleen bekende sleutels, waarden binnen de grenzen, subcategorieën die bij de categorie horen) en
omgezet naar extra voorwaarden voor de lijst (spec_where). Alles gaat met parameters naar SQLite; een spec komt
nooit als tekst in een SQL-opdracht. Opgeslagen in de tabel `filters` van spots.db (zie db.py), zodat filters
meegaan met een reservekopie en met exporteren/importeren.

Periode, kwaliteit, NL-ondertitels en "verberg verstuurd" staan ook in de spec: die zet de interface bij het
openen van een filter in de zijbalk (daar kun je ze even aanpassen). De rest (categorie, subcategorieën,
zoekwoorden, afzenders, spotters, grootte) past de server toe op de lijst.
"""
from __future__ import annotations

import json
import re

from . import spotnet
from .i18n import N_, tr

# Welke soort spot (spotnet.POST_KINDS) bij een categorie hoort: daarvan komen de subcategorieën
CATEGORY_KIND = {"films": "film", "series": "serie", "boeken": "boek", "erotiek": "erotiek", "muziek": "muziek",
                 "spellen": "spel", "applicaties": "applicatie"}
# Ingebouwde pictogrammen: alleen deze (geen vrije tekst, geen afbeeldingen van buiten)
ICONS = ["", "⭐", "❤️", "🔥", "🎬", "📺", "🍿", "🕵️", "👻", "🚀", "🤣", "🌍", "🐾", "⚽", "👶", "📚", "🎵", "🎸",
         "🎧", "🎮", "💻", "📷", "🎄", "🇳🇱", "🔞", "📌"]
DAYS = (0, 1, 3, 7, 30, 365)
RESOLUTIONS = (0, 720, 1080, 2160)
NAME_MAX = 40
Q_MAX = 200
LIST_MAX = 20            # zoveel afzenders of spotter-ID's per filter
POSTER_MAX = 64
SIZE_MAX_GB = 1000
MAX_FILTERS = 200
SPOTTER_RE = re.compile(r"[A-Za-z0-9]{1,8}")
SORTS = ("new", "old", "title", "title_desc", "genre", "genre_desc", "poster", "poster_desc", "size", "size_asc")

EMPTY_SPEC = {"category": "", "sub": {}, "q": "", "desc": False, "posters": [], "spotters": [], "days": 0,
              "min_res": 0, "nlsub": False, "hide_dl": False, "size_min": None, "size_max": None}


class FilterError(ValueError):
    """Een melding voor de interface (Nederlands; app.py vertaalt hem)."""

    def __init__(self, text: str, **values):
        super().__init__(text)
        self.values = values


def sub_fields(category: str) -> list[tuple[str, str, dict[int, str]]]:
    """(letter, naam, keuzes) van de subcategorieën die bij een categorie horen (leeg bij Alles)."""
    kind = CATEGORY_KIND.get(category)
    if not kind:
        return []
    return [(letter, label, options) for letter, label, options, _, _ in spotnet.POST_KINDS[kind][3]]


def options() -> dict:
    """Voor het venster om een filter te maken: categorieën, subcategorieën (vertaald voor deze aanvraag, Genre
    bovenaan en op alfabet) en pictogrammen."""
    sub = {}
    for c in spotnet.CATEGORIES:
        rows = []
        kind = CATEGORY_KIND.get(c)
        for letter, name, opts, _, translate in (spotnet.POST_KINDS[kind][3] if kind else []):
            o = [[k, tr(v) if translate else v] for k, v in opts.items()]
            if name == "Genre":
                o.sort(key=lambda x: x[1].casefold())
            rows.append({"letter": letter, "label": tr(name), "options": o, "genre": name == "Genre"})
        rows.sort(key=lambda r: not r["genre"])
        sub[c] = rows
    return {
        "categories": [{"key": c, "label": tr(spotnet.CATEGORY_LABELS[c])} for c in spotnet.CATEGORIES],
        "sub": sub, "icons": ICONS, "days": list(DAYS), "resolutions": list(RESOLUTIONS),
    }


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if v in (0, 1):
        return bool(v)
    raise FilterError(N_("Ongeldig filter"))


def _int_list(v, allowed) -> list[int]:
    if not isinstance(v, list) or len(v) > 100:
        raise FilterError(N_("Ongeldig filter"))
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, int) or x not in allowed:
            raise FilterError(N_("Ongeldig filter"))
        if x not in out:
            out.append(x)
    return out


def _text_list(v, check, limit_text: str) -> list[str]:
    if isinstance(v, str):  # "naam1, naam2" uit een invoerveld
        v = [x for x in re.split(r"[,\n]", v)]
    if not isinstance(v, list):
        raise FilterError(N_("Ongeldig filter"))
    out: list[str] = []
    for x in v:
        if not isinstance(x, str):
            raise FilterError(N_("Ongeldig filter"))
        x = x.strip()
        if not x:
            continue
        if not check(x):
            raise FilterError(limit_text, value=x[:40])
        if x.lower() not in (o.lower() for o in out):
            out.append(x)
    if len(out) > LIST_MAX:
        raise FilterError(N_("Hooguit {n} afzenders of spotter-ID's per filter"), n=LIST_MAX)
    return out


def _size(v) -> float | None:
    if v in (None, ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise FilterError(N_("Grootte: vul een getal in (GB)")) from None
    if not 0 <= f <= SIZE_MAX_GB or f != f:
        raise FilterError(N_("Grootte: vul een getal in (GB)"))
    return round(f, 3)


def clean_spec(raw) -> dict:
    """Een spec uit de interface of uit een bestand: nagekeken en volledig (met alle sleutels). FilterError als er
    iets niet klopt. Onbekende sleutels zijn een fout (liever dan stil negeren: een typfout valt dan op)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise FilterError(N_("Ongeldig filter")) from None
    if not isinstance(raw, dict) or set(raw) - set(EMPTY_SPEC):
        raise FilterError(N_("Ongeldig filter"))
    spec = dict(EMPTY_SPEC)
    cat = raw.get("category", "") or ""
    if cat not in ("", *spotnet.CATEGORIES):
        raise FilterError(N_("Onbekende categorie"))
    spec["category"] = cat
    sub = raw.get("sub") or {}
    if not isinstance(sub, dict):
        raise FilterError(N_("Ongeldig filter"))
    fields = {letter: opts for letter, _, opts in sub_fields(cat)}
    clean_sub = {}
    for letter, sel in sub.items():
        if letter not in fields or not isinstance(sel, dict) or set(sel) - {"in", "out"}:
            raise FilterError(N_("Ongeldig filter"))
        inc = _int_list(sel.get("in", []), fields[letter])
        exc = [x for x in _int_list(sel.get("out", []), fields[letter]) if x not in inc]
        if inc or exc:
            clean_sub[letter] = {"in": inc, "out": exc}
    spec["sub"] = clean_sub
    q = raw.get("q", "") or ""
    if not isinstance(q, str) or len(q) > Q_MAX:
        raise FilterError(N_("Zoekwoorden: hooguit {n} tekens"), n=Q_MAX)
    spec["q"] = " ".join(q.split())
    spec["desc"] = _bool(raw.get("desc", False)) and bool(spec["q"])
    spec["posters"] = _text_list(raw.get("posters", []), lambda x: len(x) <= POSTER_MAX and x.isprintable(),
                                 N_("Ongeldige afzender: {value}"))
    spec["spotters"] = _text_list(raw.get("spotters", []), SPOTTER_RE.fullmatch, N_("Ongeldig spotter-ID: {value}"))
    days = raw.get("days", 0) or 0
    if isinstance(days, bool) or days not in DAYS:
        raise FilterError(N_("Ongeldig filter"))
    spec["days"] = days
    res = raw.get("min_res", 0) or 0
    if isinstance(res, bool) or res not in RESOLUTIONS:
        raise FilterError(N_("Ongeldig filter"))
    spec["min_res"] = res
    spec["nlsub"] = _bool(raw.get("nlsub", False))
    spec["hide_dl"] = _bool(raw.get("hide_dl", False))
    spec["size_min"], spec["size_max"] = _size(raw.get("size_min")), _size(raw.get("size_max"))
    if spec["size_min"] is not None and spec["size_max"] is not None and spec["size_min"] > spec["size_max"]:
        raise FilterError(N_("Grootte: 'van' is groter dan 'tot'"))
    return spec


def clean_filter(raw: dict) -> dict:
    """Naam, pictogram, 'nieuw tonen' en de spec van een filter, nagekeken."""
    if not isinstance(raw, dict):
        raise FilterError(N_("Ongeldig filter"))
    name = raw.get("name", "")
    if not isinstance(name, str) or not name.strip():
        raise FilterError(N_("Geef het filter een naam"))
    name = " ".join(name.split())
    if len(name) > NAME_MAX:
        raise FilterError(N_("Naam: hooguit {n} tekens"), n=NAME_MAX)
    if not name.isprintable():
        raise FilterError(N_("Ongeldige tekens in de naam"))
    icon = raw.get("icon", "") or ""
    if icon not in ICONS:
        raise FilterError(N_("Kies een pictogram uit de lijst"))
    return {"name": name, "icon": icon, "show_new": _bool(raw.get("show_new", True)),
            "spec": clean_spec(raw.get("spec", {}))}


def spec_where(spec: dict) -> tuple[list[str], list]:
    """Extra voorwaarden (op de spots-tabel als s) voor alles wat niet al een eigen parameter van de lijst is:
    subcategorieën, afzenders, spotter-ID's en grootte."""
    where: list[str] = []
    args: list = []
    for letter, sel in sorted(spec.get("sub", {}).items()):
        path = f"$.{letter}"  # letter komt uit sub_fields (a-z), en gaat toch als parameter mee
        if sel.get("in"):
            where.append(f"EXISTS (SELECT 1 FROM json_each(s.subcats, ?) WHERE value IN ({','.join('?' * len(sel['in']))}))")
            args += [path, *sel["in"]]
        if sel.get("out"):
            where.append(f"NOT EXISTS (SELECT 1 FROM json_each(s.subcats, ?) WHERE value IN ({','.join('?' * len(sel['out']))}))")
            args += [path, *sel["out"]]
    if spec.get("posters"):
        where.append(f"s.poster COLLATE NOCASE IN ({','.join('?' * len(spec['posters']))})")
        args += spec["posters"]
    if spec.get("spotters"):
        where.append(f"s.key_id IN (SELECT id FROM spot_keys WHERE spotter IN ({','.join('?' * len(spec['spotters']))}))")
        args += spec["spotters"]
    if spec.get("size_min") is not None:
        where.append("s.size >= ?")
        args.append(int(spec["size_min"] * (1 << 30)))
    if spec.get("size_max") is not None:
        where.append("s.size <= ?")
        args.append(int(spec["size_max"] * (1 << 30)))
    return where, args


def export_doc(rows: list[dict], app_version: str) -> dict:
    """Bestand met filters (Instellingen > Mijn filters > Exporteren)."""
    return {"format": "spotvervanger-filters", "version": 1, "app_version": app_version,
            "filters": [{"name": r["name"], "icon": r["icon"], "show_new": bool(r["show_new"]), "spec": r["spec"]}
                        for r in rows]}


def import_doc(raw) -> list[dict]:
    """Filters uit een exportbestand, nagekeken. FilterError als het bestand niet klopt."""
    if not isinstance(raw, dict) or raw.get("format") != "spotvervanger-filters":
        raise FilterError(N_("Dit is geen filterbestand van Spotvervanger"))
    if not isinstance(raw.get("version"), int) or raw["version"] > 1:
        raise FilterError(N_("Dit filterbestand komt uit een nieuwere versie van Spotvervanger"))
    items = raw.get("filters")
    if not isinstance(items, list) or len(items) > MAX_FILTERS:
        raise FilterError(N_("Dit is geen filterbestand van Spotvervanger"))
    return [clean_filter(f) for f in items]
