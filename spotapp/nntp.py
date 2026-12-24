"""Minimale NNTP-client (Python 3.13 heeft geen nntplib meer).

Wat er van de server komt, is voor een deel geschreven door onbekenden (spots, reacties). Daarom grenzen:
regels van hooguit MAX_LINE, een antwoord van hooguit MAX_RESPONSE, en per bericht en per reeks opgevraagde
berichten hooguit MAX_ARTICLE en MAX_BATCH. En een commando kan geen tweede commando bevatten: een
message-id uit een spot met bijvoorbeeld een regeleinde erin wordt nooit naar de server gestuurd.

Ook de tijd heeft een grens. Elke keer lezen wacht hooguit `timeout` seconden. Daarnaast (sinds 10.0b3) mag één
antwoord niet eindeloos blijven druppelen: is het na SLOW_AFTER seconden nog bezig en kwam er gemiddeld minder dan
MIN_SPEED bytes per seconde binnen, dan breekt de app het af. Een vaste tijd per antwoord zou een trage lijn
afstraffen (een XOVER van 10.000 berichten is zo'n 15 MB); een ondergrens aan het tempo doet dat niet.
"""
from __future__ import annotations

import io
import re
import socket
import ssl
import threading
import time

from . import runtime
from .i18n import N_

MAX_LINE = 1 << 20          # één regel (een kopregel met Spotnet-XML is zo'n 900 tekens)
MAX_RESPONSE = 256 << 20    # één antwoord met meerdere regels, bijv. XOVER van 10.000 berichten (~15 MB)
MAX_ARTICLE = 16 << 20      # één bericht bij BODY, HEAD of ARTICLE (Spotnet-delen zijn kleiner dan 1 MB)
MAX_BATCH = 256 << 20       # alle berichten van één reeks samen (bijv. de delen van een NZB)
MAX_OVERVIEW = 16 << 10     # één regel uit XOVER (onderwerp, afzender, datum, message-id): gewoon een paar honderd tekens
MAX_MESSAGE = 200           # zoveel tekens van wat de server bij een antwoordcode zegt komen in een melding
SLOW_AFTER = 300.0          # zo lang mag één antwoord hoe dan ook duren...
MIN_SPEED = 512             # ...en daarna alleen als er gemiddeld zoveel bytes per seconde binnenkwamen
BUFFER = 1 << 16
# Message-id zoals RFC 5536 en 3977 het toestaan: zichtbare ASCII zonder < en >, met een @, hooguit 250 tekens
_MID = re.compile(r"[\x21-\x3b\x3d\x3f-\x7e]+@[\x21-\x3b\x3d\x3f-\x7e]+")


LOGIN_FAILED = N_("Inloggen mislukt")
# Sinds 9.5: een korte tip bij een geweigerde inlog. De server zegt meestal alleen 'Authentication failed', en dan
# zoekt iemand lang naar een fout in de app terwijl er een spatie is meegeplakt of het e-mailadres is ingevuld.
LOGIN_TIP = N_("Controleer je gebruikersnaam (bij Eweka je gebruikersnaam, niet je e-mailadres) en je wachtwoord.")
_LOGIN_ERROR = re.compile(r"(?:\d{1,3} )?" + re.escape(LOGIN_FAILED) + r": (.*)", re.S)
_OTHER_CAUSE = re.compile(r"too many|connection|limit", re.I)  # te veel verbindingen: dat ligt niet aan de inlog


def login_tip(error) -> str:
    """LOGIN_TIP als deze fout (een NNTPError of zijn tekst) een geweigerde inlog is, anders ''."""
    m = _LOGIN_ERROR.fullmatch(str(error or ""))
    return LOGIN_TIP if m and not _OTHER_CAUSE.search(m.group(1)) else ""


class NNTPError(Exception):
    def __init__(self, code: int, msg: str):
        msg = _short(str(msg), 4 * MAX_MESSAGE)  # een melding komt in beeld en in het logboek: nooit een lap tekst
        super().__init__(f"{code} {msg}")
        self.code = code
        self.msg = msg


def _short(text: str, limit: int = MAX_MESSAGE) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


class _Slow(Exception):
    """Het antwoord dat nu binnenkomt, druppelt (zie SLOW_AFTER en MIN_SPEED)."""


class _Reader(io.RawIOBase):
    """Leest van de socket en telt mee hoeveel er van het antwoord dat nu loopt is binnengekomen."""

    def __init__(self, sock):
        self._sock = sock
        self._broken = False
        self.restart()

    def readable(self) -> bool:
        return True

    def restart(self) -> None:
        """Er begint een nieuw antwoord: de klok en de teller opnieuw."""
        self._since, self._count = time.monotonic(), 0

    def readinto(self, b) -> int:
        if self._broken:  # na een fout halverwege een antwoord is niet meer te zeggen waar het volgende begint
            raise OSError("cannot read from a broken connection")
        try:
            n = self._sock.recv_into(b)
        except OSError:
            self._broken = True
            raise
        self._count += n
        waited = time.monotonic() - self._since
        if waited > SLOW_AFTER and self._count < waited * MIN_SPEED:
            self._broken = True
            raise _Slow()
        return n


def valid_messageid(messageid: str) -> bool:
    """Ziet dit eruit als een message-id (met of zonder punthaken)? Alleen dan gaat het naar de server."""
    mid = messageid[1:-1] if messageid.startswith("<") and messageid.endswith(">") else messageid
    return len(mid) <= 248 and bool(_MID.fullmatch(mid))


class NNTP:
    def __init__(self, host: str, port: int = 563, use_ssl: bool = True,
                 user: str = "", password: str = "", timeout: float = 30.0):
        self.host, self.port, self.use_ssl = host, port, use_ssl
        self.user, self.password, self.timeout = user, password, timeout
        self.sock = None
        self.f = None
        self._reader: _Reader | None = None
        self.lock = threading.Lock()

    # --- verbinding ---
    def connect(self) -> "NNTP":
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.use_ssl:
            ctx = runtime.ssl_context()  # de certificaten van de computer zelf
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # standaard al zo; hier vastgelegd
            raw = ctx.wrap_socket(raw, server_hostname=self.host)
        self._attach(raw)
        code, msg = self._resp()
        if code not in (200, 201):
            raise NNTPError(code, msg)
        if self.user:
            code, msg = self._cmd(f"AUTHINFO USER {self.user}")
            if code == 381:
                code, msg = self._cmd(f"AUTHINFO PASS {self.password}")
            if code != 281:
                raise NNTPError(code, LOGIN_FAILED + ": " + msg)
        return self

    def _attach(self, raw) -> None:
        """Vanaf hier over deze (al verbonden) socket."""
        self.sock = raw
        self._reader = _Reader(raw)
        self.f = io.BufferedReader(self._reader, BUFFER)

    def close(self):
        sock, self.sock = self.sock, None
        if sock is None:
            return
        try:
            sock.sendall(b"QUIT\r\n")
        except Exception:  # noqa: BLE001 - sluiten geeft zelf nooit een fout
            pass
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self.connect()

    def __exit__(self, *a):
        self.close()

    # --- laag niveau ---
    def _send(self, line: str):
        if any(c in line for c in "\r\n\0"):  # nooit een tweede commando meesturen
            raise NNTPError(501, N_("Ongeldig teken in een commando aan de server"))
        self.sock.sendall(line.encode("utf-8") + b"\r\n")

    def _readline(self, part: bool = False) -> bytes:
        """Eén regel van de server. Met part mag het ook een stuk zijn van een regel die langer is dan MAX_LINE: dan
        beslist de aanroeper wat daarmee gebeurt (zie _multiline)."""
        try:
            line = self.f.readline(MAX_LINE + 1)
        except _Slow:
            self._abort()
            raise NNTPError(0, N_("De server antwoordt te traag")) from None
        if len(line) > MAX_LINE and not part:
            self._abort()
            raise NNTPError(0, N_("Te lange regel van de server"))
        return line

    def _abort(self):
        """Het antwoord is niet helemaal gelezen: deze verbinding is niet meer bruikbaar."""
        try:
            if self.sock is not None:
                self.sock.close()
        except OSError:
            pass

    def _resp(self) -> tuple[int, str]:
        self._reader.restart()  # hier begint een antwoord: vanaf nu telt het tempo
        line = self._readline()
        if not line:
            raise NNTPError(0, N_("Verbinding verbroken"))
        line = _short(line.decode("utf-8", "replace").rstrip("\r\n"))
        try:
            return int(line[:3]), line[4:]
        except ValueError:
            raise NNTPError(0, N_("Onverwacht antwoord") + ": " + line) from None

    def _cmd(self, line: str) -> tuple[int, str]:
        self._send(line)
        return self._resp()

    def _multiline(self, limit: int = MAX_RESPONSE, skip_long: bool = False) -> list[bytes]:
        """De regels van een antwoord. skip_long is voor een overzicht, waar elke regel over een ander bericht gaat
        (sinds 10.0b3): een regel die langer is dan MAX_LINE valt dan weg en de rest blijft bruikbaar. In een bericht
        zelf hoort elke regel erbij: daar blijft zo'n regel een fout."""
        lines, size = [], 0
        while True:
            line = self._readline(part=skip_long)
            if not line:
                raise NNTPError(0, N_("Verbinding verbroken tijdens lezen"))
            long = len(line) > MAX_LINE
            if not long and line in (b".\r\n", b".\n"):
                break
            while True:
                size += len(line)
                if size > limit:
                    self._abort()
                    raise NNTPError(0, N_("Te groot antwoord van de server"))
                if not long or line.endswith(b"\n"):
                    break
                line = self._readline(part=True)  # het vervolg van de te lange regel, tot en met zijn regeleinde
                if not line:
                    raise NNTPError(0, N_("Verbinding verbroken tijdens lezen"))
            if long:
                continue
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
            try:
                count, first, last = (int(x) for x in msg.split()[:3])
            except ValueError:  # te weinig getallen, of iets anders dan getallen
                raise NNTPError(0, N_("Onverwacht antwoord") + ": " + msg) from None
            return count, first, last

    def xover(self, first: int, last: int) -> list[dict]:
        with self.lock:
            code, msg = self._cmd(f"XOVER {first}-{last}")
            if code == 420 or code == 423:
                return []
            if code != 224:
                raise NNTPError(code, msg)
            return [h for h in map(_overview, self._multiline(skip_long=True)) if h]

    def xover_each(self, nums: list[int]) -> list[dict | None]:
        """De overzichtsregel van losse artikelnummers (in de gekozen groep), in één keer gevraagd."""
        return [_overview(lines[0]) if lines else None
                for lines in self._pipelined("XOVER", 224, nums, arg=lambda num: f"{num}-{num}", skip_long=True)]

    def heads_raw(self, messageids: list[str]) -> list[dict[str, str] | None]:
        """Headers van berichten op message-id, als latin-1 gelezen (dus met de oorspronkelijke bytes):
        {naam in kleine letters: waarde}. None als de server het bericht niet (meer) heeft."""
        out: list[dict[str, str] | None] = []
        for lines in self._pipelined("HEAD", 221, messageids):
            if lines is None:
                out.append(None)
                continue
            pairs: list[list[str]] = []
            for line in (raw.decode("latin-1") for raw in lines):
                if line[:1] in (" ", "\t") and pairs:
                    pairs[-1][1] += line  # vervolgregel: alleen de regeleinde valt weg (zoals in XOVER)
                elif ":" in line:
                    k, v = line.split(":", 1)
                    pairs.append([k.strip().lower(), v.strip()])
            headers: dict[str, str] = {}
            for k, v in pairs:
                headers.setdefault(k, v)
            out.append(headers)
        return out

    def _header_lines(self, command: str) -> list[tuple[int, str]]:
        with self.lock:
            code, msg = self._cmd(command)
            if code in (420, 423):  # geen berichten in dit bereik
                return []
            if code != 221:
                raise NNTPError(code, msg)
            out = []
            for raw in self._multiline(skip_long=True):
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
            return parse_headers(self._multiline(MAX_ARTICLE))

    def body(self, messageid: str) -> list[bytes]:
        with self.lock:
            code, msg = self._cmd(f"BODY {_mid(messageid)}")
            if code != 222:
                raise NNTPError(code, msg)
            return self._multiline(MAX_ARTICLE)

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

    def _pipelined(self, verb: str, ok_code: int, refs: list, batch: int = 40, arg=None,
                   codes: list[int] | None = None, skip_long: bool = False) -> list[list[bytes] | None]:
        """Stuurt meerdere commando's tegelijk (pipelining) en leest daarna de antwoorden.
        Scheelt bij elk bericht een volledige heen-en-terugreis naar de server.
        refs: message-id's, of artikelnummers in de gekozen groep. Een ongeldig message-id wordt niet
        verstuurd en geeft None, net als een bericht dat de server niet heeft. Met een lijst 'codes'
        komt daarin per bericht het antwoord van de server (0 = niet verstuurd)."""
        out: list[list[bytes] | None] = [None] * len(refs)
        if codes is not None:
            codes[:] = [0] * len(refs)
        todo = [(i, f"{verb} {(arg or _ref)(m)}") for i, m in enumerate(refs)
                if isinstance(m, int) or valid_messageid(str(m))]
        total = 0
        with self.lock:
            for b in range(0, len(todo), batch):
                part = todo[b:b + batch]
                for _, cmd in part:
                    if any(c in cmd for c in "\r\n\0"):
                        raise NNTPError(501, N_("Ongeldig teken in een commando aan de server"))
                self.sock.sendall(b"".join(f"{cmd}\r\n".encode() for _, cmd in part))
                for i, _ in part:
                    code, _msg = self._resp()
                    if codes is not None:
                        codes[i] = code
                    if code == ok_code:
                        out[i] = self._multiline(min(MAX_ARTICLE, MAX_BATCH - total), skip_long)
                        total += sum(len(x) + 2 for x in out[i])
        return out

    def heads(self, messageids: list[str]) -> list[tuple[int, list[tuple[str, str]] | None]]:
        """Headers van berichten op message-id, met per bericht het antwoord van de server:
        (221, headers), of (code, None) als het er niet is (430) of de server iets anders zegt."""
        codes: list[int] = []
        lines = self._pipelined("HEAD", 221, messageids, codes=codes)
        return [(code, parse_headers(h) if h is not None else None) for code, h in zip(codes, lines)]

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


def _overview(raw: bytes) -> dict | None:
    """Eén regel uit XOVER. subject_raw en from_raw zijn de onbewerkte headers als latin-1 (één teken per
    byte), om handtekeningen te kunnen controleren; subject en from zijn leesbaar: UTF-8, of anders ISO-8859-1
    (Windows-1252), zoals Spotweb en Spotvervanger titels met accenten plaatsen. None voor een regel die geen
    overzichtsregel is, of die veel langer is dan een bericht in deze groepen ooit heeft."""
    if len(raw) > MAX_OVERVIEW:
        return None
    try:
        parts = raw.decode("utf-8").split("\t")
    except UnicodeDecodeError:
        parts = raw.decode("cp1252", "replace").split("\t")
    if len(parts) < 5:
        return None
    try:
        num = int(parts[0])
    except ValueError:
        return None
    rawp = raw.decode("latin-1").split("\t")
    return {"num": num, "subject": parts[1], "from": parts[2], "date": parts[3], "messageid": parts[4],
            "references": parts[5] if len(parts) > 5 else "", "subject_raw": rawp[1], "from_raw": rawp[2]}


def _mid(messageid: str) -> str:
    if not valid_messageid(messageid):
        raise NNTPError(430, N_("Ongeldig message-id"))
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
