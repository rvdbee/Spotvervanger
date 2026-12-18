"""Beveiliging van de webinterface (9.3b2, spotapp/auth.py): wachtwoord, sessies, CSRF, raden afremmen, wat er
zonder inloggen bereikbaar is, en HTTPS (spotapp/tlscert.py). De pc zelf (127.0.0.1) blijft zonder wachtwoord,
zoals altijd; via het netwerk vraagt de app er standaard om."""
import datetime as dt
import json
import socket
import ssl
import threading
import time

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from spotapp import __main__ as main
from spotapp import auth as authmod
from spotapp import tlscert
from spotapp.app import create_app
from spotapp.auth import COOKIE, Auth, AuthError
from spotapp.sab import Sab, SabError, SabNotRunning

PW = "lange zin met woorden"
PHONE = ("192.168.1.20", 50000)


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def quick_hash(monkeypatch):
    """Voor tests met honderden pogingen: Argon2id met weinig geheugen (de echte instelling kost 0,06 s per poging)."""
    from argon2 import PasswordHasher, Type
    monkeypatch.setattr(authmod, "HASHER", PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1, type=Type.ID))


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    authz = Auth(tmp_path, clock=clock)
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, auth=authz)
    return app, authz, clock


def pc(app):
    return TestClient(app, base_url="http://127.0.0.1:8765")


def phone(app, ip=PHONE):
    return TestClient(app, base_url="http://192.168.1.10:8765", client=ip)


def set_password(app, pw=PW):
    r = pc(app).post("/api/auth/settings", json={"password": pw})
    assert r.status_code == 200 and r.json()["changed"] is True, r.text
    return r


def login(c, pw=PW):
    return c.post("/api/login", json={"password": pw})


# ---------- de pc zelf: alles zoals het was ----------
def test_this_pc_needs_no_password(env):
    app, authz, _ = env
    c = pc(app)
    assert c.get("/").status_code == 200 and c.get("/api/status").status_code == 200
    assert c.get("/login", follow_redirects=False).headers["location"] == "/"  # inloggen is niet nodig
    a = c.get("/api/auth").json()
    assert a["required"] is False and a["here"] is True and a["password"] is False and a["ask_network"] is True
    assert c.get("/api/status").json()["login"] is False  # geen knop Uitloggen


def test_every_change_needs_the_csrf_token(env):
    app, authz, _ = env
    c = pc(app)
    for headers in ({"X-CSRF-Token": ""}, {"X-CSRF-Token": "fout"}, {"X-CSRF-Token": authz.csrf("iets anders")}):
        r = c.post("/api/blocked", json={"name": "Duinvos"}, headers=headers)
        assert r.status_code == 403 and r.json()["auth"] == "csrf"
    assert c.post("/api/blocked", json={"name": "Duinvos"},
                  headers={"X-CSRF-Token": authz.csrf(None)}).status_code == 200
    # Het token staat in de pagina (meta-tag), zodat app.js het kan meesturen; een andere website kan het niet lezen
    assert f'<meta name="csrf-token" content="{authz.csrf(None)}">' in c.get("/").text
    # GET verandert niets en heeft geen token nodig
    assert c.get("/api/settings", headers={"X-CSRF-Token": ""}).status_code == 200


def test_proxy_headers_count_as_network(env):
    """Een reverse proxy op deze pc stuurt X-Forwarded-For e.d. mee: dat is niet 'de pc zelf'."""
    app, _, _ = env
    c = pc(app)
    for h in ({"X-Forwarded-For": "8.8.8.8"}, {"Forwarded": "for=8.8.8.8"}, {"X-Real-IP": "8.8.8.8"}):
        r = c.get("/api/status", headers=h)
        assert r.status_code == 401 and r.json()["auth"] == "setup", h
    assert authmod.from_this_pc("::ffff:127.0.0.1", {}) and authmod.from_this_pc("::1", {})
    assert not authmod.from_this_pc("192.168.1.20", {}) and not authmod.from_this_pc("testclient", {})


# ---------- via het netwerk ----------
def test_network_closed_until_a_password_is_set(env):
    app, _, _ = env
    c = phone(app)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = c.get("/api/status")
    assert r.status_code == 401 and r.json()["auth"] == "setup" and "nog geen wachtwoord" in r.json()["detail"]
    page = c.get("/login")
    assert page.status_code == 200 and 'id="login-form"' in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    a = c.get("/api/auth").json()
    assert a == {"required": True, "logged_in": False, "password": False, "here": False, "csrf": a["csrf"], "wait": 0}
    assert c.get("/api/lang").status_code == 200 and c.get("/static/login.js").status_code == 200
    r = login(c)
    assert r.status_code == 409 and "nog geen wachtwoord" in r.json()["detail"]


def test_every_api_route_is_protected(env):
    """Zonder inloggen is via het netwerk alleen de inlogpagina met wat die nodig heeft bereikbaar."""
    app, _, _ = env
    set_password(app)
    c = phone(app)
    public = {("GET", "/login"), ("GET", "/api/auth"), ("POST", "/api/login"), ("POST", "/api/logout"),
              ("GET", "/api/lang"),
              ("POST", "/api/auth/setup"),  # 9.4: alleen in Docker en met de code uit het log (buiten Docker 404)
              ("GET", "/healthz")}          # 9.4: zegt alleen "ok" (healthcheck van Docker)
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path.replace("{messageid:path}", "abc@spot.net").replace("{namekey}", "x")
        for method in route.methods:
            if (method, route.path) in public:
                continue
            if route.path.startswith("/newznab/"):  # 9.6: Newznab-API, met een eigen API-key (test_newznab.py)
                r = c.request(method, path)
                assert r.status_code == 200 and b'<error code="910"' in r.content, (method, path)
                continue
            r = c.request(method, path, json={}, follow_redirects=False)
            assert r.status_code in (401, 303), (method, path, r.status_code)
            if path.startswith("/api/"):
                assert r.status_code == 401 and r.json()["auth"] == "login", (method, path)
            checked += 1
    assert checked > 40
    assert c.get("/docs", follow_redirects=False).status_code == 303  # ook wat FastAPI zelf aanbiedt


def test_login_session_and_logout(env, tmp_path):
    app, authz, _ = env
    set_password(app)
    c = phone(app)
    r = login(c, "verkeerd wachtwoord")
    assert r.status_code == 401 and r.json()["detail"] == "Onjuist wachtwoord"
    r = login(c)
    assert r.status_code == 200 and r.json()["ok"]
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie and "max-age=2592000" in cookie
    assert "secure" not in cookie  # gewone http: dan zou de browser hem niet terugsturen
    token = c.cookies[COOKIE]
    assert c.get("/api/status").json()["login"] is True and c.get("/").status_code == 200
    # Het CSRF-token hoort nu bij de sessie
    assert r.json()["csrf"] == c.get("/api/auth").json()["csrf"] != authz.csrf(None)
    assert c.post("/api/blocked", json={"name": "x"}, headers={"X-CSRF-Token": authz.csrf(None)}).status_code == 403
    assert c.post("/api/blocked", json={"name": "x"}).status_code == 200
    # Opgeslagen: alleen een hash van het cookie, en het wachtwoord alleen als Argon2id-hash
    raw = (tmp_path / "auth.db").read_bytes()
    assert token.encode() not in raw and PW.encode() not in raw
    assert authz.cfg["password"].startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    # Uitloggen: dit cookie werkt daarna nergens meer
    assert c.post("/api/logout").status_code == 200
    stolen = phone(app)
    stolen.cookies.set(COOKIE, token)
    assert stolen.get("/api/status").status_code == 401
    assert c.get("/api/status").status_code == 401


def test_login_never_reuses_an_old_session(env):
    app, authz, _ = env
    set_password(app)
    c = phone(app)
    login(c)
    first = c.cookies[COOKIE]
    login(c)
    assert c.cookies[COOKIE] != first and authz.session(first) is None and len(authz.sessions) == 1


def test_garbage_cookies_are_ignored(env):
    app, _, _ = env
    set_password(app)
    c = phone(app)
    for junk in ("", "x" * 5000, "../../etc", "%00%ff"):
        c.cookies.set(COOKIE, junk)
        assert c.get("/api/status").status_code == 401


def test_login_needs_the_csrf_token_too(env):
    app, _, _ = env
    set_password(app)
    r = phone(app).post("/api/login", json={"password": PW}, headers={"X-CSRF-Token": ""})
    assert r.status_code == 403 and r.json()["auth"] == "csrf"


# ---------- raden afremmen ----------
def test_guessing_is_slowed_down(env):
    app, authz, clock = env
    set_password(app)
    c = phone(app)
    for _ in range(authmod.FREE_FAILS):
        assert login(c, "fout fout fout").status_code == 401
    r = login(c)  # ook het goede wachtwoord niet, zolang je moet wachten
    assert r.status_code == 429 and r.headers["retry-after"] == "60" and r.json()["wait"] == 60
    assert "Probeer het over 60 seconden" in r.json()["detail"]
    assert c.get("/api/auth").json()["wait"] == 60  # de inlogpagina telt af
    assert login(phone(app, ("192.168.1.21", 1))).status_code == 200  # een ander apparaat merkt er niets van
    clock.now += 61
    assert login(c, "nog steeds fout").status_code == 401
    assert login(c).status_code == 429 and authz.wait_for("192.168.1.20", True) == 120  # steeds twee keer zo lang
    clock.now += 121
    assert login(c).status_code == 200
    assert authz.wait_for("192.168.1.20", True) == 0  # gelukt: weer met een schone lei


def test_wait_grows_to_at_most_an_hour(env, quick_hash):
    _, authz, clock = env
    authz.set_password(PW)
    waits = []
    for _ in range(13):
        with pytest.raises(AuthError):
            authz.check("fout", "10.0.0.5", True)
        waits.append(authz.wait_for("10.0.0.5", True))
        clock.now += waits[-1]
    assert waits[:5] == [0, 0, 0, 0, 60] and waits[5:9] == [120, 240, 480, 960] and waits[-3:] == [3600] * 3


def test_ipv6_counts_per_64(env):
    _, authz, _ = env
    assert authmod.client_key("2001:db8:1:2::1", False) == authmod.client_key("2001:db8:1:2:ffff::9", False)
    assert authmod.client_key("2001:db8:1:3::1", False) != authmod.client_key("2001:db8:1:2::1", False)
    assert authmod.client_key("127.0.0.1", True) == "pc"


def test_guessing_from_many_addresses(env, quick_hash):
    """Over alle netwerkadressen samen hooguit 100 pogingen per uur; op de pc zelf kun je dan nog wel in."""
    app, authz, clock = env
    set_password(app)
    pc(app).post("/api/auth/settings", json={"ask_local": True})
    for i in range(authmod.GLOBAL_FAILS):
        with pytest.raises(AuthError):
            authz.check("fout", f"10.1.{i // 250}.{i % 250}", True)
    r = login(phone(app, ("172.16.0.9", 1)))
    assert r.status_code == 429 and 3500 < r.json()["wait"] <= 3600
    assert login(pc(app)).status_code == 200


def test_simultaneous_attempts_count_at_once(env):
    """Veel pogingen tegelijk: ze tellen al mee voordat de (trage) controle klaar is."""
    _, authz, _ = env
    authz.set_password(PW)
    for _ in range(authmod.FREE_FAILS):
        authz._attempt("10.0.0.7", True)
    with pytest.raises(AuthError) as e:
        authz._attempt("10.0.0.7", True)
    assert e.value.status == 429


def test_memory_for_failed_attempts_is_limited(env, monkeypatch, quick_hash):
    _, authz, _ = env
    monkeypatch.setattr(authmod, "MAX_TRACKED", 50)
    authz.set_password(PW)
    for i in range(200):
        with pytest.raises(AuthError):
            authz.check("fout", f"10.2.{i // 250}.{i % 250}", True)
    assert len(authz._fails) <= 50 and len(authz._all_fails) <= authmod.GLOBAL_FAILS * 2


# ---------- sessies ----------
def test_automatic_logout_after_idle_time(env):
    app, authz, clock = env
    set_password(app)
    pc(app).post("/api/auth/settings", json={"idle_min": 15})
    c = phone(app)
    login(c)
    clock.now += 14 * 60
    assert c.get("/api/settings").status_code == 200  # gebruikt: de klok begint opnieuw
    clock.now += 14 * 60
    # Het automatisch verversen van de pagina telt niet als gebruik
    assert c.get("/api/status", headers={"X-Spotapp-Background": "1"}).status_code == 200
    clock.now += 2 * 60
    r = c.get("/api/status", headers={"X-Spotapp-Background": "1"})
    assert r.status_code == 401 and r.json()["auth"] == "login" and not authz.sessions
    assert pc(app).post("/api/auth/settings", json={"idle_min": 7}).status_code == 400  # alleen de vaste keuzes


def test_session_ends_after_30_days_anyway(env):
    app, authz, clock = env
    set_password(app)
    c = phone(app)
    login(c)
    for _ in range(29):
        clock.now += 86400
        assert c.get("/api/status").status_code == 200
    clock.now += 86400 + 1
    assert c.get("/api/status").status_code == 401


def test_sessions_survive_a_restart(env, tmp_path):
    """Na bijwerken start de app opnieuw: wie ingelogd was, blijft dat."""
    app, authz, clock = env
    set_password(app)
    c = phone(app)
    login(c)
    again = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False,
                       auth=Auth(tmp_path, clock=clock))
    c2 = phone(again)
    c2.cookies.set(COOKIE, c.cookies[COOKIE])
    assert c2.get("/api/status").status_code == 200
    assert c2.post("/api/blocked", json={"name": "x"}).status_code == 200  # ook het CSRF-token blijft geldig


def test_number_of_sessions_is_limited(env):
    _, authz, clock = env
    tokens = []
    for _ in range(authmod.MAX_SESSIONS + 5):
        clock.now += 1
        tokens.append(authz.new_session())
    assert len(authz.sessions) == authmod.MAX_SESSIONS
    assert authz.session(tokens[0]) is None and authz.session(tokens[-1])


def test_logout_everywhere(env):
    app, authz, _ = env
    set_password(app)
    a, b = phone(app), phone(app, ("192.168.1.30", 1))
    login(a)
    login(b)
    r = a.post("/api/auth/logout-all")
    assert r.status_code == 200 and r.json()["required"] is True
    assert a.get("/api/status").status_code == 401 and b.get("/api/status").status_code == 401


# ---------- Instellingen > Beveiliging ----------
def test_changing_the_password_over_the_network(env):
    app, authz, _ = env
    set_password(app)
    a, b = phone(app), phone(app, ("192.168.1.30", 1))
    login(a)
    login(b)
    r = a.post("/api/auth/settings", json={"password": "een ander lang wachtwoord"})
    assert r.status_code == 403 and r.json()["detail"] == "Vul je huidige wachtwoord in"
    r = a.post("/api/auth/settings", json={"password": "een ander lang wachtwoord", "current": "fout fout"})
    assert r.status_code == 403 and r.json()["detail"] == "Je huidige wachtwoord klopt niet"
    r = a.post("/api/auth/settings", json={"password": "een ander lang wachtwoord", "current": PW})
    assert r.status_code == 200 and r.json()["changed"] is True
    assert a.get("/api/status").status_code == 200  # wie het wijzigde, blijft ingelogd
    assert b.get("/api/status").status_code == 401  # de rest moet opnieuw inloggen
    assert login(b, PW).status_code == 401 and login(b, "een ander lang wachtwoord").status_code == 200


def test_forgotten_password_on_this_pc(env):
    """Op de pc zelf (zonder wachtwoordvraag daar) mag je een nieuw instellen zonder het oude."""
    app, _, _ = env
    set_password(app)
    r = pc(app).post("/api/auth/settings", json={"password": "helemaal nieuw wachtwoord"})
    assert r.status_code == 200 and r.json()["trusted"] is True
    assert login(phone(app), "helemaal nieuw wachtwoord").status_code == 200


def test_network_without_password_only_after_a_warning(env):
    app, authz, _ = env
    set_password(app)
    c = phone(app)
    login(c)
    r = c.post("/api/auth/settings", json={"ask_network": False, "current": PW})
    assert r.status_code == 400 and "risico" in r.json()["detail"] and authz.ask_network
    r = c.post("/api/auth/settings", json={"ask_network": False, "confirm": True})
    assert r.status_code == 403 and authz.ask_network  # ook het huidige wachtwoord
    r = c.post("/api/auth/settings", json={"ask_network": False, "confirm": True, "current": PW})
    assert r.status_code == 200 and not authz.ask_network
    other = phone(app, ("192.168.1.40", 1))
    assert other.get("/api/status").status_code == 200  # nu zonder inloggen
    # Weer aanzetten mag zonder wachtwoord (veiliger). Ingelogd ben je dan via het netwerk alleen met het
    # wachtwoord erbij (sinds 9.6.1b3); de telefoon die al ingelogd was, blijft dat.
    r = other.post("/api/auth/settings", json={"ask_network": True, "current": PW})
    assert r.status_code == 200 and authz.ask_network and other.get("/api/status").status_code == 200
    assert phone(app, ("192.168.1.41", 1)).get("/api/status").status_code == 401
    assert c.get("/api/status").status_code == 200


def test_password_on_this_pc_too(env):
    app, authz, _ = env
    r = pc(app).post("/api/auth/settings", json={"ask_local": True})
    assert r.status_code == 400 and r.json()["detail"] == "Stel eerst een wachtwoord in"
    me = pc(app)
    r = me.post("/api/auth/settings", json={"ask_local": True, "password": PW})
    assert r.status_code == 200 and authz.ask_local and r.json()["logged_in"] is True  # meteen ingelogd
    assert me.get("/api/status").status_code == 200
    someone = pc(app)  # een ander programma of iemand anders op deze pc
    assert someone.get("/api/status").status_code == 401
    assert someone.get("/", follow_redirects=False).headers["location"] == "/login"
    # Uitzetten vraagt nu het huidige wachtwoord, ook op de pc zelf
    assert me.post("/api/auth/settings", json={"ask_local": False}).status_code == 403
    assert me.post("/api/auth/settings", json={"ask_local": False, "current": PW}).status_code == 200
    assert someone.get("/api/status").status_code == 200


def test_remove_password(env):
    app, authz, _ = env
    set_password(app)
    c = phone(app)
    login(c)
    assert c.post("/api/auth/settings", json={"remove": True}).status_code == 403
    r = c.post("/api/auth/settings", json={"remove": True, "current": PW})
    assert r.status_code == 200 and r.json()["password"] is False and r.json()["logged_in"] is False
    assert not authz.sessions and c.get("/api/status").json()["auth"] == "setup"
    assert pc(app).get("/api/status").status_code == 200


@pytest.mark.parametrize("pw,why", [("kort", "minstens 8"), ("password", "makkelijk"), ("aaaaaaaaaaaa", "makkelijk"),
                                    (" spatie voor", "spatie"), ("x" * 1025, "te lang"), ("Spotvervanger", "makkelijk")])
def test_password_rules(env, pw, why):
    app, authz, _ = env
    r = pc(app).post("/api/auth/settings", json={"password": pw})
    assert r.status_code == 400 and why in r.json()["detail"] and not authz.has_password


def test_same_password_whatever_the_keyboard(env):
    """é als één teken of als e + accent: hetzelfde wachtwoord (Unicode NFC)."""
    _, authz, _ = env
    authz.set_password("café met taart")
    authz.check("café met taart", "x", True)


def test_security_settings_need_a_valid_session_over_the_network(env):
    app, _, _ = env
    set_password(app)
    r = phone(app).post("/api/auth/settings", json={"password": "nieuw wachtwoord 123"})
    assert r.status_code == 401


def test_auth_info_for_settings(env):
    app, _, _ = env
    a = pc(app).get("/api/auth").json()
    assert a["trusted"] is True and a["listen"] == "local" and a["available"] is True and a["sessions"] == 0
    assert a["https_info"]["on"] is False and a["idle_choices"] == list(authmod.IDLE_CHOICES)


def test_change_by_another_process_is_picked_up(env, tmp_path, monkeypatch):
    """python -m spotapp --reset-password terwijl de app draait: werkt meteen (binnen een seconde)."""
    app, authz, _ = env
    set_password(app)
    c = phone(app)
    login(c)
    monkeypatch.setattr(main.getpass, "getpass", lambda prompt="": "nieuw lang wachtwoord")
    assert main._password_command(Auth(tmp_path), set_new=True) == 0
    authz._checked = 0  # niet een seconde wachten
    assert c.get("/api/status").status_code == 401  # iedereen uitgelogd
    assert login(c, PW).status_code == 401 and login(c, "nieuw lang wachtwoord").status_code == 200
    assert main._password_command(Auth(tmp_path), set_new=False) == 0
    authz._checked = 0
    assert c.get("/api/status").json()["auth"] == "setup" and not authz.has_password


def test_set_password_command_checks_input(tmp_path, monkeypatch, capsys):
    answers = iter(["eerste wachtwoord", "tweede wachtwoord"])
    monkeypatch.setattr(main.getpass, "getpass", lambda prompt="": next(answers))
    assert main._password_command(Auth(tmp_path), set_new=True) == 1
    assert "niet gelijk" in capsys.readouterr().out
    monkeypatch.setattr(main.getpass, "getpass", lambda prompt="": "kort")
    assert main._password_command(Auth(tmp_path), set_new=True) == 1 and not Auth(tmp_path).has_password


def test_updates_only_from_this_pc_not_via_a_proxy(env):
    app, _, _ = env
    c = pc(app)
    assert c.get("/api/windows").json()["local"] is True
    assert c.get("/api/windows", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 401  # nog geen wachtwoord
    set_password(app)
    proxied = pc(app)
    assert login(proxied).status_code == 200
    assert proxied.get("/api/windows", headers={"X-Forwarded-For": "8.8.8.8"}).json()["local"] is False


def test_api_answers_are_not_cached(env):
    app, _, _ = env
    c = pc(app)
    assert c.get("/api/status").headers["cache-control"] == "no-store"
    assert c.get("/").headers["cache-control"] == "no-store"


# ---------- snelheid ----------
def test_checking_a_session_is_fast(env):
    """Het controleren gebeurt bij elk verzoek: dat moet de app niet merkbaar trager maken."""
    _, authz, _ = env
    token = authz.new_session()
    sid = authz.session(token)
    csrf = authz.csrf(sid)
    t0 = time.perf_counter()
    for _ in range(20_000):
        authz.session(token)
        authz.csrf_ok(sid, csrf)
    per_request = (time.perf_counter() - t0) / 20_000
    assert per_request < 0.0005, per_request  # gemeten zo'n 5 µs


def test_password_check_takes_a_moment_but_not_long(env):
    """Argon2id met 64 MiB: duur genoeg om raden af te remmen, snel genoeg om in te loggen."""
    _, authz, _ = env
    authz.set_password(PW)
    t0 = time.perf_counter()
    authz.check(PW, "x", True)
    assert 0.005 < time.perf_counter() - t0 < 3


# ---------- HTTPS ----------
def test_self_made_certificate_works_with_tls(tmp_path):
    cert, key, until = tlscert.make(["localhost", "mijn-pc"], ["127.0.0.1", "::1", "192.168.1.10"])
    (tmp_path / "c.pem").write_bytes(cert)
    (tmp_path / "k.pem").write_bytes(key)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    server.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    client = ssl.create_default_context(cafile=str(tmp_path / "c.pem"))  # vertrouwt alleen dit certificaat
    client.minimum_version = ssl.TLSVersion.TLSv1_2
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve():
        s, _ = listener.accept()
        with server.wrap_socket(s, server_side=True) as tls:
            tls.sendall(b"ok")
    threading.Thread(target=serve, daemon=True).start()
    with socket.create_connection(listener.getsockname()) as s, client.wrap_socket(s, server_hostname="mijn-pc") as tls:
        assert tls.recv(2) == b"ok"
        names = tls.getpeercert()["subjectAltName"]
    listener.close()
    assert ("DNS", "mijn-pc") in names and ("IP Address", "192.168.1.10") in names
    assert 396 <= (until - dt.datetime.now(dt.timezone.utc)).days <= 397
    fp = tlscert.fingerprint(cert)
    assert len(fp) == 95 and fp.count(":") == 31


def test_certificate_is_made_once_and_renewed_before_it_expires(tmp_path):
    authz = Auth(tmp_path)
    folder = tmp_path / "https"
    first = tlscert.ensure(folder, authz, {"mijn-pc"})
    assert first["self_made"] and (folder / "cert.pem").is_file()
    assert tlscert.ensure(folder, authz, {"mijn-pc"})["fingerprint"] == first["fingerprint"]  # hergebruikt
    authz.remember_cert({**authz.cfg["https_self"], "until": int(time.time()) + 10 * 86400})  # bijna verlopen
    assert tlscert.ensure(folder, authz, {"mijn-pc"})["fingerprint"] != first["fingerprint"]


def test_own_certificate_is_left_alone(tmp_path):
    authz = Auth(tmp_path)
    folder = tmp_path / "https"
    folder.mkdir()
    cert, key, _ = tlscert.make(["spot.example.nl"], [])
    (folder / "cert.pem").write_bytes(cert)
    (folder / "key.pem").write_bytes(key)
    info = tlscert.ensure(folder, authz, {"mijn-pc"})
    assert info["self_made"] is False and (folder / "cert.pem").read_bytes() == cert
    (folder / "key.pem").unlink()
    with pytest.raises(OSError):  # half: niet stilletjes overschrijven
        tlscert.ensure(folder, authz, {"mijn-pc"})


def test_https_start_falls_back_to_http_on_a_broken_certificate(tmp_path):
    authz = Auth(tmp_path)
    folder = tmp_path / "https"
    folder.mkdir()
    a, _, _ = tlscert.make(["a"], [])
    _, other_key, _ = tlscert.make(["b"], [])
    (folder / "cert.pem").write_bytes(a)
    (folder / "key.pem").write_bytes(other_key)  # hoort niet bij het certificaat
    out = main._https(authz, tmp_path)
    assert out["on"] is False and out["error"]


def test_https_end_to_end(tmp_path):
    """De echte server (uvicorn) met het zelfgemaakte certificaat; het cookie gaat dan alleen over HTTPS."""
    authz = Auth(tmp_path)
    https = main._https(authz, tmp_path)
    assert https["on"] and https["self_made"]
    app = create_app(db_path=str(tmp_path / "h.db"), data_dir=str(tmp_path), start_scheduler=False, auth=authz)
    app.state.https = https
    sock = main._bind("127.0.0.1", 0)
    port = sock.getsockname()[1]
    server = main.make_server(app, https)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        ctx = ssl.create_default_context(cafile=https["cert"])
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        import http.client
        conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=10)
        conn.request("GET", "/api/auth")
        r = conn.getresponse()
        data = json.loads(r.read())
        assert r.status == 200 and data["https_now"] is True and data["https_info"]["fingerprint"] == https["fingerprint"]
        authz.set_password(PW)
        conn.request("POST", "/api/auth/settings", body=json.dumps({"ask_local": True}),
                     headers={"Content-Type": "application/json", "X-CSRF-Token": data["csrf"],
                              "Host": f"127.0.0.1:{port}"})
        r = conn.getresponse()
        r.read()
        conn.close()
        assert r.status == 200 and "secure" in r.getheader("set-cookie").lower()
    finally:
        server.should_exit = True
        thread.join(10)


# ---------- SABnzbd draait niet (9.3b2) ----------
def test_clear_message_when_sab_is_not_running(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # niets luistert hier: de verbinding wordt geweigerd
    sab = Sab(f"http://127.0.0.1:{port}", "GEHEIM")
    with pytest.raises(SabNotRunning) as e:
        sab.version()
    assert "SABnzbd draait niet" in str(e.value) and "Start SABnzbd" in str(e.value) and "GEHEIM" not in str(e.value)
    assert isinstance(e.value, SabError)
    from spotapp import i18n
    token = i18n.use("en")
    try:
        assert i18n.tr_msg(str(e.value)).startswith("SABnzbd is not running (no connection to http://127.0.0.1:")
    finally:
        i18n.reset(token)


def test_queue_reports_sab_not_running(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    app = create_app(db_path=str(tmp_path / "q.db"), data_dir=str(tmp_path), start_scheduler=False)
    app.state.db.save_settings({"sab_url": f"http://127.0.0.1:{port}", "sab_apikey": "KEY"})
    q = pc(app).get("/api/queue").json()
    assert q["ok"] is False and q["down"] is True and "draait niet" in q["error"]


def test_http_on_the_https_port_is_sent_to_https(tmp_path):
    """Met HTTPS aan gaf http://... 'pagina niet bereikbaar'. Nu: een doorverwijzing naar https:// op dezelfde
    poort (307, niet onthouden), alleen voor namen die de app accepteert; HTTPS zelf werkt gewoon door."""
    import http.client
    authz = Auth(tmp_path)
    https = main._https(authz, tmp_path)
    app = create_app(db_path=str(tmp_path / "h.db"), data_dir=str(tmp_path), start_scheduler=False, auth=authz)
    app.state.https = https
    sock = main._bind("127.0.0.1", 0)
    port = sock.getsockname()[1]
    server = main.make_server(app, https)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        plain = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        plain.request("GET", "/?q=film")
        r = plain.getresponse()
        assert r.status == 307 and r.getheader("location") == f"https://127.0.0.1:{port}/?q=film"
        assert r.getheader("cache-control") == "no-store" and "set-cookie" not in {k.lower() for k, _ in r.getheaders()}
        r.read()
        plain.close()
        plain = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        plain.request("GET", "/", headers={"Host": f"aanvaller.example:{port}"})  # DNS-rebinding: niet doorsturen
        r = plain.getresponse()
        assert r.status == 400 and r.getheader("location") is None
        r.read()
        plain.close()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:  # geen HTTP en geen TLS: ophangen
            s.sendall(b"\x00\x01rommel\r\n\r\n")
            assert s.recv(100) == b""
        ctx = ssl.create_default_context(cafile=https["cert"])
        conn = http.client.HTTPSConnection("localhost", port, context=ctx, timeout=10)
        for _ in range(2):  # ook een tweede verzoek over dezelfde verbinding
            conn.request("GET", "/api/auth")
            r = conn.getresponse()
            assert r.status == 200 and json.loads(r.read())["https_now"] is True
        conn.close()
        idle = socket.create_connection(("127.0.0.1", port), timeout=10)  # zegt niets: houdt afsluiten niet op
        time.sleep(0.2)
    finally:
        server.should_exit = True
        thread.join(10)
    idle.close()
    assert not thread.is_alive()


def test_redirect_keeps_name_port_and_page_but_nothing_else():
    from spotapp.httpsport import redirect_for
    ok = lambda host: not host.startswith("aanvaller")  # noqa: E731

    def where(head: bytes) -> tuple[int, str | None]:
        answer = redirect_for(head, ok, "127.0.0.1:8765")
        if not answer:
            return 0, None
        status = int(answer.split(b" ", 2)[1])
        loc = [ln[10:].decode() for ln in answer.split(b"\r\n") if ln.startswith(b"Location: ")]
        return status, loc[0] if loc else None

    assert where(b"GET /spot/12?x=1 HTTP/1.1\r\nHost: mijn-pc:8765\r\n\r\n") == (307, "https://mijn-pc:8765/spot/12?x=1")
    assert where(b"GET / HTTP/1.1\r\nhOsT:  [::1]:8765 \r\n\r\n") == (307, "https://[::1]:8765/")
    assert where(b"GET / HTTP/1.0\r\n\r\n") == (307, "https://127.0.0.1:8765/")  # zonder Host: het eigen adres
    assert where(b"GET http://elders.example/ HTTP/1.1\r\nHost: mijn-pc\r\n\r\n") == (307, "https://mijn-pc/")
    assert where(b"GET //elders.example/x HTTP/1.1\r\nHost: mijn-pc\r\n\r\n") == (307, "https://mijn-pc/")
    assert where(b"GET / HTTP/1.1\r\nHost: aanvaller.example\r\n\r\n") == (400, None)
    assert where(b"GET / HTTP/1.1\r\nHost: mijn-pc@elders.example\r\n\r\n") == (400, None)
    assert where(b"GET / HTTP/1.1\r\nHost: a b\r\n\r\n") == (400, None)
    assert where(b"\x00\x01 geen http\r\n\r\n") == (0, None)


# ---------- ook bereikbaar via het netwerk: instelling in plaats van --host (9.3b9) ----------
def test_network_setting(env, tmp_path):
    """Bij Beveiliging aan te zetten, alleen op de pc zelf; geldt bij de volgende start. --host gaat voor."""
    app, authz, _ = env
    info = pc(app).get("/api/auth").json()
    assert info["network"] is False and info["host_arg"] is False and info["listen"] == "local"
    assert main.listen_host(None, authz) == "127.0.0.1"
    r = pc(app).post("/api/auth/settings", json={"network": True})
    assert r.status_code == 200 and r.json()["network"] is True and authz.network is True
    assert Auth(tmp_path).network is True  # bewaard in auth.db
    assert main.listen_host(None, authz) == "0.0.0.0"
    assert main.listen_host("127.0.0.1", authz) == "127.0.0.1"  # --host gaat voor
    assert main.listen_host("192.168.1.10", authz) == "192.168.1.10"
    # Niet vanaf het netwerk, ook niet ingelogd
    set_password(app)
    c = phone(app)
    assert login(c).status_code == 200
    r = c.post("/api/auth/settings", json={"network": False, "current": PW})
    assert r.status_code == 403 and authz.network is True
    # Met een wachtwoord ook op de pc (ask_local): eerst het huidige wachtwoord om hem aan te zetten
    assert pc(app).post("/api/auth/settings", json={"network": False}).status_code == 200
    assert pc(app).post("/api/auth/settings", json={"ask_local": True}).status_code == 200
    p = pc(app)
    assert login(p).status_code == 200
    assert p.post("/api/auth/settings", json={"network": True}).status_code == 403
    assert p.post("/api/auth/settings", json={"network": True, "current": PW}).status_code == 200
    assert authz.network is True


def test_restart_now(env):
    """Nu herstarten (Beveiliging): alleen op de pc zelf, en alleen als iets ons opnieuw start (start.bat of het
    systeemvak). Zonder nieuw browservenster (restart.flag)."""
    app, authz, _ = env
    assert pc(app).get("/api/auth").json()["can_restart"] is False
    assert pc(app).post("/api/restart").status_code == 409
    calls = []
    app.state.transfer.restart = lambda: calls.append(1)
    assert pc(app).get("/api/auth").json()["can_restart"] is True
    set_password(app)
    c = phone(app)
    assert login(c).status_code == 200
    assert c.post("/api/restart").status_code == 403
    assert pc(app).post("/api/restart").json() == {"ok": True}
    for _ in range(40):
        if calls:
            break
        time.sleep(0.05)
    assert calls == [1] and (app.state.transfer.dir / "restart.flag").exists()
