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


class SabGone(SabError):
    """SABnzbd kent deze download niet (meer): intussen klaar, of al weggehaald."""


# Het nummer van een download in SABnzbd: SABnzbd_nzo_p86tgx, en sinds SABnzbd 5 een UUID. Alleen iets wat precies één
# nummer kan zijn gaat door naar SABnzbd: bij het woord all, of bij meer nummers met een komma ertussen, zou hij alles
# in één keer pauzeren of weggooien.
JOB_ID = re.compile(r"[A-Za-z0-9_-]{8,80}")
VERSION = re.compile(r"[0-9][0-9A-Za-z.]{0,30}")
QUEUE_SHOWN, HISTORY_SHOWN = 100, 30   # zoveel downloads komen er hooguit op de pagina
_MB = 1 << 20

# Hoe SABnzbd de stand van een download noemt, en wat er op de pagina staat. Een stand die hier niet staat (uit een
# nieuwere SABnzbd) komt er zoals SABnzbd hem noemt.
STATUS_NAMES = {
    "Downloading": N_("Wordt gedownload"), "Queued": N_("Wacht"), "Paused": N_("Gepauzeerd"), "Idle": N_("Wacht"),
    "Grabbing": N_("NZB ophalen"), "Fetching": N_("Herstelbestanden ophalen"), "Checking": N_("Controleren"),
    "Propagating": N_("Wacht tot de spot overal staat"), "QuickCheck": N_("Controleren"),
    "Verifying": N_("Controleren"), "Repairing": N_("Repareren"), "Extracting": N_("Uitpakken"),
    "Moving": N_("Verplaatsen"), "Running": N_("Script uitvoeren"), "Completed": N_("Klaar"), "Failed": N_("Mislukt"),
}


def _number(value) -> float:
    """Een getal uit een antwoord van SABnzbd (vaak als tekst); iets anders telt als 0."""
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return n if 0 <= n < 1e18 else 0.0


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

    def _get(self, _job: bool = False, **params) -> dict:
        params.update(apikey=self.apikey, output="json")
        try:
            r = self._request("GET", params=params)
        except httpx.HTTPError as e:
            raise self._unreachable(e) from None
        return self._check(r, _job)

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

    def _check(self, r: httpx.Response, job: bool = False) -> dict:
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
        if not isinstance(data, dict):
            raise SabError(N_("Onverwacht antwoord van SABnzbd (HTTP {status}). Klopt het adres?")
                           .replace("{status}", str(r.status_code)))
        if job and data.get("status") is False and "error" not in data:
            raise SabGone(N_("Deze download staat niet meer in de wachtrij van SABnzbd"))
        if data.get("status") is False:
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
            "count": self._count(q),
            "slots": [{"name": s.get("filename"), "percentage": s.get("percentage"),
                       "timeleft": s.get("timeleft"), "status": s.get("status"),
                       "size": s.get("size")} for s in q.get("slots", [])],
        }

    @staticmethod
    def _count(q: dict) -> int:
        """Hoeveel downloads er in de wachtrij staan. SABnzbd geeft er per keer hooguit zoveel als we vragen, en zegt
        erbij hoeveel het er zijn (noofslots). In noofslots_total zitten, anders dan de naam zegt, geen downloads die
        je zelf hebt gepauzeerd."""
        total = q.get("noofslots")
        return total if isinstance(total, int) and total >= 0 else len(q.get("slots") or [])

    def downloads(self) -> dict:
        """Voor de pagina Downloads (sinds 10.1): de wachtrij met de voortgang per download, en de laatste downloads
        uit de geschiedenis van SABnzbd (klaar, mislukt, of nog bezig met uitpakken). Groottes in bytes."""
        q = self._get(mode="queue", limit=QUEUE_SHOWN).get("queue") or {}
        h = self._get(mode="history", limit=HISTORY_SHOWN).get("history") or {}
        queue, busy = [], False
        for s in q.get("slots") or []:
            status = str(s.get("status") or "")
            # SABnzbd noemt alles wat niet gepauzeerd is Downloading, ook wat nog op zijn beurt wacht. Staat de hele
            # wachtrij stil, dan gaat alleen een download met voorrang (Force) door.
            if status == "Downloading" and ((busy and not _number(s.get("percentage")))
                                            or (q.get("paused") and s.get("priority") != "Force")):
                status = "Queued"
            busy = busy or status == "Downloading"
            queue.append({"id": str(s.get("nzo_id") or ""), "name": str(s.get("filename") or "?"), "status": status,
                          "label": STATUS_NAMES.get(status, status), "paused": status == "Paused",
                          "percentage": min(100, int(_number(s.get("percentage")))),
                          "size": int(_number(s.get("mb")) * _MB), "left": int(_number(s.get("mbleft")) * _MB),
                          "timeleft": str(s.get("timeleft") or "")})
        history = []
        for s in h.get("slots") or []:
            status = str(s.get("status") or "")
            history.append({"id": str(s.get("nzo_id") or ""), "name": str(s.get("name") or "?"), "status": status,
                            "label": STATUS_NAMES.get(status, status), "failed": status == "Failed",
                            "busy": status not in ("Completed", "Failed"),
                            "error": self._reason(s.get("fail_message")) if status == "Failed" else "",
                            "size": int(_number(s.get("bytes"))), "when": int(_number(s.get("completed")))})
        version = str(q.get("version") or "")
        return {"version": version if VERSION.fullmatch(version) else "",
                "speed": str(q.get("speed") or ""), "timeleft": str(q.get("timeleft") or ""),
                "paused": bool(q.get("paused")), "count": self._count(q),
                "left": int(_number(q.get("mbleft")) * _MB), "queue": queue, "history": history}

    def _reason(self, text) -> str:
        """Waarom een download mislukte, in de woorden van SABnzbd, zonder het adres van zijn uitleg erachter."""
        return re.sub(r"[\s-]*https?://\S+\s*$", "", self._mask(str(text or ""))[:1000])[:300].strip()

    def _steer(self, name: str, job: str, **more) -> None:
        if not JOB_ID.fullmatch(job):
            raise SabGone(N_("Deze download staat niet meer in de wachtrij van SABnzbd"))
        self._get(True, mode="queue", name=name, value=job, **more)

    def pause(self, job: str = "") -> None:
        """Eén download pauzeren, of zonder nummer de hele wachtrij."""
        if job:
            self._steer("pause", job)
        else:
            self._get(mode="pause")

    def resume(self, job: str = "") -> None:
        if job:
            self._steer("resume", job)
        else:
            self._get(mode="resume")

    def cancel(self, job: str) -> None:
        """Eén download uit de wachtrij halen, met wat er al van binnen is."""
        self._steer("delete", job, del_files=1)

    def clear_history(self) -> None:
        """De lijst met laatste downloads leegmaken (sinds 10.1): alles wat klaar of mislukt is. De bestanden blijven
        staan, want del_files gaat niet mee. Wat nog wordt uitgepakt, staat er bij SABnzbd nog niet in en blijft dus
        in beeld. Sinds SABnzbd 4.3 gaan ze naar zijn archief; daarvoor zijn ze echt uit zijn geschiedenis."""
        self._get(mode="history", name="delete", value="all")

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
