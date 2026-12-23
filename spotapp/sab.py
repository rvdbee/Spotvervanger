"""Koppeling met de SABnzbd API."""
from __future__ import annotations

import re

import httpx

from . import runtime
from .downloader import DownloadError, HttpTarget, NotRunning, direct_url, is_local, refused  # noqa: F401
from .i18n import N_


class SabError(DownloadError):
    pass


class SabNotRunning(SabError, NotRunning):
    """De verbinding werd geweigerd: SABnzbd draait (waarschijnlijk) niet."""


class Sab(HttpTarget):
    """Eén Sab per ingesteld adres en API-key: de verbinding wordt hergebruikt (zie SpotService.downloader)."""
    label = "SABnzbd"
    has_queue = True

    def __init__(self, url: str, apikey: str, transport: httpx.BaseTransport | None = None, **client_options):
        url = url.strip().rstrip("/")
        if not url.endswith("/api"):
            url += "/api"
        self.apikey = apikey
        super().__init__(url, transport, **client_options)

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
        if runtime.docker() and is_local(self.url):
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
            # Alleen de statuscode, niet wat er terugkwam: op dit adres kan ook iets anders dan SABnzbd staan
            raise SabError(N_("Onverwacht antwoord van SABnzbd (HTTP {status}). Klopt het adres?")
                           .replace("{status}", str(r.status_code))) from None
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
