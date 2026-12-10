"""HTTPS (vanaf 9.3b2): het certificaat voor de ingebouwde HTTPS.

Leg je zelf een certificaat neer (data/https/cert.pem met de sleutel in data/https/key.pem, bijvoorbeeld van je
eigen domein), dan gebruikt de app dat. Anders maakt hij er zelf een: zelfondertekend, voor de naam van deze pc,
localhost en de IP-adressen van deze pc. De verbinding is dan versleuteld, maar je browser kent de maker niet en
waarschuwt de eerste keer; de vingerafdruk (SHA-256) staat bij Instellingen, zodat je kunt nagaan dat het
certificaat echt van jouw Spotvervanger is.

Alles in gewoon Python, zonder extra pakketten: de RSA-sleutel komt uit signing.py (2048 bits), het certificaat
is een X.509-certificaat in DER (ASN.1), hier met de hand opgebouwd. De versleuteling zelf doet OpenSSL (ssl).
Een zelfgemaakt certificaat geldt 397 dagen (langer accepteren sommige apparaten niet) en wordt bij het opstarten
vervangen als het binnen 30 dagen verloopt. Een eigen certificaat laat de app altijd staan.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import ipaddress
import os
import secrets
import socket
from pathlib import Path

from . import signing

KEY_BITS = 2048
DAYS = 397
RENEW_DAYS = 30
CERT, KEY = "cert.pem", "key.pem"

# Object-identifiers (OID's) die in het certificaat staan
_RSA = "1.2.840.113549.1.1.1"
_SHA256_RSA = "1.2.840.113549.1.1.11"
_CN, _ORG = "2.5.4.3", "2.5.4.10"
_BASIC, _KEY_USAGE, _EXT_KEY_USAGE, _SAN, _SKI = "2.5.29.19", "2.5.29.15", "2.5.29.37", "2.5.29.17", "2.5.29.14"
_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"


# --- DER (ASN.1) ---
def _tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 0x80:
        size = bytes([n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        size = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + size + body


def _int(x: int) -> bytes:
    return _tlv(0x02, x.to_bytes(x.bit_length() // 8 + 1, "big"))  # altijd een 0-bit vooraan: positief


def _seq(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


def _set(*parts: bytes) -> bytes:
    return _tlv(0x31, b"".join(parts))


def _oid(dotted: str) -> bytes:
    nums = [int(x) for x in dotted.split(".")]
    out = bytes([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        while n > 0x7F:
            n >>= 7
            chunk.append(0x80 | (n & 0x7F))
        out += bytes(reversed(chunk))
    return _tlv(0x06, out)


def _time(when: dt.datetime) -> bytes:
    if when.year < 2050:  # RFC 5280: UTCTime tot en met 2049, daarna GeneralizedTime
        return _tlv(0x17, when.strftime("%y%m%d%H%M%SZ").encode())
    return _tlv(0x18, when.strftime("%Y%m%d%H%M%SZ").encode())


def _bits(data: bytes, unused: int = 0) -> bytes:
    return _tlv(0x03, bytes([unused]) + data)


def _algorithm(oid: str) -> bytes:
    return _seq(_oid(oid), b"\x05\x00")  # met parameter NULL, zoals RFC 4055 voorschrijft voor RSA


def _name(cn: str) -> bytes:
    utf8 = lambda s: _tlv(0x0C, s.encode("utf-8"))
    return _seq(_set(_seq(_oid(_CN), utf8(cn[:64]))), _set(_seq(_oid(_ORG), utf8("Spotvervanger"))))


def _ext(oid: str, value: bytes, critical: bool = False) -> bytes:
    return _seq(_oid(oid), b"\x01\x01\xff" if critical else b"", _tlv(0x04, value))


def _pem(kind: str, der: bytes) -> bytes:
    b64 = base64.b64encode(der).decode()
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return ("-----BEGIN %s-----\n%s\n-----END %s-----\n" % (kind, "\n".join(lines), kind)).encode()


def _der(pem: bytes) -> bytes:
    text = pem.decode("ascii", "replace")
    start = text.index("-----BEGIN CERTIFICATE-----") + len("-----BEGIN CERTIFICATE-----")
    return base64.b64decode("".join(text[start:text.index("-----END CERTIFICATE-----")].split()))


def make(names: list[str], ips: list[str], now: dt.datetime | None = None, days: int = DAYS,
         key: dict | None = None) -> tuple[bytes, bytes, dt.datetime]:
    """Een nieuw zelfondertekend certificaat voor deze namen en IP-adressen: (cert.pem, key.pem, verloopt)."""
    key = key or signing.generate_key(KEY_BITS)
    now = (now or dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
    start, until = now - dt.timedelta(hours=1), now + dt.timedelta(days=days)  # een uur speling voor klokken
    public = _seq(_int(key["n"]), _int(key["e"]))
    alt = b""
    for n in names:
        alt += _tlv(0x82, n.encode("ascii"))                       # dNSName
    for ip in ips:
        alt += _tlv(0x87, ipaddress.ip_address(ip).packed)       # iPAddress
    extensions = _seq(
        _ext(_BASIC, _seq(), critical=True),                     # geen CA
        _ext(_KEY_USAGE, _bits(b"\xa0", 5), critical=True),      # digitalSignature, keyEncipherment
        _ext(_EXT_KEY_USAGE, _seq(_oid(_SERVER_AUTH))),          # voor een webserver
        _ext(_SAN, _seq(alt)),
        _ext(_SKI, _tlv(0x04, hashlib.sha1(public).digest())),
    )
    who = _name(f"Spotvervanger ({names[0] if names else 'localhost'})")
    tbs = _seq(
        _tlv(0xA0, _int(2)),                                     # versie 3
        _int(secrets.randbits(159) | 1 << 158),                  # willekeurig serienummer, positief, 20 bytes
        _algorithm(_SHA256_RSA),
        who,
        _seq(_time(start), _time(until)),
        who,
        _seq(_algorithm(_RSA), _bits(public)),
        _tlv(0xA3, extensions),
    )
    cert = _seq(tbs, _algorithm(_SHA256_RSA), _bits(signing.sign(key, tbs, "sha256")))
    p, q, d = key["p"], key["q"], key["d"]
    private = _seq(_int(0), _int(key["n"]), _int(key["e"]), _int(d), _int(p), _int(q),
                   _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))
    return _pem("CERTIFICATE", cert), _pem("RSA PRIVATE KEY", private), until


def fingerprint(cert_pem: bytes) -> str:
    """SHA-256-vingerafdruk zoals browsers hem tonen: AB:CD:..."""
    return ":".join(f"{b:02X}" for b in hashlib.sha256(_der(cert_pem)).digest())


def split_extra(extra) -> tuple[list[str], list[str]]:
    """Extra namen en IP-adressen (SPOTAPP_HTTPS_NAMES, Docker): (namen, IP-adressen), onbruikbare weggelaten."""
    names, ips = set(), set()
    for item in extra or ():
        item = str(item).strip().lower().rstrip(".")
        try:
            ips.add(str(ipaddress.ip_address(item.strip("[]"))))
            continue
        except ValueError:
            pass
        if item and len(item) <= 253 and all(c.isascii() and (c.isalnum() or c in "-.*") for c in item):
            names.add(item)
    return sorted(names), sorted(ips, key=lambda x: (":" in x, x))


def local_names(pc_names, extra=()) -> tuple[list[str], list[str]]:
    """De namen en IP-adressen waaronder deze pc te bereiken is (voor een zelfgemaakt certificaat). In Docker
    zijn dat de container-ID en een 172.x-adres; daarom kun je er namen en adressen bij zetten ('extra')."""
    more_names, more_ips = split_extra(extra)
    names = ["localhost"] + sorted({n for n in pc_names if n and n != "localhost" and all(
        c.isalnum() or c in "-." for c in n)} | set(more_names))
    ips = {"127.0.0.1", "::1", *more_ips}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    try:  # het adres waarmee deze pc het netwerk op gaat (er wordt niets verstuurd: UDP zonder data)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    keep = []
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if not (a.is_link_local or a.is_unspecified or a.is_multicast):
            keep.append(str(a))
    return names, sorted(keep, key=lambda x: (":" in x, x))


def _write(path: Path, data: bytes, private: bool = False):
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def ensure(folder: Path, auth, pc_names, extra=()) -> dict:
    """Zorg dat er een certificaat is. Geeft {'cert', 'key', 'fingerprint', 'self_made', 'until'}.
    Een eigen certificaat (niet door de app gemaakt) blijft altijd staan; het zelfgemaakte wordt vervangen
    als het binnen RENEW_DAYS verloopt of ontbreekt, of als er een extra naam bij komt (SPOTAPP_HTTPS_NAMES). Niet
    als alleen het adres van de container verandert: dan zou je telefoon het certificaat steeds opnieuw moeten
    vertrouwen."""
    wanted = set(sum(split_extra(extra), []))
    folder.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = folder / CERT, folder / KEY
    mine = auth.cfg.get("https_self") or {}
    now = dt.datetime.now(dt.timezone.utc)
    if cert_path.is_file() and key_path.is_file():
        pem = cert_path.read_bytes()
        fp = fingerprint(pem)
        if fp != mine.get("fingerprint"):  # een eigen certificaat
            return {"cert": str(cert_path), "key": str(key_path), "fingerprint": fp, "self_made": False, "until": 0}
        if mine.get("until", 0) - now.timestamp() > RENEW_DAYS * 86400 and wanted <= set(mine.get("names", [])):
            return {"cert": str(cert_path), "key": str(key_path), "fingerprint": fp, "self_made": True,
                    "until": mine["until"]}
    elif cert_path.exists() or key_path.exists():
        raise OSError(f"{CERT} en {KEY} moeten allebei in {folder} staan")
    names, ips = local_names(pc_names, extra)
    cert, key, until = make(names, ips, now)
    _write(key_path, key, private=True)
    _write(cert_path, cert)
    fp = fingerprint(cert)
    auth.remember_cert({"fingerprint": fp, "until": int(until.timestamp()), "names": names + ips})
    return {"cert": str(cert_path), "key": str(key_path), "fingerprint": fp, "self_made": True,
            "until": int(until.timestamp())}
