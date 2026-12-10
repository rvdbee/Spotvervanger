"""Vertalingen.

De teksten in de code zijn Nederlands. static/lang/<code>.json vertaalt ze: elke regel is
"Nederlandse tekst": "vertaling". Een taal toevoegen is één bestand erbij (kopieer en vertaal
en.json); ontbreekt een tekst in dat bestand, dan blijft hij Nederlands. Plaatshouders als {n}
blijven staan. Sleutels die met _ beginnen zijn instellingen van de taal (naam, getallen, datum).

De taal geldt per verzoek: de keuze in Instellingen, anders die van de browser (Accept-Language).
Meldingen uit de kern (fouten, voortgang van het ophalen) blijven Nederlands en worden pas aan de
rand, in de API, vertaald. N_() markeert zulke teksten, zodat de test kan nagaan dat elke tekst
een vertaling heeft.
"""
from __future__ import annotations

import contextvars
import json
import locale
import os
import re
import time
from pathlib import Path

from . import runtime

LANG_DIR = Path(__file__).parent / "static" / "lang"
BASE = "nl"
BASE_NAME = "Nederlands"
_current = contextvars.ContextVar("spotapp_lang", default=BASE)
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_CODE = re.compile(r"(\d{1,3}) (.+)", re.S)


def N_(text: str) -> str:
    """Markeert een Nederlandse tekst die pas later (in de API) vertaald wordt."""
    return text


def _load() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for p in sorted(LANG_DIR.glob("*.json")):
        code = p.stem.lower()
        if code == BASE:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # kapot bestand: die taal overslaan
        if isinstance(d, dict):
            out[code] = {str(k): str(v) for k, v in d.items()}
    return out


_TABLES = _load()
_PATTERNS: dict[str, list] = {}
FALLBACK = "en" if "en" in _TABLES else BASE  # voor browsers in een taal die we (nog) niet hebben


def known(code: str | None) -> bool:
    return code == BASE or code in _TABLES


def languages() -> list[dict]:
    return [{"code": BASE, "name": BASE_NAME}] + [
        {"code": c, "name": t.get("_name", c)} for c, t in sorted(_TABLES.items())]


def table(code: str | None = None) -> dict[str, str]:
    return _TABLES.get(code or current(), {})


def current() -> str:
    return _current.get()


def use(code: str | None):
    """Zet de taal voor dit verzoek (of deze thread). Geeft een token voor reset()."""
    return _current.set(code if known(code) else BASE)


def reset(token) -> None:
    _current.reset(token)


def _fill(text: str, values: dict) -> str:
    if not values:
        return text
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def tr(text: str, /, **values) -> str:
    """De tekst in de huidige taal, met {plaatshouders} ingevuld."""
    code = current()
    if code != BASE:
        text = _TABLES.get(code, {}).get(text, text)
    return _fill(text, values)


def _pattern_list(code: str) -> list:
    """Teksten met plaatshouders als zoekpatroon, om een al ingevulde melding te herkennen."""
    if code not in _PATTERNS:
        pats = []
        for k, v in _TABLES.get(code, {}).items():
            if k.startswith("_") or "{" not in k:
                continue
            rx = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+?)", re.escape(k))
            try:
                pats.append((re.compile(rx, re.S), v))
            except re.error:  # dezelfde plaatshouder twee keer: niet als patroon bruikbaar
                pass
        _PATTERNS[code] = pats
    return _PATTERNS[code]


def _lookup(text: str, code: str) -> str | None:
    t = _TABLES.get(code, {})
    if text in t:
        return t[text]
    for rx, v in _pattern_list(code):
        m = rx.fullmatch(text)
        if m:  # een ingevulde waarde die zelf een bekende tekst is (bijv. de naam van een veld), ook vertalen
            return _fill(v, {k: t.get(x, x) for k, x in m.groupdict().items()})
    return None


def tr_msg(text) -> str:
    """Vertaalt een melding uit de kern, bijv. '481 Inloggen mislukt: Authentication failed'.
    Een NNTP-code vooraan blijft staan (behalve 0, die zegt niets); na ': ' volgt vaak het
    antwoord van een server, dat blijft zoals het is."""
    text = str(text or "")
    code = ""
    m = _CODE.fullmatch(text)
    if m:
        code, text = ("" if m.group(1) == "0" else m.group(1) + " "), m.group(2)
    lang = current()
    if lang == BASE:
        return code + text
    hit = _lookup(text, lang)
    if hit is None:
        head, sep, tail = text.partition(": ")
        if sep:
            head_tr, tail_tr = _lookup(head, lang), _lookup(tail, lang)
            if head_tr is not None or tail_tr is not None:
                hit = (head if head_tr is None else head_tr) + sep + (tail if tail_tr is None else tail_tr)
    return code + (text if hit is None else hit)


def num(n) -> str:
    """Getal met scheidingsteken voor duizendtallen: 12.345 (nl) of 12,345 (en)."""
    return f"{int(n):,}".replace(",", table().get("_thousands", "."))


def date(stamp: int) -> str:
    return time.strftime(table().get("_date", "%d-%m-%Y"), time.localtime(stamp))


def fmt(template: str, values: dict | None = None) -> str:
    """Een bewaarde melding (Nederlands sjabloon + waarden) in de huidige taal."""
    out = {}
    for k, v in (values or {}).items():
        if k == "date":
            out[k] = date(v) if v else "..."
        elif k == "err":
            out[k] = tr_msg(v)
        elif isinstance(v, bool) or not isinstance(v, (int, float)):
            out[k] = v
        elif isinstance(v, float):
            out[k] = f"{v:.0f}"
        else:
            out[k] = num(v)
    return tr(template, **out)


def from_accept(header: str | None) -> str | None:
    """De best passende taal uit de Accept-Language-header van de browser."""
    if not header:
        return None
    prefs = []
    for i, part in enumerate(header.split(",")):
        code, *params = [x.strip() for x in part.split(";")]
        q = 1.0
        for p in params:
            if p.startswith("q="):
                try:
                    q = float(p[2:])
                except ValueError:
                    q = 0.0
        code = code.lower().split("-")[0]
        if code and q > 0:
            prefs.append((-q, i, code))
    for _, _, code in sorted(prefs):
        if known(code):
            return code
    return FALLBACK


def resolve(choice: str | None, accept: str | None = None) -> str:
    """Taal van een verzoek: de keuze in Instellingen, anders die van de browser, anders Nederlands."""
    choice = (choice or "").lower()
    if known(choice):
        return choice
    return from_accept(accept) or BASE


def system_lang() -> str:
    """Taal van de computer (voor het zwarte venster, waar geen browser bij is)."""
    names = []
    if runtime.windows():
        try:
            import ctypes
            names.append(locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), ""))
        except Exception:  # noqa: BLE001
            pass
    names += [os.environ.get(v, "") for v in ("LC_ALL", "LC_MESSAGES", "LANG")]
    try:
        names.append(locale.getlocale()[0] or "")
    except Exception:  # noqa: BLE001
        pass
    for name in names:
        code = re.split(r"[_.:@-]", name.strip())[0].lower()
        if code in ("dutch", "nederlands"):
            code = BASE
        if code and code not in ("c", "posix"):
            return code if known(code) else FALLBACK
    return BASE
