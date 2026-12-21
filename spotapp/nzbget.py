"""Koppeling met NZBGet (sinds 9.5), via zijn eigen API: JSON-RPC op <adres>/jsonrpc.

Inloggen gaat met de gebruikersnaam en het wachtwoord van NZBGet (Settings > SECURITY: ControlUsername en
ControlPassword) in de Authorization-kop, nooit in het adres: zo komt het wachtwoord niet in een logboek of een
foutmelding. Werkt met het oorspronkelijke NZBGet (tot 21) en met de voortzetting op nzbget.com (vanaf 22).

De uitkomsten hebben dezelfde vorm als die van sab.Sab (versie, categorieën, wachtrij, NZB toevoegen), zodat de
rest van de app niet hoeft te weten welk programma er achter zit.
"""
from __future__ import annotations

import base64
import json
import re

import httpx

from . import runtime
from .downloader import DownloadError, HttpTarget, NotRunning, is_local, refused, safe_name
from .i18n import N_

DEFAULT_URL = "http://localhost:6789"
_CATEGORY = re.compile(r"Category\d+\.Name", re.I)
# Hoe NZBGet een download noemt, in de woorden die de app van SABnzbd kent (zie descindex: 'Downloading')
_STATUS = {"DOWNLOADING": "Downloading", "FETCHING": "Downloading", "PAUSED": "Paused", "QUEUED": "Queued"}


# Elke aanroep op een eigen verbinding (Connection: close). NZBGet houdt een verbinding wel open als je erom vraagt,
# maar verbreekt hem zonder iets te zeggen na een geweigerde inlog: de volgende aanroep mislukte dan met 'Server
# disconnected'. En op een hergebruikte verbinding duurde elke aanroep 40 ms langer (gemeten met NZBGet 21).
_HEADERS = {"Content-Type": "application/json", "Connection": "close"}


class NzbGetError(DownloadError):
    pass


class NzbGetNotRunning(NzbGetError, NotRunning):
    """De verbinding werd geweigerd: NZBGet draait (waarschijnlijk) niet."""


def clean_url(url: str) -> tuple[str, str, str]:
    """(adres van de API, gebruikersnaam, wachtwoord) uit wat er bij Adres is ingevuld. 'localhost:6789' wordt
    http://localhost:6789/jsonrpc; een pad ervoor (reverse proxy) blijft staan. Staan naam en wachtwoord in het
    adres (http://naam:wachtwoord@nas:6789), dan gaan die eruit: het adres komt in meldingen te staan."""
    text = str(url or "").strip() or DEFAULT_URL
    if "://" not in text:
        text = "http://" + text
    try:
        u = httpx.URL(text)
        user, password = u.username, u.password
        if u.userinfo:
            u = u.copy_with(userinfo=b"")
        path = u.path.rstrip("/")
        for tail in ("/jsonrpc", "/xmlrpc", "/jsonprpc"):
            if path.lower().endswith(tail):
                path = path[:-len(tail)]
        return str(u.copy_with(path=path + "/jsonrpc", query=None, fragment=None)), user, password
    except (httpx.InvalidURL, ValueError, TypeError):
        return text, "", ""


def split_login(url) -> tuple[str, str, str]:
    """(adres zonder inlog, gebruikersnaam, wachtwoord). Staan naam en wachtwoord in het adres getypt
    (http://naam:wachtwoord@nas:6789), dan komen die er los uit; de rest van het adres blijft zoals het is. Zonder
    inlog in het adres komt het ongewijzigd terug."""
    text = str(url or "").strip()
    if "@" not in text:
        return text, "", ""
    try:
        u = httpx.URL(text if "://" in text else "http://" + text)
        if not u.userinfo:
            return text, "", ""
        return str(u.copy_with(userinfo=b"")), u.username, u.password
    except (httpx.InvalidURL, ValueError, TypeError):
        return text, "", ""


def _speed(rate: float) -> str:
    """Bytes per seconde zoals SABnzbd ze geeft ('1.3 M', de interface zet er B/s achter)."""
    for unit, size in (("G", 1 << 30), ("M", 1 << 20), ("K", 1 << 10)):
        if rate >= size:
            return f"{rate / size:.1f} {unit}"
    return f"{int(rate)} "


def _timeleft(seconds: float) -> str:
    seconds = int(max(0, seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _size(mb: float) -> str:
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{int(mb)} MB"


class NzbGet(HttpTarget):
    """Eén NzbGet per ingesteld adres en inlog: de verbinding wordt hergebruikt (zie SpotService.downloader)."""
    label = "NZBGet"
    has_queue = True

    def __init__(self, url: str, user: str = "", password: str = "", transport: httpx.BaseTransport | None = None):
        target, url_user, url_pass = clean_url(url)
        self.user = user or url_user
        self.password = password if (user or password) else url_pass
        auth = httpx.BasicAuth(self.user, self.password) if (self.user or self.password) else None
        super().__init__(target, transport, auth=auth)

    def _mask(self, text: str) -> str:
        """Het wachtwoord hoort nooit in een melding: die komt in beeld en mensen delen hem bij een vraag."""
        return text.replace(self.password, "***") if len(self.password) >= 4 else text

    def _unreachable(self, e: Exception) -> NzbGetError:
        if runtime.docker() and is_local(self.url):
            # In een container is localhost de container zelf, niet de NAS of pc waar NZBGet draait
            return NzbGetError(N_("In Docker is {url} de container zelf, niet de computer waar NZBGet draait. Vul bij "
                                  "Instellingen het IP-adres van die computer in.").replace("{url}", self.url))
        if refused(e):  # niets luistert op dat adres: meestal is NZBGet gewoon niet gestart
            return NzbGetNotRunning(N_("NZBGet draait niet (geen verbinding met {url}). Start NZBGet en probeer het "
                                       "opnieuw, of kijk bij Instellingen of het adres klopt.").replace("{url}", self.url))
        return NzbGetError(N_("NZBGet niet bereikbaar op {url}").replace("{url}", self.url) + ": " + self._mask(str(e)))

    def _call(self, method: str, *params):
        # NZBGet leest JSON met een eigen, eenvoudige lezer. "params" moet het laatste zijn: bij append leest hij
        # na de vaste waarden door tot hij niets meer vindt, en ziet een "id" daarachter als nog een waarde
        # ("Invalid parameter"). Letters met accenten als gewone UTF-8: een \u-code maakt hij er één verkeerde
        # byte van. Daarom ensure_ascii=False.
        body = json.dumps({"id": 1, "method": method, "params": list(params)}, ensure_ascii=False).encode("utf-8")
        try:
            r = self._request("POST", content=body, headers=_HEADERS)
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        self.client.cookies.clear()  # NZBGet geeft een inlogcookie mee; de app logt elke keer zelf in en bewaart niets
        if r.status_code in (401, 403):
            raise NzbGetError(N_("NZBGet weigert de gebruikersnaam of het wachtwoord"))
        if r.status_code >= 400:
            raise NzbGetError(N_("NZBGet gaf een fout (HTTP {status})").replace("{status}", str(r.status_code)))
        # Bij iets onverwachts alleen de statuscode, niet wat er terugkwam: op dit adres kan ook iets anders staan
        odd = NzbGetError(N_("Onverwacht antwoord van NZBGet (HTTP {status}). Klopt het adres?")
                          .replace("{status}", str(r.status_code)))
        try:
            data = r.json()
        except ValueError:
            raise odd from None
        if not isinstance(data, dict) or ("result" not in data and "error" not in data):
            raise odd
        error = data.get("error")
        if error:
            if isinstance(error, dict) and error.get("code") == 401:  # een gebruiker met minder rechten (AddUsername)
                raise NzbGetError(N_("NZBGet staat dit niet toe voor deze gebruiker"))
            text = error.get("message") if isinstance(error, dict) else error
            raise NzbGetError("NZBGet: " + self._mask(str(text or N_("onbekende fout")))[:200])
        return data.get("result")

    def version(self) -> str:
        return str(self._call("version") or "?")

    def categories(self) -> list[str]:
        """De categorieën uit de instellingen van NZBGet (Category1.Name, Category2.Name, ...). Een gebruiker die
        alleen mag toevoegen (AddUsername) mag de instellingen niet lezen: dan een lege lijst."""
        try:
            config = self._call("config")
        except NzbGetNotRunning:
            raise
        except NzbGetError:
            return []
        out = []
        for item in config if isinstance(config, list) else []:
            if isinstance(item, dict) and _CATEGORY.fullmatch(str(item.get("Name", ""))) and item.get("Value"):
                out.append(str(item["Value"]))
        return out

    def queue(self) -> dict:
        status = self._call("status")
        groups = self._call("listgroups", 0)
        status = status if isinstance(status, dict) else {}
        groups = [g for g in groups if isinstance(g, dict)] if isinstance(groups, list) else []
        rate = float(status.get("DownloadRate") or 0)
        left = (int(status.get("RemainingSizeHi") or 0) << 32) + int(status.get("RemainingSizeLo") or 0)
        left = left or int(status.get("RemainingSizeMB") or 0) << 20
        paused = bool(status.get("DownloadPaused"))
        busy = not paused and (rate > 0 or any(g.get("Status") in ("DOWNLOADING", "FETCHING") for g in groups))
        slots = []
        for g in groups[:20]:
            total, rest = float(g.get("FileSizeMB") or 0), float(g.get("RemainingSizeMB") or 0)
            state = str(g.get("Status") or "")
            slots.append({
                "name": g.get("NZBName"), "percentage": str(int(100 * (total - rest) / total)) if total else "0",
                "timeleft": _timeleft(rest * (1 << 20) / rate) if rate > 0 else "",
                "status": _STATUS.get(state, state.replace("_", " ").capitalize()), "size": _size(total)})
        return {
            "speed": _speed(rate),
            "timeleft": _timeleft(left / rate) if rate > 0 else "0:00:00",
            "paused": paused,
            "status": "Paused" if paused else "Downloading" if busy else "Idle",
            "count": len(groups),
            "slots": slots,
        }

    def add_nzb(self, nzb: bytes, name: str, category: str = "", priority: int | None = None) -> str:
        """Zet de NZB in de wachtrij van NZBGet en geeft zijn nummer (NZBID) terug. Precies negen waarden: zo
        werkt het met elke versie vanaf 13, ook met nieuwere die er daarna nog een (AutoCategory) kennen."""
        safe = safe_name(name)
        content = base64.b64encode(nzb).decode("ascii")
        nzb_id = self._call("append", safe + ".nzb", content, category or "", int(priority or 0),
                            False, False, "", 0, "SCORE")
        if isinstance(nzb_id, bool) or not isinstance(nzb_id, int) or nzb_id <= 0:
            raise NzbGetError(N_("NZBGet heeft de NZB niet aangenomen (kijk in NZBGet onder Messages)"))
        return str(nzb_id)
