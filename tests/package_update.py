"""Bijwerken en terugvallen testen met het echte startscript en de meegeleverde Python.

    python tests/package_update.py dist/Spotvervanger-<versie> Spotvervanger-<versie>-windows.zip
    python tests/package_update.py dist/Spotvervanger-<versie> Spotvervanger-<versie>-linux-x64.tar.gz

Draait in GitHub Actions na het maken van een pakket, op elk platform (Windows met start.bat, Linux en macOS
met start.sh). Maakt van de gebouwde map een 'oude' installatie (versie 0.1), zet een nagebootste GitHub op
127.0.0.1 met het nieuwe pakket, en laat de oude versie zichzelf bijwerken via de API, net als de knop Nu
bijwerken. Eerst met een verkeerd ondertekend manifest en met een manifest voor een ander platform (dan mag er
niets gebeuren, ook geen download), dan met een goed. Daarna terug naar 0.1 met de knop Terug, en onder Linux
en macOS tot slot een stopsignaal: de app moet dan netjes stoppen. Geen pytest-bestand: het heeft het gebouwde
pakket nodig.
"""
import base64
import functools
import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # spotapp uit de broncode
from spotapp import runtime, signing, update  # noqa: E402

FEED_PORT, APP_PORT = 8799, 8767
API = f"http://127.0.0.1:{APP_PORT}/api"
ASKED: list[str] = []


class Quiet(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        ASKED.append(self.path)
        super().do_GET()

    def log_message(self, *args):
        pass


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if method != "GET":  # elke wijziging met het CSRF-token, zoals de browser (sinds 9.3b2)
        headers["X-CSRF-Token"] = call("GET", "/auth")["csrf"]
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def wait_for(check, what: str, timeout: float = 240):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if check():
                return
        except (OSError, urllib.error.URLError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.5)
    raise AssertionError("Wachten duurde te lang: " + what)


def version_is(v: str):
    wait_for(lambda: call("GET", "/status")["update"]["version"] == v, f"versie {v} draait")


def start_command(inst: Path, args: list[str]) -> tuple[list[str], dict]:
    """Het startscript van dit platform, en hoe het proces gestart wordt (onder Linux en macOS in een eigen
    groep, zodat na afloop alles in één keer kan worden opgeruimd)."""
    if runtime.windows():
        return ["cmd", "/c", "start.bat", *args], {}
    return ["/bin/sh", str(inst / "start.sh"), *args], {"start_new_session": True}


def stop_all(proc: subprocess.Popen):
    if runtime.windows():
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def port_closed() -> bool:
    try:
        urllib.request.urlopen(API + "/auth", timeout=3).close()
    except (OSError, urllib.error.URLError):
        return True
    return False


def main():
    dist, zpath = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    platform = update.PLATFORM
    new = (dist / "app" / "current.txt").read_text().strip()
    assert zpath.name == update.asset_name(new, platform), (zpath.name, platform)
    tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.mkdtemp()) / "bijwerktest"
    inst, feed, logfile = tmp / "Spotvervanger", tmp / "feed", tmp / "uitvoer.log"
    shutil.copytree(dist, inst, symlinks=True)
    app = inst / "app"
    read = lambda name: (app / name).read_text().strip() if (app / name).exists() else ""  # noqa: E731
    (app / new).rename(app / "0.1")
    (app / "0.1" / "VERSION").write_text("0.1")
    (app / "current.txt").write_text("0.1")
    script = inst / ("start.bat" if runtime.windows() else "start.sh")  # een eigen aanpassing blijft staan
    mark = b"REM eigen aanpassing\r\n" if runtime.windows() else b"# eigen aanpassing\n"
    script.write_bytes(mark + script.read_bytes())
    # De oude versie vertrouwt in deze test een eigen sleutel in plaats van die van Spotvervanger
    key = signing.generate_key(2048)
    code = app / "0.1" / "spotapp" / "update.py"
    code.write_text(code.read_text(encoding="utf-8") + "\nUPDATE_KEYS = (%r,)  # test\n"
                    % base64.b64encode(key["n"].to_bytes(256, "big")).decode(), encoding="utf-8")

    feed.mkdir()
    shutil.copy(zpath, feed / zpath.name)
    man = update.manifest_name(new, platform)
    (feed / "releases").write_text(json.dumps([{
        "tag_name": "v" + new, "prerelease": True, "draft": False, "published_at": "2026-12-04T12:00:00Z",
        "html_url": "https://github.com/rvdbee/Spotvervanger/releases",
        "assets": [{"name": name, "size": (feed / name).stat().st_size if (feed / name).exists() else 1,
                    "browser_download_url": f"http://127.0.0.1:{FEED_PORT}/{name}"} for name in (zpath.name, man)]}]))
    # Eerst een manifest met een andere sleutel: dat mag niets doen
    (feed / man).write_bytes(update.signed_manifest(signing.generate_key(2048), new, zpath, platform))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", FEED_PORT), functools.partial(Quiet, directory=str(feed)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    env = dict(os.environ, SPOTAPP_UPDATE_API=f"http://127.0.0.1:{FEED_PORT}")
    command, how = start_command(inst, ["--no-browser", "--port", str(APP_PORT), "--data", str(tmp / "data")])
    with open(logfile, "wb") as log:
        proc = subprocess.Popen(command, cwd=inst, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, **how)

    def refused(what: str, text: str):
        ASKED.clear()
        call("POST", "/update/install")
        wait_for(lambda: (lambda i: not i["phase"] and i["error"])(call("GET", "/update")), "geweigerde update")
        info = call("GET", "/update")
        assert text in info["error"] and f"/{zpath.name}" not in ASKED, (info, ASKED)
        assert read("current.txt") == "0.1" and not (app / new).exists()
        print(f"{what}: geweigerd, niets gedownload")

    try:
        version_is("0.1")
        call("POST", "/settings", {"update_beta": True})
        info = call("POST", "/update/check")
        assert info["latest"] and info["latest"]["version"] == new and info["can_install"], info
        refused("Verkeerde handtekening", "klopt niet")
        # Goed ondertekend, maar voor een ander platform (een verwisseld manifest): ook dat mag niets doen
        other = next(p for p in runtime.PLATFORMS if p != platform)
        (feed / man).write_bytes(update.signed_manifest(key, new, zpath, other))
        refused("Manifest voor een ander platform", "horen niet bij")
        (feed / man).write_bytes(update.signed_manifest(key, new, zpath, platform))
        call("POST", "/update/install")
        version_is(new)
        assert (read("current.txt"), read("previous.txt")) == (new, "0.1")
        wait_for(lambda: not (app / "pending.txt").exists(), "nieuwe versie goed gestart")
        assert script.read_bytes().startswith(mark), f"{script.name} is overschreven"
        assert sorted(p.name for p in app.iterdir() if p.is_dir()) == sorted(["0.1", new])
        if not runtime.windows():  # uitgepakt uit het tar-bestand: de Python moet uitvoerbaar zijn, de rest niet
            assert os.access(app.joinpath(new, *update.python_rel(platform)), os.X_OK)
            assert not os.access(app / new / "spotapp" / "__main__.py", os.X_OK)
        info = call("GET", "/update")
        assert info["version"] == new and info["previous"] == "0.1" and not info["failed"], info
        print(f"Bijgewerkt van 0.1 naar {new}")
        call("POST", "/update/rollback")
        version_is("0.1")
        assert (read("current.txt"), read("previous.txt")) == ("0.1", new)
        print("Terug naar 0.1: werkt")
        if not runtime.windows():
            # Een stopsignaal naar start.sh (zoals systemd of 'kill' doet): de app stopt netjes en start.sh meldt
            # geen fout.
            proc.send_signal(signal.SIGTERM)
            code = proc.wait(timeout=60)
            assert code == 0, f"start.sh stopte met code {code}"
            assert port_closed(), "de app draait nog na het stopsignaal"
            out = logfile.read_text(errors="replace")
            assert "Traceback" not in out, out
            print("Stopsignaal: netjes gestopt")
    except BaseException:
        print(logfile.read_text(errors="replace"))
        raise
    finally:
        stop_all(proc)
        srv.shutdown()


if __name__ == "__main__":
    main()
