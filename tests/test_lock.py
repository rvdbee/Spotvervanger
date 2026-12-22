"""requirements.lock (sinds 9.4): exacte pakketversies met hashes voor de Windows-zip, de pakketten voor Linux en
macOS (sinds 10.0) en het Docker-image.

requirements.txt blijft voor wie vanaf de broncode draait (alleen minimumversies). Het lock-bestand moet daar
binnen vallen, elk pakket moet een hash hebben, en in GitHub Actions (SPOTAPP_LOCKED=1) draaien de tests met
precies deze versies. Een pakket mag vaker in het lock-bestand staan als elke regel een eigen voorwaarde heeft
(zoals alleen voor Intel-Macs): op elk platform waarvoor een pakket gemaakt wordt, geldt er dan precies één.
"""
import os
import re
from importlib import metadata
from pathlib import Path

import pytest
from packaging.markers import Marker, default_environment
from packaging.specifiers import SpecifierSet

ROOT = Path(__file__).resolve().parent.parent

# Waar de pakketten uit het lock-bestand terechtkomen: de vijf pakketten onder Releases en het Docker-image
TARGETS = {"windows-x64": ("win32", "AMD64"), "linux-x64": ("linux", "x86_64"), "linux-arm64": ("linux", "aarch64"),
           "macos-arm64": ("darwin", "arm64"), "macos-x64": ("darwin", "x86_64")}


def environment(target: str | None = None) -> dict:
    """De omgeving waarin een voorwaarde uit het lock-bestand wordt uitgerekend: deze computer, of een van de
    platformen uit TARGETS (met CPython 3.14)."""
    env = default_environment()
    if target:
        system, cpu = TARGETS[target]
        env.update(sys_platform=system, platform_machine=cpu, implementation_name="cpython",
                   platform_python_implementation="CPython", python_version="3.14", python_full_version="3.14.0",
                   os_name="nt" if system == "win32" else "posix",
                   platform_system={"win32": "Windows", "linux": "Linux", "darwin": "Darwin"}[system])
    return env


def canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def numbers(version: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def lock_lines() -> list:
    """Alle regels van het lock-bestand: naam, versie, voorwaarde en hashes."""
    lines = []
    for line in (ROOT / "requirements.lock").read_text("utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$", line)
        if m:
            lines.append({"name": canon(m[1]), "version": m[2], "marker": (m[3] or "").strip(), "hashes": []})
        elif line.strip().startswith("--hash="):
            lines[-1]["hashes"].append(line.strip().removeprefix("--hash=").rstrip(" \\"))
        else:
            assert not line.strip() or line.lstrip().startswith("#"), f"onverwachte regel: {line!r}"
    return lines


def lock_entries(target: str | None = None) -> dict:
    """naam -> regel, voor de regels die gelden op deze computer (of op een platform uit TARGETS)."""
    env, entries = environment(target), {}
    for e in lock_lines():
        if e["marker"] and not Marker(e["marker"]).evaluate(env):
            continue
        assert e["name"] not in entries, f"{e['name']} geldt twee keer in requirements.lock ({target or 'hier'})"
        entries[e["name"]] = e
    return entries


def test_every_package_pinned_with_hashes():
    lines = lock_lines()
    assert len({e["name"] for e in lines}) >= 20
    for e in lines:
        assert e["hashes"], f"{e['name']} heeft geen hash"
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in e["hashes"]), e["name"]
    # Een pakket dat vaker voorkomt: elke regel met een eigen voorwaarde en een andere versie
    for name in {e["name"] for e in lines}:
        same = [e for e in lines if e["name"] == name]
        if len(same) > 1:
            assert all(e["marker"] for e in same) and len({e["version"] for e in same}) == len(same), name


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_same_packages_on_every_platform(target):
    """Op elk platform dezelfde pakketten (afgezien van wat alleen op één systeem nodig is), elk precies één keer."""
    here, there = lock_entries("linux-x64"), lock_entries(target)  # lock_entries weigert een dubbele regel
    assert len(there) >= 20
    for name in set(here) ^ set(there):
        marker = next(e["marker"] for e in lock_lines() if e["name"] == name)
        assert "sys_platform" in marker or "platform_system" in marker or "os_name" in marker, (name, marker)


def test_intel_mac_keeps_a_ready_made_argon2():
    """argon2-cffi-bindings levert vanaf 26.1 geen kant-en-klaar wheel meer voor Intel-Macs: daar blijft de laatste
    versie die dat wel heeft (zie requirements.txt). Mag weg zodra er geen pakket voor Intel-Macs meer is."""
    intel = lock_entries("macos-x64")["argon2-cffi-bindings"]["version"]
    assert numbers(intel) < (26,)
    for target in sorted(set(TARGETS) - {"macos-x64"}):
        assert numbers(lock_entries(target)["argon2-cffi-bindings"]["version"]) >= (26,), target


def requirement_lines() -> list:
    """requirements.txt: (naam, eis, voorwaarde) per regel."""
    out = []
    for line in (ROOT / "requirements.txt").read_text("utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.-]*)\s*((?:>=|<)\s*[\d.]+)\s*(?:;\s*(.+))?", line)
        assert m, f"requirements.txt: onverwachte regel {line!r}"
        out.append((canon(m[1]), m[2].replace(" ", ""), (m[3] or "").strip()))
    return out


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_within_requirements_txt(target):
    env, entries = environment(target), lock_entries(target)
    seen = set()
    for name, spec, marker in requirement_lines():
        if marker and not Marker(marker).evaluate(env):
            continue
        assert name in entries, f"{name} ontbreekt in requirements.lock"
        assert SpecifierSet(spec).contains(entries[name]["version"]), (name, spec, entries[name]["version"])
        seen.add(name)
    assert len(seen) >= 6


def test_no_telemetry_packages():
    """De app verzamelt niets (zie FastAPI-OpenTelemetry in app.py): de API van OpenTelemetry mag erin zitten
    (FastAPI heeft hem nodig), een SDK of exporter die echt iets verstuurt niet."""
    names = set(lock_entries())
    assert not {n for n in names if n.startswith("opentelemetry-") and n != "opentelemetry-api"}
    assert not {n for n in names if "sentry" in n or ("telemetry" in n and not n.startswith("opentelemetry-"))}


@pytest.mark.skipif(os.environ.get("SPOTAPP_LOCKED") != "1", reason="alleen met de pakketten uit het lock-bestand")
def test_tests_run_with_the_locked_versions():
    for name, e in lock_entries().items():
        if "PyPy" in e["marker"] and "!=" not in e["marker"]:
            continue
        assert metadata.version(name) == e["version"], name
