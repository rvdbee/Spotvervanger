"""NZB opslaan in een map (sinds 9.5): voor elk downloadprogramma dat een map in de gaten houdt, zoals NewsLeecher,
Newsbin Pro, GrabIt of Download Station op een Synology-NAS (en ook SABnzbd of NZBGet zelf).

De NZB komt als <titel>.nzb in de gekozen map, eventueel in een submap voor films of series. Veilig:
- de bestandsnaam komt uit de titel van een spot (die schrijft iemand anders), dus zonder tekens waarmee je een
  andere map kunt aanwijzen, en altijd met .nzb erachter;
- een bestand dat er al staat wordt nooit overschreven (dan komt er " (2)" achter de naam);
- eerst helemaal schrijven onder een tijdelijke naam en dan pas hernoemen: het andere programma ziet nooit een
  half bestand.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from . import runtime
from .downloader import DownloadError, safe_name
from .i18n import N_

NAME_LIMIT = 150     # tekens van de titel in de bestandsnaam (Windows: het hele pad hooguit 260)
SUBDIR_LIMIT = 80
_lock = threading.Lock()  # één tegelijk een vrije naam kiezen en hernoemen


class FolderError(DownloadError):
    pass


def clean_subdir(name) -> str:
    """Een submap is één naam in de gekozen map (geen pad); leeg = geen submap."""
    text = str(name or "").strip()
    return safe_name(text, SUBDIR_LIMIT) if text.strip(" ./\\") else ""


def _fill(text: str, **values) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


class NzbFolder:
    label = ""
    has_queue = False

    def __init__(self, path: str):
        self.raw = str(path or "").strip()

    def _base(self) -> Path:
        if not self.raw:
            raise FolderError(N_("Kies eerst een map voor de NZB-bestanden bij Instellingen"))
        base = Path(self.raw)
        if not base.is_absolute():
            example = "/nzb" if not runtime.windows() else "C:\\Downloads\\NZB"
            raise FolderError(_fill(N_("Vul de volledige map in, bijvoorbeeld {example}"), example=example))
        return base

    def prepare(self) -> Path:
        """Bestaat de map en kan de app erin schrijven? Geeft de map, of een melding die zegt wat je moet doen."""
        base = self._base()
        try:
            exists, is_dir = base.exists(), base.is_dir()
        except OSError as e:
            raise FolderError(_fill(N_("De map {path} is niet bereikbaar ({err})"), path=base,
                                    err=e.strerror or type(e).__name__)) from None
        if not exists:
            if runtime.docker():
                raise FolderError(_fill(N_("De map {path} bestaat niet in de container. Koppel in je compose-bestand "
                                           "de map van je downloadprogramma als volume op dit pad en start de "
                                           "container opnieuw (zie docs/docker.md)."), path=base))
            raise FolderError(_fill(N_("De map {path} bestaat niet. Maak hem eerst aan of kies een andere map."),
                                    path=base))
        if not is_dir:
            raise FolderError(_fill(N_("{path} is geen map"), path=base))
        probe = base / f".spotvervanger-schrijftest-{os.getpid()}"
        try:
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as e:
            raise self._no_write(base, e) from None
        return base

    def _no_write(self, where: Path, e: OSError) -> FolderError:
        err = e.strerror or type(e).__name__
        if runtime.docker() and hasattr(os, "getuid"):
            return FolderError(_fill(N_("Spotvervanger kan niet schrijven in {path} ({err}). De container draait als "
                                        "gebruiker {uid}:{gid}; geef die gebruiker schrijfrechten op de map die je "
                                        "als volume koppelt."), path=where, err=err, uid=os.getuid(), gid=os.getgid()))
        return FolderError(_fill(N_("Spotvervanger kan niet schrijven in {path} ({err})"), path=where, err=err))

    def version(self) -> str:
        return str(self.prepare())

    def add_nzb(self, nzb: bytes, name: str, category: str = "", priority: int | None = None) -> str:
        """Schrijft de NZB in de map (category = de submap, of leeg) en geeft de bestandsnaam terug."""
        base = self._base()
        sub = clean_subdir(category)
        folder = base / sub if sub else base
        stem = safe_name(name, NAME_LIMIT)
        tmp = folder / f".{stem[:60]}.{os.getpid()}.{threading.get_ident()}.nzb.tmp"
        try:
            if not base.is_dir():
                raise FolderError(_fill(N_("De map {path} bestaat niet. Maak hem eerst aan of kies een andere map."),
                                        path=base))
            if sub:
                folder.mkdir(exist_ok=True)
            tmp.write_bytes(nzb)
            with _lock:
                final, n = folder / f"{stem}.nzb", 1
                while final.exists():
                    n += 1
                    if n > 999:
                        raise FolderError(_fill(N_("Er staan al te veel bestanden met de naam {name} in de map"),
                                                name=stem + ".nzb"))
                    final = folder / f"{stem} ({n}).nzb"
                os.replace(tmp, final)
        except OSError as e:
            raise self._no_write(folder, e) from None
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return final.name
