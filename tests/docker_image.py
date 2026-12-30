"""Het echte Docker-image testen (sinds 9.4), zoals iemand het met compose draait. Voor de workflow Docker, op
AMD64 en ARM64; lokaal ook te gebruiken:

    python tests/docker_image.py <image> --version 9.4a1 --python 3.14.11

Alleen de standaardbibliotheek van Python en de docker-opdracht. Elke stap meldt wat hij nakijkt; bij een fout stopt
het script met het log van de container. Wat hier getest wordt:

- de instellingen van het image (gebruiker 1000:1000, /data, healthcheck, de opstarter als proces 1);
- Python, SQLite en OpenSSL in het image, en dezelfde Python als in de Windows-zip;
- starten zoals in docker/compose.yaml (alleen-lezen, geen capabilities, no-new-privileges), met voorbeeldspots;
- geen 'pc zelf': ook 127.0.0.1 moet inloggen; het eerste wachtwoord via de instellink uit het log;
- het ophaalproces (apart proces, spawn) start in de alleen-lezen container;
- healthcheck gezond; docker stop stopt netjes (code 0, binnen de 30 s uit compose);
- gegevens blijven bewaard; HTTPS na herstart, met de namen uit SPOTAPP_HTTPS_NAMES in het certificaat;
- --reset-password via docker exec; wachtwoord uit een Docker secret; een /data waarin niet geschreven kan worden,
  en (sinds 9.5) een /data met bestanden van een andere gebruiker;
- een database-export (Instellingen > Overzetten, zelfde formaat als onder Windows) importeren in een andere
  container: de app start zichzelf opnieuw via de opstarter;
- kill -9 terwijl er spots worden opgeslagen: de database blijft heel (SQLite in WAL-modus).
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PW = "proef wachtwoord voor docker"
HARDENED = ["--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true"]


class Failed(Exception):
    pass


def docker(*args, check=True, timeout=120, stdin: str | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, input=stdin)
    if check and r.returncode != 0:
        raise Failed(f"docker {' '.join(args)} gaf {r.returncode}: {r.stderr.strip() or r.stdout.strip()}")
    return r


def step(text: str):
    print(f"- {text}", flush=True)


def expect(ok: bool, text: str):
    if not ok:
        raise Failed(text)


class Client:
    """Een browser in het klein: cookies en het CSRF-token van /api/auth, zoals app.js."""

    def __init__(self, base: str, cafile: str | None = None):
        self.base = base
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect()]
        if cafile:
            ctx = ssl.create_default_context(cafile=cafile)
            ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
            ctx.check_hostname = False  # 127.0.0.1 hoeft niet in het certificaat; het certificaat zelf ligt vast
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)

    def call(self, method: str, path: str, body: dict | None = None, csrf: bool = True,
             raw_body: bytes | None = None, binary: bool = False) -> tuple[int, dict | str | bytes, dict]:
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif raw_body is not None:
            data = raw_body
            headers["Content-Type"] = "application/octet-stream"
        if csrf and method != "GET":
            headers["X-CSRF-Token"] = self.call("GET", "/api/auth")[1]["csrf"]
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=60) as r:
                status, raw, head = r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            status, raw, head = e.code, e.read(), dict(e.headers)
        if binary:
            return status, raw, head
        try:
            return status, json.loads(raw), head
        except ValueError:
            return status, raw.decode("utf-8", "replace"), head

    def wait_job(self, kind: str, seconds: int = 120) -> dict:
        """Wachten tot een export, controle of import (Instellingen > Overzetten) klaar is."""
        for _ in range(seconds * 2):
            job = self.call("GET", "/api/transfer")[1].get("job") or {}
            if job.get("kind") == kind and job.get("state") in ("done", "error"):
                expect(job["state"] == "done", f"Overzetten ({kind}): {job.get('error')}")
                return job
            time.sleep(0.5)
        raise Failed(f"Overzetten ({kind}) wordt niet klaar")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


class Container:
    def __init__(self, image: str, name: str, volume: str, extra: list[str] = (), args: list[str] = ()):
        self.image, self.name, self.volume = image, name, volume
        self.extra, self.args = list(extra), list(args)
        self.port = 0

    def run(self):
        docker("run", "-d", "--name", self.name, *HARDENED, "-p", "127.0.0.1::8765", "-v", f"{self.volume}:/data",
               "--health-interval", "2s", "--stop-timeout", "30", *self.extra, self.image, *self.args)
        self._port()

    def start(self):
        docker("start", self.name)
        self._port()

    def _port(self):
        out = docker("port", self.name, "8765/tcp").stdout.strip().splitlines()[0]
        self.port = int(out.rsplit(":", 1)[1])

    def logs(self) -> str:
        r = docker("logs", self.name, check=False)
        return r.stdout + r.stderr

    def wait_healthz(self, scheme="http", cafile=None, seconds=90):
        c = Client(f"{scheme}://127.0.0.1:{self.port}", cafile)
        last = ""
        for _ in range(seconds * 2):
            try:
                status, body, _ = c.call("GET", "/healthz")
                if status == 200 and body == "ok":
                    return
                last = f"HTTP {status}"
            except (OSError, urllib.error.URLError) as e:
                last = str(e)
            if docker("inspect", "-f", "{{.State.Running}}", self.name).stdout.strip() != "true":
                raise Failed("De container is gestopt tijdens het starten")
            time.sleep(0.5)
        raise Failed(f"/healthz antwoordt niet ({last})")

    def wait_healthy(self, seconds=90):
        for _ in range(seconds):
            state = docker("inspect", "-f", "{{.State.Health.Status}}", self.name).stdout.strip()
            if state == "healthy":
                return
            time.sleep(1)
        raise Failed(f"De healthcheck van het image zegt niet 'healthy' maar '{state}'")

    def stop(self) -> float:
        t = time.monotonic()
        docker("stop", self.name, timeout=60)
        took = time.monotonic() - t
        code = int(docker("inspect", "-f", "{{.State.ExitCode}}", self.name).stdout.strip())
        expect(code == 0, f"Na docker stop is de code {code} in plaats van 0")
        expect(took < 25, f"docker stop duurde {took:.1f} s (compose geeft 30 s)")
        return took

    def remove(self):
        docker("rm", "-f", self.name, check=False)


def setup_link(logs: str) -> str:
    found = re.findall(r"/login#setup=([A-Za-z0-9_-]+)", logs)
    expect(bool(found), "Geen instellink in het log")
    return found[-1]


def check_config(image: str, version: str):
    step("instellingen van het image")
    cfg = json.loads(docker("image", "inspect", image).stdout)[0]["Config"]
    expect(cfg.get("User") == "1000:1000", f"Gebruiker is {cfg.get('User')!r}, niet 1000:1000")
    expect("/data" in (cfg.get("Volumes") or {}), "Geen VOLUME /data")
    expect("SPOTAPP_RUNTIME=docker" in cfg.get("Env", []), "SPOTAPP_RUNTIME=docker ontbreekt")
    expect("--healthcheck" in " ".join((cfg.get("Healthcheck") or {}).get("Test", [])), "Geen HEALTHCHECK")
    expect("spotapp.supervise" in " ".join(cfg.get("Entrypoint") or []), "De opstarter is niet het startpunt")
    label = (cfg.get("Labels") or {}).get("org.opencontainers.image.version")
    expect(label == version, f"Label version is {label!r}, niet {version}")


def check_versions(image: str, python: str) -> str:
    step("Python, SQLite en OpenSSL in het image")
    code = ("import sys, sqlite3, ssl, pyexpat, platform; from importlib.metadata import distributions; "
            "print(sys.version.split()[0], sqlite3.sqlite_version, ssl.OPENSSL_VERSION.split()[1], "
            "pyexpat.EXPAT_VERSION.split('_')[-1], platform.machine(), len(list(distributions())))")
    out = docker("run", "--rm", "--entrypoint", "python", image, "-c", code).stdout.split()
    parts = (f"Python {out[0]}, SQLite {out[1]}, OpenSSL {out[2]}, Expat {out[3]}, {out[4]}, "
             f"{out[5]} pakketten")
    print(f"  {parts}")
    expect(out[0] == python, f"Python in het image is {out[0]}, de Windows-zip heeft {python}")
    return parts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--version", required=True, help="verwachte versie (VERSION)")
    ap.add_argument("--python", required=True, help="verwachte Python-versie (EMBED_PYTHON van de Windows-zip)")
    ap.add_argument("--summary", help="bestand voor een samenvatting (GITHUB_STEP_SUMMARY)")
    a = ap.parse_args()
    run_id = uuid.uuid4().hex[:8]
    volume = f"spotvervanger-proef-{run_id}"
    made = []
    current = None
    tmp = Path(tempfile.mkdtemp())
    try:
        check_config(a.image, a.version)
        parts = check_versions(a.image, a.python)

        step("starten zoals in compose (alleen-lezen, geen capabilities), met voorbeeldspots")
        docker("volume", "create", volume)
        current = Container(a.image, f"sv-proef-{run_id}", volume, ["-e", "SPOTAPP_HTTPS_NAMES=nas.local,192.168.1.10"],
                            ["--demo"])
        made.append(current)
        current.run()
        current.wait_healthz()
        ps = docker("exec", current.name, "cat", "/proc/1/cmdline").stdout.replace("\0", " ")
        expect("spotapp.supervise" in ps, f"Proces 1 is niet de opstarter: {ps}")
        ids = docker("exec", current.name, "python", "-c", "import os; print(os.getuid(), os.getgid())").stdout.split()
        expect(ids == ["1000", "1000"], f"De app draait als {ids}, niet als 1000:1000")
        c = Client(f"http://127.0.0.1:{current.port}")

        step("geen 'pc zelf': ook 127.0.0.1 moet inloggen; eerste wachtwoord via de instellink")
        status, auth, _ = c.call("GET", "/api/auth")
        expect(auth.get("docker") is True and auth.get("required") is True and auth.get("setup") is True,
               f"/api/auth: {auth}")
        expect(c.call("GET", "/api/status")[0] == 401, "/api/status werkt zonder wachtwoord")
        token = setup_link(current.logs())
        expect(c.call("POST", "/api/auth/setup", {"token": "verkeerd", "password": PW})[0] == 403,
               "Een verkeerde instellink werd geaccepteerd")
        status, body, _ = c.call("POST", "/api/auth/setup", {"token": token, "password": PW})
        expect(status == 200 and body.get("ok"), f"Instellink: HTTP {status} {body}")
        status, st, _ = c.call("GET", "/api/status")
        expect(status == 200 and st.get("total", 0) > 0, f"/api/status na inloggen: HTTP {status} {st}")
        expect(c.call("POST", "/api/auth/setup", {"token": token, "password": PW})[0] == 409,
               "De instellink werkt een tweede keer")
        expect(Client(f"http://127.0.0.1:{current.port}").call("GET", "/api/status")[0] == 401,
               "Een ander apparaat komt zonder inloggen binnen")

        step("bijwerken gaat via de image; Nu herstarten en het netwerkvinkje bestaan niet")
        status, upd, _ = c.call("GET", "/api/update")
        expect(status == 200 and not upd.get("can_install") and "docker compose pull" in upd.get("reason", ""),
               f"/api/update: {upd}")
        expect(c.call("POST", "/api/restart")[0] == 403, "/api/restart werkt in Docker")

        step("database exporteren (Instellingen > Overzetten), voor de import verderop")
        total = st["total"]
        status, body, _ = c.call("POST", "/api/transfer/export", {"history": True})
        expect(status == 200, f"Exporteren: HTTP {status} {body}")
        c.wait_job("export")
        status, export, _ = c.call("GET", "/api/transfer/export/file", binary=True)
        expect(status == 200 and export[:2] == b"PK", f"Export downloaden: HTTP {status}")

        step("het ophaalproces (spawn) start in de alleen-lezen container")
        proef = ("import multiprocessing as mp\n"
                 "def werk(q):\n"
                 "    import spotapp.app, spotapp.service\n"
                 "    q.put('ok')\n"
                 "if __name__ == '__main__':\n"
                 "    ctx = mp.get_context('spawn'); q = ctx.Queue(); p = ctx.Process(target=werk, args=(q,))\n"
                 "    p.start(); print(q.get(timeout=60)); p.join(60); assert p.exitcode == 0\n")
        # als bestand (in /tmp, het enige schrijfbare naast /data): spawn laadt het hoofdprogramma opnieuw
        docker("exec", "-i", current.name, "sh", "-c", "cat > /tmp/proef.py", stdin=proef)
        out = docker("exec", "-w", "/tmp", current.name, "python", "/tmp/proef.py").stdout.strip()
        expect(out == "ok", f"Apart proces: {out!r}")

        step("de healthcheck van het image zegt 'healthy'")
        current.wait_healthy()

        step("HTTPS aanzetten, docker stop (netjes, code 0)")
        status, body, _ = c.call("POST", "/api/auth/settings", {"https": True, "current": PW})
        expect(status == 200, f"HTTPS aanzetten: HTTP {status} {body}")
        took = current.stop()
        expect("netjes gestopt" in current.logs(), "Geen 'netjes gestopt' in het log")
        print(f"  gestopt in {took:.1f} s")

        step("opnieuw starten: gegevens bewaard, HTTPS met de namen uit SPOTAPP_HTTPS_NAMES")
        current.start()
        cert = tmp / "cert.pem"
        for _ in range(60):
            if docker("cp", f"{current.name}:/data/https/cert.pem", str(cert), check=False).returncode == 0:
                break
            time.sleep(0.5)
        current.wait_healthz("https", str(cert))
        names = ssl._ssl._test_decode_cert(str(cert)).get("subjectAltName", ())  # noqa: SLF001
        expect(("DNS", "nas.local") in names and ("IP Address", "192.168.1.10") in names,
               f"Namen in het certificaat: {names}")
        status, _, head = Client(f"http://127.0.0.1:{current.port}").call("GET", "/healthz")
        expect(status in (301, 307, 308) and head.get("Location", "").startswith("https://"),
               f"http wordt niet naar https gestuurd: HTTP {status}")
        s = Client(f"https://127.0.0.1:{current.port}", str(cert))
        expect(s.call("POST", "/api/login", {"password": PW})[0] == 200, "Inloggen na herstart lukt niet")
        expect(s.call("GET", "/api/status")[1].get("total", 0) > 0, "Spots weg na herstart")
        current.wait_healthy()

        step("wachtwoord vergeten: --reset-password via docker exec geeft een nieuwe instellink")
        out = docker("exec", current.name, "spotvervanger", "--reset-password").stdout
        expect("https://nas.local:8765/login#setup=" in out, f"--reset-password: {out}")
        # de draaiende app kijkt hooguit eens per seconde of auth.db door een ander proces is gewijzigd
        for _ in range(20):
            if s.call("GET", "/api/status")[0] == 401:
                break
            time.sleep(0.25)
        else:
            raise Failed("Na --reset-password na 5 seconden nog ingelogd")
        current.stop()
        current.remove()

        step("wachtwoord uit een Docker secret (SPOTAPP_PASSWORD_FILE)")
        secret = tmp / "wachtwoord.txt"
        secret.write_text(PW + "\n")
        secret.chmod(0o644)
        docker("volume", "rm", volume)
        docker("volume", "create", volume)
        current = Container(a.image, f"sv-secret-{run_id}", volume,
                            ["-e", "SPOTAPP_PASSWORD_FILE=/run/secrets/pw", "-v", f"{secret}:/run/secrets/pw:ro"])
        made.append(current)
        current.run()
        current.wait_healthz()
        c = Client(f"http://127.0.0.1:{current.port}")
        expect(c.call("POST", "/api/login", {"password": PW})[0] == 200, "Inloggen met het secret lukt niet")
        expect("#setup=" not in current.logs(), "Instellink in het log terwijl er een wachtwoord is")

        step("database importeren: de app start zichzelf opnieuw (code 75, de opstarter), de container niet")
        expect(c.call("GET", "/api/transfer")[1].get("can_restart") is True, "Importeren kan hier niet herstarten")
        started = docker("inspect", "-f", "{{.State.StartedAt}}", current.name).stdout.strip()
        status, body, _ = c.call("POST", "/api/transfer/upload", raw_body=export)
        expect(status == 200, f"Uploaden: HTTP {status} {body}")
        c.wait_job("check")
        status, body, _ = c.call("POST", "/api/transfer/import", {"backup": True})
        expect(status == 200, f"Importeren: HTTP {status} {body}")
        for _ in range(120):
            time.sleep(0.5)
            if "start opnieuw" in current.logs():
                break
        current.wait_healthz()
        status, st, _ = c.call("GET", "/api/status")  # de sessie blijft geldig na de herstart
        expect(status == 200 and st.get("total") == total, f"Na importeren: HTTP {status}, {st.get('total')} "
                                                           f"spots in plaats van {total}")
        expect(c.call("GET", "/api/transfer")[1].get("last_import"), "Geen uitkomst van de import")
        expect(docker("inspect", "-f", "{{.State.StartedAt}}", current.name).stdout.strip() == started,
               "De container zelf is opnieuw gestart")

        step("stroom eraf (kill -9) terwijl er spots worden opgeslagen: de database blijft heel")
        writer = ("import itertools, time\n"
                  "from spotapp.db import DB\n"
                  "from spotapp.spotnet import SpotHeader, genre_of\n"
                  "db = DB('/data/spots.db')\n"
                  "now = int(time.time())\n"
                  "for n in itertools.count():\n"
                  "    db.add_spots([SpotHeader(messageid=f'crash{n}.{i}@proef', title=f'Proef {n} {i}', poster='proef',\n"
                  "                             hcat=0, subcats={'a': [9]}, size=10**9, stamp=now - n,\n"
                  "                             artnum=10**9 + n * 500 + i) for i in range(500)], genre_of)\n"
                  "    open('/tmp/crash.txt', 'w').write(str(n))\n")
        docker("exec", "-i", current.name, "sh", "-c", "cat > /tmp/schrijf.py", stdin=writer)
        docker("exec", "-d", current.name, "python", "/tmp/schrijf.py")
        rounds = ""
        for _ in range(60):
            time.sleep(0.5)
            rounds = docker("exec", current.name, "cat", "/tmp/crash.txt", check=False).stdout.strip()
            if rounds.isdigit() and int(rounds) >= 5:
                break
        expect(rounds.isdigit(), "Het opslaan in de proef komt niet op gang")
        docker("kill", "-s", "KILL", current.name)
        current.start()
        c.base = f"http://127.0.0.1:{current.port}"  # nieuwe poort op de host; het cookie blijft
        current.wait_healthz()
        check = docker("exec", current.name, "python", "-c",
                       "import sqlite3; c = sqlite3.connect('/data/spots.db'); "
                       "print(c.execute('PRAGMA integrity_check').fetchone()[0])").stdout.strip()
        expect(check == "ok", f"integrity_check na kill -9: {check}")
        status, st, _ = c.call("GET", "/api/status")
        expect(status == 200 and st.get("total", 0) >= total + 500 * (int(rounds) + 1),
               f"Na kill -9: HTTP {status}, {st.get('total')} spots (verwacht minstens {total} + {rounds} rondes)")
        print(f"  {int(rounds) + 1} rondes opgeslagen voor kill -9, database in orde")
        current.stop()
        current.remove()

        step("een /data waarin niet geschreven kan worden: duidelijke melding")
        current = Container(a.image, f"sv-rechten-{run_id}", volume, ["--user", "1234:1234", "--restart", "no"])
        made.append(current)
        docker("run", "--name", current.name, *HARDENED, "-v", f"{volume}:/data", "--user", "1234:1234",
               "-e", "PUID=1026", "-e", "PGID=100", a.image, check=False, timeout=60)
        code = int(docker("inspect", "-f", "{{.State.ExitCode}}", current.name).stdout.strip())
        expect(code == 1 and "chown" in current.logs(), f"Code {code}, log: {current.logs()}")
        # Sinds 10.1: het log zegt als wie de container draait, en dat PUID en PGID niets doen
        expect("1234:1234" in current.logs() and "PGID, PUID" in current.logs() and "--user 1026:100" in current.logs(),
               f"Geen uitleg over PUID en PGID in het log: {current.logs()}")

        step("bestanden in /data van een andere gebruiker (sinds 9.5): melding met het bestand en chown")
        # De map zelf voor iedereen schrijfbaar maken; de database erin blijft van gebruiker 1000. Zo ziet /data
        # eruit als de container eerst als de ene en daarna als een andere gebruiker draait.
        docker("run", "--rm", "--user", "0:0", "--entrypoint", "/opt/venv/bin/python", "-v", f"{volume}:/data",
               a.image, "-c", "import os; os.chmod('/data', 0o777)")
        current = Container(a.image, f"sv-eigenaar-{run_id}", volume, ["--user", "1234:1234", "--restart", "no"])
        made.append(current)
        docker("run", "--name", current.name, *HARDENED, "-v", f"{volume}:/data", "--user", "1234:1234", a.image,
               check=False, timeout=60)
        code = int(docker("inspect", "-f", "{{.State.ExitCode}}", current.name).stdout.strip())
        expect(code == 1 and "spots.db" in current.logs() and "chown -R 1234:1234" in current.logs(),
               f"Code {code}, log: {current.logs()}")

        print("Alles in orde.")
        if a.summary:
            with open(a.summary, "a", encoding="utf-8") as f:
                f.write(f"Docker-image {a.version}: {parts}. Containertests geslaagd.\n")
        return 0
    except (Failed, OSError, urllib.error.URLError, subprocess.TimeoutExpired) as e:
        print(f"::error::{type(e).__name__}: {e}" if not isinstance(e, Failed) else f"::error::{e}")
        if current is not None:
            print("---- log van de container ----")
            print(current.logs())
        return 1
    finally:
        for ctr in made:
            ctr.remove()
        docker("volume", "rm", "-f", volume, check=False)


if __name__ == "__main__":
    sys.exit(main())
