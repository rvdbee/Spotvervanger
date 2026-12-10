"""Op welk platform draait Spotvervanger, en wat hoort daarbij? (sinds 9.4)

Drie soorten:
- de Windows-zip: app\\<versie> met de meegeleverde Python; werkt zichzelf bij (zie update.layout);
- de broncode: python -m spotapp, op Windows of Linux;
- Docker: het image zet SPOTAPP_RUNTIME=docker.

Docker wordt nooit geraden (geen /.dockerenv of cgroups): wie de broncode in een eigen container draait, krijgt
gewoon het gedrag van de broncode. Zo blijft alles op Windows precies zoals het was.

De vragen die per platform verschillen ("een browser openen?", "waar luisteren?", "Windows-onderdelen?") staan
hier op één plek; tests/test_runtime.py bewaakt de antwoorden.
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
