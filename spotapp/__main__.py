"""Start de app:  python -m spotapp  [--port 8765] [--demo]"""
import argparse
import logging
import os
import socket
import sys
import threading
import webbrowser

import uvicorn

from . import i18n
from .i18n import tr


def _bind(host: str, port: int) -> socket.socket | None:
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
    if sys.platform != "win32":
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
    ap.add_argument("--host", default="127.0.0.1", help=tr("0.0.0.0 om ook vanaf telefoon/laptop te openen"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=None, help=tr("map voor database en NZB-cache (standaard ./data)"))
    ap.add_argument("--demo", action="store_true", help=tr("vul de database met voorbeeldspots om de app te proberen"))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--allow-host", action="append", default=[], metavar=tr("NAAM"),
                    help=tr("extra naam waarmee je de app opent, bijv. via een reverse proxy "
                            "(127.0.0.1, localhost en de naam van deze pc mogen altijd)"))
    args = ap.parse_args()
    if args.data:
        os.environ["SPOTAPP_DATA"] = args.data
    if args.allow_host:
        os.environ["SPOTAPP_ALLOW_HOSTS"] = ",".join(args.allow_host)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    url = f"http://127.0.0.1:{args.port}"
    try:
        main_sock = _bind(args.host, args.port)
    except OSError:
        print(tr("Poort {port} is al in gebruik: Spotvervanger draait waarschijnlijk al. Ik open {url}",
                 port=args.port, url=url))
        if not args.no_browser:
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

    from .app import create_app
    app = create_app(demo=args.demo)
    choice = app.state.db.settings().get("language")
    if i18n.known(choice):  # gekozen in Instellingen
        i18n.use(choice)
    if args.demo:
        print(tr("Demo: {n} voorbeeldspots toegevoegd", n=app.state.demo_added))
    print(tr("Spotvervanger draait op {url}  (stoppen: Ctrl+C of dit venster sluiten)", url=url))
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    make_server(app).run(sockets=sockets)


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


def make_server(app) -> uvicorn.Server:
    config = uvicorn.Config(app, log_level="warning", timeout_keep_alive=120)
    config.load()
    config.http_protocol_class = _nodelay(config.http_protocol_class)
    return uvicorn.Server(config)


if __name__ == "__main__":
    main()
