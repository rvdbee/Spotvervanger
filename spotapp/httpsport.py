"""HTTPS en HTTP op dezelfde poort. Staat HTTPS aan en typ je toch http://... in (of heb je een oude bladwijzer),
dan zag je 'pagina niet bereikbaar': de poort sprak alleen TLS en hing op. Nu kijkt de app naar het eerste byte
van een nieuwe verbinding. Een TLS-handdruk begint altijd met 0x16, een gewoon HTTP-verzoek met een letter
(GET, POST, ...). TLS gaat door naar de gewone versleutelde verbinding; HTTP krijgt alleen een doorverwijzing naar
hetzelfde adres met https:// en wordt dan gesloten. Over HTTP gaat verder niets: geen pagina, geen cookie.

Het overstappen op TLS halverwege een verbinding doet asyncio zelf ook zo (loop.start_tls); hier krijgt het
TLS-deel de bytes die we al gelezen hebben er meteen bij."""
import asyncio
import re
import socket
from asyncio import sslproto

TLS_HANDSHAKE = 0x16
WAIT = 60            # seconden: zo lang mag een nieuwe verbinding stil blijven (zoals asyncio's TLS-handdruk)
MAX_HEAD = 16 * 1024  # zo groot mag de kop van het HTTP-verzoek zijn
_REQUEST = re.compile(rb"([A-Z]{3,10}) (\S{1,4000}) HTTP/1\.[01]\r\n")
_HOST = re.compile(rb"\r\nhost:[ \t]*([^\r\n]*)", re.IGNORECASE)
_HOST_OK = re.compile(r"[A-Za-z0-9.\-]{1,253}(:\d{1,5})?|\[[0-9A-Za-z:.%]{2,60}\](:\d{1,5})?")
_PATH_OK = re.compile(r"/[\x21-\x7e]{0,3999}")


def redirect_for(head: bytes, host_ok, fallback_host: str) -> bytes:
    """Het antwoord op een gewoon HTTP-verzoek: 307 naar https:// met dezelfde naam, poort en pagina. 307 en
    no-store, zodat de browser het niet onthoudt: zet je HTTPS later weer uit, dan werkt http:// meteen weer.
    Alleen naar een naam die de app ook over HTTPS accepteert (host_ok), anders 400."""
    m = _REQUEST.match(head)
    if not m:
        return b""  # geen HTTP: gewoon ophangen
    target = m.group(2).decode("latin-1")
    path = target if _PATH_OK.fullmatch(target) and not target.startswith("//") else "/"
    h = _HOST.search(head)
    host = h.group(1).decode("latin-1").strip() if h else fallback_host
    if not (_HOST_OK.fullmatch(host) and host_ok(host)):
        return _response(400, "Bad Request", "Open Spotvervanger via https://\r\n")
    url = f"https://{host}{path}"
    return _response(307, "Temporary Redirect", f"Spotvervanger gebruikt HTTPS: {url}\r\n", url)


def _response(code: int, reason: str, body: str, location: str = "") -> bytes:
    data = body.encode("utf-8")
    lines = [f"HTTP/1.1 {code} {reason}"]
    if location:
        lines.append(f"Location: {location}")
    lines += ["Cache-Control: no-store", "Content-Type: text/plain; charset=utf-8",
              f"Content-Length: {len(data)}", "Connection: close", "", ""]
    return "\r\n".join(lines).encode("latin-1") + data


class Sniffer(asyncio.Protocol):
    """Leest het begin van een nieuwe verbinding en beslist: TLS of een doorverwijzing."""

    def __init__(self, make_app_protocol, ssl_context, host_ok, connections):
        self.make_app_protocol, self.ssl_context, self.host_ok = make_app_protocol, ssl_context, host_ok
        self.connections = connections if connections is not None else set()
        self.transport = None
        self.buf = bytearray()
        self.timer = None
        self.decided = False

    # ---- asyncio ----
    def connection_made(self, transport):
        self.transport = transport
        try:  # elk antwoord meteen versturen, zie __main__._nodelay
            transport.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except (AttributeError, OSError):
            pass
        self.connections.add(self)
        self.timer = asyncio.get_running_loop().call_later(WAIT, self.shutdown)

    def data_received(self, data):
        if self.decided:
            return
        self.buf += data
        if self.buf[0] == TLS_HANDSHAKE:
            self._to_tls()
        elif b"\r\n\r\n" in self.buf or len(self.buf) > MAX_HEAD:
            self._redirect()

    def eof_received(self):
        return False  # verbinding dicht

    def connection_lost(self, exc):
        self._forget()

    # ---- voor uvicorn (afsluiten) ----
    def shutdown(self):
        self._forget()
        if self.transport is not None and not self.decided:
            self.decided = True
            self.transport.close()

    # ---- intern ----
    def _forget(self):
        self.connections.discard(self)
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def _to_tls(self):
        self.decided = True
        self._forget()
        loop = asyncio.get_running_loop()
        tls = sslproto.SSLProtocol(loop, self.make_app_protocol(), self.ssl_context, None, server_side=True)
        self.transport.set_protocol(tls)
        tls.connection_made(self.transport)  # begint de handdruk; uvicorn krijgt de verbinding als die klaar is
        feed(tls, bytes(self.buf))
        self.buf = bytearray()

    def _redirect(self):
        self.decided = True
        self._forget()
        head = bytes(self.buf[:MAX_HEAD])
        self.buf = bytearray()
        sock = self.transport.get_extra_info("sockname") or ("127.0.0.1", 0)
        here = f"[{sock[0]}]:{sock[1]}" if ":" in str(sock[0]) else f"{sock[0]}:{sock[1]}"
        answer = redirect_for(head, self.host_ok, here)
        if answer:
            self.transport.write(answer)
        self.transport.close()  # na het versturen


def feed(protocol, data: bytes):
    """Al gelezen bytes aan een protocol geven, zoals de transportlaag dat zelf zou doen."""
    if not isinstance(protocol, asyncio.BufferedProtocol):
        protocol.data_received(data)
        return
    view = memoryview(data)
    while view:
        buf = protocol.get_buffer(len(view))
        n = min(len(buf), len(view))
        if not n:
            raise RuntimeError("protocol gaf een lege buffer")
        buf[:n] = view[:n]
        protocol.buffer_updated(n)
        view = view[n:]
