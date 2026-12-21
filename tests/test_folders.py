"""Mijn filters in mappen en filters overnemen uit Spotweb en Spotnet (9.6): spotapp/filters.py, db.py,
spotapp/filterimport.py en de API."""
import base64
import json
import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from spotapp import filterimport as fi
from spotapp import filters as mf
from spotapp.app import create_app
from spotapp.db import DB

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")

SPOTWEB = b"""<?xml version="1.0" encoding="utf-8"?>
<spotwebfilter><version>1.0</version><generator>SpotWeb v0.68.4</generator><filters>
 <filter><id>1</id><title>Beeld</title><icon>film</icon><parent>0</parent><order>0</order><enablenotify>0</enablenotify>
  <tree><item type="include">cat0_z0</item></tree></filter>
 <filter><id>2</id><title>HD</title><icon>hd</icon><parent>1</parent><order>1</order><enablenotify>1</enablenotify>
  <tree><item type="include">cat0_z0_a4</item><item type="include">cat0_z0_a6</item><item type="include">cat0_z0_a7</item><item type="include">cat0_z0_a9</item></tree></filter>
 <filter><id>3</id><title>NL Series 4K</title><icon>tv</icon><parent>1</parent><order>2</order><enablenotify>0</enablenotify>
  <tree><item type="include">cat0_z1_a15</item><item type="strongnot">cat0_z1_b0</item></tree>
  <values>
   <item><fieldname>title</fieldname><operator>=</operator><booloper>AND</booloper><value>2160p</value></item>
   <item><fieldname>filesize</fieldname><operator>&gt;</operator><booloper>AND</booloper><value>4G</value></item>
   <item><fieldname>date</fieldname><operator>&gt;</operator><booloper>AND</booloper><value>-2 weeks</value></item>
   <item><fieldname>spotterid</fieldname><operator>=</operator><booloper>AND</booloper><value>AbC12</value></item>
   <item><fieldname>reportcount</fieldname><operator>&lt;</operator><booloper>AND</booloper><value>3</value></item>
  </values><sort><item><fieldname>stamp</fieldname><direction>DESC</direction></item></sort></filter>
 <filter><id>4</id><title>Actie</title><icon>custom</icon><parent>0</parent><order>1</order><enablenotify>0</enablenotify>
  <tree><item type="include">cat0_z0_d0</item><item type="include">cat0_z1_d0</item></tree></filter>
 <filter><id>5</id><title>FLAC van jan of piet</title><icon>music</icon><parent>0</parent><order>2</order><enablenotify>0</enablenotify>
  <tree><item type="include">cat1_a8</item></tree><values>
   <item><fieldname>poster</fieldname><operator>=</operator><booloper>OR</booloper><value>jan</value></item>
   <item><fieldname>poster</fieldname><operator>=</operator><booloper>OR</booloper><value>piet</value></item></values></filter>
</filters></spotwebfilter>"""

SPOTNET = """<?xml version="1.0" encoding="utf-16"?>
<Spotnet>
  <Filter Name="Films" Image="\\Images\\video2.ico"><![CDATA[cat = 1]]></Filter>
  <Filter Name="Nieuw" Image="1.ico" SelectedImage="2.ico" Visible="false" Margin="22,0,0,0"><![CDATA[rowid > [SN:NEW]]]></Filter>
  <Filter Name="4K films NL" Image="\\Images\\custom2.ico"><![CDATA[cat = 1 AND cats MATCH '(1a15 OR 1a9) AND 1c2' AND docid IN (SELECT docid FROM search WHERE subject MATCH '2160p*')]]></Filter>
  <Filter Name="Van jan" Image="\\Images\\people2.ico"><![CDATA[sender MATCH 'jan']]></Filter>
  <Filter Name="HD films of series"><![CDATA[cats MATCH '(1a9 OR 1a6) OR (6a9 OR 6a6)']]></Filter>
  <Filter Name="Laatste week series"><![CDATA[cat = 6 AND date > ( [SN:DATE] - 604800 )]]></Filter>
  <Filter Name="Raar"><![CDATA[SCat = 'x' OR sender MATCH 'a']]></Filter>
  <Filter Name="Kapot"><![CDATA[cat = = (]]></Filter>
</Spotnet>""".encode("utf-16")


@pytest.fixture
def app(tmp_path):
    return create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)


def names(r):
    return [(f["name"], f["folder"]) for f in r.json()["filters"]]


# ---------- mappen ----------

def test_folders_group_order_and_delete(app):
    c = TestClient(app)
    series = c.post("/api/folders", json={"name": "Series", "icon": "📺"}).json()["id"]
    films = c.post("/api/folders", json={"name": "  Films  ", "icon": ""}).json()["id"]
    assert [(d["name"], d["icon"]) for d in c.get("/api/status").json()["folders"]] == [("Series", "📺"), ("Films", "")]
    a = c.post("/api/filters", json={"name": "NL-series", "folder": series, "spec": {"category": "series"}}).json()["id"]
    b = c.post("/api/filters", json={"name": "4K-series", "folder": series, "spec": {"min_res": 2160}}).json()["id"]
    los = c.post("/api/filters", json={"name": "Los"}).json()["id"]
    assert c.post("/api/filters", json={"name": "x", "folder": 999}).status_code == 404
    st = c.get("/api/status").json()
    assert [(f["name"], f["folder"]) for f in st["filters"]] == [("NL-series", series), ("4K-series", series), ("Los", None)]
    # Volgorde binnen de map; een filter verplaatsen naar een andere map (komt achteraan)
    r = c.post(f"/api/filters/{b}/move", json={"step": -1})
    assert names(r) == [("4K-series", series), ("NL-series", series), ("Los", None)]
    r = c.post(f"/api/filters/{los}/move", json={"step": -1})  # bovenaan zijn eigen groep: blijft staan
    assert names(r)[-1] == ("Los", None)
    r = c.put(f"/api/filters/{a}", json={"name": "NL-series", "folder": films, "spec": {"category": "series"}})
    assert ("NL-series", films) in names(r)
    r = c.put(f"/api/filters/{a}", json={"name": "NL-series", "spec": {"category": "series"}})  # zonder folder: blijft
    assert ("NL-series", films) in names(r)
    # Mappen: naam/pictogram, volgorde, fouten
    assert c.put(f"/api/folders/{films}", json={"name": "Films 4K", "icon": "🎬"}).status_code == 200
    r = c.post(f"/api/folders/{films}/move", json={"step": -1})
    assert [d["name"] for d in r.json()["folders"]] == ["Films 4K", "Series"]
    for bad in ({"name": ""}, {"name": "x" * 41}, {"name": "ok", "icon": "<img>"}):
        assert c.post("/api/folders", json=bad).status_code == 400
    assert c.put("/api/folders/999", json={"name": "x"}).status_code == 404
    # Verwijderen: filters bewaren (zonder map) of ook verwijderen
    r = c.delete(f"/api/folders/{series}")
    assert r.json()["filters_in_folder"] == 1 and names(r) == [("Los", None), ("NL-series", films), ("4K-series", None)] \
        or ("4K-series", None) in names(r)
    r = c.delete(f"/api/folders/{films}?filters=delete")
    assert r.json()["filters_in_folder"] == 1 and [n for n, _ in names(r)] == ["Los", "4K-series"]
    assert r.json()["folders"] == [] and c.delete(f"/api/folders/{films}").status_code == 404
    assert c.delete("/api/folders/1?filters=iets").status_code == 400


def test_export_import_with_folders(app, tmp_path):
    c = TestClient(app)
    f1 = c.post("/api/folders", json={"name": "Series", "icon": "📺"}).json()["id"]
    c.post("/api/filters", json={"name": "NL", "folder": f1, "spec": {"category": "series", "nlsub": True}})
    c.post("/api/filters", json={"name": "Los", "spec": {"q": "x"}})
    doc = c.get("/api/filters/export").json()
    assert doc["version"] == 2 and doc["folders"] == [{"name": "Series", "icon": "📺"}]
    assert doc["filters"][0]["folder"] == 0 and "folder" not in doc["filters"][1]
    other = create_app(db_path=str(tmp_path / "b.db"), data_dir=str(tmp_path / "b"), start_scheduler=False)
    o = TestClient(other)
    o.post("/api/folders", json={"name": "series"})  # bestaat al (andere hoofdletters): die wordt gebruikt
    r = o.post("/api/filters/import", json=doc)
    assert r.status_code == 200 and r.json()["added"] == 2 and len(r.json()["folders"]) == 1
    fid = r.json()["folders"][0]["id"]
    assert names(r) == [("NL", fid), ("Los", None)]
    # Een bestand van 9.4/9.5 (versie 1, zonder mappen) blijft te importeren
    v1 = {"format": "spotvervanger-filters", "version": 1, "filters": [{"name": "Oud", "spec": {}}]}
    assert names(o.post("/api/filters/import", json=v1))[-1] == ("Oud", None)
    for bad in ({**doc, "filters": [{**doc["filters"][0], "folder": 5}]}, {**doc, "folders": [{"name": ""}]},
                {**doc, "filters": [{**doc["filters"][0], "folder": True}]}):
        assert o.post("/api/filters/import", json=bad).status_code == 400


def test_database_migration_adds_folder_column(tmp_path):
    """Een database van 9.5 krijgt alleen een kolom en een tabel erbij; filters blijven zonder map."""
    path = tmp_path / "s.db"
    DB(path)
    c = sqlite3.connect(path)
    c.execute("DROP TABLE filter_folders")
    c.execute("CREATE TABLE f2 AS SELECT id, name, icon, pos, spec, show_new, created, updated FROM filters")
    c.execute("DROP TABLE filters")
    c.execute("ALTER TABLE f2 RENAME TO filters")
    c.execute("INSERT INTO filters(id, name, icon, pos, spec, show_new, created, updated) VALUES (1, 'Oud', '', 1, '{}', 1, 0, 0)")
    c.commit()
    c.close()
    db = DB(path)
    assert [(f["name"], f["folder"]) for f in db.list_filters()] == [("Oud", None)] and db.list_folders() == []


# ---------- overnemen uit Spotweb en Spotnet ----------

def short(it):
    return {k: v for k, v in it["spec"].items() if v not in ("", False, 0, None, [], {})}


def test_spotweb_filters():
    src, items = fi.parse(SPOTWEB)
    assert src == "spotweb"
    got = {it["name"]: it for it in items}
    assert list(got) == ["Beeld", "HD", "NL Series 4K", "Actie (Films)", "Actie (Series)", "FLAC van jan of piet"]
    # Een filter met filters eronder wordt een map; alleen een categorie staat al links: niet aangevinkt
    assert got["Beeld"]["folder"] == {"name": "Beeld", "icon": "🎬"} and got["Beeld"]["on"] is False
    assert got["HD"]["folder"]["name"] == "Beeld" and got["HD"]["icon"] == "🍿" and got["HD"]["on"]
    # 'HD overig' (a4) komt sinds 9.6.4 mee: een filter kan hem kiezen. HD-DVD (a7) kent de app niet.
    assert short(got["HD"]) == {"category": "films", "sub": {"a": {"in": [4, 6, 9], "out": []}}}
    assert [n for n in got["HD"]["notes"] if n[0].startswith("Subcategorie")] == [
        ("Subcategorie {code} kent Spotvervanger niet; overgeslagen", {"code": "a7"})]
    assert ("Melding overgeslagen", {}) in got["HD"]["notes"]
    nl = got["NL Series 4K"]
    assert short(nl) == {"category": "series", "sub": {"a": {"in": [15], "out": []}, "b": {"in": [], "out": [0]}},
                         "q": "2160p", "spotters": ["AbC12"], "days": 30, "size_min": 4.0}
    assert ("Sortering overgeslagen", {}) in nl["notes"]
    assert ("Zoeken op {x} kan niet in Spotvervanger; overgeslagen", {"x": "reportcount"}) in nl["notes"]
    # Meerdere categorieën: een filter per categorie; afzenders met OF: allebei
    assert short(got["Actie (Series)"]) == {"category": "series", "sub": {"d": {"in": [0], "out": []}}}
    assert short(got["FLAC van jan of piet"]) == {"category": "muziek", "sub": {"a": {"in": [8], "out": []}},
                                                  "posters": ["jan", "piet"]}


def test_spotnet_filters_utf16():
    src, items = fi.parse(SPOTNET)
    assert src == "spotnet"
    got = {it["name"]: it for it in items}
    assert "Nieuw" not in got  # ook in Spotnet verborgen
    assert got["Films"]["on"] is False and got["Films"]["icon"] == "🎬"
    assert short(got["4K films NL"]) == {"category": "films", "sub": {"a": {"in": [15, 9], "out": []},
                                                                     "c": {"in": [2], "out": []}}, "q": "2160p"}
    assert short(got["Van jan"]) == {"posters": ["jan"]} and got["Van jan"]["icon"] == "🕵️"
    assert short(got["HD films of series (Series)"]) == {"category": "series", "sub": {"a": {"in": [9, 6], "out": []}}}
    assert short(got["Laatste week series"]) == {"category": "series", "days": 7}
    for bad in ("Raar", "Kapot"):
        assert got[bad]["skip"] and got[bad]["on"] is False


@pytest.mark.parametrize("data", [
    b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><Spotnet><Filter Name="x">&a;</Filter></Spotnet>',
    b'<?xml version="1.0"?><!DOCTYPE x SYSTEM "http://example.com/x.dtd"><Spotnet/>',
    b"geen xml", b"<iets><anders/></iets>", b"<spotwebfilter><version>2.0</version></spotwebfilter>",
    b"<Spotnet>" + b"x" * (fi.MAX_BYTES + 1) + b"</Spotnet>",
])
def test_unsafe_or_wrong_files_are_refused(data):
    with pytest.raises(fi.ImportError_):
        fi.parse(data)


def test_import_preview_and_apply_api(app):
    c = TestClient(app)
    r = c.post("/api/filters/import/preview", json={"b64": base64.b64encode(SPOTWEB).decode()},
               headers={"Accept-Language": "en"})
    assert r.status_code == 200 and r.json()["source"] == "spotweb"
    items = r.json()["items"]
    hd = next(i for i in items if i["name"] == "HD")
    assert "Subcategory a7 is not known in Spotvervanger; skipped" in hd["notes"]
    assert c.get("/api/status").json()["filters"] == []  # nog niets toegevoegd
    chosen = [i for i in items if i["on"]]
    r = c.post("/api/filters/import/apply", json={"items": chosen})
    assert r.status_code == 200 and r.json()["added"] == len(chosen) == 5
    beeld = r.json()["folders"][0]
    assert (beeld["name"], beeld["icon"]) == ("Beeld", "🎬")
    assert [(f["name"], f["folder"]) for f in r.json()["filters"]][:2] == [("HD", beeld["id"]), ("NL Series 4K", beeld["id"])]
    # Wat de interface terugstuurt wordt opnieuw nagekeken
    bad = {**chosen[0], "spec": {**chosen[0]["spec"], "days": 2}}
    assert c.post("/api/filters/import/apply", json={"items": [bad]}).status_code == 400
    assert c.post("/api/filters/import/apply", json={"items": [{**chosen[0], "folder": {"name": ""}}]}).status_code == 400
    assert c.post("/api/filters/import/preview", json={"b64": "!!"}).status_code == 400
    assert c.post("/api/filters/import/preview", json={"b64": base64.b64encode(b"<x/>").decode()}).status_code == 400
    # Spotnet in UTF-16 komt goed aan (de interface stuurt het bestand als base64)
    r = c.post("/api/filters/import/preview", json={"b64": base64.b64encode(SPOTNET).decode()})
    assert r.json()["source"] == "spotnet" and any(i["name"] == "4K films NL" and i["on"] for i in r.json()["items"])


def test_import_respects_the_maximum(app, monkeypatch):
    c = TestClient(app)
    monkeypatch.setattr(mf, "MAX_FOLDERS", 1)
    c.post("/api/folders", json={"name": "Eén"})
    item = {"name": "x", "icon": "", "show_new": True, "spec": {}, "folder": {"name": "Twee", "icon": ""}}
    assert c.post("/api/filters/import/apply", json={"items": [item]}).status_code == 400
    assert c.post("/api/folders", json={"name": "Twee"}).status_code == 400
    assert json.loads(c.get("/api/filters/export").text)["folders"] == [{"name": "Eén", "icon": ""}]
