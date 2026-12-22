"""start.bat (sinds 9.5): de broncode starten op een pc zonder Python geeft een begrijpelijke melding.

Wie op GitHub per ongeluk 'Source code' downloadt in plaats van de Windows-zip en start.bat dubbelklikt, kreeg een
zwart venster met een melding van Windows over de Microsoft Store. start.bat kijkt nu eerst of er een Python is en
verwijst anders naar de Windows-zip.

De eerste test leest start.bat alleen (overal); de andere twee draaien hem echt en hebben Windows nodig.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

BAT = Path(__file__).resolve().parent.parent / "start.bat"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="start.bat draait alleen onder Windows")
pytestmark = pytest.mark.skipif(not BAT.is_file(), reason="start.bat zit niet in het Docker-image")


def test_start_bat_is_well_formed():
    raw = BAT.read_bytes()
    raw.decode("ascii")  # cmd leest het bestand in de codepagina van de pc: alleen ASCII is overal gelijk
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")  # Windows-regeleinden, anders vindt cmd labels niet
    lines = raw.decode("ascii").split("\r\n")
    labels = {line[1:].strip().lower() for line in lines if line.startswith(":") and not line.startswith("::")}
    targets = {m.lower() for line in lines if not line.upper().startswith("REM")
               for m in re.findall(r"\bgoto\s+:?(\w+)", line, re.I)}
    assert targets - {"eof"} <= labels, targets - labels
    assert {"geen_python", "geen_venv", "zonder_app", "systeemvak", "niet_af"} <= labels
    # De melding wijst naar de Windows-zip, in het Nederlands en het Engels
    text = "\r\n".join(lines)
    assert "https://github.com/rvdbee/Spotvervanger/releases/latest" in text
    assert "Windows-zip" in text and "Windows zip" in text and "niet Source code" in text
    # Sinds 10.0: eerst kijken of de Python en het programma van de versie uit current.txt er staan
    assert 'if not exist "app\\%SPOTAPP_V%\\python\\python.exe" goto niet_af' in text
    assert 'if not exist "app\\%SPOTAPP_V%\\spotapp\\__main__.py" goto niet_af' in text
    assert text.index("goto niet_af") < text.index('python.exe" -m spotapp')


def _run(folder: Path, path: str, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")}
    env["PATH"] = path
    r = subprocess.run(["cmd", "/d", "/c", "start.bat", *args], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    return r.stdout.decode("utf-8", "replace")


def _source_folder(tmp_path: Path) -> Path:
    """Een map zoals de broncode-zip: start.bat, requirements.txt en het programma (hier een klein nepprogramma)."""
    folder = tmp_path / "Spotvervanger-broncode"
    (folder / "spotapp").mkdir(parents=True)
    (folder / "start.bat").write_bytes(BAT.read_bytes())
    (folder / "requirements.txt").write_text("", encoding="ascii")
    (folder / "spotapp" / "__init__.py").write_text("", encoding="ascii")
    (folder / "spotapp" / "__main__.py").write_text(
        "import sys\nprint('NEPPROGRAMMA GESTART', sys.argv[1:], sys.prefix != sys.base_prefix)\n", encoding="ascii")
    return folder


@windows_only
def test_source_without_python_points_to_the_windows_zip(tmp_path):
    folder = _source_folder(tmp_path)
    system32 = str(Path(os.environ["SystemRoot"]) / "System32")
    out = _run(folder, system32)  # geen py en geen python te vinden
    assert "releases/latest" in out and "Windows-zip" in out and "Windows zip" in out, out
    assert "Microsoft Store" not in out and "is not recognized" not in out and "NEPPROGRAMMA" not in out, out
    assert not (folder / ".venv").exists()


@windows_only
def test_source_with_python_still_starts(tmp_path):
    folder = _source_folder(tmp_path)
    system32 = str(Path(os.environ["SystemRoot"]) / "System32")
    python_dir = str(Path(sys.base_prefix))  # de map met python.exe (ook als de tests zelf in een venv draaien)
    out = _run(folder, python_dir + os.pathsep + system32, "--proef")
    assert "NEPPROGRAMMA GESTART ['--proef'] True" in out, out  # gestart met de Python uit de nieuwe .venv
    assert "releases/latest" not in out and (folder / ".venv" / "Scripts" / "python.exe").is_file()


@windows_only
@pytest.mark.parametrize("missing", ["spotapp", "python"])
def test_unfinished_unzipping_is_explained(tmp_path, missing):
    """De zip is niet helemaal uitgepakt (afgebroken, of een virusscanner hield bestanden tegen): de map spotapp of
    de Python van de versie uit current.txt ontbreekt. Dat gaf "No module named spotapp"; sinds 10.0 een melding
    die zegt wat je moet doen, in het Nederlands en het Engels. De Python wordt dan niet eens gestart."""
    folder = tmp_path / "Spotvervanger-10.0"
    (folder / "app" / "10.0" / "python").mkdir(parents=True)
    (folder / "app" / "10.0" / "spotapp").mkdir()
    (folder / "start.bat").write_bytes(BAT.read_bytes())
    (folder / "app" / "current.txt").write_text("10.0", encoding="ascii")
    # Een 'Python' die verraadt dat hij gestart is (een .exe kan hier niet gemaakt worden: het bestand is er alleen)
    if missing != "python":
        (folder / "app" / "10.0" / "python" / "python.exe").write_bytes(b"geen programma")
    if missing != "spotapp":
        (folder / "app" / "10.0" / "spotapp" / "__main__.py").write_text("print('NEPPROGRAMMA')", encoding="ascii")
    out = _run(folder, str(Path(os.environ["SystemRoot"]) / "System32"))
    assert "niet compleet" in out and "missing or incomplete" in out and "app\\10.0" in out, out
    assert "Alles uitpakken" in out and "Extract All" in out, out
    assert "No module named" not in out and "NEPPROGRAMMA" not in out and "is not recognized" not in out, out

