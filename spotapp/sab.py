"""Koppeling met de SABnzbd API."""
from __future__ import annotations

import re

import httpx

from . import runtime
from .i18n import N_


class SabError(Exception):
    pass


class SabNotRunning(SabError):
    """De verbinding werd geweigerd: SABnzbd draait (waarschijnlijk) niet."""


def refused(e: BaseException) -> bool:
    """Werd de verbinding geweigerd (Windows: WinError 10061, elders: Connection refused)? httpx verpakt de
    eigenlijke fout; die zit in __cause__/__context__."""
    seen = 0
    while e is not None and seen < 10:
        if isinstance(e, ConnectionRefusedError) or getattr(e, "winerror", None) == 10061:
            return True
        text = str(e)
        if "10061" in text or "Errno 111]" in text or "Connection refused" in text:
            return True
        e, seen = e.__cause__ or e.__context__, seen + 1
    return False


def direct_url(url: str) -> str | None:
    """Hetzelfde adres met 127.0.0.1 in plaats van de naam localhost, of None voor elk ander adres.

    Windows probeert bij localhost eerst IPv6 (::1). SABnzbd luistert meestal alleen op IPv4, en dan kost
    elke aanroep zo'n 2 seconden voordat Windows het via 127.0.0.1 probeert. Alleen precies de naam
    localhost (hoofdletters maken niet uit) en alleen bij http: een ander IP-adres of een andere naam
    blijft zoals hij is, en bij https zou het certificaat niet meer bij het adres passen."""
    try:
        u = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    if u.scheme != "http" or u.host != "localhost":
        return None
    return str(u.copy_with(host="127.0.0.1"))


class Sab:
    """Eén Sab per ingesteld adres en API-key: de verbinding wordt hergebruikt (zie SpotService.sab)."""

    def __init__(self, url: str, apikey: str, transport: httpx.BaseTransport | None = None):
        self.url = url.rstrip("/")
        if not self.url.endswith("/api"):
            self.url += "/api"
        self.apikey = apikey
        self.client = httpx.Client(timeout=30, transport=transport)
        # Waar de verzoeken heen gaan. Bij localhost meteen 127.0.0.1, met dezelfde Host-header als
        # voorheen, zodat SABnzbd precies hetzelfde verzoek ziet. Meldingen noemen altijd self.url.
        direct = direct_url(self.url)
        self._target = direct or self.url
        self._headers = {"Host": httpx.URL(self.url).netloc.decode("ascii")} if direct else {}
        self._direct_ok = False  # 127.0.0.1 heeft al eens gewerkt

    def close(self) -> None:
        self.client.close()

    def _request(self, method: str, **kw) -> httpx.Response:
        target = self._target
        try:
            r = self.client.request(method, target, headers=self._headers, **kw)
        except httpx.ConnectError:
            # Luistert SABnzbd alleen op IPv6 (::1)? Dan één keer via de naam localhost proberen, en als
            # dat werkt voortaan zo. Werkte 127.0.0.1 al eens, dan staat SABnzbd gewoon uit: niet nog eens
            # proberen. Bij een geweigerde verbinding is er niets verstuurd, dus nooit iets dubbel.
            if target == self.url or self._direct_ok:
                raise
            r = self.client.request(method, self.url, **kw)
            self._target, self._headers = self.url, {}
            return r
        if target != self.url:
            self._direct_ok = True
        return r

    def _get(self, **params) -> dict:
        params.update(apikey=self.apikey, output="json")
        try:
            r = self._request("GET", params=params)
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        return self._check(r)

    def _mask(self, text: str) -> str:
        """De API-key hoort nooit in een melding: die komt in beeld en mensen delen hem bij een vraag."""
        return text.replace(self.apikey, "***") if len(self.apikey) >= 4 else text

    def _unreachable(self, e: Exception) -> SabError:
        if runtime.docker() and httpx.URL(self.url).host in ("localhost", "127.0.0.1", "::1"):
            # In een container is localhost de container zelf, niet de NAS of pc waar SABnzbd draait
            return SabError(N_("In Docker is {url} de container zelf, niet de computer waar SABnzbd draait. Vul bij "
                               "Instellingen het IP-adres van die computer in.").replace("{url}", self.url))
        if refused(e):  # niets luistert op dat adres: meestal is SABnzbd gewoon niet gestart
            return SabNotRunning(N_("SABnzbd draait niet (geen verbinding met {url}). Start SABnzbd en probeer het "
                                    "opnieuw, of kijk bij Instellingen of het adres klopt.").replace("{url}", self.url))
        return SabError(N_("SABnzbd niet bereikbaar op {url}").replace("{url}", self.url) + ": " + self._mask(str(e)))

    def _check(self, r: httpx.Response) -> dict:
        if r.status_code in (401, 403):
            raise SabError(N_("SABnzbd weigert de API-key"))
        if r.status_code >= 400:  # niet raise_for_status(): die melding bevat het hele adres, met de API-key
            raise SabError(N_("SABnzbd gaf een fout (HTTP {status})").replace("{status}", str(r.status_code)))
        try:
            data = r.json()
        except ValueError:
            raise SabError(N_("Onverwacht antwoord van SABnzbd") + ": " + self._mask(r.text)[:200]) from None
        if isinstance(data, dict) and data.get("status") is False:
            raise SabError("SABnzbd: " + self._mask(str(data.get("error", N_("onbekende fout")))))
        return data

    def version(self) -> str:
        return self._get(mode="version").get("version", "?")

    def categories(self) -> list[str]:
        return self._get(mode="get_cats").get("categories", [])

    def queue(self) -> dict:
        q = self._get(mode="queue", limit=20).get("queue", {})
        return {
            "speed": q.get("speed", ""),
            "timeleft": q.get("timeleft", ""),
            "paused": q.get("paused", False),
            "status": q.get("status", ""),   # Downloading, Paused of Idle (zoeken in omschrijvingen wacht dan)
            "slots": [{"name": s.get("filename"), "percentage": s.get("percentage"),
                       "timeleft": s.get("timeleft"), "status": s.get("status"),
                       "size": s.get("size")} for s in q.get("slots", [])],
        }

    def add_nzb(self, nzb: bytes, name: str, category: str = "", priority: int | None = None) -> str:
        safe = re.sub(r'[\\/:*?"<>|]+', " ", name).strip()[:200] or "spot"
        params = {"mode": "addfile", "apikey": self.apikey, "output": "json", "nzbname": safe}
        if category:
            params["cat"] = category
        if priority is not None:
            params["priority"] = str(priority)
        try:
            r = self._request("POST", params=params,
                              files={"name": (safe + ".nzb", nzb, "application/x-nzb")})
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        data = self._check(r)
        ids = data.get("nzo_ids") or []
        return ids[0] if ids else ""
