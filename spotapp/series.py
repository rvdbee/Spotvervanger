"""Groeperen van spots: films met al hun varianten, en series per seizoen,
inclusief een downloadplan (beste versie per aflevering of seizoenpakket)."""
from __future__ import annotations

from collections import defaultdict

from .releases import Prefs, score


def spot_score(s: dict, prefs: Prefs) -> float:
    return score(s.get("rel") or {}, prefs, s.get("size") or 0)


def group_variants(spots: list[dict], prefs: Prefs) -> list[dict]:
    """Groepeert spots met dezelfde naam (+ jaar, + aflevering) tot één regel.
    Volgorde: op meest recente spot; binnen de groep op voorkeur."""
    groups: dict[tuple, dict] = {}
    order: list[tuple] = []
    for s in spots:
        if s.get("kind") == "serie":
            k = ("serie", s["namekey"], s.get("season"), s.get("season_end"), s.get("episode"), bool(s.get("is_pack")))
        elif s.get("kind") == "film" and s.get("namekey"):
            k = ("film", s["namekey"], s.get("year"))
        else:
            k = ("x", s["messageid"])
        if k not in groups:
            groups[k] = {"key": "|".join(str(x) for x in k), "variants": [], "newest": s.get("stamp", 0)}
            order.append(k)
        groups[k]["variants"].append(s)
    out = []
    for k in order:
        g = groups[k]
        g["variants"].sort(key=lambda s: spot_score(s, prefs), reverse=True)
        best = g["variants"][0]
        g["best"] = best
        g["count"] = len(g["variants"])
        g["downloaded"] = any(v.get("downloaded_at") for v in g["variants"])
        out.append(g)
    return out


def ep_label(season: int | None, episode: int | None = None, episode_end: int | None = None,
             season_end: int | None = None) -> str:
    if season is None:
        return "Compleet"
    if season_end:
        return f"S{season:02d}-S{season_end:02d}"
    if episode is None:
        return f"S{season:02d}"
    if episode_end:
        return f"S{season:02d}E{episode:02d}-E{episode_end:02d}"
    return f"S{season:02d}E{episode:02d}"


def build_show(spots: list[dict], prefs: Prefs, downloaded_eps: set | None = None) -> dict:
    """Bouwt een overzicht van één serie: per seizoen de afleveringen, de beste
    versie per aflevering en een eventueel seizoenpakket."""
    downloaded_eps = downloaded_eps or set()
    if not spots:
        return {}
    seasons: dict[int, dict] = defaultdict(lambda: {"episodes": defaultdict(list), "packs": []})
    multi_packs: list[dict] = []
    for s in spots:
        se = s.get("season")
        if s.get("is_pack"):
            if s.get("season_end") or se is None:
                multi_packs.append(s)
            else:
                seasons[se]["packs"].append(s)
        elif se is not None and s.get("episode") is not None:
            seasons[se]["episodes"][s["episode"]].append(s)
            # Dubbele afleveringen (E01-E02) ook onder het tweede nummer tonen
            if s.get("episode_end"):
                for e in range(s["episode"] + 1, s["episode_end"] + 1):
                    seasons[se]["episodes"][e].append(s)

    best_name = max(spots, key=lambda s: s.get("stamp", 0))["name"]
    show = {"name": best_name, "namekey": spots[0]["namekey"], "seasons": [], "multi_packs": []}
    for se in sorted(seasons):
        data = seasons[se]
        eps = []
        for e in sorted(data["episodes"]):
            variants = sorted(data["episodes"][e], key=lambda s: spot_score(s, prefs), reverse=True)
            eps.append({
                "episode": e,
                "best": variants[0],
                "variants": variants,
                "downloaded": (se, e) in downloaded_eps or any(v.get("downloaded_at") for v in variants),
            })
        packs = sorted(data["packs"], key=lambda s: spot_score(s, prefs), reverse=True)
        numbers = [e["episode"] for e in eps]
        missing = [n for n in range(1, max(numbers) + 1) if n not in numbers] if numbers else []
        plan, plan_kind = season_plan(eps, packs, prefs)
        show["seasons"].append({
            "season": se,
            "label": f"S{se:02d}",
            "episodes": eps,
            "packs": packs,
            "episode_numbers": numbers,
            "missing": missing,
            "plan": [p["messageid"] for p in plan],
            "plan_kind": plan_kind,
            "downloaded": bool(eps) and all(e["downloaded"] for e in eps) or any(p.get("downloaded_at") for p in packs),
        })
    show["multi_packs"] = sorted(multi_packs, key=lambda s: spot_score(s, prefs), reverse=True)
    show["season_numbers"] = [s["season"] for s in show["seasons"]]
    show["latest"] = max(s.get("stamp", 0) for s in spots)
    return show


def season_plan(eps: list[dict], packs: list[dict], prefs: Prefs) -> tuple[list[dict], str]:
    """Kiest wat er voor een heel seizoen naar SABnzbd moet: een seizoenpakket als
    dat minstens zo goed is als de losse afleveringen, anders de beste versie van
    iedere aflevering (dubbele afleveringen maar één keer)."""
    ep_spots: list[dict] = []
    seen = set()
    for e in eps:
        b = e["best"]
        if b["messageid"] not in seen:
            seen.add(b["messageid"])
            ep_spots.append(b)
    if packs:
        best_pack = packs[0]
        avg_ep = (sum(spot_score(s, prefs) for s in ep_spots) / len(ep_spots)) if ep_spots else -1e9
        if spot_score(best_pack, prefs) >= avg_ep - 5:
            return [best_pack], "pakket"
    return ep_spots, "afleveringen"


def all_seasons_plan(show: dict, prefs: Prefs) -> list[str]:
    """Plan voor alle seizoenen: een multi-seizoenpakket als dat alles dekt en
    goed genoeg is, anders het plan per seizoen."""
    per_season = [mid for s in show["seasons"] for mid in s["plan"]]
    if show.get("multi_packs"):
        mp = show["multi_packs"][0]
        covered = set(range(mp.get("season") or 1, (mp.get("season_end") or mp.get("season") or 1) + 1))
        have = set(show["season_numbers"])
        if mp.get("season") is None or have <= covered:
            return [mp["messageid"]]
    return per_season


def season_suggestion(show: dict, season: int, exclude: set[str]) -> dict | None:
    """Na het versturen van één aflevering: is er meer van dit seizoen/deze serie?"""
    s = next((x for x in show.get("seasons", []) if x["season"] == season), None)
    if not s:
        return None
    rest = [mid for mid in s["plan"] if mid not in exclude]
    other_seasons = [x["season"] for x in show["seasons"] if x["season"] != season]
    if not rest and not other_seasons:
        return None
    return {
        "name": show["name"],
        "namekey": show["namekey"],
        "season": season,
        "season_label": s["label"],
        "season_count": len(rest),
        "season_kind": s["plan_kind"],
        "other_seasons": [f"S{n:02d}" for n in other_seasons],
    }
