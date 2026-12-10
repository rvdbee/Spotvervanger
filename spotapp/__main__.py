"""Start de app:  python -m spotapp  [--port 8765] [--demo]"""
import argparse
import getpass
import logging
import os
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
    ap.add_argument("--port", type=int, default=8765)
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
    args = ap.parse_args()
    if args.selftest:
        sys.exit(update.selftest_main())
    if args.data:
        os.environ["SPOTAPP_DATA"] = args.data
    if args.allow_host:
        os.environ["SPOTAPP_ALLOW_HOSTS"] = ",".join(args.allow_host)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data = Path(os.environ.get("SPOTAPP_DATA") or Path.cwd() / "data")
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
        print(tr("Spotvervanger {v} draait op {url}  (stoppen: Ctrl+C of dit venster sluiten)",
                 v=update.app_version(), url=url))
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
        server.run(sockets=sockets)
    except Exception as e:
        if trying and update.revert(lay, f"{type(e).__name__}: {e}"):
            log.exception(tr("Versie {v} start niet goed, terug naar de vorige versie", v=lay.version))
            sys.exit(update.RESTART_CODE)
        raise
    if getattr(app.state, "exit_code", 0):
        sys.exit(app.state.exit_code)


def listen_host(arg: str | None, authz: auth.Auth) -> str:
    """Waar de app luistert: --host, anders de instelling bij Beveiliging (zie runtime.listen_host)."""
    return runtime.listen_host(arg, authz.network)


def _password_command(authz: auth.Auth, set_new: bool) -> int:
    """python -m spotapp --set-password / --reset-password (start.bat --set-password): in het zwarte venster,
    voor als je het wachtwoord vergeten bent of geen browser op deze pc hebt (een server zonder scherm)."""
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


def _https(authz: auth.Auth, data: Path) -> dict:
    """Het certificaat klaarzetten (zie tlscert.py). Lukt dat niet, dan gewoon HTTP, met de fout in Instellingen
    en hier in het venster: liever zonder HTTPS dan helemaal niet."""
    try:
        from .app import pc_names
        info = tlscert.ensure(data / "https", authz, pc_names())
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(info["cert"], info["key"])  # klopt het paar?
    except Exception as e:  # noqa: BLE001
        log.error(tr("HTTPS kon niet worden gestart, de app draait nu zonder: {err}", err=f"{type(e).__name__}: {e}"))
        return {"on": False, "error": f"{type(e).__name__}: {e}"[:300]}
    return {"on": True, **info}


def _network_warning(authz: auth.Auth):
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
    tls = {"ssl_certfile": https["cert"], "ssl_keyfile": https["key"]} if https and https.get("on") else {}
    config = uvicorn.Config(app, log_level="warning", timeout_keep_alive=120, **tls)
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
    if wintray.is_child():
        _tray_child()
    else:
        main()
