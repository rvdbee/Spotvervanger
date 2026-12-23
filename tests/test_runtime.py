"""Platformlaag (spotapp/runtime.py, sinds 9.4): Windows-zip, het pakket voor Linux of macOS (sinds 10.0), broncode
of Docker.

De antwoorden voor Windows en de broncode moeten precies blijven wat ze in 9.3b10 waren; Docker alleen als het
image dat zegt (SPOTAPP_RUNTIME=docker), nooit geraden.
"""
import platform
import ssl
import sys
import sysconfig
from pathlib import Path

import pytest

from spotapp import __main__ as main
from spotapp import runtime, update, winshortcut, wintray
from spotapp.auth import Auth

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv(runtime.ENV, raising=False)


@pytest.fixture(autouse=True)
def as_windows(monkeypatch):
    """De tests hieronder gaan over de Windows-zip, op welke computer ze ook draaien; de tests voor het pakket voor
    Linux en macOS kiezen zelf een ander platform."""
    monkeypatch.setattr(update, "PLATFORM", "windows-x64")


def _install(tmp_path, version="9.4a1", python=("python.exe",)):
    """Zoals uit de Windows-zip: app/<versie>/python/python.exe en app/current.txt. Het pakket voor Linux en macOS
    heeft dezelfde opbouw, met de Python in python/bin/python3."""
    app = tmp_path / "Spotvervanger" / "app"
    exe = (app / version / "python").joinpath(*python)
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    (app / "current.txt").write_text(version)
    return app / version


def test_kind(no_env, tmp_path):
    assert runtime.kind() == runtime.SOURCE  # de tests draaien vanaf de broncode
    assert runtime.kind(ROOT) == runtime.SOURCE
    assert runtime.kind(_install(tmp_path)) == runtime.WINDOWS_ZIP
    assert not runtime.docker()


def test_docker_only_when_the_image_says_so(monkeypatch, tmp_path):
    for i, value in enumerate(("docker", "Docker", " docker\n")):
        monkeypatch.setenv(runtime.ENV, value)
        assert runtime.docker() and runtime.kind() == runtime.DOCKER
        assert runtime.kind(_install(tmp_path / str(i))) == runtime.DOCKER
    for value in ("", "0", "windows", "source", "dockerx", "podman"):
        monkeypatch.setenv(runtime.ENV, value)
        assert not runtime.docker() and runtime.kind() == runtime.SOURCE
    # Geen gok op /.dockerenv of cgroups: de broncode in een eigen container gedraagt zich als de broncode
    monkeypatch.delenv(runtime.ENV)
    monkeypatch.setattr(Path, "exists", lambda self: True)
    assert not runtime.docker()


def test_same_answers_as_9_3b10(no_env, tmp_path, monkeypatch):
    """Windows en de broncode: alles zoals vóór de platformlaag."""
    on_windows = sys.platform == "win32"
    assert runtime.windows() is on_windows
    assert wintray.supported() is on_windows and winshortcut.supported() is on_windows
    monkeypatch.setenv("DISPLAY", ":0")  # Linux: een grafische sessie (zie test_no_browser_without_a_screen)
    assert runtime.opens_browser()
    authz = Auth(tmp_path)
    assert main.listen_host(None, authz) == "127.0.0.1"  # standaard alleen deze pc
    authz.update({"network": True}, current="", trusted=True, key="pc", network=False, keep=None)
    assert main.listen_host(None, authz) == "0.0.0.0"  # vinkje bij Beveiliging (9.3b9)
    assert main.listen_host("127.0.0.1", authz) == "127.0.0.1"  # --host gaat voor
    assert runtime.listen_host(None, False) == "127.0.0.1" and runtime.listen_host(None, True) == "0.0.0.0"
    assert runtime.listen_host("192.168.1.10", False) == "192.168.1.10"


def test_docker_answers(monkeypatch):
    monkeypatch.setenv(runtime.ENV, "docker")
    assert not runtime.opens_browser()  # geen browser in een container
    assert runtime.listen_host(None, False) == "0.0.0.0"  # alleen bereikbaar via de poort uit compose
    assert runtime.listen_host("127.0.0.1", False) == "127.0.0.1"  # --host gaat ook hier voor


def test_layout_is_still_detected_the_same_way(tmp_path):
    """runtime.kind leunt op update.layout: niets aan veranderd."""
    vdir = _install(tmp_path, "9.3b10")
    assert update.layout(vdir).version == "9.3b10"
    (vdir.parent / "current.txt").unlink()
    assert runtime.kind(vdir) == runtime.SOURCE


PACKAGES = ("linux-x64", "linux-arm64", "macos-arm64", "macos-x64")


@pytest.mark.parametrize("name", PACKAGES)
def test_package_for_linux_and_macos(no_env, tmp_path, monkeypatch, name):
    """Het pakket voor Linux en macOS (sinds 10.0): dezelfde opbouw als de Windows-zip, met de Python in
    python/bin/python3. Een map met alleen python.exe is daar geen installatie."""
    monkeypatch.setattr(update, "PLATFORM", name)
    vdir = _install(tmp_path / "a", "10.0b1", python=("bin", "python3"))
    assert runtime.kind(vdir) == runtime.PACKAGE
    lay = update.layout(vdir)
    assert lay.version == "10.0b1" and lay.python("10.0b1") == vdir / "python" / "bin" / "python3"
    assert runtime.kind(_install(tmp_path / "b", "10.0b1")) == runtime.SOURCE
    monkeypatch.setenv(runtime.ENV, "docker")
    assert runtime.kind(vdir) == runtime.DOCKER


def test_platform_names(monkeypatch):
    """Welk pakket bij deze Python hoort. Onbekende combinaties geven "" (dan is er geen pakket en dus geen
    automatisch bijwerken)."""
    cases = {("win32", "AMD64"): "windows-x64", ("linux", "x86_64"): "linux-x64", ("linux", "aarch64"): "linux-arm64",
             ("darwin", "arm64"): "macos-arm64", ("darwin", "x86_64"): "macos-x64", ("linux", "armv7l"): "",
             ("win32", "ARM64"): "", ("freebsd14", "amd64"): "", ("linux", "riscv64"): "", ("linux", ""): ""}
    built_for = {"AMD64": "win-amd64", "ARM64": "win-arm64"}  # Windows: waarvoor de Python zelf gebouwd is
    for (system, cpu), want in cases.items():
        monkeypatch.setattr(sys, "platform", system)
        monkeypatch.setattr(platform, "machine", lambda cpu=cpu: cpu)
        monkeypatch.setattr(sysconfig, "get_platform", lambda cpu=cpu: built_for.get(cpu, "linux-" + cpu))
        assert runtime.platform_id() == want, (system, cpu)
    # De Windows-zip (x64-Python) op een pc met een ARM-processor: Windows meldt ARM64, de Python is x64
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(platform, "machine", lambda: "ARM64")
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-amd64")
    assert runtime.platform_id() == "windows-x64"
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win32")  # een 32-bits Python op 64-bits Windows
    assert runtime.platform_id() == ""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(sys, "maxsize", 2 ** 31 - 1)  # een 32-bits Python op een 64-bits computer
    assert runtime.platform_id() == ""
    assert set(cases.values()) - {""} == set(runtime.PLATFORMS)


def test_this_computer_has_a_known_platform_or_none():
    assert runtime.platform_id() in runtime.PLATFORMS + ("",)


def test_no_browser_without_a_screen(no_env, monkeypatch):
    """Linux zonder grafische sessie (een server, of via SSH): geen browser openen. Python zou anders een
    tekstbrowser in het terminalvenster starten. Windows en macOS hebben altijd een scherm."""
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert not runtime.has_display() and not runtime.opens_browser()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert runtime.has_display() and runtime.opens_browser()
    monkeypatch.delenv("WAYLAND_DISPLAY")
    monkeypatch.setenv("DISPLAY", ":0")
    assert runtime.has_display()
    monkeypatch.delenv("DISPLAY")
    for system in ("win32", "darwin"):
        monkeypatch.setattr(sys, "platform", system)
        assert runtime.has_display() and runtime.opens_browser()
    assert "start.sh --set-password" in main.no_display_text() and "--host 0.0.0.0" in main.no_display_text()


class _Paths:
    def __init__(self, cafile):
        self.cafile = cafile


def test_certificates_of_the_computer(no_env, tmp_path, monkeypatch):
    """Beveiligde verbindingen gebruiken de certificaten van de computer. Vanaf de broncode, onder Windows en in
    Docker is dat wat Python zelf doet. Alleen de Python uit het pakket voor Linux en macOS zoekt de lijst op, en
    valt pas als er geen is terug op de meegeleverde lijst."""
    loaded = []
    real = ssl.SSLContext.load_verify_locations
    # Alleen bestanden tellen: onder Windows laadt Python zelf de certificaten van Windows, als gegevens (cadata)
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations",
                        lambda self, cafile=None, capath=None, cadata=None: cafile and loaded.append(cafile))
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: _Paths(None))
    monkeypatch.setattr(runtime, "windows", lambda: False)
    ctx = runtime.ssl_context()  # broncode: niets extra's
    assert loaded == [] and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    monkeypatch.setattr(runtime, "bundled_python", lambda: True)
    bundle = tmp_path / "ca-bundle.crt"
    bundle.write_text("x")
    monkeypatch.setattr(runtime, "CA_FILES", (str(tmp_path / "bestaat-niet.crt"), str(bundle), "/etc/ssl/cert.pem"))
    ctx = runtime.ssl_context()
    assert loaded == [str(bundle)] and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    # De eigen OpenSSL vindt de lijst al (of SSL_CERT_FILE wijst hem aan): niets doen
    loaded.clear()
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: _Paths("/etc/ssl/cert.pem"))
    runtime.ssl_context()
    assert loaded == []
    # Nergens een lijst: die van het pakket (certifi)
    import certifi
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: _Paths(None))
    monkeypatch.setattr(runtime, "CA_FILES", (str(tmp_path / "bestaat-niet.crt"),))
    runtime.ssl_context()
    assert loaded == [certifi.where()]
    # Windows en Docker: nooit zelf zoeken
    loaded.clear()
    monkeypatch.setattr(runtime, "windows", lambda: True)
    runtime.ssl_context()
    monkeypatch.setattr(runtime, "windows", lambda: False)
    monkeypatch.setenv(runtime.ENV, "docker")
    runtime.ssl_context()
    assert loaded == []
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", real)


def test_certifi_list_is_usable():
    """De meegeleverde lijst (het vangnet hierboven) bestaat en is te laden."""
    import certifi
    ctx = ssl.create_default_context(cafile=certifi.where())
    assert len(ctx.get_ca_certs()) > 50
