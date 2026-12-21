"""Voorbeeldspots om de app te proberen zonder Usenet-verbinding.
Demo-spots worden niet echt naar SABnzbd gestuurd."""
from __future__ import annotations

import random
import time

from .spotnet import SIG_VALID, SpotHeader, genre_of

# Verzonnen titels, groepen en posters: de demo laat zien hoe het werkt zonder bestaande films of series.
FILMS = [
    ("De.Blauwe.Vogels.Live.in.Ahoy.2026.BluRay.1080p.TrueHD.Atmos.7.1.AVC.REMUX-POLDER", 6),
    ("Waar.Is.Het.Licht.2026.1080p.WEB.h264-GRACHT", 7),
    ("De.Rode.Jurk.2026.1080p.BluRay.x264-MOLEN", 12),
    ("De.Schatzoekers.1985.1080p.WEB-DL.MULTi.DDP5.1.H.264-KLOMP", 1),
    ("Kerst.In.De.Schoenmakersstraat.2023.DUTCH.1080p.WEB.h264-TULP", 1),
    ("Sterrenstof.2026.COMPLETE.UHD.BLURAY-DIJK", 17),
    ("Diepzee (2026) - 1080p H265 - HDR10 - HDR10+ - 768 kb/s Dolby Atmos - NLsub", 1),
    ("Diepzee (2026) - 1080p H265 - HDR10 - Dolby Vision - 768 kb/s Dolby Atmos - NLsub", 1),
    ("Diepzee (2026) - 2160p H265 - HDR10 - Dolby Vision - 768 kb/s Dolby Atmos - NLsub", 1),
    ("Diepzee.2026.MULTi.VFF.HDR.DV.2160p.WEB.H265 NL Subs", 1),
    ("Diepzee.2026.2160p.WEB-DL.DDP5.1.HDR10.H.265-POLDER-NLsubs-Retail-Multi", 1),
    ("Diepzee.2026.HDR.2160P.WEB.H265-KLOMP", 1),
    ("Diepzee.2026.1080p.10bit.WEB.Rip.X265-POLDER-NLsubs-Retail-Multi", 1),
    ("Het.Gouden.Savanne.2024.3D.ReEncoded.1080p.MVC.Dolby.Atmos.7.1-MOLEN", 2),
    ("De.Nachtrijder.2026.1080p.WEB-DL.DDP5.1.H.264-POLDER-NLsubs", 0),
    ("De.Nachtrijder.2026.1080p.WEBRip.10Bit.DDP5.1.x265-GRACHT", 5),
    ("De.Nachtrijder.2026.2160p.WEB-DL.DDP5.1.DV.HDR.H.265-DIJK", 0),
    ("Kleigezicht.2026.1080p.WEBRip.10bit.AAC5.1-POLDER-NLsubs", 7),
    ("Taai.2022.BluRay.1080p.DDP.5.1.Atmos.x264-TULP", 0),
    ("Het Stille Dorp (1978) NLsub", 7),
    ("Botsende.Werelden.2005.BluRay.1080p.DDP.5.1.Atmos.x264-TULP", 17),
    ("Dode.Ogen.2026.1080p.WEB-DL.DDP5.1.H.264-MOLEN", 12),
    ("Dode.Ogen.2026.2160p.WEB-DL.DDP5.1.HDR.H.265-MOLEN NLsubs", 12),
    ("De Engelse Tuin (1996) - 2160p HDR - DoVi H265 - BRMux - Remastered - NLsub", 7),
]

SERIES = {
    "Dijkwachters": (4, 6, 20), "Zoutgrens": (2, 7, 7), "Kantoortuin": (2, 10, 17),
    "Krimp": (3, 10, 4), "Rechercheur.Vos.Het.Begin": (2, 8, 5),
}


def _hdr(title: str, hcat: int, subcats: dict, poster: str, stamp: int, i: int, size: int) -> SpotHeader:
    return SpotHeader(messageid=f"demo{i}.{random.randint(10**6, 10**7)}@demo.spot", title=title, poster=poster,
                      hcat=hcat, subcats=subcats, size=size, stamp=stamp, artnum=i)


def seed(db) -> int:
    random.seed(42)
    now = int(time.time())
    spots: list[SpotHeader] = []
    i = 0
    for title, genre in FILMS:
        i += 1
        res4k = "2160" in title.upper()
        spots.append(_hdr(title, 0, {"a": [9], "d": [genre], "z": [0]}, random.choice(["Duinvos", "Zeemeeuw", "Kwakkel", "Bakfiets", "Strandjutter"]),
                          now - i * 1700, i, random.randint(4, 60 if res4k else 15) * 1024 ** 3))
    for show, (seasons, eps, genre) in SERIES.items():
        for s in range(1, seasons + 1):
            done_eps = eps if s < seasons else max(2, eps - 2)
            for e in range(1, done_eps + 1):
                if (s, e) == (1, 4) and show == "Kantoortuin":
                    continue  # ontbrekende aflevering
                for q in ("2160p.WEB-DL.DDP5.1.DV.H.265-POLDER NLsubs", "1080p.WEB.h264-GRACHT"):
                    if q.startswith("2160") and random.random() < 0.3:
                        continue
                    i += 1
                    spots.append(_hdr(f"{show}.S{s:02d}E{e:02d}.{q}", 0, {"a": [9], "d": [genre], "z": [1]},
                                      random.choice(["Duinvos", "Serieman", "Zeemeeuw"]),
                                      now - (seasons - s) * 86400 * 3 - (done_eps - e) * 3600 - i * 7, i,
                                      random.randint(2, 9) * 1024 ** 3))
            if s < seasons and random.random() < 0.6:
                i += 1
                spots.append(_hdr(f"{show}.S{s:02d}.COMPLETE.1080p.WEB-DL.NLsubs", 0, {"a": [9], "d": [genre], "z": [1]},
                                  "Serieman", now - 86400 * 5 - i, i, random.randint(20, 60) * 1024 ** 3))
    i += 1
    spots.append(_hdr("Dijkwachters S01-S03 2160p NLsubs", 0, {"a": [9], "d": [20], "z": [1]}, "Serieman", now - 86400 * 9, i, 180 * 1024 ** 3))
    for t, h, sub in [("DJ Zeewind - Live op het Strand 2026", 1, {"a": [0], "d": [3]}), ("De Grachtengordels - Goud (2026) FLAC", 1, {"a": [2], "d": [13]}),
                      ("Polderbouwer 2026-KLOMP", 2, {"a": [0], "c": [2]}), ("Fotobewerker Pro 2026 v27.1", 3, {"a": [0], "b": [2]}),
                      ("Het Dagblad 02-12-2026", 0, {"a": [11], "c": [2], "d": [43], "z": [2]})]:
        i += 1
        spots.append(_hdr(t, h, sub, "Duinvos", now - i * 900, i, random.randint(1, 20) * 1024 ** 3 // 4))
    # Spotteridentiteit (sinds 9.3b5): elke afzender een eigen (nagemaakte) sleutel; de handtekening klopt
    keys = {name: random.getrandbits(384).to_bytes(48, "big") for name in sorted({sp.poster for sp in spots})}
    for sp in spots:
        sp.key, sp.sig = keys[sp.poster], SIG_VALID
    # Artikelnummers in volgorde van binnenkomst (oud naar nieuw), zoals op een echte server
    spots.sort(key=lambda sp: sp.stamp)
    for n, sp in enumerate(spots, start=1):
        sp.artnum = n
    added = db.add_spots(spots, genre_of)
    # Laat de spots van de laatste uren als 'nieuw' (dikgedrukt) zien
    db.runtime_set("last_seen", max([sp.artnum for sp in spots if sp.stamp < now - 3 * 3600], default=0))
    return added
