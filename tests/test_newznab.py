"""Newznab-API (9.6, spotapp/newznab.py): standaard uit, altijd met een eigen API-key, zoeken op tekst en voor series
op seizoen en aflevering, categorieën, verborgen spots niet, de NZB ophalen, en zoeken op ID alleen met die optie."""
import json
import os
import time
import xml.etree.ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp import newznab, spotnet
from spotapp.app import create_app
from spotapp.spotnet import genre_of

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
DAY = 86400
NS = {"newznab": newznab.NS}
PHONE = ("192.168.1.20", 50000)


def spot(mid, title, *, hcat=0, z=0, a=9, c=(), poster="Poster", days=1, artnum=0, gb=1.0):
    sub = {"a": [a]}
    if hcat == 0:
        sub["z"] = [z]
    if c:
        sub["c"] = list(c)
    return spotnet.SpotHeader(messageid=mid, title=title, hcat=hcat, subcats=sub, poster=poster,
                              stamp=int(time.time() - days * DAY), artnum=artnum, size=int(gb * (1 << 30)))


SPOTS = [
    spot("m1@x", "The Matrix 1999 2160p UHD", days=0.1, artnum=1, gb=50),
    spot("m2@x", "The Matrix 1999 720p", days=2, artnum=2),
    spot("m3@x", "Oude Film 1980 DVD", a=3, days=400, artnum=3),
    spot("t1@x", "Mooie Serie S02E05 1080p WEB-DL", z=1, days=0.2, artnum=4),
    spot("t2@x", "Mooie Serie S02 1080p complete", z=1, days=0.3, artnum=5),
    spot("t3@x", "Mooie Serie S03E01 2160p", z=1, days=0.4, artnum=6),
    spot("x1@x", "Iets Erotisch 1080p", z=3, days=0.5, artnum=7),
    spot("b1@x", "Geblokkeerd Matrix 1080p", poster="Spammer", days=0.6, artnum=8),
    spot("a1@x", "Album FLAC", hcat=1, a=8, days=0.7, artnum=9),
]


@pytest.fixture
def app(tmp_path):
    a = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    a.state.db.add_spots(SPOTS, genre_of)
    a.state.db.block_poster("Spammer")
    return a


def turn_on(app, ids=False):
    c = TestClient(app)
    r = c.post("/api/settings", json={"newznab_enabled": True, "newznab_ids": ids})
    assert r.status_code == 200 and r.json()["newznab_key"] == "••••••••"  # gemaskeerd, zoals een wachtwoord
    return c.get("/api/newznab").json()["key"]


def call(app, client=None, **params):
    c = client or TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    r = c.get("/newznab/api", params=params)
    assert r.status_code == 200, r.text
    return ET.fromstring(r.content)


def titles(root):
    return [i.findtext("title") for i in root.iter("item")]


def test_off_by_default_and_always_needs_its_own_key(app):
    assert call(app, t="caps").attrib["code"] == "910"  # staat uit
    info = TestClient(app).get("/api/newznab").json()
    assert info == {"enabled": False, "key": "", "ids": False, "path": "/newznab", "api_path": "/api"}
    key = turn_on(app)
    assert len(key) == 32 and TestClient(app).get("/api/settings").json()["newznab_enabled"] is True
    assert call(app, t="caps").attrib["code"] == "100"  # zonder key
    assert call(app, t="search", q="matrix", apikey="fout").attrib["code"] == "100"
    assert call(app, t="caps", apikey=key).tag == "caps"
    # De key kun je niet via de instellingen zetten, wel een nieuwe laten maken (de oude werkt dan niet meer)
    TestClient(app).post("/api/settings", json={"newznab_key": "zelfgekozen"})
    assert TestClient(app).get("/api/newznab").json()["key"] == key
    new = TestClient(app).post("/api/newznab/key").json()["key"]
    assert new != key and call(app, t="caps", apikey=key).attrib["code"] == "100"
    assert call(app, t="caps", apikey=new).tag == "caps"
    # Niet mee in een database-export: hoort bij het apparaat
    from spotapp.transfer import DEVICE_SETTINGS
    assert {"newznab_enabled", "newznab_key", "newznab_ids"} <= DEVICE_SETTINGS


def test_works_from_the_network_without_login_and_with_any_host_name(app, tmp_path):
    """Sonarr heeft geen browser of sessie. Ook als de webinterface een wachtwoord vraagt, werkt de API met de key,
    en ook via een naam die de webinterface niet kent (zoals de containernaam in Docker)."""
    key = turn_on(app)
    pc = TestClient(app, base_url="http://127.0.0.1:8765")
    assert pc.post("/api/auth/settings", json={"password": "lange zin met woorden"}).status_code == 200
    phone = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    assert phone.get("/api/status").status_code == 401  # de webinterface vraagt wel om inloggen
    docker = TestClient(app, base_url="http://spotvervanger:8765", client=("172.18.0.5", 40000))
    assert docker.get("/api/status").status_code == 403  # onbekende naam: de webinterface weigert
    root = call(app, docker, t="search", q="matrix", apikey=key)
    assert titles(root) == ["The Matrix 1999 2160p UHD", "The Matrix 1999 720p"]
    link = next(root.iter("item")).findtext("link")
    assert link.startswith("http://spotvervanger:8765/newznab/api?t=get&id=m1%40x&apikey=" + key)
    assert docker.post("/newznab/api", params={"t": "caps", "apikey": key}, headers={"X-CSRF-Token": ""}).status_code == 405


def test_search_categories_and_hidden_spots(app):
    key = turn_on(app)
    # Zonder zoekwoorden (RSS): de nieuwste spots. Geblokkeerde afzender niet; erotiek niet onder "alles"
    root = call(app, t="search", apikey=key)
    got = titles(root)
    assert "Geblokkeerd Matrix 1080p" not in got and "Iets Erotisch 1080p" not in got and len(got) == 7
    first = next(root.iter("item"))
    cats = [a.attrib["value"] for a in first.findall("newznab:attr", NS) if a.attrib["name"] == "category"]
    assert first.findtext("guid") == "m1@x" and cats == ["2045", "2000"]  # UHD-film
    assert first.find("enclosure").attrib["type"] == "application/x-nzb"
    assert first.find("enclosure").attrib["length"] == str(50 << 30)
    assert root.find("channel/newznab:response", NS).attrib == {"offset": "0", "total": "7"}
    # Categorieën: HD-series, alleen UHD-films, muziek; erotiek alleen als erom gevraagd wordt
    assert titles(call(app, t="search", cat="5040", apikey=key)) == ["Mooie Serie S02E05 1080p WEB-DL",
                                                                      "Mooie Serie S02 1080p complete"]
    assert titles(call(app, t="movie", cat="2045", apikey=key)) == ["The Matrix 1999 2160p UHD"]
    assert titles(call(app, t="music", apikey=key)) == ["Album FLAC"]
    flac = next(call(app, t="music", apikey=key).iter("item"))
    assert [a.attrib["value"] for a in flac.findall("newznab:attr", NS)][:2] == ["3040", "3000"]
    assert titles(call(app, t="search", cat="6000", apikey=key)) == ["Iets Erotisch 1080p"]
    TestClient(app).post("/api/settings", json={"hide_erotiek_all": True})
    assert titles(call(app, t="search", cat="6000", apikey=key)) == []
    assert "XXX" not in ET.tostring(call(app, t="caps", apikey=key)).decode()
    # maxage, limit en offset
    assert "Oude Film 1980 DVD" not in titles(call(app, t="movie", maxage=30, apikey=key))
    assert titles(call(app, t="movie", limit=1, offset=1, apikey=key)) == ["The Matrix 1999 720p"]
    r = call(app, t="movie", limit=1, apikey=key)
    assert r.find("channel/newznab:response", NS).attrib["total"] == "2"  # er is meer
    assert call(app, t="bestaatniet", apikey=key).attrib["code"] == "202"


def test_tv_search_by_season_and_episode(app):
    key = turn_on(app)
    got = titles(call(app, t="tvsearch", q="Mooie Serie", season="2", ep="5", apikey=key))
    assert got == ["Mooie Serie S02E05 1080p WEB-DL"]
    got = titles(call(app, t="tvsearch", q="Mooie Serie", season="2", apikey=key))
    assert got == ["Mooie Serie S02E05 1080p WEB-DL", "Mooie Serie S02 1080p complete"]
    assert titles(call(app, t="tvsearch", q="mooie serie", season="3", ep="1", apikey=key)) == ["Mooie Serie S03E01 2160p"]
    assert titles(call(app, t="tvsearch", q="Mooie Serie", season="2024", ep="05/01", apikey=key)) == []  # dagelijks
    item = next(call(app, t="tvsearch", q="Mooie Serie", season="2", ep="5", apikey=key).iter("item"))
    attrs = {a.attrib["name"]: a.attrib["value"] for a in item.findall("newznab:attr", NS)}
    assert attrs["season"] == "S02" and attrs["episode"] == "E05"
    # Alleen een ID, en opzoeken staat uit: niets (geen vraag naar buiten)
    assert titles(call(app, t="tvsearch", tvdbid="12345", apikey=key)) == []
    assert 'supportedParams="q,season,ep"' in ET.tostring(call(app, t="caps", apikey=key)).decode()


def test_get_nzb_and_details(app, monkeypatch):
    key = turn_on(app)
    asked = []
    monkeypatch.setattr(app.state.svc, "get_nzb", lambda mid: asked.append(mid) or b"<nzb/>")
    c = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    r = c.get("/newznab/api", params={"t": "get", "id": "m1@x", "apikey": key})
    assert r.status_code == 200 and r.content == b"<nzb/>" and asked == ["m1@x"]
    assert r.headers["content-type"] == "application/x-nzb" and "The Matrix 1999 2160p UHD.nzb" in r.headers["content-disposition"]
    assert call(app, t="get", id="b1@x", apikey=key).attrib["code"] == "300"  # geblokkeerd: bestaat niet
    assert call(app, t="get", id="onbekend", apikey=key).attrib["code"] == "300"
    assert call(app, t="get", id="m1@x", apikey="fout").attrib["code"] == "100" and asked == ["m1@x"]
    assert titles(call(app, t="details", id="t1@x", apikey=key)) == ["Mooie Serie S02E05 1080p WEB-DL"]


def test_search_by_id_only_with_the_option(app):
    key = turn_on(app, ids=True)
    caps = ET.tostring(call(app, t="caps", apikey=key)).decode()
    assert "tvdbid" in caps and 'supportedParams="q,imdbid"' in caps
    asked = []

    def internet(request: httpx.Request):
        asked.append(str(request.url))
        assert request.headers["user-agent"].startswith("Spotvervanger/")
        if "tvmaze" in request.url.host:
            return httpx.Response(200, json={"name": "Mooie Serie", "premiered": "2020-01-01"})
        return httpx.Response(200, json={"d": [{"id": "tt0133093", "l": "The Matrix", "y": 1999}]})
    app.state.newznab_lookup.client = httpx.Client(transport=httpx.MockTransport(internet))
    assert titles(call(app, t="tvsearch", tvdbid="81189", season="2", ep="5", apikey=key)) == \
        ["Mooie Serie S02E05 1080p WEB-DL"]
    assert asked == ["https://api.tvmaze.com/lookup/shows?thetvdb=81189"]
    call(app, t="tvsearch", tvdbid="81189", season="2", apikey=key)
    assert len(asked) == 1  # onthouden: niet nog een keer naar buiten
    assert titles(call(app, t="movie", imdbid="0133093", apikey=key)) == ["The Matrix 1999 2160p UHD",
                                                                          "The Matrix 1999 720p"]
    assert asked[-1] == "https://v2.sg.media-imdb.com/suggestion/t/tt0133093.json"
    # Met zoekwoorden wordt er niets opgezocht
    call(app, t="movie", q="matrix", imdbid="0133094", apikey=key)
    assert len(asked) == 2
    # Lukt opzoeken niet: geen resultaten, geen fout
    app.state.newznab_lookup.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert titles(call(app, t="movie", imdbid="1234567", apikey=key)) == []


def test_categories_of_spots():
    assert newznab.categories_of({"category": "series", "resolution": 720}) == [5040, 5000]
    assert newznab.categories_of({"category": "films", "resolution": 0}) == [2000]
    assert newznab.categories_of({"category": "muziek", "subcats": json.dumps({"z": [3]})}) == [3030, 3000]
    assert newznab.categories_of({"category": "spellen", "subcats": {"a": [0]}}) == [4050, 4000]
    assert newznab.categories_of({"category": "spellen", "subcats": {"a": [12]}}) == [1000]
    assert newznab.categories_of({"category": "applicaties", "subcats": {"a": [7]}}) == [4070, 4000]
    assert newznab.categories_of({"category": "boeken"}) == [7020, 7000]
    assert newznab.parse_cats("5030,5040, x,5040,99999") == [5030, 5040]
    assert newznab.clean_query("Marvel's Agents of S.H.I.E.L.D. (2013)") == "Marvels Agents of S H I E L D 2013"
