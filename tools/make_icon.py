"""Maakt spotapp/static/spotvervanger.ico: het logo van de app (blauw rondje met een wit vinkje, zoals het
pictogram in de browser, zie index.html) in de formaten die Windows gebruikt: 16 tot 256 pixels.

Zonder extra pakketten: elke pixel wordt met een raster van meetpunten ingekleurd (randen vloeiend), de kleine
formaten als 32-bits bitmap en 256 pixels als PNG, zoals Windows dat verwacht.

    python tools/make_icon.py
"""
from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "spotapp" / "static" / "spotvervanger.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
BLUE = (0x2F, 0x6F, 0xDB)
WHITE = (255, 255, 255)
# Het logo in coördinaten van 0 tot 32 (zoals de SVG): cirkel en vinkje (lijndikte 3, rechte uiteinden)
CENTER, RADIUS = (16.0, 16.0), 14.0
CHECK = ((10.0, 17.0), (14.0, 21.0), (22.0, 12.0))
HALF = 1.5


def _check_outline() -> list[tuple[float, float]]:
    """Omtrek van het vinkje als veelhoek: beide zijden verschoven met de halve lijndikte, met een scherpe hoek
    (miter) in het midden en rechte uiteinden, zoals een SVG-lijn standaard is."""
    (x0, y0), (x1, y1), (x2, y2) = CHECK

    def unit(ax, ay, bx, by):
        dx, dy = bx - ax, by - ay
        n = math.hypot(dx, dy)
        return dx / n, dy / n

    d1, d2 = unit(x0, y0, x1, y1), unit(x1, y1, x2, y2)
    n1, n2 = (-d1[1], d1[0]), (-d2[1], d2[0])

    def meet(p, d, q, e):  # snijpunt van de lijnen p + t*d en q + s*e
        det = d[0] * (-e[1]) - d[1] * (-e[0])
        t = ((q[0] - p[0]) * (-e[1]) - (q[1] - p[1]) * (-e[0])) / det
        return p[0] + t * d[0], p[1] + t * d[1]

    sides = []
    for sign in (1, -1):
        a = (x0 + sign * HALF * n1[0], y0 + sign * HALF * n1[1])
        b = (x1 + sign * HALF * n2[0], y1 + sign * HALF * n2[1])
        sides.append((a, meet(a, d1, b, d2), (x2 + sign * HALF * n2[0], y2 + sign * HALF * n2[1])))
    (a0, am, a2), (b0, bm, b2) = sides
    return [a0, am, a2, b2, bm, b0]


def _inside(poly, x, y) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def render(size: int) -> list[tuple[int, int, int, int]]:
    """RGBA-pixels van boven naar beneden."""
    poly = _check_outline()
    n = 16 if size <= 64 else 6  # meetpunten per pixel in elke richting
    scale = 32.0 / size
    out = []
    for py in range(size):
        for px in range(size):
            circle = stroke = 0
            for sy in range(n):
                y = (py + (sy + 0.5) / n) * scale
                for sx in range(n):
                    x = (px + (sx + 0.5) / n) * scale
                    if (x - CENTER[0]) ** 2 + (y - CENTER[1]) ** 2 <= RADIUS * RADIUS:
                        circle += 1
                        if _inside(poly, x, y):
                            stroke += 1
            if not circle:
                out.append((0, 0, 0, 0))
                continue
            w = stroke / circle
            rgb = tuple(round(WHITE[k] * w + BLUE[k] * (1 - w)) for k in range(3))
            out.append((*rgb, round(255 * circle / (n * n))))
    return out


def _bmp(size: int, px) -> bytes:
    """32-bits bitmap zoals in een .ico: hoogte dubbel (beeld + masker), rijen van onder naar boven."""
    rows = [px[y * size:(y + 1) * size] for y in range(size)][::-1]
    pixels = b"".join(bytes((b, g, r, a)) for row in rows for r, g, b, a in row)
    stride = ((size + 31) // 32) * 4
    mask = bytearray()
    for row in rows:
        bits = bytearray(stride)
        for x, (_, _, _, a) in enumerate(row):
            if a == 0:
                bits[x // 8] |= 0x80 >> (x % 8)
        mask += bits
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + bytes(mask)


def _png(size: int, px) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in px[y * size:(y + 1) * size]) for y in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def build() -> bytes:
    images = [(s, _png(s, render(s)) if s >= 256 else _bmp(s, render(s))) for s in SIZES]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = len(head) + 16 * len(images)
    entries, blobs = b"", b""
    for s, data in images:
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset + len(blobs))
        blobs += data
    return head + entries + blobs


if __name__ == "__main__":
    data = build()
    OUT.write_bytes(data)
    print(f"{OUT} ({len(data)} bytes)", file=sys.stderr)
