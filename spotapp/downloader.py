"""Het downloadprogramma waar spots naartoe gaan (sinds 9.5): SABnzbd, NZBGet of een map.

Bij Instellingen > Downloadprogramma kies je er een (instelling download_client):
- "sabnzbd" (standaard, zoals altijd): sab.py, via de API van SABnzbd;
- "nzbget": nzbget.py, via de eigen API van NZBGet (JSON-RPC);
- "folder": nzbfolder.py, de NZB komt als bestand in een map die een ander programma in de gaten houdt.

Sinds 10.0 kan "sabnzbd" onder Windows ook de ingebouwde SABnzbd zijn (instelling sab_embedded, zie sabembed.py):
die haalt de app zelf op en start hij zelf. Adres en API-key komen dan van de app, niet uit sab_url en sab_apikey.

Hier staat wat ze delen: de foutsoorten, het verzoek aan een programma op deze pc (localhost zonder wachten op
IPv6), een veilige bestandsnaam, en welke instellingen bij welke keuze horen. SpotService.downloader() geeft de
koppeling voor de gekozen soort.
"""
from __future__ import annotations

import logging
import re
import sys

import httpx

# httpx schrijft elk verzoek met het volledige adres in het logboek (INFO). Bij SABnzbd staat de API-key in dat
# adres, en dan staat die om de tien seconden in het log: in het zwarte venster, in data\logs\spotvervanger.log
# (systeemvak) en in docker logs. Wie zijn log deelt om hulp te vragen, zou zijn key meesturen. Alleen
# waarschuwingen en fouten van httpx komen nog in het log; daar staat geen adres in.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

SABNZBD, NZBGET, FOLDER = "sabnzbd", "nzbget", "folder"
CLIENTS = (SABNZBD, NZBGET, FOLDER)
# Waar een spot heen gaat, stel je per categorie van Spotvervanger in: bij SABnzbd en NZBGet een categorie van dat
# programma, bij een map een submap. De instelling heet het begin hieronder met de categorie erachter, bijvoorbeeld
# sab_cat_boeken. Films en series hadden altijd al een eigen veld, de andere categorieën sinds 10.0b3. Daarnaast
# is er bij SABnzbd en NZBGet "other" (overig): die geldt voor een categorie waar niets is ingevuld.
SPOT_CATEGORIES = ("films", "series", "boeken", "muziek", "spellen", "applicaties", "erotiek")  # spotnet.CATEGORIES
CATEGORY_PREFIX = {SABNZBD: "sab_cat_", NZBGET: "nzbget_cat_", FOLDER: "nzb_dir_"}
OTHER = "other"


class DownloadError(Exception):
    """Een melding voor de interface (Nederlands; app.py vertaalt hem). Nooit met een API-key of wachtwoord erin."""


class NotRunning(DownloadError):
    """De verbinding werd geweigerd: het downloadprogramma draait (waarschijnlijk) niet."""


def client_of(settings: dict) -> str:
    """De gekozen soort; iets onbekends (een instelling uit een nieuwere versie) is SABnzbd."""
    value = str(settings.get("download_client") or "").strip().lower()
    return value if value in CLIENTS else SABNZBD


def embed_supported() -> bool:
    """Bestaat de ingebouwde SABnzbd op deze computer (sinds 10.0)? Alleen onder Windows, 64 bits: alleen daarvoor
    brengt het SABnzbd-team een pakket uit dat zonder installeren werkt. Een container is nooit Windows."""
    return sys.platform == "win32" and sys.maxsize > 2 ** 32


def embedded(settings: dict) -> bool:
    """Is de ingebouwde SABnzbd gekozen? Elders dan onder Windows nooit, ook niet als de instelling zo staat
    (een map data die van een Windows-pc komt)."""
    return client_of(settings) == SABNZBD and bool(settings.get("sab_embedded")) and embed_supported()


def configured(settings: dict) -> bool:
    """Is voor de gekozen soort ingevuld wat nodig is om te kunnen versturen?"""
    kind = client_of(settings)
    if kind == NZBGET:
        return bool(str(settings.get("nzbget_url") or "").strip())
    if kind == FOLDER:
        return bool(str(settings.get("nzb_dir") or "").strip())
    if embedded(settings):  # adres en API-key regelt de app (is hij nog niet opgehaald, dan zegt het versturen dat)
        return True
    return bool(settings.get("sab_apikey"))


def category_settings(kind: str) -> tuple[str, ...]:
    """De namen van de instellingen voor de categorie of submap bij deze soort: één per categorie van
    Spotvervanger, en bij SABnzbd en NZBGet ook die voor overig (een map heeft geen overig)."""
    prefix = CATEGORY_PREFIX[kind]
    return tuple(prefix + c for c in SPOT_CATEGORIES) + (() if kind == FOLDER else (prefix + OTHER,))


def category_for(settings: dict, spot_category: str) -> str:
    """De categorie (of bij een map: de submap) voor een spot uit deze categorie van Spotvervanger.

    Is het eigen veld van de categorie leeg, dan geldt bij SABnzbd en NZBGet wat bij overig staat: zo ging het
    voor boeken, muziek, spellen, applicaties en erotiek altijd al, dus wie niets invult merkt niets. Bij films en
    series is leeg gewoon leeg (de standaard van het downloadprogramma); ook dat was altijd zo."""
    kind = client_of(settings)
    prefix = CATEGORY_PREFIX[kind]
    if spot_category in SPOT_CATEGORIES:
        own = str(settings.get(prefix + spot_category) or "").strip()
        if own or spot_category in ("films", "series"):
            return own
    return "" if kind == FOLDER else str(settings.get(prefix + OTHER) or "").strip()


def category_names(settings: dict, kind: str) -> list[str]:
    """De namen die bij deze soort zijn ingevuld, elke naam één keer (hoofdletters maken niet uit), in de volgorde
    van het scherm. Voor de testknop, en voor de ingebouwde SABnzbd: die maakt een categorie die hij nog niet kent
    zelf aan (zie sabembed.py)."""
    out: list[str] = []
    for key in category_settings(kind):
        name = str(settings.get(key) or "").strip()
        if name and name.lower() not in [n.lower() for n in out]:
            out.append(name)
    return out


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

    Windows probeert bij localhost eerst IPv6 (::1). SABnzbd en NZBGet luisteren meestal alleen op IPv4, en dan
    kost elke aanroep zo'n 2 seconden voordat Windows het via 127.0.0.1 probeert. Alleen precies de naam
    localhost (hoofdletters maken niet uit) en alleen bij http: een ander IP-adres of een andere naam
    blijft zoals hij is, en bij https zou het certificaat niet meer bij het adres passen."""
    try:
        u = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    if u.scheme != "http" or u.host != "localhost":
        return None
    return str(u.copy_with(host="127.0.0.1"))


def is_local(url: str) -> bool:
    """Wijst dit adres naar de computer (of de container) zelf?"""
    try:
        return httpx.URL(url).host in ("localhost", "127.0.0.1", "::1")
    except httpx.InvalidURL:
        return False


def web_url(url: str) -> str:
    """Het adres om een downloadprogramma in de browser te openen: zonder /api, en zonder wat er verder in het adres
    staat (een naam met wachtwoord, een ?). Leeg als het geen gewoon webadres is."""
    try:
        u = httpx.URL(url.strip())
        if u.scheme not in ("http", "https") or not u.host:
            return ""
        return str(httpx.URL(scheme=u.scheme, host=u.host, port=u.port,
                             path=u.path.rstrip("/").removesuffix("/api") or "/"))
    except (httpx.InvalidURL, ValueError, TypeError):
        return ""


class HttpTarget:
    """Een programma met een API op één vast adres. De verbinding wordt hergebruikt, en bij localhost gaat het
    verzoek meteen naar 127.0.0.1 (zie direct_url), met terugvallen op de naam als het programma alleen op IPv6
    luistert. Meldingen noemen altijd self.url, het adres zoals het is ingesteld."""

    def __init__(self, url: str, transport: httpx.BaseTransport | None = None, **client_options):
        self.url = url
        self.client = httpx.Client(timeout=30, transport=transport, **client_options)
        # Waar de verzoeken heen gaan. Bij localhost meteen 127.0.0.1, met dezelfde Host-header als
        # voorheen, zodat het programma precies hetzelfde verzoek ziet.
        direct = direct_url(self.url)
        self._target = direct or self.url
        self._headers = {"Host": httpx.URL(self.url).netloc.decode("ascii")} if direct else {}
        self._direct_ok = False  # 127.0.0.1 heeft al eens gewerkt

    def close(self) -> None:
        self.client.close()

    def prepare(self) -> None:
        """Vóór het versturen: niets na te kijken (de eerste aanroep meldt het zelf als het programma niet draait)."""

    def _request(self, method: str, headers: dict | None = None, **kw) -> httpx.Response:
        target = self._target
        try:
            r = self.client.request(method, target, headers={**self._headers, **(headers or {})}, **kw)
        except httpx.ConnectError:
            # Luistert het programma alleen op IPv6 (::1)? Dan één keer via de naam localhost proberen, en als
            # dat werkt voortaan zo. Werkte 127.0.0.1 al eens, dan staat het programma gewoon uit: niet nog eens
            # proberen. Bij een geweigerde verbinding is er niets verstuurd, dus nooit iets dubbel.
            if target == self.url or self._direct_ok:
                raise
            r = self.client.request(method, self.url, headers=headers, **kw)
            self._target, self._headers = self.url, {}
            return r
        if target != self.url:
            self._direct_ok = True
        return r


# Windows staat deze namen niet toe als bestandsnaam, ook niet met een extensie erachter
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_name(name: str, limit: int = 200) -> str:
    """Een titel als bestandsnaam (zonder extensie): geen tekens die Windows of Linux weigeren, geen map erin,
    niet leeg. De titel van een spot komt van iemand anders; hij mag nooit buiten de gekozen map uitkomen."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', " ", str(name or ""))
    text = re.sub(r"\s+", " ", text).strip(" .")[:limit].rstrip(" .")
    if not text or text.lower() in _RESERVED or text.split(".")[0].strip().lower() in _RESERVED:
        text = ("spot " + text).strip()
    return text
