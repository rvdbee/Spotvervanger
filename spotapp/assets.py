"""Script en opmaak van de webinterface: zorgen dat de browser na een update de nieuwe bestanden gebruikt.

De pagina verwijst naar /static/app.js en /static/style.css. Een browser bewaart die bestanden, en zolang het
adres gelijk blijft, kan hij na een update nog een tijd de oude gebruiken bij de nieuwe pagina. Daarom krijgt
elk adres een kenmerk van de inhoud erachter (?v=...): verandert het bestand, dan verandert het adres en haalt
de browser het opnieuw op. Tot 9.6b1 stond daar een nummer dat met de hand werd opgehoogd, en dat werd een
paar keer vergeten.

`build()` is één kenmerk voor de hele interface (pagina, script en opmaak). De pagina kent het kenmerk waarmee
hij geladen is; de status geeft het huidige. Verschillen ze, dan laadt de pagina zichzelf opnieuw."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

# Een verwijzing naar een script of stylesheet uit static, met of zonder oud kenmerk erachter
REF = re.compile(r'(/static/([\w.-]+\.(?:js|css)))(?:\?v=[\w.-]*)?(?=")')
BUILD_FILES = ("index.html", "app.js", "style.css")


class Assets:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._seen: dict[str, tuple[tuple[int, int], str]] = {}

    def token(self, name: str) -> str:
        """Kenmerk van de inhoud van een bestand in static ("" als het er niet is). De inhoud wordt alleen
        opnieuw gelezen als het bestand veranderd is; tijdens gewoon gebruik gebeurt dat nooit."""
        try:
            st = (self.root / name).stat()
            key = (st.st_mtime_ns, st.st_size)
            hit = self._seen.get(name)
            if hit is None or hit[0] != key:
                hit = (key, hashlib.sha256((self.root / name).read_bytes()).hexdigest()[:12])
                self._seen[name] = hit
            return hit[1]
        except OSError:
            return ""

    def build(self) -> str:
        return hashlib.sha256("/".join(self.token(n) for n in BUILD_FILES).encode()).hexdigest()[:12]

    def stamp(self, html: str) -> str:
        """Zet achter elke verwijzing naar een script of stylesheet het kenmerk van dat bestand."""
        def ref(m: re.Match) -> str:
            token = self.token(m.group(2))
            return f"{m.group(1)}?v={token}" if token else m.group(1)
        return REF.sub(ref, html)
