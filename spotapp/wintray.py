"""Pictogram in het systeemvak (alleen Windows, vanaf 9.3b7). Standaard uit: Instellingen > Windows-integratie.

Zo werkt het
- Staat het aan, dan start start.bat (of de snelkoppeling) zoals altijd een zwart venster. Dat venster start
  Spotvervanger opnieuw, maar dan zonder venster (pythonw.exe), en wacht tot de app draait en het pictogram er
  staat. Gaat er bij het starten iets mis, dan blijft het venster open met de foutmelding. Gaat alles goed, dan
  sluit het venster zichzelf.
- Het pictogram heeft een menu met Openen en Afsluiten; dubbelklikken opent ook. Afsluiten stopt de app netjes.
- Bijwerken, terugzetten en een database importeren herstarten de app (code 75). Zonder venster doet de app dat
  zelf: hij start de juiste versie opnieuw (app\\current.txt), en het pictogram komt vanzelf terug. Is die versie
  ouder dan 9.3b7 (terugzetten), of staat het pictogram inmiddels uit, dan start hij start.bat in een nieuw
  venster, zoals vroeger.
- Lukt het pictogram niet (de taakbalk is er niet), dan draait de app gewoon in het zwarte venster.
- Wat de app zonder venster schrijft, staat in data\\logs\\spotvervanger.log. Een fout na het starten verschijnt
  in een melding op het scherm.

Afspraak tussen versies (ook voor latere versies): het proces zonder venster krijgt SPOTAPP_TRAY_CHILD=1 en een
absolute SPOTAPP_DATA mee, en dezelfde opties als start.bat. Alles via ctypes, zonder extra pakket.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import runtime
from .i18n import tr

log = logging.getLogger("spotapp")

SETTINGS_FILE = "windows.json"   # in de datamap; alleen voor deze pc (gaat niet mee bij overzetten)
DEFAULTS = {"tray": False}
SINCE = "9.3b7"                  # vanaf deze versie kan de app zonder venster draaien
CHILD_ENV = "SPOTAPP_TRAY_CHILD"
READY_ENV = "SPOTAPP_TRAY_READY"  # alleen als er een zwart venster op ons wacht
LOG_NAME = "spotvervanger.log"
LOG_MAX = 2 << 20                # groter dan dit: bij het starten wordt hij spotvervanger.log.1
TRAY_UNAVAILABLE = 3             # exitcode: geen pictogram mogelijk (geen taakbalk)
HANDED_OFF = 76                  # exitcode van het zwarte venster: draait nu in het systeemvak (start.bat: geen pause)
TASKBAR_WAIT = 60                # zo lang wachten op de taakbalk (bij aanmelden in Windows is die er soms nog niet)
AUTOSTART_ARGS = "--no-browser"  # starten bij aanmelden: geen browservenster openen

CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

_state: dict = {"icon": None}


def supported() -> bool:
    return runtime.windows()


def is_child() -> bool:
    """Draait deze app zonder venster, met het pictogram (gestart door het zwarte venster of na een herstart)?"""
    return supported() and os.environ.get(CHILD_ENV) == "1"


# ---------- instelling (data\windows.json) ----------
def load(data: Path) -> dict:
    try:
        raw = json.loads((Path(data) / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        out.update({k: bool(raw[k]) for k in DEFAULTS if k in raw})
    return out


def save(data: Path, **values) -> dict:
    cur = load(data)
    cur.update({k: bool(v) for k, v in values.items() if k in DEFAULTS})
    path = Path(data) / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cur), encoding="utf-8")
    os.replace(tmp, path)
    return cur


def wanted(data: Path) -> bool:
    return supported() and load(data)["tray"]


def version_ok(version: str) -> bool:
    from .update import parse_version
    v, since = parse_version(version), parse_version(SINCE)
    return bool(v and since and v >= since)


# ---------- het zwarte venster: overgeven aan het proces zonder venster ----------
def log_file(data: Path) -> Path:
    return Path(data) / "logs" / LOG_NAME


def _pythonw() -> Path | None:
    p = Path(sys.executable).with_name("pythonw.exe")
    return p if p.is_file() else None


def _spawn(cmd, *, cwd, env, flags: int) -> subprocess.Popen:
    """Los starten, ook buiten een eventueel Windows-job van het venster (anders sluit het mee)."""
    kw = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              close_fds=True)
    try:
        return subprocess.Popen(cmd, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **kw)
    except OSError:  # de job staat losmaken niet toe
        return subprocess.Popen(cmd, creationflags=flags, **kw)


def hand_off(data: Path, argv: list[str]) -> int | None:
    """In het zwarte venster: start de app zonder venster en wacht tot hij draait.
    HANDED_OFF = draait (start.bat vanaf 9.3b9 slaat dan de pause over), 1 = mislukt (foutmelding staat in het
    venster), None = geen pictogram mogelijk: gewoon in dit venster verder."""
    pyw = _pythonw()
    if pyw is None:
        print(tr("pythonw.exe niet gevonden; Spotvervanger draait gewoon in dit venster."))
        return None
    data = Path(data).resolve()
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    ready = logs / "tray-ready"
    try:
        ready.unlink()
    except OSError:
        pass
    logf = log_file(data)
    start = logf.stat().st_size if logf.exists() else 0
    env = dict(os.environ, **{CHILD_ENV: "1", READY_ENV: str(ready), "SPOTAPP_DATA": str(data)})
    print(tr("Spotvervanger start in het systeemvak (rechtsonder bij de klok)..."))
    try:
        child = _spawn([str(pyw), "-m", "spotapp", *argv], cwd=os.getcwd(), env=env,
                       flags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
    except OSError as e:
        print(tr("Starten zonder venster lukte niet ({err}); Spotvervanger draait gewoon in dit venster.", err=str(e)))
        return None
    pos = start
    try:
        while True:
            pos = _echo(logf, pos)
            code = child.poll()
            if _ready_from(ready, child.pid):
                _echo(logf, pos)
                return _console_done()
            if code is not None:
                _echo(logf, pos)
                if code == 0:  # draaide al (poort bezet): de browser is geopend
                    return _console_done(running=False)
                if code == TRAY_UNAVAILABLE:
                    print(tr("Het pictogram in het systeemvak lukte niet; Spotvervanger draait nu gewoon in dit "
                             "venster."))
                    return None
                print(tr("Spotvervanger kon niet starten (code {code}). Zie de meldingen hierboven of {log}.",
                         code=code, log=str(logf)))
                return 1
            time.sleep(0.25)
    except KeyboardInterrupt:
        child.terminate()
        return 1


def _console_done(running: bool = True) -> int:
    """Overgegeven. Is dit venster speciaal voor start.bat geopend (dubbelklikken, snelkoppeling, Opstarten), dan
    sluit het nu. In een eigen opdrachtprompt blijft die staan: start.bat (vanaf 9.3b9) gaat dan zonder pause terug
    naar de prompt; een oudere start.bat vraagt nog om een toets."""
    batch = close_console_later(terminate=False)
    # Alleen dat cmd.exe en wij in dit venster: dan gaat het dicht (niet als het bijvoorbeeld PowerShell is)
    alone = batch and set(console_pids()) <= {os.getpid(), os.getppid()}
    if running:
        print(tr("Spotvervanger draait nu in het systeemvak. Dit venster sluit vanzelf.") if alone
              else tr("Spotvervanger draait nu in het systeemvak; je kunt dit venster gewoon sluiten."))
    if batch:
        close_console_later()  # de pause van een oudere start.bat valt zo ook weg
    return HANDED_OFF


def _ready_from(ready: Path, pid: int) -> bool:
    try:
        return ready.read_text(encoding="utf-8").strip() == str(pid)
    except OSError:
        return False


def _echo(logf: Path, pos: int) -> int:
    """Nieuwe regels uit het logboek van het proces zonder venster hier laten zien (bijvoorbeeld bij een
    database-ombouw die even duurt, of een foutmelding)."""
    try:
        with open(logf, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size < pos:  # opnieuw begonnen
                pos = 0
            f.seek(pos)
            chunk = f.read()
    except OSError:
        return pos
    if chunk:
        text = chunk.decode("utf-8", "replace")
        if "\n" in text:
            text = text[:text.rfind("\n") + 1]
            sys.stdout.write(text)
            sys.stdout.flush()
            return pos + len(text.encode("utf-8", "replace"))
    return pos


def batch_window(cmdline: str) -> bool:
    """Is dit cmd.exe speciaal voor een batchbestand gestart (cmd /c ...start.bat: dubbelklikken, een
    snelkoppeling, de map Opstarten, PowerShell)? Niet bij een eigen opdrachtprompt (cmd zonder /c, of /k)."""
    m = re.search(r'(?i)(?:^|\s)/([ck])(?=[\s"]|$)', cmdline or "")
    return bool(m) and m.group(1).lower() == "c" and ".bat" in cmdline.lower()


def console_pids() -> list[int]:
    """De processen in dit venster (leeg als dat niet na te gaan is)."""
    if not supported():
        return []
    try:
        from ctypes import wintypes as w
        k32 = ctypes.WinDLL("kernel32")
        k32.GetConsoleProcessList.restype = w.DWORD
        k32.GetConsoleProcessList.argtypes = [ctypes.POINTER(w.DWORD), w.DWORD]
        pids = (w.DWORD * 64)()
        n = k32.GetConsoleProcessList(pids, 64)
        return list(pids[:n]) if 0 < n <= 64 else []
    except Exception:  # noqa: BLE001
        return []


def close_console_later(terminate: bool = True) -> bool:
    """start.bat eindigt met 'pause' (ook in oudere versies: start.bat wordt bij bijwerken nooit vervangen). Is het
    venster speciaal voor start.bat geopend (zie batch_window), dan stoppen we die cmd.exe hier; het venster sluit
    dan zodra wij stoppen, zonder 'Druk op een toets'. In een eigen opdrachtprompt blijft alles staan.
    terminate=False: alleen nagaan of dat zo is.
    (Een Enter vooraf in de invoer zetten werkt niet: pause gooit die eerst weg, gezien in Actions.)"""
    if not supported():
        return False
    try:
        from ctypes import wintypes as w
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll")
        k32.OpenProcess.restype = w.HANDLE
        k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
        k32.CloseHandle.argtypes = [w.HANDLE]
        ntdll.NtQueryInformationProcess.restype = ctypes.c_long
        ntdll.NtQueryInformationProcess.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.ULONG,
                                                    ctypes.POINTER(w.ULONG)]
        parent = os.getppid()
        if parent not in console_pids():  # niet in hetzelfde venster
            return False
        h = k32.OpenProcess(0x1000 | 0x0001, False, parent)  # QUERY_LIMITED_INFORMATION, TERMINATE
        if not h:
            return False
        try:
            name = ctypes.create_unicode_buffer(1024)
            size = w.DWORD(len(name))
            if not k32.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size)):
                return False
            if Path(name.value).name.lower() != "cmd.exe":
                return False

            class UNICODE_STRING(ctypes.Structure):
                _fields_ = [("Length", w.USHORT), ("MaximumLength", w.USHORT), ("Buffer", ctypes.c_void_p)]

            buf = ctypes.create_string_buffer(65536)
            got = w.ULONG()
            if ntdll.NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(got)) != 0:  # opdrachtregel
                return False
            us = UNICODE_STRING.from_buffer(buf)
            if not us.Buffer or not batch_window(ctypes.wstring_at(us.Buffer, us.Length // 2)):
                return False
            return bool(k32.TerminateProcess(h, 0)) if terminate else True
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001 - dan blijft het venster staan (met 'Druk op een toets'); geen probleem
        return False


# ---------- het proces zonder venster ----------
def redirect_output(data: Path) -> Path:
    """Zonder venster heeft Python geen uitvoer: alles naar data\\logs\\spotvervanger.log (de vorige als .1)."""
    logf = log_file(data)
    logf.parent.mkdir(parents=True, exist_ok=True)
    try:
        if logf.stat().st_size > LOG_MAX:
            os.replace(logf, logf.with_name(LOG_NAME + ".1"))
    except OSError:
        pass
    f = open(logf, "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115 - blijft open
    sys.stdout = sys.stderr = f
    print(time.strftime("--- %Y-%m-%d %H:%M:%S ---"))
    return logf


def child_log() -> None:
    """In de aparte processen van de app zonder venster (ophalen, omschrijvingen): hun meldingen ook in het
    logboek. Zonder venster heeft zo'n proces geen uitvoer (pythonw); anders verandert hier niets."""
    if sys.stderr is not None or not is_child():
        return
    data = Path(os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")
    try:
        f = open(log_file(data), "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
    except OSError:
        return
    sys.stdout = sys.stderr = f


def start_tray(app, server, url: str, version: str) -> None:
    """Zodra de server draait: het pictogram plaatsen. Lukt dat niet, dan stopt de app met TRAY_UNAVAILABLE."""
    import webbrowser
    from . import i18n
    lang = i18n.current()

    def quit_app():
        server.should_exit = True

    def run():
        i18n.use(lang)  # een nieuwe thread begint met de standaardtaal
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.2)
        icon = TrayIcon(tip=f"Spotvervanger {version}", lang=lang,
                        on_open=lambda: webbrowser.open(url), on_quit=quit_app)
        _state["icon"] = icon
        if not icon.start(wait=TASKBAR_WAIT):
            log.error(tr("Het pictogram in het systeemvak lukte niet: {err}", err=icon.error or "?"))
            app.state.exit_code = TRAY_UNAVAILABLE
            server.should_exit = True
            return
        ready = os.environ.pop(READY_ENV, "")
        if ready:  # het zwarte venster wacht hierop en sluit dan
            try:
                Path(ready).write_text(str(os.getpid()), encoding="utf-8")
            except OSError:
                pass
        log.info(tr("Spotvervanger draait in het systeemvak"))
    threading.Thread(target=run, name="systeemvak", daemon=True).start()


def stop_tray() -> None:
    icon = _state.get("icon")
    if icon is not None:
        icon.done.set()
        icon.stop()


def child_exit(code: int, error: str = "") -> int:
    """Het proces zonder venster stopt. Bij 75 (bijwerken, terugzetten, importeren) de juiste versie opnieuw
    starten; bij een fout een melding op het scherm, want er is geen venster dat hem laat zien."""
    stop_tray()
    console_waiting = bool(os.environ.get(READY_ENV))  # weg zodra het pictogram er stond (start_tray)
    data = Path(os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")
    if code == 75:
        try:
            relaunch(data)
            return 0
        except Exception as e:  # noqa: BLE001
            error = tr("Opnieuw starten lukte niet: {err}", err=f"{type(e).__name__}: {e}")
            code = 1
    if code == TRAY_UNAVAILABLE:
        if console_waiting:
            return code  # het zwarte venster gaat dan zelf verder
        try:
            relaunch(data, console=True)
            return 0
        except Exception as e:  # noqa: BLE001
            error = f"{type(e).__name__}: {e}"
            code = 1
    if code and not console_waiting:
        message_box(tr("Spotvervanger is gestopt door een fout. {err} Meer staat in {log}.",
                       err=(error + ".") if error else "", log=str(log_file(data))))
    return code


def relaunch(data: Path, console: bool = False) -> subprocess.Popen:
    """Na een herstart de versie uit app\\current.txt starten: zonder venster als die versie dat kan en het
    pictogram aanstaat, anders start.bat in een nieuw venster (zoals vroeger)."""
    from . import update
    lay = update.layout()
    argv = sys.argv[1:]
    env = {k: v for k, v in os.environ.items() if k not in (CHILD_ENV, READY_ENV)}
    if lay is not None:
        version = lay.read("current.txt") or lay.version
        root, pyw = lay.root, lay.python(version).with_name("pythonw.exe")
    else:  # broncode
        version = update.app_version()
        root, pyw = Path(__file__).resolve().parent.parent, _pythonw()
    if not console and wanted(data) and version_ok(version) and pyw and Path(pyw).is_file():
        env.update({CHILD_ENV: "1", "SPOTAPP_DATA": str(Path(data).resolve())})
        return _spawn([str(pyw), "-m", "spotapp", *argv], cwd=os.getcwd(), env=env,
                      flags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
    bat = root / "start.bat"
    if not bat.is_file():
        raise FileNotFoundError(str(bat))
    return _spawn(console_command(bat, argv), cwd=str(root), env=env, flags=CREATE_NEW_CONSOLE)


def console_command(bat: Path, argv: list[str]) -> str:
    """cmd /s /c ""pad\\start.bat" opties": met /s haalt cmd precies de buitenste aanhalingstekens weg, ook als
    het pad spaties heeft."""
    return f'cmd.exe /d /s /c ""{bat}" {subprocess.list2cmdline(argv)}"'


def message_box(text: str) -> None:
    if not supported():
        return
    try:
        ctypes.WinDLL("user32").MessageBoxW(None, str(text), "Spotvervanger", 0x10 | 0x10000)  # fout, voorgrond
    except Exception:  # noqa: BLE001
        pass


# ---------- het pictogram zelf (Win32 via ctypes) ----------
WM_NULL, WM_DESTROY, WM_CLOSE = 0x0000, 0x0002, 0x0010
WM_QUERYENDSESSION, WM_ENDSESSION, WM_CONTEXTMENU = 0x0011, 0x0016, 0x007B
WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_APP = 0x0203, 0x0205, 0x8000
WM_TRAY = WM_APP + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x0002, 0x0080, 0x0100
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
SM_CXSMICON, SM_CYSMICON = 49, 50
IDI_APPLICATION = 32512
CMD_OPEN, CMD_QUIT = 1, 2


def _win32():
    """user32/shell32/kernel32 met vaste typen (64-bits: handles zijn pointers)."""
    from ctypes import wintypes as w
    lresult = ctypes.c_ssize_t
    wndproc = ctypes.WINFUNCTYPE(lresult, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", wndproc), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                    ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                    ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                    ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                    ("guidItem", GUID), ("hBalloonIcon", w.HICON)]

    u = ctypes.WinDLL("user32", use_last_error=True)
    s = ctypes.WinDLL("shell32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    sig = {
        (u, "RegisterClassExW"): (w.ATOM, [ctypes.POINTER(WNDCLASSEXW)]),
        (u, "UnregisterClassW"): (w.BOOL, [w.LPCWSTR, w.HINSTANCE]),
        (u, "CreateWindowExW"): (w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]),
        (u, "DestroyWindow"): (w.BOOL, [w.HWND]),
        (u, "DefWindowProcW"): (lresult, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
        (u, "GetMessageW"): (w.BOOL, [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]),
        (u, "TranslateMessage"): (w.BOOL, [ctypes.POINTER(w.MSG)]),
        (u, "DispatchMessageW"): (lresult, [ctypes.POINTER(w.MSG)]),
        (u, "PostMessageW"): (w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
        (u, "PostQuitMessage"): (None, [ctypes.c_int]),
        (u, "RegisterWindowMessageW"): (w.UINT, [w.LPCWSTR]),
        (u, "CreatePopupMenu"): (w.HMENU, []),
        (u, "AppendMenuW"): (w.BOOL, [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]),
        (u, "SetMenuDefaultItem"): (w.BOOL, [w.HMENU, w.UINT, w.UINT]),
        (u, "TrackPopupMenu"): (w.BOOL, [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND,
                                         w.LPVOID]),
        (u, "DestroyMenu"): (w.BOOL, [w.HMENU]),
        (u, "GetCursorPos"): (w.BOOL, [ctypes.POINTER(w.POINT)]),
        (u, "SetForegroundWindow"): (w.BOOL, [w.HWND]),
        (u, "LoadImageW"): (w.HANDLE, [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]),
        (u, "LoadIconW"): (w.HICON, [w.HINSTANCE, w.LPVOID]),
        (u, "DestroyIcon"): (w.BOOL, [w.HICON]),
        (u, "GetSystemMetrics"): (ctypes.c_int, [ctypes.c_int]),
        (s, "Shell_NotifyIconW"): (w.BOOL, [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]),
        (k, "GetModuleHandleW"): (w.HMODULE, [w.LPCWSTR]),
    }
    for (dll, name), (res, args) in sig.items():
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = res, args
    return {"user32": u, "shell32": s, "kernel32": k, "WNDPROC": wndproc, "WNDCLASSEXW": WNDCLASSEXW,
            "NOTIFYICONDATAW": NOTIFYICONDATAW, "MSG": w.MSG, "POINT": w.POINT}


class TrayIcon:
    """Een verborgen venster met een berichtenlus in een eigen thread, en het pictogram dat daarbij hoort.
    Komt de taakbalk opnieuw (Verkenner herstart), dan zet hij het pictogram terug (bericht TaskbarCreated)."""

    def __init__(self, tip: str, on_open, on_quit, lang: str = "", icon_file: Path | None = None):
        from .winshortcut import ICON_SOURCE
        self.tip, self.on_open, self.on_quit, self.lang = tip[:127], on_open, on_quit, lang
        self.icon_file = icon_file or ICON_SOURCE
        self.hwnd = None
        self.added = False
        self.error = ""
        self.ready = threading.Event()
        self.done = threading.Event()   # de app is gestopt (voor afmelden/afsluiten van Windows)
        self._thread: threading.Thread | None = None
        self._stop = False
        self._hicon = None
        self._own_icon = False
        self._taskbar = 0               # bericht TaskbarCreated (komt pas na het maken van het venster)
        self.w: dict = {}

    def start(self, wait: float = TASKBAR_WAIT) -> bool:
        self._wait = wait
        self._thread = threading.Thread(target=self._run, name="systeemvak-lus", daemon=True)
        self._thread.start()
        self.ready.wait(wait + 15)
        return self.added

    def stop(self, timeout: float = 5) -> None:
        self._stop = True
        if self.hwnd:
            self.w["user32"].PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    # --- in de eigen thread ---
    def _run(self):
        try:
            from . import i18n
            if self.lang:
                i18n.use(self.lang)
            self.w = w = _win32()
            u = w["user32"]
            hinst = w["kernel32"].GetModuleHandleW(None)
            self._proc = w["WNDPROC"](self._wndproc)  # bewaren: anders ruimt Python hem op
            self._cls = f"SpotvervangerTray{os.getpid()}"
            wc = w["WNDCLASSEXW"]()
            wc.cbSize = ctypes.sizeof(wc)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = self._cls
            if not u.RegisterClassExW(ctypes.byref(wc)):
                raise ctypes.WinError(ctypes.get_last_error())
            # Een gewoon (onzichtbaar) venster, geen message-only: alleen die krijgen TaskbarCreated en afmelden
            self.hwnd = u.CreateWindowExW(0, self._cls, "Spotvervanger", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self._taskbar = u.RegisterWindowMessageW("TaskbarCreated")
            self._load_icon()
            end = time.monotonic() + self._wait
            while not self._add():
                if self._stop or time.monotonic() > end:
                    self.error = self.error or tr("de taakbalk van Windows reageert niet")
                    break
                time.sleep(1)
            self.ready.set()
            if not self.added:
                u.DestroyWindow(self.hwnd)
                self.hwnd = None
                return
            msg = w["MSG"]()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"
            log.exception("Systeemvak")
        finally:
            self.ready.set()
            self._delete()
            if self._own_icon and self._hicon:
                self.w["user32"].DestroyIcon(self._hicon)
            if getattr(self, "_cls", None) and self.w:
                self.w["user32"].UnregisterClassW(self._cls, self.w["kernel32"].GetModuleHandleW(None))

    def _load_icon(self):
        u = self.w["user32"]
        h = None
        if Path(self.icon_file).is_file():
            h = u.LoadImageW(None, str(self.icon_file), IMAGE_ICON, u.GetSystemMetrics(SM_CXSMICON),
                             u.GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE)
        self._own_icon = bool(h)
        self._hicon = h or u.LoadIconW(None, IDI_APPLICATION)

    def _data(self):
        nid = self.w["NOTIFYICONDATAW"]()
        nid.cbSize = ctypes.sizeof(nid)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.tip
        return nid

    def _add(self) -> bool:
        nid = self._data()
        self.added = bool(self.w["shell32"].Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        if not self.added:
            self.error = str(ctypes.WinError(ctypes.get_last_error()))
        return self.added

    def _readd(self):
        """Na TaskbarCreated: staat het pictogram er nog (dat bericht komt ook bij andere wijzigingen), dan alleen
        bijwerken; anders opnieuw toevoegen (Verkenner is opnieuw gestart)."""
        nid = self._data()
        if self.w["shell32"].Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
            self.added = True
        else:
            self._add()

    def _delete(self):
        if self.added and self.hwnd:
            nid = self._data()
            self.w["shell32"].Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self.added = False

    def _safe(self, fn):
        try:
            fn()
        except Exception:  # noqa: BLE001 - nooit een fout terug naar Windows
            log.exception("Systeemvak")

    def _menu(self):
        u = self.w["user32"]
        menu = u.CreatePopupMenu()
        try:
            u.AppendMenuW(menu, MF_STRING, CMD_OPEN, tr("Openen"))
            u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            u.AppendMenuW(menu, MF_STRING, CMD_QUIT, tr("Afsluiten"))
            u.SetMenuDefaultItem(menu, CMD_OPEN, 0)
            pt = self.w["POINT"]()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(self.hwnd)  # anders gaat het menu niet dicht als je ernaast klikt
            cmd = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd,
                                   None)
            u.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if cmd == CMD_OPEN:
            self._safe(self.on_open)
        elif cmd == CMD_QUIT:
            self._safe(self.on_quit)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            result = self._handle(hwnd, msg, wparam, lparam)
            if result is not None:
                return result
        except Exception:  # noqa: BLE001 - nooit een fout terug naar Windows
            log.exception("Systeemvak")
        return self.w["user32"].DefWindowProcW(hwnd, msg, wparam, lparam)

    def _handle(self, hwnd, msg, wparam, lparam):
        u = self.w["user32"]
        if msg == WM_TRAY:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONDBLCLK:
                self._safe(self.on_open)
            elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._safe(self._menu)
            return 0
        if self._taskbar and msg == self._taskbar:  # Verkenner opnieuw gestart: pictogram terugzetten
            self._safe(self._readd)
            return 0
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg == WM_ENDSESSION:
            if wparam:  # Windows wordt afgesloten of je meldt je af: netjes stoppen
                self._safe(self.on_quit)
                self.done.wait(10)
            return 0
        if msg == WM_CLOSE:
            self._delete()
            u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self.hwnd = None
            u.PostQuitMessage(0)
            return 0
        return None
