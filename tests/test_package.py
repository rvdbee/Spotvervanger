"""De pakketten voor Linux en macOS (sinds 10.0): namen per platform, het uitpakken van een tar.gz en het bijwerken
ermee (spotapp/update.py). De Windows-zip: tests/test_update.py. De echte test met start.sh en de meegeleverde
Python draait per platform in GitHub Actions (tests/package_update.py)."""
import base64
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest

from spotapp import runtime, signing, update
from spotapp.db import DB
from spotapp.update import Layout, UpdateError, Updater

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("linux-x64", "linux-arm64", "macos-arm64", "macos-x64")
DL = "https://github.com/rvdbee/Spotvervanger/releases/download"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="rechten op bestanden bestaan zo niet onder Windows")


@pytest.fixture(params=PACKAGES)
def platform(request, monkeypatch):
    monkeypatch.setattr(update, "PLATFORM", request.param)
    return request.param


@pytest.fixture
def signer(monkeypatch):
    key = signing.generate_key(1024)
    monkeypatch.setattr(update, "UPDATE_KEYS", (base64.b64encode(key["n"].to_bytes(128, "big")).decode(),))
    return key


def test_names_per_platform(monkeypatch):
    """Windows houdt de namen die de updater van 9.x verwacht; de andere platformen hebben hun naam erin."""
    assert update.asset_name("10.0", "windows-x64") == "Spotvervanger-10.0-windows.zip"
    assert update.manifest_name("10.0", "windows-x64") == "Spotvervanger-10.0-update.json"
    names = {update.asset_name("10.0", "windows-x64"), update.manifest_name("10.0", "windows-x64")}
    for name in PACKAGES:
        assert update.asset_name("10.0", name) == f"Spotvervanger-10.0-{name}.tar.gz"
        assert update.manifest_name("10.0", name) == f"Spotvervanger-10.0-{name}-update.json"
        assert update.python_rel(name) == ("python", "bin", "python3") and update.python_args(name) == ("-I",)
        names |= {update.asset_name("10.0", name), update.manifest_name("10.0", name)}
    assert len(names) == 2 * len(runtime.PLATFORMS)  # geen twee platformen met hetzelfde bestand
    assert update.python_rel("windows-x64") == ("python", "python.exe") and update.python_args("windows-x64") == ()
    # Zonder eigen pakket (een ander soort computer, vanaf de broncode): de namen van Windows, zodat de app nog
    # wel meldt dat er een nieuwe versie is
    monkeypatch.setattr(update, "PLATFORM", "")
    assert update.asset_name("10.0") == "Spotvervanger-10.0-windows.zip"
    monkeypatch.setattr(update, "PLATFORM", "macos-x64")
    assert update.asset_name("10.0") == "Spotvervanger-10.0-macos-x64.tar.gz"
    assert update.PLATFORM in runtime.PLATFORMS


def _release(tag, platforms=runtime.PLATFORMS, prerelease=False):
    ver = tag.lstrip("v")
    assets = []
    for name in platforms:
        pkg, man = update.asset_name(ver, name), update.manifest_name(ver, name)
        assets += [{"name": pkg, "size": 1000 + len(name), "digest": "sha256:" + "ab" * 32,
                    "browser_download_url": f"{DL}/{tag}/{pkg}"},
                   {"name": man, "size": 900, "browser_download_url": f"{DL}/{tag}/{man}"}]
    return {"tag_name": tag, "prerelease": prerelease, "draft": False, "published_at": "2026-12-22T12:00:00Z",
            "html_url": f"https://github.com/rvdbee/Spotvervanger/releases/tag/{tag}", "assets": assets}


def test_choose_the_package_of_this_platform(platform):
    """Elke computer krijgt zijn eigen pakket aangeboden, en nooit een versie waar zijn pakket niet bij zit (zoals
    alles van voor 10.0, of een latere versie zonder Intel-Mac)."""
    rels = [_release("v10.0"), _release("v9.6.4", platforms=("windows-x64",)),
            _release("v10.1", platforms=tuple(p for p in runtime.PLATFORMS if p != platform))]
    best = update.choose(rels, "9.6.4", beta=False)
    assert best["version"] == "10.0"
    assert best["download"] == f"{DL}/v10.0/Spotvervanger-10.0-{platform}.tar.gz"
    assert best["manifest"] == f"{DL}/v10.0/Spotvervanger-10.0-{platform}-update.json"
    assert best["size"] == 1000 + len(platform)
    assert update.choose(rels, "10.0", beta=False) is None  # 10.1 heeft voor dit platform geen pakket
    assert update.choose([_release("v9.6.4", platforms=("windows-x64",))], "9.0", beta=False) is None


def test_windows_still_gets_the_zip(monkeypatch):
    monkeypatch.setattr(update, "PLATFORM", "windows-x64")
    best = update.choose([_release("v10.0")], "9.6.4", beta=False)
    assert best["download"] == f"{DL}/v10.0/Spotvervanger-10.0-windows.zip"
    assert best["manifest"] == f"{DL}/v10.0/Spotvervanger-10.0-update.json"


def _tar(version: str, extra: dict | None = None, members: list | None = None, python=True) -> bytes:
    """Een pakket zoals tools/build_package.py het maakt: Spotvervanger-<v>/app/<v>/... met de Python erin."""
    top, app = f"Spotvervanger-{version}/", f"Spotvervanger-{version}/app/{version}/"
    files = {app + "spotapp/__main__.py": (b"print('hoi')\n", 0o644), app + "VERSION": (version.encode(), 0o644),
             app + "python/lib/python3.14/os.py": (b"# os\n", 0o644),
             top + "start.sh": (b"#!/bin/sh\n", 0o755), top + "README.md": (b"# Nieuw\n", 0o644),
             top + "LICENSE": (b"MIT\n", 0o644), top + "app/current.txt": (version.encode(), 0o644)}
    if python:
        files[app + "python/bin/python3"] = (b"\x7fELF", 0o755)
    for name, value in (extra or {}).items():
        files[name] = value if isinstance(value, tuple) else (value, 0o644)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as t:
        for folder in (top, top + "app/", app, app + "spotapp/"):
            info = tarfile.TarInfo(folder.rstrip("/"))
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            t.addfile(info)
        for name, (data, mode) in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            t.addfile(info, io.BytesIO(data))
        for info in members or []:
            t.addfile(info, io.BytesIO(b"x" * info.size) if info.isreg() else None)
    return buf.getvalue()


def test_extract_only_the_program_folder(tmp_path, platform):
    zpath = tmp_path / "s.tar.gz"
    zpath.write_bytes(_tar("10.0b1"))
    target = tmp_path / "app" / "10.0b1"
    root = update.extract(zpath, "10.0b1", target)
    assert (target / "spotapp/__main__.py").read_bytes() == b"print('hoi')\n"
    assert (target / "VERSION").read_text() == "10.0b1" and (target / "python/bin/python3").read_bytes() == b"\x7fELF"
    assert root == {"README.md": b"# Nieuw\n", "LICENSE": b"MIT\n"}  # start.sh niet: die blijft zoals hij is
    assert not (tmp_path / "app" / "current.txt").exists() and not (tmp_path / "start.sh").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app", "s.tar.gz"]
    with pytest.raises(UpdateError, match="geen programmamap"):  # verkeerde versie in het pakket
        update.extract(zpath, "10.0b2", tmp_path / "x")
    zpath.write_bytes(_tar("10.0b1", python=False))  # zonder de Python (bijvoorbeeld het pakket van Windows)
    with pytest.raises(UpdateError, match="geen programmamap"):
        update.extract(zpath, "10.0b1", tmp_path / "y")
    assert not (tmp_path / "x").exists() and not (tmp_path / "y").exists()


@posix_only
def test_only_the_executable_bit_comes_from_the_package(tmp_path, platform):
    """Uit het pakket komt alleen 'uitvoerbaar of niet'. Setuid, schrijfbaar voor iedereen en de eigenaar nooit."""
    app = "Spotvervanger-10.0b1/app/10.0b1/"
    zpath = tmp_path / "s.tar.gz"
    zpath.write_bytes(_tar("10.0b1", {app + "python/bin/kwaad": (b"#!/bin/sh\n", 0o6777),
                                       app + "spotapp/open.py": (b"x = 1\n", 0o666),
                                       app + "spotapp/dicht.py": (b"x = 1\n", 0o000)}))
    target = tmp_path / "app" / "10.0b1"
    old = os.umask(0)
    try:
        update.extract(zpath, "10.0b1", target)
    finally:
        os.umask(old)
    mode = lambda name: stat.S_IMODE((target / name).stat().st_mode)  # noqa: E731
    assert mode("python/bin/python3") == 0o755 and mode("python/bin/kwaad") == 0o755
    assert mode("spotapp/__main__.py") == mode("spotapp/open.py") == mode("spotapp/dicht.py") == 0o644


def _member(name: str, kind: bytes = tarfile.REGTYPE, link: str = "", size: int = 0) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.linkname, info.size, info.mode = kind, link, size, 0o644
    return info


def test_extract_refuses_anything_that_could_write_elsewhere(tmp_path, platform):
    """Een pakket kan nooit buiten zijn eigen versiemap schrijven: geen paden naar buiten, en geen symlinks, harde
    links of apparaten (waar ze ook staan). Wordt er iets geweigerd, dan komt er niets op schijf."""
    top, app = "Spotvervanger-10.0b1/", "Spotvervanger-10.0b1/app/10.0b1/"
    zpath = tmp_path / "s.tar.gz"
    (tmp_path / "geheim.txt").write_text("geheim")
    n = 0
    for bad in ("../../buiten.txt", "a/../../buiten.txt", "c:/windows.txt", "a\\..\\b.txt", "..", "a/.."):
        n += 1
        zpath.write_bytes(_tar("10.0b1", {app + bad: b"!"}))
        with pytest.raises(UpdateError, match="Ongeldig pad"):
            update.extract(zpath, "10.0b1", tmp_path / f"t{n}")
        assert not (tmp_path / f"t{n}").exists()
    for bad in ("/abs.txt", "../buiten.txt", "Spotvervanger-10.0b1/../buiten.txt"):  # buiten de programmamap: genegeerd
        n += 1
        zpath.write_bytes(_tar("10.0b1", {bad: b"!"}))
        update.extract(zpath, "10.0b1", tmp_path / f"t{n}")
    assert not list(tmp_path.rglob("buiten.txt")) and not (tmp_path.parent / "buiten.txt").exists()
    assert not Path("/abs.txt").exists()
    links = (_member(app + "spotapp/link.py", tarfile.SYMTYPE, "../../../../geheim.txt"),
             _member(app + "python", tarfile.SYMTYPE, "/usr"),
             _member(app + "spotapp/hard.py", tarfile.LNKTYPE, app + "VERSION"),
             _member(top + "start.sh.lnk", tarfile.SYMTYPE, "/bin/sh"),   # ook buiten de programmamap
             _member(app + "pijp", tarfile.FIFOTYPE),
             _member(app + "apparaat", tarfile.CHRTYPE),
             _member(app + "blok", tarfile.BLKTYPE))
    for info in links:
        n += 1
        zpath.write_bytes(_tar("10.0b1", members=[info]))
        with pytest.raises(UpdateError, match="iets anders dan gewone bestanden"):
            update.extract(zpath, "10.0b1", tmp_path / f"t{n}")
        assert not (tmp_path / f"t{n}").exists()
    assert (tmp_path / "geheim.txt").read_text() == "geheim"


def test_extract_limits_size_and_number_of_files(tmp_path, platform, monkeypatch):
    app = "Spotvervanger-10.0b1/app/10.0b1/"
    zpath = tmp_path / "s.tar.gz"
    zpath.write_bytes(_tar("10.0b1", members=[_member(app + "groot.bin", size=5000)]))
    update.extract(zpath, "10.0b1", tmp_path / "goed")
    monkeypatch.setattr(update, "MAX_UNPACKED", 4000)
    with pytest.raises(UpdateError, match="Onverwachte grootte"):
        update.extract(zpath, "10.0b1", tmp_path / "t1")
    monkeypatch.setattr(update, "MAX_UNPACKED", 1 << 30)
    monkeypatch.setattr(update, "MAX_FILES", 10)
    zpath.write_bytes(_tar("10.0b1", {f"{app}spotapp/m{i}.py": b"" for i in range(10)}))
    with pytest.raises(UpdateError, match="Onverwachte grootte"):
        update.extract(zpath, "10.0b1", tmp_path / "t2")
    assert not (tmp_path / "t1").exists() and not (tmp_path / "t2").exists()
    # Een README van 5 MB in het pakket komt niet in het geheugen (en dus niet in de map van de app)
    monkeypatch.setattr(update, "MAX_FILES", 100_000)
    monkeypatch.setattr(update, "MAX_ROOT_FILE", 100)
    zpath.write_bytes(_tar("10.0b1", {"Spotvervanger-10.0b1/README.md": b"x" * 101}))
    assert update.extract(zpath, "10.0b1", tmp_path / "t3") == {"LICENSE": b"MIT\n"}


def test_a_zip_is_not_a_package_here(tmp_path, platform):
    """Het pakket van Windows (een zip) onder de naam van dit platform: geweigerd, er wordt niets uitgepakt."""
    import zipfile
    zpath = tmp_path / "s.tar.gz"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("Spotvervanger-10.0b1/app/10.0b1/python/bin/python3", b"x")
        z.writestr("Spotvervanger-10.0b1/app/10.0b1/spotapp/__main__.py", b"x")
    with pytest.raises((tarfile.TarError, OSError, EOFError)):
        update.extract(zpath, "10.0b1", tmp_path / "t")
    assert not (tmp_path / "t").exists()


def test_manifest_belongs_to_one_platform(tmp_path, signer, platform):
    """Het ondertekende manifest noemt het platform. Een (goed ondertekend) manifest van een ander platform wordt
    geweigerd: zo kan niemand een Mac het pakket van Linux laten installeren, of andersom."""
    zpath = tmp_path / update.asset_name("10.0b1")
    zpath.write_bytes(_tar("10.0b1"))
    raw = update.signed_manifest(signer, "10.0b1", zpath, commit="abc")
    m = update.check_manifest(raw, "10.0b1")
    assert (m["platform"], m["file"], m["size"]) == (platform, zpath.name, zpath.stat().st_size)
    assert m["sha256"] == hashlib.sha256(zpath.read_bytes()).hexdigest() and m["commit"] == "abc"
    for other in runtime.PLATFORMS:
        if other == platform:
            continue
        with pytest.raises(UpdateError, match="horen niet bij"):  # dit manifest op een ander soort computer
            update.check_manifest(raw, "10.0b1", other)
        # Het manifest van een ander platform, met de bestandsnaam van dit platform erin
        with pytest.raises(UpdateError, match="horen niet bij"):
            update.check_manifest(update.signed_manifest(signer, "10.0b1", zpath, other), "10.0b1")
        # Het echte manifest van een ander platform (eigen bestandsnaam)
        theirs = tmp_path / update.asset_name("10.0b1", other)
        theirs.write_bytes(b"x")
        with pytest.raises(UpdateError, match="horen niet bij"):
            update.check_manifest(update.signed_manifest(signer, "10.0b1", theirs, other), "10.0b1")
    # Het platform staat onder de handtekening: veranderen kan niet
    outer = json.loads(raw)
    other = next(p for p in PACKAGES if p != platform)
    bad = json.dumps({**outer, "manifest": outer["manifest"].replace(f'"platform":"{platform}"',
                                                                   f'"platform":"{other}"')}).encode()
    with pytest.raises(UpdateError, match="klopt niet"):
        update.check_manifest(bad, "10.0b1", other)
    # Een manifest zonder platform (zoals 9.x ze maakte)
    old = json.loads(outer["manifest"])
    del old["platform"]
    text = json.dumps(old, separators=(",", ":"))
    sig = base64.b64encode(signing.sign(signer, text.encode(), "sha256")).decode()
    with pytest.raises(UpdateError, match="horen niet bij"):
        update.check_manifest(json.dumps({"manifest": text, "signature": sig}).encode(), "10.0b1")


def test_manifest_of_windows_is_still_readable_by_9_x(tmp_path, signer):
    """Het manifest van Windows krijgt het platform erbij; alles wat de updater van 9.x leest, blijft zoals het was
    (die kijkt naar app, version, file, size en sha256 en slaat de rest over)."""
    zpath = tmp_path / "Spotvervanger-10.0b1-windows.zip"
    zpath.write_bytes(b"zip")
    m = json.loads(json.loads(update.signed_manifest(signer, "10.0b1", zpath, "windows-x64", security_below="9.6.1"))
                   ["manifest"])
    assert m == {"app": "Spotvervanger", "version": "10.0b1", "platform": "windows-x64", "file": zpath.name,
                 "size": 3, "sha256": hashlib.sha256(b"zip").hexdigest(), "security_below": "9.6.1"}


def _install(tmp_path, version="10.0b1"):
    """Een installatie zoals uit het pakket: app/<versie>/python/bin/python3 en app/current.txt."""
    app = tmp_path / "Spotvervanger" / "app"
    (app / version / "python" / "bin").mkdir(parents=True)
    (app / version / "python" / "bin" / "python3").write_bytes(b"\x7fELF")
    (app / "current.txt").write_text(version)
    (app.parent / "README.md").write_text("# Oud\n")
    (app.parent / "start.sh").write_text("#!/bin/sh\n# eigen aanpassing\n")
    return Layout(app, version)


class _Routes:
    def __init__(self, routes):
        self.routes = routes

    def __call__(self, request):
        body = self.routes.get(str(request.url))
        return httpx.Response(404) if body is None else httpx.Response(200, content=body)


def test_update_with_a_package(tmp_path, monkeypatch, signer, platform):
    """Het hele bijwerken met nagebootste downloads, zoals voor de Windows-zip: eerst het manifest, dan het pakket
    (grootte en SHA-256 uit het manifest), uitpakken, proefstart en omschakelen. start.sh blijft staan."""
    lay = _install(tmp_path)
    assert update.layout(lay.app / "10.0b1") == lay and runtime.kind(lay.app / "10.0b1") == runtime.PACKAGE
    name, man = update.asset_name("10.1"), update.manifest_name("10.1")
    zpath = tmp_path / name
    zpath.write_bytes(_tar("10.1"))
    zurl, murl = f"{DL}/v10.1/{name}", f"{DL}/v10.1/{man}"
    cand = {"version": "10.1", "download": zurl, "manifest": murl, "size": 1, "sha256": "", "beta": False,
            "url": "", "published": ""}
    routes, asked, tested = {zurl: zpath.read_bytes()}, [], []

    def serve(request):
        asked.append(str(request.url))
        return _Routes(routes)(request)
    monkeypatch.setattr(update, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(serve)))
    monkeypatch.setattr(update, "selftest", lambda folder, v: tested.append(v))
    upd = Updater(DB(tmp_path / "s.db"), lay, "10.0b1")
    upd.restart = lambda: None
    assert upd.info(local=True)["can_install"]

    def attempt(manifest: bytes, package: bytes | None = None) -> str:
        routes[murl], routes[zurl] = manifest, package or zpath.read_bytes()
        asked.clear()
        upd.error = None
        upd._install(dict(cand))
        return upd.info(local=True)["error"]

    nothing = ["10.0b1", "current.txt"]
    other = next(p for p in runtime.PLATFORMS if p != platform)
    for manifest, msg in ((update.signed_manifest(signing.generate_key(1024), "10.1", zpath), "klopt niet"),
                          (update.signed_manifest(signer, "10.1", zpath, other), "horen niet bij")):
        err = attempt(manifest)
        assert msg in err and zurl not in asked and tested == [], err
        assert sorted(p.name for p in lay.app.iterdir()) == nothing
    good = update.signed_manifest(signer, "10.1", zpath)
    # Een ander pakket dan waar het manifest bij hoort: de SHA-256 houdt het tegen
    err = attempt(good, _tar("10.1", {"Spotvervanger-10.1/app/10.1/spotapp/kwaad.py": b"!"}))
    assert ("klopt niet" in err or "groter" in err or "onvolledig" in err) and tested == [], err
    assert sorted(p.name for p in lay.app.iterdir()) == nothing
    assert attempt(good) == "" and tested == ["10.1"] and asked == [murl, zurl]
    assert [lay.read(n) for n in ("current.txt", "previous.txt", "pending.txt")] == ["10.1", "10.0b1", "10.1"]
    assert (lay.app / "10.1/spotapp/__main__.py").exists() and not (lay.app / update.WORK).exists()
    assert (lay.root / "README.md").read_text() == "# Nieuw\n" and (lay.root / "LICENSE").read_text() == "MIT\n"
    assert (lay.root / "start.sh").read_text() == "#!/bin/sh\n# eigen aanpassing\n"
    if sys.platform != "win32":
        assert os.access(lay.app / "10.1/python/bin/python3", os.X_OK)


def test_package_with_a_link_is_not_installed(tmp_path, monkeypatch, signer, platform):
    """Zelfs een goed ondertekend pakket met een symlink erin wordt niet uitgepakt of gestart."""
    lay = _install(tmp_path)
    link = _member("Spotvervanger-10.1/app/10.1/spotapp/link.py", tarfile.SYMTYPE, "/etc/passwd")
    data = _tar("10.1", members=[link])
    zpath = tmp_path / update.asset_name("10.1")
    zpath.write_bytes(data)
    tested = []
    monkeypatch.setattr(update, "fetch_manifest", lambda c: update.check_manifest(
        update.signed_manifest(signer, "10.1", zpath), "10.1"))
    monkeypatch.setattr(update, "download", lambda c, dest, progress: dest.write_bytes(data))
    monkeypatch.setattr(update, "selftest", lambda folder, v: tested.append(v))
    upd = Updater(DB(tmp_path / "s.db"), lay, "10.0b1")
    upd._install({"version": "10.1", "download": "x", "manifest": "y", "size": 1, "sha256": "", "beta": False,
                  "url": "", "published": ""})
    assert "iets anders dan gewone bestanden" in upd.info(local=True)["error"] and tested == []
    assert sorted(p.name for p in lay.app.iterdir()) == ["10.0b1", "current.txt"] and lay.read("current.txt") == "10.0b1"


def test_selftest_uses_the_python_of_the_package(tmp_path, monkeypatch, platform):
    """De proefstart draait met de Python uit de nieuwe versiemap, los van de omgeving (-I)."""
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, cwd=kw["cwd"])
        return subprocess.CompletedProcess(cmd, 0, "Spotvervanger 10.1 OK\n", "")
    monkeypatch.setattr(subprocess, "run", run)
    folder = tmp_path / "app" / "10.1"
    update.selftest(folder, "10.1")
    assert seen["cmd"] == [str(folder / "python" / "bin" / "python3"), "-I", "-m", "spotapp", "--selftest"]
    assert seen["cwd"] == folder
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "iets anders", ""))
    with pytest.raises(UpdateError, match="Proefstart"):
        update.selftest(folder, "10.1")


def test_source_on_linux_or_mac_only_reports_new_versions(tmp_path, platform):
    """Vanaf de broncode (geen map app): de app meldt een nieuwe versie, maar installeert niets."""
    upd = Updater(DB(tmp_path / "s.db"), None, "10.0b1")
    info = upd.info(local=True)
    assert not info["can_install"] and "Linux of macOS" in info["reason"]


def test_build_tool_and_app_agree():
    """tools/build_package.py bouwt voor precies de platformen die de app kent (behalve Windows, dat de workflow
    zelf bouwt), en legt per platform de oudste glibc of macOS vast."""
    text = (ROOT / "tools" / "build_package.py").read_text(encoding="utf-8")
    for name in PACKAGES:
        assert f'"{name}"' in text, name
    assert "windows-x64" not in text


def test_workflow_builds_every_package():
    """De workflow bouwt, ondertekent en publiceert precies de pakketten die de app kent: elk op een eigen runner,
    met een vaste download van de Python (SHA-256), en geen release als er een pakket of manifest ontbreekt."""
    import re
    flow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    job = flow[flow.index("\n  package:\n"):flow.index("\n  docker:\n")]
    rows = re.findall(r"- platform: ([\w-]+)\n\s+runner: ([\w.-]+)\n\s+triple: ([\w-]+)\n\s+sha256: ([0-9a-f]{64})\n", job)
    assert sorted(r[0] for r in rows) == sorted(PACKAGES)
    assert len({r[1] for r in rows}) == len({r[2] for r in rows}) == len({r[3] for r in rows}) == len(PACKAGES)
    for name, runner, triple, _ in rows:
        cpu = "x86_64" if name.endswith("x64") else "aarch64"
        system = "apple-darwin" if name.startswith("macos") else "unknown-linux-gnu"
        assert triple == f"{cpu}-{system}", (name, triple)
        assert runner.startswith("macos" if name.startswith("macos") else "ubuntu"), (name, runner)
        assert ("arm" in runner or "intel" in runner) == (name in ("linux-arm64", "macos-x64")), (name, runner)
    # Dezelfde Python-versie als de Windows-zip en het Docker-image: de download volgt EMBED_PYTHON
    assert "cpython-$EMBED_PYTHON%2B$PBS_RELEASE-$PBS_TRIPLE-install_only_stripped.tar.gz" in job
    assert re.search(r'^  PBS_RELEASE: "\d{8}"$', flow, re.M) and '--expect-python "$EMBED_PYTHON"' in job
    assert 'if [ "$GOT" != "$PBS_SHA256" ]' in job
    for step in ("tools/build_package.py", "tests/package_smoke.py", "tests/package_update.py", "pytest.main", "pip_audit"):
        assert step in job, step
    # Ondertekenen: elk platform zijn eigen manifest; de release wacht op alles
    for name in ("sign-test", "sign"):
        part = flow[flow.index(f"\n  {name}:\n"):]
        part = part[:part.index("\n\n  ")]
        assert "needs: [zip, package]" in part and "for platform in runtime.PLATFORMS:" in part, name
        assert "update.check_manifest(data, version, platform)" in part, name
    release = flow[flow.index("\n  release:\n"):]
    assert "needs: [zip, package, sign, docker]" in release
    for name in PACKAGES:
        assert f'-n "$OUT-{name}"' in release, name
    assert '"$OUT"-linux-*.tar.gz "$OUT"-macos-*.tar.gz "$OUT"*-update.json' in release
    publish = (ROOT / ".github" / "workflows" / "docker-publish.yml").read_text(encoding="utf-8")
    assert "Spotvervanger-$APPVER-linux-*.tar.gz" in publish and "Spotvervanger-$APPVER-macos-*.tar.gz" in publish

