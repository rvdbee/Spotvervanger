"""Pictogram in het systeemvak en starten bij aanmelden (9.3b7, zie spotapp/wintray.py).

De keuzes (instelling, welke versie hoe herstart, wat het zwarte venster doet met de uitkomst) zijn overal te testen;
het echte pictogram, de snelkoppeling in Opstarten en het sluiten van het venster alleen onder Windows (Actions).
"""
import json
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import update, winshortcut, wintray
from spotapp.app import create_app

ROOT = Path(__file__).resolve().parent.parent
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="alleen onder Windows")


@pytest.fixture(autouse=True)
def as_windows(monkeypatch):
    """De nagebouwde installaties hieronder zijn die van de Windows-zip (python.exe), op welke computer de tests
    ook draaien."""
    monkeypatch.setattr(update, "PLATFORM", "windows-x64")


# ---------- instelling en versies ----------
def test_tray_setting(tmp_path):
    assert wintray.load(tmp_path) == {"tray": False}  # standaard uit
    assert wintray.save(tmp_path, tray=True, onbekend=True) == {"tray": True}
    assert json.loads((tmp_path / "windows.json").read_text(encoding="utf-8")) == {"tray": True}
    assert wintray.load(tmp_path)["tray"] is True
    for bad in ("{kapot", "[1, 2]", '"tekst"'):
        (tmp_path / "windows.json").write_text(bad, encoding="utf-8")
        assert wintray.load(tmp_path) == {"tray": False}
    assert wintray.save(tmp_path / "nieuw", tray=False) == {"tray": False}  # map bestaat nog niet


def test_tray_versions():
    """Alleen een versie vanaf 9.3b7 kan zonder venster draaien (na terugzetten naar 9.3b6: weer het venster)."""
    assert wintray.version_ok("9.3b7") and wintray.version_ok("9.3") and wintray.version_ok("9.4a1")
    assert wintray.version_ok("10.0")
    assert not wintray.version_ok("9.3b6") and not wintray.version_ok("9.2") and not wintray.version_ok("onzin")


@pytest.mark.skipif(sys.platform == "win32", reason="niet onder Windows")
def test_tray_only_on_windows(tmp_path, monkeypatch):
    wintray.save(tmp_path, tray=True)
    monkeypatch.setenv(wintray.CHILD_ENV, "1")
    assert not wintray.supported() and not wintray.is_child() and not wintray.wanted(tmp_path)
    before = sys.stderr
    wintray.child_log()  # verandert niets
    assert sys.stderr is before
    assert wintray.close_console_later() is False


def test_console_command():
    """cmd /s /c met het pad tussen aanhalingstekens: ook met spaties in het pad en in de opties."""
    cmd = wintray.console_command(Path("C:/Program Files/Spot vervanger/start.bat"), ["--no-browser", "--data", "a b"])
    assert cmd.startswith('cmd.exe /d /s /c ""') and cmd.endswith('" --no-browser --data "a b""')
    assert "Spot vervanger" in cmd and "start.bat" in cmd


# ---------- het proces zonder venster stopt ----------
@pytest.fixture
def child_env(monkeypatch, tmp_path):
    calls = {"relaunch": [], "box": []}
    monkeypatch.setenv("SPOTAPP_DATA", str(tmp_path))
    monkeypatch.delenv(wintray.READY_ENV, raising=False)
    monkeypatch.setattr(wintray, "relaunch", lambda data, console=False: calls["relaunch"].append(console))
    monkeypatch.setattr(wintray, "message_box", lambda text: calls["box"].append(text))
    return calls


def test_child_exit(child_env, monkeypatch):
    calls = child_env
    assert wintray.child_exit(0) == 0 and calls == {"relaunch": [], "box": []}  # Afsluiten
    assert wintray.child_exit(75) == 0 and calls["relaunch"] == [False]  # bijwerken/importeren: zelf opnieuw
    assert wintray.child_exit(wintray.TRAY_UNAVAILABLE) == 0 and calls["relaunch"][-1] is True  # dan het venster
    assert wintray.child_exit(1, "RuntimeError: stuk") == 1
    assert len(calls["box"]) == 1 and "RuntimeError: stuk" in calls["box"][0] and wintray.LOG_NAME in calls["box"][0]
    # Wacht het zwarte venster nog (het pictogram stond er nog niet): dat laat de fout zelf zien
    monkeypatch.setenv(wintray.READY_ENV, "x")
    calls["relaunch"].clear()
    assert wintray.child_exit(wintray.TRAY_UNAVAILABLE) == wintray.TRAY_UNAVAILABLE and calls["relaunch"] == []
    assert wintray.child_exit(2, "fout") == 2 and len(calls["box"]) == 1


def test_child_exit_relaunch_fails(child_env, monkeypatch):
    def boom(data, console=False):
        raise FileNotFoundError("start.bat")
    monkeypatch.setattr(wintray, "relaunch", boom)
    assert wintray.child_exit(75) == 1
    assert len(child_env["box"]) == 1 and "start.bat" in child_env["box"][0]


def _fake_install(tmp_path, current):
    """app\\<versie>\\python\\python(w).exe en start.bat, zoals de Windows-zip."""
    for v in ("9.3b6", "9.3b7"):
        py = tmp_path / "app" / v / "python"
        py.mkdir(parents=True)
        (py / "python.exe").write_bytes(b"")
        (py / "pythonw.exe").write_bytes(b"")
    (tmp_path / "app" / "current.txt").write_text(current, encoding="utf-8")
    (tmp_path / "start.bat").write_text("@echo off\r\n", encoding="utf-8")
    return update.Layout(tmp_path / "app", "9.3b7")


@pytest.mark.parametrize("current,tray,console,hidden", [
    ("9.3b7", True, False, True),    # bijgewerkt of geïmporteerd: zonder venster verder
    ("9.3b6", True, False, False),   # teruggezet naar een versie zonder systeemvak: start.bat
    ("9.3b7", False, False, False),  # pictogram inmiddels uitgezet: start.bat
    ("9.3b7", True, True, False),    # geen taakbalk: start.bat
])
def test_relaunch(tmp_path, monkeypatch, current, tray, console, hidden):
    lay = _fake_install(tmp_path, current)
    data = tmp_path / "data"
    wintray.save(data, tray=tray)
    monkeypatch.setattr(update, "layout", lambda: lay)
    monkeypatch.setattr(wintray, "supported", lambda: True)
    monkeypatch.setattr(sys, "argv", ["spotapp", "--port", "8800"])
    monkeypatch.setenv(wintray.CHILD_ENV, "1")
    monkeypatch.setenv(wintray.READY_ENV, "x")
    seen = {}
    monkeypatch.setattr(wintray, "_spawn", lambda cmd, cwd, env, flags: seen.update(cmd=cmd, cwd=cwd, env=env,
                                                                                   flags=flags))
    wintray.relaunch(data, console=console)
    assert wintray.READY_ENV not in seen["env"]  # er wacht geen venster
    if hidden:
        assert seen["cmd"] == [str(tmp_path / "app" / current / "python" / "pythonw.exe"), "-m", "spotapp",
                               "--port", "8800"]
        assert seen["env"][wintray.CHILD_ENV] == "1" and seen["env"]["SPOTAPP_DATA"] == str(data.resolve())
        assert not seen["flags"] & wintray.CREATE_NEW_CONSOLE
    else:
        assert seen["cmd"] == wintray.console_command(tmp_path / "start.bat", ["--port", "8800"])
        assert wintray.CHILD_ENV not in seen["env"] and seen["cwd"] == str(tmp_path)
        assert seen["flags"] & wintray.CREATE_NEW_CONSOLE


# ---------- het zwarte venster: overgeven en wachten ----------
FAKE_CHILD = r"""
import os, pathlib, sys, time
mode = os.environ["FAKE_MODE"]
log = pathlib.Path(os.environ["SPOTAPP_DATA"]) / "logs" / "spotvervanger.log"
with open(log, "a", encoding="utf-8") as f:
    f.write("melding van het kind\n")
    f.write("half")  # nog geen hele regel: niet laten zien
if mode == "ready":
    pathlib.Path(os.environ["SPOTAPP_TRAY_READY"]).write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(1)
    sys.exit(0)
sys.exit(int(mode))
"""


@pytest.mark.parametrize("mode,expect", [("ready", 76), ("0", 76), ("3", None), ("2", 1)])
@pytest.mark.parametrize("own_prompt", [False, True])
def test_hand_off(tmp_path, monkeypatch, capsys, mode, expect, own_prompt):
    """ready = pictogram staat, 0 = draaide al: code 76 (start.bat vanaf 9.3b9 slaat dan de pause over), en het
    venster van start.bat gaat dicht. 3 = geen taakbalk (verder in het venster), anders een fout (venster blijft
    open met de melding). In een eigen opdrachtprompt (own_prompt) belooft de melding niet dat hij dichtgaat."""
    assert wintray.HANDED_OFF == 76
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "tray-ready").write_text("1", encoding="utf-8")  # van een vorige keer: telt niet
    (data / "logs" / wintray.LOG_NAME).write_text("OUDE-REGEL\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_MODE", mode)
    monkeypatch.setattr(wintray, "_pythonw", lambda: Path(sys.executable))
    closed = []
    monkeypatch.setattr(wintray, "close_console_later",
                        lambda terminate=True: closed.append(terminate) or not own_prompt)
    monkeypatch.setattr(wintray, "console_pids", lambda: [os.getpid(), os.getppid()])  # alleen cmd.exe en wij
    started = {}

    def spawn(cmd, cwd, env, flags):
        started.update(cmd=cmd, env=env)
        return subprocess.Popen([sys.executable, "-c", FAKE_CHILD], env=env)
    monkeypatch.setattr(wintray, "_spawn", spawn)
    assert wintray.hand_off(data, ["--no-browser"]) == expect
    assert started["cmd"][1:] == ["-m", "spotapp", "--no-browser"]
    assert started["env"][wintray.CHILD_ENV] == "1" and started["env"]["SPOTAPP_DATA"] == str(data.resolve())
    out = capsys.readouterr().out
    assert "melding van het kind" in out and "OUDE-REGEL" not in out and "half" not in out
    if expect == 76:  # eerst nagaan, en alleen bij het venster van start.bat ook echt sluiten
        assert closed == ([False] if own_prompt else [False, True])
    else:
        assert closed == []
    if mode == "ready":
        assert ("Dit venster sluit vanzelf" in out) is not own_prompt
        assert ("je kunt dit venster gewoon sluiten" in out) is own_prompt
    if expect == 1:
        assert "code 2" in out


def test_console_done_from_powershell(monkeypatch, capsys):
    """start.bat vanuit PowerShell (dat start cmd /c): de pause valt weg, maar het venster van PowerShell blijft."""
    closed = []
    monkeypatch.setattr(wintray, "close_console_later", lambda terminate=True: closed.append(terminate) or True)
    monkeypatch.setattr(wintray, "console_pids", lambda: [os.getpid(), os.getppid(), 4242])
    assert wintray._console_done() == wintray.HANDED_OFF
    assert closed == [False, True] and "je kunt dit venster gewoon sluiten" in capsys.readouterr().out


def test_hand_off_without_pythonw(tmp_path, monkeypatch):
    monkeypatch.setattr(wintray, "_pythonw", lambda: None)
    assert wintray.hand_off(tmp_path, []) is None  # gewoon in het venster


def test_redirect_and_child_log(tmp_path, monkeypatch):
    """Zonder venster: uitvoer naar data\\logs\\spotvervanger.log, te groot = eerst opzij (.1)."""
    logf = wintray.log_file(tmp_path)
    logf.parent.mkdir(parents=True)
    logf.write_bytes(b"x" * (wintray.LOG_MAX + 1))
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    assert wintray.redirect_output(tmp_path) == logf
    print("hallo")
    sys.stdout.close()
    assert logf.with_name(wintray.LOG_NAME + ".1").stat().st_size == wintray.LOG_MAX + 1
    assert logf.read_text(encoding="utf-8").startswith("--- ") and "hallo" in logf.read_text(encoding="utf-8")
    # De aparte processen (ophalen, omschrijvingen) schrijven erbij, alleen zonder venster
    monkeypatch.setattr(wintray, "is_child", lambda: True)
    monkeypatch.setenv("SPOTAPP_DATA", str(tmp_path))
    monkeypatch.setattr(sys, "stderr", None)
    wintray.child_log()
    print("uit het ophaalproces", file=sys.stderr)
    sys.stderr.close()
    assert "uit het ophaalproces" in logf.read_text(encoding="utf-8")


# ---------- Instellingen > Windows-integratie ----------
def test_windows_tray_api_elsewhere(tmp_path):
    app = create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    assert "tray" not in c.get("/api/windows").json()
    assert c.post("/api/windows/tray", json={"on": True}).status_code == 404
    assert c.post("/api/windows/autostart").status_code == 404
    assert c.delete("/api/windows/autostart").status_code == 404
    assert c.post("/api/windows/restart").status_code == 404
    assert not (tmp_path / "windows.json").exists()


def test_windows_tray_api(tmp_path, monkeypatch):
    """Zoals onder Windows (vanaf de broncode, met start.bat): de functies van Windows zelf nagedaan."""
    startup = tmp_path / "Opstarten"
    startup.mkdir()
    made = []
    monkeypatch.setattr(winshortcut, "supported", lambda: True)
    monkeypatch.setattr(winshortcut, "desktop", lambda: tmp_path)
    monkeypatch.setattr(winshortcut, "startup", lambda: startup)
    monkeypatch.setattr(winshortcut, "create", lambda root, folder=None, args="": made.append((folder, args)))
    monkeypatch.setattr(winshortcut, "remove", lambda root, folder=None: made.append((folder, "weg")))
    app = create_app(db_path=str(tmp_path / "w.db"), data_dir=str(tmp_path / "data"), start_scheduler=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    info = c.get("/api/windows").json()
    assert info["available"] and info["tray"] is False and info["tray_now"] is False
    assert info["autostart"] == "none" and info["can_restart"] is False
    info = c.post("/api/windows/tray", json={"on": True}).json()
    assert info["tray"] is True and wintray.load(tmp_path / "data")["tray"] is True
    assert c.post("/api/windows/tray", json={"on": "ja"}).status_code == 422
    assert c.post("/api/windows/autostart").status_code == 200
    assert c.delete("/api/windows/autostart").status_code == 200
    assert made == [(startup, wintray.AUTOSTART_ARGS), (startup, "weg")]
    # Niet vanaf het netwerk (telefoon, proxy): daar komt geen wijziging door
    net = TestClient(app, base_url="http://192.168.1.10:8765", client=("192.168.1.20", 50000))
    assert net.post("/api/windows/tray", json={"on": False}).status_code in (401, 403)
    assert net.post("/api/windows/restart").status_code in (401, 403)
    assert wintray.load(tmp_path / "data")["tray"] is True
    # Nu herstarten: alleen als iets ons opnieuw start (start.bat of het systeemvak)
    assert c.post("/api/windows/restart").status_code == 409
    restarted = []
    app.state.transfer.restart = lambda: restarted.append(1)
    assert c.get("/api/windows").json()["can_restart"] is True
    assert c.post("/api/windows/restart").json() == {"ok": True}
    for _ in range(40):
        if restarted:
            break
        time.sleep(0.05)
    assert restarted == [1]
    assert (app.state.transfer.dir / "restart.flag").exists()  # geen nieuw browservenster na de herstart


def test_tray_texts_in_menu_language():
    """Het menu volgt de taal van de app (Engels: Open / Quit)."""
    from spotapp import i18n
    token = i18n.use("en")
    try:
        assert i18n.tr("Openen") == "Open" and i18n.tr("Afsluiten") == "Quit"
    finally:
        i18n.reset(token)


# ---------- alleen onder Windows (GitHub Actions: windows-latest) ----------
@windows_only
def test_startup_shortcut_on_windows(tmp_path):
    """De map Opstarten bestaat, en de snelkoppeling daarin start start.bat met --no-browser."""
    assert winshortcut.startup().is_dir()
    root, folder = tmp_path / "Spotvervanger", tmp_path / "Opstarten"
    root.mkdir()
    folder.mkdir()
    (root / "start.bat").write_text("@echo off\r\n")
    lnk = winshortcut.create(root, folder, args=wintray.AUTOSTART_ARGS)
    assert winshortcut.state(root, folder) == "ours"
    assert wintray.AUTOSTART_ARGS.encode("utf-16-le") in lnk.read_bytes()
    plain = winshortcut.create(root, tmp_path)  # het bureaublad: zonder opties, zoals voor 9.3b7
    assert wintray.AUTOSTART_ARGS.encode("utf-16-le") not in plain.read_bytes()
    assert winshortcut.remove(root, folder) and not lnk.exists()


def test_batch_window():
    """Alleen een cmd.exe die speciaal voor start.bat is geopend, wordt gestopt (zodat de pause wegvalt)."""
    assert wintray.batch_window(r'C:\WINDOWS\system32\cmd.exe /c ""C:\Users\x\Spot vervanger\start.bat" "')
    assert wintray.batch_window(r'C:\Windows\system32\cmd.exe /C "C:\x\start.bat" --no-browser')
    assert wintray.batch_window(wintray.console_command(Path("C:/a b/start.bat"), ["--port", "1"]))
    assert not wintray.batch_window(r'"C:\Windows\system32\cmd.exe" ')  # eigen opdrachtprompt
    assert not wintray.batch_window(r'C:\Windows\system32\cmd.exe /k "C:\x\start.bat"')
    assert not wintray.batch_window("cmd.exe /c dir") and not wintray.batch_window("")


CHECK = ("import sys; sys.path.insert(0, sys.argv[1]); from spotapp import wintray; "
         "open(sys.argv[2], 'w').write(str(wintray.close_console_later()))")


@windows_only
def test_close_console_later_on_windows(tmp_path):
    """Het venster van start.bat (cmd /c) sluit zonder 'Druk op een toets': ook met de start.bat van oudere versies,
    want die wordt nooit vervangen. In een nieuw venster, met spaties in het pad."""
    folder = tmp_path / "met spatie"
    folder.mkdir()
    bat = folder / "start.bat"
    bat.write_text("@echo off\r\n"
                   f'"{sys.executable}" -c "{CHECK}" "{ROOT}" "%~dp0result.txt"\r\n'
                   "pause\r\n"
                   'echo klaar> "%~dp0done.txt"\r\n', encoding="utf-8")
    p = subprocess.Popen(wintray.console_command(bat, []), creationflags=wintray.CREATE_NEW_CONSOLE)
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        p.kill()
        pytest.fail("pause wachtte nog op een toets: het venster zou blijven staan; "
                    + ((folder / "result.txt").read_text() if (folder / "result.txt").exists() else "geen uitkomst"))
    for _ in range(40):  # python schrijft de uitkomst net na het stoppen van cmd.exe
        if (folder / "result.txt").exists() and (folder / "result.txt").read_text():
            break
        time.sleep(0.25)
    assert (folder / "result.txt").read_text() == "True"
    assert not (folder / "done.txt").exists()  # de rest van start.bat (pause) is overgeslagen


@windows_only
def test_own_prompt_stays_on_windows(tmp_path):
    """In een eigen opdrachtprompt (cmd /k) blijft die gewoon staan."""
    bat = tmp_path / "eigen.bat"
    bat.write_text("@echo off\r\n"
                   f'"{sys.executable}" -c "{CHECK}" "{ROOT}" "%~dp0result.txt"\r\n'
                   'echo klaar> "%~dp0done.txt"\r\n', encoding="utf-8")
    p = subprocess.Popen(f'cmd.exe /d /k "{bat}"', creationflags=wintray.CREATE_NEW_CONSOLE)
    try:
        for _ in range(60):
            if (tmp_path / "done.txt").exists():
                break
            time.sleep(0.5)
        assert (tmp_path / "result.txt").read_text() == "False"
        assert (tmp_path / "done.txt").exists() and p.poll() is None  # de prompt draait nog
    finally:
        p.kill()


FAKE_APP = "import os, sys\nsys.exit(int(os.environ['FAKE_EXIT']))\n"


@windows_only
@pytest.mark.parametrize("code,pause", [(76, False), (0, True), (1, True)])
def test_start_bat_pause_on_windows(tmp_path, code, pause):
    """De echte start.bat (zoals in de zip): na 76 (draait in het systeemvak) geen pause meer, ook niet in een
    eigen opdrachtprompt; bij elke andere uitkomst nog wel, zodat een foutmelding te lezen blijft."""
    root = tmp_path / "Spot vervanger"
    (root / "app").mkdir(parents=True)
    (root / "start.bat").write_bytes((ROOT / "start.bat").read_bytes())
    (root / "app" / "current.txt").write_text("9.9", encoding="utf-8")
    (root / "app" / "9.9").mkdir()
    link = root / "app" / "9.9" / "python"  # de echte Python, via een koppeling (junction) op de plek uit de zip
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), sys.base_prefix], check=True, capture_output=True)
    # Het programma: start.bat kijkt (sinds 10.0) of het op de plek uit de zip staat; deze gewone Python (zonder
    # python3xx._pth) laadt het uit de map waar start.bat staat.
    for folder in (root / "app" / "9.9" / "spotapp", root / "spotapp"):
        folder.mkdir()
        (folder / "__init__.py").write_text("", encoding="utf-8")
        (folder / "__main__.py").write_text(FAKE_APP, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "SPOTAPP_"))}
    env["FAKE_EXIT"] = str(code)
    p = subprocess.Popen(wintray.console_command(root / "start.bat", ["--no-browser"]), env=env,
                         creationflags=wintray.CREATE_NEW_CONSOLE)
    try:
        if pause:
            with pytest.raises(subprocess.TimeoutExpired):
                p.wait(5)  # wacht op een toets
        else:
            assert p.wait(30) == 0
    finally:
        if p.poll() is None:
            p.kill()
        os.rmdir(link)  # alleen de koppeling, niet de Python erachter


def _taskbar_works() -> bool:
    icon = wintray.TrayIcon(tip="Spotvervanger test", on_open=lambda: None, on_quit=lambda: None)
    ok = icon.start(wait=3)
    icon.done.set()
    icon.stop()
    assert not icon._thread.is_alive()  # de berichtenlus stopt netjes
    assert ok or icon.error
    return ok


@windows_only
def test_tray_icon_on_windows():
    """Het pictogram plaatsen en weghalen. Zonder taakbalk (sommige testmachines) een nette fout, geen crash."""
    _taskbar_works()


def _wait_process(pid: int, seconds: float) -> bool:
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return True  # bestaat al niet meer
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(h), int(seconds * 1000)) == 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _log(data: Path) -> str:
    try:
        return wintray.log_file(data).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(geen logboek)"


def _status(port: int) -> dict:
    import urllib.request
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=10) as r:
        return json.loads(r.read())


@windows_only
def test_tray_start_on_windows(tmp_path):
    """Van begin tot eind, met de echte pythonw. Met taakbalk: het venster geeft over en stopt met 0, de app draait
    met het pictogram en schrijft in het logboek; afmelden bij Windows (WM_ENDSESSION) stopt hem netjes. Zonder
    taakbalk (na een minuut wachten): de app draait gewoon verder in het venster."""
    import ctypes
    taskbar = _taskbar_works()
    data = tmp_path / "data"
    wintray.save(data, tray=True)
    port = 8791
    con = subprocess.Popen([sys.executable, "-m", "spotapp", "--demo", "--no-browser", "--port", str(port),
                            "--data", str(data)], cwd=str(ROOT), creationflags=wintray.CREATE_NEW_CONSOLE,
                           env={k: v for k, v in os.environ.items() if not k.startswith("SPOTAPP_")})
    pid = 0
    try:
        if not taskbar:
            for _ in range(150):
                time.sleep(1)
                assert con.poll() is None, _log(data)
                try:
                    if _status(port)["total"] > 0 and "lukte niet" in _log(data):
                        break
                except OSError:
                    pass
            else:
                pytest.fail("de app draait niet verder in het venster: " + _log(data))
            warnings.warn("geen taakbalk op deze machine: alleen de terugval naar het venster getest")
            return
        assert con.wait(90) == wintray.HANDED_OFF, _log(data)
        pid = int((data / "logs" / "tray-ready").read_text(encoding="utf-8"))
        assert _status(port)["total"] > 0
        assert "Spotvervanger" in _log(data)
        user32 = ctypes.WinDLL("user32")
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        hwnd = user32.FindWindowW(f"SpotvervangerTray{pid}", None)
        assert hwnd, "het verborgen venster van het pictogram is er niet"
        user32.PostMessageW(hwnd, wintray.WM_ENDSESSION, 1, 0)
        assert _wait_process(pid, 30), "de app stopte niet na afmelden: " + _log(data)
        pid = 0
    finally:
        if con.poll() is None:
            con.kill()
        if pid:
            subprocess.run(["taskkill", "/f", "/t", "/pid", str(pid)], capture_output=True)


# ---------- bijwerken vanuit het systeemvak (9.4b1: "Proefstart van de nieuwe versie mislukt: code 0") ----------
def test_selftest_writes_ok_to_stdout_in_the_tray(tmp_path, monkeypatch, capsys):
    """De app in het systeemvak geeft SPOTAPP_TRAY_CHILD door aan de proefstart. Die moet zijn 'OK' toch op stdout
    zetten, niet in het logboek: het bijwerkprogramma leest stdout."""
    import runpy
    monkeypatch.setenv(wintray.CHILD_ENV, "1")
    monkeypatch.setenv("SPOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(wintray, "supported", lambda: True)
    monkeypatch.setattr(sys, "argv", ["spotapp", "--selftest"])
    monkeypatch.setattr(sys, "stdout", sys.stdout)  # terugzetten, ook als het logboek ze zou overnemen
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # spotapp.__main__ staat al in sys.modules
        with pytest.raises(SystemExit) as e:
            runpy.run_module("spotapp", run_name="__main__")
    version = (ROOT / "VERSION").read_text().strip()
    assert e.value.code == 0 and f"Spotvervanger {version} OK" in capsys.readouterr().out
    assert not (tmp_path / "data" / "logs").exists()


def test_selftest_is_started_without_the_tray_setting(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "Spotvervanger 9.9 OK\n", "")

    monkeypatch.setenv(wintray.CHILD_ENV, "1")
    monkeypatch.setattr(update.subprocess, "run", fake_run)
    update.selftest(tmp_path, "9.9")
    assert wintray.CHILD_ENV not in seen["env"] and seen["env"]["PATH"] == os.environ["PATH"]
