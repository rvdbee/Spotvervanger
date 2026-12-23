"""Snelheidsbewaking (sinds 10.0b3).

De gewone tests werken met een handvol spots. Daar is alles snel, ook een lijst die eerst de hele tabel sorteert of
een status die alle spots telt. Wat pas bij een grote database opvalt, staat daarom hier.

Altijd, bij de gewone tests: het plan dat SQLite kiest voor de opdrachten achter de lijst, de mappen, zoeken, de
status en het series-overzicht (test_lists_take_their_rows_in_order en test_polling_reads_no_whole_table). Dat plan
hangt niet af van het aantal spots (de app laat SQLite geen statistieken bijhouden), dus een kleine database zegt
hier hetzelfde als een grote.

Alleen met SPOTAPP_SPEED=1 (op GitHub de job 'speed'; het duurt een paar minuten): twee databases met verzonnen
spots, een kleine en een die acht keer zo groot is, en dezelfde verzoeken op allebei. Wat niet van de grootte mag
afhangen, mag op de grote niet evenredig langer duren. Het is een verhouding en geen vaste tijd, zodat de test op
een snelle en op een trage computer hetzelfde zegt. SPOTAPP_SPEED_SPOTS = het aantal spots van de grote (standaard
een miljoen).
"""
import os
import random
import re
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from spotapp.app import create_app
from spotapp.db import CACHE_MB_BULK, DB
from spotapp.spotnet import SIG_VALID, SpotHeader, genre_of

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")  # de TestClient heet 'testserver'

SPEED = os.environ.get("SPOTAPP_SPEED") == "1"
LARGE = int(os.environ.get("SPOTAPP_SPEED_SPOTS") or 1_000_000)
FACTOR = 8       # de grote database heeft zoveel keer de spots van de kleine
NEW = 20_000     # zoveel spots komen erbij terwijl de app draait: die zijn 'nieuw'
BATCH = 5_000    # spots per keer opslaan, zoals het ophalen dat doet
STEP = 300       # seconden tussen twee spots

# Verzoeken die niet van de grootte van de database mogen afhangen: ze geven de nieuwste 1.000 (of 100) terug, of
# iets wat de app bijhoudt. {before}, {filter}, {word} en {key} worden ingevuld (zie Site).
SAME = {
    "de lijst": "/api/spots?limit=1000",
    "verder laden": "/api/spots?limit=1000&before={before}",
    "de map Films": "/api/spots?category=films&limit=1000",
    "2160p met Nederlandse ondertitels": "/api/spots?min_res=2160&nlsub=true&limit=1000",
    "alleen nieuwe spots": "/api/spots?only_new=true&limit=1000",
    "zoeken op een woord": "/api/spots?q=zomer&limit=1000",
    "sorteren op afzender": "/api/spots?sort=poster&limit=1000",
    "een eigen filter": "/api/spots?filter={filter}&limit=1000",
    "de status": "/api/status",
    "het series-overzicht": "/api/series",
    "Newznab: de nieuwste": "/newznab/api?t=search&apikey={key}&limit=100",
    "Newznab: zoeken": "/newznab/api?t=search&apikey={key}&q=zomer&limit=100",
}
# Verzoeken die wel met de database meegroeien, omdat ze alle spots (of alle treffers) moeten bekijken. Dat is
# bekend en zo gelaten; ze mogen alleen niet harder groeien dan de database zelf.
GROWS = {
    "sorteren op titel": "/api/spots?sort=title&limit=1000",
    "sorteren op grootte": "/api/spots?sort=size&limit=1000",
    "zoeken op drie woorden": "/api/spots?q=zilveren+rivier+2160p&limit=1000",
    # Zijn er onder de nieuwe spots minder dan duizend met het woord, dan zoekt de app ook op woorddelen, en dat kijkt
    # naar alle spots met dat woord, niet alleen naar de nieuwe
    "de nieuwe spots van een filter met een zoekwoord": "/api/spots?filter={word}&only_new=true&limit=1000",
}
SHORT = ("zoeken op drie woorden", "de nieuwe spots van een filter met een zoekwoord")  # geven geen volle lijst
# Wat geen gewoon verzoek is (zie measure): een partij van BATCH nieuwe spots opslaan, en twee verzoeken vlak nadat
# er een spot bij is gekomen
STORE = "nieuwe spots opslaan"
AFTER = {"de status nadat er spots bij zijn gekomen": "/api/status",
         "het series-overzicht nadat er spots bij zijn gekomen": "/api/series"}

WORDS = ("de het een van en in op met the of to love night dark last house city king queen war man woman story world "
         "blue red black white secret dead life game time home girl boy star fire water zomer winter nacht dag stad "
         "dorp zee land berg rivier oude nieuwe kleine grote laatste eerste verloren gevonden stille wilde gouden "
         "zilveren ijzeren glazen houten vrije lange korte hoge lage diepe").split()
TEAMS = ("POLDER", "GRACHT", "MOLEN", "KLOMP", "TULP", "DIJK")
RES = ("2160p", "1080p", "1080p", "1080p", "720p", "")
SOURCE = ("WEB-DL", "WEBRip", "BluRay", "REMUX", "HDTV")
CODEC = ("x264", "x265", "H.264", "HEVC")
EXTRA = ("", "", "", "NLsubs", "DUTCH", "HDR", "DDP5.1", "Atmos", "PROPER")
KINDS = ("film",) * 25 + ("serie",) * 35 + ("erotiek",) * 15 + ("boek",) * 5 + ("muziek",) * 10 + ("spel",) * 4 + ("app",) * 6
_fixed = random.Random(7)
NAMES = [" ".join(_fixed.choices(WORDS, k=_fixed.randint(1, 4))).title() for _ in range(20_000)]
SHOWS = [" ".join(_fixed.choices(WORDS, k=_fixed.randint(2, 3))).title() for _ in range(1_000)]
KEYS = [_fixed.randbytes(48) for _ in range(4_000)]  # elke afzender zijn eigen sleutel, zoals op Spotnet


def spots(first: int, count: int, end: int, now: int) -> list[SpotHeader]:
    """`count` verzonnen spots uit een reeks van `end` stuks, te beginnen bij nummer `first`. De laatste van de reeks
    is van nu, elke eerdere vijf minuten ouder. Films, series en de rest ongeveer in de verhouding van Spotnet, met
    titels zoals daar. Welke spots het zijn hangt alleen van de nummers af: elke keer dezelfde."""
    rnd = random.Random(first)
    pick, out = rnd.choice, []
    for i in range(first, first + count):
        kind = pick(KINDS)
        quality = ".".join(p for p in (pick(RES), pick(SOURCE), pick(EXTRA), pick(CODEC)) if p) + "-" + pick(TEAMS)
        hcat, sub = 0, {}
        if kind == "film":
            name, year = pick(NAMES), rnd.randint(1960, 2026)
            title = (f"{name.replace(' ', '.')}.{year}.{quality}" if rnd.random() < 0.7
                     else f"{name} ({year}) - {pick(RES) or 'SD'} {pick(CODEC)} - NLsub")
            sub = {"a": [pick((9, 9, 6, 15, 0, 3))], "b": [pick((11, 12, 3, 4, 13))], "c": [pick((0, 1, 2, 3, 10, 11))],
                   "d": sorted({rnd.randrange(22) for _ in range(rnd.randint(0, 3))}), "z": [0]}
        elif kind == "serie":
            show, season = pick(SHOWS).replace(" ", "."), rnd.randint(1, 4)
            title = (f"{show}.S{season:02d}E{rnd.randint(1, 10):02d}.{quality}" if rnd.random() < 0.9
                     else f"{show}.S{season:02d}.COMPLETE.{quality}")
            sub = {"a": [pick((9, 9, 6, 15))], "b": [pick((11, 4, 4, 13))], "c": [pick((0, 1, 2))],
                   "d": sorted({rnd.randrange(22) for _ in range(rnd.randint(0, 2))}), "z": [1]}
        elif kind == "erotiek":
            title = f"{pick(NAMES)} {pick(RES)}".strip()
            sub = {"a": [9], "b": [11], "d": [rnd.randrange(72, 90)], "z": [3]}
        elif kind == "boek":
            title = f"{pick(NAMES)} - {pick(NAMES)} (epub)"
            sub = {"a": [5], "c": [pick((1, 2))], "d": [rnd.randrange(22)], "z": [2]}
        elif kind == "muziek":
            hcat, title = 1, f"{pick(NAMES)} - {pick(NAMES)} ({rnd.randint(1960, 2026)}) FLAC"
            sub = {"a": [pick((0, 8, 6))], "b": [0], "c": [7], "d": [rnd.randrange(30)], "z": [0]}
        elif kind == "spel":
            hcat, title = 2, f"{pick(NAMES)} v{rnd.randint(1, 9)}.{rnd.randint(0, 99)}"
            sub = {"a": [rnd.randrange(19)], "b": [2], "c": [rnd.randrange(10)]}
        else:
            hcat, title = 3, f"{pick(NAMES)} {rnd.randint(1, 30)}.{rnd.randint(0, 9)} x64"
            sub = {"a": [rnd.randrange(8)], "b": [pick((0, 1, 2, 23, 24, 27, 28))]}
        poster = rnd.randrange(len(KEYS))
        out.append(SpotHeader(messageid=f"{i}.{rnd.getrandbits(40):x}@spot.net", title=title,
                              tag=pick(("", "", "nlsub", "x264", "flac")), poster=f"spotter{poster}", hcat=hcat,
                              subcats=sub, size=int(rnd.lognormvariate(21.5, 1.3)), stamp=now - (end - 1 - i) * STEP,
                              artnum=i + 1, key=KEYS[poster], sig=SIG_VALID))
    return out


def fill(target, first: int, count: int, end: int, now: int) -> float:
    """Spots opslaan zoals het ophalen dat doet: in partijen, met de ruime cache van dat proces. `target` is het
    bestand, of een verbinding die al open staat (zoals het ophaalproces er een houdt voor een hele ronde). Geeft
    terug hoeveel seconden het opslaan zelf kostte (het verzinnen van de spots telt niet mee)."""
    bulk = target if isinstance(target, DB) else DB(target, cache_mb=CACHE_MB_BULK)
    spent = 0.0
    try:
        for start in range(first, first + count, BATCH):
            batch = spots(start, min(BATCH, first + count - start), end, now)
            t = time.perf_counter()
            bulk.add_spots(batch, genre_of)
            spent += time.perf_counter() - t
    finally:
        if bulk is not target:
            bulk.close()
    return spent


class Site:
    """Een database met `total` spots en de app erop, zoals bij iemand die hem gebruikt: Newznab aan, een paar eigen
    filters, en de laatste `new` spots komen binnen terwijl de app al open staat (arrive): die zijn dus nieuw."""

    def __init__(self, folder, total: int, now: int, new: int = NEW):
        self.path, self.total, self.now, self.new, self.arrived = folder / "spots.db", total, now, new, 0
        self.extra = iter(range(total, total + 10_000))
        fill(self.path, 0, total - new, total, now)
        self.bulk = DB(self.path, cache_mb=CACHE_MB_BULK)  # het ophaalproces, dat naast de app nieuwe spots opslaat
        self.client = TestClient(create_app(db_path=str(self.path), data_dir=str(folder), start_scheduler=False))
        assert self.client.post("/api/settings", json={"newznab_enabled": True}).status_code == 200
        self.fields: dict = {}  # wat er in de adressen wordt ingevuld
        self.fields = {"key": self.get("/api/newznab").json()["key"],
                       "filter": self.add_filter("Films in 2160p", {"category": "films", "min_res": 2160}),
                       # zonder teller in de zijbalk: zie GROWS
                       "word": self.add_filter("Zomer", {"q": "zomer"}, show_new=False)}
        self.add_filter("Series met ondertitels", {"category": "series", "nlsub": True})
        assert self.get("/api/status").json()["total"] == total - new  # de interface staat open: tot hier is gezien

    def add_filter(self, name: str, spec: dict, show_new: bool = True) -> int:
        r = self.client.post("/api/filters", json={"name": name, "spec": spec, "show_new": show_new})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def get(self, url: str):
        r = self.client.get(url.format(**self.fields))
        assert r.status_code == 200, (url, r.text[:300])
        return r

    def arrive(self, count: int = 0) -> float:
        """Er komen nieuwe spots binnen: de volgende `count`, of alle die er nog moeten komen. Geeft de tijd die het
        opslaan kostte."""
        first = self.total - self.new + self.arrived
        count = min(count or self.new, self.total - first)
        spent = fill(self.bulk, first, count, self.total, self.now)
        self.arrived += count
        self.fields["before"] = self.get("/api/spots?limit=1000").json()["next"]["before"]
        return spent

    def one_more(self) -> None:
        """Er komt nog een spot bij: de status rekent daarna alles opnieuw uit in plaats van het te onthouden."""
        i = next(self.extra)
        fill(self.bulk, i, 1, i + 1, self.now)

    def close(self) -> None:
        self.bulk.close()
        self.client.app.state.db.close()


# ---------- het plan van SQLite (altijd) ----------

READS_SPOTS = re.compile(r"^(SCAN|SEARCH) (spots|s)\b")
# Alle spots langs, via de tabel of via een index. De ene uitzondering is de index met alleen de verborgen spots.
WHOLE_TABLE = re.compile(r"^SCAN (spots|s)\b(?!.*\bix_spots_hidden\b)")
SORTS_ALL = "USE TEMP B-TREE FOR ORDER BY"       # alle rijen ophalen en dan pas sorteren


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    """Een kleine database met de app erop, en elke opdracht die de app naar de database stuurt (van welke draad
    ook, met de waarden ingevuld)."""
    seen: list[str] = []
    real = DB.conn

    def conn(self):
        c = real(self)
        c.set_trace_callback(seen.append)
        return c
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DB, "conn", conn)
        site = Site(tmp_path_factory.mktemp("plan"), 3000, int(time.time()), new=1000)
        site.arrive()
        plain = sqlite3.connect(site.path)
        yield site, seen, plain
        plain.close()
        site.close()


def explain(plain, sql: str) -> list[str]:
    try:
        return [row[3] for row in plain.execute("EXPLAIN QUERY PLAN " + sql)]
    except sqlite3.Error as e:
        raise AssertionError(f"geen plan voor {sql[:200]}: {e}") from None


def plans(tiny, url: str) -> list[tuple[str, list[str]]]:
    """Wat een verzoek aan de database vraagt: per opdracht de tekst en het plan dat SQLite ervoor kiest. Het
    verzoek moet ook echt iets opleveren: een lege lijst zegt niets over hoe een volle wordt opgehaald."""
    site, seen, plain = tiny
    seen.clear()
    r = site.get(url)
    if "/api/spots" in url:
        assert r.json()["groups"], url
    elif "/newznab/" in url:
        assert "<item>" in r.text, url
    return [(sql, explain(plain, sql)) for sql in list(seen) if sql.lstrip().upper().startswith(("SELECT", "WITH"))]


def test_the_plan_check_reads_this_sqlite(tiny):
    """De controles hieronder lezen de tekst van het plan. Die tekst is van SQLite en niet overal dezelfde versie:
    hier twee opdrachten waarvan vaststaat wat het plan is, zodat een andere schrijfwijze opvalt in plaats van dat
    de controles stil niets meer zien."""
    plain = tiny[2]
    plan = explain(plain, "SELECT * FROM spots s ORDER BY s.size + s.stamp LIMIT 10")
    assert SORTS_ALL in plan and any(WHOLE_TABLE.match(p) for p in plan), plan
    plan = explain(plain, "SELECT category, COUNT(*) FROM spots GROUP BY category")  # alle spots, via een index
    assert any(WHOLE_TABLE.match(p) for p in plan), plan
    plan = explain(plain, "SELECT * FROM spots s WHERE s.category = 'films' ORDER BY s.id DESC LIMIT 10")
    assert SORTS_ALL not in plan and not any(WHOLE_TABLE.match(p) for p in plan), plan
    assert any(READS_SPOTS.match(p) for p in plan), plan
    assert not WHOLE_TABLE.match("SCAN spots USING COVERING INDEX ix_spots_hidden")


@pytest.mark.parametrize("name", [n for n in SAME if n not in ("de status", "het series-overzicht")])
def test_lists_take_their_rows_in_order(tiny, name):
    """De lijst, een map, zoeken, alleen nieuw, een eigen filter, Newznab: SQLite leest de spots in de gevraagde
    volgorde en stopt zodra het er genoeg heeft. Moet het eerst alles ophalen en sorteren, dan duurt elke klik bij
    een paar miljoen spots een seconde in plaats van een paar honderdsten."""
    found = [(sql, plan) for sql, plan in plans(tiny, SAME[name]) if any(READS_SPOTS.match(p) for p in plan)]
    assert found, "het verzoek las geen spots"
    for sql, plan in found:
        assert SORTS_ALL not in plan, (name, sql[:200], plan)


@pytest.mark.parametrize("name", ["de status", "het series-overzicht", "alleen nieuwe spots"])
def test_polling_reads_no_whole_table(tiny, name):
    """De status (om de paar seconden, voor elk open tabblad), het series-overzicht en 'alleen nieuw' lopen nergens
    de hele tabel met spots door: ze lezen de tellers die de app bijhoudt en alleen de spots die nieuw zijn."""
    if name == "de status":
        tiny[0].one_more()
    found = plans(tiny, SAME[name])
    assert any(READS_SPOTS.match(p) for _, plan in found for p in plan), "het verzoek las geen spots"
    for sql, plan in found:
        assert not any(WHOLE_TABLE.match(p) for p in plan), (name, sql[:200], plan)


def test_series_with_something_new_are_found_among_the_new_spots_only(tmp_path):
    """Welke series iets nieuws hebben, zoekt de app sinds 10.0b3 alleen nog tussen de nieuwe spots (eerder liep
    dat alle spots langs: bij een paar miljoen spots een seconde wachten bij het openen van Series). De uitkomst is
    dezelfde als bij alles langslopen: ook met verborgen spots, met spots die alsnog onder de grens binnenkwamen, met
    spots van langer dan een maand terug, en als er niets nieuw is."""
    now = int(time.time())
    fill(tmp_path / "spots.db", 0, 1250, 14_000, now)     # anderhalve maand oud
    fill(tmp_path / "spots.db", 1250, 1250, 2500, now)    # van de laatste dagen
    db = DB(tmp_path / "spots.db")
    for poster in range(0, len(KEYS), 25):
        db.block_poster(f"spotter{poster}")
    rows = [tuple(r) for r in db.conn().execute("SELECT id, artnum, kind, namekey, hidden FROM spots")]
    assert sum(1 for r in rows if r[4]) > 20 and sum(1 for r in rows if r[2] == "serie") > 500
    rnd, sizes = random.Random(3), set()
    for after in (2500, 2499, 2490, 2300, 1500, 1200, 0):
        for late in (0, 3, 60):
            also = tuple(sorted(rnd.sample(range(1, after + 1), min(late, after))))
            floor = db.new_id_floor(after, also)
            want = set() if floor is None else {
                key for spot_id, artnum, kind, key, hidden in rows
                if spot_id >= floor and (artnum > after or artnum in also) and kind == "serie" and key and not hidden}
            assert db.new_show_keys(after, also) == want, (after, also)
            sizes.add(len(want))
    assert 0 in sizes and max(sizes) > 100, sizes
    db.close()


# ---------- meten op een grote database (alleen met SPOTAPP_SPEED=1) ----------

def best(fn, before=None, runs: int = 3) -> float:
    """De snelste van een paar keer, na twee keer warmdraaien: zo telt een toevallige hapering niet mee."""
    times = []
    for i in range(runs + 2):
        if before:
            before()
        t = time.perf_counter()
        fn()
        if i >= 2:
            times.append(time.perf_counter() - t)
    return min(times)


def measure(small: Site, large: Site) -> tuple[dict[str, float], dict[str, float]]:
    """Alle tijden (in seconden) op de kleine en op de grote database. Om en om gemeten, drie rondes: is de computer
    even traag, dan treft dat ze allebei."""
    sites = (small, large)
    out: tuple[dict, dict] = ({}, {})
    for _ in range(NEW // BATCH):  # het opslaan in partijen, ook om en om; de snelste partij telt
        for site, times in zip(sites, out):
            times[STORE] = min(times.get(STORE, 1e9), site.arrive(BATCH))
    for name, url in {**SAME, **GROWS}.items():
        if "/api/spots" in url and name not in SHORT:
            for site in sites:  # elke lijst is vol: anders vergelijken we een korte lijst met een lange
                assert sum(len(g["variants"]) for g in site.get(url).json()["groups"]) == 1000, (name, site.total)
        for _ in range(3):
            for site, times in zip(sites, out):
                times[name] = min(times.get(name, 1e9), best(lambda site=site, url=url: site.get(url)))
    for name, url in AFTER.items():  # wat de app onthoudt tot er spots bij komen: hier telkens opnieuw uitgerekend
        for _ in range(3):
            for site, times in zip(sites, out):
                took = best(lambda site=site, url=url: site.get(url), before=site.one_more)
                times[name] = min(times.get(name, 1e9), took)
    return out


@pytest.fixture(scope="module")
def times(tmp_path_factory):
    now = int(time.time())
    sites = (Site(tmp_path_factory.mktemp("klein"), LARGE // FACTOR, now), Site(tmp_path_factory.mktemp("groot"), LARGE, now))
    small, large = measure(*sites)
    for site in sites:
        site.close()
    width = max(map(len, large))
    print(f"\n{'':{width}}  {LARGE // FACTOR:>11,} {LARGE:>11,} spots".replace(",", "."))
    for name in large:
        print(f"{name:{width}}  {small[name] * 1000:9.1f} ms {large[name] * 1000:9.1f} ms   x {large[name] / small[name]:.2f}")
    return small, large


speed = pytest.mark.skipif(not SPEED, reason="de snelheidsbewaking draait alleen met SPOTAPP_SPEED=1 (duurt minuten)")


@speed
@pytest.mark.parametrize("name", [*SAME, STORE, *AFTER])
def test_does_not_get_slower_with_more_spots(times, name):
    """Acht keer zoveel spots, en dit duurt hooguit twee keer zo lang (plus een paar milliseconden speling voor wat
    toch al bijna niets kost). Wie hier de hele tabel gaat doorlopen, komt op acht keer."""
    small, large = times
    assert large[name] <= small[name] * 2 + 0.003, (
        f"{name}: {small[name] * 1000:.1f} ms bij {LARGE // FACTOR} spots, {large[name] * 1000:.1f} ms bij {LARGE}")


@speed
@pytest.mark.parametrize("name", list(GROWS))
def test_grows_no_faster_than_the_database(times, name):
    """Wat alle spots (of alle spots met een woord) moet bekijken, groeit mee met de database, maar niet harder."""
    small, large = times
    assert large[name] <= small[name] * FACTOR * 1.5 + 0.02, (
        f"{name}: {small[name] * 1000:.1f} ms bij {LARGE // FACTOR} spots, {large[name] * 1000:.1f} ms bij {LARGE}")
