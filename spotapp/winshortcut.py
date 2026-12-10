"""Snelkoppeling op het bureaublad (alleen Windows), op verzoek via Instellingen > Windows-integratie.

Nooit automatisch: alleen als je zelf op de knop drukt, en alleen vanaf de pc zelf. De snelkoppeling heet altijd
Spotvervanger.lnk, staat op jouw bureaublad (ook als dat in OneDrive staat: Windows zegt waar) en start
start.bat in de hoofdmap, met het venster geminimaliseerd: uit beeld, maar foutmeldingen en afsluiten blijven
gewoon in dat venster. Het pictogram (spotvervanger.ico) komt naast start.bat te staan. Bijwerken laat de
hoofdmap staan, dus de snelkoppeling blijft werken. Een snelkoppeling met dezelfde naam die ergens anders heen
wijst, blijft van jou: die wordt niet overschreven of verwijderd.

Vanaf 9.3b7 kan dezelfde snelkoppeling ook in de map Opstarten van Windows (starten bij aanmelden, ook op
verzoek): die start start.bat met --no-browser, zodat er bij het aanmelden geen browservenster opengaat.

Geen pywin32 en geen PowerShell: de Shell-objecten van Windows zelf, via ctypes (IShellLinkW en IPersistFile).
"""
from __future__ import annotations

import ctypes
import os
import uuid
from pathlib import Path

from . import runtime
from .i18n import N_

NAME = "Spotvervanger.lnk"
ICON = "spotvervanger.ico"
TARGET = "start.bat"
ICON_SOURCE = Path(__file__).resolve().parent / "static" / ICON
SW_SHOWMINNOACTIVE = 7  # venster geminimaliseerd starten

CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
IID_ISHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
IID_IPERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
FOLDERID_STARTUP = "{B97D20BB-F46A-4C97-BA10-5E3608430854}"  # Opstarten (shell:startup)


class ShortcutError(Exception):
    """Melding in het Nederlands; de API vertaalt hem (tr_msg)."""


def supported() -> bool:
    return runtime.windows()


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    u = uuid.UUID(text)
    g = _GUID(u.fields[0], u.fields[1], u.fields[2])
    g.Data4[:] = list(u.bytes[8:])
    return g


def _call(obj: ctypes.c_void_p, index: int, *args):
    """Methode nummer 'index' van een COM-object (de volgorde staat vast in de Windows-headers).
    Een fout (HRESULT < 0) wordt een OSError."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *[type(a) for a in args])
    return proto(vtable[index])(obj, *args)


def _release(obj: ctypes.c_void_p):
    if obj:
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(obj)


# Volgorde van de methodes (na QueryInterface, AddRef, Release)
_GET_PATH, _SET_DESCRIPTION, _SET_WORKING_DIR, _SET_ARGUMENTS, _SET_SHOW_CMD, _SET_ICON, _SET_PATH = 3, 7, 9, 11, 15, 17, 20
_QUERY_INTERFACE, _LOAD, _SAVE = 0, 5, 6


class _Com:
    """COM aan voor deze thread zolang het nodig is (de API draait in wisselende threads)."""

    def __enter__(self):
        self.ole32 = ctypes.WinDLL("ole32")
        self.ole32.CoInitializeEx.restype = ctypes.c_long
        hr = self.ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        self.owned = hr in (0, 1)  # S_OK of S_FALSE: dan ook weer afmelden; anders stond COM al aan
        return self

    def __exit__(self, *exc):
        if self.owned:
            self.ole32.CoUninitialize()

    def link(self):
        """Nieuw ShellLink-object: (IShellLinkW, IPersistFile)."""
        create = self.ole32.CoCreateInstance
        create.restype = ctypes.HRESULT
        create.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_GUID),
                           ctypes.POINTER(ctypes.c_void_p)]
        shell, persist = ctypes.c_void_p(), ctypes.c_void_p()
        create(_guid(CLSID_SHELL_LINK), None, 1, _guid(IID_ISHELL_LINK_W), ctypes.byref(shell))  # CLSCTX_INPROC_SERVER
        try:
            _call(shell, _QUERY_INTERFACE, ctypes.pointer(_guid(IID_IPERSIST_FILE)), ctypes.pointer(persist))
        except OSError:
            _release(shell)
            raise
        return shell, persist


def desktop() -> Path:
    """Het bureaublad van deze gebruiker (Known Folder: ook als het naar OneDrive is verplaatst)."""
    return _known_folder(FOLDERID_DESKTOP)


def startup() -> Path:
    """De map Opstarten van deze gebruiker: wat daar staat, start Windows bij het aanmelden."""
    return _known_folder(FOLDERID_STARTUP)


def _known_folder(folder_id: str) -> Path:
    shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    fn = shell32.SHGetKnownFolderPath
    fn.restype = ctypes.HRESULT
    fn.argtypes = [ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    out = ctypes.c_void_p()
    fn(_guid(folder_id), 0, None, ctypes.byref(out))
    try:
        return Path(ctypes.wstring_at(out.value))
    finally:
        ole32.CoTaskMemFree(out)


def _same(a: Path | str, b: Path | str) -> bool:
    """Zelfde bestand? realpath maakt van korte namen (PROGRA~1) en links de echte, volledige naam."""
    return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))


def _target_of(lnk: Path) -> str:
    """Waar een bestaande snelkoppeling naar wijst ("" als hij niet te lezen is)."""
    with _Com() as com:
        shell, persist = com.link()
        try:
            _call(persist, _LOAD, ctypes.c_wchar_p(str(lnk)), ctypes.c_uint32(0))  # STGM_READ
            buf = ctypes.create_unicode_buffer(32768)
            _call(shell, _GET_PATH, ctypes.cast(buf, ctypes.c_wchar_p), ctypes.c_int(len(buf)), ctypes.c_void_p(),
                  ctypes.c_uint32(4))  # SLGP_RAWPATH
            return buf.value
        except OSError:
            return ""
        finally:
            _release(persist)
            _release(shell)


def state(root: Path, folder: Path | None = None) -> str:
    """'ours' (onze snelkoppeling staat er), 'none' of 'foreign' (zelfde naam, wijst ergens anders heen)."""
    lnk = (folder or desktop()) / NAME
    if not lnk.exists():
        return "none"
    return "ours" if _same(os.path.expandvars(_target_of(lnk)), root / TARGET) else "foreign"


def _place_icon(root: Path) -> Path:
    """spotvervanger.ico naast start.bat (uit deze versie), als hij er nog niet (zo) staat."""
    dest = root / ICON
    data = ICON_SOURCE.read_bytes()
    try:
        if dest.read_bytes() == data:
            return dest
    except OSError:
        pass
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return dest


def create(root: Path, folder: Path | None = None, args: str = "") -> Path:
    """Maakt de snelkoppeling (of zet hem opnieuw goed). Geeft het pad van de snelkoppeling. 'args': vaste opties
    voor start.bat (alleen uit deze code, nooit van buiten)."""
    target = root / TARGET
    if not target.is_file():
        raise ShortcutError(N_("start.bat niet gevonden in de map van Spotvervanger"))
    folder = folder or desktop()
    if state(root, folder) == "foreign":
        raise ShortcutError(N_("Er staat al een andere snelkoppeling met de naam Spotvervanger op het bureaublad. "
                               "Hernoem of verwijder die eerst."))
    icon = _place_icon(root)
    lnk = folder / NAME
    with _Com() as com:
        shell, persist = com.link()
        try:
            _call(shell, _SET_PATH, ctypes.c_wchar_p(str(target)))
            _call(shell, _SET_WORKING_DIR, ctypes.c_wchar_p(str(root)))
            if args:
                _call(shell, _SET_ARGUMENTS, ctypes.c_wchar_p(args))
            _call(shell, _SET_DESCRIPTION, ctypes.c_wchar_p("Spotvervanger"))
            _call(shell, _SET_ICON, ctypes.c_wchar_p(str(icon)), ctypes.c_int(0))
            _call(shell, _SET_SHOW_CMD, ctypes.c_int(SW_SHOWMINNOACTIVE))
            _call(persist, _SAVE, ctypes.c_wchar_p(str(lnk)), ctypes.c_int(1))
        finally:
            _release(persist)
            _release(shell)
    return lnk


def remove(root: Path, folder: Path | None = None) -> bool:
    """Verwijdert alleen onze eigen snelkoppeling. False als er geen was."""
    folder = folder or desktop()
    st = state(root, folder)
    if st == "foreign":
        raise ShortcutError(N_("De snelkoppeling Spotvervanger op het bureaublad is niet door deze app gemaakt; "
                               "die blijft staan."))
    if st == "none":
        return False
    (folder / NAME).unlink()
    return True
