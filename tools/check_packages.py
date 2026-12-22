"""Zitten in een map met pakketten precies de versies uit requirements.lock? Niets meer en niets minder.

    python tools/check_packages.py requirements.lock <map met pakketten> [--ignore pip]

Voor de workflow: de Windows-zip en de pakketten voor Linux en macOS. Een regel in requirements.lock kan een
voorwaarde hebben (bijvoorbeeld alleen voor Intel-Macs); die geldt voor de computer waar dit op draait, dus dit moet
draaien op hetzelfde soort computer en met dezelfde Python-versie als waar het pakket voor is. Heeft pip of
'packaging' nodig om de voorwaarden te lezen (staat bij elke Python met pip).
"""
import re
import sys
from importlib.metadata import distributions

try:
    from packaging.markers import Marker
except ImportError:  # geen los pakket 'packaging': dat van pip zelf
    from pip._vendor.packaging.markers import Marker

LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$", re.M)


def canon(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked(text: str) -> dict:
    """naam -> versie, voor de regels die op deze computer gelden."""
    out = {}
    for m in LINE.finditer(text):
        name, version, marker = canon(m[1]), m[2], (m[3] or "").strip()
        if marker and not Marker(marker).evaluate():
            continue
        if name in out:
            sys.exit(f"::error::{name} geldt hier twee keer in requirements.lock ({out[name]} en {version})")
        out[name] = version
    return out


def main(argv: list) -> int:
    ignore = set()
    while "--ignore" in argv:
        i = argv.index("--ignore")
        ignore.add(canon(argv[i + 1]))
        del argv[i:i + 2]
    lock_path, folder = argv
    with open(lock_path, encoding="utf-8") as f:
        lock = locked(f.read())
    have = {canon(d.metadata["Name"]): d.version for d in distributions(path=[folder])}
    have = {k: v for k, v in have.items() if k not in ignore}
    if have != lock:
        print(f"::error::Pakketten wijken af van requirements.lock: {sorted(set(have.items()) ^ set(lock.items()))}")
        return 1
    print(f"{len(have)} pakketten, precies volgens requirements.lock")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
