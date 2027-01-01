"""Externe black- en whitelists, je eigen whitelist, en spots met maar één kenmerk (sinds 10.1b3; spotapp/extlists.py).

Alles met nagemaakte sleutels en een nep-internet: er gaat niets naar een echte website."""
import base64
import json
import os
import time
import types

import httpx
import pytest
from fastapi.testclient import TestClient

from spotapp import db as db_mod
from spotapp import extlists, spotnet
from spotapp.app import create_app
from spotapp.db import DB, HIDE_BARE, HIDE_KEY, HIDE_LIST, HIDE_NEW, HIDE_WITHDRAWN
from spotapp.extlists import BUILTIN, ExtLists, ListError
from spotapp.spotnet import SIG_INVALID, SIG_VALID, SpotHeader, Withdrawal, key_fingerprint

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
DAY = 86400
NOW = int(time.time())
BLACK_URL, WHITE_URL = BUILTIN["spotnet-black"][2], BUILTIN["spotnet-white"][2]


def mod(name: str) -> bytes:
    """Een sleutel (modulus van 384 bits) die bij deze naam hoort."""
    return b"\xc1" + name.encode().ljust(46, b"\x07") + b"\x01"


def fp(name: str) -> str:
    return key_fingerprint(mod(name))


def xml(*names: str, extra: str = "") -> bytes:
    rows = "".join(f'<Key Name="{n}@mail.example">{base64.b64encode(mod(n)).decode()}</Key>\n' for n in names)
    return f'<?xml version="1.0" encoding="utf-8"?>\n<Keys>\n{rows}{extra}</Keys>'.encode()


def spot(title: str, who: str | None, n: int = 1, *, sig: int = SIG_VALID, hcat: int = 0, subcats=None, age: float = 1,
         poster: str = "") -> SpotHeader:
    return SpotHeader(messageid=f"{title}@x", title=title, poster=poster or who or "Oud", stamp=int(NOW - age * DAY), artnum=n,
                      hcat=hcat, subcats={"a": [9], "d": [7]} if subcats is None else subcats, key=mod(who) if who else b"", sig=sig)


class Web:
    """Nep-internet: {adres: bytes of een fout}; onthoudt wat er is opgevraagd."""
    def __init__(self, **pages):
        self.pages = {BLACK_URL: xml("Boef"), WHITE_URL: xml("Trouw")} | pages
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        page = self.pages.get(url, ListError("weg"))
        if isinstance(page, Exception):
            raise page
        return page


def make(tmp_path, *spots, web=None):
    """(lijsten, database): alles op dezelfde draad, dus na elke aanroep is het werk klaar."""
    tmp_path.mkdir(exist_ok=True)
    db = DB(tmp_path / "s.db")
    if spots:
        db.add_spots(list(spots), spotnet.genre_of)
    x = ExtLists(db)
    x.fetch = web or Web()
    x._soon = lambda job, *args: x._run(job, *args)
    return x, db


def seen(db) -> list[str]:
    return sorted(s["title"] for s in db.query_spots())


def lid(x, name: str) -> int:
    return next(r["id"] for r in x._rows() if name in (r["builtin"], r["name"]))


# ---------- een lijst lezen ----------
def test_parse_reads_the_form_of_spotnet():
    keys, bad = extlists.parse(xml("Boef", "Anders", "Boef", extra='<Key Name="stuk">???</Key><Key/><Key>AAAA</Key>'))
    assert keys == {fp("Boef"), fp("Anders")} and bad == 3  # dubbele en onleesbare tellen niet mee


@pytest.mark.parametrize("raw, message", [
    (b"", "geen lijst"), (b"<html><body>Onderhoud</body></html>", "geen lijst"), (b'{"keys": []}', "geen lijst"),
    (b"<Keys></Keys>", "leeg"), (b"<Keys><Key>AAAA</Key></Keys>", "leeg"),
    (b'<!DOCTYPE k [<!ENTITY a "aaaa">]><Keys><Key>&a;</Key></Keys>', "geen lijst"),
    (b"<Keys>" + b"<a>" * 200_000, "geen lijst"),
])
def test_parse_refuses_what_is_not_a_list(raw, message):
    with pytest.raises(ListError, match=message):
        extlists.parse(raw)


@pytest.mark.parametrize("url", ["", "http://x.example/l.xml", "ftp://x.example/l", "https://", "https://a:b@x.example/l",
                                 "file:///etc/passwd", "https://x.example/" + "a" * 600, "https://x.example/\nb", None])
def test_only_https_addresses(url):
    with pytest.raises(ListError):
        extlists.check_url(url)


# ---------- een lijst ophalen ----------
def test_fetch_sends_nothing_along():
    asked = []

    def answer(r: httpx.Request):
        asked.append(r)
        if r.url.path == "/oud.xml":
            return httpx.Response(302, headers={"location": "/nieuw.xml", "set-cookie": "wie=jij; Path=/"})
        return httpx.Response(200, content=xml("Boef"), headers={"etag": '"volg-mij"', "set-cookie": "wie=jij"})
    for _ in range(2):
        assert extlists.fetch("https://lijst.example/oud.xml", httpx.MockTransport(answer)) == xml("Boef")
    assert [r.url.path for r in asked] == ["/oud.xml", "/nieuw.xml"] * 2
    for r in asked:
        assert set(r.headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent"}
        assert r.headers["user-agent"] == "Spotvervanger" and not r.url.query and r.method == "GET"


def test_fetch_refuses_too_much_and_strange_answers(monkeypatch):
    def get(answer):
        with pytest.raises(ListError) as e:
            extlists.fetch("https://lijst.example/l.xml", httpx.MockTransport(answer))
        return str(e.value)

    def dead(r):
        raise httpx.ConnectError("geheim adres")
    assert get(lambda r: httpx.Response(503)) == "lijst.example gaf een fout (HTTP 503)"
    assert get(dead) == "lijst.example is niet bereikbaar"
    assert get(lambda r: httpx.Response(302, headers={"location": str(r.url)})) == "lijst.example verwijst te vaak door"
    # Doorverwijzen naar iets zonder https doet hij niet
    assert "https://" in get(lambda r: httpx.Response(302, headers={"location": "http://lijst.example/l.xml"}))
    monkeypatch.setattr(extlists, "MAX_BYTES", 1000)
    assert get(lambda r: httpx.Response(200, content=b"x" * 1001)) == "De lijst is te groot"
    monkeypatch.setattr(extlists, "MAX_SECONDS", -1)
    assert get(lambda r: httpx.Response(200, content=b"x")) == "lijst.example antwoordt te langzaam"


def clock(monkeypatch) -> list:
    """Een klok die de test zelf verzet (alleen die van extlists): zo hoeft een trage server niet echt traag te zijn."""
    now = [1000.0]
    monkeypatch.setattr(extlists, "time", types.SimpleNamespace(monotonic=lambda: now[0], time=time.time))
    return now


class Trickle(httpx.SyncByteStream):
    """Een antwoord dat byte voor byte komt, met telkens `gap` seconden ertussen (op de klok van de test)."""
    def __init__(self, now: list, count: int, gap: float):
        self.now, self.count, self.gap, self.sent = now, count, gap, 0

    def __iter__(self):
        for _ in range(self.count):
            self.now[0] += self.gap
            self.sent += 1
            yield b"x"


def test_fetch_stops_at_the_time_limit_when_the_server_trickles(monkeypatch):
    """Sinds 10.1.1. De grens werd pas nagekeken per 64 kB: een server die zijn antwoord druppelsgewijs stuurt, hield het
    ophalen vast tot alles binnen was. Zo lang konden de lijsten niet worden bijgewerkt of aan- en uitgezet."""
    now = clock(monkeypatch)
    slow = Trickle(now, 5000, 1.0)   # een byte per seconde: 5000 seconden voor alles
    with pytest.raises(ListError, match="lijst.example antwoordt te langzaam"):
        extlists.fetch("https://lijst.example/l.xml", httpx.MockTransport(lambda r: httpx.Response(200, stream=slow)))
    assert slow.sent == extlists.MAX_SECONDS + 1
    # Een server die gewoon doorstuurt, mag er wel even over doen
    fine = Trickle(now, 5000, 0.01)
    got = extlists.fetch("https://lijst.example/l.xml", httpx.MockTransport(lambda r: httpx.Response(200, stream=fine)))
    assert len(got) == 5000


def test_fetch_counts_the_time_across_redirects(monkeypatch):
    """Sinds 10.1.1: de grens geldt voor alles bij elkaar, en wachten op de server duurt nooit langer dan er nog tijd is."""
    now = clock(monkeypatch)
    waits = []

    def hop(r: httpx.Request):
        waits.append(r.extensions["timeout"]["read"])
        now[0] += 25  # zo lang doet deze server over elk antwoord
        return httpx.Response(302, headers={"location": f"/{len(waits)}.xml"})
    with pytest.raises(ListError, match="antwoordt te langzaam"):
        extlists.fetch("https://lijst.example/l.xml", httpx.MockTransport(hop))
    assert waits == [20, 20, 10]     # de vierde keer is de tijd om

    def silent(r: httpx.Request):
        now[0] += r.extensions["timeout"]["read"]
        raise httpx.ReadTimeout("stil")

    def slow_then_silent(r: httpx.Request):
        if r.url.path != "/l.xml":
            return silent(r)
        now[0] += 45
        return httpx.Response(302, headers={"location": "/verder.xml"})
    # Geeft de server helemaal geen antwoord, dan heet dat zoals het heette; is daarmee de tijd om, dan te langzaam
    for server, message in ((silent, "is niet bereikbaar"), (slow_then_silent, "antwoordt te langzaam")):
        with pytest.raises(ListError, match=message):
            extlists.fetch("https://lijst.example/l.xml", httpx.MockTransport(server))


# ---------- verbergen en weer tonen ----------
def test_the_lists_of_spotnet_are_on_from_the_start(tmp_path):
    web = Web()
    x, db = make(tmp_path, spot("Goed", "Trouw", 1), spot("Fout", "Boef", 2), spot("Fout.Oud", "Boef", 3, age=900),
                 spot("Gewoon", "Piet", 4), web=web)
    assert [(r["builtin"], r["kind"], r["enabled"]) for r in x._rows()] == [("spotnet-black", "black", 1), ("spotnet-white", "white", 1)]
    assert len(seen(db)) == 4
    x._run(x._due)
    assert web.asked == [BLACK_URL, WHITE_URL] and seen(db) == ["Gewoon", "Goed"]
    # Verborgen, niet gewist
    assert db.conn().execute("SELECT COUNT(*) FROM spots").fetchone()[0] == 4
    assert db.get_spot("Fout@x")["hidden"] == HIDE_LIST and db.hidden_counts()["lists"] == 2
    v = x.view()
    assert [(r["keys"], r["known"], r["hidden"], r["error"]) for r in v["lists"]] == [(1, 1, 2, ""), (1, 1, 0, "")]
    assert x.white_names(fp("Trouw")) == ["Whitelist van Spotnet"] and x.white_names(fp("Piet")) == []
    # Een nieuwe spot van iemand op de lijst: meteen verborgen, ook van een spotter die we nog niet kenden
    web.pages[BLACK_URL] = xml("Boef", "Later")
    x.refresh()
    db.add_spots([spot("Fout.Nieuw", "Boef", 5), spot("Later.1", "Later", 6), spot("Piet.2", "Piet", 7)], spotnet.genre_of)
    assert seen(db) == ["Gewoon", "Goed", "Piet.2"]
    # Uitzetten: alles er meteen weer, en nieuwe spots blijven zichtbaar; aanzetten hoeft niet opnieuw op te halen
    n = len(web.asked)
    x.change(lid(x, "spotnet-black"), enabled=False)
    assert len(seen(db)) == 7 and x.view()["lists"][0]["hidden"] == 0
    db.add_spots([spot("Fout.8", "Boef", 8)], spotnet.genre_of)
    assert "Fout.8" in seen(db)
    x.change(lid(x, "spotnet-black"), enabled=True)
    assert seen(db) == ["Gewoon", "Goed", "Piet.2"] and len(web.asked) == n


def test_removed_from_the_list_means_visible_again(tmp_path):
    web = Web()
    web.pages[BLACK_URL] = xml("Boef", "Vergissing")
    x, db = make(tmp_path, spot("Fout", "Boef", 1), spot("Onschuldig", "Vergissing", 2), web=web)
    x.refresh()
    assert seen(db) == []
    web.pages[BLACK_URL] = xml("Boef")
    x.refresh()
    assert seen(db) == ["Onschuldig"]


@pytest.mark.parametrize("answer", [ListError("lijst.example is niet bereikbaar"), b"<html/>", b"<Keys></Keys>", b""])
def test_a_failed_update_keeps_the_previous_version(tmp_path, answer):
    web = Web()
    x, db = make(tmp_path, spot("Fout", "Boef", 1), web=web)
    x.refresh()
    was = x.view()["lists"][0]
    web.pages[BLACK_URL] = answer
    x.refresh()
    now = x.view()["lists"][0]
    assert seen(db) == [] and now["keys"] == 1 and now["updated"] == was["updated"] and now["error"]
    web.pages[BLACK_URL] = xml("Boef")
    x.refresh()
    assert x.view()["lists"][0]["error"] == ""


def test_once_a_day_and_after_a_failure_an_hour_later(tmp_path, monkeypatch):
    web = Web()
    web.pages[WHITE_URL] = ListError("weg")
    x, db = make(tmp_path, web=web)
    clock = [NOW]
    monkeypatch.setattr(extlists.time, "time", lambda: clock[0])

    def due(after):
        clock[0] = NOW + after
        web.asked.clear()
        x._run(x._due)
        return [u.rsplit("/", 1)[1] for u in web.asked]
    assert due(0) == ["blacklist.xml", "whitelist.xml"]
    assert due(600) == []
    assert due(3700) == ["whitelist.xml"]        # die lukte niet
    web.pages[WHITE_URL] = xml("Trouw")
    assert due(7400) == ["whitelist.xml"]        # nu wel: weer een dag wachten
    assert due(DAY - 10) == [] and due(DAY + 10) == ["blacklist.xml"]
    x.change(lid(x, "spotnet-black"), enabled=False)
    assert due(5 * DAY) == ["whitelist.xml"]     # wat uit staat, haalt hij niet op
    assert due(-DAY) == ["whitelist.xml"]        # klok teruggezet


def test_what_was_not_finished_continues_after_a_restart(tmp_path):
    x, db = make(tmp_path, spot("Fout", "Boef", 1), spot("Goed", "Piet", 2))
    x._apply = lambda: None  # afgesloten voordat de spots volgden
    x.refresh()
    assert len(seen(db)) == 2 and db.runtime_get(db_mod.LISTS_TODO)
    again = ExtLists(DB(tmp_path / "s.db"))
    again.fetch = Web()
    again._run(again._due)
    assert seen(db) == ["Goed"] and db.runtime_get(db_mod.LISTS_TODO) is None and again.fetch.asked == []


def test_a_change_during_the_work_is_not_lost(tmp_path):
    x, db = make(tmp_path, spot("Fout", "Boef", 1, age=100), spot("Fout.2", "Boef", 2))
    x.refresh()
    black = lid(x, "spotnet-black")

    def switch(on):
        db.change_lists(lambda c: c.execute("UPDATE ext_lists SET enabled = ? WHERE id = ?", (on, black)))
    switch(0)
    db.apply_lists()
    switch(1)
    real, done = db._set_hidden, []

    def meanwhile(c, bit, on, *a):  # midden in het werk zet je hem uit en weer aan
        n = real(c, bit, on, *a)
        if on and not done:
            done.append(1)
            c.commit()
            switch(0), switch(1)
        return n
    db._set_hidden = meanwhile
    db.apply_lists()
    assert done and db.runtime_get(db_mod.LISTS_TODO)  # er moet nog iets
    db.apply_lists()
    assert seen(db) == [] and db.runtime_get(db_mod.LISTS_TODO) is None


# ---------- voorrang: eerst jij, dan een blacklist, dan een whitelist ----------
def test_your_own_choice_goes_first(tmp_path):
    web = Web()
    web.pages |= {BLACK_URL: xml("Boef", "Beide"), WHITE_URL: xml("Trouw", "Beide")}
    x, db = make(tmp_path, spot("Fout", "Boef", 1), spot("Beide", "Beide", 2), spot("Goed", "Trouw", 3), web=web)
    x.refresh()
    assert seen(db) == ["Goed"]                  # op allebei: de blacklist telt
    assert x.white_names(fp("Beide")) == []
    assert db.trust_key(fp("Boef")) == 1 and seen(db) == ["Fout", "Goed"]
    assert [k["name"] for k in db.trusted_keys()] == ["Boef"]
    db.add_spots([spot("Fout.2", "Boef", 4)], spotnet.genre_of)
    x.refresh()                                  # ook na een nieuwe versie van de lijst
    assert seen(db) == ["Fout", "Fout.2", "Goed"]
    # Zelf blokkeren gaat voor een whitelist, en je kunt iemand niet blokkeren en vertrouwen tegelijk
    assert db.block_key(fp("Trouw")) == 1 and seen(db) == ["Fout", "Fout.2"]
    assert db.block_key(fp("Boef")) == 2 and db.trusted_keys() == [] and seen(db) == []
    assert db.get_spot("Fout@x")["hidden"] == HIDE_KEY | HIDE_LIST
    assert db.unblock_key(fp("Boef")) == 2 and seen(db) == []  # de externe lijst geldt dan weer
    assert db.trust_key(fp("Trouw")) == 1 and db.blocked_keys() == [] and seen(db) == ["Goed"]
    assert db.trust_key(fp("Boef")) == 2 and db.trust_key(fp("Boef"), False) == 2 and seen(db) == ["Goed"]
    assert db.trust_key("0" * 64) == -1


def test_a_trusted_spotter_is_not_a_new_poster(tmp_path):
    x, db = make(tmp_path, spot("Nieuw", "Nieuw", 1), spot("Ander", "Ander", 2))
    db.save_settings({"hide_new_posters": True})
    db.refresh_new_posters(True)
    assert seen(db) == []
    assert db.trust_key(fp("Nieuw")) == 1 and seen(db) == ["Nieuw"]
    # Alleen met een kloppende handtekening: iemand anders kan zijn sleutel in een kop zetten
    db.add_spots([spot("Nieuw.2", "Nieuw", 3), spot("Nep", "Nieuw", 4, sig=SIG_INVALID)], spotnet.genre_of)
    db.refresh_new_posters()
    assert seen(db) == ["Nieuw", "Nieuw.2"] and db.get_spot("Nep@x")["hidden"] == HIDE_NEW
    assert db.trust_key(fp("Nieuw"), False) == 2 and seen(db) == []


def test_withdrawn_spots_stay_hidden(tmp_path):
    x, db = make(tmp_path, spot("Fout", "Boef", 1))
    x.refresh()
    db.add_withdrawals([Withdrawal(target="Fout@x", messageid="", stamp=NOW, spotter="abc")])
    db.hide_withdrawn(["Fout@x"])
    assert db.get_spot("Fout@x")["hidden"] == HIDE_LIST | HIDE_WITHDRAWN
    assert db.hidden_counts()["lists"] == 0 and x.view()["lists"][0]["hidden"] == 0  # telt al bij de ingetrokken spots
    x.change(lid(x, "spotnet-black"), enabled=False)
    assert seen(db) == [] and db.get_spot("Fout@x")["hidden"] == HIDE_WITHDRAWN


def test_older_spots_follow_when_the_key_is_filled_in(tmp_path):
    x, db = make(tmp_path, spot("Oud", None, 1, sig=0), spot("Kaal", None, 2, sig=0, subcats={"a": [1]}))
    x.refresh()
    assert seen(db) == ["Kaal", "Oud"]
    db.set_identity({"Oud@x": (mod("Boef"), SIG_VALID, NOW, "Boef"), "Kaal@x": (mod("Piet"), SIG_VALID, NOW, "Piet")})
    assert db.get_spot("Oud@x")["hidden"] == HIDE_LIST and db.get_spot("Kaal@x")["hidden"] == HIDE_BARE


# ---------- eigen lijsten ----------
def test_add_change_and_remove_a_list(tmp_path):
    web = Web()
    mine, other = "https://lijst.example/een.xml", "https://lijst.example/twee.xml"
    web.pages |= {mine: xml("Piet"), other: xml("Klaas")}
    x, db = make(tmp_path, spot("Fout", "Boef", 1), spot("Van.Piet", "Piet", 2), spot("Van.Klaas", "Klaas", 3), web=web)
    x.refresh()
    n = x.add("black", "  Mijn \n lijst ", f" {mine} ")
    row = next(r for r in x.view()["lists"] if r["id"] == n)
    assert (row["name"], row["enabled"], row["keys"], row["builtin"]) == ("Mijn lijst", False, 1, False)
    assert seen(db) == ["Van.Klaas", "Van.Piet"]      # pas na aanzetten doet hij iets
    x.change(n, enabled=True)
    assert seen(db) == ["Van.Klaas"]
    x.change(n, url=other)
    assert seen(db) == ["Van.Piet"]
    # Een adres dat niet werkt: het oude blijft staan
    with pytest.raises(ListError):
        x.change(n, url="https://lijst.example/weg.xml")
    with pytest.raises(ListError, match="staat er al"):
        x.change(n, url=BLACK_URL)
    assert x._row(n)["url"] == other and seen(db) == ["Van.Piet"]
    for kind, name, url, message in [("black", "x", other, "staat er al"), ("grijs", "x", mine, "Kies"), ("black", " ", mine, "naam"),
                                     ("black", "x", "http://lijst.example/", "https"), ("white", "x", "https://a.example/", "weg")]:
        with pytest.raises(ListError, match=message):
            x.add(kind, name, url)
    assert len(x._rows()) == 3
    x.remove(n)
    assert seen(db) == ["Van.Klaas", "Van.Piet"] and len(x._rows()) == 2
    assert db.conn().execute("SELECT COUNT(*) FROM ext_keys WHERE list = ?", (n,)).fetchone()[0] == 0
    # De lijsten van Spotnet kun je uitzetten en een ander adres geven, niet weghalen. Leeg = weer het gewone adres.
    black = lid(x, "spotnet-black")
    with pytest.raises(ListError, match="niet verwijderen"):
        x.remove(black)
    x.change(black, url=mine)
    assert seen(db) == ["Fout", "Van.Klaas"]
    x.change(black, url="")
    assert x._row(black)["url"] == BLACK_URL and seen(db) == ["Van.Klaas", "Van.Piet"]
    for i in range(18):
        web.pages[f"https://lijst.example/{i}.xml"] = xml("Piet")
        x.add("white", f"Lijst {i}", f"https://lijst.example/{i}.xml")
    with pytest.raises(ListError, match="20"):
        x.add("white", "Te veel", mine)


def test_a_list_and_its_keys_are_stored_together(tmp_path, monkeypatch):
    """Sinds 10.1.1: een nieuwe lijst of een nieuw adres komt in één keer met zijn sleutels in de database. Gaat het
    halverwege mis (hier: bij het bijwerken van de spotters), dan blijft alles zoals het was. Tot 10.1 stond het
    adres of de nieuwe lijst er dan al, met de sleutels van het oude adres of zonder sleutels."""
    web = Web()
    mine, other = "https://lijst.example/een.xml", "https://lijst.example/twee.xml"
    web.pages |= {mine: xml("Piet"), other: xml("Klaas")}
    x, db = make(tmp_path, spot("Van.Piet", "Piet", 2), spot("Van.Klaas", "Klaas", 3), web=web)
    x.refresh()
    n = x.add("black", "Mijn lijst", mine)
    x.change(n, enabled=True)

    def state():
        return ([(r["name"], r["url"], r["updated"] > 0) for r in x._rows()],
                sorted(tuple(r) for r in db.conn().execute("SELECT list, fingerprint FROM ext_keys")))
    before = state()
    assert seen(db) == ["Van.Klaas"] and (n, fp("Piet")) in before[1]

    def broken(c, *args):
        raise RuntimeError("halverwege gestopt")
    monkeypatch.setattr(extlists, "mark", broken)
    with pytest.raises(RuntimeError):
        x.change(n, url=other)
    with pytest.raises(RuntimeError):
        x.add("white", "Nog een", other)
    assert state() == before and len(x._rows()) == 3
    monkeypatch.undo()
    # En zonder storing gaat het gewoon
    x.change(n, url=other)
    m = x.add("white", "Nog een", mine)
    assert x._row(n)["url"] == other and seen(db) == ["Van.Piet"]
    assert [tuple(r) for r in db.conn().execute("SELECT list, fingerprint FROM ext_keys WHERE list IN (?, ?) ORDER BY list",
                                                (n, m))] == [(n, fp("Klaas")), (m, fp("Piet"))]


def test_who_is_on_a_list(tmp_path):
    web = Web()
    web.pages[BLACK_URL] = xml("Boef", "Onbekend", "Vriend")
    x, db = make(tmp_path, spot("A", "Boef", 1), spot("B", "Boef", 2), spot("C", "Vriend", 3), web=web)
    x.refresh()
    db.trust_key(fp("Vriend"))
    got = x.spotters(lid(x, "spotnet-black"))
    assert got["count"] == 2 and [(k["name"], k["hidden"], k["trusted"]) for k in got["items"]] == [("Boef", 2, False), ("Vriend", 0, True)]
    # De namen in de lijst zelf (daar kunnen mailadressen tussen staan) bewaren we nergens
    db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"mail.example" not in (tmp_path / "s.db").read_bytes()


# ---------- spots met maar één kenmerk ----------
def test_spots_with_one_attribute_are_hidden_like_in_spotnet(tmp_path):
    one = {"a": [1]}
    x, db = make(tmp_path, spot("Kaal", "Piet", 1, subcats=one), spot("Kaal.Vertrouwd", "Trouw", 2, subcats=one),
                 spot("Kaal.Oud", None, 3, subcats=one, sig=SIG_VALID), spot("Twee", "Piet", 4, subcats={"a": [1, 2]}),
                 spot("Muziek", "Piet", 5, hcat=1, subcats=one), spot("Spel", "Piet", 6, hcat=2, subcats=one),
                 spot("Leeg", "Piet", 7, subcats={}))
    x.refresh()
    assert seen(db) == ["Kaal.Oud", "Leeg", "Muziek", "Spel", "Twee"]
    assert db.get_spot("Kaal@x")["hidden"] == HIDE_BARE and db.hidden_counts()["bare"] == 2
    # Dezelfde uitkomst bij een database van een oudere versie, die alles liet zien
    db.conn().execute("UPDATE spots SET hidden = 0")
    db.runtime_set(db_mod.DERIVED_KEY, 1)
    db.conn().commit()
    assert DB(tmp_path / "s.db").rederive() == 2
    assert seen(db) == ["Kaal.Oud", "Leeg", "Muziek", "Spel", "Twee"]


def test_after_using_an_older_version(tmp_path):
    """Terug naar 10.1b2 en weer verder: wat die versie opsloeg, wordt bij het starten nagekeken."""
    x, db = make(tmp_path, spot("Fout", "Boef", 1))
    x.refresh()
    db.rederive()
    assert db.catch_up() == 0
    # Zoals een oudere versie opslaat: zonder op de lijsten te letten, ook bij een spotter die nieuw is
    x.fetch.pages[BLACK_URL] = xml("Boef", "Later")
    x.refresh()
    db.add_spots([spot("Fout.2", "Boef", 5), spot("Later", "Later", 6), spot("Kaal", "Piet", 7, subcats={"a": [1]}),
                  spot("Goed", "Piet", 8)], spotnet.genre_of)
    c = db.conn()
    c.execute("UPDATE spots SET hidden = 0 WHERE artnum >= 5")
    c.execute("UPDATE spot_keys SET listed = 0 WHERE fingerprint = ?", (fp("Later"),))
    c.execute("UPDATE runtime SET value = '1' WHERE key = ?", (db_mod.RULES_KEY,))
    c.commit()
    assert len(seen(db)) == 4
    again = DB(tmp_path / "s.db")
    assert again.catch_up() == 3 and seen(again) == ["Goed"] and again.catch_up() == 0


def stored_by_an_older_version(db, *spots) -> None:
    """Zoals een versie van voor 10.1b3 opslaat: zonder op de lijsten en op spots met één kenmerk te letten, ook bij een
    spotter die nieuw is, en zonder te onthouden wat hij opsloeg."""
    c = db.conn()
    marks = c.execute("SELECT key, value FROM runtime WHERE key IN (?, ?)", (db_mod.RULES_KEY, db_mod.RULES_LOW)).fetchall()
    known = [r[0] for r in c.execute("SELECT id FROM spot_keys")]
    db.add_spots(list(spots), spotnet.genre_of)
    c.executemany(f"UPDATE spots SET hidden = hidden & ~{HIDE_LIST | HIDE_BARE} WHERE messageid = ?",
                  [(sp.messageid,) for sp in spots])
    c.execute(f"UPDATE spot_keys SET listed = 0 WHERE id NOT IN ({','.join('?' * len(known))})", known)
    c.execute("DELETE FROM runtime WHERE key IN (?, ?)", (db_mod.RULES_KEY, db_mod.RULES_LOW))
    c.executemany("INSERT INTO runtime(key, value) VALUES (?, ?)", [tuple(r) for r in marks])
    c.commit()


def test_older_history_fetched_by_an_older_version(tmp_path):
    """Sinds 10.1.1. Een oudere versie haalt ook oudere geschiedenis op, verder terug dan waar deze versie gebleven was.
    Die spots hebben een lager artikelnummer: daar keek het nakijken bij het starten niet naar, dus oudere spots van
    iemand op de blacklist bleven staan, ook na een nieuwe versie van de lijst."""
    x, db = make(tmp_path, spot("Fout", "Boef", 1000), spot("Goed", "Piet", 1001))
    x.refresh()
    db.rederive()
    # De eerste start met deze versie: onthoudt wat er al was
    assert db.catch_up() == 0
    assert (db.runtime_get(db_mod.RULES_LOW), db.runtime_get(db_mod.RULES_KEY)) == (1000, 1001)
    # Haalt deze versie zelf oudere geschiedenis op, dan is die meteen goed en hoeft er later niets nagekeken
    db.add_spots([spot("Fout.900", "Boef", 900, age=40), spot("Goed.900", "Piet", 901, age=40)], spotnet.genre_of)
    assert seen(db) == ["Goed", "Goed.900"] and db.runtime_get(db_mod.RULES_LOW) == 900
    assert db.catch_up() == 0
    # Terug naar 10.0: die haalt nog oudere geschiedenis op (en een paar nieuwe spots)
    x.fetch.pages[BLACK_URL] = xml("Boef", "Vroeger")
    x.refresh()
    stored_by_an_older_version(
        db, spot("Fout.500", "Boef", 500, age=400), spot("Vroeger", "Vroeger", 501, age=800),
        spot("Kaal.502", "Piet", 502, age=400, subcats={"a": [1]}), spot("Goed.503", "Piet", 503, age=400),
        spot("Fout.2000", "Boef", 2000, age=0.1), spot("Goed.2001", "Piet", 2001, age=0.1))
    assert len(seen(db)) == 8
    again = DB(tmp_path / "s.db")
    assert again.catch_up() == 4
    assert seen(again) == ["Goed", "Goed.2001", "Goed.503", "Goed.900"]
    assert (again.runtime_get(db_mod.RULES_LOW), again.runtime_get(db_mod.RULES_KEY)) == (500, 2001)
    assert again.catch_up() == 0
    # Wat zichtbaar hoort te zijn, is niet aangeraakt: uitzetten brengt alleen de spots van de lijst terug
    x.change(lid(x, "spotnet-black"), enabled=False)
    assert "Kaal.502" not in seen(db) and len(seen(db)) == 9


def test_the_first_start_after_10_1_looks_at_everything_once(tmp_path):
    """10.1 onthield alleen het hoogste artikelnummer. Wat een oudere versie daaronder opsloeg terwijl 10.1 al in
    gebruik was, is dus niet aan te wijzen: de eerste start met 10.1.1 kijkt één keer alles na, en daarna niet meer."""
    x, db = make(tmp_path, spot("Fout", "Boef", 1000), spot("Goed", "Piet", 1001))
    x.refresh()
    db.rederive()
    x.fetch.pages[BLACK_URL] = xml("Boef", "Vroeger")
    x.refresh()
    stored_by_an_older_version(db, spot("Fout.500", "Boef", 500, age=400), spot("Vroeger", "Vroeger", 501, age=800),
                               spot("Kaal.502", "Piet", 502, age=400, subcats={"a": [1]}), spot("Goed.503", "Piet", 503, age=400))
    # Zoals 10.1 het achterliet: het hoogste nummer staat er, het laagste niet
    assert (db.runtime_get(db_mod.RULES_LOW), db.runtime_get(db_mod.RULES_KEY)) == (None, 1001)
    assert len(seen(db)) == 5
    again = DB(tmp_path / "s.db")
    assert again.catch_up() == 3 and seen(again) == ["Goed", "Goed.503"]
    assert (again.runtime_get(db_mod.RULES_LOW), again.runtime_get(db_mod.RULES_KEY)) == (500, 1001)
    # Daarna kijkt hij alleen nog buiten wat hij kent: een spot ertussen die alsnog zichtbaar werd, blijft zo
    again.conn().execute("UPDATE spots SET hidden = 0 WHERE artnum = 502")
    again.conn().commit()
    assert DB(tmp_path / "s.db").catch_up() == 0 and "Kaal.502" in seen(again)


def test_catch_up_on_a_database_without_spots_or_marks(tmp_path):
    """Een nieuwe installatie, en een database waar deze versie nog niets in opsloeg: niets te doen, en daarna telt wat
    deze versie zelf opslaat."""
    _, db = make(tmp_path)
    assert db.catch_up() == 0 and db.runtime_get(db_mod.RULES_KEY) is None
    db.add_spots([spot("Een", "Piet", 700), spot("Twee", "Piet", 650, age=3)], spotnet.genre_of)
    assert (db.runtime_get(db_mod.RULES_LOW), db.runtime_get(db_mod.RULES_KEY)) == (650, 700)
    assert db.catch_up() == 0 and len(seen(db)) == 2


# De tabel precies zoals 10.1b2 en ouder hem maakten, met de opmerking achter de laatste kolom. Niet via DROP COLUMN: dat
# gaat in oudere SQLite-versies (3.46, 3.50) mis op die opmerkingen, zie ook test_migration_from_9_3b4.
SPOT_KEYS_10_1B2 = """CREATE TABLE spot_keys (
    id          INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,         -- SHA-256 van de modulus (spotnet.key_fingerprint)
    spotter     TEXT NOT NULL,                -- spotter-ID zoals Spotweb en Spotnet het tonen (CRC32, kort)
    modulus     TEXT NOT NULL,                -- de publieke sleutel (base64); exponent is altijd 65537
    first       INTEGER NOT NULL DEFAULT 0,   -- oudste en nieuwste spot (tijdstempel)
    last        INTEGER NOT NULL DEFAULT 0,
    name        TEXT NOT NULL DEFAULT '',     -- afzender bij de nieuwste spot
    n           INTEGER NOT NULL DEFAULT 0,   -- aantal spots (via triggers)
    blocked     INTEGER NOT NULL DEFAULT 0    -- 0, of wanneer je deze spotter blokkeerde
)"""


def test_database_of_an_older_version_gets_the_lists_once(tmp_path):
    x, db = make(tmp_path, spot("Fout", "Boef", 1))
    c = db.conn()
    c.execute("CREATE TEMP TABLE old AS SELECT * FROM spot_keys")
    for table in ("ext_lists", "ext_keys", "spot_keys"):
        c.execute(f"DROP TABLE {table}")
    c.execute(SPOT_KEYS_10_1B2)
    cols = ", ".join(r[1] for r in c.execute("PRAGMA table_info(spot_keys)"))
    c.execute(f"INSERT INTO spot_keys({cols}) SELECT {cols} FROM temp.old")
    c.commit()
    c.close()
    db = DB(tmp_path / "s.db")
    assert db.conn().execute("SELECT COUNT(*) FROM ext_lists WHERE enabled = 1").fetchone()[0] == 2
    assert {"trusted", "listed"} <= {r[1] for r in db.conn().execute("PRAGMA table_info(spot_keys)")}
    x = ExtLists(db)
    x.fetch = Web()
    x._run(x._due)
    assert seen(db) == []
    # Uitgezet blijft uit, ook na opnieuw openen
    x.seen(off=True)
    db = DB(tmp_path / "s.db")
    assert db.conn().execute("SELECT COUNT(*) FROM ext_lists WHERE enabled = 1").fetchone()[0] == 0


# ---------- meenemen naar een ander apparaat ----------
def test_export_and_import_of_the_lists(tmp_path):
    x, db = make(tmp_path / "a", spot("A", "Boef", 1), spot("B", "Vriend", 2))
    mine = "https://lijst.example/een.xml"
    x.fetch.pages[mine] = xml("Piet")
    x.change(x.add("black", "Mijn lijst", mine), enabled=True)
    x.change(lid(x, "spotnet-white"), enabled=False)
    db.trust_key(fp("Vriend"))
    state = json.loads(json.dumps(extlists.export_state(db.conn())))
    _, new = make(tmp_path / "b", spot("B", "Vriend", 2))

    def rows(d):
        return [(r["builtin"] or r["name"], r["url"], r["enabled"]) for r in d.conn().execute("SELECT * FROM ext_lists ORDER BY id")]
    state["lists"] += [{"kind": "black", "name": "Fout", "url": "http://lijst.example/", "enabled": 1}, "rommel", {},
                       {"kind": "paars", "name": "x", "url": "https://lijst.example/p", "enabled": 1}]
    with new.conn() as c:
        extlists.import_state(c, state, extlists.export_state(c))
    # Een adres dat dit apparaat nog niet kent, komt uit een bestand: dat staat uit tot je het zelf aanzet
    assert rows(new) == [("spotnet-black", BLACK_URL, 1), ("spotnet-white", WHITE_URL, 0), ("Mijn lijst", mine, 0)]
    assert [k["name"] for k in new.trusted_keys()] == ["Vriend"]
    # Terug op hetzelfde apparaat: wat aan stond, blijft aan
    with db.conn() as c:
        here = extlists.export_state(c)
        c.execute("DELETE FROM ext_lists WHERE builtin = ''")
        extlists.import_state(c, state, here)
    assert rows(db)[-1] == ("Mijn lijst", mine, 1)
    for junk in (None, [], {"lists": 3, "trusted": "abc"}, {"lists": [None], "trusted": [None, 5, {}]}):
        with new.conn() as c:
            extlists.import_state(c, junk, extlists.export_state(c))
    assert len(rows(new)) == 3


# ---------- in de app ----------
@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "s.db"), data_dir=str(tmp_path), start_scheduler=False)
    app.state.db.add_spots([spot("Fout", "Boef", 1), spot("Goed", "Trouw", 2), spot("Kaal", "Piet", 3, subcats={"a": [1]})],
                           spotnet.genre_of)
    app.state.lists.fetch = Web()
    app.state.lists.WAIT = 30  # wacht tot het klaar is
    app.state.svc.spot_full = lambda m: spotnet.SpotFull()
    c = TestClient(app)
    c.app_ = app
    return c


def test_lists_in_the_api(client):
    def titles():
        return sorted(g["variants"][0]["title"] for g in client.get("/api/spots?group=false").json()["groups"])
    assert titles() == ["Fout", "Goed"]
    v = client.post("/api/lists/refresh").json()
    assert [x["name"] for x in v["lists"]] == ["Blacklist van Spotnet", "Whitelist van Spotnet"] and not v["busy"]
    assert titles() == ["Goed"]                       # het geheugen van de lijst is ook ververst
    black = v["lists"][0]["id"]
    d = client.get("/api/spot/Goed@x").json()
    assert d["white"] == ["Whitelist van Spotnet"] and d["spotter_trusted"] is False
    assert client.get("/api/spot/Fout@x").json()["white"] == []
    en = client.get("/api/lists", headers={"Accept-Language": "en"}).json()
    assert en["lists"][0]["name"] in ("Spotnet blacklist", "Blacklist van Spotnet")
    # Vertrouwen en weer niet
    assert client.post("/api/trusted", json={"fingerprint": fp("Boef")}).json()["changed"] == 1
    assert titles() == ["Fout", "Goed"] and client.get("/api/spot/Fout@x").json()["spotter_trusted"] is True
    assert client.get("/api/lists").json()["trusted"][0]["name"] == "Boef"
    assert client.post("/api/untrust", json={"fingerprint": fp("Boef")}).json()["changed"] == 1 and titles() == ["Goed"]
    for bad in ("0" * 64, "rommel"):
        assert client.post("/api/trusted", json={"fingerprint": bad}).status_code == 404
    # Uitzetten, wie erop staat, en de fouten
    assert client.get(f"/api/lists/{black}/spotters").json()["items"][0]["name"] == "Boef"
    assert client.get("/api/lists/99/spotters").status_code == 404
    assert client.post(f"/api/lists/{black}", json={"enabled": False}).json()["lists"][0]["enabled"] is False
    assert titles() == ["Fout", "Goed"]
    r = client.post("/api/lists", json={"kind": "black", "name": "x", "url": "http://x.example"})
    assert r.status_code == 400 and "https://" in r.json()["detail"]
    assert client.delete(f"/api/lists/{black}").status_code == 400
    assert client.post("/api/lists/99", json={"enabled": True}).status_code == 400
    h = client.get("/api/blocked").json()["hidden"]
    assert (h["lists"], h["bare"]) == (0, 1)


def test_the_notice_comes_once_and_can_switch_off(client):
    assert client.get("/api/status").json()["lists_notice"] is True
    client.post("/api/lists/refresh")
    v = client.post("/api/lists/notice", json={"off": True}).json()
    assert [x["enabled"] for x in v["lists"]] == [False, False]
    assert client.get("/api/status").json()["lists_notice"] is False
    assert client.app_.state.db.hidden_counts()["lists"] == 0
    # Aanzetten kan daarna gewoon, zonder nieuwe melding
    client.post(f"/api/lists/{v['lists'][0]['id']}", json={"enabled": True})
    assert client.get("/api/status").json()["lists_notice"] is False
    assert client.app_.state.db.hidden_counts()["lists"] == 1


def test_not_for_other_websites(client):
    for path in ("/api/lists", "/api/lists/refresh", "/api/lists/notice", "/api/trusted", "/api/untrust"):
        r = client.post(path, json={}, headers={"Origin": "https://kwaad.example", "Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403, path


def test_the_demo_fetches_nothing(tmp_path):
    app = create_app(db_path=str(tmp_path / "d.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    web = app.state.lists.fetch = Web()
    app.state.lists.WAIT = 30
    c = TestClient(app)
    assert c.get("/api/status").json()["lists_notice"] is False
    v = c.post("/api/lists/refresh").json()
    assert v["demo"] and web.asked == [] and "demo" in v["lists"][0]["error"]
