"""Bestandsnamen terugzetten die een downloadprogramma heeft veranderd (sinds 10.0; alleen in het Windows-pakket).

Wie het pakket niet van GitHub haalt maar uit een spot, laat het meestal door SABnzbd binnenhalen. SABnzbd past een
download na afloop aan, met zijn standaardinstellingen (sinds 4.0; nagegaan met de echte SABnzbd 5.2.0):

- "Deobfuscate final filenames": achter elk bestand waarvan hij de extensie niet kent, zet hij een extensie die bij de
  inhoud past. python314._pth heet daarna python314._pth.txt, _ssl.pyd heet _ssl.pyd.exe en VERSION heet
  VERSION.txt: in het pakket van 10.0b5 ruim 200 bestanden. Bestaat de nieuwe naam al, dan komt er een nummer tussen
  (LICENSE.1.txt). De versies 4.0 tot en met 5.1 zien onder Windows bovendien sommige kleine .pyc-bestanden voor tekst
  aan (.pyc.txt).
- "Enable recursive unpacking": een zip die in het pakket zit, pakt hij uit in diezelfde map, en de zip gooit hij weg.
  Daarom heet de bibliotheek van Python in het pakket niet python3xx.zip maar python3xx.dat (zie de job 'zip' in
  .github/workflows/release.yml): die laat hij met rust.

Na het eerste vond de meegeleverde Python de app niet meer ("No module named spotapp"). Het herstel gaat in twee
stappen:

1. start.bat zet de naam van python3xx._pth terug: zonder dat bestand weet Python niet waar de app staat.
2. check() hieronder, het allereerste wat de app doet, zet de andere namen terug. Welke namen er horen te zijn staat
   in files.json naast de map spotapp: de lijst van alle bestanden van deze versie, gemaakt bij de bouw
   (tools/package_files.py). Ontbreekt er daarna nog iets wat de app nodig heeft, dan stopt hij met uitleg.

Deze code draait vóór alle andere imports van de app. Modules met een gecompileerd deel (.pyd, zoals socket en
sqlite3) zijn dan nog niet te laden: hier dus alleen wat in Python zelf zit (tests/test_filenames.py let daarop).
"""
from __future__ import annotations

import json
import os
import sys
import time

LIST = "files.json"   # de lijst van bestanden van deze versie: app/<versie>/files.json
MARK = "VERSION"      # staat dit bestand er, dan is er niets veranderd. Het wordt als laatste teruggezet, zodat een
                      # herstel dat halverwege is afgebroken de volgende keer verdergaat.
ROOT_FILES = ("README.md", "README.en.md", "LICENSE")  # los in de map met start.bat; niet nodig, wel zo netjes
# Zonder deze bestanden start de app niet (goed): alles in de map spotapp, en verder de code, de programmadelen en
# het zoekpad van Python. De rest (teksten van licenties, lijsten van pakketten, .pyc) kan hij missen.
NEEDED = (".py", ".pyd", ".dll", ".exe", ".dat", "._pth")

BACK = ("Bestandsnamen teruggezet die je downloadprogramma had veranderd: {n}. / "
        "Restored {n} file names that your download program had changed.")
GONE = """
Spotvervanger kan zo niet starten: in de map van het programma ontbreken bestanden ({n}, zoals {names}).{error}
Waarschijnlijk heeft je downloadprogramma (zoals SABnzbd) het pakket na het downloaden veranderd, of heeft een
virusscanner bestanden tegengehouden. Download Spotvervanger-...-windows.zip van

    https://github.com/rvdbee/Spotvervanger/releases

pak die uit met Windows (rechtsklik op de zip, Alles uitpakken) en dubbelklik daar op start.bat. Je gegevens
staan in de map data: die kun je daarna overzetten.

Spotvervanger cannot start like this: files are missing from the program folder ({n}, such as {names}).
Your download program (such as SABnzbd) probably changed the package after downloading, or a virus scanner held
files back. Download Spotvervanger-...-windows.zip from the address above, unzip it with Windows (right-click the
zip, Extract All) and double-click start.bat there. Your data is in the data folder: you can move that over
afterwards.
"""


def _safe(name) -> bool:
    """Een naam uit de lijst mag alleen naar een bestand binnen de map van de versie wijzen."""
    if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name or ":" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def write_list(vdir: str) -> list[str]:
    """De lijst schrijven (bij de bouw): alle bestanden in de map van de versie, met / ertussen."""
    names = []
    for folder, _, files in os.walk(vdir):
        rel = os.path.relpath(folder, vdir).replace(os.sep, "/")
        names += [f if rel == "." else f"{rel}/{f}" for f in files]
    names = sorted(n for n in names if n != LIST)
    with open(os.path.join(vdir, LIST), "w", encoding="ascii", newline="\n") as out:
        json.dump({"files": names}, out, indent=0)
        out.write("\n")
    return names


def read_list(vdir: str) -> list[str] | None:
    """De namen uit de lijst, of None: er is geen (bruikbare) lijst."""
    try:
        with open(os.path.join(vdir, LIST), encoding="ascii") as f:
            names = json.load(f)["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(names, list) or not all(_safe(n) for n in names):
        return None
    return names


def _changed(name: str, now: str) -> bool:
    """Is 'now' de naam die een downloadprogramma van 'name' maakte? Dat is de naam met een extensie erachter
    (name.txt, name.exe), eventueel met een nummer ertussen (name.1.txt)."""
    if not now.startswith(name + "."):
        return False
    rest = now[len(name) + 1:].split(".")
    ext = rest[-1]
    return ext.isascii() and ext.isalnum() and (len(rest) == 1 or (len(rest) == 2 and rest[0].isdigit()))


def _rename(old: str, new: str) -> str:
    """Hernoemen; een virusscanner kan een bestand even vasthouden, dan nog een paar keer proberen. Geeft de
    foutmelding terug, of "" als het gelukt is."""
    problem = ""
    for _ in range(5):
        try:
            os.rename(old, new)
            return ""
        except OSError as e:
            problem = str(e)
            time.sleep(0.2)
    return problem


def _needed(name: str) -> bool:
    if "__pycache__" in name.split("/"):
        return False
    return name == MARK or name.startswith("spotapp/") or name.lower().endswith(NEEDED)


def restore(vdir: str | None = None) -> tuple[int, list[str], str] | None:
    """Zet de veranderde namen terug. None: er was niets te doen. Anders: hoeveel namen er zijn teruggezet, welke
    bestanden die de app nodig heeft nog ontbreken, en bij het eerste daarvan de fout bij het hernoemen (of "")."""
    vdir = vdir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mark = os.path.join(vdir, MARK)
    if os.path.exists(mark):
        return None  # zo gaat het bijna altijd: één blik op de schijf
    names = read_list(vdir)
    if names is None:
        return None  # de broncode, of een pakket zonder lijst (van voor 10.0)
    paths = {n: os.path.join(vdir, *n.split("/")) for n in names if n != MARK}
    others = []
    app = os.path.dirname(vdir)
    if os.path.basename(app).lower() == "app" and os.path.isfile(os.path.join(app, "current.txt")):
        others = [os.path.join(os.path.dirname(app), n) for n in ROOT_FILES]
    expected: dict[str, set] = {}  # per map: de namen die er horen te staan (die zijn zelf nooit een veranderde naam)
    for path in [*paths.values(), *others, mark]:
        expected.setdefault(os.path.dirname(path), set()).add(os.path.basename(path))
    present: dict[str, list] = {}  # per map: wat er nu staat
    errors: dict[str, str] = {}
    done = 0

    def put_back(path: str) -> None:
        nonlocal done
        if os.path.exists(path):
            return
        folder, name = os.path.split(path)
        if folder not in present:
            try:
                present[folder] = os.listdir(folder)
            except OSError:
                present[folder] = []
        found = [f for f in present[folder] if _changed(name, f) and f not in expected[folder]
                 and os.path.isfile(os.path.join(folder, f))]
        if len(found) != 1:
            return  # niets gevonden, of niet te zeggen welke het was: laten staan
        problem = _rename(os.path.join(folder, found[0]), path)
        if problem:
            errors[path] = problem
        else:
            done += 1
            present[folder].remove(found[0])

    for path in [*paths.values(), *others]:
        put_back(path)
    missing = [n for n, path in paths.items() if _needed(n) and not os.path.exists(path)]
    if not missing:
        # Als laatste, en alleen als alles er staat wat de app nodig heeft: anders gaat het de volgende keer verder
        put_back(mark)
        if not os.path.exists(mark):
            paths[MARK] = mark
            missing = [MARK]
    return done, missing, next((errors[paths[n]] for n in missing if paths[n] in errors), "")


def check(vdir: str | None = None) -> None:
    """Het allereerste bij het starten (spotapp/__main__.py). Ontbreekt er na het herstel nog iets wat de app nodig
    heeft, dan stoppen met uitleg in plaats van met een onbegrijpelijke fout verderop."""
    result = restore(vdir)
    if result is None:
        return
    done, missing, error = result
    if missing:
        names = ", ".join(missing[:3]) + (", ..." if len(missing) > 3 else "")
        error = f"\nEen naam terugzetten lukte niet / putting a name back failed: {error}" if error else ""
        print(GONE.format(n=len(missing), names=names, error=error), file=sys.stderr)
        sys.exit(1)
    if done:
        print(BACK.format(n=done))
