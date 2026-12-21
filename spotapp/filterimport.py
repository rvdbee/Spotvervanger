"""Filters overnemen uit Spotweb en Spotnet (sinds 9.6).

Spotweb: het XML-bestand van "Download your filters" (<spotwebfilter>, versie 1.0). Per filter een boom met
categorieën ("cat0_z1_a9" = beeld, type serie, formaat x264; type include, exclude of strongnot) en waarden
(veld:operator:en/of:waarde voor titel, afzender, tag, spotter-ID, grootte en datum). Filters kunnen in elkaar
zitten (parent); een filter met filters eronder wordt een map.

Spotnet: filters.xml uit de instellingenmap van Spotnet (meestal C:\\ProgramData\\Spotnet). Per <Filter> een naam
en een zoekopdracht in de taal van Spotnet, bijvoorbeeld "cat = 6", "cats MATCH '6a9 OR 6a6'",
"subject MATCH 'foo'", "sender MATCH 'naam'", "tag MATCH 'x'" of "date > ([SN:DATE] - 86400)".

Hier wordt alleen gelezen en omgezet: het resultaat is per filter een voorstel (naam, pictogram, map, spec) met wat
er niet overkwam. De gebruiker kiest daarna zelf welke hij toevoegt; elk filter gaat dan nog een keer door
filters.clean_filter. Het bestand wordt veilig gelezen (defusedxml: geen DTD, entiteiten of verwijzingen naar
buiten) en er wordt nooit iets uit uitgevoerd.
"""
from __future__ import annotations

import math
import re

from defusedxml import ElementTree as SafeET

from . import filters as myfilters
from . import spotnet
from .i18n import N_

MAX_BYTES = 1 << 20     # zo groot is een filterbestand nooit
MAX_ITEMS = 500         # zoveel filters lezen we hooguit uit één bestand

# Spotweb en Spotnet: hoofdcategorie + type (z) -> onze categorie
SPOTWEB_CATS = {(0, 0): "films", (0, 1): "series", (0, 2): "boeken", (0, 3): "erotiek"}
SPOTWEB_HEAD = {1: "muziek", 2: "spellen", 3: "applicaties"}
# Spotnet ("cat = N", en de cijfers voor de subcategorieën in "cats MATCH '6a9'")
SPOTNET_CATS = {1: "films", 2: "muziek", 3: "spellen", 4: "applicaties", 5: "boeken", 6: "series", 9: "erotiek"}

SPOTWEB_ICONS = {"film": "🎬", "divx": "🎬", "wmv": "🎬", "mpg": "🎬", "dvd": "🎬", "bluray": "🍿", "hd": "🍿",
                 "tv": "📺", "book": "📚", "music": "🎵", "ipod": "🎧", "female": "🔞", "controller": "🎮",
                 "playstation": "🎮", "xbox": "🎮", "nintendo_ds": "🎮", "nintendo_wii": "🎮",
                 "application": "💻", "windows": "💻", "vista": "💻", "linux": "💻", "apple": "💻", "phone": "📷",
                 "pda": "💻", "picture": "📷"}
SPOTNET_ICONS = {"video": "🎬", "series": "📺", "books": "📚", "audio": "🎵", "games": "🎮", "applications": "💻",
                 "x": "🔞", "people": "🕵️", "tag": "📌"}


class ImportError_(ValueError):
    """Het bestand is niet te lezen (Nederlandse tekst; app.py vertaalt hem)."""


def _note(text: str, **values) -> tuple[str, dict]:
    return text, values


class Draft:
    """Een filter in wording: per categorie de subcategorieën, plus de rest van de spec."""

    def __init__(self):
        self.cats: dict[str, dict[str, dict[str, list[int]]]] = {}   # categorie -> letter -> in/out
        self.all_cats = False                                         # geen categorie: Alles
        self.words: list[str] = []
        self.posters: list[str] = []
        self.spotters: list[str] = []
        self.days = 0
        self.size_min: float | None = None
        self.size_max: float | None = None
        self.notes: list[tuple[str, dict]] = []
        self.broken: tuple[str, dict] | None = None   # reden waarom dit filter niet over kan komen

    def cat(self, name: str) -> dict:
        return self.cats.setdefault(name, {})

    def sub(self, cat: str, letter: str, value: int, out: bool = False):
        fields = {f[0]: f[2] for f in myfilters.sub_fields(cat)}
        if letter not in fields:
            if letter != "z":  # het type zit al in de categorie
                self.notes.append(_note(N_("Subcategorie {code} kent Spotvervanger niet; overgeslagen"),
                                        code=f"{letter}{value}"))
            self.cat(cat)
            return
        code, value = f"{letter}{value}", myfilters.choice_for(cat, letter, value)  # een oud nummer telt als de keuze van nu
        if value not in fields[letter]:
            self.notes.append(_note(N_("Subcategorie {code} kent Spotvervanger niet; overgeslagen"), code=code))
            self.cat(cat)
            return
        sel = self.cat(cat).setdefault(letter, {"in": [], "out": []})
        lst = sel["out" if out else "in"]
        if value not in lst:
            lst.append(value)

    def specs(self) -> list[tuple[str, dict]]:
        """(categorie, spec) per categorie: een filter met meerdere categorieën wordt er een per categorie."""
        base = dict(myfilters.EMPTY_SPEC)
        base.update(q=" ".join(self.words)[:myfilters.Q_MAX], posters=self.posters[:myfilters.LIST_MAX],
                    spotters=self.spotters[:myfilters.LIST_MAX], days=self.days, size_min=self.size_min,
                    size_max=self.size_max)
        cats = [c for c in self.cats if c] if not self.all_cats else []
        if not cats:
            return [("", base)]
        out = []
        for c in cats:
            sub = {k: {"in": v["in"], "out": [x for x in v["out"] if x not in v["in"]]}
                   for k, v in self.cats[c].items() if v["in"] or v["out"]}
            out.append((c, {**base, "category": c, "sub": sub}))
        return out


def _round_days(days: float) -> int:
    """Een periode in dagen naar de dichtstbijzijnde keuze die even lang of langer is (0 = alles)."""
    if days <= 0:
        return 0
    for d in myfilters.DAYS:
        if d and days <= d:
            return d
    return 0


_UNITS = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}


def _bytes(value: str) -> int | None:
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([kmgt])?b?\s*", value or "", re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    return int(n * _UNITS.get((m.group(2) or "").lower(), 1))


def _gb(n: int) -> float:
    return round(min(n / (1 << 30), myfilters.SIZE_MAX_GB), 3)


def _clean_word(w: str) -> str:
    return " ".join(w.replace('"', " ").replace("*", " ").split())


def _result(name: str, icon: str, folder: dict | None, draft: Draft, plain_label: str = "") -> list[dict]:
    """Voorstel(len) voor de interface. Gaat de spec niet door clean_spec, dan kan dit filter niet over."""
    out = []
    specs = draft.specs() if not draft.broken else [("", dict(myfilters.EMPTY_SPEC))]
    for cat, spec in specs:
        notes = list(draft.notes)
        label = name if len(specs) == 1 else f"{name} ({spotnet.CATEGORY_LABELS[cat]})"
        if len(specs) > 1:
            notes.insert(0, _note(N_("Meerdere categorieën: wordt een filter per categorie")))
        item = {"name": label[:myfilters.NAME_MAX].strip() or "?", "icon": icon, "folder": folder,
                "show_new": True, "spec": spec, "notes": notes, "skip": draft.broken, "on": True}
        if not draft.broken:
            try:
                item["spec"] = myfilters.clean_spec(spec)
            except myfilters.FilterError as e:
                item["skip"] = (str(e), e.values)
        if item["skip"]:
            item["on"] = False
        elif _plain(item["spec"]):
            item["on"] = False
            notes.append(_note(N_("Gelijk aan de categorie {cat} links; niet aangevinkt"),
                               cat=spotnet.CATEGORY_LABELS.get(item["spec"]["category"], "")))
        out.append(item)
    return out


def _plain(spec: dict) -> bool:
    """Alleen een categorie, verder niets: dat staat al links in de zijbalk."""
    return bool(spec["category"]) and {k: v for k, v in spec.items() if k != "category"} == \
        {k: v for k, v in myfilters.EMPTY_SPEC.items() if k != "category"}


# ---------- Spotweb ----------
_SW_ITEM = re.compile(r"cat(\d)(?:_z(\d|z))?(?:_([a-z])(\d+)?)?")


def _spotweb_tree(draft: Draft, items: list[tuple[str, str]]):
    for kind, text in items:
        code = text.strip().lstrip("!~")
        m = _SW_ITEM.fullmatch(code)
        if not m:
            draft.notes.append(_note(N_("Onderdeel {code} overgeslagen"), code=code[:30]))
            continue
        head, z, letter, value = int(m.group(1)), m.group(2), m.group(3), m.group(4)
        out = kind in ("exclude", "strongnot")
        if head == 0:
            if z is None or z == "z":
                cats = list(SPOTWEB_CATS.values())  # heel 'beeld': alle vier
            elif (0, int(z)) in SPOTWEB_CATS:
                cats = [SPOTWEB_CATS[(0, int(z))]]
            else:
                draft.notes.append(_note(N_("Onderdeel {code} overgeslagen"), code=code[:30]))
                continue
        elif head in SPOTWEB_HEAD:
            cats = [SPOTWEB_HEAD[head]]
            if head == 1 and z not in (None, "z"):  # muziek: het type (album, liveset...) is een subcategorie
                if out and letter is None:
                    draft.sub(cats[0], "z", int(z), out=True)
                    continue
                draft.sub(cats[0], "z", int(z))
        else:
            draft.notes.append(_note(N_("Onderdeel {code} overgeslagen"), code=code[:30]))
            continue
        for c in cats:
            if letter is None:
                if out:  # een hele categorie uitsluiten: die komt gewoon niet mee
                    draft.cats.pop(c, None)
                else:
                    draft.cat(c)
            elif value is None:
                if not out:
                    draft.cat(c)  # alles uit één subcategorie: geen beperking
            else:
                draft.sub(c, letter, int(value), out=out)


def _spotweb_values(draft: Draft, values: list[dict]):
    texts: dict[str, list[tuple[str, str]]] = {}
    for v in values:
        field, op, boolop, value = (v.get(k, "") for k in ("fieldname", "operator", "booloper", "value"))
        field, boolop = field.lower(), (boolop or "DEF").upper()
        if not value.strip():
            continue
        if field in ("title", "titel", "tag", "poster"):
            texts.setdefault(field, []).append((boolop, value))
        elif field in ("spotterid", "userid"):
            if myfilters.SPOTTER_RE.fullmatch(value.strip()):
                draft.spotters.append(value.strip())
            else:
                draft.notes.append(_note(N_("Spotter-ID {x} klopt niet; overgeslagen"), x=value[:20]))
        elif field == "filesize":
            n = _bytes(value)
            if n is None or op not in (">", ">=", "<", "<="):
                draft.notes.append(_note(N_("Grootte {x} overgeslagen"), x=f"{op} {value}"[:30]))
            elif op.startswith(">"):
                draft.size_min = _gb(n)
            else:
                draft.size_max = _gb(n)
        elif field == "date":
            m = re.fullmatch(r"\s*-\s*(\d+)\s*(hour|day|week|month|year)s?\s*", value, re.I)
            if op in (">", ">=") and m:
                per = {"hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}[m.group(2).lower()]
                draft.days = _round_days(int(m.group(1)) * per)
                if draft.days == 0:
                    draft.notes.append(_note(N_("Periode langer dan een jaar: wordt alles")))
            else:
                draft.notes.append(_note(N_("Datum {x} overgeslagen (alleen 'de laatste ... dagen' kan)"),
                                         x=f"{op} {value}"[:30]))
        else:
            draft.notes.append(_note(N_("Zoeken op {x} kan niet in Spotvervanger; overgeslagen"), x=field[:20]))
    for field, vals in texts.items():
        ors = len(vals) > 1 and any(b == "OR" for b, _ in vals)
        if field == "poster":
            draft.posters += [_clean_word(x) for _, x in vals if _clean_word(x)]
            continue
        if ors:
            draft.notes.append(_note(N_("Zoekwoorden met OF ertussen: overgeslagen ({x})"),
                                     x=", ".join(x for _, x in vals)[:60]))
            continue
        for _, x in vals:
            if _clean_word(x):
                draft.words.append(_clean_word(x))
        if field == "tag":
            draft.notes.append(_note(N_("Tag wordt een zoekwoord (in titel, afzender en tag)")))


def parse_spotweb(root) -> list[dict]:
    if root.findtext("version", "").strip() != "1.0":
        raise ImportError_(N_("Dit Spotweb-bestand heeft een onbekende versie"))
    raw = []
    for el in root.findall("./filters/filter")[:MAX_ITEMS]:
        raw.append({
            "id": el.findtext("id", "").strip(), "title": el.findtext("title", "").strip(),
            "icon": el.findtext("icon", "").strip(), "parent": el.findtext("parent", "").strip() or "0",
            "order": el.findtext("order", "").strip(), "notify": el.findtext("enablenotify", "").strip(),
            "tree": [(i.get("type", "include"), i.text or "") for i in el.findall("./tree/item")],
            "values": [{k: (i.findtext(k) or "") for k in ("fieldname", "operator", "booloper", "value")}
                       for i in el.findall("./values/item")],
            "sort": bool(el.findall("./sort/item")),
        })
    ids = {f["id"] for f in raw}
    kids: dict[str, list[dict]] = {}
    for f in raw:
        parent = f["parent"] if f["parent"] in ids and f["parent"] != f["id"] else "0"
        kids.setdefault(parent, []).append(f)
    order = lambda f: (int(f["order"]) if f["order"].lstrip("-").isdigit() else 0)  # noqa: E731
    out: list[dict] = []
    seen: set[str] = set()

    def walk(f: dict, folder: dict | None):
        if f["id"] in seen:  # een kringetje in parent: niet eindeloos
            return
        seen.add(f["id"])
        children = sorted(kids.get(f["id"], []), key=order)
        icon = SPOTWEB_ICONS.get(f["icon"].rsplit(".", 1)[0].lower(), "")
        if folder is None and children:  # een filter met filters eronder: een map
            folder = {"name": (f["title"] or "?")[:myfilters.NAME_MAX], "icon": icon}
        if f["tree"] or any(v["value"].strip() for v in f["values"]) or not children:
            d = Draft()
            _spotweb_tree(d, f["tree"])
            _spotweb_values(d, f["values"])
            if not f["tree"]:
                d.all_cats = True
            if f["sort"]:
                d.notes.append(_note(N_("Sortering overgeslagen")))
            if f["notify"] in ("1", "true"):
                d.notes.append(_note(N_("Melding overgeslagen")))
            out.extend(_result(f["title"] or "?", icon, folder, d))
        for ch in children:
            walk(ch, folder)

    for f in sorted(kids.get("0", []), key=order):
        walk(f, None)
    return out


# ---------- Spotnet ----------
_TOKEN = re.compile(r"\s*(\(|\)|'(?:[^']|'')*'|\[SN:[A-Z]+\]|>=|<=|<>|!=|=|>|<|-|\+|\d+|[A-Za-z_][A-Za-z_0-9.]*)", re.S)


def _tokens(q: str) -> list[str]:
    out, i = [], 0
    while i < len(q):
        m = _TOKEN.match(q, i)
        if not m:
            if q[i:].strip():
                raise ValueError(q[i:i + 20])
            break
        out.append(m.group(1))
        i = m.end()
    return out


class _Parser:
    """Een kleine lezer voor de zoekopdrachten van Spotnet: OR, AND, NOT, haakjes en losse voorwaarden."""

    def __init__(self, toks: list[str]):
        self.t, self.i = toks, 0

    def peek(self, up: bool = True) -> str:
        if self.i >= len(self.t):
            return ""
        return self.t[self.i].upper() if up else self.t[self.i]

    def take(self) -> str:
        tok = self.t[self.i]
        self.i += 1
        return tok

    def expr(self):
        node = self.term()
        while self.peek() == "OR":
            self.take()
            node = ("or", node, self.term())
        return node

    def term(self):
        node = self.factor()
        while self.peek() == "AND":
            self.take()
            node = ("and", node, self.factor())
        return node

    def factor(self):
        if self.peek() == "NOT":
            self.take()
            return ("not", self.factor())
        if self.peek() == "(":
            self.take()
            node = self.expr()
            if self.peek() != ")":
                raise ValueError("haakje")
            self.take()
            return node
        field = self.take().lower()
        if field == "docid" and self.peek() == "IN":  # docid IN (SELECT docid FROM search WHERE ...)
            self.take()
            for want in ("(", "SELECT", "DOCID", "FROM", "SEARCH", "WHERE"):
                if self.peek() != want:
                    raise ValueError(want)
                self.take()
            node = self.expr()
            if self.peek() != ")":
                raise ValueError("haakje")
            self.take()
            return node
        op = self.take().upper()
        rest, depth = [], 0
        while self.peek() not in ("", "AND", "OR") and (self.peek() != ")" or depth):
            tok = self.take()
            depth += {"(": 1, ")": -1}.get(tok, 0)
            rest.append(tok)
        if depth or not rest or op in ("=", ">", "<") and rest[0] in ("=", ">", "<"):
            raise ValueError(field)
        return ("cond", field, op, rest)


def _fts_groups(text: str) -> list[list[str]]:
    """Een "cats MATCH"-tekst als OF-lijst van EN-groepen (elke groep een lijst codes, met een - ervoor = niet).
    (6a9 OR 6a6) AND 6d11 -> [['6a9|6a6', '6d11']]: binnen een groep gaat een OF tussen haakjes mee als '|'."""
    toks = re.findall(r"\(|\)|[^\s()]+", text)
    groups: list[list[str]] = [[]]
    depth, buf = 0, []
    for tok in toks:
        if tok == "(":
            depth += 1
            continue
        if tok == ")":
            depth = max(0, depth - 1)
            if depth == 0 and buf:
                groups[-1].append("|".join(buf))
                buf = []
            continue
        up = tok.upper()
        if up == "AND":
            continue
        if up == "OR":
            if depth == 0:
                groups.append([])
            continue
        if depth:
            buf.append(tok)
        else:
            groups[-1].append(tok)
    return [g for g in groups if g]


_CODE = re.compile(r"(-?)(\d)([a-z])?(\d+)?")


def _spotnet_cats(draft: Draft, text: str, negate: bool = False):
    groups = _fts_groups(text)
    if len(groups) > 1:
        # OF tussen groepen in verschillende categorieën: een filter per categorie (dat klopt precies). OF tussen
        # verschillende soorten subcategorie in dezelfde categorie kan niet precies: dan moeten ze allebei.
        per_cat: dict[str, set] = {}
        for g in groups:
            for part in g:
                for code in part.split("|"):
                    m = _CODE.fullmatch(code)
                    if m and m.group(3):
                        per_cat.setdefault(m.group(2), set()).add((id(g), m.group(3)))
        if any(len({letter for _, letter in v}) > 1 and len({gid for gid, _ in v}) > 1 for v in per_cat.values()):
            draft.notes.append(_note(N_("Combinatie van subcategorieën vereenvoudigd")))
    for g in groups:
        for part in g:
            for code in part.split("|"):
                m = _CODE.fullmatch(code.strip("'\""))
                if not m or int(m.group(2)) not in SPOTNET_CATS:
                    draft.notes.append(_note(N_("Onderdeel {code} overgeslagen"), code=code[:30]))
                    continue
                cat = SPOTNET_CATS[int(m.group(2))]
                out = negate or m.group(1) == "-"
                if m.group(3) and m.group(4):
                    draft.sub(cat, m.group(3), int(m.group(4)), out=out)
                elif not out:
                    draft.cat(cat)


def _spotnet_cond(draft: Draft, node, negate: bool = False):
    kind = node[0]
    if kind == "and":
        _spotnet_cond(draft, node[1], negate)
        _spotnet_cond(draft, node[2], negate)
        return
    if kind == "not":
        _spotnet_cond(draft, node[1], not negate)
        return
    if kind == "or":
        # OF tussen twee categorieën of subcategorieën kan (een filter per categorie); de rest niet precies
        parts = []

        def flat(n):
            if n[0] == "or":
                flat(n[1])
                flat(n[2])
            else:
                parts.append(n)
        flat(node)
        if all(p[0] == "cond" and p[1] in ("cat", "cats") for p in parts) and not negate:
            for p in parts:
                _spotnet_cond(draft, p)
            return
        draft.broken = _note(N_("Deze combinatie met OF kan Spotvervanger niet overnemen"))
        return
    _, field, op, rest = node
    value = rest[0] if rest else ""
    text = value[1:-1].replace("''", "'") if value.startswith("'") else value
    if field == "cat" and op == "=" and value.isdigit():
        if int(value) not in SPOTNET_CATS:
            draft.broken = _note(N_("Onbekende categorie {x}"), x=value[:10])
        elif negate:
            draft.notes.append(_note(N_("'Niet in categorie' overgeslagen")))
        else:
            draft.cat(SPOTNET_CATS[int(value)])
    elif field in ("cats", "search") and op == "MATCH":
        _spotnet_cats(draft, re.sub(r"^cats:", "", text.strip()), negate)
    elif field in ("subject", "title") and op == "MATCH":
        word = _clean_word(text)
        if negate:
            draft.words += ["-" + w for w in word.split()]
        elif word:
            draft.words.append(word)
    elif field in ("sender", "poster") and op in ("MATCH", "="):
        name = _clean_word(text)
        if negate:
            draft.notes.append(_note(N_("'Niet van afzender' overgeslagen")))
        elif name:
            draft.posters.append(name)
    elif field == "tag" and op in ("MATCH", "=", "LIKE"):
        word = _clean_word(text.replace("%", " "))
        if word and not negate:
            draft.words.append(word)
            draft.notes.append(_note(N_("Tag wordt een zoekwoord (in titel, afzender en tag)")))
    elif field == "rowid" and "[SN:NEW]" in rest:
        draft.notes.append(_note(N_("'Alleen nieuw' overgeslagen: Spotvervanger toont het aantal nieuwe spots bij "
                                    "het filter")))
    elif field in ("date", "stamp") and op in (">", ">=") and "[SN:DATE]" in rest:
        secs = [int(x) for x in rest if x.isdigit()]
        draft.days = _round_days(math.ceil(secs[0] / 86400)) if secs else 0
    elif field in ("size", "filesize") and op in (">", ">=", "<", "<=") and value.isdigit():
        if op.startswith(">"):
            draft.size_min = _gb(int(value))
        else:
            draft.size_max = _gb(int(value))
    else:
        draft.notes.append(_note(N_("Voorwaarde {x} overgeslagen"), x=" ".join([field, op, *rest])[:40]))


def parse_spotnet(root) -> list[dict]:
    out = []
    for el in list(root)[:MAX_ITEMS]:
        if el.tag.lower() != "filter":
            continue
        if (el.get("Visible") or "").lower() == "false":
            continue  # ook in Spotnet verborgen (zoals de vaste filters Nieuw en Vandaag)
        name = " ".join((el.get("Name") or "").split()) or "?"
        img = re.sub(r"\d*\.\w+$", "", (el.get("Image") or "").replace("\\", "/").rsplit("/", 1)[-1]).lower()
        query = "".join(el.itertext()).strip()
        d = Draft()
        if not query:
            d.all_cats = True
        else:
            try:
                p = _Parser(_tokens(query))
                node = p.expr()
                if p.peek():
                    raise ValueError(p.peek())
                _spotnet_cond(d, node)
            except (ValueError, IndexError):
                d.broken = _note(N_("Deze zoekopdracht kan Spotvervanger niet lezen"))
        if not d.cats:
            d.all_cats = True
        if query and not d.broken and d.all_cats and not (d.words or d.posters or d.spotters or d.days
                                                           or d.size_min is not None or d.size_max is not None):
            d.broken = _note(N_("Niets van deze zoekopdracht kan Spotvervanger overnemen"))
        out.extend(_result(name, SPOTNET_ICONS.get(img, ""), None, d))
    return out


def parse(data: bytes) -> tuple[str, list[dict]]:
    """('spotweb' of 'spotnet', voorstellen) uit een XML-bestand. ImportError_ als het niet te lezen is."""
    if len(data) > MAX_BYTES:
        raise ImportError_(N_("Dit bestand is te groot voor een filterbestand"))
    try:
        root = SafeET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception:  # noqa: BLE001 - kapot XML, of een DTD/entiteit (defusedxml weigert die)
        raise ImportError_(N_("Dit is geen filterbestand van Spotweb of Spotnet")) from None
    if root.tag == "spotwebfilter":
        return "spotweb", parse_spotweb(root)
    if any(el.tag.lower() == "filter" for el in root):
        return "spotnet", parse_spotnet(root)
    raise ImportError_(N_("Dit is geen filterbestand van Spotweb of Spotnet"))
