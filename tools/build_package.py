"""Het pakket voor Linux of macOS samenstellen (sinds 10.0): Spotvervanger-<versie>-<platform>.tar.gz.

    python tools/build_package.py --platform linux-x64 --python cpython-3.14.x+...-install_only_stripped.tar.gz \
        --out dist [--src .] [--expect-python 3.14.11]

Voor de workflow (.github/workflows/release.yml, job 'package'), en om het op je eigen computer na te doen. Moet
draaien op het soort computer waar het pakket voor is (Linux x64 voor linux-x64, een Mac met Apple Silicon voor
macos-arm64, enzovoort): de pakketten worden geïnstalleerd met de Python die erin gaat.

Wat er gebeurt:
1. De Python uitpakken: Python Build Standalone (github.com/astral-sh/python-build-standalone), een losse Python
   die overal draait zonder iets te installeren. De workflow controleert vooraf de SHA-256 van die download.
2. De pakketten installeren: precies requirements.lock, gecontroleerd op hash en alleen als kant-en-klaar wheel,
   voor de oudste Linux (glibc) of macOS die we ondersteunen (zie TAGS), niet voor die van de bouwcomputer.
3. Weghalen wat de app niet gebruikt (pip, Tcl/Tk, IDLE, de losse libpython, headers): scheelt de helft.
4. Het programma erbij, in dezelfde opbouw als de Windows-zip:

       Spotvervanger-<versie>/
           start.sh, start-demo.sh (macOS ook start.command), README's, LICENSE
           app/current.txt
           app/<versie>/python/bin/python3, spotapp/, VERSION

5. Er een tar.gz van maken met alleen gewone bestanden en mappen (geen symlinks), en die uitpakken met de code
   waarmee de app zichzelf bijwerkt (spotapp/update.py): wat de updater zou weigeren, komt er zo nooit uit.

Na afloop staan in --out de map Spotvervanger-<versie> en het bestand Spotvervanger-<versie>-<platform>.tar.gz.
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

# Oudste systeem waarvoor pip een wheel mag kiezen. Linux: glibc 2.28 (Debian 10, Ubuntu 20.04, RHEL 8, Raspberry Pi
# OS Bullseye). macOS: 12; de Python zelf en de wheels vragen minder, dit is alleen de bovengrens voor de keuze.
GLIBC_MINOR = 28
MACOS = "12_0"
CPU = {"x64": "x86_64", "arm64": {"linux": "aarch64", "macos": "arm64"}}
SCRIPTS = ("start.sh", "start-demo.sh")
MAC_SCRIPTS = ("start.command",)
ROOT_FILES = ("README.md", "README.en.md", "LICENSE")
# Uit de Python: wat de app niet gebruikt. Paden vanaf de map python; een * aan het eind = alles wat zo begint.
PRUNE = ("include", "share", "lib/pkgconfig", "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*", "lib/libtcl*",
         "lib/libtk*")
PRUNE_STDLIB = ("ensurepip", "idlelib", "tkinter", "turtledemo", "lib-dynload/_tkinter*", "site-packages/pip",
                "site-packages/pip-*", "site-packages/README.txt", "site-packages/bin")


def tags(platform: str) -> list:
    """De --platform-opties voor pip."""
    system, cpu = platform.split("-")
    arch = CPU[cpu] if isinstance(CPU[cpu], str) else CPU[cpu][system]
    if system == "macos":
        return [f"macosx_{MACOS}_{arch}"]
    names = [f"manylinux_2_{minor}_{arch}" for minor in range(GLIBC_MINOR, 4, -1)]
    return names + [f"manylinux2014_{arch}", f"manylinux2010_{arch}", f"manylinux1_{arch}", f"linux_{arch}"]


def run(cmd: list, **kw) -> str:
    r = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)
    if r.returncode != 0:
        sys.exit(f"::error::{' '.join(str(c) for c in cmd[:6])} ... mislukt ({r.returncode}):\n{r.stdout}")
    return r.stdout


def remove(path: Path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def prune(base: Path, patterns: tuple):
    for pattern in patterns:
        for path in sorted(base.glob(pattern)):
            remove(path)


def no_links(root: Path):
    """Elke symlink vervangen door een kopie van waar hij naar wijst (of weghalen als dat er niet meer is). In het
    pakket staan alleen gewone bestanden en mappen: iets anders weigert de updater."""
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder) / name
            if not path.is_symlink():
                continue
            target = path.resolve()
            path.unlink()
            if root.resolve() not in target.parents or not target.exists():
                continue
            if target.is_dir():
                shutil.copytree(target, path, symlinks=False)
            else:
                shutil.copy2(target, path)
    left = [p for p in root.rglob("*") if p.is_symlink() or not (p.is_dir() or p.is_file())]
    if left:
        sys.exit(f"::error::Nog iets anders dan bestanden en mappen in het pakket: {left[:5]}")


def make_tar(folder: Path, dest: Path, mtime: int):
    """tar.gz met alleen gewone bestanden en mappen, op naam gesorteerd, zonder eigenaar en met één tijdstip."""
    paths = sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix())
    with open(dest, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=9, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for path in [folder] + paths:
            info = tarfile.TarInfo(Path(folder.name, path.relative_to(folder)).as_posix())
            info.mtime, info.uid, info.gid, info.uname, info.gname = mtime, 0, 0, "", ""
            if path.is_dir():
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                info.size = path.stat().st_size
                info.mode = 0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644
                with open(path, "rb") as f:
                    tar.addfile(info, f)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--platform", required=True, choices=["linux-x64", "linux-arm64", "macos-arm64", "macos-x64"])
    ap.add_argument("--python", required=True, help="de download van Python Build Standalone (install_only, tar.gz)")
    ap.add_argument("--out", required=True, help="map waar het pakket komt")
    ap.add_argument("--src", default=str(Path(__file__).resolve().parent.parent), help="de broncode")
    ap.add_argument("--expect-python", default="", help="de versie die de Python moet hebben, bijvoorbeeld 3.14.11")
    args = ap.parse_args()
    src, out = Path(args.src).resolve(), Path(args.out).resolve()
    version = (src / "VERSION").read_text(encoding="utf-8").strip()
    root = out / f"Spotvervanger-{version}"
    vdir = root / "app" / version
    if root.exists():
        shutil.rmtree(root)
    vdir.mkdir(parents=True)

    # 1. De Python
    with tarfile.open(args.python) as t:
        t.extractall(vdir, filter="tar")  # de download is vooraf op SHA-256 gecontroleerd
    py_dir = vdir / "python"
    real = sorted(p for p in (py_dir / "bin").glob("python3.*") if p.is_file() and not p.is_symlink()
                  and not p.name.endswith("-config"))
    if len(real) != 1:
        sys.exit(f"::error::Verwacht één python3.x in {py_dir / 'bin'}, gevonden: {[p.name for p in real]}")
    stdlib = py_dir / "lib" / real[0].name
    site = stdlib / "site-packages"
    py = real[0]
    info = run([py, "-I", "-c", "import platform, sys; print(platform.python_version(), sys.maxsize > 2**32)"]).split()
    print(f"Python {info[0]} uit {Path(args.python).name}")
    if args.expect_python and info[0] != args.expect_python:
        sys.exit(f"::error::In de download zit Python {info[0]}, verwacht {args.expect_python}")

    # 2. De pakketten: precies requirements.lock, voor het oudste systeem dat we ondersteunen
    platform_opts = [x for tag in tags(args.platform) for x in ("--platform", tag)]
    run([py, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-q", "--no-compile",
         "--require-hashes", "--only-binary", ":all:", "--target", site, *platform_opts,
         "-r", src / "requirements.lock"])
    print(run([py, "-I", src / "tools" / "check_packages.py", src / "requirements.lock", site, "--ignore", "pip"]).strip())
    for wheel in sorted(site.glob("*.dist-info/WHEEL")):  # voor welk systeem de wheels met gecompileerde delen zijn
        found = [line[5:].strip() for line in wheel.read_text(encoding="utf-8").splitlines() if line.startswith("Tag: ")]
        if not all(tag.endswith("-any") for tag in found):
            print(f"  {wheel.parent.name[:-10]}: {', '.join(found)}")

    # 3. Weghalen wat de app niet gebruikt
    for other in sorted((py_dir / "bin").iterdir()):
        if other != py:
            remove(other)
    py = py.rename(py_dir / "bin" / "python3")  # vaste naam, ook bij een volgende Python (start.sh blijft staan)
    if b"libpython" in py.read_bytes():
        print("De Python gebruikt de losse libpython: die blijft erin")
    else:
        prune(py_dir, ("lib/libpython*",))
    prune(py_dir, PRUNE)
    prune(stdlib, PRUNE_STDLIB)
    for cache in sorted(vdir.rglob("__pycache__"), reverse=True):
        shutil.rmtree(cache)

    # 4. Het programma: spotapp is overal te laden via een .pth-bestand (app/<versie> staat vier mappen hoger)
    (site / "spotvervanger.pth").write_text("../../../..\n", encoding="ascii")
    shutil.copytree(src / "spotapp", vdir / "spotapp", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("VERSION", "requirements.txt"):
        shutil.copy(src / name, vdir / name)
    scripts = SCRIPTS + (MAC_SCRIPTS if args.platform.startswith("macos") else ())
    for name in ROOT_FILES + scripts:
        shutil.copy(src / name, root / name)
    for name in scripts:  # de broncode komt soms zonder rechten binnen (zip van GitHub)
        (root / name).chmod(0o755)
        if b"\r" in (root / name).read_bytes():
            sys.exit(f"::error::{name} heeft Windows-regeleinden; dan start hij niet")
    (root / "app" / "current.txt").write_text(version, encoding="ascii")
    no_links(root)
    for path in root.rglob("*"):
        path.chmod(0o755 if path.is_dir() or path.stat().st_mode & stat.S_IXUSR else 0o644)

    # Werkt hij? En is het de goede soort?
    sys.path.insert(0, str(src))
    from spotapp import update
    got = run([py, "-I", "-c", "from spotapp import runtime; print(runtime.platform_id())"], cwd=root).strip()
    if got != args.platform:
        sys.exit(f"::error::Dit is een Python voor {got or 'een onbekend platform'}, niet voor {args.platform}")
    said = run([py, "-I", "-m", "spotapp", "--selftest"], cwd=root).strip()
    if f"Spotvervanger {version} OK" not in said:
        sys.exit(f"::error::Proefstart mislukt: {said}")
    for cache in sorted(root.rglob("__pycache__"), reverse=True):  # van de proefstart
        shutil.rmtree(cache)

    # 5. De tar.gz, en uitpakken met de code van de updater
    dest = out / update.asset_name(version, args.platform)
    make_tar(root, dest, int(os.environ.get("SOURCE_DATE_EPOCH") or time.time()))
    with tempfile.TemporaryDirectory() as tmp:
        update.extract(dest, version, Path(tmp) / version, args.platform)
        packed = sorted(p.relative_to(vdir).as_posix() for p in vdir.rglob("*") if p.is_file())
        unpacked = sorted(p.relative_to(Path(tmp) / version).as_posix() for p in (Path(tmp) / version).rglob("*")
                          if p.is_file())
        if packed != unpacked:
            sys.exit("::error::De updater pakt niet hetzelfde uit als wat er in het pakket zit")
        if not os.access(Path(tmp, version).joinpath(*update.python_rel(args.platform)), os.X_OK):
            sys.exit("::error::De Python is na uitpakken niet uitvoerbaar")
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    print(f"{dest.name}: {dest.stat().st_size / 1e6:.1f} MB, uitgepakt {size / 1e6:.1f} MB in {len(packed)} bestanden")
    return 0


if __name__ == "__main__":
    sys.exit(main())
