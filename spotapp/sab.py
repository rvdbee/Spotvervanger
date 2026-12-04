"""Koppeling met de SABnzbd API."""
from __future__ import annotations

import re

import httpx

from .i18n import N_


class SabError(Exception):
    pass


class Sab:
    def __init__(self, url: str, apikey: str, transport: httpx.BaseTransport | None = None):
        self.url = url.rstrip("/")
        if not self.url.endswith("/api"):
            self.url += "/api"
        self.apikey = apikey
        self.client = httpx.Client(timeout=30, transport=transport)

    def _get(self, **params) -> dict:
        params.update(apikey=self.apikey, output="json")
        try:
            r = self.client.get(self.url, params=params)
        except httpx.HTTPError as e:
            raise SabError(N_("SABnzbd niet bereikbaar op {url}").replace("{url}", self.url) + f": {e}") from e
        return self._check(r)

    @staticmethod
    def _check(r: httpx.Response) -> dict:
        if r.status_code in (401, 403):
            raise SabError(N_("SABnzbd weigert de API-key"))
        r.raise_for_status()
        try:
            data = r.json()
        except ValueError:
            raise SabError(N_("Onverwacht antwoord van SABnzbd") + ": " + r.text[:200])
        if isinstance(data, dict) and data.get("status") is False:
            raise SabError("SABnzbd: " + str(data.get("error", N_("onbekende fout"))))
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
            r = self.client.post(self.url, params=params,
                                 files={"name": (safe + ".nzb", nzb, "application/x-nzb")})
        except httpx.HTTPError as e:
            raise SabError(N_("SABnzbd niet bereikbaar op {url}").replace("{url}", self.url) + f": {e}") from e
        data = self._check(r)
        ids = data.get("nzo_ids") or []
        return ids[0] if ids else ""
