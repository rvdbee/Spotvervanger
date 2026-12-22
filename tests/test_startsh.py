"""start.sh (sinds 10.0): Spotvervanger starten onder Linux en macOS, uit het pakket of vanaf de broncode.

Hetzelfde werk als start.bat onder Windows: de versie uit app/current.txt starten met de meegeleverde Python, na
code 75 (bijwerken, terugvallen) opnieuw starten, en een begrijpelijke melding als het uitpakken niet af is of als er
geen Python is. De eerste test leest de scripts alleen (overal); de andere draaien start.sh echt, met een nagemaakte
Python (een klein shellscript), en hebben dus een Unix-shell nodig.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SH = ROOT / "start.sh"
SCRIPTS = ("start.sh", "start-demo.sh", "start.command")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="start.sh draait onder Linux en macOS")
pytestmark = pytest.mark.skipif(not SH.is_file(), reason="start.sh zit niet in het Docker-image")


def test_scripts_are_well_formed():
    for name in SCRIPTS:
        raw = (ROOT / name).read_bytes()
        assert raw.startswith(b"#!/bin/sh\n"), name
        assert b"\r" not in raw, f"{name}: Windows-regeleinden, daar struikelt de shell over"
        raw.decode("utf-8")
    text = SH.read_text(encoding="utf-8")
    assert "https://github.com/rvdbee/Spotvervanger/releases/latest" in text
    assert "niet Source code" in text and "not Source" in text  # de melding bij de broncode zonder Python
    assert "Is het uitpakken afgebroken?" in text and "Was unpacking interrupted?" in text
    assert "[[" not in text and "function " not in text  # gewone sh (dash op Debian en Ubuntu), geen bash
    demo = (ROOT / "start-demo.sh").read_text(encoding="utf-8")
    assert "--demo --data data-demo --port 8766" in demo  # zoals start-demo.bat


@posix_only
def test_scripts_pass_the_syntax_check():
    for name in SCRIPTS:
        r = subprocess.run(["/bin/sh", "-n", str(ROOT / name)], capture_output=True, text=True)
        assert r.returncode == 0, (name, r.stderr)


FAKE_PYTHON = """#!/bin/sh
# Nagemaakte Python: schrijft op waarmee hij gestart is en doet wat in 'gedrag' naast dit script staat.
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
echo "$(basename "$(dirname "$(dirname "$here")")") $*" >> "$root/gestart.log"
. "$here/gedrag"
"""


def _package(tmp_path: Path, versions: dict, current: str) -> Path:
    """Een map zoals het pakket: start.sh, app/current.txt en per versie een (nagemaakte) Python en het programma.
    'versions' geeft per versie wat die Python doet (regels shell)."""
    folder = tmp_path / "Spotvervanger-test"
    for version, behaviour in versions.items():
        bindir = folder / "app" / version / "python" / "bin"
        bindir.mkdir(parents=True)
        (bindir / "python3").write_text(FAKE_PYTHON, encoding="utf-8")
        (bindir / "python3").chmod(0o755)
        (bindir / "gedrag").write_text(behaviour + "\n", encoding="utf-8")
        (folder / "app" / version / "spotapp").mkdir()
        (folder / "app" / version / "spotapp" / "__main__.py").write_text("", encoding="utf-8")
    (folder / "app" / "current.txt").write_text(current + "\n", encoding="utf-8")
    (folder / "start.sh").write_bytes(SH.read_bytes())
    return folder


def _run(folder: Path, *args: str, script: str | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/sh", script or str(folder / "start.sh"), *args], cwd="/", stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)


def _started(folder: Path) -> list:
    log = folder / "gestart.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@posix_only
def test_package_starts_the_current_version(tmp_path):
    """De Python van de versie uit current.txt, los van de omgeving (-I) en met de uitvoer meteen in beeld (-u);
    wat je achter start.sh zet, gaat door naar de app. De code van de app is de code van start.sh."""
    folder = _package(tmp_path, {"10.0b1": "exit 0", "9.9": "exit 0"}, "10.0b1")
    r = _run(folder, "--port", "1234", "--data", "een map")
    assert r.returncode == 0, r.stdout
    assert _started(folder) == ["10.0b1 -I -u -m spotapp --port 1234 --data een map"]
    (folder / "app" / "10.0b1" / "python" / "bin" / "gedrag").write_text("exit 3\n")
    assert _run(folder).returncode == 3


@posix_only
def test_restart_after_an_update(tmp_path):
    """Code 75: opnieuw starten, met de versie die dan in current.txt staat (bijwerken of terugvallen)."""
    folder = _package(tmp_path, {"10.0b1": 'echo 10.1 > "$root/app/current.txt"; exit 75', "10.1": "exit 0"}, "10.0b1")
    r = _run(folder, "--no-browser")
    assert r.returncode == 0, r.stdout
    assert _started(folder) == ["10.0b1 -I -u -m spotapp --no-browser", "10.1 -I -u -m spotapp --no-browser"]


@posix_only
def test_unfinished_unpacking_is_explained(tmp_path):
    """Het programma of de Python van de versie uit current.txt ontbreekt (uitpakken afgebroken): een melding in
    plaats van een onbegrijpelijke fout van de shell."""
    folder = _package(tmp_path, {"10.0b1": "exit 0"}, "10.0b1")
    (folder / "app" / "10.0b1" / "spotapp" / "__main__.py").unlink()
    r = _run(folder)
    assert r.returncode == 1 and _started(folder) == []
    assert "Is het uitpakken afgebroken?" in r.stdout and "Was unpacking interrupted?" in r.stdout
    assert "app/10.0b1" in r.stdout
    (folder / "app" / "current.txt").write_text("10.5\n")  # een versie die er niet is
    r = _run(folder)
    assert r.returncode == 1 and "app/10.5" in r.stdout and _started(folder) == []


@posix_only
def test_python_that_does_not_run_here_is_explained(tmp_path):
    """Het pakket voor een andere processor of een ander systeem: de shell kan de Python niet starten (code 126)."""
    folder = _package(tmp_path, {"10.0b1": "exit 0"}, "10.0b1")
    (folder / "app" / "10.0b1" / "python" / "bin" / "python3").write_bytes(b"\x00geen programma\x00" * 20)
    r = _run(folder)
    assert r.returncode in (126, 127), r.stdout
    assert "linux-arm64" in r.stdout and "macos-x64" in r.stdout and "glibc" in r.stdout


@posix_only
def test_a_restart_loop_stops(tmp_path):
    folder = _package(tmp_path, {"10.0b1": "exit 75"}, "10.0b1")
    r = _run(folder)
    assert r.returncode == 1 and "start steeds opnieuw" in r.stdout and "keeps restarting" in r.stdout
    assert len(_started(folder)) == 5


WAITS = """trap 'echo "netjes gestopt" >> "$root/gestart.log"; exit 0' TERM
echo wacht >> "$root/gestart.log"
while :; do sleep 0.1; done"""


@posix_only
@pytest.mark.parametrize("sig", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_stop_signals_reach_the_app(tmp_path, sig):
    """Een stopsignaal naar start.sh (kill, systemd, het venster sluiten, Ctrl+C) gaat als TERM door naar de app;
    start.sh wacht tot die klaar is en meldt dan geen fout."""
    folder = _package(tmp_path, {"10.0b1": WAITS}, "10.0b1")
    p = subprocess.Popen(["/bin/sh", str(folder / "start.sh")], cwd=folder, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        end = time.monotonic() + 30
        while "wacht" not in _started(folder) and time.monotonic() < end:
            time.sleep(0.05)
        assert "wacht" in _started(folder)
        p.send_signal(getattr(signal, sig))
        out, _ = p.communicate(timeout=30)
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    assert p.returncode == 0, out
    assert _started(folder)[-1] == "netjes gestopt"


@posix_only
def test_started_through_a_link_from_another_folder(tmp_path):
    """start.sh werkt in zijn eigen map, ook via een snelkoppeling (symlink) ergens anders."""
    folder = _package(tmp_path, {"10.0b1": "exit 0"}, "10.0b1")
    (tmp_path / "bin").mkdir()
    link = tmp_path / "bin" / "spotvervanger"
    link.symlink_to(Path("..") / folder.name / "start.sh")
    r = _run(folder, script=str(link))
    assert r.returncode == 0 and _started(folder) == ["10.0b1 -I -u -m spotapp"], r.stdout


def _source(tmp_path: Path) -> Path:
    """Een map zoals de broncode: start.sh en requirements.txt, geen map app."""
    folder = tmp_path / "Spotvervanger-broncode"
    folder.mkdir()
    (folder / "start.sh").write_bytes(SH.read_bytes())
    (folder / "requirements.txt").write_text("", encoding="utf-8")
    return folder


@posix_only
def test_source_uses_its_own_environment(tmp_path):
    """De broncode met een omgeving (.venv) die al klaar is: daarmee starten, met SPOTAPP_RESTART=1 (dan mag de app
    om een herstart vragen) en opnieuw na code 75."""
    folder = _source(tmp_path)
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "spotvervanger-klaar").write_text("")
    py = folder / ".venv" / "bin" / "python"
    py.write_text('#!/bin/sh\necho "$SPOTAPP_RESTART $*" >> gestart.log\n'
                  'if [ ! -f eerder ]; then : > eerder; exit 75; fi\nexit 0\n')
    py.chmod(0o755)
    r = _run(folder, "--port", "1234")
    assert r.returncode == 0, r.stdout
    assert _started(folder) == ["1 -u -m spotapp --port 1234"] * 2


@posix_only
def test_source_without_python_points_to_the_package(tmp_path):
    """Wie 'Source code' downloadt op een computer zonder (nieuw genoeg) Python, krijgt te lezen welk bestand hij
    moet hebben."""
    folder = _source(tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("dirname", "readlink", "date", "uname", "rm", "tr"):  # wat start.sh zelf nodig heeft, geen Python
        for d in ("/usr/bin", "/bin"):
            if os.access(f"{d}/{name}", os.X_OK):
                (tools / name).symlink_to(f"{d}/{name}")
                break
    old = tools / "python3"  # een Python die te oud is telt niet
    old.write_text("#!/bin/sh\nexit 1\n")
    old.chmod(0o755)
    r = subprocess.run(["/bin/sh", str(folder / "start.sh")], cwd="/", env={"PATH": str(tools)},
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
    assert r.returncode == 1, r.stdout
    assert "https://github.com/rvdbee/Spotvervanger/releases/latest" in r.stdout
    assert "linux-x64.tar.gz" in r.stdout and "niet Source code" in r.stdout and "not Source" in r.stdout
    assert not (folder / ".venv").exists()
