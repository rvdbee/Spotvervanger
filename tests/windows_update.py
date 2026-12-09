"""Bijwerken en terugvallen testen met de echte start.bat en de meegeleverde Python (Windows).

    python tests/windows_update.py dist/Spotvervanger-<versie> Spotvervanger-<versie>-windows.zip

Draait in GitHub Actions na het maken van de zip. Maakt van de gebouwde map een 'oude' installatie
(versie 0.1), zet een nagebootste GitHub op 127.0.0.1 met de nieuwe zip, en laat de oude versie
zichzelf bijwerken via de API, net als de knop Nu bijwerken. Eerst met een verkeerd ondertekend
manifest (dan mag er niets gebeuren, ook geen download), dan met een goed. Daarna terug naar 0.1
met de knop Terug. Geen pytest-bestand: het heeft Windows en de gebouwde zip nodig.
"""
import base64
import functools
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # spotapp uit de broncode
from spotapp import signing, update  # noqa: E402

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


def main():
    dist, zpath = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    new = (dist / "app" / "current.txt").read_text().strip()
    tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.mkdtemp()) / "bijwerktest"
    inst, feed, logfile = tmp / "Spotvervanger", tmp / "feed", tmp / "uitvoer.log"
    shutil.copytree(dist, inst)
    app = inst / "app"
    read = lambda name: (app / name).read_text().strip() if (app / name).exists() else ""  # noqa: E731
    (app / new).rename(app / "0.1")
    (app / "0.1" / "VERSION").write_text("0.1")
    (app / "current.txt").write_text("0.1")
    bat = inst / "start.bat"  # een eigen aanpassing in start.bat blijft staan
    bat.write_bytes(b"REM eigen aanpassing\r\n" + bat.read_bytes())
    # De oude versie vertrouwt in deze test een eigen sleutel in plaats van die van Spotvervanger
    key = signing.generate_key(2048)
    code = app / "0.1" / "spotapp" / "update.py"
    code.write_text(code.read_text(encoding="utf-8") + "\nUPDATE_KEYS = (%r,)  # test\n"
                    % base64.b64encode(key["n"].to_bytes(256, "big")).decode(), encoding="utf-8")

    feed.mkdir()
    shutil.copy(zpath, feed / zpath.name)
    data = zpath.read_bytes()
    man = update.manifest_name(new)
    (feed / "releases").write_text(json.dumps([{
        "tag_name": "v" + new, "prerelease": True, "draft": False, "published_at": "2026-12-04T12:00:00Z",
        "html_url": "https://github.com/rvdbee/Spotvervanger/releases",
        "assets": [{"name": name, "size": (feed / name).stat().st_size if (feed / name).exists() else 1,
                    "browser_download_url": f"http://127.0.0.1:{FEED_PORT}/{name}"} for name in (zpath.name, man)]}]))
    # Eerst een manifest met een andere sleutel: dat mag niets doen
    (feed / man).write_bytes(update.signed_manifest(signing.generate_key(2048), new, zpath))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", FEED_PORT), functools.partial(Quiet, directory=str(feed)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    env = dict(os.environ, SPOTAPP_UPDATE_API=f"http://127.0.0.1:{FEED_PORT}")
    with open(logfile, "wb") as log:
        proc = subprocess.Popen(["cmd", "/c", "start.bat", "--no-browser", "--port", str(APP_PORT),
                                 "--data", str(tmp / "data")], cwd=inst, env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    try:
        version_is("0.1")
        call("POST", "/settings", {"update_beta": True})
        info = call("POST", "/update/check")
        assert info["latest"] and info["latest"]["version"] == new and info["can_install"], info
        ASKED.clear()
        call("POST", "/update/install")
        wait_for(lambda: (lambda i: not i["phase"] and i["error"])(call("GET", "/update")), "geweigerde update")
        info = call("GET", "/update")
        assert "klopt niet" in info["error"] and f"/{zpath.name}" not in ASKED, (info, ASKED)
        assert read("current.txt") == "0.1" and not (app / new).exists()
        print("Verkeerde handtekening: geweigerd, niets gedownload")
        (feed / man).write_bytes(update.signed_manifest(key, new, zpath))
        call("POST", "/update/install")
        version_is(new)
        assert (read("current.txt"), read("previous.txt")) == (new, "0.1")
        wait_for(lambda: not (app / "pending.txt").exists(), "nieuwe versie goed gestart")
        assert bat.read_bytes().startswith(b"REM eigen aanpassing"), "start.bat is overschreven"
        assert sorted(p.name for p in app.iterdir() if p.is_dir()) == sorted(["0.1", new])
        info = call("GET", "/update")
        assert info["version"] == new and info["previous"] == "0.1" and not info["failed"], info
        print(f"Bijgewerkt van 0.1 naar {new}")
        call("POST", "/update/rollback")
        version_is("0.1")
        assert (read("current.txt"), read("previous.txt")) == ("0.1", new)
        print("Terug naar 0.1: werkt")
    except BaseException:
        print(logfile.read_text(errors="replace"))
        raise
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        srv.shutdown()


if __name__ == "__main__":
    main()
