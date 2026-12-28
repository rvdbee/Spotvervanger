"""Het herstel na een downloadprogramma testen met het echte pakket, het echte startscript en de meegeleverde Python.

    python tests/package_renamed.py Spotvervanger-<versie>-windows.zip

Draait in GitHub Actions na het maken van de Windows-zip (job 'zip'). Wie het pakket uit een spot haalt, krijgt het
via een downloadprogramma, en SABnzbd verandert een download na afloop: achter ruim tweehonderd bestanden zet hij een
extensie (python314._pth wordt python314._pth.txt, _ssl.pyd wordt _ssl.pyd.exe, VERSION wordt VERSION.txt). Dan
startte de app niet meer. Sinds 10.0 zetten start.bat en de app die namen zelf terug (spotapp/filenames.py).

Deze test pakt de zip uit, verandert de bestanden zoals SABnzbd dat doet (tests/sab_renames.py: zoals de nieuwste
versie, en zoals de versies tot en met 5.1 onder Windows), start met start.bat en vergelijkt de map daarna met de
zip. Daarna de gevallen waarin herstellen niet kan: dan moet er een melding komen die zegt wat je moet doen. Geen
pytest-bestand: het heeft het gebouwde pakket nodig.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sab_renames  # noqa: E402

FOLDER = "Spotvervanger 10.0"  # zo heet de map bij iemand thuis: de naam van de spot, met een spatie erin


def start(folder: Path, *args: str) -> str:
    """Dubbelklikken op start.bat: wat er in het zwarte venster komt te staan."""
    r = subprocess.run(["cmd", "/d", "/c", "start.bat", *args], cwd=folder, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    return r.stdout.decode("utf-8", "replace")


def files(folder: Path) -> dict[str, int]:
    """Alle bestanden in de map, met hun grootte."""
    return {p.relative_to(folder).as_posix(): p.stat().st_size for p in folder.rglob("*") if p.is_file()}


def cache(name: str) -> bool:
    return "__pycache__" in name.split("/")


def main():
    zpath = Path(sys.argv[1]).resolve()
    tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.mkdtemp()) / "hersteltest"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        top = infos[0].filename.split("/")[0]
        assert all(i.filename.startswith(top + "/") for i in infos), "de zip heeft niet één map bovenaan"
        packed = {i.filename[len(top) + 1:]: i.file_size for i in infos}
        version = z.read(f"{top}/app/current.txt").decode("ascii").strip()
        here = f"app/{version}/"
        listed = json.loads(z.read(f"{top}/{here}files.json"))["files"]
    python = next(n for n in packed if n.startswith(here + "python/python3") and n.endswith("._pth"))
    ok = f"Spotvervanger {version} OK"

    def unpack(name: str) -> Path:
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp / name)
        (tmp / name / top).rename(tmp / name / FOLDER)  # SABnzbd haalt de map uit de zip weg: de inhoud staat direct
        return tmp / name / FOLDER                      # in de map van de download

    # De lijst in het pakket noemt precies wat er in de zip zit
    assert sorted(listed) == sorted(n[len(here):] for n in packed if n.startswith(here) and n != here + "files.json")
    print(f"{here}files.json: {len(listed)} bestanden, gelijk aan de zip")

    restored = {}
    for encoding, who in (("utf-8", "SABnzbd 5.2"), ("cp1252", "SABnzbd tot en met 5.1")):
        folder = unpack(encoding)
        renamed = sab_renames.damage(folder, encoding)
        # De nabootsing doet wat we van SABnzbd kennen: zonder herstel start hier niets meer
        assert renamed.get(python) == python + ".txt" and renamed.get(here + "VERSION") == here + "VERSION.txt", renamed
        assert sum(new == old + ".exe" for old, new in renamed.items() if old.endswith(".pyd")) >= 20, renamed
        assert renamed.get("README.md") == "README.md.txt" and len(files(folder)) == len(packed)  # niets uitgepakt
        out = start(folder, "--selftest")
        assert ok in out and "Bestandsnamen teruggezet" in out and "Restored" in out, out
        after = files(folder)
        gone = sorted(n for n in packed if n not in after)
        extra = sorted(n for n in after if n not in packed and not cache(n))
        other = sorted(n for n in packed if n in after and not cache(n) and after[n] != packed[n])
        assert not gone and not extra and not other, (gone, extra, other, out)
        out = start(folder, "--selftest")  # de tweede keer is er niets meer te doen
        assert ok in out and "teruggezet" not in out, out
        restored[encoding] = folder
        caches = sum(old.endswith(".pyc") for old in renamed)
        print(f"Zoals {who}: {len(renamed)} namen veranderd ({caches} keer .pyc), na start.bat is de map weer gelijk "
              f"aan de zip en start de app")

    # Een bestand dat de app nodig heeft is echt weg (een virusscanner hield het tegen): uitleg, en de keer daarna
    # gaat het herstel verder
    folder = unpack("weg")
    renamed = sab_renames.damage(folder)
    name = next(n for n in sorted(renamed) if n.endswith("/_ssl.pyd"))
    kept = (folder / renamed[name]).read_bytes()
    (folder / renamed[name]).unlink()
    out = start(folder, "--selftest")
    assert "kan zo niet starten" in out and "cannot start like this" in out and name[len(here):] in out, out
    assert "releases" in out and ok not in out and "Traceback" not in out and "No module named" not in out, out
    assert not (folder / here / "VERSION").exists()
    (folder / renamed[name]).write_bytes(kept)
    out = start(folder, "--selftest")
    assert ok in out and (folder / name).is_file() and (folder / here / "VERSION").is_file(), out
    print(f"{name[len(here):]} weg: uitleg in plaats van een fout, en na het terugzetten start de app weer")

    # Het bestand met het zoekpad van Python is helemaal weg: dan kan alleen start.bat nog iets zeggen
    folder = restored["utf-8"]
    (folder / python).unlink()
    out = start(folder, "--selftest")
    assert "python3xx._pth ontbreekt" in out and "python3xx._pth is missing" in out and "releases" in out, out
    assert ok not in out and "No module named" not in out and "Could not find platform" not in out, out
    print(f"{python[len(here):]} weg: start.bat zegt wat je moet doen en start Python niet")


if __name__ == "__main__":
    main()
