"""Bestandsnamen terugzetten die een downloadprogramma heeft veranderd (sinds 10.0): spotapp/filenames.py.

Wie het Windows-pakket uit een spot haalt, krijgt het via SABnzbd, en die zet na het downloaden een extensie achter
elk bestand waarvan hij de extensie niet kent (python314._pth wordt python314._pth.txt, _ssl.pyd wordt _ssl.pyd.exe,
VERSION wordt VERSION.txt). De app startte dan niet: "No module named spotapp". Sinds 10.0 zetten start.bat en de app
die namen zelf terug.

Hier de regels, op elk platform, met een nagemaakt pakket in het klein en de nabootsing van SABnzbd uit
tests/sab_renames.py. Het echte pakket met de echte start.bat en de meegeleverde Python: tests/package_renamed.py
(in de bouw van de Windows-zip). start.bat zelf: tests/test_startbat.py.
"""
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import sab_renames
from spotapp import filenames, update

ROOT = Path(__file__).resolve().parent.parent
PTH = "python314.dat\r\n.\r\nLib\\site-packages\r\n..\r\nimport site\r\n"
PROGRAM = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00"  # zo begint een .exe, .dll of .pyd
# Bytes die geen UTF-8 zijn maar in de codepagina van een Nederlandse pc (cp1252) wel 'tekst': zo ziet een deel van de
# kleine .pyc-bestanden eruit, en die hernoemden de versies van SABnzbd tot en met 5.1 daarom ook
CACHE = b"\xf3\r\r\n\x00\x00\x00\x00\xe3\x00\x00\x00\xda\x04name"
SITE = "python/Lib/site-packages"
FILES = {
    "start.bat": b"@echo off\r\n",
    "README.md": "# Spotvervanger\n\nEen Spotnet-client: caf\u00e9.\n".encode(),
    "README.en.md": b"# Spotvervanger\n",
    "LICENSE": b"MIT License\n",
    "spotvervanger.ico": b"\x00\x00\x01\x00\x01\x00\x10\x10",
    "app/current.txt": b"1.0",
    "app/1.0/VERSION": b"1.0\n",
    "app/1.0/requirements.txt": b"fastapi\n",
    "app/1.0/spotapp/__main__.py": b"print('app')\n",
    "app/1.0/spotapp/static/app.js": b"// app\n",
    "app/1.0/spotapp/__pycache__/app.cpython-314.pyc": CACHE,
    "app/1.0/python/python.exe": PROGRAM,
    "app/1.0/python/python314.dll": PROGRAM + bytes(3000),
    "app/1.0/python/python314.dat": b"PK\x03\x04" + bytes(2500),  # de bibliotheek van Python: een zip onder een andere naam
    "app/1.0/python/python314._pth": PTH.encode(),
    "app/1.0/python/python.cat": b"\x30\x82\x8d\x00\x06\x09",  # geen tekst en geen programma: blijft zoals het is
    "app/1.0/python/_ssl.pyd": PROGRAM,
    "app/1.0/python/_socket.pyd": PROGRAM,
    f"app/1.0/{SITE}/pkg/__init__.py": b"",
    f"app/1.0/{SITE}/pkg/py.typed": b"",
    f"app/1.0/{SITE}/pkg/stub.pyi": b"x: int\n",
    f"app/1.0/{SITE}/pkg/_core.cp314-win_amd64.pyd": PROGRAM,
    f"app/1.0/{SITE}/pkg-1.0.dist-info/METADATA": b"Name: pkg\n",
    f"app/1.0/{SITE}/pkg-1.0.dist-info/RECORD": b"pkg/__init__.py,,\n",
    f"app/1.0/{SITE}/pkg-1.0.dist-info/licenses/LICENSE": b"MIT\n",
    f"app/1.0/{SITE}/pkg-1.0.dist-info/licenses/LICENSE.txt": b"Dezelfde tekst, onder een andere naam\n",
}
# Wat SABnzbd 5.2 hiervan maakt; de versies tot en met 5.1 hernoemen onder Windows ook het .pyc-bestand
CHANGED = {
    "README.md": "README.md.txt", "README.en.md": "README.en.md.txt", "LICENSE": "LICENSE.txt",
    "app/1.0/VERSION": "app/1.0/VERSION.txt",
    "app/1.0/python/python314._pth": "app/1.0/python/python314._pth.txt",
    "app/1.0/python/_ssl.pyd": "app/1.0/python/_ssl.pyd.exe",
    "app/1.0/python/_socket.pyd": "app/1.0/python/_socket.pyd.exe",
    f"app/1.0/{SITE}/pkg/py.typed": f"app/1.0/{SITE}/pkg/py.typed.txt",
    f"app/1.0/{SITE}/pkg/stub.pyi": f"app/1.0/{SITE}/pkg/stub.pyi.txt",
    f"app/1.0/{SITE}/pkg/_core.cp314-win_amd64.pyd": f"app/1.0/{SITE}/pkg/_core.cp314-win_amd64.pyd.exe",
    f"app/1.0/{SITE}/pkg-1.0.dist-info/METADATA": f"app/1.0/{SITE}/pkg-1.0.dist-info/METADATA.txt",
    f"app/1.0/{SITE}/pkg-1.0.dist-info/RECORD": f"app/1.0/{SITE}/pkg-1.0.dist-info/RECORD.txt",
    # LICENSE.txt bestaat al: dan zet SABnzbd er een nummer tussen
    f"app/1.0/{SITE}/pkg-1.0.dist-info/licenses/LICENSE": f"app/1.0/{SITE}/pkg-1.0.dist-info/licenses/LICENSE.1.txt",
}
OLDER = {"app/1.0/spotapp/__pycache__/app.cpython-314.pyc": "app/1.0/spotapp/__pycache__/app.cpython-314.pyc.txt"}


def _content(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def package(tmp_path, monkeypatch) -> Path:
    """Het pakket in het klein, zoals het uit de zip komt, met de lijst van de bouw erin."""
    monkeypatch.setattr(filenames.time, "sleep", lambda seconds: None)
    folder = tmp_path / "Spotvervanger 10.0"
    for name, data in FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    filenames.write_list(str(folder / "app" / "1.0"))
    return folder


def _tool():
    spec = importlib.util.spec_from_file_location("package_files", ROOT / "tools" / "package_files.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- de lijst ---

def test_list_names_every_file_of_the_version(package):
    vdir = package / "app" / "1.0"
    raw = (vdir / "files.json").read_bytes()
    raw.decode("ascii")
    assert b"\r" not in raw and raw.endswith(b"\n")  # op elke pc dezelfde bytes
    names = json.loads(raw)["files"]
    assert names == sorted(n[len("app/1.0/"):] for n in FILES if n.startswith("app/1.0/"))  # de lijst zelf staat er niet in
    assert filenames.read_list(str(vdir)) == names
    # .json kent SABnzbd: de lijst zelf blijft dus staan
    assert "json" in sab_renames.KNOWN and filenames.LIST.endswith(".json")


@pytest.mark.parametrize("content", [
    b"", b"geen json", b"[]", b'{"files": "VERSION"}', b'{"files": [1]}', b'{"andere": []}',
    b'{"files": ["../../start.bat"]}', b'{"files": ["/etc/passwd"]}', b'{"files": ["C:/Windows/x"]}',
    b'{"files": ["python\\\\x.pyd"]}', b'{"files": ["a//b"]}', b'{"files": ["./a"]}', b'{"files": [""]}',
    '{"files": ["caf\u00e9"]}'.encode(),
])
def test_a_list_that_is_not_ours_is_not_used(package, content):
    """De lijst kan alleen namen binnen de map van de versie noemen. Is hij weg, kapot of noemt hij iets anders, dan
    doet het herstel niets (zoals in de broncode, waar geen lijst is)."""
    vdir = package / "app" / "1.0"
    sab_renames.damage(package)
    (vdir / "files.json").write_bytes(content)
    before = _content(package)
    assert filenames.read_list(str(vdir)) is None and filenames.restore(str(vdir)) is None
    filenames.check(str(vdir))
    assert _content(package) == before


def test_without_a_list_nothing_happens(package):
    vdir = package / "app" / "1.0"
    sab_renames.damage(package)
    (vdir / "files.json").unlink()
    before = _content(package)
    assert filenames.restore(str(vdir)) is None and _content(package) == before


# --- herstellen ---

def test_an_untouched_package_is_left_alone(package, monkeypatch):
    """Bijna altijd is er niets aan de hand: dan kost het één blik op de schijf (staat VERSION er?), en wordt de
    lijst niet eens gelezen."""
    vdir = package / "app" / "1.0"
    before = _content(package)
    monkeypatch.setattr(filenames, "read_list", lambda vdir: pytest.fail("de lijst is gelezen"))
    monkeypatch.setattr(os, "listdir", lambda path: pytest.fail("er is in een map gekeken"))
    assert filenames.restore(str(vdir)) is None
    filenames.check(str(vdir))
    assert _content(package) == before


@pytest.mark.parametrize("encoding", ["utf-8", "cp1252"])
def test_names_changed_by_sabnzbd_are_put_back(package, encoding, capsys):
    vdir = package / "app" / "1.0"
    before = _content(package)
    renamed = sab_renames.damage(package, encoding)
    assert renamed == (CHANGED if encoding == "utf-8" else {**CHANGED, **OLDER})
    assert set(_content(package)) == (set(before) - set(renamed)) | set(renamed.values())
    filenames.check(str(vdir))
    assert _content(package) == before
    out = capsys.readouterr()
    assert f"teruggezet die je downloadprogramma had veranderd: {len(renamed)}." in out.out
    assert f"Restored {len(renamed)} file names" in out.out and not out.err
    # De tweede keer is er niets meer te doen, en staat er ook niets meer in het venster
    assert filenames.restore(str(vdir)) is None
    filenames.check(str(vdir))
    assert capsys.readouterr().out == "" and _content(package) == before


def test_start_bat_has_already_put_back_the_search_path(package):
    """Zo gaat het echt: zonder python3xx._pth start Python de app niet, dus die naam heeft start.bat al teruggezet
    voordat de app iets kan doen."""
    vdir = package / "app" / "1.0"
    before = _content(package)
    renamed = sab_renames.damage(package)
    (vdir / "python" / "python314._pth.txt").rename(vdir / "python" / "python314._pth")
    assert filenames.restore(str(vdir)) == (len(renamed) - 1, [], "")
    assert _content(package) == before


def test_version_comes_back_last(package, monkeypatch):
    """VERSION is het teken dat alles er staat: het komt als laatste terug. Wordt het herstel halverwege afgebroken
    (het venster dichtgeklikt), dan gaat het de volgende keer verder waar het was."""
    vdir = package / "app" / "1.0"
    before = _content(package)
    sab_renames.damage(package)
    order = []
    real = os.rename

    def rename(old, new):
        order.append(os.path.basename(new))
        if len(order) == 4:
            raise KeyboardInterrupt  # het venster gaat dicht
        real(old, new)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        filenames.restore(str(vdir))
    assert not (vdir / "VERSION").exists() and (vdir / "VERSION.txt").exists()
    monkeypatch.setattr(os, "rename", real)
    order.clear()
    monkeypatch.setattr(os, "rename", lambda old, new: (order.append(os.path.basename(new)), real(old, new)))
    assert filenames.restore(str(vdir)) == (len(CHANGED) - 3, [], "")
    assert order[-1] == "VERSION" and "VERSION" not in order[:-1] and _content(package) == before


def test_a_missing_file_the_app_needs_is_explained(package, capsys):
    """Een bestand dat de app nodig heeft is echt weg (een virusscanner hield het tegen): dan geen onbegrijpelijke
    fout verderop, maar uitleg in het Nederlands en het Engels, en stoppen. VERSION blijft weg, zodat het herstel de
    volgende keer opnieuw kijkt."""
    vdir = package / "app" / "1.0"
    before = _content(package)
    sab_renames.damage(package)
    (vdir / "python" / "_ssl.pyd.exe").unlink()
    with pytest.raises(SystemExit) as stop:
        filenames.check(str(vdir))
    out = capsys.readouterr()
    assert stop.value.code == 1 and "teruggezet" not in out.out
    assert "kan zo niet starten" in out.err and "cannot start like this" in out.err
    assert "(1, zoals python/_ssl.pyd)" in out.err and "(1, such as python/_ssl.pyd)" in out.err
    assert "https://github.com/rvdbee/Spotvervanger/releases" in out.err and "SABnzbd" in out.err
    assert "Alles uitpakken" in out.err and "Extract All" in out.err and "map data" in out.err
    assert not (vdir / "VERSION").exists() and (vdir / "python" / "_socket.pyd").exists()  # de rest staat er al wel
    # Staat het bestand er daarna weer (onder de veranderde naam), dan gaat het de volgende keer goed
    (vdir / "python" / "_ssl.pyd.exe").write_bytes(PROGRAM)
    filenames.check(str(vdir))
    assert _content(package) == before and "teruggezet" in capsys.readouterr().out


def test_a_missing_file_the_app_can_do_without_does_not_stop_it(package):
    """Tekst van een licentie, een lijst van een pakket, een .pyc: zonder kan de app prima starten."""
    vdir = package / "app" / "1.0"
    renamed = sab_renames.damage(package, "cp1252")
    gone = ("README.md.txt", f"app/1.0/{SITE}/pkg-1.0.dist-info/METADATA.txt", f"app/1.0/{SITE}/pkg/py.typed.txt",
            "app/1.0/spotapp/__pycache__/app.cpython-314.pyc.txt")
    for name in gone:
        (package / name).unlink()
    assert filenames.restore(str(vdir)) == (len(renamed) - len(gone), [], "")
    assert (vdir / "VERSION").read_bytes() == b"1.0\n" and filenames.restore(str(vdir)) is None


@pytest.mark.parametrize("name", ["VERSION", "spotapp/__main__.py", "spotapp/static/app.js", "python/python314.dll",
                                  "python/python314.dat", "python/python314._pth", "python/python.exe",
                                  f"{SITE}/pkg/__init__.py", f"{SITE}/pkg/_core.cp314-win_amd64.pyd"])
def test_what_the_app_needs(package, name, capsys):
    """Alles in de map spotapp, en verder de code, de programmadelen (.pyd, .dll, .exe), de bibliotheek en het
    zoekpad van Python."""
    vdir = package / "app" / "1.0"
    sab_renames.damage(package)
    for path in (vdir / name, vdir / (name + ".txt"), vdir / (name + ".exe")):
        path.unlink(missing_ok=True)
    result = filenames.restore(str(vdir))
    assert result[1] == [name] and not (vdir / "VERSION").exists()
    with pytest.raises(SystemExit):
        filenames.check(str(vdir))
    assert name in capsys.readouterr().err


def test_a_name_that_cannot_be_put_back_is_reported(package, monkeypatch, capsys):
    """Een virusscanner houdt een bestand vast: een paar keer proberen, en lukt het dan nog niet, dan zeggen waarom."""
    vdir = package / "app" / "1.0"
    before = _content(package)
    sab_renames.damage(package)
    real, held, tries = os.rename, ["_ssl.pyd", "METADATA"], []

    def rename(old, new):
        if os.path.basename(new) in held:
            tries.append(os.path.basename(new))
            raise PermissionError(13, "Het bestand is in gebruik")
        real(old, new)

    monkeypatch.setattr(os, "rename", rename)
    done, missing, error = filenames.restore(str(vdir))
    assert (done, missing) == (len(CHANGED) - 3, ["python/_ssl.pyd"]) and "in gebruik" in error
    assert tries.count("_ssl.pyd") == 5 and tries.count("METADATA") == 5
    with pytest.raises(SystemExit):
        filenames.check(str(vdir))
    err = capsys.readouterr().err
    assert "python/_ssl.pyd" in err and "in gebruik" in err and "putting a name back failed" in err
    assert not (vdir / "VERSION").exists()
    # Een bestand dat de app niet nodig heeft en vastzit, houdt de start niet tegen
    held[:] = ["METADATA"]
    assert filenames.restore(str(vdir)) == (2, [], "")  # _ssl.pyd en VERSION
    assert (vdir / "VERSION").exists() and (vdir / SITE / "pkg-1.0.dist-info" / "METADATA.txt").exists()
    filenames.check(str(vdir))
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(os, "rename", real)
    (vdir / SITE / "pkg-1.0.dist-info" / "METADATA.txt").rename(vdir / SITE / "pkg-1.0.dist-info" / "METADATA")
    assert _content(package) == before


def test_only_a_name_that_is_surely_the_changed_one_is_put_back(package):
    """Staan er twee bestanden die het geweest kunnen zijn, dan blijft het zoals het is: liever een bestand te weinig
    teruggezet dan het verkeerde. En een bestand dat zelf in het pakket hoort, is nooit de veranderde naam van een
    ander."""
    vdir = package / "app" / "1.0"
    licenses = vdir / SITE / "pkg-1.0.dist-info" / "licenses"
    (vdir / "VERSION").unlink()
    (licenses / "LICENSE").unlink()  # alleen LICENSE.txt staat er nog, en dat is een eigen bestand van het pakket
    typed = vdir / SITE / "pkg" / "py.typed"
    typed.rename(typed.with_name("py.typed.txt"))
    typed.with_name("py.typed.1.txt").write_bytes(b"")
    (vdir / "VERSION.txt").write_bytes(b"1.0\n")
    assert filenames.restore(str(vdir)) == (1, [], "")  # alleen VERSION
    assert not (licenses / "LICENSE").exists() and (licenses / "LICENSE.txt").read_bytes().startswith(b"Dezelfde")
    assert not typed.exists() and typed.with_name("py.typed.txt").exists() and typed.with_name("py.typed.1.txt").exists()


@pytest.mark.parametrize("name, now, changed", [
    ("VERSION", "VERSION.txt", True), ("_ssl.pyd", "_ssl.pyd.exe", True), ("LICENSE", "LICENSE.1.txt", True),
    ("LICENSE", "LICENSE.12.txt", True), ("python314._pth", "python314._pth.txt", True), ("a.md", "a.md.TXT", True),
    ("VERSION", "VERSION", False), ("VERSION", "VERSION.", False), ("VERSION", "VERSIONS.txt", False),
    ("VERSION", "VERSION.txt.bak.old", False), ("VERSION", "VERSION.a.txt", False), ("VERSION", "version.txt", False),
    ("LICENSE", "LICENSE.1.2.txt", False), ("a", "a.t x", False), ("a", "a.t\u00e9", False), ("a", "b.txt", False),
])
def test_what_counts_as_a_changed_name(name, now, changed):
    assert filenames._changed(name, now) is changed


def test_files_next_to_start_bat_only_in_a_package(tmp_path, monkeypatch):
    """README en LICENSE naast start.bat komen ook terug, maar alleen als de map eruitziet als het pakket (de map
    van de versie staat in 'app', met current.txt ernaast). Anders blijft de app van de map erboven af."""
    monkeypatch.setattr(filenames.time, "sleep", lambda seconds: None)
    for number, (parent, current, package) in enumerate([("app", True, True), ("elders", True, False),
                                                         ("app", False, False)]):
        root = tmp_path / str(number)
        vdir = root / parent / "1.0"
        (vdir / "spotapp").mkdir(parents=True)
        (vdir / "spotapp" / "__main__.py").write_bytes(b"")
        (vdir / "VERSION").write_bytes(b"1.0")
        if current:
            (vdir.parent / "current.txt").write_bytes(b"1.0")
        filenames.write_list(str(vdir))
        (vdir / "VERSION").rename(vdir / "VERSION.txt")
        (root / "README.md.txt").write_bytes(b"lees mij")
        (root / "LICENSE.txt").write_bytes(b"MIT")
        (root / "notities.txt").write_bytes(b"van de gebruiker")
        result = filenames.restore(str(vdir))
        assert (vdir / "VERSION").exists() and (root / "notities.txt").exists()
        if package:
            assert result == (3, [], "") and (root / "README.md").exists() and (root / "LICENSE").exists()
        else:
            assert result == (1, [], "") and (root / "README.md.txt").exists() and (root / "LICENSE.txt").exists()
    # Dezelfde bestanden die een update naast start.bat ververst (behalve het pictogram: .ico laat SABnzbd met rust)
    assert set(filenames.ROOT_FILES) <= set(update.ROOT_FILES) and "ico" in sab_renames.KNOWN


def test_messages_are_plain_ascii():
    """Het zwarte venster van Windows toont alleen ASCII overal hetzelfde (de codepagina verschilt per pc), en de
    app heeft op dat moment nog niets ingesteld."""
    assert filenames.BACK.isascii() and filenames.GONE.isascii()
    assert "{n}" in filenames.BACK and "{names}" in filenames.GONE and "{error}" in filenames.GONE


# --- waar het in de app zit ---

def test_the_check_runs_before_anything_else_is_loaded():
    """Als de namen veranderd zijn, is bijna niets te laden (socket, ssl, sqlite3 en de pakketten hebben een .pyd
    nodig). Het herstel staat daarom helemaal vooraan in spotapp/__main__.py, en gebruikt zelf alleen wat in Python
    is ingebouwd of in zijn bibliotheek zit."""
    body = ast.parse((ROOT / "spotapp" / "__main__.py").read_text(encoding="utf-8")).body
    assert isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)  # de tekst bovenaan
    first, call = body[1], body[2]
    assert isinstance(first, ast.ImportFrom) and first.level == 1 and not first.module
    assert [a.name for a in first.names] == ["filenames"]
    assert isinstance(call, ast.Expr) and ast.unparse(call.value) == "filenames.check()"
    assert any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in body[3:])
    tree = ast.parse((ROOT / "spotapp" / "filenames.py").read_text(encoding="utf-8"))
    loaded = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            loaded |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "filenames.py laadt een ander deel van de app"
            loaded.add(node.module)
    assert loaded == {"__future__", "json", "os", "sys", "time"}


@pytest.mark.skipif(sys.platform != "win32", reason="alleen onder Windows zit dit alles in python3xx.dll")
def test_the_check_needs_no_compiled_module():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); before = set(sys.modules); import spotapp.filenames; "
            "print(sorted(n for n in set(sys.modules) - before "
            "if str(getattr(sys.modules[n], '__file__', '')).lower().endswith('.pyd')))")
    r = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout.strip() == "[]", r.stdout + r.stderr


def test_the_app_puts_names_back_when_it_starts(tmp_path):
    """De app zelf, gestart zoals start.bat dat doet (python -m spotapp), in een map met veranderde namen: eerst
    komen de namen terug, daarna start hij gewoon."""
    vdir = tmp_path / "Spotvervanger 10.0" / "app" / "1.0"
    shutil.copytree(ROOT / "spotapp", vdir / "spotapp", ignore=shutil.ignore_patterns("__pycache__"))
    (vdir / "VERSION").write_bytes(b"1.0\n")
    (vdir / "py.typed").write_bytes(b"")
    (vdir.parent / "current.txt").write_bytes(b"1.0")
    filenames.write_list(str(vdir))
    before = _content(vdir)
    renamed = sab_renames.damage(vdir.parent.parent)
    assert renamed["app/1.0/VERSION"] == "app/1.0/VERSION.txt" and "app/1.0/py.typed" in renamed
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-m", "spotapp", "--selftest"], cwd=vdir, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, errors="replace", timeout=300)
    assert r.returncode == 0 and "Spotvervanger 1.0 OK" in r.stdout, r.stdout + r.stderr
    assert f"Restored {len(renamed)} file names" in r.stdout
    assert r.stdout.index("Restored") < r.stdout.index("Spotvervanger 1.0 OK")
    assert {n: d for n, d in _content(vdir).items() if "__pycache__" not in n} == before


# --- de bouw ---

def test_build_tool_writes_the_list_for_a_good_package(package, capsys):
    tool = _tool()
    (package / "app" / "1.0" / "files.json").unlink()
    assert tool.problems(package, "1.0") == []
    assert tool.main(["package_files.py", str(package)]) == 0
    assert "app/1.0/files.json: " in capsys.readouterr().out
    assert filenames.read_list(str(package / "app" / "1.0")) == sorted(
        n[len("app/1.0/"):] for n in FILES if n.startswith("app/1.0/"))


@pytest.mark.parametrize("name, unpacked", [
    ("python314.zip", True), ("a.7z", True), ("b.rar", True), ("c.part01.rar", True), ("d.r00", True), ("e.001", True),
    ("f.7z.001", True), ("g.tar", True), ("h.1.ts", True), ("i.ZIP", True), ("j.0001", True), ("k.s01", True),
    ("s.dat", False), ("l.tar.gz", False), ("m.pyd", False), ("n.json", False), ("o.12", False),
    ("p.ts", False), ("q.zip.txt", False), ("r.12345", False), ("zip", False),
])
def test_build_refuses_what_sabnzbd_would_unpack(package, name, unpacked, capsys):
    """Een zip (of een ander archief) in het pakket pakt SABnzbd zelf uit, en het bestand gooit hij weg: dat kan de
    app niet terugdraaien. Daarom heet de bibliotheek van Python python3xx.dat, en faalt de bouw als er toch zo'n
    bestand in zit."""
    tool = _tool()
    (package / "app" / "1.0" / "python" / name).write_bytes(b"x")
    found = tool.problems(package, "1.0")
    assert bool(found) is unpacked and all(name in text and "SABnzbd" in text for text in found)
    (package / "app" / "1.0" / "files.json").unlink()
    assert tool.main(["package_files.py", str(package)]) == (1 if unpacked else 0)
    assert (package / "app" / "1.0" / "files.json").exists() is not unpacked
    assert ("::error::" in capsys.readouterr().out) is unpacked


def test_build_refuses_one_file_far_bigger_than_the_rest(package):
    """Is het grootste bestand meer dan drie keer zo groot als het volgende, dan kan SABnzbd het de naam van de
    download geven. De bouw houdt daar ruim afstand van."""
    tool = _tool()
    python = package / "app" / "1.0" / "python"
    (python / "python314.dll").write_bytes(b"x" * 3000)
    (python / "python314.dat").write_bytes(b"x" * 2000)
    assert tool.problems(package, "1.0") == []
    (python / "python314.dll").write_bytes(b"x" * 4001)
    found = tool.problems(package, "1.0")
    assert len(found) == 1 and "4001" in found[0] and "2000" in found[0]


def test_build_checks_the_search_path_of_python(package):
    """Wat in python3xx._pth staat moet er ook zijn: anders start de Python in het pakket niet."""
    tool = _tool()
    python = package / "app" / "1.0" / "python"
    (python / "Lib" / "site-packages").is_dir()
    (python / "python314._pth").write_bytes(PTH.replace(".dat", ".bin").encode())
    assert any("python314.bin" in text for text in tool.problems(package, "1.0"))
    (python / "python314._pth").write_bytes(PTH.encode())
    (python / "python313._pth").write_bytes(PTH.encode())
    assert any("precies een" in text for text in tool.problems(package, "1.0"))
    (python / "python313._pth").unlink()
    (python / "python314._pth").unlink()
    assert any("precies een" in text for text in tool.problems(package, "1.0"))


def test_workflow_builds_the_windows_zip_for_a_download_program():
    """De bouw van de Windows-zip: de bibliotheek van Python onder een naam die SABnzbd met rust laat, de lijst als
    laatste voor het zippen (ook wat de proefstart maakte staat erin), en daarna de test met het echte pakket."""
    flow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    job = flow[flow.index("\n  zip:\n"):flow.index("\n  package:\n")]
    assert 'mv "$V/python/python$TAG.zip" "$V/python/python$TAG.dat"' in job
    assert "printf 'python%s.dat\\r\\n.\\r\\nLib\\\\site-packages\\r\\n..\\r\\nimport site\\r\\n' \"$TAG\"" in job
    assert "python%s.zip" not in job and "dat" in sab_renames.KNOWN
    steps = ["Proefstart op Windows", 'run: python "$SRC/tools/package_files.py" "dist/$OUT"', "- name: Zip maken",
             'python -m zipfile -c "../$OUT-windows.zip" "$OUT"',
             'run: python "$SRC/tests/package_renamed.py" "$OUT-windows.zip"', "tests/package_update.py"]
    places = [job.index(step) for step in steps]
    assert places == sorted(places)
    between = job[job.index("tools/package_files.py"):job.index("- name: Zip maken")]
    assert "run:" not in between and "- uses:" not in between  # tussen de lijst en het zippen verandert er niets meer
    # Wat de bouw doet, doet de nabootsing van SABnzbd in de tests ook: namen die hij uitpakt, kent de bouw als archief
    tool = _tool()
    assert tool.UNPACKED.search("python314.zip") and not tool.UNPACKED.search("python314.dat")
    assert re.search(r"^LIST = \"files\.json\"", (ROOT / "spotapp" / "filenames.py").read_text(encoding="utf-8"), re.M)
