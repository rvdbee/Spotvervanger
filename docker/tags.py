"""Welke tags een gepubliceerde versie krijgt op ghcr.io/rvdbee/spotvervanger (workflow docker-publish.yml).

    python docker/tags.py <versie> [<tag>=<versie die daar nu staat> ...]

- Elke versie krijgt zijn eigen tag (9.4b1, 9.4).
- Bèta's (a, b, rc) krijgen ook 'beta'.
- Een stabiele versie krijgt ook 'latest', 'beta' (wie bèta's volgt, krijgt ook de stabiele versie), het
  hoofdnummer ('9') en bij drie delen ook 'x.y' (9.4.1 -> '9.4').
- Een meeschuivende tag gaat nooit terug naar een oudere versie: publiceer je later nog een oudere release, dan
  blijven 'latest' en 'beta' bij de nieuwste staan.

Gebruikt parse_version uit spotapp/update.py, dus dezelfde volgorde als de updater in de app (a < b < rc < stabiel).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spotapp.update import is_beta, parse_version  # noqa: E402


def tags(version: str, current: dict[str, str | None]) -> list[str]:
    v = parse_version(version)
    if v is None:
        raise ValueError(f"Geen geldige versie: {version!r}")
    moving = ["beta"]
    if not is_beta(version):
        nums = [str(n) for n in v[0]]
        moving = ["latest", "beta", nums[0]] + ([".".join(nums[:2])] if len(nums) > 2 else [])
    out = [version]
    for tag in moving:
        if tag == version:
            continue
        old = parse_version(current.get(tag) or "")
        if old is None or old <= v:
            out.append(tag)
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    current = dict(a.split("=", 1) for a in argv[1:])
    print(" ".join(tags(argv[0], current)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
