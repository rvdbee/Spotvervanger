"""Bijwerken vanuit de app: nieuwe versies van GitHub halen en installeren.

Voor de Windows-zip (vanaf 9.0) en, sinds 10.0, voor het pakket voor Linux (x64 en ARM64) en macOS (Apple Silicon
en Intel). De app kiest zelf het pakket voor de computer waar hij op draait (PLATFORM) en weigert elk ander.

Opbouw van een installatie uit de zip (vanaf versie 9.0):

    Spotvervanger-<versie>\\
        start.bat             start app\\<versie uit current.txt>\\python\\python.exe -m spotapp
        data\\                instellingen, spots en cache: bijwerken komt hier niet aan
        app\\current.txt       de versie die start.bat start
        app\\previous.txt      de vorige versie, om op terug te vallen (die map blijft staan)
        app\\pending.txt       net geïnstalleerd en nog niet goed gestart
        app\\<versie>\\         python\\, spotapp\\ en VERSION: elke versie in een eigen map

Bijwerken: eerst Spotvervanger-<versie>-update.json ophalen en de handtekening daarin controleren
met de sleutel die hieronder vast in de app staat (UPDATE_KEYS). Dat ondertekende manifest noemt de
versie, de zip, de grootte en de SHA-256. Klopt de handtekening niet, of ontbreekt hij, dan wordt er
niets gedownload of uitgevoerd. Daarna de zip downloaden en tegen het manifest controleren, de
programmamap uitpakken naar app\\<nieuw>, die proefstarten (python -m spotapp --selftest),
current.txt omzetten en stoppen met RESTART_CODE: start.bat start dan de nieuwe versie. Er wordt
niets overschreven wat in gebruik is, dus Python en de pakketten gaan gewoon mee. Start de nieuwe
versie niet goed op, dan zet die zelf current.txt terug (zie __main__.py).

Het pakket voor Linux en macOS (Spotvervanger-<versie>-<platform>.tar.gz) heeft dezelfde opbouw, met start.sh in
plaats van start.bat en de Python in app/<versie>/python/bin/python3. Elk platform heeft een eigen ondertekend
manifest (Spotvervanger-<versie>-<platform>-update.json) met daarin ook het platform; dat van Windows houdt de
naam Spotvervanger-<versie>-update.json, zodat de updater van 9.x gewoon naar 10.0 kan.

De geheime helft van de sleutel staat alleen in GitHub (secret UPDATE_SIGNING_KEY); de workflow die een
versie uitbrengt, ondertekent het manifest (signed_manifest) en controleert het met deze code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import tarfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from . import runtime, signing
from .i18n import N_, fmt, tr

log = logging.getLogger("spotapp.update")

REPO = "rvdbee/Spotvervanger"
RELEASES = f"https://github.com/{REPO}/releases"
# Alleen voor de test op Windows (GitHub Actions): een nagebootste GitHub op 127.0.0.1
TEST_API = os.environ.get("SPOTAPP_UPDATE_API", "").rstrip("/")
API = TEST_API or f"https://api.github.com/repos/{REPO}"
RESTART_CODE = 75           # start.bat start dan opnieuw, met de versie uit app\current.txt
CHECK_EVERY = 24 * 3600     # automatisch controleren: bij het opstarten en daarna elke dag
MAX_ZIP = 300 << 20         # grootte van de download
MAX_UNPACKED = 1 << 30      # uitgepakt
MAX_FILES = 100_000         # aantal bestanden en mappen in een pakket (tar.gz)
MAX_ROOT_FILE = 4 << 20     # een los bestand uit de bovenste map (README, LICENSE)
MAX_MANIFEST = 64 << 10     # Spotvervanger-<versie>-update.json
# Het pakket dat bij deze computer hoort (zie runtime.PLATFORMS); "" als er geen is (dan alleen de broncode)
PLATFORM = runtime.platform_id()
# Publieke sleutel(s) waarmee nieuwe versies ondertekend zijn: RSA van 3072 bits, PKCS#1 v1.5 met SHA-256.
# Wisselen van sleutel: eerst een versie uitbrengen (ondertekend met de oude) die beide sleutels kent.
UPDATE_KEYS = (
    "uhhP8x3UC6JjYL/sdn7ZCZFrnGtzzMdaUiSH2umPlkIhpK4iphduwvdSSKBpBxiQms47k2Grt1KSpnSL3fgdn/DncTnxt9ha55j/230MC9g/sztfyy78Uw4nCbxW5eQP8DoXLIKEULrgAHjTr2+zIsmjFu0MiFh6RitUiJ+xpwfp6xFbzurZ07kHR2VW1Jzwb8L57ay0xUY0tMZYyLk1dAn0oiW0dJB9IeKiXmbwzW3KsRuu3ISpNAEe48JHcNwMFw2R4+0SrvtVU96cNHQ1HTFtiqgm84kXGt2eEjX+ceISYqrIaVU5Liv+/iyusYZFTZSYi+vPBKWLAjjICsyEG4d73sXukgl+xobaZYPU3Vdv0dHZamC4421oyFiBc0CulnwNqYhiErVr+0m1Jao7LtXEJ4nk9x5y+mqBgp+/bKsxfq50LShDul/yR6jVRfhD+XMuyDebd44lt78PDzQ2f86rlhtRCOQZnewBqPpBaIL8oiiSmSQnckej6F6/bIg1",
)
UPDATE_E = 65537
WORK = ".download"          # tijdelijke map in app\
# start.bat en start.sh blijven staan (eigen aanpassingen)
ROOT_FILES = ("README.md", "README.en.md", "LICENSE", "spotvervanger.ico")
# Meldingen bij een stabiele versie (vanaf 9.1), ondertekend in het manifest. De waarden komen uit
# update-notice.json in de repository (zie notice_fields en de workflow):
#   security_below  wie een oudere versie heeft, krijgt bij het opstarten een pop-up "belangrijke
#                   beveiligingsupdate" (Nu bijwerken / Later herinneren, dan 24 uur niet). Blijft staan bij
#                   latere versies, tot iedereen erboven zit. Alleen voor echte risico's.
#   major           een grote nieuwe versie (bijv. 10.0): één keer een rustige pop-up "wat is er nieuw".
# Nooit voor een bètaversie: alleen het manifest van de nieuwste stabiele versie telt.
NOTICE_FILE = "update-notice.json"
NOTICE_KEYS = ("security_below", "major")
SNOOZE = 24 * 3600

_VER = re.compile(r"(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?")


def parse_version(text) -> tuple | None:
    """'9.0b1' -> ((9,), 1, 1). Hoger is nieuwer; a, b en rc (bèta's) komen vóór de echte versie."""
    m = _VER.fullmatch(re.sub(r"^[vV]", "", str(text or "").strip()))
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:  # 9.0 is hetzelfde als 9
        nums.pop()
    return tuple(nums), {"a": 0, "b": 1, "rc": 2}.get(m.group(2), 3), int(m.group(3) or 0)


def is_beta(version: str) -> bool:
    v = parse_version(version)
    return bool(v) and v[1] < 3


def app_version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _platform(platform: str | None) -> str:
    """Het platform voor de namen hieronder. Zonder eigen pakket (broncode op een ander soort computer) die van
    Windows: dan zie je in de app nog wel dát er een nieuwe versie is."""
    return platform or PLATFORM or "windows-x64"


def is_windows(platform: str | None = None) -> bool:
    return _platform(platform).startswith("windows")


def python_rel(platform: str | None = None) -> tuple:
    """Waar de meegeleverde Python staat binnen app/<versie>."""
    return ("python", "python.exe") if is_windows(platform) else ("python", "bin", "python3")


def python_args(platform: str | None = None) -> tuple:
    """Opties voor de meegeleverde Python. Onder Linux en macOS -I: los van PYTHONPATH en dergelijke uit de omgeving
    en van de map waarin je staat (onder Windows regelt python3xx._pth dat)."""
    return () if is_windows(platform) else ("-I",)


def asset_name(version: str, platform: str | None = None) -> str:
    """Het pakket van een versie voor een platform, zoals het onder Releases staat."""
    platform = _platform(platform)
    if is_windows(platform):  # deze naam verwacht de updater van 9.x
        return f"Spotvervanger-{version}-windows.zip"
    return f"Spotvervanger-{version}-{platform}.tar.gz"


class UpdateError(Exception):
    """Fout met een Nederlandse tekst die pas in de API vertaald wordt (zie i18n.fmt)."""

    def __init__(self, text: str, **values):
        super().__init__(text)
        self.text, self.values = text, values

    def __str__(self):
        return fmt(self.text, self.values)


@dataclass
class Layout:
    app: Path       # de map app
    version: str    # de versie (map) waar deze code uit draait

    @property
    def root(self) -> Path:
        return self.app.parent

    def python(self, version: str) -> Path:
        return (self.app / version).joinpath(*python_rel())

    def read(self, name: str) -> str:
        try:
            return (self.app / name).read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def write(self, name: str, text: str):
        _put(self.app / name, text.encode("utf-8"))

    def remove(self, name: str):
        try:
            (self.app / name).unlink()
        except FileNotFoundError:
            pass


def layout(here: Path | None = None) -> Layout | None:
    """De installatie waar deze code in draait (Windows-zip, of het pakket voor Linux of macOS), of None:
    broncode, of een zip van voor versie 9.0."""
    vdir = here or Path(__file__).resolve().parent.parent
    app = vdir.parent
    if app.name.lower() != "app" or not (app / "current.txt").is_file() or not parse_version(vdir.name):
        return None
    lay = Layout(app, vdir.name)
    return lay if lay.python(vdir.name).is_file() else None


def _put(path: Path, data: bytes):
    """Bestand in één keer vervangen (nooit half geschreven). Een virusscanner kan een bestand even
    vasthouden; dan nog een paar keer proberen."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.25)


# --- GitHub ---
def _client(timeout: float):
    import httpx
    # De certificaten van de computer zelf (net als bij de Usenet-server), niet een eigen lijst
    ctx = runtime.ssl_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return httpx.Client(timeout=timeout, follow_redirects=True, verify=ctx,
                        headers={"User-Agent": f"Spotvervanger/{app_version() or '?'}"})


def fetch_releases() -> list:
    with _client(20) as c:
        r = c.get(f"{API}/releases", params={"per_page": 30},
                  headers={"Accept": "application/vnd.github+json"})
    if r.status_code in (403, 429):
        raise UpdateError(N_("GitHub weigert even (te vaak gevraagd), probeer het later nog eens"))
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise UpdateError(N_("Onverwacht antwoord van GitHub"))
    return data


def manifest_name(version: str, platform: str | None = None) -> str:
    """Het ondertekende manifest bij het pakket van een platform. Dat van Windows houdt de naam van 9.x."""
    platform = _platform(platform)
    if is_windows(platform):
        return f"Spotvervanger-{version}-update.json"
    return f"Spotvervanger-{version}-{platform}-update.json"


def choose(releases: list, current: str, beta: bool) -> dict | None:
    """De nieuwste versie boven 'current' met een pakket voor deze computer en een ondertekend manifest; bèta's
    alleen als 'beta'. Een versie zonder manifest kan deze app toch niet installeren, dus die wordt niet
    aangeboden. Zo krijgt een Mac of Linux-pc nooit een versie aangeboden waar zijn pakket niet bij zit."""
    cur = parse_version(current)
    if not cur:
        return None
    best = None
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        ver = re.sub(r"^[vV]", "", str(rel.get("tag_name") or ""))
        v = parse_version(ver)
        if not v or v <= cur or ((rel.get("prerelease") or v[1] < 3) and not beta):
            continue
        assets = {a.get("name"): a for a in rel.get("assets") or [] if isinstance(a, dict)}
        asset, signed = assets.get(asset_name(ver)), assets.get(manifest_name(ver))
        if asset and signed and (best is None or v > best[0]):
            best = (v, ver, rel, asset, signed)
    if best is None:
        return None
    _, ver, rel, asset, signed = best
    digest = str(asset.get("digest") or "")
    url = str(rel.get("html_url") or "")
    return {
        "version": ver,
        "beta": bool(rel.get("prerelease")) or is_beta(ver),
        "url": url if url.startswith("https://") else f"{RELEASES}/tag/v{ver}",
        "published": str(rel.get("published_at") or ""),
        "size": int(asset.get("size") or 0),
        "download": str(asset.get("browser_download_url") or ""),
        "sha256": digest[7:].lower() if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) else "",
        "manifest": str(signed.get("browser_download_url") or ""),
    }


def _trusted(url: str) -> bool:
    if url.startswith(f"https://github.com/{REPO}/releases/download/"):
        return True
    if TEST_API:  # test: alles van dezelfde (nagebootste) server
        a, b = urlsplit(TEST_API), urlsplit(url)
        return (a.scheme, a.netloc) == (b.scheme, b.netloc)
    return False


def signed_manifest(key: dict, version: str, zpath: Path, platform: str | None = None, **extra) -> bytes:
    """Het manifest bij een pakket (zie manifest_name): als tekst, met de handtekening erover. Sinds 10.0 staat het
    platform erin. Voor de workflow die een versie uitbrengt (met de geheime sleutel) en voor de tests."""
    data = zpath.read_bytes()
    manifest = json.dumps({"app": "Spotvervanger", "version": version, "platform": _platform(platform),
                           "file": zpath.name, "size": len(data),
                           "sha256": hashlib.sha256(data).hexdigest(), **extra}, separators=(",", ":"))
    sig = signing.sign(key, manifest.encode("utf-8"), "sha256")
    return json.dumps({"manifest": manifest, "signature": base64.b64encode(sig).decode("ascii")},
                      indent=1).encode("utf-8") + b"\n"


def check_manifest(raw: bytes, version: str, platform: str | None = None) -> dict:
    """Controleert het ondertekende manifest en geeft het terug (version, platform, file, size, sha256).
    UpdateError als de handtekening niet klopt met een sleutel uit UPDATE_KEYS, of als het manifest bij een andere
    versie, een ander platform (besturingssysteem of processor) of een ander bestand hoort."""
    platform = _platform(platform)
    unreadable = UpdateError(N_("Het handtekeningbestand van versie {v} is onleesbaar, er is niets geïnstalleerd"),
                             v=version)
    if len(raw) > MAX_MANIFEST:
        raise unreadable
    try:
        outer = json.loads(raw.decode("utf-8"))
        text, sig = outer["manifest"], base64.b64decode(outer["signature"], validate=True)
        data = text.encode("utf-8")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise unreadable from None
    if not any(signing.verify(int.from_bytes(base64.b64decode(k), "big"), UPDATE_E, data, sig, "sha256")
               for k in UPDATE_KEYS):
        raise UpdateError(N_("De handtekening van versie {v} klopt niet, er is niets geïnstalleerd"), v=version)
    try:
        m = json.loads(text)
    except (ValueError, RecursionError):
        m = None
    if not (isinstance(m, dict) and m.get("app") == "Spotvervanger" and m.get("version") == version
            and m.get("platform") == platform and m.get("file") == asset_name(version, platform)
            and type(m.get("size")) is int and 0 < m["size"] <= MAX_ZIP
            and isinstance(m.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", m["sha256"])):
        raise UpdateError(N_("De ondertekende gegevens horen niet bij versie {v}, er is niets geïnstalleerd"),
                          v=version)
    return m


def notice_fields(data, version: str) -> dict:
    """De meldingen uit update-notice.json voor het manifest van 'version' (voor de workflow). Alleen stabiele
    versienummers die niet nieuwer zijn dan 'version'; leeg = geen melding. ValueError bij een fout."""
    if not isinstance(data, dict) or set(data) - set(NOTICE_KEYS):
        raise ValueError(f"{NOTICE_FILE}: alleen {', '.join(NOTICE_KEYS)} toegestaan")
    out, top = {}, parse_version(version)
    for k in NOTICE_KEYS:
        v = str(data.get(k) or "").strip()
        if not v:
            continue
        pv = parse_version(v)
        if not pv or pv[1] < 3 or v != re.sub(r"^[vV]", "", v):
            raise ValueError(f"{NOTICE_FILE}: {k} moet een stabiele versie zijn, zoals 9.1.1 (niet {v!r})")
        if top and pv > top:
            raise ValueError(f"{NOTICE_FILE}: {k} = {v} is nieuwer dan deze versie ({version})")
        out[k] = v
    return out


def notices_for(m: dict, current: str, stable: dict) -> dict:
    """Welke meldingen het manifest 'm' van de nieuwste stabiele versie 'stable' geeft voor 'current'."""
    cur, top, out = parse_version(current), parse_version(stable["version"]), {}
    if not cur or not top:
        return out
    for k in NOTICE_KEYS:
        v = m.get(k)
        pv = parse_version(v) if isinstance(v, str) else None
        if pv and pv[1] == 3 and cur < pv <= top:
            kind = "security" if k == "security_below" else "major"
            out[kind] = {"kind": kind, "version": stable["version"], "target": v, "url": f"{RELEASES}/tag/v{v}"}
    return out


def fetch_manifest(cand: dict) -> dict:
    """Haalt het ondertekende manifest van een versie op en controleert het (zie check_manifest)."""
    url, ver = cand.get("manifest") or "", cand["version"]
    if not url:
        raise UpdateError(N_("Versie {v} is niet ondertekend, er is niets geïnstalleerd"), v=ver)
    if not _trusted(url):
        raise UpdateError(N_("Downloadadres niet vertrouwd: {url}"), url=url)
    raw = b""
    with _client(30) as c, c.stream("GET", url) as r:
        if r.status_code != 200:
            raise UpdateError(N_("Het handtekeningbestand van versie {v} kon niet worden opgehaald (HTTP {status}), "
                                 "er is niets geïnstalleerd"), v=ver, status=r.status_code)
        for chunk in r.iter_bytes(1 << 14):
            raw += chunk
            if len(raw) > MAX_MANIFEST:
                break
    return check_manifest(raw, ver)


def download(cand: dict, dest: Path, progress=lambda done, total: None) -> None:
    url, size, want = cand["download"], cand["size"], cand["sha256"]
    if not _trusted(url):
        raise UpdateError(N_("Downloadadres niet vertrouwd: {url}"), url=url)
    if not want:
        raise UpdateError(N_("GitHub vermeldt geen controlegetal (SHA-256) bij dit bestand"))
    if not 0 < size <= MAX_ZIP:
        raise UpdateError(N_("Onverwachte grootte van de download"))
    h, done = hashlib.sha256(), 0
    with _client(60) as c, c.stream("GET", url) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(1 << 16):
                done += len(chunk)
                if done > size:
                    raise UpdateError(N_("De download is groter dan verwacht"))
                h.update(chunk)
                f.write(chunk)
                progress(done, size)
    if done != size:
        raise UpdateError(N_("De download is onvolledig"))
    if h.hexdigest() != want:
        raise UpdateError(N_("Controlegetal (SHA-256) klopt niet, de download wordt niet gebruikt"))


def _parts(rel: str, name: str, text: str = N_("Ongeldig pad in de zip: {name}")) -> tuple:
    """De stukken van een pad binnen de programmamap. Een pad dat erbuiten wijst: geweigerd."""
    parts = PurePosixPath(rel).parts
    if not parts or rel.startswith("/") or "\\" in rel or ":" in rel or any(p in (".", "..") for p in parts):
        raise UpdateError(text, name=name)
    return parts


def extract(zpath: Path, version: str, target: Path, platform: str | None = None) -> dict[str, bytes]:
    """Pakt Spotvervanger-<versie>/app/<versie>/ uit naar target. Geeft de losse bestanden uit de
    bovenste map van het pakket terug (README's, LICENSE). Paden die buiten de map wijzen: geweigerd."""
    if is_windows(platform):
        return _extract_zip(zpath, version, target, platform)
    return _extract_tar(zpath, version, target, platform)


def _extract_zip(zpath: Path, version: str, target: Path, platform: str | None) -> dict[str, bytes]:
    top = f"Spotvervanger-{version}/"
    prefix = f"{top}app/{version}/"
    with zipfile.ZipFile(zpath) as z:
        infos = z.infolist()
        names = {i.filename for i in infos}
        if prefix + "/".join(python_rel(platform)) not in names or prefix + "spotapp/__main__.py" not in names:
            raise UpdateError(N_("De zip bevat geen programmamap voor versie {v}"), v=version)
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise UpdateError(N_("Onverwachte grootte van de download"))
        target.mkdir(parents=True)
        for info in infos:
            if info.is_dir() or not info.filename.startswith(prefix):
                continue
            dest = target.joinpath(*_parts(info.filename[len(prefix):], info.filename))
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        return {n: z.read(top + n) for n in ROOT_FILES if top + n in names}


def _tar_members(t: tarfile.TarFile, version: str):
    """Loopt een pakket (tar.gz) door en geeft per onderdeel (info, stukken van het pad binnen de programmamap of
    None). Alles wat geen gewoon bestand of gewone map is (een symlink, een harde link, een apparaat) wordt
    geweigerd, waar het ook staat: zo kan een pakket nooit buiten zijn eigen map schrijven. Ook geweigerd: een pad
    dat buiten de map wijst, te veel onderdelen, en meer uitgepakte gegevens dan MAX_UNPACKED."""
    prefix = f"Spotvervanger-{version}/app/{version}/"
    count = total = 0
    for info in t:
        count += 1
        total += max(0, info.size)
        if count > MAX_FILES or total > MAX_UNPACKED:
            raise UpdateError(N_("Onverwachte grootte van de download"))
        if not (info.isreg() or info.isdir()):
            raise UpdateError(N_("Het pakket bevat iets anders dan gewone bestanden en mappen: {name}"),
                              name=info.name)
        name = info.name.rstrip("/") if info.isdir() else info.name
        inside = name.startswith(prefix) and len(name) > len(prefix)
        yield info, (_parts(name[len(prefix):], info.name, N_("Ongeldig pad in het pakket: {name}"))
                     if inside else None)


def _extract_tar(zpath: Path, version: str, target: Path, platform: str | None) -> dict[str, bytes]:
    top = f"Spotvervanger-{version}/"
    need = {python_rel(platform), ("spotapp", "__main__.py")}
    # Eerst het hele pakket nakijken; pas als alles klopt, komt er iets op schijf
    with tarfile.open(zpath, "r:gz") as t:
        for info, parts in _tar_members(t, version):
            if parts and info.isreg():
                need.discard(parts)
    if need:
        raise UpdateError(N_("Het pakket bevat geen programmamap voor versie {v}"), v=version)
    root: dict[str, bytes] = {}
    target.mkdir(parents=True)
    with tarfile.open(zpath, "r:gz") as t:
        for info, parts in _tar_members(t, version):
            if parts is None:
                if info.isreg() and info.name in {top + n for n in ROOT_FILES} and info.size <= MAX_ROOT_FILE:
                    root[info.name[len(top):]] = t.extractfile(info).read()
                continue
            dest = target.joinpath(*parts)
            if info.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with t.extractfile(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            # Alleen 'uitvoerbaar of niet' komt uit het pakket; eigenaar, setuid en dergelijke nooit
            os.chmod(dest, 0o755 if info.mode & 0o100 else 0o644)
    return root


def selftest(folder: Path, version: str) -> None:
    """Start de nieuwe versie één keer met --selftest (laadt alles, raakt geen gegevens aan)."""
    from .wintray import CHILD_ENV
    env = {k: v for k, v in os.environ.items() if k != CHILD_ENV}  # de proefstart draait nooit als systeemvak-app
    try:
        r = subprocess.run([str(folder.joinpath(*python_rel())), *python_args(), "-m", "spotapp", "--selftest"],
                           cwd=folder, env=env, capture_output=True, text=True, errors="replace", timeout=180,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        raise UpdateError(N_("Proefstart van de nieuwe versie mislukt: {err}"), err=str(e))
    if r.returncode != 0 or f"Spotvervanger {version} OK" not in r.stdout:
        lines = (r.stdout + "\n" + r.stderr).strip().splitlines()
        raise UpdateError(N_("Proefstart van de nieuwe versie mislukt: {err}"),
                          err=(lines[-1] if lines else f"code {r.returncode}")[:300])


def selftest_main() -> int:
    """python -m spotapp --selftest: kan deze versie (met zijn eigen Python) alles laden?"""
    import sqlite3

    from . import app, auth, service, tlscert  # noqa: F401  alles wat de app en het ophaalproces nodig hebben
    sqlite3.connect(":memory:").execute("SELECT 1").fetchone()
    runtime.ssl_context()
    auth.selftest()  # Argon2 (wachtwoord van de app) werkt met deze Python
    print(f"Spotvervanger {app_version()} OK")
    return 0


# --- versies wisselen ---
def switch(lay: Layout, new: str):
    """Vanaf de volgende start draait 'new'; de huidige wordt de vorige."""
    lay.write("previous.txt", lay.version)
    lay.write("pending.txt", new)
    lay.write("restart.txt", "update")
    lay.write("current.txt", new)  # dit is het moment waarop het omgaat


def revert(lay: Layout, error: str) -> bool:
    """Deze (net geïnstalleerde) versie start niet: terug naar de vorige. False als dat niet kan."""
    prev = lay.read("previous.txt")
    if not prev or prev.lower() == lay.version.lower() or not lay.python(prev).is_file():
        return False
    lay.write("update-failed.txt", json.dumps({"version": lay.version, "error": error[:500]}))
    lay.write("restart.txt", "revert")
    lay.write("current.txt", prev)
    lay.remove("previous.txt")  # de mislukte versie wordt bij de volgende goede start opgeruimd
    lay.remove("pending.txt")
    return True


def started(lay: Layout):
    """Deze versie draait goed: niet meer terugvallen, en oude versies opruimen."""
    if lay.read("current.txt").lower() != lay.version.lower():
        return  # intussen omgeschakeld (bijwerken of terug): dat is voor de volgende versie
    if lay.read("pending.txt").lower() == lay.version.lower():
        lay.remove("pending.txt")
    cleanup(lay)


def cleanup(lay: Layout):
    """Alleen de huidige en de vorige versie bewaren. Een map waar nog iets uit draait (bijv. een
    tweede Spotvervanger) laat Windows niet hernoemen; die blijft dan nog even staan."""
    keep = {lay.version.lower(), lay.read("previous.txt").lower()}
    dirs = [d for d in lay.app.iterdir() if d.is_dir() and d.name.lower() not in keep]
    for d in dirs:  # eerst wat een vorige keer niet helemaal weg kon
        if d.name.lower().endswith(".weg"):
            shutil.rmtree(d, ignore_errors=True)
    for d in dirs:
        name = d.name.lower()
        if name.endswith(".weg") or not (parse_version(d.name) or name == WORK):
            continue
        gone = d.with_name(d.name + ".weg")
        if gone.exists():
            continue
        try:
            os.replace(d, gone)
        except OSError:
            continue
        shutil.rmtree(gone, ignore_errors=True)


class Updater:
    """Houdt bij of er een nieuwe versie is en installeert die op verzoek (in de achtergrond)."""

    def __init__(self, db, lay: Layout | None = None, version: str | None = None):
        self.db, self.lay = db, lay
        self.version = version or app_version()
        self.lock = threading.Lock()
        self.latest: dict | None = None
        self.checked = 0
        self.error: tuple | None = None     # (tekst, waarden) van de laatste controle of installatie
        self.phase = ""                     # "", "download", "test", "restart"
        self.progress = 0
        self.failed: dict | None = None     # een mislukte poging, gemeld door de versie die niet startte
        self.updated_from = ""              # net bijgewerkt vanaf deze versie (zie __main__.py)
        self.notices: dict = {}             # pop-ups bij de nieuwste stabiele versie (zie notices_for)
        self.restart = None                 # stopt de server met RESTART_CODE (zie __main__.py)
        self._stop = threading.Event()
        self._busy = threading.Lock()       # installeren en opruimen niet tegelijk
        if lay:
            raw = lay.read("update-failed.txt")
            lay.remove("update-failed.txt")
            try:
                self.failed = json.loads(raw) if raw else None
            except ValueError:
                self.failed = None

    def mark_started(self):
        """Deze versie draait (de server luistert): niet meer terugvallen, oude versies opruimen."""
        if self.lay:
            with self._busy:
                started(self.lay)

    def beta(self) -> bool:
        """Bèta's: als je dat aanzet, of als je er al een gebruikt."""
        return bool(self.db.settings().get("update_beta")) or is_beta(self.version)

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="update-check").start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if self._stop.wait(5):  # eerst rustig opstarten
            return
        while True:
            try:
                if self.db.settings().get("update_check", True):
                    self.check()
            except Exception:
                log.exception("Controleren op updates")
            if self._stop.wait(CHECK_EVERY):
                return

    def check(self) -> dict | None:
        notices = None
        try:
            releases = fetch_releases()
            cand, err = choose(releases, self.version, self.beta()), None
            notices = self._notices(releases)
        except UpdateError as e:
            cand, err = None, (e.text, e.values)
        except Exception as e:  # noqa: BLE001 - wat er ook misgaat: melden, de app draait door
            cand, err = None, (N_("GitHub is niet bereikbaar: {err}"), {"err": str(e)})
        with self.lock:
            self.checked = int(time.time())
            self.error = err
            if err is None:
                self.latest = cand
            if notices is not None:
                self.notices = notices
        if err:
            log.warning(fmt(*err))
        elif cand:
            log.info(tr("Nieuwe versie beschikbaar: {v} (zie rechtsboven in de app)", v=cand["version"]))
        return cand

    def _notices(self, releases: list) -> dict:
        """Pop-ups uit het ondertekende manifest van de nieuwste stabiele versie (nooit van een bèta)."""
        stable = choose(releases, self.version, beta=False)
        if not stable:
            return {}
        try:
            return notices_for(fetch_manifest(stable), self.version, stable)
        except Exception as e:  # noqa: BLE001 - dan geen pop-up; de gewone melding rechtsboven blijft
            log.warning(tr("Meldingen bij versie {v} niet gelezen: {err}", v=stable["version"], err=str(e)))
            return {}

    def notice(self) -> dict | None:
        """De pop-up die nu getoond moet worden: eerst een beveiligingsupdate (tenzij 'later' gekozen, dan 24 uur
        niet), anders een grote nieuwe versie (één keer)."""
        with self.lock:
            notices = dict(self.notices)
        sec, major = notices.get("security"), notices.get("major")
        if sec:
            snooze = self.db.runtime_get("notice_snooze") or {}
            if not (isinstance(snooze, dict) and snooze.get("target") == sec["target"]
                    and time.time() < float(snooze.get("until") or 0)):
                return sec
        if major and self.db.runtime_get("notice_major_seen") != major["target"]:
            return major
        return None

    def dismiss(self, kind: str):
        """'Later herinneren' bij een beveiligingsupdate (24 uur), of de pop-up van een grote versie is gezien."""
        with self.lock:
            n = self.notices.get(kind)
        if not n:
            return
        if kind == "security":
            self.db.runtime_set("notice_snooze", {"target": n["target"], "until": int(time.time()) + SNOOZE})
        else:
            self.db.runtime_set("notice_major_seen", n["target"])

    def previous(self) -> str:
        """De vorige versie, als die er nog staat en ouder is (anders is het geen 'terug')."""
        if not self.lay:
            return ""
        prev = self.lay.read("previous.txt")
        pv, cv = parse_version(prev), parse_version(self.lay.version)
        if not pv or not cv or pv >= cv or not self.lay.python(prev).is_file():
            return ""
        return prev

    def _blocked(self, local: bool) -> tuple | None:
        """Waarom installeren hier niet kan (tekst, waarden), of None."""
        if runtime.docker():  # het image is de installatie: een nieuwe versie is een nieuwe image
            return N_("In Docker werk je Spotvervanger bij met de nieuwe image: docker compose pull en daarna "
                      "docker compose up -d. Je gegevens in /data blijven staan."), {}
        if not self.lay:
            return N_("Automatisch bijwerken kan alleen met het pakket van GitHub: de Windows-zip (versie 9.0 of "
                      "nieuwer) of het pakket voor Linux of macOS. Download de nieuwe versie via GitHub."), {}
        if not local:
            # Sinds 9.6 ook vanaf je telefoon of een andere pc, maar alleen na inloggen met een wachtwoord (app.py)
            return N_("Bijwerken kan alleen op de pc waar Spotvervanger draait (via 127.0.0.1), of vanaf je "
                      "telefoon of een andere pc als je met een wachtwoord bent ingelogd (Instellingen > "
                      "Beveiliging)."), {}
        return None

    def info(self, local: bool, back: bool | None = None) -> dict:
        """local: mag dit verzoek installeren (pc zelf, of sinds 9.6 ingelogd met een wachtwoord). back: mag het
        terugzetten naar de vorige versie (alleen op de pc zelf; standaard gelijk aan local)."""
        with self.lock:
            latest = dict(self.latest) if self.latest else None
            error, phase, progress, checked = self.error, self.phase, self.progress, self.checked
        blocked = self._blocked(local)
        back = local if back is None else back
        return {
            "version": self.version,
            "latest": latest and {k: latest[k] for k in ("version", "beta", "url", "published", "size")},
            "checked": checked,
            "error": fmt(*error) if error else "",
            "phase": phase,
            "progress": progress,
            "can_install": blocked is None,
            "reason": fmt(*blocked) if blocked else "",
            "previous": self.previous() if blocked is None and back else "",
            "failed": self.failed and {"version": str(self.failed.get("version", "")),
                                       "error": str(self.failed.get("error", ""))},
            "updated_from": self.updated_from,
        }

    def brief(self) -> dict:
        """Klein deel voor /api/status (elke paar seconden opgevraagd)."""
        with self.lock:
            out = {"version": self.version, "available": (self.latest or {}).get("version", ""),
                   "phase": self.phase, "progress": self.progress}
            any_notice = bool(self.notices)
        out["notice"] = self.notice() if any_notice else None
        return out

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def _restart(self):
        if self.restart:
            self.restart()

    def install(self, local: bool):
        blocked = self._blocked(local)
        if blocked:
            raise UpdateError(blocked[0], **blocked[1])
        with self.lock:
            if self.phase:
                raise UpdateError(N_("Bijwerken is al bezig"))
            if not self.latest:
                raise UpdateError(N_("Er is geen nieuwe versie"))
            cand = dict(self.latest)
            self.phase, self.progress, self.error = "download", 0, None
        threading.Thread(target=self._install, args=(cand,), daemon=True, name="update").start()

    def _install(self, cand: dict):
        with self._busy:
            self._install_now(cand)

    def _install_now(self, cand: dict):
        lay, ver = self.lay, cand["version"]
        work, target = lay.app / WORK, lay.app / ver
        made = False
        try:
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir()
            log.info(tr("Versie {v} downloaden...", v=ver))
            # Eerst de handtekening: zonder geldig ondertekend manifest wordt er niets gedownload of gestart.
            # Daarna telt alleen wat het manifest over de zip zegt (grootte en SHA-256).
            signed = fetch_manifest(cand)
            zpath = work / asset_name(ver)
            download({**cand, "size": signed["size"], "sha256": signed["sha256"]}, zpath,
                     lambda done, total: self._set(progress=int(done * 100 / total)))
            self._set(phase="test")
            if ver.lower() == lay.version.lower():
                raise UpdateError(N_("Versie {v} draait al"), v=ver)
            if target.exists():  # overblijfsel van een eerdere poging, of de versie waar je van terugviel
                shutil.rmtree(target)
            made = True
            root_files = extract(zpath, ver, target)
            selftest(target, ver)
            for name, data in root_files.items():
                try:
                    _put(lay.root / name, data)
                except OSError:
                    pass  # niet belangrijk
            switch(lay, ver)
            shutil.rmtree(work, ignore_errors=True)
            log.info(tr("Versie {v} staat klaar, Spotvervanger start opnieuw...", v=ver))
            self._set(phase="restart")
            self._restart()
        except Exception as e:  # noqa: BLE001 - wat er ook misgaat: melden en bij de huidige versie blijven
            err = (e.text, e.values) if isinstance(e, UpdateError) else (N_("Bijwerken mislukt: {err}"),
                                                                         {"err": str(e)})
            log.warning(tr("Bijwerken naar {v} mislukt: {err}", v=ver, err=fmt(*err)))
            if made and lay.read("current.txt").lower() != ver.lower():
                shutil.rmtree(target, ignore_errors=True)
            shutil.rmtree(work, ignore_errors=True)
            self._set(phase="", progress=0, error=err)

    def rollback(self, local: bool):
        blocked = self._blocked(local)
        if blocked:
            raise UpdateError(blocked[0], **blocked[1])
        with self.lock:
            if self.phase:
                raise UpdateError(N_("Bijwerken is al bezig"))
            prev = self.previous()
            if not prev:
                raise UpdateError(N_("Er is geen vorige versie"))
            self.phase = "restart"
        lay = self.lay
        try:
            lay.write("previous.txt", lay.version)  # zo kun je daarna weer vooruit (wordt dan als nieuwe versie aangeboden)
            lay.remove("pending.txt")
            lay.write("restart.txt", "rollback")
            lay.write("current.txt", prev)
        except OSError as e:
            self._set(phase="")
            raise UpdateError(N_("Bijwerken mislukt: {err}"), err=str(e))
        log.info(tr("Terug naar versie {v}, Spotvervanger start opnieuw...", v=prev))
        self._restart()
