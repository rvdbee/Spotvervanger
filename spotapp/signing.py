"""Reacties ondertekenen zoals Spotnet: RSA met PKCS#1 v1.5 en SHA-1. Dezelfde code controleert ook de
handtekening onder nieuwe versies van de app (zie update.py), dan met SHA-256 en een sleutel van 3072 bits.

Spotnet herkent een schrijver aan zijn RSA-sleutel. De eerste keer dat je een reactie plaatst, maakt
de app een eigen sleutel en bewaart die in de database. Alles in gewoon Python, zodat er geen extra
pakketten nodig zijn; Python rekent zelf snel genoeg met grote getallen.
Nagerekend op echte reacties van Spotnet 1.9 tot en met 3.0: sleutels van 384 bits, en de handtekening
gaat over het message-id met punthaken, bijvoorbeeld b"<abc.0.def.ghij@spot.net>".
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets

KEY_BITS = 384  # zoals Spotnet: een handtekening is dan 48 bytes (64 tekens base64)
# DER-kop van de hash in een PKCS#1 v1.5-handtekening (RFC 8017, 9.2)
_DIGEST_INFO = {"sha1": bytes.fromhex("3021300906052b0e03021a05000414"),
                "sha256": bytes.fromhex("3031300d060960864801650304020105000420")}
_SMALL_PRIMES = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


def _probably_prime(n: int, rounds: int = 40) -> bool:
    """Miller-Rabin; de kans dat een samengesteld getal erdoor komt is hooguit 4^-40."""
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int, e: int) -> int:
    while True:
        # De twee hoogste bits aan: dan heeft het product van twee van deze priemgetallen precies 2*bits bits
        c = secrets.randbits(bits) | (3 << (bits - 2)) | 1
        if (c - 1) % e and _probably_prime(c):
            return c


def generate_key(bits: int = KEY_BITS, e: int = 65537) -> dict:
    """Nieuwe RSA-sleutel: {'n', 'e', 'd', 'p', 'q'} (gewone getallen)."""
    while True:
        p, q = _prime(bits // 2, e), _prime(bits - bits // 2, e)
        if p != q and (p * q).bit_length() == bits:
            return {"n": p * q, "e": e, "d": pow(e, -1, (p - 1) * (q - 1)), "p": p, "q": q}


def _size(n: int) -> int:
    return (n.bit_length() + 7) // 8


def _encoded(data: bytes, size: int, digest: str = "sha1") -> int:
    """Het blok dat ondertekend wordt: 00 01 FF..FF 00 + kop + hash. Bij controleren wordt het hele blok
    vergeleken (niet uitgepluisd), zodat er niets te vervalsen valt met een slim gekozen handtekening."""
    t = _DIGEST_INFO[digest] + hashlib.new(digest, data).digest()
    return int.from_bytes(b"\x00\x01" + b"\xff" * (size - len(t) - 3) + b"\x00" + t, "big")


def sign(key: dict, data: bytes, digest: str = "sha1") -> bytes:
    """Handtekening over data (met de Chinese reststelling, zo'n vier keer sneller)."""
    n, d, p, q = key["n"], key["d"], key["p"], key["q"]
    m = _encoded(data, _size(n), digest)
    m1, m2 = pow(m, d % (p - 1), p), pow(m, d % (q - 1), q)
    s = m2 + (pow(q, -1, p) * (m1 - m2) % p) * q
    return s.to_bytes(_size(n), "big")


MAX_VERIFY_BITS = 8192   # Spotnet gebruikt 384 bits, de updates 4096: groter gebruikt niemand
MAX_EXPONENT_BITS = 64   # de exponent is in de praktijk altijd 65537


def verify(n: int, e: int, data: bytes, signature: bytes, digest: str = "sha1") -> bool:
    # Een grotere sleutel of exponent dan iemand gebruikt, rekenen we niet na: dat is nooit een geldige handtekening
    if n.bit_length() > MAX_VERIFY_BITS or not 1 < e < 1 << MAX_EXPONENT_BITS:
        return False
    s = int.from_bytes(signature, "big")
    if not signature or len(signature) > _size(n) or s >= n:
        return False
    return pow(s, e, n) == _encoded(data, _size(n), digest)


def _b64int(x: int) -> str:
    return base64.b64encode(x.to_bytes(_size(x), "big")).decode("ascii")


def pubkey_xml(key: dict) -> str:
    """De publieke sleutel zoals Spotnet hem meestuurt (het XML-formaat van .NET)."""
    return f"<RSAKeyValue><Modulus>{_b64int(key['n'])}</Modulus><Exponent>{_b64int(key['e'])}</Exponent></RSAKeyValue>"


def parse_pubkey_xml(xml: str) -> tuple[int, int] | None:
    """(modulus, exponent) uit een X-User-Key, of None."""
    m = re.search(r"<Modulus>\s*([A-Za-z0-9+/=\s]+?)\s*</Modulus>", xml or "")
    e = re.search(r"<Exponent>\s*([A-Za-z0-9+/=\s]+?)\s*</Exponent>", xml or "")
    if not m or not e:
        return None
    try:
        return (int.from_bytes(base64.b64decode(m.group(1)), "big"),
                int.from_bytes(base64.b64decode(e.group(1)), "big"))
    except ValueError:
        return None


def special_b64(data: bytes) -> str:
    """Base64 zoals Spotnet het in headers zet: '/' wordt '-s' en '+' wordt '-p'."""
    return base64.b64encode(data).decode("ascii").replace("/", "-s").replace("+", "-p")


def unspecial_b64(text: str) -> bytes:
    """Omgekeerde van special_b64; ontbrekende '='-opvulling wordt aangevuld."""
    s = re.sub(r"\s+", "", text or "").replace("-s", "/").replace("-p", "+")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def key_to_json(key: dict) -> dict:
    """Om te bewaren: getallen als tekst (zo blijft het ook leesbaar voor andere JSON-lezers)."""
    return {k: str(v) for k, v in key.items()}


def key_from_json(data: dict | None) -> dict | None:
    try:
        key = {k: int(data[k]) for k in ("n", "e", "d", "p", "q")}
    except (KeyError, TypeError, ValueError):
        return None
    return key if key["p"] * key["q"] == key["n"] else None
