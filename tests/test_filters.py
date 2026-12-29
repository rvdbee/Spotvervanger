"""Mijn filters, sorteren op een kolom en verder laden (9.3b6): spotapp/filters.py, db.query_spots en de API."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from spotapp import filters as mf
from spotapp import spotnet
from spotapp.app import create_app
from spotapp.db import DB, SORT_SQL, sort_rows
from spotapp.spotnet import genre_of, spotter_id

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")  # de TestClient heet 'testserver'
DAY = 86400
ACTIE, DRAMA, HORROR, THRILLER = 0, 7, 12, 20
KEY_A = ((1 << 383) | 0xA11CE).to_bytes(48, "big")
KEY_B = ((1 << 383) | 0xB0B).to_bytes(48, "big")


def spot(mid, title, *, z=0, a=9, d=(), c=(), poster="Poster", days=1, artnum=0, gb=0.0, key=b""):
    sub = {"z": [z], "a": [a]}
    if d:
        sub["d"] = list(d)
    if c:
        sub["c"] = list(c)
    return spotnet.SpotHeader(messageid=mid, title=title, hcat=0, subcats=sub, poster=poster,
                              stamp=int(time.time() - days * DAY), artnum=artnum, size=int(gb * (1 << 30)),
                              key=key, sig=spotnet.SIG_VALID if key else spotnet.SIG_TODO)


SPOTS = [
    spot("f1@x", "Actie.Film.2024.2160p", d=[ACTIE], poster="Alfa", days=1, artnum=1, gb=40, key=KEY_A),
    spot("f2@x", "Actie.Horror.2023.1080p", d=[ACTIE, HORROR], poster="Bravo", days=2, artnum=2, gb=8, key=KEY_B),
    spot("f3@x", "Drama.Film.2022.720p", d=[DRAMA], c=[2], poster="alfa", days=10, artnum=3, gb=2, key=KEY_A),
    spot("f4@x", "Thriller.2021.2160p", d=[THRILLER], poster="Charlie", days=40, artnum=4, gb=60),
    spot("s1@x", "Serie.S01E01.1080p", z=1, d=[DRAMA], poster="Bravo", days=0.5, artnum=5, gb=1.5),
]


@pytest.fixture
def app(tmp_path):
    a = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    a.state.db.add_spots(SPOTS, genre_of)
    return a


def mids(client, **params):
    r = client.get("/api/spots", params={"group": False, **params})
    assert r.status_code == 200, r.text
    return [v["messageid"] for g in r.json()["groups"] for v in g["variants"]]


# ---------- nakijken ----------

def test_clean_spec_fills_in_and_checks():
    spec = mf.clean_spec({"category": "films", "sub": {"d": {"in": [ACTIE, ACTIE], "out": [HORROR, ACTIE]}},
                          "q": "  2160p   -cam ", "desc": True, "posters": "Alfa, alfa ,Bravo", "spotters": ["AbC123"],
                          "days": 30, "min_res": 1080, "nlsub": True, "size_min": "1.5", "size_max": 40})
    assert spec == {**mf.EMPTY_SPEC, "category": "films", "sub": {"d": {"in": [ACTIE], "out": [HORROR]}},
                    "q": "2160p -cam", "desc": True, "posters": ["Alfa", "Bravo"], "spotters": ["AbC123"],
                    "days": 30, "min_res": 1080, "nlsub": True, "size_min": 1.5, "size_max": 40.0}
    assert mf.clean_spec("{}") == mf.EMPTY_SPEC and mf.clean_spec(json.dumps(spec)) == spec
    assert mf.clean_spec({"desc": True})["desc"] is False  # zonder zoekwoorden niets om in te zoeken
    bad = [
        ({"onbekend": 1}, "Ongeldig filter"), ("geen json", "Ongeldig filter"), ([], "Ongeldig filter"),
        ({"category": "auto's"}, "Onbekende categorie"),
        ({"sub": {"d": {"in": [ACTIE]}}}, "Ongeldig filter"),                         # Alles heeft geen subcategorieën
        ({"category": "films", "sub": {"x": {"in": [1]}}}, "Ongeldig filter"),         # letter hoort niet bij films
        ({"category": "films", "sub": {"d": {"in": [999]}}}, "Ongeldig filter"),       # waarde bestaat niet
        ({"category": "films", "sub": {"d": {"in": ["0"]}}}, "Ongeldig filter"),
        ({"category": "films", "sub": {"d": {"in": [True]}}}, "Ongeldig filter"),
        ({"category": "films", "sub": {"d": {"maybe": [1]}}}, "Ongeldig filter"),
        ({"days": 2}, "Ongeldig filter"), ({"min_res": 1000}, "Ongeldig filter"), ({"nlsub": "ja"}, "Ongeldig filter"),
        ({"q": "x" * 201}, "Zoekwoorden"), ({"q": 5}, "Zoekwoorden"),
        ({"posters": ["x" * 65]}, "Ongeldige afzender"), ({"posters": ["a\x00b"]}, "Ongeldige afzender"),
        ({"posters": [f"p{i}" for i in range(21)]}, "Hooguit"),
        ({"spotters": ["abc-12"]}, "Ongeldig spotter-ID"), ({"spotters": [1]}, "Ongeldig filter"),
        ({"size_min": "veel"}, "Grootte"), ({"size_min": -1}, "Grootte"), ({"size_max": 5000}, "Grootte"),
        ({"size_min": "nan"}, "Grootte"), ({"size_min": 5, "size_max": 2}, "groter"),
    ]
    for raw, text in bad:
        with pytest.raises(mf.FilterError, match=text):
            mf.clean_spec(raw)


def test_clean_filter():
    f = mf.clean_filter({"name": "  Mijn   films ", "icon": "🎬", "show_new": False, "spec": {"category": "films"}})
    assert f == {"name": "Mijn films", "icon": "🎬", "show_new": False, "spec": {**mf.EMPTY_SPEC, "category": "films"}}
    for raw, text in [({"name": " "}, "naam"), ({"name": "x" * 41}, "hooguit"), ({"name": "a\x00b"}, "tekens in de naam"),
                      ({"name": "x", "icon": "<img>"}, "pictogram"), ({"name": "x", "spec": {"days": 5}}, "Ongeldig"),
                      ("x", "Ongeldig")]:
        with pytest.raises(mf.FilterError, match=text):
            mf.clean_filter(raw)


def test_spec_where_uses_parameters_only():
    """Wat iemand in een filter zet, komt nooit als tekst in de SQL: alleen als parameter."""
    spec = mf.clean_spec({"category": "films", "sub": {"d": {"in": [ACTIE], "out": [HORROR]}},
                          "posters": ["x' OR 1=1 --"], "spotters": ["abc"], "size_min": 1})
    where, args = mf.spec_where(spec)
    sql = " AND ".join(where)
    assert "OR 1=1" not in sql and "abc" not in sql and "$.d" not in sql
    assert args == ["$.d", ACTIE, "$.d", HORROR, "x' OR 1=1 --", "abc", 1 << 30]


def test_options_translated(app):
    c = TestClient(app)
    o = c.get("/api/filters/options").json()
    assert "" in o["icons"] and o["days"] == list(mf.DAYS)
    films = o["sub"]["films"]
    assert films[0]["label"] == "Genre" and films[0]["genre"]  # genre bovenaan
    labels = [x[1] for x in films[0]["options"]]
    assert labels == sorted(labels, key=str.casefold)
    o = c.get("/api/filters/options", headers={"Accept-Language": "en"}).json()
    assert {x["key"]: x["label"] for x in o["categories"]}["films"] == "Movies"


# ---------- de lijst met een filter ----------

def test_filter_on_list(app):
    db, c = app.state.db, TestClient(app)
    spec = lambda **s: {"spec": json.dumps(s)}  # noqa: E731
    assert mids(c, **spec(category="films")) == ["f1@x", "f2@x", "f3@x", "f4@x"]
    # genre: Actie moet, Horror juist niet
    assert mids(c, **spec(category="films", sub={"d": {"in": [ACTIE]}})) == ["f1@x", "f2@x"]
    assert mids(c, **spec(category="films", sub={"d": {"in": [ACTIE], "out": [HORROR]}})) == ["f1@x"]
    assert mids(c, **spec(category="films", sub={"d": {"in": [ACTIE, DRAMA]}})) == ["f1@x", "f2@x", "f3@x"]
    assert mids(c, **spec(category="films", sub={"c": {"in": [2]}})) == ["f3@x"]  # NL-ondertitels (ingebakken)
    # afzenders (hoofdletters maken niet uit), spotter-ID's, grootte
    assert mids(c, **spec(posters=["ALFA"])) == ["f1@x", "f3@x"]
    sid_a = spotter_id(KEY_A)
    assert mids(c, **spec(spotters=[sid_a])) == ["f1@x", "f3@x"]
    assert mids(c, **spec(spotters=[sid_a, spotter_id(KEY_B)])) == ["f1@x", "f2@x", "f3@x"]
    assert mids(c, **spec(size_min=5, size_max=50)) == ["f1@x", "f2@x"]
    assert mids(c, **spec(size_max=2)) == ["s1@x", "f3@x"]
    # zoekwoorden van het filter en uit de zoekbalk: allebei
    assert mids(c, **spec(q="actie")) == ["f1@x", "f2@x"]
    assert mids(c, q="2160p", **spec(q="actie")) == ["f1@x"]
    assert mids(c, **spec(q="actie -horror")) == ["f1@x"]
    # periode e.d. komen uit de zijbalk (de interface zet die op de waarden van het filter)
    assert mids(c, days=7, **spec(category="films")) == ["f1@x", "f2@x"]
    assert mids(c, min_res=2160, **spec(category="films")) == ["f1@x", "f4@x"]
    # een filter met een fout: melding, geen lijst
    r = c.get("/api/spots", params=spec(category="films", sub={"d": {"in": [999]}}))
    assert r.status_code == 400 and r.json()["detail"] == "Ongeldig filter"
    r = c.get("/api/spots", params={"spec": "{x"}, headers={"Accept-Language": "en"})
    assert r.status_code == 400 and r.json()["detail"] == "Invalid filter"
    # zonder filter precies als vroeger
    assert mids(c) == ["s1@x", "f1@x", "f2@x", "f3@x", "f4@x"]
    assert db.query_spots() == db.query_spots(extra=([], []), sort="new")


def test_filter_crud_status_and_new_counts(app, tmp_path):
    db, c = app.state.db, TestClient(app)
    r = c.post("/api/filters", json={"name": "Actie", "icon": "🔥",
                                     "spec": {"category": "films", "sub": {"d": {"in": [ACTIE]}}, "days": 30}})
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    assert [(f["id"], f["name"], f["new"]) for f in r.json()["filters"]] == [(fid, "Actie", 0)]
    assert mids(c, filter=fid) == ["f1@x", "f2@x"]
    fid2 = c.post("/api/filters", json={"name": "Groot", "spec": {"size_min": 30}, "show_new": False}).json()["id"]
    assert [f["name"] for f in c.get("/api/status").json()["filters"]] == ["Actie", "Groot"]
    # nieuwe spots: alleen het aantal nieuwe (en alleen bij filters die dat tonen). Opnieuw gestart: wat er al
    # stond is gezien; wat daarna binnenkomt is nieuw.
    c2 = TestClient(create_app(db_path=db.path, data_dir=str(tmp_path), start_scheduler=False))
    assert {f["name"]: f["new"] for f in c2.get("/api/status").json()["filters"]} == {"Actie": 0, "Groot": 0}
    newest = db.conn().execute("SELECT MAX(artnum) FROM spots").fetchone()[0]
    db.add_spots([spot("f5@x", "Actie.Nieuw.2026.2160p", d=[ACTIE], days=0, artnum=newest + 10, gb=45),
                  spot("f6@x", "Drama.Nieuw.2026.2160p", d=[DRAMA], days=0, artnum=newest + 11, gb=50)], genre_of)
    assert {f["name"]: f["new"] for f in c2.get("/api/status").json()["filters"]} == {"Actie": 1, "Groot": 0}
    assert mids(c2, filter=fid, only_new=True) == ["f5@x"]
    pv = c.get("/api/filters/preview", params={"spec": json.dumps({"category": "films", "sub": {"d": {"in": [ACTIE]}}})})
    assert pv.status_code == 200 and pv.json()["spots"] == 3 and pv.json()["more"] is False
    assert c.get("/api/filters/preview", params={"spec": '{"days": 2}'}).status_code == 400
    # bewerken, volgorde, verwijderen
    r = c.put(f"/api/filters/{fid}", json={"name": "Actie (4K)", "icon": "🔥",
                                           "spec": {"category": "films", "sub": {"d": {"in": [ACTIE]}}, "min_res": 2160}})
    assert r.status_code == 200 and r.json()["filters"][0]["spec"]["min_res"] == 2160
    assert c.post(f"/api/filters/{fid2}/move", json={"step": -1}).json()["filters"][0]["id"] == fid2
    assert c.post(f"/api/filters/{fid2}/move", json={"step": -1}).json()["filters"][0]["id"] == fid2  # al bovenaan
    assert [f["id"] for f in c.post(f"/api/filters/{fid2}/move", json={"step": 1}).json()["filters"]] == [fid, fid2]
    assert c.put(f"/api/filters/{fid}", json={"name": "", "spec": {}}).status_code == 400
    assert c.put(f"/api/filters/{fid}", json={"name": "x", "spec": {"q": 1}}).status_code == 400
    assert c.delete(f"/api/filters/{fid}").json()["filters"][0]["id"] == fid2
    for r in (c.delete(f"/api/filters/{fid}"), c.put(f"/api/filters/{fid}", json={"name": "x"}),
              c.post(f"/api/filters/{fid}/move", json={"step": 1}), c.get("/api/spots", params={"filter": fid})):
        assert r.status_code == 404 and r.json()["detail"] == "Dit filter bestaat niet meer"
    # een filter dat in de database kapot is geraakt: leeg filter met een vlag, de naam blijft
    with db.conn() as con:
        con.execute("UPDATE filters SET spec = '{\"days\": 2}' WHERE id = ?", (fid2,))
    f = c.post("/api/filters", json={"name": "Nog een"}).json()["filters"][0]
    assert f["id"] == fid2 and f["broken"] is True and f["spec"] == mf.EMPTY_SPEC


def test_filters_need_csrf_and_are_limited(app, monkeypatch):
    c = TestClient(app)
    assert c.post("/api/filters", json={"name": "x"}, headers={"X-CSRF-Token": ""}).status_code == 403
    monkeypatch.setattr(mf, "MAX_FILTERS", 2)
    assert c.post("/api/filters", json={"name": "a"}).status_code == 200
    assert c.post("/api/filters", json={"name": "b"}).status_code == 200
    r = c.post("/api/filters", json={"name": "c"})
    assert r.status_code == 400 and "Hooguit 2 filters" in r.json()["detail"]


def test_export_and_import_filters(app, tmp_path):
    c = TestClient(app)
    c.post("/api/filters", json={"name": "Actie", "icon": "🔥", "spec": {"category": "films", "sub": {"d": {"in": [ACTIE]}}}})
    c.post("/api/filters", json={"name": "Spotter", "spec": {"spotters": [spotter_id(KEY_A)], "q": "film"}})
    r = c.get("/api/filters/export")
    assert r.status_code == 200 and "spotvervanger-filters.json" in r.headers["content-disposition"]
    doc = r.json()
    assert doc["format"] == "spotvervanger-filters" and doc["version"] == 2 and doc["folders"] == []  # 2: sinds 9.6
    assert [f["name"] for f in doc["filters"]] == ["Actie", "Spotter"] and "id" not in doc["filters"][0]
    other = create_app(db_path=str(tmp_path / "b.db"), data_dir=str(tmp_path / "b"), start_scheduler=False)
    o = TestClient(other)
    r = o.post("/api/filters/import", content=json.dumps(doc), headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["added"] == 2
    assert [(f["name"], f["icon"], f["spec"]) for f in r.json()["filters"]] == \
        [(f["name"], f["icon"], f["spec"]) for f in doc["filters"]]
    # een bestand dat niet klopt: niets toegevoegd
    bad = [b"geen json", json.dumps({"format": "iets"}).encode(), json.dumps({**doc, "version": 3}).encode(),
           json.dumps({**doc, "filters": [doc["filters"][0], {"name": "x", "spec": {"days": 2}}]}).encode(),
           b"{" + b" " * (1 << 20) + b"}"]
    for body in bad:
        r = o.post("/api/filters/import", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code in (400, 413), body[:40]  # 413: te groot (grens voor alle verzoeken)
    assert len(o.get("/api/status").json()["filters"]) == 2


# ---------- sorteren en verder laden ----------

def test_sort_orders(app):
    c = TestClient(app)
    assert mids(c, sort="old") == ["f4@x", "f3@x", "f2@x", "f1@x", "s1@x"]
    assert mids(c, sort="title") == ["f1@x", "f2@x", "f3@x", "s1@x", "f4@x"]  # Actie Film, Actie Horror, ...
    assert mids(c, sort="title_desc") == ["f4@x", "s1@x", "f3@x", "f2@x", "f1@x"]
    assert mids(c, sort="size") == ["f4@x", "f1@x", "f2@x", "f3@x", "s1@x"]
    assert mids(c, sort="size_asc") == ["s1@x", "f3@x", "f2@x", "f1@x", "f4@x"]
    assert mids(c, sort="poster") == ["f1@x", "f3@x", "s1@x", "f2@x", "f4@x"]  # alfa = Alfa: nieuwste eerst
    assert mids(c, sort="genre")[:2] == ["f1@x", "f2@x"]  # Actie...
    assert mids(c, sort="onzin") == mids(c)
    assert mids(c, sort="size", q="film") == ["f1@x", "f3@x"]
    # zelfde volgorde in Python (zoeken met omschrijvingen erbij voegt twee lijsten samen)
    rows = app.state.db.query_spots()
    for s in SORT_SQL:
        assert [r["messageid"] for r in sort_rows(rows, s)] == mids(c, sort=s), s


def test_paging_without_gaps_or_doubles(tmp_path):
    db = DB(str(tmp_path / "p.db"))
    db.add_spots([spot(f"m{i}@x", f"Titel.{i % 7}.Film.{i}", d=[i % 3], days=i % 5, artnum=i + 1, gb=i % 4)
                  for i in range(53)], genre_of)
    everything = [r["messageid"] for r in db.query_spots(limit=1000)]
    for sort in SORT_SQL:
        allrows = [r["messageid"] for r in db.query_spots(limit=1000, sort=sort)]
        got, before, offset = [], 0, 0
        while True:
            page = db.query_spots(limit=10, sort=sort, before=before, offset=offset)
            got += [r["messageid"] for r in page]
            if len(page) < 10:
                break
            before, offset = (page[-1]["id"], 0) if sort == "new" else (0, offset + 10)
        assert got == allrows and sorted(got) == sorted(everything), sort
    # met zoekwoorden (zoekindex) ook
    first = db.query_spots(q="film", limit=20)
    rest = db.query_spots(q="film", limit=100, before=first[-1]["id"])
    assert [r["messageid"] for r in first + rest] == [r["messageid"] for r in db.query_spots(q="film", limit=100)]


def test_paging_through_the_api(tmp_path):
    a = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    a.state.db.add_spots([spot(f"m{i}@x", f"Film.{i:02d}.2024.1080p", days=1 - i / 100, artnum=i + 1, gb=i)
                          for i in range(25)],
                         genre_of)
    c = TestClient(a)
    r = c.get("/api/spots", params={"limit": 10, "group": False}).json()
    assert r["total"] == 10 and r["next"]["before"]
    r2 = c.get("/api/spots", params={"limit": 10, "group": False, **r["next"]}).json()
    r3 = c.get("/api/spots", params={"limit": 10, "group": False, **r2["next"]}).json()
    assert r3["total"] == 5 and "next" not in r3
    got = [v["messageid"] for x in (r, r2, r3) for g in x["groups"] for v in g["variants"]]
    assert got == [f"m{i}@x" for i in range(24, -1, -1)]
    r = c.get("/api/spots", params={"limit": 10, "group": False, "sort": "size"}).json()
    assert r["next"] == {"offset": 10}
    r2 = c.get("/api/spots", params={"limit": 10, "group": False, "sort": "size", **r["next"]}).json()
    assert r2["next"] == {"offset": 20} and r2["groups"][0]["variants"][0]["messageid"] == "m14@x"
    # offset bij nieuwste eerst en before bij een andere volgorde tellen niet
    assert c.get("/api/spots", params={"limit": 10, "offset": 10}).json()["groups"][0]["variants"][0]["messageid"] == "m24@x"


# ---------- alle kenmerken van een geopende spot (sinds 10.1) ----------
def test_details_of_a_spot():
    """Wat de afzender aanvinkte, per soort spot, met alle genres (de lijst toont er hooguit twee)."""
    d = lambda hcat, sub: dict(spotnet.details_of(hcat, sub))
    film = {"a": [9, 15], "b": [11], "c": [1, 3, 10], "d": [0, 17, THRILLER], "z": [0]}
    assert spotnet.details_of(0, film) == [
        ("Formaat", ["x264", "UHD"]), ("Bron", ["WEB-DL"]),
        ("Taal", ["Nederlandse ondertitels (los)", "Engelse ondertitels (los)", "Engels gesproken"]),
        ("Genre", ["Actie", "Science Fiction", "Thriller"])]
    assert len(spotnet.genre_of(0, film).split(", ")) == 2
    assert list(d(0, {**film, "z": [1]})) == list(d(0, film))                                    # serie: dezelfde kenmerken
    # Boeken: Spotnet plaatst Nederlands als c2 en Engels als c4, wij noemen dezelfde keuze (zie FILTER_ALSO)
    assert d(0, {"a": [5], "c": [2], "d": [43, 48], "z": [2]}) == {"Formaat": ["ePub"], "Taal": ["Nederlandstalig"],
                                                                  "Genre": ["Krant", "Roman"]}
    assert d(0, {"a": [5], "c": [2, 11], "z": [2]})["Taal"] == ["Nederlandstalig"]                # niet dubbel
    assert d(1, {"a": [8], "b": [4], "c": [8], "d": [13], "z": [0]}) == {
        "Soort": ["Album"], "Formaat": ["FLAC"], "Bron": ["Overig"], "Bitrate": ["Lossless"], "Genre": ["Pop"]}
    assert d(2, {"a": [0], "b": [0], "c": [2]}) == {"Platform": ["Windows"], "Formaat": ["ISO"], "Genre": ["Strategie"]}
    assert d(3, {"a": [0], "b": [2, 9]}) == {"Platform": ["Windows"], "Genre": ["Grafisch", "Foto"]}
    # Oudere nummers hebben ook een naam; een onbekend nummer, een onbekende letter of niets aangevinkt: weglaten
    assert d(0, {"a": [7, 99], "b": [1, 5], "q": [1], "z": [0]}) == {"Formaat": ["HD-DVD"], "Bron": ["(S)VCD"]}
    assert d(0, {}) == {} and d(0, {"a": [99]}) == {} and isinstance(d(9, {"a": [0]}), dict)


def test_every_known_number_has_a_name_in_the_details():
    """Elke keuze uit een filter of bij het plaatsen komt met dezelfde naam terug in de geopende spot."""
    head = {"films": (0, 0), "series": (0, 1), "boeken": (0, 2), "erotiek": (0, 3), "muziek": (1, 0), "spellen": (2, 0),
            "applicaties": (3, 0)}
    for category, kind in spotnet.CATEGORY_KIND.items():
        hcat, z = head[category]
        for letter, label, options, _, _ in spotnet.POST_KINDS[kind][3]:
            for number, name in options.items():
                sub = {"z": [z], letter: [number]}
                assert name in dict(spotnet.details_of(hcat, sub)).get(label, []), (category, letter, number, name)


def test_details_come_with_the_opened_spot(app):
    c = TestClient(app)
    app.state.db.add_spots([spot("k1@x", "Kenmerken.2026", d=[ACTIE, DRAMA, HORROR], c=[10], artnum=99)], genre_of)
    get = lambda mid, lang: c.get(f"/api/spot/{mid}", headers={"Accept-Language": lang}).json()
    assert get("k1@x", "nl")["details"] == [["Formaat", ["x264"]], ["Taal", ["Engels gesproken"]],
                                            ["Genre", ["Actie", "Drama", "Horror"]]]
    assert get("k1@x", "en")["details"] == [["Format", ["x264"]], ["Language", ["English spoken"]],
                                            ["Genre", ["Action", "Drama", "Horror"]]]
