"""Wat de app uit de categorie-codes van een spot afleidt (9.6.4): boeken op taal, het vinkje voor Nederlands, het
genre van spellen en applicaties, keuzes die er voor een filter bij zijn, oude nummers die meetellen, en het eenmalig
doorrekenen van de spots die er al waren (DB.rederive)."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from spotapp import filterimport
from spotapp import filters as mf
from spotapp import spotnet
from spotapp.app import create_app, post_kinds
from spotapp.db import DB, DERIVED_KEY, DERIVED_VERSION
from spotapp.spotnet import dutch_of, genre_of

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")  # de TestClient heet 'testserver'
DAY = 86400
_n = [0]


def spot(mid, title, hcat=0, days=1.0, **sub):
    """Een spot met precies deze codes, bijvoorbeeld spot("b1@x", "Boek", z=2, a=5, c=2)."""
    _n[0] += 1
    subcats = {k: list(v) if isinstance(v, (list, tuple)) else [v] for k, v in sub.items()}
    return spotnet.SpotHeader(messageid=mid, title=title, hcat=hcat, subcats=subcats, poster="Poster",
                              stamp=int(time.time() - days * DAY), artnum=_n[0], size=1 << 30)


@pytest.fixture
def app(tmp_path):
    return create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)


def rows(client, **params):
    r = client.get("/api/spots", params={"group": False, "limit": 500, **params})
    assert r.status_code == 200, r.text
    return {v["messageid"]: v for g in r.json()["groups"] for v in g["variants"]}


def found(client, category, sub, **params):
    return sorted(rows(client, spec=json.dumps({"category": category, "sub": sub}), **params))


# ---------- boeken op taal ----------

def test_books_by_language_count_the_numbers_spotnet_posts(app):
    """Spotnet plaatst een Nederlands boek als c2 en een Engels als c4; 'Nederlandstalig' en 'Engelstalig' vinden die
    nu ook (zoals Spotweb), niet alleen c11 en c10."""
    c = TestClient(app)
    app.state.db.add_spots([
        spot("nl2@x", "Boek NL zoals Spotnet", z=2, a=5, c=2), spot("nl11@x", "Boek NL zoals Spotweb", z=2, a=5, c=11),
        spot("nl1@x", "Boek NL c1", z=2, a=11, c=1), spot("nl6@x", "Boek NL c6", z=2, a=11, c=6),
        spot("en4@x", "Boek EN zoals Spotnet", z=2, a=5, c=4), spot("en10@x", "Boek EN zoals Spotweb", z=2, a=5, c=10),
        spot("en37@x", "Boek EN c3 en c7", z=2, a=5, c=[3, 7]), spot("de@x", "Boek DE", z=2, a=5, c=12),
        spot("geen@x", "Boek zonder taal", z=2, a=5), spot("oud@x", "Boek zonder type", a=11, c=2),
        spot("film@x", "Film.2024.1080p", z=0, a=9, c=2),  # ondertitels bij een film: geen boek
    ], genre_of)
    dutch = ["nl11@x", "nl1@x", "nl2@x", "nl6@x", "oud@x"]
    assert found(c, "boeken", {"c": {"in": [11]}}) == sorted(dutch)
    assert found(c, "boeken", {"c": {"in": [10]}}) == ["en10@x", "en37@x", "en4@x"]
    assert found(c, "boeken", {"c": {"in": [12]}}) == ["de@x"]
    assert found(c, "boeken", {"c": {"in": [11, 12]}}) == sorted([*dutch, "de@x"])
    assert found(c, "boeken", {"c": {"out": [11]}}) == ["de@x", "en10@x", "en37@x", "en4@x", "geen@x"]
    assert found(c, "boeken", {"c": {"in": [10], "out": [11]}}) == ["en10@x", "en37@x", "en4@x"]
    # bij films betekenen dezelfde nummers ondertitels: daar telt niets extra mee
    assert found(c, "films", {"c": {"in": [11]}}) == [] and found(c, "films", {"c": {"in": [2]}}) == ["film@x"]
    # het vinkje 'Nederlands' met de categorie Boeken: dezelfde boeken
    assert sorted(rows(c, category="boeken", nlsub=True)) == sorted(dutch)
    got = rows(c, category="boeken")
    assert got["nl2@x"].get("dutch") and not got["nl2@x"].get("nlsub") and not got["en4@x"].get("dutch")


def test_own_book_gets_the_number_spotnet_looks_for():
    """Een Nederlands of Engels boek dat je zelf plaatst krijgt het nummer van Spotnet (c2, c4), zodat het ook daar
    onder Nederlands en Engels staat. De keuzes in het venster blijven dezelfde."""
    assert spotnet.subcat_code("boek", {"a": 5, "c": 11, "d": 48}) == (0, "a05c02d48z02")
    assert spotnet.subcat_code("boek", {"a": 11, "c": "10"}) == (0, "a11c04z02")
    assert spotnet.subcat_code("boek", {"a": 5, "c": 12}) == (0, "a05c12z02")   # Duits en verder: ongewijzigd
    assert spotnet.subcat_code("film", {"a": 9, "c": 11}) == (0, "a09c11z00")   # alleen bij boeken
    with pytest.raises(ValueError):
        spotnet.subcat_code("boek", {"a": 5, "c": 2})  # c2 kies je niet zelf
    hcat, code = spotnet.subcat_code("boek", {"a": 5, "c": 11})
    sub = spotnet.parse_subcats(code)
    assert spotnet.categorize(hcat, sub) == "boeken" and dutch_of(hcat, sub) == (False, True)
    where, args = mf.spec_where(mf.clean_spec({"category": "boeken", "sub": {"c": {"in": [11]}}}))
    assert args == ["$.c", 11, 1, 2, 6] and "?" in where[0]


# ---------- het vinkje voor Nederlands ----------

def test_dutch_follows_the_category_as_well_as_the_title(app):
    """'Alleen NL-ondertitels / Nederlands' keek alleen naar de titel. Nu telt ook de categorie: Nederlandse
    ondertitels (c1, c2, c6) en Nederlands gesproken (c11). Dat geldt ook voor het label in de lijst."""
    c, db = TestClient(app), app.state.db
    db.add_spots([
        spot("los@x", "Film.Een.2024.1080p.WEB", z=0, a=9, c=1), spot("vast@x", "Serie.S01E01.1080p", z=1, a=9, c=2),
        spot("aan@x", "Film.Twee.2024.1080p.WEB", z=0, a=9, c=6), spot("spraak@x", "Film.Drie.2024.1080p", z=0, a=9, c=11),
        spot("titel@x", "Film.Vier.2024.1080p.NLsubs", z=0, a=9), spot("engels@x", "Film.Vijf.2024.1080p", z=0, a=9, c=3),
        spot("geen@x", "Film.Zes.2024.1080p", z=0, a=9, c=0), spot("ero@x", "Iets.1080p", z=3, a=9, c=2, d=75),
        spot("muziek@x", "Album 2024", hcat=1, a=0, c=2, z=0),    # bij muziek is c de bitrate
        spot("spel@x", "Spel 2024", hcat=2, a=0, c=[1, 2, 11]),    # bij spellen het genre
    ], genre_of)
    assert sorted(rows(c, nlsub=True)) == ["aan@x", "los@x", "spraak@x", "titel@x", "vast@x"]
    assert sorted(rows(c, nlsub=True, category="erotiek")) == ["ero@x"]  # erotiek staat niet in de lijst met alles
    assert sorted(rows(c, nlsub=True, category="muziek")) == [] and sorted(rows(c, nlsub=True, category="spellen")) == []
    got = rows(c)
    assert [m for m in sorted(got) if got[m].get("nlsub")] == ["aan@x", "los@x", "titel@x", "vast@x"]
    assert [m for m in sorted(got) if got[m].get("dutch")] == ["spraak@x"]
    assert "NLsub" in got["los@x"]["quality"] and "NLsub" not in got["engels@x"].get("quality", "")
    assert dutch_of(0, {"c": [2], "z": [0]}) == (True, False) and dutch_of(0, {"c": [11]}) == (False, True)
    assert dutch_of(1, {"c": [2]}) == (False, False) and dutch_of(0, {}) == (False, False)
    assert dutch_of(0, {"c": [1, 11], "z": [1]}) == (True, True)


# ---------- genre van spellen en applicaties ----------

def test_genre_of_games_and_applications(app):
    """De kolom Genre was leeg bij spellen en applicaties: daar staat het genre in c en in b, niet in d."""
    assert genre_of(2, {"a": [0], "c": [2, 7]}) == "Strategie, Shooter"
    assert genre_of(3, {"a": [0], "b": [27]}) == "Kantoor" and genre_of(3, {"b": [9, 2, 0]}) == "Foto, Grafisch"
    assert genre_of(2, {"a": [0], "b": [2]}) == "" and genre_of(3, {"a": [0], "c": [2]}) == ""
    assert genre_of(2, {"c": [99]}) == "" and genre_of(3, {"b": [99]}) == "" and genre_of(7, {"d": [1]}) == ""
    assert genre_of(0, {"d": [29, 75]}) == "Anime, Hetero" and genre_of(1, {"d": [13]}) == "Pop"  # ongewijzigd
    c, db = TestClient(app), app.state.db
    db.add_spots([spot("race@x", "Racespel", hcat=2, a=0, c=5), spot("actie@x", "Actiespel", hcat=2, a=0, c=0),
                  spot("kaal@x", "Spel zonder genre", hcat=2, a=0), spot("foto@x", "Fotoprogramma", hcat=3, a=0, b=9),
                  spot("kantoor@x", "Tekstverwerker", hcat=3, a=0, b=27)], genre_of)
    got = rows(c)
    assert {m: got[m].get("genre", "") for m in got} == {"race@x": "Race", "actie@x": "Actie", "kaal@x": "", "foto@x": "Foto",
                                                 "kantoor@x": "Kantoor"}
    # sorteren op genre gebruikt de bewaarde kolom: op alfabet, zonder genre achteraan
    assert list(rows(c, category="spellen", sort="genre")) == ["actie@x", "race@x", "kaal@x"]
    assert list(rows(c, category="applicaties", sort="genre_desc")) == ["kantoor@x", "foto@x"]
    en = c.get("/api/filters/options", headers={"Accept-Language": "en"}).json()
    assert dict(map(tuple, en["sub"]["applicaties"][0]["options"]))[9] == "Photo"


# ---------- keuzes die er voor een filter bij zijn ----------

def test_filter_offers_what_is_still_posted(app):
    """Nummers die bij een nieuwe spot niet (meer) te kiezen zijn maar wel voorkomen, kun je in een filter kiezen:
    formaat 'HD overig', Foto bij applicaties, Waargebeurd bij boeken, Jeugd en Cartoons bij films en series."""
    c, db = TestClient(app), app.state.db
    o = c.get("/api/filters/options").json()["sub"]
    opts = lambda cat, letter: dict(map(tuple, next(r for r in o[cat] if r["letter"] == letter)["options"]))  # noqa: E731
    for cat in ("films", "series", "erotiek"):
        assert opts(cat, "a")[4] == "HD overig" and list(opts(cat, "a"))[-1] == 4  # achteraan, na de gewone keuzes
    for cat in ("films", "series"):
        assert opts(cat, "d")[33] == "Jeugd" and opts(cat, "d")[32] == "Cartoons"
        names = [n for _, n in next(r for r in o[cat] if r["letter"] == "d")["options"]]
        assert names == sorted(names, key=str.casefold)
    assert opts("boeken", "d")[54] == "Waargebeurd" and opts("applicaties", "b")[9] == "Foto"
    assert 33 not in opts("erotiek", "d") and 4 not in opts("boeken", "a")
    en = c.get("/api/filters/options", headers={"Accept-Language": "en"}).json()["sub"]["films"]
    assert dict(map(tuple, next(r for r in en if r["letter"] == "a")["options"]))[4] == "HD other"
    # bij het plaatsen zijn ze er niet bij
    kinds = {k["kind"]: {f["letter"]: [x["value"] for x in f["options"]] for f in k["fields"]} for k in post_kinds()}
    assert 4 not in kinds["film"]["a"] and 33 not in kinds["film"]["d"] and 9 not in kinds["applicatie"]["b"]
    assert 54 not in kinds["boek"]["d"]
    for kind, chosen in (("film", {"a": 4}), ("serie", {"a": 9, "d": 33}), ("applicatie", {"a": 0, "b": 9}),
                         ("boek", {"a": 5, "d": 54})):
        with pytest.raises(ValueError):
            spotnet.subcat_code(kind, chosen)
    db.add_spots([spot("hd@x", "Film.Zonder.Techniek", z=0, a=4), spot("x264@x", "Film.2024.1080p.x264", z=0, a=9),
                  spot("jeugd@x", "Jeugdserie.S01E01", z=1, a=9, d=33), spot("tekenfilm@x", "Tekenfilm.2020", z=0, a=9, d=32),
                  spot("waar@x", "Waargebeurd boek", z=2, a=5, d=54), spot("foto@x", "Fotoprogramma", hcat=3, a=0, b=9),
                  spot("audio@x", "Audioprogramma", hcat=3, a=0, b=0)], genre_of)
    assert found(c, "films", {"a": {"in": [4]}}) == ["hd@x"]
    assert found(c, "films", {"a": {"out": [4]}}) == ["tekenfilm@x", "x264@x"]
    assert found(c, "films", {"d": {"in": [32]}}) == ["tekenfilm@x"] and found(c, "series", {"d": {"in": [33]}}) == ["jeugd@x"]
    assert found(c, "boeken", {"d": {"in": [54]}}) == ["waar@x"] and found(c, "applicaties", {"b": {"in": [9]}}) == ["foto@x"]
    with pytest.raises(mf.FilterError):
        mf.clean_spec({"category": "boeken", "sub": {"a": {"in": [4]}}})  # hoort niet bij boeken


# ---------- oude nummers en muziek zonder soort ----------

def test_old_erotica_genres_and_music_without_a_kind(app):
    c, db = TestClient(app), app.state.db
    db.add_spots([
        spot("oud-hetero@x", "Oud een", a=9, d=23), spot("oud-homo@x", "Oud twee", a=9, d=24),
        spot("oud-lesbisch@x", "Oud drie", a=9, d=25), spot("oud-bi@x", "Oud vier", a=9, d=26),
        spot("hetero@x", "Nieuw een", z=3, a=9, d=75), spot("solo@x", "Nieuw twee", z=3, a=9, d=79),
        spot("album@x", "Album met soort", hcat=1, a=0, z=0), spot("zonder@x", "Album zonder soort", hcat=1, a=0, d=13),
        spot("live@x", "Liveset", hcat=1, a=0, z=1), spot("boek@x", "Luisterboek", hcat=1, a=0, z=3),
    ], genre_of)
    # erotiek: de vier genres van vroeger tellen mee bij Hetero, Homo, Lesbisch en Bi
    assert found(c, "erotiek", {"d": {"in": [75]}}) == ["hetero@x", "oud-hetero@x"]
    assert found(c, "erotiek", {"d": {"in": [74]}}) == ["oud-homo@x"]
    assert found(c, "erotiek", {"d": {"in": [73, 72]}}) == ["oud-bi@x", "oud-lesbisch@x"]
    assert found(c, "erotiek", {"d": {"out": [75]}}) == ["oud-bi@x", "oud-homo@x", "oud-lesbisch@x", "solo@x"]
    assert found(c, "erotiek", {"d": {"in": [79]}}) == ["solo@x"]
    # muziek zonder soort is een album
    assert found(c, "muziek", {"z": {"in": [0]}}) == ["album@x", "zonder@x"]
    assert found(c, "muziek", {"z": {"in": [1]}}) == ["live@x"]
    assert found(c, "muziek", {"z": {"in": [0, 3]}}) == ["album@x", "boek@x", "zonder@x"]
    assert found(c, "muziek", {"z": {"out": [0]}}) == ["boek@x", "live@x"]
    assert found(c, "muziek", {"z": {"out": [1]}}) == ["album@x", "boek@x", "zonder@x"]
    assert found(c, "muziek", {"z": {"in": [0]}, "d": {"in": [13]}}) == ["zonder@x"]
    # alles gaat als parameter mee, ook wat erbij geteld wordt
    where, args = mf.spec_where(mf.clean_spec({"category": "muziek", "sub": {"z": {"in": [0], "out": [2]}}}))
    assert args == ["$.z", 0, "$.z", "$.z", 2] and "$" not in " ".join(where)
    assert mf.spec_where(mf.clean_spec({"category": "erotiek", "sub": {"d": {"out": [72]}}}))[1] == ["$.d", 72, 26]


def test_filters_from_spotnet_and_spotweb_keep_the_language():
    """Een filter uit Spotnet op Nederlandse boeken (5c2) of op de oude genres wordt de keuze van nu, zonder melding;
    wat er nu bij te kiezen is (Jeugd bij films) komt ook over."""
    xml = ('<?xml version="1.0" encoding="utf-8"?><Spotnet>'
           '<Filter Name="NL boeken"><![CDATA[cats MATCH \'5c2\']]></Filter>'
           '<Filter Name="EN boeken"><![CDATA[cats MATCH \'5c4 OR 5c10\']]></Filter>'
           '<Filter Name="Jeugdfilms"><![CDATA[cats MATCH \'1d33\']]></Filter>'
           '<Filter Name="Oud"><![CDATA[cats MATCH \'9d23\']]></Filter>'
           '<Filter Name="Onbekend"><![CDATA[cats MATCH \'5c9\']]></Filter></Spotnet>').encode()
    kind, items = filterimport.parse(xml)
    by = {i["name"]: i for i in items}
    assert kind == "spotnet"
    assert by["NL boeken"]["spec"]["sub"] == {"c": {"in": [11], "out": []}} and not by["NL boeken"]["notes"]
    assert by["EN boeken"]["spec"]["sub"] == {"c": {"in": [10], "out": []}} and not by["EN boeken"]["notes"]
    assert by["Jeugdfilms"]["spec"]["sub"] == {"d": {"in": [33], "out": []}} and not by["Jeugdfilms"]["notes"]
    assert by["Oud"]["spec"]["sub"] == {"d": {"in": [75], "out": []}} and by["Oud"]["spec"]["category"] == "erotiek"
    assert by["Onbekend"]["spec"]["sub"] == {} and "c9" in json.dumps(by["Onbekend"]["notes"])
    assert mf.choice_for("boeken", "c", 6) == 11 and mf.choice_for("films", "c", 6) == 6
    assert mf.choice_for("", "c", 2) == 2 and mf.choice_for("erotiek", "d", 26) == 72


# ---------- spots die er al waren ----------

def old_values(db):
    """Zet de bewaarde waarden terug naar wat 9.6.3 bewaarde: Nederlands alleen uit de titel, geen genre bij spellen
    en applicaties."""
    with db.conn() as c:
        c.execute("UPDATE spots SET nlsub = (title LIKE '%NLsub%'), genre = CASE WHEN hcat IN (2, 3) THEN '' ELSE genre END")
        c.execute("DELETE FROM runtime WHERE key = ?", (DERIVED_KEY,))


def test_spots_that_were_already_there_are_worked_out_once(tmp_path):
    db = DB(tmp_path / "spots.db")
    old = time.time() / DAY - 3000  # ook spots van jaren terug, en een met een datum van 1970
    db.add_spots([
        spot("los@x", "Film.2024.1080p", z=0, a=9, c=1), spot("titel@x", "Film.2023.NLsubs", z=0, a=9),
        spot("geen@x", "Film.2022.1080p", z=0, a=9, c=3), spot("boek@x", "Boek", z=2, a=5, c=2, days=400),
        spot("heeloud@x", "Film.2009.DVDRip", a=0, c=2, days=old), spot("nul@x", "Film.zonder.datum", z=0, a=9, c=6),
        spot("spel@x", "Racespel", hcat=2, a=0, c=5, days=900), spot("kaal@x", "Spel", hcat=2, a=0, days=30),
        spot("app@x", "Tekstverwerker", hcat=3, a=0, b=27, days=2000), spot("muziek@x", "Album", hcat=1, a=0, c=2, d=13),
    ], genre_of)
    with db.conn() as c:
        c.execute("UPDATE spots SET id = 5 WHERE messageid = 'nul@x'")
        c.execute("UPDATE spots SET subcats = 'geen json' WHERE messageid = 'geen@x'")  # mag niets stukmaken
    read = lambda: {r["messageid"]: (r["nlsub"], r["genre"]) for r in  # noqa: E731
                    db.conn().execute("SELECT messageid, nlsub, genre FROM spots")}
    new = read()
    assert new["los@x"] == (1, "") and new["spel@x"] == (0, "Race") and new["app@x"] == (0, "Kantoor")
    old_values(db)
    before = read()
    assert before["los@x"] == (0, "") and before["spel@x"] == (0, "") and before["titel@x"] == (1, "")
    assert db.rederive() == 6  # los, boek, heeloud, nul; spel en app
    after = read()
    assert after == {**new, "geen@x": (0, "")}
    assert after["muziek@x"] == (0, "Pop") and after["kaal@x"] == (0, "") and after["nul@x"][0] == 1
    assert db.runtime_get(DERIVED_KEY) == DERIVED_VERSION
    # daarna nooit meer: ook niet als er iets anders staat (dat is dan van na het doorrekenen)
    with db.conn() as c:
        c.execute("UPDATE spots SET nlsub = 0 WHERE messageid = 'los@x'")
    assert db.rederive() == 0 and read()["los@x"] == (0, "")
    # een database die opnieuw geopend wordt onthoudt het; zonder het kenmerk (na importeren) gebeurt het opnieuw
    again = DB(tmp_path / "spots.db")
    assert again.rederive() == 0
    with again.conn() as c:
        c.execute("DELETE FROM runtime WHERE key = ?", (DERIVED_KEY,))
    assert again.rederive() == 1 and read()["los@x"] == (1, "")


def test_working_out_runs_in_the_background_at_start(tmp_path):
    """Bij het starten gebeurt het op de achtergrond: de app is meteen bruikbaar, en even later klopt de lijst."""
    db = DB(tmp_path / "spots.db")
    db.add_spots([spot("los@x", "Film.2024.1080p", z=0, a=9, c=1), spot("spel@x", "Racespel", hcat=2, a=0, c=5)], genre_of)
    old_values(db)
    app = create_app(db_path=db.path, data_dir=str(tmp_path), start_scheduler=True, demo=True)
    app.state.svc.start_scheduler = lambda: None  # geen echte ophaalronde in de test
    with TestClient(app) as c:
        for _ in range(100):
            if app.state.db.runtime_get(DERIVED_KEY) == DERIVED_VERSION:
                break
            time.sleep(0.05)
        assert "los@x" in rows(c, nlsub=True)
        assert list(rows(c, category="spellen", sort="genre"))[0] == "spel@x"
        assert db.conn().execute("SELECT genre FROM spots WHERE messageid = 'spel@x'").fetchone()[0] == "Race"
