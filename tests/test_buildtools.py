"""Het gereedschap van de bouwstraat (sinds 10.0b3): pytest, pip-audit en ruff liggen vast met hashes, net als de
pakketten van de app zelf. Zo draait er in de jobs die de zip en de pakketten maken geen code die niet vooraf
vastlag. Deze tests bewaken dat dat zo blijft: een nieuwe 'pip install' in een workflow zonder lock-bestand valt hier
op."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLOWS = ROOT / ".github" / "workflows"
LOCKS = ROOT / "tools" / "ci"


def _requirements(lock: Path) -> dict[str, tuple[str, int]]:
    """Per pakket in een lock-bestand: (versie, aantal hashes)."""
    out: dict[str, tuple[str, int]] = {}
    name = None
    for raw in lock.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not raw.startswith(" "):
            m = re.fullmatch(r"([A-Za-z0-9._-]+)==([^\s;\\]+)(\s*;[^\\]*)?\s*\\?", line)
            assert m, f"{lock.name}: geen vaste versie in {line!r}"
            name = m.group(1).lower()
            out[name] = (m.group(2), 0)
        else:
            assert name and re.fullmatch(r"--hash=sha256:[0-9a-f]{64}( \\)?", line), f"{lock.name}: {line!r}"
            out[name] = (out[name][0], out[name][1] + 1)
    return out


def test_build_tool_locks_pin_every_package_with_hashes():
    locks = sorted(LOCKS.glob("*.lock"))
    assert [p.name for p in locks] == ["audit.lock", "lint.lock", "test.lock"]
    for lock in locks:
        wanted = [re.split(r"[<>=!~ ;]", line, maxsplit=1)[0].strip().lower()
                  for line in lock.with_suffix(".txt").read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.startswith("#")]
        pinned = _requirements(lock)
        assert wanted and set(wanted) <= set(pinned), (lock.name, wanted)
        assert all(count >= 1 for _, count in pinned.values()), lock.name
        head = lock.read_text(encoding="utf-8").splitlines()[1]
        assert f"uv pip compile {lock.stem}.txt" in head and "--generate-hashes" in head and "--universal" in head
    # Een pakket dat in twee bestanden staat, heeft in beide dezelfde versie
    seen: dict[str, str] = {}
    for lock in locks:
        for name, (version, _) in _requirements(lock).items():
            assert seen.setdefault(name, version) == version, (lock.name, name)


def test_workflows_install_nothing_that_is_not_pinned():
    """Elke 'pip install' in een workflow installeert uit een lock-bestand, gecontroleerd op hash en alleen als
    kant-en-klaar wheel. De ene uitzondering is bewust: de tests met Python 3.13 draaien zoals iemand die vanaf de
    broncode werkt, met requirements.txt."""
    installs = []
    for flow in sorted(FLOWS.glob("*.yml")):
        text = re.sub(r"\\\n\s*", " ", flow.read_text(encoding="utf-8"))
        for line in text.splitlines():
            if "pip install" in line and not line.lstrip().startswith("#"):
                installs.append((flow.name, " ".join(line.split())))
    assert len(installs) >= 8, installs
    free = [line for _, line in installs if "--require-hashes" not in line]
    assert len(free) == 1 and free[0].endswith("-r requirements.txt"), free
    for name, line in installs:
        if line in free:
            continue
        assert "--only-binary :all:" in line, (name, line)
        lock = re.search(r"-r (\S+\.lock)", line)
        assert lock, (name, line)
        # Het bestand bestaat in de broncode ($SRC of /src is de map met de broncode, /tmp/requirements.lock de kopie
        # in het Docker-image)
        rel = lock.group(1).strip('"').replace("$SRC/", "").replace("/src/", "")
        assert (ROOT / rel).is_file(), (name, line)
    used = {re.search(r"-r (\S+\.lock)", line).group(1).strip('"').rsplit("/", 1)[-1] for _, line in installs
            if line not in free}
    assert used == {"requirements.lock", "test.lock", "audit.lock", "lint.lock"}, used


def test_node_packages_in_workflows_are_pinned():
    """Wat een workflow met npm ophaalt (Playwright voor de browsertests) is een vaste versie, overal dezelfde, en
    zonder installatiescripts."""
    found = []
    for flow in sorted(FLOWS.glob("*.yml")):
        text = re.sub(r"\\\n\s*", " ", flow.read_text(encoding="utf-8"))
        for line in text.splitlines():
            if re.search(r"\bnpm\s+(install|i|ci|exec|add)\b|\bnpx\b", line) and not line.lstrip().startswith("#"):
                found.append((flow.name, " ".join(line.split())))
    assert len(found) >= 2, found
    pinned = set()
    for name, line in found:
        package = re.search(r" ([a-z0-9@/._-]+)@(\d+\.\d+\.\d+)$", line)
        assert package and "--ignore-scripts" in line, (name, line)
        pinned.add(package.groups())
    assert len(pinned) == 1, pinned


def test_jobs_that_only_watch_do_not_hold_up_a_release():
    """De snelheidsbewaking en de tests in WebKit (sinds 10.0b3) staan naast de bouwstraat: geen job die iets voor
    de release maakt wacht erop, en bij het maken van de release zelf draaien ze niet."""
    flow = (FLOWS / "release.yml").read_text(encoding="utf-8")
    jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n)+)", flow, flags=re.M))
    assert {"tests", "speed", "webkit", "zip", "package", "docker", "sign", "release"} <= set(jobs)
    for name in ("speed", "webkit"):
        assert "    if: github.event_name != 'push'\n" in jobs[name], name
    for name, body in jobs.items():
        needs = re.search(r"^    needs: (.+)$", body, flags=re.M)
        assert not needs or not {"speed", "webkit"} & set(re.findall(r"[a-z-]+", needs.group(1))), name


def test_jobs_that_run_tests_have_a_time_limit():
    """Een job die tests draait of iets bouwt heeft een tijdslimiet. Zonder limiet houdt een test die blijft hangen
    zes uur een runner bezet (de standaard van GitHub). En pytest zet ruim daarvoor in het logboek waar zo'n test mee
    bezig is."""
    flow = (FLOWS / "release.yml").read_text(encoding="utf-8")
    jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n)+)", flow, flags=re.M))
    limits = {}
    for name in ("tests", "speed", "webkit", "zip", "package", "docker", "sign-test"):
        limit = re.search(r"^    timeout-minutes: (\d+)$", jobs[name], flags=re.M)
        assert limit and 10 <= int(limit.group(1)) <= 60, name
        limits[name] = int(limit.group(1))
    seconds = re.search(r"^faulthandler_timeout = (\d+)$", (ROOT / "pytest.ini").read_text(encoding="utf-8"), flags=re.M)
    assert seconds and 600 <= int(seconds.group(1)) <= 60 * min(limits[name] for name in ("tests", "speed", "package")) / 2


def test_style_check_has_its_settings():
    text = (ROOT / "ruff.toml").read_text(encoding="utf-8")
    for rule in ('"E9"', '"F"', '"BLE001"'):
        assert rule in text
    flow = (FLOWS / "release.yml").read_text(encoding="utf-8")
    assert "python -m ruff check" in flow and "tools/ci/lint.lock" in flow
