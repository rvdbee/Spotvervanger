"""Start de app:  python -m spotapp  [--port 8765] [--demo]"""
from . import filenames

# Als allereerste, vóór de imports hieronder: een downloadprogramma kan bestanden van het pakket hernoemd hebben
# (_ssl.pyd heet dan _ssl.pyd.exe), en dan is bijna niets hieronder te laden. Zie spotapp/filenames.py.
filenames.check()

import argparse
import getpass
import logging
import os
import signal
import socket
import ssl
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from . import auth, httpsport, i18n, runtime, tlscert, transfer, update, wintray
from .i18n import tr

log = logging.getLogger("spotapp")


def _bind(host: str, port: int, wait: float = 0) -> socket.socket | None:
    """Luisteren op host:port. Met 'wait' (na een herstart) nog even blijven proberen als de poort bezet is."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return _bind_once(host, port)
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)


def _bind_once(host: str, port: int) -> socket.socket | None:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        s = socket.socket(family, socket.SOCK_STREAM)
    except OSError:
        return None
    if family == socket.AF_INET6:
        try:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        except (OSError, AttributeError):
            pass
    if not runtime.windows():  # onder Windows zou SO_REUSEADDR een tweede app op dezelfde poort toelaten
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((host, port))
    except OSError:
        s.close()
        raise
    s.listen(128)
    s.setblocking(False)
    return s


def main():
    i18n.use(i18n.system_lang())  # tot de database open is: de taal van de computer
    ap = argparse.ArgumentParser(description="Spotvervanger")
    ap.add_argument("--host", default=None, help=tr("0.0.0.0 om ook vanaf telefoon/laptop te openen"))
    ap.add_argument("--port", type=int, default=runtime.port())
    ap.add_argument("--data", default=None, help=tr("map voor database en NZB-cache (standaard ./data)"))
    ap.add_argument("--demo", action="store_true", help=tr("vul de database met voorbeeldspots om de app te proberen"))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--allow-host", action="append", default=[], metavar=tr("NAAM"),
                    help=tr("extra naam waarmee je de app opent, bijv. via een reverse proxy "
                            "(127.0.0.1, localhost en de naam van deze pc mogen altijd)"))
    ap.add_argument("--selftest", action="store_true", help=tr("alleen nagaan of deze versie kan starten (bij bijwerken)"))
    ap.add_argument("--https", action="store_true", help=tr("deze keer via HTTPS starten (zie Instellingen > Beveiliging)"))
    ap.add_argument("--no-https", action="store_true", help=tr("deze keer zonder HTTPS starten, ook als het aanstaat"))
    ap.add_argument("--set-password", action="store_true", help=tr("een wachtwoord voor de app instellen en stoppen"))
    ap.add_argument("--reset-password", action="store_true",
                    help=tr("het wachtwoord van de app wissen (vergeten) en stoppen"))
    ap.add_argument("--healthcheck", action="store_true",
                    help=tr("nagaan of de draaiende app antwoordt (voor de healthcheck van Docker)"))
    args = ap.parse_args()
    if args.selftest:
        sys.exit(update.selftest_main())
    if args.healthcheck:
        sys.exit(healthcheck(args.port, Path(args.data or os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")))
    if args.data:
        os.environ["SPOTAPP_DATA"] = args.data
    if args.allow_host:
        os.environ["SPOTAPP_ALLOW_HOSTS"] = ",".join(args.allow_host)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data = Path(os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")
    if runtime.docker():
        if not (args.set_password or args.reset_password):
            for line in user_lines(dict(os.environ)):
                print(line, flush=True)
        problem = data_problem(data)
        if problem:
            print(problem, file=sys.stderr)
            sys.exit(1)
    if args.set_password or args.reset_password:
        sys.exit(_password_command(auth.Auth(data), args.set_password))
    if not wintray.is_child() and wintray.wanted(data):
        # Pictogram in het systeemvak (Windows, zie wintray.py): de app draait dan zonder dit venster
        code = wintray.hand_off(data, sys.argv[1:])
        if code is not None:
            sys.exit(code)

    # Uit de Windows-zip (app\<versie>): na bijwerken of terugvallen start start.bat ons opnieuw
    lay = None if args.demo else update.layout()
    reason = lay.read("restart.txt") if lay else ""  # update, rollback of revert
    restarted = bool(reason)
    if restarted:
        lay.remove("restart.txt")
    if transfer.restart_flag(data, take=True):  # herstart om een geïmporteerde database in te zetten
        restarted = True
    trying = bool(lay and lay.read("pending.txt").lower() == lay.version.lower())  # net bijgewerkt

    try:
        authz = auth.Auth(data)  # wachtwoord, sessies en HTTPS-instelling (data/auth.db)
    except Exception as e:
        if trying and update.revert(lay, f"{type(e).__name__}: {e}"):
            log.exception(tr("Versie {v} start niet goed, terug naar de vorige versie", v=lay.version))
            sys.exit(update.RESTART_CODE)
        raise
    _password_file(authz)
    host_arg = args.host is not None
    args.host = listen_host(args.host, authz)
    https = _https(authz, data) if (authz.https or args.https) and not args.no_https else {"on": False}
    url = f"{'https' if https['on'] else 'http'}://127.0.0.1:{args.port}"
    try:
        main_sock = _bind(args.host, args.port, wait=30 if restarted else 0)
    except OSError:
        print(tr("Poort {port} is al in gebruik: Spotvervanger draait waarschijnlijk al. Ik open {url}",
                 port=args.port, url=url))
        if not args.no_browser and runtime.opens_browser():
            webbrowser.open(url)
        return
    sockets = [main_sock]
    # Ook op IPv6 (::1) luisteren: browsers proberen 'localhost' eerst via IPv6, en Windows
    # wacht dan bij iedere nieuwe verbinding tot die poging mislukt. Dat voelt traag.
    if args.host in ("127.0.0.1", "0.0.0.0"):
        try:
            six = _bind("::1", args.port)
            if six:
                sockets.append(six)
        except OSError:
            pass

    try:
        from .app import create_app
        app = create_app(demo=args.demo, layout=lay, auth=authz)
        app.state.https = https
        app.state.host_arg = host_arg
        ip = auth.ip_of(args.host)
        app.state.listen = "local" if args.host == "localhost" or (ip and ip.is_loopback) else "network"
        if app.state.listen == "network":
            _network_warning(authz)
        if reason == "update":  # de pagina meldt na het herladen dat het gelukt is
            app.state.updater.updated_from = lay.read("previous.txt")
        choice = app.state.db.settings().get("language")
        if i18n.known(choice):  # gekozen in Instellingen
            i18n.use(choice)
        if args.demo:
            print(tr("Demo: {n} voorbeeldspots toegevoegd", n=app.state.demo_added))
        if runtime.docker():
            print(tr("Spotvervanger {v} draait in Docker op poort {port} ({scheme}). Open hem via het adres van je NAS "
                     "of server, met de poort uit je compose-bestand.", v=update.app_version(), port=args.port,
                     scheme="https" if https["on"] else "http"))
            if not authz.has_password and authz.ask_network:
                _print_setup_link(authz, args.port, https["on"])
        elif wintray.is_child():  # zonder venster (systeemvak): dit komt in het logboek
            print(tr("Spotvervanger {v} draait op {url}", v=update.app_version(), url=url))
        else:
            print(running_text(update.app_version(), url))
            if app.state.listen == "local" and not runtime.has_display():
                print(no_display_text())
        if not args.no_browser and not restarted and runtime.opens_browser():
            # na bijwerken laadt de open pagina zichzelf opnieuw
            threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        server = make_server(app, https)
        app.state.updater.restart = lambda: _stop_for_restart(app, server)
        if lay or os.environ.get("SPOTAPP_RESTART") == "1" or wintray.is_child():
            # Alleen als iets ons opnieuw start (code 75): start.bat (Windows-zip of broncode), of zonder venster
            # wintray.child_exit
            app.state.transfer.restart = lambda: _stop_for_restart(app, server)
        if wintray.is_child():
            wintray.start_tray(app, server, url, update.app_version())
        if lay:
            threading.Thread(target=_mark_started, args=(server, app.state.updater), daemon=True).start()
        _stop_signals(server)
        server.run(sockets=sockets)
    except Exception as e:
        if trying and update.revert(lay, f"{type(e).__name__}: {e}"):
            log.exception(tr("Versie {v} start niet goed, terug naar de vorige versie", v=lay.version))
            sys.exit(update.RESTART_CODE)
        raise
    if getattr(app.state, "exit_code", 0):
        sys.exit(app.state.exit_code)


def running_text(version: str, url: str) -> str:
    """Wat er in het zwarte venster staat als de app draait (sinds 9.5 uitgebreider). Wie alleen een zwart venster
    ziet, denkt dat het niet werkt: het venster zegt daarom wat je moet doen (het adres openen als de browser niet
    vanzelf opengaat) en dat het open moet blijven."""
    return "\n".join([
        "",
        tr("Spotvervanger {v} draait.", v=version),
        "",
        "    " + tr("Open in je browser:  {url}", url=url),
        "    " + tr("(Meestal gaat de browser vanzelf open. Zo niet, typ dan dit adres in de adresbalk.)"),
        "",
        "    " + tr("Laat dit venster open zolang je Spotvervanger gebruikt."),
        "    " + tr("Stoppen: sluit dit venster of druk op Ctrl+C."),
        ""])


def no_display_text() -> str:
    """Linux zonder grafische omgeving (een server, een Raspberry Pi zonder scherm): er is hier geen browser, dus
    zeggen hoe je de app vanaf een andere computer opent."""
    return "\n".join([
        "    " + tr("Deze computer heeft geen grafische omgeving, dus hier gaat geen browser open."),
        "    " + tr("Openen vanaf een andere computer of je telefoon: stop met Ctrl+C, stel een wachtwoord in met"),
        "        ./start.sh --set-password",
        "    " + tr("en start daarna met"),
        "        ./start.sh --host 0.0.0.0",
        ""])


def _stop_signals(server):
    """Linux en macOS (niet in Docker, daar regelt supervise.py het): netjes stoppen bij Ctrl+C, bij het sluiten
    van het terminalvenster (SIGHUP) en bij 'kill' of systemd (SIGTERM). uvicorn vangt SIGINT en SIGTERM zelf af,
    stopt netjes en geeft het signaal daarna opnieuw af; zonder eigen afhandeling eindigt dat in een foutmelding
    (KeyboardInterrupt) of een afgebroken proces. SIGHUP kent uvicorn niet: zonder dit zou de app bij het sluiten
    van het venster midden in zijn werk worden afgebroken."""
    if runtime.windows() or runtime.docker() or threading.current_thread() is not threading.main_thread():
        return
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: None)  # uvicorn zet er zijn eigen afhandeling overheen zolang hij draait
    signal.signal(signal.SIGHUP, lambda *_: server.handle_exit(signal.SIGTERM, None))


def listen_host(arg: str | None, authz: auth.Auth) -> str:
    """Waar de app luistert: --host, anders de instelling bij Beveiliging (zie runtime.listen_host)."""
    return runtime.listen_host(arg, authz.network)


def _password_command(authz: auth.Auth, set_new: bool) -> int:
    """python -m spotapp --set-password / --reset-password (start.bat --set-password): in het zwarte venster,
    voor als je het wachtwoord vergeten bent of geen browser op deze pc hebt (een server zonder scherm).
    In Docker: docker exec -it spotvervanger spotvervanger --set-password (of --reset-password)."""
    if not set_new and runtime.docker():
        authz.remove_password()
        print(tr("Wachtwoord gewist en iedereen uitgelogd."))
        _print_setup_link(authz, runtime.port(), authz.https)
        return 0
    if not set_new:
        authz.remove_password()
        print(tr("Wachtwoord gewist en iedereen uitgelogd. Op deze pc kun je Spotvervanger nu zonder wachtwoord "
                 "openen en bij Instellingen > Beveiliging een nieuw instellen. Via het netwerk is er geen toegang "
                 "tot je dat doet."))
        return 0
    try:
        pw = getpass.getpass(tr("Nieuw wachtwoord (je ziet niet wat je typt): "))
        again = getpass.getpass(tr("Nog een keer: "))
    except (EOFError, KeyboardInterrupt):
        return 1
    if pw != again:
        print(tr("De twee wachtwoorden zijn niet gelijk. Er is niets gewijzigd."))
        return 1
    try:
        authz.set_password(pw)
    except auth.AuthError as e:
        print(tr(str(e)))
        return 1
    authz.end_all()
    print(tr("Wachtwoord ingesteld; iedereen moet opnieuw inloggen."))
    return 0


def _print_setup_link(authz: auth.Auth, port: int, https: bool):
    """Docker: zonder wachtwoord is de app dicht. Een eenmalige instellink in het log van de container (een uur
    geldig) laat je er een instellen. De code staat achter #, zodat hij niet in logboeken van proxy's komt."""
    names = runtime.env_list("SPOTAPP_HTTPS_NAMES") + runtime.env_list("SPOTAPP_ALLOW_HOSTS")
    host = names[0] if names else tr("adres-van-je-NAS")
    host = f"[{host}]" if ":" in host else host
    link = f"{'https' if https else 'http'}://{host}:{port}/login#setup={authz.new_setup_link()}"
    print(tr("Er is nog geen wachtwoord ingesteld. Open binnen een uur deze instellink (hij werkt één keer):"))
    print(f"    {link}")
    if not names:
        print(tr("Vervang adres-van-je-NAS door het IP-adres of de naam van je NAS of server, en gebruik de poort uit "
                 "je compose-bestand."))
    print(tr("Of stel het wachtwoord hier in: docker exec -it spotvervanger spotvervanger --set-password"))


def _password_file(authz: auth.Auth):
    """SPOTAPP_PASSWORD_FILE (een Docker secret): het wachtwoord uit dat bestand instellen. Alleen de hash wordt
    bewaard; staat er een ander wachtwoord in, dan geldt dat en moet iedereen opnieuw inloggen."""
    path = os.environ.get("SPOTAPP_PASSWORD_FILE", "").strip()
    if not path:
        return
    try:
        password = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        log.error(tr("SPOTAPP_PASSWORD_FILE kon niet worden gelezen: {err}", err=f"{type(e).__name__}: {e}"))
        return
    try:
        if authz.sync_password(password):
            log.info(tr("Wachtwoord ingesteld uit SPOTAPP_PASSWORD_FILE; iedereen moet opnieuw inloggen."))
    except auth.AuthError as e:
        log.error(tr("Het wachtwoord uit SPOTAPP_PASSWORD_FILE is niet gebruikt: {err}", err=tr(str(e))))


# Zo heten bij andere images de variabelen voor het nummer van de gebruiker en van de groep (PUID en PGID bij die van
# LinuxServer). USER erbij: een regel user: die in het compose-bestand per ongeluk onder environment: staat, wordt
# zonder foutmelding een variabele met die naam.
USER_VARS, GROUP_VARS = ("PUID", "UID", "USER"), ("PGID", "GID")


def user_lines(env: dict) -> list[str]:
    """Docker (sinds 10.1): als welke gebruiker de container draait, voor in het log. Staat er in de omgeving een
    ander nummer (zie USER_VARS), dan ook dat het niets doet en hoe het wel moet: de container start nooit als root,
    en zonder root kan hij niet zelf van gebruiker wisselen."""
    if not hasattr(os, "getuid"):
        return []
    uid, gid = os.getuid(), os.getgid()
    lines = [tr("De container draait als gebruiker {uid}:{gid}.", uid=uid, gid=gid)]
    used, want = [], {"user": uid, "group": gid}
    for name, value in sorted(env.items()):
        kind = "user" if name.upper() in USER_VARS else "group" if name.upper() in GROUP_VARS else ""
        first, _, second = str(value).strip().partition(":")
        if not kind or not first.isdecimal() or (second and not second.isdecimal()):
            continue   # iets anders, of een naam zoals USER=richard: die zet een computer zelf
        asked = {kind: int(first)}
        if kind == "user" and second:
            asked["group"] = int(second)
        if any(n and n != (uid if k == "user" else gid) for k, n in asked.items()):  # 0 (root) raden we nooit aan
            used.append(name)
            want.update({k: n for k, n in asked.items() if n})
    if used:
        lines.append(tr("Let op: {names} als omgevingsvariabele verandert de gebruiker niet. Zet in je compose-bestand "
                        "user: \"{want}\" op dezelfde hoogte als image: (dus niet onder environment:), of geef "
                        "--user {want} mee aan docker run. Maak de container daarna opnieuw aan (docker compose up -d).",
                        names=", ".join(used), want="{user}:{group}".format(**want)))
    return lines


def data_problem(data: Path) -> str | None:
    """Docker: kan de app in /data schrijven, en bij de bestanden die er al staan? Zo niet, dan precies wat je
    moet doen (de meest gestelde vraag bij containers op een NAS). Geeft None als het goed is."""
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / f".schrijftest-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as e:
        uid, gid = (os.getuid(), os.getgid()) if hasattr(os, "getuid") else ("?", "?")
        return tr("Spotvervanger kan niet schrijven in {path} ({err}). De app draait als gebruiker {uid}:{gid}. "
                  "Geef die gebruiker schrijfrechten op de map die je als /data koppelt, bijvoorbeeld met: "
                  "sudo chown -R {uid}:{gid} /pad/naar/die/map. Of zet bij user: in je compose-bestand het nummer "
                  "van de eigenaar van die map.", path=str(data), err=e.strerror or type(e).__name__, uid=uid, gid=gid)
    return foreign_files(data)


# Wat de app zelf in /data bewaart en waar hij in moet kunnen schrijven. Alleen daarnaar wordt gekeken. Een NAS zet
# er soms eigen mappen bij (lost+found, @eaDir, .zfs, #recycle), en in data/https mag een eigen certificaat staan
# dat alleen te lezen is: daar mag de start niet op stuklopen.
OWN_FILES = ("spots.db", "auth.db", "descriptions.db")   # ook de -wal en -shm die SQLite ernaast zet
OWN_FOLDERS = ("nzb-cache", "transfer")


def foreign_files(data: Path) -> str | None:
    """Docker (sinds 9.5): staan er in /data databases of mappen van de app waar de app niet bij kan? Dat gebeurt
    als de container eerst als een andere gebruiker heeft gedraaid (bijvoorbeeld eerst als 1000 en daarna met
    user: "568:568"): in de map zelf kan dan nog wel geschreven worden, maar de database is van de vorige
    gebruiker. Zonder deze controle kwam er later een onduidelijke fout van de database. Kijkt alleen naar de
    eigen databases (OWN_FILES) en mappen (OWN_FOLDERS) van de app: een handvol bestanden, dus de start blijft
    even snel."""
    if not hasattr(os, "getuid"):
        return None

    def blocked(p: Path) -> bool:
        try:
            need = os.R_OK | os.W_OK | (os.X_OK if p.is_dir() else 0)
            return not os.access(p, need)
        except OSError:
            return True

    own = [data / (name + extra) for name in OWN_FILES for extra in ("", "-wal", "-shm")]
    own += [data / name for name in OWN_FOLDERS]
    for q in own:
        try:
            if not os.path.lexists(q) or not blocked(q):
                continue
        except OSError:
            continue
        try:
            st = q.stat()
            owner = f"{st.st_uid}:{st.st_gid}"
        except OSError:
            owner = "?"
        uid, gid = os.getuid(), os.getgid()
        return tr("In {path} staan bestanden waar Spotvervanger niet bij kan, bijvoorbeeld {name} (van gebruiker "
                  "{owner}). De app draait nu als gebruiker {uid}:{gid}. Heeft de container eerder als een andere "
                  "gebruiker gedraaid? Maak de hele map van de huidige gebruiker met: sudo chown -R {uid}:{gid} "
                  "/pad/naar/die/map (de map die je als /data koppelt). Of zet bij user: in je compose-bestand "
                  "weer de vorige gebruiker.", path=str(data), name=str(q.relative_to(data)), owner=owner,
                  uid=uid, gid=gid)
    return None


def healthcheck(port: int, data: Path) -> int:
    """python -m spotapp --healthcheck (HEALTHCHECK in het Docker-image): antwoordt de draaiende app op /healthz?
    Via http, of via https als de app daarnaar doorverwijst (HTTPS staat aan). 0 = gezond, 1 = niet."""
    import httpx
    url = f"http://127.0.0.1:{port}/healthz"
    try:
        with httpx.Client(timeout=5, follow_redirects=False) as c:
            r = c.get(url)
        if r.is_redirect:  # HTTPS staat aan: vast op het eigen certificaat van de app (data/https/cert.pem)
            ctx = ssl.create_default_context(cafile=str(data / "https" / tlscert.CERT))
            ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
            ctx.check_hostname = False  # 127.0.0.1 staat niet in elk certificaat; het certificaat zelf ligt vast
            with httpx.Client(timeout=5, verify=ctx, follow_redirects=False) as c:
                r = c.get(f"https://127.0.0.1:{port}/healthz")
    except (httpx.HTTPError, OSError, ssl.SSLError) as e:
        print(f"Spotvervanger antwoordt niet: {type(e).__name__}: {e}")
        return 1
    if r.status_code == 200 and r.text.strip() == "ok":
        print("ok")
        return 0
    print(f"Spotvervanger antwoordt niet goed: HTTP {r.status_code}")
    return 1


def _https(authz: auth.Auth, data: Path) -> dict:
    """Het certificaat klaarzetten (zie tlscert.py). Lukt dat niet, dan gewoon HTTP, met de fout in Instellingen
    en hier in het venster: liever zonder HTTPS dan helemaal niet."""
    try:
        from .app import pc_names
        info = tlscert.ensure(data / "https", authz, pc_names(), runtime.env_list("SPOTAPP_HTTPS_NAMES"))
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(info["cert"], info["key"])  # klopt het paar?
    except Exception as e:  # noqa: BLE001
        log.error(tr("HTTPS kon niet worden gestart, de app draait nu zonder: {err}", err=f"{type(e).__name__}: {e}"))
        return {"on": False, "error": f"{type(e).__name__}: {e}"[:300]}
    return {"on": True, **info}


def _network_warning(authz: auth.Auth):
    if runtime.docker() and authz.ask_network:  # zonder wachtwoord: de instellink volgt hieronder
        return
    if not authz.ask_network:
        print(tr("Let op: via het netwerk kan iedereen Spotvervanger zonder wachtwoord gebruiken "
                 "(Instellingen > Beveiliging)."))
    elif not authz.has_password:
        print(tr("Let op: er is nog geen wachtwoord ingesteld. Telefoon of laptop krijgen pas toegang als je op "
                 "deze pc een wachtwoord instelt (Instellingen > Beveiliging)."))


def _stop_for_restart(app, server):
    """Na bijwerken of terugvallen: netjes stoppen (ook het ophaalproces), start.bat start ons opnieuw."""
    app.state.exit_code = update.RESTART_CODE
    server.should_exit = True


def _mark_started(server, updater):
    for _ in range(1200):
        if server.started:
            updater.mark_started()
            return
        if server.should_exit:
            return
        time.sleep(0.25)


def _nodelay(protocol_class):
    """Elk antwoord meteen versturen (TCP_NODELAY). Zonder dat houdt de computer het tweede stukje van
    een antwoord vast tot de browser het eerste bevestigd heeft, en de browser wacht daar even mee:
    gemeten ruim 40 ms bij elk verzoek na het eerste op een verbinding. asyncio zet het zelf niet aan
    op sockets die we zelf maken (zie _bind), en op Windows nooit."""
    class NoDelay(protocol_class):
        def connection_made(self, transport):
            try:
                transport.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except (AttributeError, OSError):
                pass
            super().connection_made(transport)
    return NoDelay


def make_server(app, https: dict | None = None) -> uvicorn.Server:
    kw = {"ssl_certfile": https["cert"], "ssl_keyfile": https["key"]} if https and https.get("on") else {}
    proxies = runtime.trusted_proxies()  # wie X-Forwarded-For mag zetten (None: zoals altijd, alleen 127.0.0.1)
    if proxies is not None:
        kw["forwarded_allow_ips"] = proxies
    config = uvicorn.Config(app, log_level="warning", timeout_keep_alive=120, **kw)
    config.load()
    config.http_protocol_class = _nodelay(config.http_protocol_class)
    if config.ssl is not None:  # TLS doen we zelf, zodat http:// op dezelfde poort een doorverwijzing krijgt
        config.http_protocol_class = _also_http(config.http_protocol_class, config.ssl, app)
        config.ssl = None
    return uvicorn.Server(config)


def _also_http(protocol_class, ssl_context, app):
    """Met HTTPS aan: http://... op dezelfde poort wordt doorgestuurd naar https://... (zie httpsport.py),
    in plaats van 'pagina niet bereikbaar'. Alleen naar namen die de app ook zelf accepteert."""
    from .app import host_allowed
    extra = getattr(app.state, "extra_hosts", frozenset())

    def make(**kw):
        return httpsport.Sniffer(lambda: protocol_class(**kw), ssl_context, lambda host: host_allowed(host, extra),
                                 kw["server_state"].connections)
    return make


def _tray_child():
    """Zonder venster (systeemvak, zie wintray.py): uitvoer naar het logboek, en bij stoppen zelf opnieuw starten
    (code 75) of een foutmelding op het scherm laten zien."""
    data = Path(os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")
    wintray.redirect_output(data)
    code, error = 0, ""
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, int) or e.code is None:
            code = e.code or 0
        else:
            code, error = 1, str(e.code)
            print(error)
    except BaseException as e:  # noqa: BLE001
        log.exception("Spotvervanger")
        code, error = 1, f"{type(e).__name__}: {e}"
    sys.exit(wintray.child_exit(code, error))


if __name__ == "__main__":
    # --selftest (proefstart bij bijwerken) moet altijd naar stdout schrijven: een app in het systeemvak (9.3b7 tot
    # en met 9.4b1) geeft SPOTAPP_TRAY_CHILD door aan de proefstart, en dan kwam "OK" in het logboek terecht.
    if wintray.is_child() and "--selftest" not in sys.argv[1:]:
        _tray_child()
    else:
        main()
