"""Sinds 10.0b3: grenzen en gelijktijdigheid.

Bij elk punt dat in 10.0b3 robuuster is gemaakt hoort hier een test: grenzen aan wat een server of een bericht mag
vragen (tijd, lengte, grootte), en plekken waar twee dingen tegelijk gebeuren (twee keer starten, een verbinding die
wegvalt terwijl een andere nog bezig is, een cache die geleegd wordt terwijl iemand hem leest)."""
import os
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spotapp import db as dbmod
from spotapp import descindex, nntp, releases, service, signing, spotnet
from spotapp.app import create_app
from spotapp.db import DB, SearchError, Watch
from spotapp.nntp import NNTPError
from spotapp.service import NNTPPool, SpotService

sys.path.insert(0, str(Path(__file__).parent))
from test_security import Wire  # noqa: E402

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
SLOW_SQL = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 2000000000) SELECT count(*) FROM c"


# ---------- antwoorden van de Usenet-server ----------
def _drip(w: Wire, lines: int, pause: float, line: bytes = b"0123456789\r\n"):
    """De server stuurt een bericht regel voor regel, met een pauze ertussen."""
    def run():
        try:
            w.server.sendall(b"222 0 <a@b>\r\n")
            for _ in range(lines):
                time.sleep(pause)
                w.server.sendall(line)
            w.server.sendall(b".\r\n")
        except OSError:
            pass  # de app heeft de verbinding verbroken: dat is hier juist de bedoeling
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_an_answer_that_only_trickles_in_is_given_up(monkeypatch):
    monkeypatch.setattr(nntp, "SLOW_AFTER", 0.3)
    monkeypatch.setattr(nntp, "MIN_SPEED", 100_000)
    w = Wire()
    t = _drip(w, 400, 0.02)
    started = time.monotonic()
    with pytest.raises(NNTPError, match="te traag") as e:
        w.n.body("a@b")
    assert e.value.code == 0 and time.monotonic() - started < 5   # code 0: de verbinding is niet meer bruikbaar
    assert w.n.sock is None or w.n.sock.fileno() == -1          # en hij is ook echt dicht
    w.server.close()
    t.join(15)


def test_a_slow_but_steady_answer_is_fine(monkeypatch):
    """Langer dan de grens, maar er komt genoeg binnen: dan gewoon doorgaan (een grote reeks koppen duurt even)."""
    monkeypatch.setattr(nntp, "SLOW_AFTER", 0.3)
    monkeypatch.setattr(nntp, "MIN_SPEED", 200)
    w = Wire()
    t = _drip(w, 40, 0.02, b"x" * 400 + b"\r\n")   # ruim 0,8 s, zo'n 20.000 bytes per seconde
    started = time.monotonic()
    out = w.n.body("a@b")
    assert len(out) == 40 and time.monotonic() - started > 0.4
    t.join(15)
    # Daarna werkt de verbinding gewoon verder, en het volgende antwoord krijgt weer zijn eigen tijd
    w.reply(b"222 0 <c@d>\r\nklaar\r\n.\r\n")
    assert w.n.body("c@d") == [b"klaar"]


def test_what_the_server_says_never_becomes_a_wall_of_text():
    w = Wire()
    w.reply(b"481 " + b"geweigerd " * 20000 + b"\r\n")
    with pytest.raises(NNTPError) as e:
        w.n.body("a@b")
    assert e.value.code == 481 and len(str(e.value)) < 1000 and "geweigerd" in str(e.value)
    assert len(str(NNTPError(0, "x" * 100000))) < 1000


def test_group_answer_without_numbers():
    for answer in (b"211 free.pt\r\n", b"211 veel weinig meer free.pt\r\n", b"211\r\n", b"211 1 2\r\n"):
        w = Wire()
        w.reply(answer)
        with pytest.raises(NNTPError, match="Onverwacht antwoord") as e:
            w.n.group("free.pt")
        assert e.value.code == 0, answer
    w = Wire()
    w.reply(b"211 30 11 40 free.pt\r\n")
    assert w.n.group("free.pt") == (30, 11, 40)


def test_overview_line_far_longer_than_any_message():
    ok = "1\tTitel\tP <a@b>\tThu, 01 Jan 2026 00:00:00 +0000\t<m1@spot.net>\t\t100\t1"
    assert nntp._overview(ok.encode()) is not None
    long = ok.replace("Titel", "T" * (nntp.MAX_OVERVIEW + 1))
    assert nntp._overview(long.encode()) is None


def test_overview_drops_a_line_that_is_far_too_long(monkeypatch):
    """Een regel die langer is dan MAX_LINE valt uit een overzicht weg; de regels eromheen komen gewoon binnen en de
    verbinding blijft bruikbaar. In een bericht zelf blijft zo'n regel een fout (zie test_security.py)."""
    monkeypatch.setattr(nntp, "MAX_LINE", 1000)
    line = lambda num: f"{num}\tTitel {num}\tP <a@b>\tThu, 01 Jan 2026 00:00:00 +0000\t<m{num}@spot.net>\t\t100\t1\r\n".encode()
    w = Wire()
    # 5000 tekens zonder regeleinde (vijf keer lezen), en één die precies één teken te lang is
    w.reply(b"224 overview\r\n" + line(1) + b"2\t" + b"x" * 5000 + b"\r\n" + line(3) + b"y" * 999 + b"\r\n"
            + line(4) + b".\r\n" + b"211 3 1 4 free.pt\r\n")
    assert [h["num"] for h in w.n.xover(1, 4)] == [1, 3, 4]
    assert w.n.group("free.pt") == (3, 1, 4)        # het volgende antwoord wordt gewoon gelezen
    # Eén kop van een reeks berichten (XHDR), en losse nummers achter elkaar: net zo
    w.reply(b"221 header\r\n1 <a@b>\r\n2 " + b"x" * 3000 + b"\r\n3 <c@d>\r\n.\r\n")
    assert w.n.xhdr("References", 1, 3) == [(1, "<a@b>"), (3, "<c@d>")]
    w.reply(b"224 overview\r\n" + line(7) + b".\r\n224 overview\r\n8\t" + b"x" * 3000 + b"\r\n.\r\n224 overview\r\n"
            + line(9) + b".\r\n")
    assert [h and h["num"] for h in w.n.xover_each([7, 8, 9])] == [7, None, 9]
    # Het geheel houdt zijn grens: ook wat wegvalt telt mee voor de grootte van het antwoord
    monkeypatch.setattr(nntp, "MAX_ARTICLE", 20000)
    w = Wire()
    w.reply(b"224 overview\r\n" + (b"x" * 3000 + b"\r\n") * 10 + b".\r\n")
    with pytest.raises(NNTPError, match="Te groot antwoord"):
        w.n.xover_each([1])
    # ...en breekt de verbinding midden in zo'n regel af, dan is dat een gewone verbroken verbinding
    w = Wire()
    w.reply(b"224 overview\r\n" + b"x" * 2500)
    w.server.shutdown(socket.SHUT_WR)
    with pytest.raises(NNTPError, match="Verbinding verbroken"):
        w.n.xover(1, 10)


# ---------- sleutels en koppen ----------
def test_oversized_keys_and_headers_cost_no_time():
    started = time.monotonic()
    huge = (1 << 40000) + 12345
    assert signing.verify(huge, 65537, b"tekst", b"\x01" * 5000) is False
    normal = (1 << 383) | 0xA11CE
    assert signing.verify(normal, huge, b"tekst", b"\x01" * 48) is False
    assert signing.verify(normal, 1, b"tekst", b"\x01" * 48) is False
    long = "=?utf-8?q?" + "=41" * 20000 + "?="
    assert spotnet.decode_mime(long) == long
    date, mid = "Thu, 01 Jan 2026 00:00:00 +0000", "<m1@spot.net>"
    from_ = "P <k@17a09d07z00.1000.1.1700000000.0.S>"
    assert spotnet.parse_xover_header(long, from_, date, mid) is None
    assert spotnet.parse_xover_header("Titel", "P <" + "k" * 9000 + "@17a09d07z00.1000.1.1.0.S>", date, mid) is None
    assert spotnet.parse_withdrawal(long, from_, date, mid) is None
    assert spotnet.check_header(long, from_, mid) == (b"", spotnet.SIG_UNKNOWN)
    assert spotnet.parse_xover_header("Titel", from_, date, mid) is not None   # een gewone kop blijft een spot
    assert time.monotonic() - started < 2


def test_an_unusable_date_counts_as_no_date(monkeypatch):
    """De datum uit een kop wordt een tijdstempel, of 0 als hij onbruikbaar is: niet te lezen, buiten wat de app als
    tijdstempel bewaart, of iets wat de computer niet kan omrekenen. Een spot en een intrekbericht houden dan de datum
    uit hun eigen kop."""
    from test_withdraw import NOW, date, hashcash_mid, withdrawal_from
    good = "Thu, 01 Jan 2026 00:00:00 +0000"
    assert spotnet.parse_date(good) == 1767225600
    odd = ("", "geen datum", "Wed, 23 Sep D026 10:00:00 +0200", "Thu, 01 Jan 1969 00:00:00 +0000",
           "Thu, 01 Jan 1969 00:00:00", "Sat, 01 Jan 3001 00:00:00", "Fri, 31 Dec 9999 23:59:59 +0000")
    for value in odd:
        assert spotnet.parse_date(value) == 0, value
    from_, mid = "P <k@17a09d07z00.1000.1.1700000000.0.S>", "<m1@spot.net>"
    title = "DISPOSE oud9@spot.net - Een Film 2026 1080p"
    gone = (title, withdrawal_from("Bart", "bart", title, NOW))

    def stamps(value: str) -> tuple[int, int]:
        w = spotnet.parse_withdrawal(*gone, value, f"<{hashcash_mid('oud9')}>")
        assert w.spotter != ""   # de handtekening hangt niet van de datum af
        return spotnet.parse_xover_header("Titel", from_, value, mid).stamp, w.stamp
    assert stamps(good) == (1767225600, 1767225600) and stamps(date(NOW)) == (NOW, NOW)
    for value in odd:
        assert stamps(value) == (1700000000, NOW), value

    class Refuses:
        def timestamp(self):
            raise OSError(22, "Invalid argument")
    monkeypatch.setattr(spotnet, "parsedate_to_datetime", lambda value: Refuses())
    assert spotnet.parse_date(good) == 0 and stamps(good) == (1700000000, NOW)


def test_withdrawal_with_an_oversized_key_is_not_checked(monkeypatch):
    """Een intrekbericht met een eigen sleutel van een onbruikbare grootte: er wordt niets nagerekend, en het
    bericht voert niets uit. Met een gewone sleutel wordt de handtekening wel nagekeken."""
    from test_withdraw import NOW, date, hashcash_mid, withdrawal_from
    title = "DISPOSE oud9@spot.net - Een Film 2026 1080p"
    mid = hashcash_mid("oud9")
    huge = ((1 << 7999) | 12345).to_bytes(1000, "big")
    frm = f"Bart <{signing.special_b64(huge)}@12a01.999.10.{NOW}.1.NL.{signing.special_b64(bytes([1]) * 1000)}>"
    assert len(frm) < spotnet.MAX_HEADER
    calls, real = [], signing.verify
    monkeypatch.setattr(signing, "verify", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    w = spotnet.parse_withdrawal(title, frm, date(NOW), f"<{mid}>")
    assert w is not None and w.spotter == "" and w.target == "oud9@spot.net" and calls == []
    ok = spotnet.parse_withdrawal(title, withdrawal_from("Bart", "bart", title, NOW), date(NOW), f"<{mid}>")
    assert ok.spotter != "" and calls == [1]


# ---------- zoeken ----------
def test_watch_stops_a_statement_that_takes_too_long():
    c = sqlite3.connect(":memory:", check_same_thread=False)
    started = time.monotonic()
    with pytest.raises(sqlite3.OperationalError), Watch(c, 0.2) as watch:
        c.execute(SLOW_SQL).fetchall()
    assert watch.hit and time.monotonic() - started < 10
    # Daarna doet de verbinding het gewoon, en een opdracht die op tijd klaar is merkt er niets van
    with Watch(c, 5) as watch:
        assert c.execute("SELECT 1").fetchone() == (1,)
    assert not watch.hit
    time.sleep(0.05)
    assert c.execute("SELECT 2").fetchone() == (2,)


def test_search_has_a_maximum_number_of_words(tmp_path):
    assert dbmod.search_terms("Een een EEN twee -drie") == (["Een", "twee"], ["drie"])   # elk woord één keer
    dbmod.check_search(" ".join(f"w{i}" for i in range(dbmod.MAX_SEARCH_TERMS)))
    with pytest.raises(SearchError) as e:
        dbmod.check_search(" ".join(f"w{i}" for i in range(dbmod.MAX_SEARCH_TERMS + 1)))
    assert not e.value.slow and e.value.values == {"n": dbmod.MAX_SEARCH_TERMS}
    with pytest.raises(SearchError):       # steeds hetzelfde woord telt ook: het is even veel werk om te lezen
        dbmod.check_search("woord " * (dbmod.MAX_SEARCH_TERMS + 1))
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    many = "+".join(f"w{i}" for i in range(dbmod.MAX_SEARCH_TERMS + 1))
    r = c.get("/api/spots?q=" + many)
    assert r.status_code == 400 and "Te veel zoekwoorden" in r.json()["detail"] and str(dbmod.MAX_SEARCH_TERMS) in r.json()["detail"]
    r = c.get("/api/spots?q=" + many, headers={"Accept-Language": "en"})
    assert r.status_code == 400 and "Too many search words" in r.json()["detail"]
    assert c.get("/api/spots?q=een+gewone+zoekopdracht").status_code == 200
    assert c.get("/api/status").status_code == 200       # Mijn filters met zo'n zoekopdracht breken de status niet
    assert c.post("/api/settings", json={"newznab_enabled": True}).status_code == 200
    key = c.get("/api/newznab").json()["key"]
    r = c.get("/newznab/api", params={"t": "search", "apikey": key, "q": many.replace("+", " ")})
    assert r.status_code == 200 and "<error" in r.text and "Too many search words" in r.text


def test_search_that_takes_too_long_is_stopped_with_a_message(tmp_path, monkeypatch):
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    db = app.state.db
    real = DB._search

    def slow(self, *args, **kwargs):
        self.conn().execute(SLOW_SQL).fetchall()
        return real(self, *args, **kwargs)
    monkeypatch.setattr(DB, "_search", slow)
    monkeypatch.setattr(dbmod, "SEARCH_SECONDS", 0.3)
    started = time.monotonic()
    with pytest.raises(SearchError) as e:
        db.query_spots(q="avatar")
    assert e.value.slow and time.monotonic() - started < 10
    r = c.get("/api/spots?q=avatar")
    assert r.status_code == 400 and "duurt te lang" in r.json()["detail"]
    assert c.post("/api/settings", json={"newznab_enabled": True}).status_code == 200
    key = c.get("/api/newznab").json()["key"]
    r = c.get("/newznab/api", params={"t": "search", "apikey": key, "q": "avatar"})
    assert "<error" in r.text and "took too long" in r.text
    # Zonder zoekwoorden is er geen tijdsgrens (de lijst en sorteren mogen op een trage schijf even duren)
    monkeypatch.setattr(DB, "_search", real)
    monkeypatch.setattr(dbmod, "SEARCH_SECONDS", 0.0001)
    assert c.get("/api/spots").status_code == 200 and c.get("/api/spots?sort=title").status_code == 200
    monkeypatch.setattr(dbmod, "SEARCH_SECONDS", 30)
    assert c.get("/api/spots?q=avatar").status_code == 200      # en daarna werkt zoeken gewoon weer


# ---------- twee dingen tegelijk ----------
class _Process:
    """Een nagemaakt ophaalproces: starten duurt even, daarna 'loopt' het."""
    started: list = []

    def __init__(self, **kwargs):
        self.alive = False

    def start(self):
        time.sleep(0.05)
        _Process.started.append(self)
        self.alive = True

    def is_alive(self):
        return self.alive


class _Context:
    Process = _Process

    def Event(self):
        return threading.Event()


def test_fetching_started_from_three_sides_starts_once(tmp_path):
    """De knop Vernieuwen, Opslaan bij Instellingen en de planner tegelijk: er start precies één ophaalproces."""
    svc = SpotService(DB(tmp_path / "s.db"), tmp_path / "c")
    svc._ctx = _Context()
    for _ in range(5):
        _Process.started.clear()
        svc._proc = None
        go, out = threading.Barrier(8), []

        def press(go=go, out=out):
            go.wait()
            out.append(svc.start_sync())
        threads = [threading.Thread(target=press) for _ in range(8)]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        assert sorted(out) == [False] * 7 + [True] and len(_Process.started) == 1


class _Conn:
    def __init__(self):
        self.closed = 0

    def connect(self):
        return self

    def close(self):
        self.closed += 1


def test_pool_drops_a_connection_after_an_unexpected_error():
    made = []

    def factory():
        made.append(_Conn())
        return made[-1]
    pool = NNTPPool(factory, size=2)
    assert pool.run(lambda n: "ok") == "ok" and len(pool._idle) == 1

    def boom(n):
        raise RuntimeError("iets waar de code niet op rekende")
    with pytest.raises(RuntimeError):
        pool.run(boom)
    assert pool._idle == [] and made[0].closed == 1          # niet bewaard en niet open gelaten
    with pytest.raises(KeyboardInterrupt):                    # ook als de app wordt gestopt
        pool.run(lambda n: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert pool._idle == [] and [c.closed for c in made] == [1, 1]
    # Een gewone melding van de server (bericht bestaat niet) houdt de verbinding, zoals altijd
    with pytest.raises(NNTPError):
        pool.run(lambda n: (_ for _ in ()).throw(NNTPError(430, "no such article")))
    assert len(pool._idle) == 1 and made[2].closed == 0
    assert pool._sem.acquire(blocking=False) and pool._sem.acquire(blocking=False)   # beide plekken zijn weer vrij


def test_description_fetch_waits_for_every_connection_before_reporting():
    """Geeft de ene verbinding een fout terwijl de andere nog leest, dan komt die fout pas naar boven als de andere
    klaar is: de rest van de code ruimt daarna de verbindingen op."""
    busy, done = threading.Event(), []

    class Conn:
        def __init__(self, i):
            self.i, self.closed = i, False

        def connect(self):
            return self

        def heads(self, mids):
            if self.i == 0:
                busy.wait(10)
                raise OSError("verbinding weg")
            busy.set()
            time.sleep(0.3)
            done.append(self.i)
            return [(1, None)] * len(mids)

        def close(self):
            self.closed = True
    made = []

    def factory():
        made.append(Conn(len(made)))
        return made[-1]
    conns = descindex._Connections(factory, 2)
    try:
        with pytest.raises(OSError):
            conns.heads(["a@x", "b@x", "c@x", "d@x"])
        assert done == [1]                                   # de tweede was klaar vóór de fout naar boven kwam
        assert made[0].closed and conns.conns[0] is None and conns.conns[1] is made[1] and not made[1].closed
    finally:
        conns.shutdown()


def test_description_worker_survives_an_unexpected_error(tmp_path, monkeypatch):
    DB(tmp_path / "s.db")
    w = descindex.Worker(str(tmp_path / "s.db"), str(tmp_path / "desc.db"))
    monkeypatch.setattr(descindex, "UNEXPECTED_WAIT", 0.01)
    calls, closed = [], []

    class Conns:
        def close(self):
            closed.append(1)

        def shutdown(self):
            pass
    w.conns = Conns()

    def step():
        calls.append(1)
        if len(calls) <= 2:
            raise ZeroDivisionError("waar step() niet op rekende")
        if len(calls) == 3:
            assert w.state == "error" and "ZeroDivisionError" in w.error and "Onverwachte fout" in w.error
        w.stop.set()
        return 0.0
    monkeypatch.setattr(w, "step", step)
    t = threading.Thread(target=w.run, daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive() and len(calls) == 3 and closed == [1, 1]   # twee fouten, daarna gewoon verder


def test_reading_the_cache_while_it_is_emptied(tmp_path):
    """De status (elke paar seconden, voor elk open tabblad) terwijl iets anders de bewaarde uitkomsten leegt."""
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    stop, errors = threading.Event(), []

    def read():
        c = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
        while not stop.is_set():
            for path in ("/api/status", "/api/spots?limit=50", "/api/filters/options"):
                r = c.get(path)
                if r.status_code != 200:
                    errors.append((path, r.status_code, r.text[:200]))

    def change():
        c = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50001))
        flip = False
        while not stop.is_set():
            flip = not flip
            r = c.post("/api/settings", json={"hide_erotiek": flip})
            if r.status_code != 200:
                errors.append(("settings", r.status_code, r.text[:200]))
    threads = [threading.Thread(target=read) for _ in range(3)] + [threading.Thread(target=change)]
    [t.start() for t in threads]
    time.sleep(1.5)
    stop.set()
    [t.join(30) for t in threads]
    assert errors == []


def test_status_counts_the_spots_once(tmp_path, monkeypatch):
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    c = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    assert c.get("/api/status").status_code == 200
    asked = []
    real = DB.category_counts
    monkeypatch.setattr(DB, "category_counts", lambda self, *a, **k: (asked.append(1), real(self, *a, **k))[1])
    out = c.get("/api/status").json()
    assert out["total"] > 0 and len(asked) == 1


def test_measuring_points_have_a_maximum(tmp_path, monkeypatch):
    """De meetpunten waarmee de app reacties snel terugvindt (artikelnummer en datum) groeien niet onbeperkt: bij
    het maximum blijft om en om één staan, zodat het een goede steekproef van de hele groep blijft."""
    monkeypatch.setattr(service, "MAX_MARKS", 100)
    svc = SpotService(DB(tmp_path / "s.db"), tmp_path / "c")

    class Conn:
        def xover(self, lo, hi):
            return [{"num": lo, "date": "Thu, 01 Jan 2026 00:00:00 +0000"}]
    for num in range(1, 1001):
        assert svc._probe(Conn(), num * 50, 10 ** 9) is not None
    marks = svc._marks
    assert 50 <= len(marks) <= 100 and marks == sorted(marks)
    assert marks[0][0] < 5000 and marks[-1][0] > 45000      # nog steeds van voor tot achter in de groep


def test_title_full_of_spaces_is_read_as_fast_as_one_full_of_letters():
    """Een titel van duizenden spaties kost niet wezenlijk meer dan een even lange van letters. Een verhouding en
    geen vaste tijd: zo zegt de test hetzelfde op een snelle en op een trage computer."""
    def best(title: str) -> float:
        times = []
        for _ in range(5):
            t0 = time.perf_counter()
            releases.parse_release(title)
            times.append(time.perf_counter() - t0)
        return min(times)
    spaces, letters = "Artiest - Album" + " " * 8000 + "Live", "Artiest - Album" + "x" * 8000 + "Live"
    assert best(spaces) < best(letters) * 6 + 0.005
    assert releases.parse_release(spaces).name == "Artiest - Album Live"


# ---------- verbindingen met de database ----------
def test_connection_closes_when_its_thread_ends(tmp_path):
    db = DB(tmp_path / "s.db")
    seen = []

    def work():
        c = db.conn()
        assert c.execute("SELECT 1").fetchone()[0] == 1 and db.conn() is c
        seen.append(c)
    t = threading.Thread(target=work)
    t.start()
    t.join(20)
    with pytest.raises(sqlite3.ProgrammingError):   # gesloten zodra de draad eindigde, niet pas bij het opruimen
        seen[0].execute("SELECT 1")
    assert db.conn().execute("SELECT 1").fetchone()[0] == 1 and db.conn() is not seen[0]


def test_connection_settings_and_closing_by_hand(tmp_path):
    db = DB(tmp_path / "s.db")
    c = db.conn()
    assert c.execute("PRAGMA cache_size").fetchone()[0] == -(dbmod.CACHE_MB << 10) == -16384
    assert c.execute("PRAGMA mmap_size").fetchone()[0] > 1 << 30      # meer dan de 512 MB van vroeger
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    bulk = DB(tmp_path / "s.db", cache_mb=dbmod.CACHE_MB_BULK)
    assert bulk.conn().execute("PRAGMA cache_size").fetchone()[0] == -65536
    bulk.close()
    bulk.close()                                                       # twee keer mag
    db.close()
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")
    assert db.conn() is not c and db.conn().execute("SELECT count(*) FROM spots").fetchone()[0] == 0
