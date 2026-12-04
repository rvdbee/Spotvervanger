"""Minimale NNTP-client (Python 3.13 heeft geen nntplib meer)."""
from __future__ import annotations

import socket
import ssl
import threading

from .i18n import N_


class NNTPError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(f"{code} {msg}")
        self.code = code
        self.msg = msg


class NNTP:
    def __init__(self, host: str, port: int = 563, use_ssl: bool = True,
                 user: str = "", password: str = "", timeout: float = 30.0):
        self.host, self.port, self.use_ssl = host, port, use_ssl
        self.user, self.password, self.timeout = user, password, timeout
        self.sock = None
        self.f = None
        self.lock = threading.Lock()

    # --- verbinding ---
    def connect(self) -> "NNTP":
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.use_ssl:
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock = raw
        self.f = raw.makefile("rb")
        code, msg = self._resp()
        if code not in (200, 201):
            raise NNTPError(code, msg)
        if self.user:
            code, msg = self._cmd(f"AUTHINFO USER {self.user}")
            if code == 381:
                code, msg = self._cmd(f"AUTHINFO PASS {self.password}")
            if code != 281:
                raise NNTPError(code, N_("Inloggen mislukt") + ": " + msg)
        return self

    def close(self):
        try:
            if self.sock:
                self._send("QUIT")
                self.sock.close()
        except Exception:
            pass
        self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *a):
        self.close()

    # --- laag niveau ---
    def _send(self, line: str):
        self.sock.sendall(line.encode("utf-8") + b"\r\n")

    def _resp(self) -> tuple[int, str]:
        line = self.f.readline()
        if not line:
            raise NNTPError(0, N_("Verbinding verbroken"))
        line = line.decode("utf-8", "replace").rstrip("\r\n")
        try:
            return int(line[:3]), line[4:]
        except ValueError:
            raise NNTPError(0, N_("Onverwacht antwoord") + ": " + line)

    def _cmd(self, line: str) -> tuple[int, str]:
        self._send(line)
        return self._resp()

    def _multiline(self) -> list[bytes]:
        lines = []
        while True:
            line = self.f.readline()
            if not line:
                raise NNTPError(0, N_("Verbinding verbroken tijdens lezen"))
            if line in (b".\r\n", b".\n"):
                break
            if line.startswith(b".."):
                line = line[1:]
            lines.append(line.rstrip(b"\r\n"))
        return lines

    # --- commando's ---
    def group(self, name: str) -> tuple[int, int, int]:
        with self.lock:
            code, msg = self._cmd(f"GROUP {name}")
            if code != 211:
                raise NNTPError(code, msg)
            count, first, last = (int(x) for x in msg.split()[:3])
            return count, first, last

    def xover(self, first: int, last: int) -> list[dict]:
        with self.lock:
            code, msg = self._cmd(f"XOVER {first}-{last}")
            if code == 420 or code == 423:
                return []
            if code != 224:
                raise NNTPError(code, msg)
            out = []
            for raw in self._multiline():
                parts = raw.decode("utf-8", "replace").split("\t")
                if len(parts) < 5:
                    continue
                try:
                    num = int(parts[0])
                except ValueError:
                    continue
                out.append({"num": num, "subject": parts[1], "from": parts[2], "date": parts[3],
                            "messageid": parts[4], "references": parts[5] if len(parts) > 5 else ""})
            return out

    def _header_lines(self, command: str) -> list[tuple[int, str]]:
        with self.lock:
            code, msg = self._cmd(command)
            if code in (420, 423):  # geen berichten in dit bereik
                return []
            if code != 221:
                raise NNTPError(code, msg)
            out = []
            for raw in self._multiline():
                num, _, value = raw.decode("utf-8", "replace").partition(" ")
                if num.isdigit():
                    out.append((int(num), value.strip()))
            return out

    def xhdr(self, header: str, first: int, last: int) -> list[tuple[int, str]]:
        """Eén header van een reeks berichten: [(artikelnummer, waarde)]."""
        return self._header_lines(f"XHDR {header} {first}-{last}")

    def xpat(self, header: str, first: int, last: int, pattern: str) -> list[tuple[int, str]]:
        """Zoals xhdr, maar de server geeft alleen berichten waarvan de header op het patroon lijkt."""
        return self._header_lines(f"XPAT {header} {first}-{last} {pattern}")

    def head(self, messageid: str) -> list[tuple[str, str]]:
        with self.lock:
            code, msg = self._cmd(f"HEAD {_mid(messageid)}")
            if code != 221:
                raise NNTPError(code, msg)
            return parse_headers(self._multiline())

    def body(self, messageid: str) -> list[bytes]:
        with self.lock:
            code, msg = self._cmd(f"BODY {_mid(messageid)}")
            if code != 222:
                raise NNTPError(code, msg)
            return self._multiline()

    def post(self, article: bytes) -> str:
        """Plaatst een bericht: koppen, een lege regel en de tekst. Regels die met een punt beginnen
        krijgen er een extra punt voor (dot-stuffing). Geeft het antwoord van de server terug."""
        lines = article.replace(b"\r\n", b"\n").split(b"\n")
        data = b"".join((b"." + line if line.startswith(b".") else line) + b"\r\n" for line in lines) + b".\r\n"
        with self.lock:
            code, msg = self._cmd("POST")
            if code != 340:
                raise NNTPError(code, msg)
            self.sock.sendall(data)
            try:
                code, msg = self._resp()
            except (OSError, NNTPError) as e:  # het bericht is verstuurd, maar is het aangekomen?
                raise NNTPError(0, N_("Geen antwoord van de server na het versturen. Kijk over een paar minuten "
                                      "met Reacties ophalen of je reactie toch geplaatst is") + f" ({e})")
            if code != 240:
                raise NNTPError(code, msg)
            return msg

    def _pipelined(self, verb: str, ok_code: int, refs: list[str | int], batch: int = 40) -> list[list[bytes] | None]:
        """Stuurt meerdere commando's tegelijk (pipelining) en leest daarna de antwoorden.
        Scheelt bij elk bericht een volledige heen-en-terugreis naar de server.
        refs: message-id's, of artikelnummers in de gekozen groep."""
        out: list[list[bytes] | None] = []
        with self.lock:
            for i in range(0, len(refs), batch):
                part = refs[i:i + batch]
                self.sock.sendall(b"".join(f"{verb} {_ref(m)}\r\n".encode() for m in part))
                for _ in part:
                    code, _msg = self._resp()
                    out.append(self._multiline() if code == ok_code else None)
        return out

    def bodies(self, messageids: list[str]) -> list[list[bytes] | None]:
        return self._pipelined("BODY", 222, messageids)

    def articles(self, refs: list[str | int]) -> list[tuple[list[tuple[str, str]], list[bytes]] | None]:
        out = []
        for lines in self._pipelined("ARTICLE", 220, refs):
            if lines is None:
                out.append(None)
                continue
            try:
                split = lines.index(b"")
            except ValueError:
                split = len(lines)
            out.append((parse_headers(lines[:split]), lines[split + 1:]))
        return out


def _mid(messageid: str) -> str:
    return messageid if messageid.startswith("<") else f"<{messageid}>"


def _ref(m: str | int) -> str:
    return str(m) if isinstance(m, int) else _mid(m)


def parse_headers(lines: list[bytes]) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = []
    for raw in lines:
        line = raw.decode("utf-8", "replace")
        if line[:1] in (" ", "\t") and headers:
            k, v = headers[-1]
            headers[-1] = (k, v + line.strip())
        elif ":" in line:
            k, v = line.split(":", 1)
            headers.append((k.strip(), v.strip()))
    return headers
