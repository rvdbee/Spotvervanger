"""Docker (sinds 9.4): wat er in het image anders is dan op Windows.

- Geen 'pc zelf': ook 127.0.0.1 moet inloggen (runtime.local_pc), anders komt met network_mode: host elk proces op
  de NAS zonder wachtwoord binnen.
- Het eerste wachtwoord via een eenmalige instellink uit het log, --set-password of SPOTAPP_PASSWORD_FILE.
- /healthz en python -m spotapp --healthcheck voor de HEALTHCHECK van het image.
- Bijwerken gaat via de image; SABnzbd op 'localhost' krijgt een uitleg; namen via SPOTAPP_ALLOW_HOSTS en
  SPOTAPP_HTTPS_NAMES; X-Forwarded-For alleen van SPOTAPP_TRUSTED_PROXIES.
- De opstarter (spotapp/supervise.py) start opnieuw na code 75 en stopt netjes bij docker stop.

Alles hier zet SPOTAPP_RUNTIME=docker, zoals het image; zonder die variabele blijft alles zoals in 9.3b10
(tests/test_runtime.py en de rest van de tests).
"""
import logging
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import __main__ as main
from spotapp import auth as authmod
from spotapp import runtime, supervise, tlscert
from spotapp.app import create_app
from spotapp.auth import COOKIE, Auth
from spotapp.db import DB
from spotapp.sab import Sab, SabError, SabNotRunning
from spotapp.update import Updater

PW = "lange zin met woorden"
NAS = ("192.168.1.20", 50000)
ROOT = Path(__file__).resolve().parent.parent


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def docker(monkeypatch):
    monkeypatch.setenv(runtime.ENV, "docker")
    for name in ("SPOTAPP_ALLOW_HOSTS", "SPOTAPP_HTTPS_NAMES", "SPOTAPP_TRUSTED_PROXIES", "SPOTAPP_PASSWORD_FILE",
                 "SPOTAPP_PORT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def env(docker, tmp_path):
    clock = Clock()
    authz = Auth(tmp_path, clock=clock)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, auth=authz)
    return app, authz, clock


def inside(app):
    """Van 127.0.0.1, zoals de healthcheck of een proces met network_mode: host."""
    return TestClient(app, base_url="http://127.0.0.1:8765")


def lan(app, ip=NAS):
    return TestClient(app, base_url="http://192.168.1.10:8765", client=ip)


def setup(c, token, pw=PW):
    return c.post("/api/auth/setup", json={"token": token, "password": pw})


# ---------- geen 'pc zelf' ----------
def test_no_this_pc_in_docker(env):
    app, authz, _ = env
    c = inside(app)
    assert c.get("/", follow_redirects=False).headers["location"] == "/login"
    r = c.get("/api/status")
    assert r.status_code == 401 and r.json()["auth"] == "setup" and "docker logs" in r.json()["detail"]
    a = c.get("/api/auth").json()
    assert a["required"] is True and a["here"] is False and a["docker"] is True and a["setup"] is False
    assert not authmod.from_this_pc("127.0.0.1", {})


def test_without_docker_this_pc_stays_as_it_was(monkeypatch, tmp_path):
    monkeypatch.delenv(runtime.ENV, raising=False)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False,
                     auth=Auth(tmp_path))
    a = inside(app).get("/api/auth").json()
    assert a["required"] is False and a["here"] is True and "docker" not in a
    assert inside(app).post("/api/auth/setup", json={"token": "x", "password": PW}).status_code == 404


# ---------- instellink ----------
def test_setup_link_sets_the_first_password_once(env):
    app, authz, _ = env
    token = authz.new_setup_link()
    c = lan(app)
    assert c.get("/api/auth").json()["setup"] is True
    assert setup(c, "verkeerd").status_code == 403
    r = setup(c, token, "kort")  # te zwak: melding, en de link blijft werken
    assert r.status_code == 400 and authz.setup_pending
    r = setup(c, token)
    assert r.status_code == 200 and r.json()["ok"] is True and COOKIE in r.cookies
    assert authz.has_password and not authz.setup_pending
    assert c.get("/api/status").status_code == 200  # meteen ingelogd
    assert setup(lan(app, ("192.168.1.30", 50000)), token).status_code == 409  # werkt maar één keer
    assert lan(app, ("192.168.1.30", 50000)).post("/api/login", json={"password": PW}).status_code == 200


def test_setup_link_expires_after_an_hour(env):
    app, authz, clock = env
    token = authz.new_setup_link()
    clock.now += authmod.SETUP_SECONDS + 1
    assert not authz.setup_pending
    assert setup(lan(app), token).status_code == 403 and not authz.has_password


def test_new_setup_link_replaces_the_old_one(env):
    app, authz, _ = env
    old = authz.new_setup_link()
    new = authz.new_setup_link()
    assert setup(lan(app), old).status_code == 403
    assert setup(lan(app), new).status_code == 200


def test_setup_link_guessing_is_slowed_down(env):
    app, authz, _ = env
    token = authz.new_setup_link()
    c = lan(app)
    for _ in range(authmod.FREE_FAILS):
        assert setup(c, "geraden").status_code == 403
    assert setup(c, token).status_code == 429  # ook met de goede code even niet
    assert setup(lan(app, ("192.168.1.31", 50000)), token).status_code == 200


def test_only_the_hash_of_the_setup_code_is_stored(env, tmp_path):
    _, authz, _ = env
    token = authz.new_setup_link()
    stored = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    assert token.encode() not in stored


def test_setup_link_in_the_log(env, capsys, monkeypatch):
    _, authz, _ = env
    monkeypatch.setenv("SPOTAPP_HTTPS_NAMES", "nas.local,192.168.1.10")
    main._print_setup_link(authz, 8765, True)
    out = capsys.readouterr().out
    assert "https://nas.local:8765/login#setup=" in out and authz.setup_pending
    monkeypatch.delenv("SPOTAPP_HTTPS_NAMES")
    main._print_setup_link(authz, 9000, False)
    out = capsys.readouterr().out
    assert "http://adres-van-je-NAS:9000/login#setup=" in out and "--set-password" in out


def test_reset_password_in_docker_prints_a_new_link(env, capsys):
    _, authz, _ = env
    authz.set_password(PW)
    assert main._password_command(authz, set_new=False) == 0
    assert not authz.has_password and authz.setup_pending
    assert "/login#setup=" in capsys.readouterr().out


# ---------- wachtwoord uit een bestand (Docker secret) ----------
def test_password_file(env, tmp_path, monkeypatch, caplog):
    app, authz, _ = env
    secret = tmp_path / "secret.txt"
    secret.write_text(PW + "\n")
    monkeypatch.setenv("SPOTAPP_PASSWORD_FILE", str(secret))
    main._password_file(authz)
    assert authz.has_password
    c = lan(app)
    assert c.post("/api/login", json={"password": PW}).status_code == 200
    main._password_file(authz)  # hetzelfde wachtwoord: niemand uitgelogd
    assert c.get("/api/status").status_code == 200
    secret.write_text("een heel ander wachtwoord")
    main._password_file(authz)  # gewijzigd: iedereen opnieuw inloggen
    assert c.get("/api/status").status_code == 401
    assert c.post("/api/login", json={"password": "een heel ander wachtwoord"}).status_code == 200
    assert PW.encode() not in b"".join(p.read_bytes() for p in tmp_path.rglob("*.db"))
    with caplog.at_level(logging.ERROR):
        secret.write_text("kort")
        main._password_file(authz)  # te zwak: niet gebruikt, het oude blijft
        monkeypatch.setenv("SPOTAPP_PASSWORD_FILE", str(tmp_path / "bestaat-niet"))
        main._password_file(authz)
    assert authz._matches("een heel ander wachtwoord")
    assert "SPOTAPP_PASSWORD_FILE" in caplog.text


def test_sync_password_strips_only_the_line_end(tmp_path):
    authz = Auth(tmp_path)
    assert authz.sync_password(PW + "\r\n") is True
    assert authz._matches(PW) and authz.sync_password(PW) is False


# ---------- healthcheck ----------
def test_healthz_is_public_and_says_only_ok(env):
    app, authz, _ = env
    for c in (inside(app), lan(app)):
        r = c.get("/healthz")
        assert r.status_code == 200 and r.text == "ok"
    authz.set_password(PW)
    assert lan(app).get("/healthz").text == "ok"


def _serve(app, https=None):
    sock = main._bind("127.0.0.1", 0)
    port = sock.getsockname()[1]
    server = main.make_server(app, https)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, port


def test_healthcheck_command(env, tmp_path):
    app, _, _ = env
    server, thread, port = _serve(app)
    try:
        assert main.healthcheck(port, tmp_path) == 0
    finally:
        server.should_exit = True
        thread.join(10)
    assert main.healthcheck(port, tmp_path) == 1  # niets luistert meer


def test_healthcheck_with_https(env, tmp_path):
    app, authz, _ = env
    https = main._https(authz, tmp_path)
    assert https["on"]
    app.state.https = https
    server, thread, port = _serve(app, https)
    try:
        assert main.healthcheck(port, tmp_path) == 0  # http -> doorverwijzing -> https met het eigen certificaat
        other = tmp_path / "ander"
        (other / "https").mkdir(parents=True)
        cert, _, _ = tlscert.make(["iemand-anders"], [])
        (other / "https" / "cert.pem").write_bytes(cert)
        assert main.healthcheck(port, other) == 1  # een ander certificaat: niet vertrouwd
    finally:
        server.should_exit = True
        thread.join(10)


# ---------- reverse proxy ----------
def _proxy_mw(server):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    app = server.config.loaded_app
    while not isinstance(app, ProxyHeadersMiddleware):
        app = app.app
    return app


def test_trusted_proxies(docker, monkeypatch, tmp_path):
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False,
                     auth=Auth(tmp_path))
    assert runtime.trusted_proxies() == []
    mw = _proxy_mw(main.make_server(app))
    assert "127.0.0.1" not in mw.trusted_hosts  # in Docker standaard niemand
    monkeypatch.setenv("SPOTAPP_TRUSTED_PROXIES", "172.18.0.0/16, 10.0.0.2")
    assert runtime.trusted_proxies() == ["172.18.0.0/16", "10.0.0.2"]
    mw = _proxy_mw(main.make_server(app))
    assert "172.18.0.5" in mw.trusted_hosts and "10.0.0.2" in mw.trusted_hosts
    assert "10.0.0.3" not in mw.trusted_hosts and "127.0.0.1" not in mw.trusted_hosts
    monkeypatch.delenv(runtime.ENV)
    monkeypatch.delenv("SPOTAPP_TRUSTED_PROXIES")
    assert runtime.trusted_proxies() is None
    assert "127.0.0.1" in _proxy_mw(main.make_server(app)).trusted_hosts  # buiten Docker zoals altijd


# ---------- namen en certificaat ----------
def test_host_names(docker, monkeypatch, tmp_path):
    def app_with(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False,
                          auth=Auth(tmp_path))
    nas = TestClient(app_with(), base_url="http://nas.local:8765", client=NAS)
    r = nas.get("/api/auth")
    assert r.status_code == 403 and "SPOTAPP_ALLOW_HOSTS" in r.text and "--allow-host" not in r.text
    assert TestClient(app_with(), base_url="http://192.168.1.10:8765", client=NAS).get("/api/auth").status_code == 200
    for key in ("SPOTAPP_ALLOW_HOSTS", "SPOTAPP_HTTPS_NAMES"):
        monkeypatch.delenv("SPOTAPP_ALLOW_HOSTS", raising=False)
        monkeypatch.delenv("SPOTAPP_HTTPS_NAMES", raising=False)
        c = TestClient(app_with(**{key: "spot.thuis, nas.local"}), base_url="http://nas.local:8765", client=NAS)
        assert c.get("/api/auth").status_code == 200, key


def test_certificate_with_extra_names(tmp_path):
    authz = Auth(tmp_path)
    folder = tmp_path / "https"
    first = tlscert.ensure(folder, authz, {"3f2a1b4c5d6e"}, ["nas.local", "192.168.1.10", "geen naam!", ""])
    names = authz.cfg["https_self"]["names"]
    assert {"nas.local", "192.168.1.10", "localhost", "127.0.0.1"} <= set(names) and "geen naam!" not in names
    same = tlscert.ensure(folder, authz, {"ander-container-id"}, ["192.168.1.10", "NAS.local."])
    assert same["fingerprint"] == first["fingerprint"]  # nieuwe container, zelfde namen: zelfde certificaat
    assert tlscert.ensure(folder, authz, set())["fingerprint"] == first["fingerprint"]
    more = tlscert.ensure(folder, authz, set(), ["nas.local", "192.168.1.10", "spot.thuis"])
    assert more["fingerprint"] != first["fingerprint"] and "spot.thuis" in authz.cfg["https_self"]["names"]


def test_split_extra():
    names, ips = tlscert.split_extra(["Nas.Local.", "[::1]", "10.0.0.1", "*.thuis", "bad/name", "é.nl"])
    assert names == ["*.thuis", "nas.local"] and ips == ["10.0.0.1", "::1"]


# ---------- bijwerken, SABnzbd, instellingen ----------
def test_update_via_the_image(docker, tmp_path):
    info = Updater(DB(tmp_path / "s.db"), None, "9.4a1").info(local=True)
    assert info["can_install"] is False and "docker compose pull" in info["reason"]


def test_sab_on_localhost_gets_an_explanation(docker):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    for host in ("localhost", "127.0.0.1"):
        with pytest.raises(SabError) as e:
            Sab(f"http://{host}:{port}", "GEHEIM").version()
        assert "In Docker" in str(e.value) and "GEHEIM" not in str(e.value)
        assert not isinstance(e.value, SabNotRunning)


def test_pc_only_settings_are_refused(env):
    app, authz, _ = env
    authz.set_password(PW)
    c = inside(app)
    assert c.post("/api/login", json={"password": PW}).status_code == 200
    app.state.transfer.restart = lambda: None
    assert c.post("/api/restart").status_code == 403
    assert c.post("/api/auth/settings", json={"network": True, "current": PW}).status_code == 403
    a = c.get("/api/auth").json()
    assert a["docker"] is True and a["here"] is False


def test_listen_and_port(docker, monkeypatch):
    assert runtime.listen_host(None, False) == "0.0.0.0"
    assert runtime.port() == 8765
    monkeypatch.setenv("SPOTAPP_PORT", "9000")
    assert runtime.port() == 9000
    for bad in ("nul", "0", "70000"):
        monkeypatch.setenv("SPOTAPP_PORT", bad)
        assert runtime.port() == 8765


def test_data_folder_not_writable(docker, tmp_path, monkeypatch):
    assert main.data_problem(tmp_path / "data") is None and (tmp_path / "data").is_dir()
    assert not list((tmp_path / "data").iterdir())  # de schrijftest ruimt zichzelf op

    def refuse(self, data):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "write_bytes", refuse)
    msg = main.data_problem(tmp_path / "data")
    assert "chown" in msg and "user:" in msg and "Permission denied" in msg


# ---------- opstarter ----------
@pytest.fixture
def keep_signals():
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for s, h in saved.items():
        signal.signal(s, h)


def _child(tmp_path, body):
    script = tmp_path / "kind.py"
    script.write_text(textwrap.dedent(body))
    return [sys.executable, str(script), str(tmp_path / "teller.txt")]


def test_supervisor_restarts_after_code_75(tmp_path, keep_signals):
    cmd = _child(tmp_path, """
        import os, sys
        from pathlib import Path
        f = Path(sys.argv[1])
        n = int(f.read_text()) + 1 if f.exists() else 1
        f.write_text(str(n))
        assert os.environ["SPOTAPP_RESTART"] == "1"
        sys.exit(75 if n < 3 else 0)
    """)
    assert supervise.run([], command=cmd) == 0
    assert (tmp_path / "teller.txt").read_text() == "3"


def test_supervisor_passes_on_other_codes(tmp_path, keep_signals):
    assert supervise.run([], command=_child(tmp_path, "import sys; sys.exit(3)")) == 3
    assert supervise.exit_code(-signal.SIGTERM) == 128 + signal.SIGTERM and supervise.exit_code(0) == 0


def test_supervisor_stops_a_restart_loop(tmp_path, keep_signals, monkeypatch, capsys):
    monkeypatch.setattr(supervise, "MAX_QUICK", 3)
    cmd = _child(tmp_path, """
        import sys
        from pathlib import Path
        f = Path(sys.argv[1])
        f.write_text(str(int(f.read_text()) + 1 if f.exists() else 1))
        sys.exit(75)
    """)
    assert supervise.run([], command=cmd) == 1
    assert (tmp_path / "teller.txt").read_text() == "3" and "stopt" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="docker stop (SIGTERM) bestaat alleen buiten Windows")
@pytest.mark.parametrize("graceful", [True, False])
def test_supervisor_forwards_docker_stop(tmp_path, graceful):
    """docker stop stuurt SIGTERM naar proces 1 (de opstarter); die geeft het door en stopt met code 0, ook als
    de app het signaal na het netjes stoppen opnieuw opwerpt (zoals uvicorn)."""
    child = _child(tmp_path, f"""
        import signal, sys, time
        from pathlib import Path
        f = Path(sys.argv[1])
        def stop(signum, frame):
            f.write_text("netjes")
            if not {graceful}:
                signal.signal(signal.SIGTERM, signal.SIG_DFL)
                signal.raise_signal(signal.SIGTERM)
            sys.exit(0)
        signal.signal(signal.SIGTERM, stop)
        f.write_text("draait")
        while True:
            time.sleep(0.05)
    """)
    code = f"import sys; from spotapp import supervise; sys.exit(supervise.run([], command={child!r}))"
    p = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT)
    counter = tmp_path / "teller.txt"
    try:
        for _ in range(200):
            if counter.exists() and counter.read_text() == "draait":
                break
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        assert p.wait(20) == 0
    finally:
        if p.poll() is None:
            p.kill()
    assert counter.read_text() == "netjes"


def test_image_files():
    """Wat het image belooft: vaste basis (digest), installatie alleen uit het lock-bestand, niet als root,
    healthcheck, de opstarter als proces 1, en alles van de gebruiker in /data."""
    docker_file = (ROOT / "Dockerfile").read_text()
    assert "python:3.14.11-slim-trixie@sha256:" in docker_file
    assert "--require-hashes" in docker_file and "requirements.lock" in docker_file
    assert "--only-binary :all:" in docker_file
    assert "USER 1000:1000" in docker_file and 'VOLUME ["/data"]' in docker_file
    assert "SPOTAPP_RUNTIME=docker" in docker_file and "--healthcheck" in docker_file
    commands = "\n".join(line for line in docker_file.splitlines() if not line.lstrip().startswith("#"))
    assert "spotapp.supervise" in commands and "apt-get" not in commands  # niets van een Debian-spiegel
    ignore = [line for line in (ROOT / ".dockerignore").read_text().splitlines() if line and line[0] != "#"]
    assert ignore[0] == "*"  # alleen wat er nodig is gaat mee (geen data, .git of tests)
    compose = (ROOT / "docker" / "compose.yaml").read_text()
    for item in ("ghcr.io/rvdbee/spotvervanger", "/data", "stop_grace_period: 30s", "read_only: true",
                 "no-new-privileges", "cap_drop"):
        assert item in compose, item
    # Het voorbeeld van user: staat op de hoogte van image:, niet onder environment: (daar doet het niets)
    assert '\n    # user: "1026:100"\n' in compose.split("    # environment:")[0].split("container_name:")[1]
    # Het logo voor een NAS-dashboard: CasaOS leest het compose-bestand, Unraid het label, en het plaatje bestaat
    icon = "https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docs/assets/icon-256.png"
    assert f"  icon: {icon}\n" in compose.split("\nx-casaos:\n")[1] and "  main: spotvervanger\n" in compose
    assert f'net.unraid.docker.icon="{icon}"' in docker_file
    png = (ROOT / "docs" / "assets" / "icon-256.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[16:24] == (256).to_bytes(4, "big") * 2


# ---------- workflow en tags (release.yml, docker-publish.yml, docker/tags.py) ----------
def _tags_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("docker_tags", ROOT / "docker" / "tags.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tags_for_a_new_version():
    tags = _tags_module().tags
    assert tags("9.4a1", {}) == ["9.4a1", "beta"]
    assert tags("9.4b1", {"beta": "9.4a2", "latest": "9.2"}) == ["9.4b1", "beta"]  # 'latest' blijft stabiel
    assert tags("9.4", {"beta": "9.4rc1", "latest": "9.2", "9": "9.2"}) == ["9.4", "latest", "beta", "9"]
    assert tags("9.4.1", {}) == ["9.4.1", "latest", "beta", "9", "9.4"]
    assert tags("10.0", {"9": "9.4"}) == ["10.0", "latest", "beta", "10"]


def test_tags_never_go_back():
    tags = _tags_module().tags
    assert tags("9.4b2", {"beta": "9.4"}) == ["9.4b2"]               # na de stabiele 9.4 nog een oude bèta
    assert tags("9.3", {"latest": "9.4", "beta": "9.5b1", "9": "9.4"}) == ["9.3"]
    assert tags("9.4", {"latest": "9.4", "beta": "9.4"}) == ["9.4", "latest", "beta", "9"]  # opnieuw: gelijk mag
    assert tags("9.4b1", {"beta": "onzin"}) == ["9.4b1", "beta"]
    with pytest.raises(ValueError):
        tags("geen-versie", {})


def test_same_python_in_docker_and_windows():
    """Eén Python voor beide: de basis in de Dockerfile en de losse Python in de Windows-zip (EMBED_PYTHON)."""
    import re
    docker_file = (ROOT / "Dockerfile").read_text()
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    base = re.search(r"^FROM python:(\d+\.\d+\.\d+)-slim-\w+@sha256:[0-9a-f]{64} AS base$", docker_file, re.M)
    embed = re.search(r'^\s*EMBED_PYTHON: "(\d+\.\d+\.\d+)"', workflow, re.M)
    assert base and embed and base[1] == embed[1], (base and base[1], embed and embed[1])
    assert len(re.findall(r"^FROM ", docker_file, re.M)) == 3  # één basisregel (Dependabot), build en het image


def test_workflows_publish_nothing_before_a_release():
    """Een concept of testversie mag nooit openbaar in het register staan: release.yml mag niet naar ghcr.io,
    alleen docker-publish.yml, en die alleen bij een gepubliceerde release (of met de hand)."""
    import re
    flows = ROOT / ".github" / "workflows"
    release = (flows / "release.yml").read_text()
    assert "ghcr.io" not in "\n".join(l for l in release.splitlines() if not l.lstrip().startswith("#")
                                      and "spotvervanger:$APPVER" not in l and "oci://" not in l)
    assert "docker push" not in release and "packages: write" not in release
    assert "ubuntu-24.04-arm" in release  # ARM64 op een echte ARM-runner, niet nagebootst
    publish = (flows / "docker-publish.yml").read_text()
    on = publish[publish.index("\non:"):publish.index("\npermissions:")]
    assert "release:" in on and "types: [published]" in on and "push:" not in on and "pull_request" not in on
    # Publiceert release.yml zelf (RELEASE_AS_DRAFT "false"), dan start hij docker-publish.yml, en alleen dan
    start = release.index("gh workflow run docker-publish.yml")
    assert release.rindex('if [ -n "$DRAFT" ]', 0, start) > release.rindex("gh release create", 0, start)
    for flow in flows.glob("*.yml"):
        for use in re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", flow.read_text(), re.M):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", use), f"{flow.name}: {use} niet op commit-hash"


def test_signing_key_never_reaches_a_pull_request():
    """De geheime sleutel voor updates (UPDATE_SIGNING_KEY) mag alleen bij een job komen die uitsluitend op main
    draait, in de afgeschermde omgeving 'release'. Een pull request draait zijn eigen code, nog voor iemand die
    heeft beoordeeld: daar loopt 'sign-test' hetzelfde pad na met een wegwerpsleutel, zonder secret."""
    import re
    flows = ROOT / ".github" / "workflows"
    main_only = "if: github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
    seen = []
    for flow in sorted(flows.glob("*.yml")):
        text = flow.read_text(encoding="utf-8")
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        body = code[code.index("\njobs:"):]
        assert "secrets." not in code[:code.index("\njobs:")], f"{flow.name}: secret buiten een job"
        parts = re.split(r"^  ([\w-]+):\n", body, flags=re.M)[1:]
        for name, job in zip(parts[::2], parts[1::2]):
            if "secrets." not in job:
                continue
            seen.append((flow.name, name))
            assert "    environment: release\n" in job, f"{flow.name}: job {name} gebruikt een secret zonder omgeving"
            assert f"    {main_only}\n" in job, f"{flow.name}: job {name} met een secret kan buiten main draaien"
            assert "pull_request_target" not in text
    assert seen == [("release.yml", "sign")]  # het enige secret; een nieuw secret hoort hier bewust bij te komen
    release = (flows / "release.yml").read_text(encoding="utf-8")
    test = release[release.index("\n  sign-test:\n"):release.index("\n  sign:\n")]
    assert "if: github.event_name == 'pull_request' || github.ref != 'refs/heads/main'" in test
    assert "signing.generate_key(" in test and "UPDATE_SIGNING_KEY" not in test and "environment:" not in test
    real = release[release.index("\n  sign:\n"):release.index("\n  release:\n")]
    assert "signing.generate_key(" not in real  # op main nooit een wegwerpsleutel
    assert "needs: [zip, package, sign, docker]" in release  # zonder echte handtekening geen release


def test_release_workflow_publishes_an_existing_draft_only_when_told():
    """Een versie die eerst een concept was (9.6b2), wordt publiek onder hetzelfde nummer: de workflow vervangt de
    bestanden, zet de tekst en de commit goed en publiceert het bestaande concept. Staat RELEASE_AS_DRAFT op "true",
    of is de release al publiek, dan vervangt hij alleen de bestanden (een reparatie onder hetzelfde nummer)."""
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    step = release[release.index("- name: Onder Releases zetten"):]
    view, upload = step.index("--json isDraft -q .isDraft"), step.index("gh release upload")
    only_files = step.index('if [ "$ISDRAFT" = "false" ] || { [ "$ISDRAFT" = "true" ] && [ "$RELEASE_AS_DRAFT" = "true" ]; }; then')
    edit, create = step.index("gh release edit"), step.index("gh release create")
    publish = step.index("gh workflow run docker-publish.yml")
    assert view < upload < only_files < edit < create < publish
    assert step.rindex('if [ "$ISDRAFT" = "true" ]; then', 0, edit) > only_files
    line = step[edit:step.index("\n", step.index("\n", edit) + 1)]
    assert '--draft=false --target "$GITHUB_SHA"' in line and '--notes-file "$RUNNER_TEMP/notes.md" $PRE' in line
