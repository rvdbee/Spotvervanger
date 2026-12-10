"""requirements.lock (sinds 9.4): exacte pakketversies met hashes voor de Windows-zip en het Docker-image.

requirements.txt blijft voor wie vanaf de broncode draait (alleen minimumversies). Het lock-bestand moet daar
binnen vallen, elk pakket moet een hash hebben, en in GitHub Actions (SPOTAPP_LOCKED=1) draaien de tests met
precies deze versies.
"""
import os
import re
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def numbers(version: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def lock_entries() -> dict:
    entries, name = {}, None
    for line in (ROOT / "requirements.lock").read_text("utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$", line)
        if m:
            name = canon(m[1])
            assert name not in entries, f"{name} staat twee keer in requirements.lock"
            entries[name] = {"version": m[2], "marker": m[3] or "", "hashes": []}
        elif line.strip().startswith("--hash="):
            entries[name]["hashes"].append(line.strip().removeprefix("--hash=").rstrip(" \\"))
        else:
            assert not line.strip() or line.lstrip().startswith("#"), f"onverwachte regel: {line!r}"
    return entries


def test_every_package_pinned_with_hashes():
    entries = lock_entries()
    assert len(entries) >= 20
    for name, e in entries.items():
        assert e["hashes"], f"{name} heeft geen hash"
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in e["hashes"]), name


def test_within_requirements_txt():
    entries = lock_entries()
    for line in (ROOT / "requirements.txt").read_text("utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.-]*)\s*>=\s*([\d.]+)", line)
        assert m, f"requirements.txt: onverwachte regel {line!r}"
        name = canon(m[1])
        assert name in entries, f"{name} ontbreekt in requirements.lock"
        assert numbers(entries[name]["version"]) >= numbers(m[2]), name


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
