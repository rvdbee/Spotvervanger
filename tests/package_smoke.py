"""Proefstart van het pakket voor Linux of macOS, met het echte start.sh en de meegeleverde Python.

    python tests/package_smoke.py run dist/Spotvervanger-<versie> [--expect-python 3.14.11] [--online]

Draait in GitHub Actions na het maken van een pakket (job 'package'), op elk platform. Wat de proefstart van de
Windows-zip in de workflow doet, staat hier: de demo starten met start.sh, een wijziging zonder en met CSRF-token,
blokkeren en instellingen (de SQLite van de meegeleverde Python), HTTPS met een zelfgemaakt certificaat en een
wachtwoord (Argon2id), het ophaalproces als apart proces, en netjes stoppen. Op een Mac ook: het pakket alsof het
met de browser is gedownload (macOS hangt er dan een kenmerk aan dat start.sh moet weghalen).

De andere opdrachten draaien met de Python uit het pakket zelf (met -I), ook in een container met een oude Linux:

    app/<versie>/python/bin/python3 -I tests/package_smoke.py parts    wat er meegeleverd wordt
    app/<versie>/python/bin/python3 -I tests/package_smoke.py spawn    het ophaalproces als apart proces
    app/<versie>/python/bin/python3 -I tests/package_smoke.py tls      een beveiligde verbinding met github.com

Geen pytest-bestand: het heeft het gebouwde pakket nodig.
"""
import argparse
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


# ---------- opdrachten voor de Python uit het pakket ----------
def parts() -> int:
    import pyexpat
    import sqlite3
    from importlib.metadata import distributions
    o = ssl.OPENSSL_VERSION.split()
    print(f"Python {sys.version.split()[0]}, OpenSSL {o[1]}, Expat {pyexpat.EXPAT_VERSION.split('_')[-1]}, "
          f"SQLite {sqlite3.sqlite_version}")
    print("Pakketten:", ", ".join(sorted(f"{d.metadata['Name']} {d.version}" for d in distributions())))
    return 0


def _work(q):
    import spotapp.app  # noqa: F401  alles wat het ophaalproces nodig heeft
    import spotapp.service  # noqa: F401
    q.put("ok")


def spawn() -> int:
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    p = ctx.Process(target=_work, args=(q,))
    p.start()
    print("apart proces:", q.get(timeout=120))
    p.join(60)
    return 0 if p.exitcode == 0 else 1


def tls() -> int:
    """Een beveiligde verbinding zoals de app die maakt (runtime.ssl_context): vindt de meegeleverde OpenSSL de
    certificaten van deze computer, en anders de app zelf?"""
    import platform
    import socket

    from spotapp import runtime
    print(f"{platform.platform()}, {' '.join(platform.libc_ver()) or 'geen glibc'}, pakket {runtime.platform_id()}")
    paths = ssl.get_default_verify_paths()
    found = [name for name in runtime.CA_FILES if os.path.isfile(name)]
    ctx = runtime.ssl_context()
    print(f"OpenSSL zoekt in {paths.openssl_cafile} en {paths.openssl_capath}; gevonden: {paths.cafile or 'geen bestand'}. "
          f"Lijsten op deze computer: {', '.join(found) or 'geen (dan de meegeleverde lijst)'}. "
          f"Pakket-Python: {runtime.bundled_python()}")
    for host in ("github.com", "api.github.com"):
        with socket.create_connection((host, 443), timeout=30) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            print(f"  {host}: {s.version()}, certificaat klopt")
    # Een verkeerde naam moet geweigerd worden: de controle staat echt aan
    try:
        with socket.create_connection(("github.com", 443), timeout=30) as raw, \
                ctx.wrap_socket(raw, server_hostname="example.org"):
            pass
    except ssl.SSLCertVerificationError:
        print("  verkeerde naam: geweigerd")
        return 0
    print("::error::Een certificaat voor een andere naam werd geaccepteerd")
    return 1


# ---------- de proefstart zelf ----------
def http(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None, insecure: bool = False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    ctx = None
    if insecure:  # het zelfgemaakte certificaat van de proefstart
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        return json.loads(r.read() or b"null")


def wait_for(check, what: str, timeout: float = 120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if check():
                return
        except (OSError, urllib.error.URLError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.5)
    raise AssertionError("Wachten duurde te lang: " + what)


class App:
    """start.sh met de gegeven opties, in een eigen procesgroep; stop() stuurt een stopsignaal en verwacht code 0."""

    def __init__(self, folder: Path, log: Path, *args: str):
        self.log = log
        with open(log, "wb") as out:
            self.proc = subprocess.Popen(["/bin/sh", str(folder / "start.sh"), *args], cwd=folder, stdout=out,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

    def output(self) -> str:
        return self.log.read_text(errors="replace")

    def stop(self):
        self.proc.send_signal(signal.SIGTERM)
        code = self.proc.wait(timeout=60)
        assert code == 0, f"start.sh stopte met code {code}:\n{self.output()}"
        assert "Traceback" not in self.output(), self.output()

    def kill(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass


def demo(folder: Path, tmp: Path):
    api = "http://127.0.0.1:8766/api"
    app = App(folder, tmp / "demo.log", "--demo", "--no-browser", "--data", str(tmp / "demo"), "--port", "8766")
    try:
        wait_for(lambda: http(api + "/status")["total"] > 0, "de app start met de meegeleverde Python")
        token = http(api + "/auth")["csrf"]
        js = {"Content-Type": "application/json"}
        try:
            http(api + "/blocked", "POST", {"name": "x"}, js)
            raise AssertionError("Een wijziging zonder CSRF-token werd niet geweigerd")
        except urllib.error.HTTPError as e:
            assert e.code == 403, e.code
        js["X-CSRF-Token"] = token
        r = http(api + "/blocked", "POST", {"name": "Duinvos"}, js)
        assert r["hidden"] >= 1, "Blokkeren werkt niet"
        s = http(api + "/settings")
        s["hide_new_posters"] = True
        http(api + "/settings", "POST", s, js)
        st = http(api + "/status")
        assert st["hidden"] >= r["hidden"], "Verbergen werkt niet"
        print(f"Proefstart: {st['total']} zichtbaar, {st['hidden']} verborgen")
        app.stop()
        out = app.output()
        assert "draait" in out or "running" in out, out  # de tekst komt meteen in beeld (python -u)
        print("Stopsignaal: netjes gestopt")
    except BaseException:
        print(app.output())
        raise
    finally:
        app.kill()


def https(folder: Path, tmp: Path):
    api = "https://127.0.0.1:8768/api"
    app = App(folder, tmp / "https.log", "--demo", "--no-browser", "--https", "--data", str(tmp / "demo-https"),
              "--port", "8768")
    try:
        wait_for(lambda: http(api + "/auth", insecure=True)["https_now"], "de app start met HTTPS")
        a = http(api + "/auth", insecure=True)
        print(f"HTTPS: certificaat {a['https_info']['fingerprint']}")
        r = http(api + "/auth/settings", "POST", {"password": "proefstart wachtwoord"},
                 {"Content-Type": "application/json", "X-CSRF-Token": a["csrf"]}, insecure=True)
        assert r["password"], "Wachtwoord instellen (Argon2id) werkt niet"
        app.stop()
    except BaseException:
        print(app.output())
        raise
    finally:
        app.kill()


def quarantine(folder: Path, tmp: Path, python_rel: Path):
    """macOS: het pakket alsof het met de browser is gedownload en in de Finder uitgepakt. Aan elk bestand hangt dan
    het kenmerk com.apple.quarantine; start.sh haalt het van de programmamap af voordat de Python start."""
    copy = tmp / "gedownload"
    shutil.copytree(folder, copy, symlinks=True)
    mark = f"0081;{int(time.time()):x};Safari;{str(uuid.uuid4()).upper()}"
    subprocess.run(["xattr", "-r", "-w", "com.apple.quarantine", mark, str(copy)], check=True)
    has = lambda p: subprocess.run(["xattr", "-p", "com.apple.quarantine", str(p)],  # noqa: E731
                                   capture_output=True).returncode == 0
    assert has(copy / python_rel) and has(copy / "start.sh")
    r = subprocess.run(["/bin/sh", str(copy / "start.sh"), "--selftest"], cwd="/", stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
    print(r.stdout.strip())
    assert r.returncode == 0 and " OK" in r.stdout, f"start.sh --selftest gaf code {r.returncode}"
    left = [str(p.relative_to(copy)) for p in (copy / "app").rglob("*") if has(p)]
    left += [name for name in ("start.sh", "start-demo.sh", "start.command") if has(copy / name)]
    assert not left, f"Het kenmerk hangt nog aan {len(left)} bestanden, zoals {left[:3]}"
    print("macOS: het kenmerk 'van internet gedownload' is van de programmamap af, de app start")


def run(args) -> int:
    folder = Path(args.folder).resolve()
    version = (folder / "app" / "current.txt").read_text().strip()
    python_rel = Path("app", version, "python", "bin", "python3")
    py = folder / python_rel
    me = str(Path(__file__).resolve())
    said = subprocess.run(["/bin/sh", str(folder / "start.sh"), "--selftest"], cwd="/", capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=300)
    assert said.returncode == 0 and f"Spotvervanger {version} OK" in said.stdout, said.stdout + said.stderr
    print(said.stdout.strip())
    listing = subprocess.run([str(py), "-I", me, "parts"], capture_output=True, text=True, check=True).stdout
    print(listing.strip())
    first = listing.splitlines()[0]
    if args.expect_python and not first.startswith(f"Python {args.expect_python},"):
        print(f"::error::In het pakket zit niet Python {args.expect_python}")
        return 1
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"components={first}\n")
    tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.mkdtemp()) / f"proefstart-{os.getpid()}"
    tmp.mkdir(parents=True)
    demo(folder, tmp)
    https(folder, tmp)
    subprocess.run([str(py), "-I", me, "spawn"], check=True, timeout=300)
    if args.online:
        subprocess.run([str(py), "-I", me, "tls"], check=True, timeout=300)
    if sys.platform == "darwin":
        quarantine(folder, tmp, python_rel)
    # De proefstart mag in het pakket zelf niets achterlaten behalve wat Python bij het laden bewaart (__pycache__)
    extra = sorted(p.name for p in folder.iterdir() if p.name not in
                   ("app", "start.sh", "start-demo.sh", "start.command", "README.md", "README.en.md", "LICENSE"))
    assert not extra, f"Onverwacht in de map van het pakket: {extra}"
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("folder")
    r.add_argument("--expect-python", default="")
    r.add_argument("--online", action="store_true", help="ook een beveiligde verbinding met github.com opzetten")
    for name in ("parts", "spawn", "tls"):
        sub.add_parser(name)
    args = ap.parse_args()
    return {"run": lambda: run(args), "parts": parts, "spawn": spawn, "tls": tls}[args.cmd]()


if __name__ == "__main__":
    sys.exit(main())
