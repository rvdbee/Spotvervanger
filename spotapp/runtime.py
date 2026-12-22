"""Op welk platform draait Spotvervanger, en wat hoort daarbij? (sinds 9.4)

Vier soorten:
- de Windows-zip: app\\<versie> met de meegeleverde Python; werkt zichzelf bij (zie update.layout);
- het pakket voor Linux of macOS (sinds 10.0): dezelfde opbouw (app/<versie>, start.sh in plaats van start.bat),
  met een eigen Python erin; werkt zichzelf ook bij;
- de broncode: python -m spotapp, op Windows, Linux of macOS;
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
import platform
import ssl
import sys
import sysconfig
from pathlib import Path

WINDOWS_ZIP = "windows-zip"
PACKAGE = "package"  # het pakket voor Linux of macOS (sinds 10.0)
SOURCE = "source"
DOCKER = "docker"

# De pakketten die er zijn (sinds 10.0). De naam staat in de bestandsnaam van het pakket (behalve bij Windows, dat
# blijft Spotvervanger-<versie>-windows.zip voor de updater van 9.x) en in het ondertekende manifest.
PLATFORMS = ("windows-x64", "linux-x64", "linux-arm64", "macos-arm64", "macos-x64")

ENV = "SPOTAPP_RUNTIME"


def docker() -> bool:
    """Draait de app in het Docker-image? Alleen als het image dat zegt (SPOTAPP_RUNTIME=docker)."""
    return os.environ.get(ENV, "").strip().lower() == DOCKER


def windows() -> bool:
    """Windows zelf: snelkoppeling, systeemvak, achtergrondmodus en de taal via de Windows-API. Een container
    is nooit Windows (ook niet onder Docker Desktop op Windows: daar draait Linux)."""
    return sys.platform == "win32"


def platform_id() -> str:
    """Voor welk soort computer deze Python gebouwd is: een naam uit PLATFORMS, of "" als er voor dit soort geen
    pakket bestaat (32 bits, een andere processor, een ander besturingssysteem). Het gaat om de Python die nu draait,
    niet om de computer: een Intel-Python op een Mac met Apple Silicon (Rosetta) hoort bij het Intel-pakket."""
    if sys.maxsize <= 2 ** 32:
        return ""
    if sys.platform == "win32":
        # platform.machine() meldt onder Windows de echte processor, ook aan de x64-Python uit de zip op een pc met
        # een ARM-processor (die draait daar nagebootst, zoals in 9.x). Hier telt waarvoor de Python gebouwd is.
        return "windows-x64" if sysconfig.get_platform() == "win-amd64" else ""
    system = {"linux": "linux", "darwin": "macos"}.get(sys.platform, "")
    cpu = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "")
    name = f"{system}-{cpu}"
    return name if name in PLATFORMS else ""


def kind(here: Path | None = None) -> str:
    """WINDOWS_ZIP, PACKAGE, SOURCE of DOCKER. 'here' alleen voor de tests (zie update.layout)."""
    if docker():
        return DOCKER
    from . import update
    if not update.layout(here):
        return SOURCE
    return WINDOWS_ZIP if update.PLATFORM.startswith("windows") else PACKAGE


def has_display() -> bool:
    """Is er een scherm waar een browser op kan? Onder Windows en macOS altijd. Onder Linux alleen met een grafische
    sessie (X11 of Wayland): op een server zonder scherm, of via SSH, zou Python anders een tekstbrowser in het
    terminalvenster starten."""
    if sys.platform != "linux":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def opens_browser() -> bool:
    """Bij het starten de browser openen (tenzij --no-browser). In een container is er geen browser, en op een
    Linux-server zonder scherm ook niet."""
    return not docker() and has_display()


# Waar de lijst met vertrouwde certificaten staat, per soort Linux (en macOS). De Python in het pakket voor Linux en
# macOS heeft een eigen OpenSSL, die alleen in /etc/ssl kijkt; niet elke distributie zet de lijst daar neer.
CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",                 # Debian, Ubuntu, Raspberry Pi OS, Arch, Gentoo
    "/etc/pki/tls/certs/ca-bundle.crt",                   # Fedora, RHEL, AlmaLinux, Rocky Linux
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # idem, nieuwere versies
    "/etc/ssl/ca-bundle.pem",                             # openSUSE
    "/etc/ssl/cert.pem",                                  # macOS, Alpine
)


def ssl_context() -> ssl.SSLContext:
    """Voor elke beveiligde verbinding die de app zelf opzet (Usenet-server, GitHub): de certificaten van de
    computer zelf, niet een eigen lijst. Onder Windows, in Docker en vanaf de broncode is dat precies wat Python
    standaard doet. In het pakket voor Linux en macOS (sinds 10.0) zit een eigen OpenSSL die de lijst niet op elke
    computer vindt: daar zoekt de app hem zelf op (CA_FILES), en alleen als er echt geen is, geldt de lijst die met
    de app is meegeleverd (certifi)."""
    ctx = ssl.create_default_context()
    if windows() or docker() or not bundled_python():
        return ctx
    if ssl.get_default_verify_paths().cafile:  # de eigen OpenSSL vindt de lijst al (of SSL_CERT_FILE wijst hem aan)
        return ctx
    for name in CA_FILES:
        if os.path.isfile(name):
            try:
                ctx.load_verify_locations(cafile=name)
                return ctx
            except (OSError, ssl.SSLError):
                continue
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    return ctx


def bundled_python() -> bool:
    """Draait de app met de Python uit het pakket (app/<versie>/python)? Niet met een eigen Python (broncode)."""
    from . import update
    return update.layout() is not None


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

