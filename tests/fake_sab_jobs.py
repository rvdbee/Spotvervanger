"""Nagemaakte wachtrij en geschiedenis van SABnzbd, voor de tests van het scherm Downloads (sinds 10.1).

Antwoordt zoals de echte SABnzbd: nagekeken in de broncode van 4.2.2 en 5.1.3 en met allebei de echte; op Windows gaat
de proef met de echte SABnzbd 5.2 (tests/sab_embedded.py). Waar het op aankomt:

- het nummer van een download is SABnzbd_nzo_ met iets erachter, en sinds SABnzbd 5 een UUID;
- noofslots is het aantal in de wachtrij; noofslots_total telt de gepauzeerde downloads niet mee;
- getallen komen als tekst (mb, mbleft, percentage), en alles wat niet gepauzeerd is heet Downloading, ook wat nog
  wacht; staat de hele wachtrij stil, dan heet dat Queued;
- pause, resume en delete zonder resultaat geven status false zonder uitleg; bij delete betekent all: alles, en met
  komma's ertussen gaan er meer tegelijk;
- history met delete en all haalt weg wat klaar of mislukt is; wat nog wordt uitgepakt staat er wel bij maar blijft;
- een download heeft ook een wachtwoordveld (dat hoort nooit in de app te komen)."""
import httpx

KEY = "SLEUTEL-1234"
SECOND = "d7bd1228-33e7-4bd0-9021-e9a7db5628db"   # zoals SABnzbd 5 ze maakt


class JobsSab:
    def __init__(self):
        self.calls: list[dict] = []
        self.off = False          # SABnzbd staat uit
        self.paused = False
        self.jobs = [self.job("aaa", "Eerste download", 1000, 400), self.job(SECOND, "Tweede download", 500, 500),
                     self.job("ccc", "Derde download", 200, 50, "Paused")]
        self.history = [
            {"nzo_id": "SABnzbd_nzo_h1", "name": "Wordt uitgepakt", "status": "Extracting", "bytes": 3 << 30,
             "completed": 1798000000, "fail_message": "", "password": "geheim-wachtwoord"},
            {"nzo_id": "SABnzbd_nzo_h2", "name": "Ging mis", "status": "Failed", "bytes": 0, "completed": 1797990000,
             "fail_message": "Aborted, cannot be completed - https://sabnzbd.org/not-complete"},
            {"nzo_id": "SABnzbd_nzo_h3", "name": "Is klaar", "status": "Completed", "bytes": 5 << 30,
             "completed": 1797980000, "fail_message": ""}]

    @staticmethod
    def job(ident: str, name: str, mb: int, left: int, status: str = "Queued") -> dict:
        return {"nzo_id": ident if "-" in ident else f"SABnzbd_nzo_{ident}", "filename": name, "mb": f"{mb:.2f}", "mbleft": f"{left:.2f}",
                "percentage": str(100 * (mb - left) // mb), "status": status, "timeleft": "0:01:40",
                "priority": "Normal", "password": "geheim-wachtwoord"}

    def _slot(self, job: dict) -> dict:
        running = job["status"] != "Paused" and not self.paused
        return {**job, "status": "Downloading" if running else job["status"]}

    def answer(self, p: dict) -> dict:
        mode, name, value = p.get("mode"), p.get("name"), p.get("value", "")
        if p.get("apikey") != KEY:
            return {"status": False, "error": "API Key Incorrect"}
        if mode in ("pause", "resume"):
            self.paused = mode == "pause"
            return {"status": True}
        if mode == "queue" and name:
            hit = [j for j in self.jobs if value == "all" or j["nzo_id"] in value.split(",")]
            if name == "delete":
                self.jobs = [j for j in self.jobs if j not in hit]
            for j in hit:
                j["status"] = "Paused" if name == "pause" else "Queued"
            return {"status": bool(hit), "nzo_ids": [j["nzo_id"] for j in hit]}
        if mode == "queue":
            return {"queue": {"version": "5.2.1", "paused": self.paused, "speed": "0 " if self.paused else "10.5 M", "timeleft": "0:02:30",
                              "status": "Paused" if self.paused else "Downloading", "noofslots": len(self.jobs),
                              "noofslots_total": sum(j["status"] != "Paused" for j in self.jobs),
                              "mbleft": f"{sum(float(j['mbleft']) for j in self.jobs):.2f}",
                              "slots": [self._slot(j) for j in self.jobs[:int(p.get("limit") or 0) or None]]}}
        if mode == "history" and name == "delete":
            self.history = [h for h in self.history if h["status"] not in ("Completed", "Failed") or value != "all"]
            return {"status": True}
        if mode == "history":
            return {"history": {"slots": self.history[:int(p.get("limit") or 0) or None]}}
        return {"version": "5.2.0"}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if self.off:
            raise httpx.ConnectError("[Errno 111] Connection refused")
        p = dict(req.url.params)
        self.calls.append(p)
        return httpx.Response(200, json=self.answer(p))

    def steered(self) -> list[tuple]:
        """Alles wat iets veranderde: (mode, name, value, del_files)."""
        return [(c.get("mode"), c.get("name"), c.get("value"), c.get("del_files")) for c in self.calls
                if c.get("mode") in ("pause", "resume") or c.get("name")]
