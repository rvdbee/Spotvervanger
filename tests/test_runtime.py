"""Platformlaag (spotapp/runtime.py, sinds 9.4): Windows-zip, broncode of Docker.

De antwoorden voor Windows en de broncode moeten precies blijven wat ze in 9.3b10 waren; Docker alleen als het
image dat zegt (SPOTAPP_RUNTIME=docker), nooit geraden.
"""
import sys
from pathlib import Path

import pytest

from spotapp import __main__ as main
from spotapp import runtime, update, winshortcut, wintray
from spotapp.auth import Auth

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv(runtime.ENV, raising=False)


def _install(tmp_path, version="9.4a1"):
    """Zoals uit de Windows-zip: app/<versie>/python/python.exe en app/current.txt."""
    app = tmp_path / "Spotvervanger" / "app"
    (app / version / "python").mkdir(parents=True)
    (app / version / "python" / "python.exe").write_bytes(b"MZ")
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


def test_same_answers_as_9_3b10(no_env, tmp_path):
    """Windows en de broncode: alles zoals vóór de platformlaag."""
    on_windows = sys.platform == "win32"
    assert runtime.windows() is on_windows
    assert wintray.supported() is on_windows and winshortcut.supported() is on_windows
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
