"""Nabootsen wat SABnzbd na het downloaden met de bestanden van het Windows-pakket doet (wat en waarom:
spotapp/filenames.py). Voor tests/test_filenames.py en tests/package_renamed.py.

Zo dicht mogelijk bij SABnzbd zelf (sabnzbd/deobfuscate_filenames.py en sabnzbd/utils/file_extension.py, 5.2.0). De
uitkomst is vergeleken met een echte SABnzbd 5.2.0 op standaardinstellingen, die het pakket ophaalde bij een
nagebootste nieuwsserver. Voor het pakket van 10.0b5: dezelfde 205 veranderde namen, na het uitpakken van
python314.zip. Voor het pakket zoals de bouw het sinds 10.0 maakt: dezelfde 202 namen, en niets uitgepakt. De oudere
versies zijn niet gedraaid: hun gedrag komt uit hun eigen code (file_extension.py van 3.5 tot en met 5.1).

- Een zip in het pakket wordt in zijn eigen map uitgepakt en daarna weggegooid ("Enable recursive unpacking").
- Achter elk bestand met een extensie die SABnzbd niet kent komt een extensie die bij de inhoud past ("Deobfuscate
  final filenames"): .txt als het als tekst te lezen is, .exe voor een Windows-programma (ook een .pyd), .zip voor
  een zip. Herkent hij de inhoud niet, dan blijft de naam zoals hij was. Bestaat de nieuwe naam al, dan komt er een
  nummer tussen: LICENSE.1.txt.
- 'encoding' is hoe hij kijkt of iets tekst is. 5.2.0 leest het als UTF-8. De versies 3.5 tot en met 5.1 lazen het
  in de codepagina van de pc: onder Windows (cp1252) gaat dan ook een deel van de kleine .pyc-bestanden voor tekst
  door.
"""
from __future__ import annotations

import codecs
import zipfile
from pathlib import Path

# De extensies uit de eigen lijst van SABnzbd (POPULAR_EXT en verder) die in een pakket kunnen voorkomen: die laat hij
# met rust. Nagevraagd bij de code van 5.2.0; niet in zijn lijst staan onder meer pyc, pyd, pyi, md, typed, cat,
# _pth, rst, toml en yml.
KNOWN = frozenset("py txt dll h json js ico html exe bat zip pem css cfg dat bin db ini log png svg xml sh".split())


def _unique(path: Path) -> Path:
    """get_unique_filename van SABnzbd: bestaat de naam al, dan naam.1.ext, naam.2.ext, ..."""
    num, new = 1, path
    while new.exists():
        new = path.with_name(f"{path.stem}.{num}{path.suffix}")
        num += 1
    return new


def _guess(path: Path, encoding: str) -> str:
    """De extensie die SABnzbd erachter zet, of "" als hij de inhoud niet herkent."""
    try:
        with open(path, "r", encoding=encoding) as f:
            f.read(200)
        return ".txt"
    except UnicodeDecodeError:
        pass
    head = path.read_bytes()[:8192]
    if head[:2] == b"MZ":
        return ".exe"
    if head[:4] == b"PK\x03\x04":
        return ".zip"
    try:  # geen tekst in de codepagina van de pc, maar wel UTF-8: dan ziet hij er op een andere manier tekst in
        codecs.getincrementaldecoder("utf-8")().decode(head)
        return ".txt"
    except UnicodeDecodeError:
        return ""


def damage(root: Path, encoding: str = "utf-8") -> dict[str, str]:
    """Verandert de map 'root' zoals SABnzbd dat doet. Geeft terug welke bestanden hernoemd zijn: oude naam -> nieuwe
    naam, vanaf root met / ertussen."""
    for _ in range(3):  # zo diep kijkt SABnzbd in archieven
        archives = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".zip")
        if not archives:
            break
        for archive in archives:
            with zipfile.ZipFile(archive) as z:
                z.extractall(archive.parent)
            archive.unlink()
    renamed = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        if path.suffix.lower().lstrip(".") in KNOWN:
            continue
        ext = _guess(path, encoding)
        if ext:
            new = _unique(path.with_name(path.name + ext))
            path.rename(new)
            renamed[path.relative_to(root).as_posix()] = new.relative_to(root).as_posix()
    return renamed
