"""Antwoorden verkleinen (gzip) voor apparaten die via het netwerk meekijken (sinds 9.6b2).

Een lijst van 1.000 spots is ruim 300 KB en het script van de interface 150 KB. Verpakt is dat een kwart. Op
een telefoon via wifi scheelt dat weinig, via VPN of mobiel internet duidelijk meer.

Bewust beperkt:
- niet voor de browser op de pc zelf (127.0.0.1): daar kost het alleen rekentijd;
- alleen JSON van de app, het script en de opmaak. Niet de pagina zelf: daarin staat het CSRF-token, en een
  geheim hoort niet in een verpakt antwoord waarvan een ander de lengte kan zien (BREACH). De API is voor andere
  websites al gesloten (zie request_problem in app.py);
- niet de Newznab-API, afbeeldingen, NZB-bestanden en de export: die zijn al verpakt of gaan in delen;
- alleen een gewoon antwoord (200) waarvan de lengte vooraf bekend is, tussen 1 KB en 16 MB.

Zonder nieuw pakket: zlib zit in Python."""
from __future__ import annotations

import ipaddress
import zlib

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders

TYPES = {"application/json", "text/css", "text/javascript", "application/javascript"}
MIN_SIZE = 1024
MAX_SIZE = 16 * 1024 * 1024
LEVEL = 4               # 333 KB JSON wordt ruim 60 KB in een paar milliseconden; hoger levert weinig meer op
THREAD_SIZE = 128 * 1024  # grotere antwoorden in een werkdraad verpakken: de server blijft intussen antwoorden


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _gzip(data: bytes) -> bytes:
    c = zlib.compressobj(LEVEL, zlib.DEFLATED, 31)  # 31 = gzip-formaat
    return c.compress(data) + c.flush()


class Compress:
    def __init__(self, app, skip_paths: tuple[str, ...] = ()):
        self.app = app
        self.skip_paths = skip_paths

    def wanted(self, scope) -> bool:
        if scope["type"] != "http" or scope.get("method") == "HEAD":
            return False
        client = scope.get("client")
        if client and _loopback(client[0]):
            return False
        if scope.get("path", "").rstrip("/") in self.skip_paths:
            return False
        return "gzip" in Headers(scope=scope).get("accept-encoding", "").lower()

    async def __call__(self, scope, receive, send):
        if not self.wanted(scope):
            return await self.app(scope, receive, send)
        start = None          # de kopregels, vastgehouden tot het hele antwoord er is
        chunks: list[bytes] = []

        async def out(message):
            nonlocal start
            kind = message["type"]
            if kind == "http.response.start":
                headers = Headers(raw=message.get("headers", []))
                media = headers.get("content-type", "").partition(";")[0].strip().lower()
                size = headers.get("content-length", "")
                if (message["status"] == 200 and media in TYPES and "content-encoding" not in headers
                        and size.isdigit() and MIN_SIZE <= int(size) <= MAX_SIZE):
                    start = message
                    return
                return await send(message)
            if start is None or kind != "http.response.body":
                return await send(message)
            chunks.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            data = b"".join(chunks)
            packed = await run_in_threadpool(_gzip, data) if len(data) >= THREAD_SIZE else _gzip(data)
            first, start = start, None
            headers = MutableHeaders(raw=first["headers"])
            headers.add_vary_header("Accept-Encoding")
            if len(packed) < len(data):
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(packed))
                data = packed
            await send(first)
            await send({"type": "http.response.body", "body": data, "more_body": False})

        await self.app(scope, receive, out)
