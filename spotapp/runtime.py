"""Op welk platform draait Spotvervanger, en wat hoort daarbij? (sinds 9.4)

Drie soorten:
- de Windows-zip: app\\<versie> met de meegeleverde Python; werkt zichzelf bij (zie update.layout);
- de broncode: python -m spotapp, op Windows of Linux;
- Docker: het image zet SPOTAPP_RUNTIME=docker.

Docker wordt nooit geraden (geen /.dockerenv of cgroups): wie de broncode in een eigen container draait, krijgt
gewoon het gedrag van de broncode. Zo blijft alles op Windows precies zoals het was.

De vragen die per platform verschillen ("een browser openen?", "waar luisteren?", "Windows-onderdelen?", "bestaat
'de pc zelf'?") staan hier op één plek; tests/test_runtime.py bewaakt de antwoorden.

Instellingen via de omgeving (vooral voor Docker, zie docs/docker.md; elders werken ze ook):
- SPOTAPP_ALLOW_HOSTS      namen waarmee je de app opent (zoals --allow-host), komma's ertussen
- SPOTAPP_TRUSTED_PROXIES  adressen of netwerken (CIDR) van je reverse proxy; standaard in Docker geen enkele
- SPOTAPP_HTTPS_NAMES      namen en IP-adressen voor het zelfgemaakte certificaat
- SPOTAPP_PASSWORD_FILE    bestand met het wachtwoord (Docker secret); de app bewaart alleen de Argon2id-hash
- SPOTAPP_PORT             poort (standaard 8765), ook voor --healthcheck
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

WINDOWS_ZIP = "windows-zip"
SOURCE = "source"
DOCKER = "docker"

ENV = "SPOTAPP_RUNTIME"


def docker() -> bool:
    """Draait de app in het Docker-image? Alleen als het image dat zegt (SPOTAPP_RUNTIME=docker)."""
    return os.environ.get(ENV, "").strip().lower() == DOCKER


def windows() -> bool:
    """Windows zelf: snelkoppeling, systeemvak, achtergrondmodus en de taal via de Windows-API. Een container
    is nooit Windows (ook niet onder Docker Desktop op Windows: daar draait Linux)."""
    return sys.platform == "win32"


def kind(here: Path | None = None) -> str:
    """WINDOWS_ZIP, SOURCE of DOCKER. 'here' alleen voor de tests (zie update.layout)."""
    if docker():
        return DOCKER
    from . import update
    return WINDOWS_ZIP if update.layout(here) else SOURCE


def opens_browser() -> bool:
    """Bij het starten de browser openen (tenzij --no-browser). In een container is er geen browser."""
    return not docker()


def listen_host(arg: str | None, network: bool) -> str:
    """Waar de app luistert: --host als dat is opgegeven. In Docker op alle adressen van de container: die is
    alleen bereikbaar via de poort die je in compose openzet. Anders het vinkje bij Beveiliging ('Ook bereikbaar
    vanaf telefoon en laptop', vanaf 9.3b9): alle adressen (0.0.0.0) of alleen deze pc."""
    if arg is not None:
        return arg
    if docker() or network:
        return "0.0.0.0"
    return "127.0.0.1"


def local_pc() -> bool:
    """Bestaat 'de pc zelf' (127.0.0.1 zonder wachtwoord, en wat alleen daar mag: bijwerken, netwerk aanzetten,
    herstarten)? In Docker niet: met network_mode: host is 127.0.0.1 de hele NAS, en dan zou elk proces daarop
    zonder wachtwoord binnenkomen. Daar geldt alles als netwerk."""
    return not docker()


def env_list(name: str) -> list[str]:
    """Een omgevingsvariabele met komma's (of spaties) ertussen, zonder lege stukken."""
    return [p for p in os.environ.get(name, "").replace(",", " ").split() if p]


def trusted_proxies() -> list[str] | None:
    """Van welke adressen de app X-Forwarded-For en X-Forwarded-Proto gelooft (uvicorn forwarded_allow_ips).
    None = zoals altijd (alleen 127.0.0.1, een proxy op de pc zelf). In Docker standaard niemand: wie zijn reverse
    proxy niet opgeeft, ziet alle bezoekers als dat ene adres, maar niemand kan zich voor een ander uitgeven."""
    given = env_list("SPOTAPP_TRUSTED_PROXIES")
    if given:
        return given
    return [] if docker() else None


def port() -> int:
    """De standaardpoort: SPOTAPP_PORT, anders 8765."""
    try:
        value = int(os.environ.get("SPOTAPP_PORT", "") or 8765)
    except ValueError:
        return 8765
    return value if 0 < value < 65536 else 8765


def keep_private(*paths) -> None:
    """Sinds 9.6.4: een bestand of map van de app alleen voor de eigen gebruiker toegankelijk maken (Linux, Docker,
    NAS), zoals data/auth.db dat al was. Onder Windows regelt de map dat zelf. Bestaat het niet, of is het niet van
    ons, dan gebeurt er niets."""
    for path in paths:
        try:
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        except OSError:
            pass

