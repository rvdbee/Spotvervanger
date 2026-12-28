"""De lijst van bestanden van het Windows-pakket schrijven, en nagaan dat het pakket tegen een downloadprogramma kan
(sinds 10.0).

    python tools/package_files.py dist/Spotvervanger-<versie>

Voor de workflow (.github/workflows/release.yml, job 'zip'), vlak voordat de zip wordt gemaakt.

Waarom: wie het pakket uit een spot haalt, laat het meestal door SABnzbd binnenhalen, en SABnzbd verandert een
download na afloop (wat precies: spotapp/filenames.py). De app zet veranderde bestandsnamen bij het starten zelf
terug. Daarvoor moet hij weten welke namen er horen te zijn: dat is de lijst die hier geschreven wordt,
app/<versie>/files.json.

Daarnaast drie controles op wat de app niet zelf kan terugdraaien. Faalt er een, dan faalt de bouw:

1. Er zit geen bestand in dat SABnzbd zelf uitpakt of samenvoegt (.zip, .7z, .rar, .tar, .001 en dergelijke): dat
   pakt hij uit in dezelfde map, en het bestand zelf gooit hij weg.
2. Het grootste bestand is hooguit twee keer zo groot als het op één na grootste. Is het meer dan drie keer zo groot
   en vindt SABnzbd de naam nietszeggend, dan geeft hij het de naam van de download.
3. Wat in python3xx._pth staat (het zoekpad van de meegeleverde Python) bestaat ook echt.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # spotapp uit de broncode
from spotapp import filenames  # noqa: E402

# De namen waar SABnzbd een archief of een deel van een gesplitst bestand in ziet (sabnzbd/filesystem.py, 5.2.0)
UNPACKED = re.compile(r"\.(zip|7z|rar|tar|part\d*\.rar|[r-v]\d\d|\d{3,4})$|\.7z\.\d+$|\.\d+\.ts$", re.I)
BIGGEST = 2.0


def problems(root: Path, version: str) -> list[str]:
    """Wat er aan het pakket niet deugt (zie hierboven); leeg als alles goed is."""
    out = []
    files = sorted(p for p in root.rglob("*") if p.is_file())
    for p in files:
        if UNPACKED.search(p.name):
            out.append(f"{p.relative_to(root).as_posix()}: SABnzbd pakt dit bestand zelf uit en gooit het weg")
    sizes = sorted((p.stat().st_size for p in files), reverse=True)
    if len(sizes) > 1 and sizes[0] > BIGGEST * max(sizes[1], 1):
        out.append(f"het grootste bestand ({sizes[0]} bytes) is meer dan {BIGGEST:g} keer zo groot als het volgende "
                   f"({sizes[1]} bytes): SABnzbd kan het dan de naam van de download geven")
    python = root / "app" / version / "python"
    paths = sorted(python.glob("python3*._pth"))
    if len(paths) != 1:
        out.append(f"app/{version}/python: verwacht precies een python3xx._pth, gevonden: {len(paths)}")
    for path in paths:
        for line in path.read_text(encoding="ascii").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("import "):
                if not (python / line.replace("\\", "/")).exists():
                    out.append(f"{path.name} noemt {line}, maar dat staat niet in app/{version}/python")
    return out


def main(argv: list) -> int:
    root = Path(argv[1]).resolve()
    version = (root / "app" / "current.txt").read_text(encoding="ascii").strip()
    found = problems(root, version)
    for text in found:
        print(f"::error::{text}")
    if found:
        return 1
    names = filenames.write_list(str(root / "app" / version))
    print(f"app/{version}/{filenames.LIST}: {len(names)} bestanden")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
