"""Sinds 9.6.2: de stand van het ophalen als de server even niet gelijk loopt.

Een Usenet-server meldt soms een lager nieuwste bericht dan even daarvoor, of meldt al een nieuwste bericht terwijl hij
de berichten zelf nog niet geeft. Tot 9.6.1 liep de app in het eerste geval de hele geschiedenis opnieuw na, en sloeg
hij in het tweede geval die spots voorgoed over. Nu gaat hij verder waar de server is, loopt hij de laatste nummers elke
ronde nog eens na, en telt een spot die zo alsnog binnenkomt gewoon als nieuw."""
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from spotapp.app import create_app
from spotapp.db import DB, LATE_KEY, LATE_MAX
from spotapp import service as service_mod
from spotapp.service import RECHECK, UNSURE_KEY, UNSURE_ROUNDS, UNSURE_SECONDS, SpotService

sys.path.insert(0, str(Path(__file__).parent))
from fake_nntp import FakeNNTPServer  # noqa: E402

GROUP = "free.pt"
LOW = GROUP + ":low"


def entry(i: int, mid: str | None = None, minutes_ago: int | None = None) -> dict:
    """Spot nummer i. Oneven nummers zijn afleveringen van een serie, even nummers films."""
    t = time.gmtime(time.time() - (1000 - i if minutes_ago is None else minutes_ago) * 60)
    title = f"De.Dijk.S01E{i:02d}.1080p" if i % 2 else f"Film.Nummer.{i}.2020.1080p"
    return {"num": i, "subject": title, "from": f"P <k@17a09d07z0{i % 2}.1000.1.1700000000.0.S>",
            "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", t), "mid": mid or f"m{i}@spot.net"}


def server(n: int) -> FakeNNTPServer:
    return FakeNNTPServer(GROUP, [entry(i) for i in range(1, n + 1)], {}, {})


def service(tmp_path, srv) -> tuple[SpotService, DB]:
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim"})
    return SpotService(db, tmp_path / "cache"), db


def xovers(srv, since: int) -> list[str]:
    return [c for c in srv.commands[since:] if c.startswith("XOVER") and "-" in c and
            c.split()[1].split("-")[0] != c.split()[1].split("-")[1]]


# ---------- de server meldt een lager nieuwste bericht ----------

def test_server_steps_back_without_fetching_all_history_again(tmp_path, caplog):
    srv = server(60)
    try:
        svc, db = service(tmp_path, srv)
        assert svc.sync(chunk=10) == 60
        assert (db.get_last(GROUP), db.get_last(LOW)) == (60, 1)
        held = srv.overview[-5:]
        del srv.overview[-5:]  # de server meldt nu 55 als nieuwste bericht
        at = len(srv.commands)
        with caplog.at_level("WARNING"):
            assert svc.sync(chunk=10) == 0
        assert not svc.status.error
        assert (db.get_last(GROUP), db.get_last(LOW)) == (55, 1)  # verder waar de server is, geschiedenis blijft
        assert xovers(srv, at) == ["XOVER 1-55"]  # alleen de laatste nummers nog eens, niet alles in porties van 10
        assert "het ophalen stond al op 60" in caplog.text
        # De server is weer bij, met twee nieuwe spots erbij
        srv.overview += held + [entry(61), entry(62)]
        assert svc.sync(chunk=10) == 2
        assert db.count() == 62 and db.get_last(GROUP) == 62
    finally:
        srv.close()


def test_another_server_still_starts_over(tmp_path):
    """Een stand die hoger is dan het nieuwste bericht, op een server die onder onze nummers andere berichten heeft:
    dat is een andere server. Dan begint het ophalen daar opnieuw, zoals voorheen."""
    srv = server(60)
    other = FakeNNTPServer(GROUP, [entry(i, mid=f"ander{i}@spot.net") for i in range(1, 41)], {}, {})
    try:
        svc, db = service(tmp_path, srv)
        assert svc.sync(chunk=10) == 60
        db.save_settings({"nntp_port": other.port})
        assert svc.sync(chunk=10) == 40
        assert db.count() == 100 and (db.get_last(GROUP), db.get_last(LOW)) == (40, 1)
    finally:
        srv.close()
        other.close()


# ---------- de server meldt een lager nieuwste bericht en geeft de controleberichten niet (sinds 9.6.4) ----------

def step_back_without_answers(tmp_path):
    """60 spots opgehaald; daarna meldt de server 55 als nieuwste en geeft hij 36 t/m 55 (nog) niet: precies de twintig
    nieuwste die wij onder zijn nieuwste bericht kennen."""
    srv = server(60)
    svc, db = service(tmp_path, srv)
    assert svc.sync(chunk=10) == 60
    held = srv.overview[-5:]
    del srv.overview[-5:]
    srv.withheld = set(range(36, 56))
    return srv, svc, db, held


def test_no_answer_on_the_check_waits_for_the_next_round(tmp_path, caplog):
    srv, svc, db, held = step_back_without_answers(tmp_path)
    try:
        at = len(srv.commands)
        with caplog.at_level("WARNING"):
            assert svc.sync(chunk=10) == 0
        assert not svc.status.error and "loopt even achter" in svc.status.msg[0]
        assert (db.get_last(GROUP), db.get_last(LOW)) == (60, 1)   # niets teruggezet, niets opnieuw
        assert xovers(srv, at) == [] and db.count() == 60
        assert "de volgende ronde opnieuw" in caplog.text
        assert db.runtime_get(UNSURE_KEY)["rounds"] == 1
        assert svc.sync(chunk=10) == 0
        assert db.runtime_get(UNSURE_KEY)["rounds"] == 2 and db.get_last(LOW) == 1
        # De server geeft de berichten weer: dezelfde server, dus verder waar hij is
        srv.withheld = set()
        assert svc.sync(chunk=10) == 0
        assert (db.get_last(GROUP), db.get_last(LOW)) == (55, 1) and not db.runtime_get(UNSURE_KEY)
        srv.overview += held + [entry(61)]
        assert svc.sync(chunk=10) == 1 and db.count() == 61
    finally:
        srv.close()


def test_an_older_spot_answers_the_check(tmp_path, monkeypatch):
    """Naast de nieuwste spots vraagt de controle ook een paar veel lagere nummers. Die houdt een server die
    achterloopt niet achter: dan is meteen duidelijk dat het dezelfde server is."""
    monkeypatch.setattr(service_mod, "CHECK_BACK", (30,))
    srv, svc, db, _ = step_back_without_answers(tmp_path)
    try:
        at = len(srv.commands)
        assert svc.sync(chunk=10) == 0
        assert (db.get_last(GROUP), db.get_last(LOW)) == (55, 1) and not db.runtime_get(UNSURE_KEY)
        asked = {c.split()[1] for c in srv.commands[at:] if c.startswith("XOVER")}
        assert {"55-55", "36-36", "25-25", "24-24"} <= asked
    finally:
        srv.close()


def test_after_enough_rounds_without_an_answer_it_starts_over(tmp_path):
    """Blijft het antwoord uit, dan begint het ophalen na een paar rondes toch opnieuw: op een echt andere server
    waar onder onze nummers niets staat, zou er anders nooit meer iets nieuws komen."""
    srv, svc, db, _ = step_back_without_answers(tmp_path)
    try:
        for n in range(1, UNSURE_ROUNDS):
            assert svc.sync(chunk=10) == 0
            assert db.runtime_get(UNSURE_KEY)["rounds"] == n and db.get_last(GROUP) == 60
        assert svc.sync(chunk=10) == 0          # genoeg rondes, maar nog geen uur
        assert db.get_last(GROUP) == 60
        state = db.runtime_get(UNSURE_KEY)
        db.runtime_set(UNSURE_KEY, {**state, "since": state["since"] - UNSURE_SECONDS})
        svc.sync(chunk=10)
        assert db.get_last(GROUP) == 55 and db.get_last(LOW) < 56   # opnieuw begonnen vanaf het nieuwste bericht
        assert not db.runtime_get(UNSURE_KEY)
    finally:
        srv.close()


def test_a_broken_counter_does_not_stop_the_fetch(tmp_path):
    srv, svc, db, _ = step_back_without_answers(tmp_path)
    try:
        for junk in ("x", {"since": "gisteren", "rounds": 99}, {"since": int(time.time()) + 10 ** 6, "rounds": 99}, [1]):
            db.runtime_set(UNSURE_KEY, junk)
            assert svc.sync(chunk=10) == 0 and not svc.status.error
            assert db.runtime_get(UNSURE_KEY)["rounds"] == 1 and db.get_last(GROUP) == 60
    finally:
        srv.close()


# ---------- de server meldt een bericht al, maar geeft het nog niet ----------

def test_spots_the_server_gave_later_still_come_in(tmp_path, caplog):
    srv = server(30)
    try:
        svc, db = service(tmp_path, srv)
        assert svc.sync(chunk=10) == 30
        srv.overview += [entry(31), entry(32), entry(33)]
        srv.withheld = {31, 32, 33}  # GROUP telt ze al mee, XOVER geeft ze nog niet
        assert svc.sync(chunk=10) == 0
        assert db.count() == 30 and db.get_last(GROUP) == 33
        # Ook als de server daarna niets nieuws meldt: de laatste nummers gaan elke ronde nog eens langs
        srv.withheld = {33}
        with caplog.at_level("INFO"):
            assert svc.sync(chunk=10) == 2
        assert "2 spots alsnog opgehaald" in caplog.text
        srv.withheld = set()
        srv.overview.append(entry(34))
        assert svc.sync(chunk=10) == 2  # de laatste laatkomer en de nieuwe
        assert db.count() == 34 and db.get_last(GROUP) == 34
        assert svc.sync(chunk=10) == 0  # en daarna niets dubbel
        assert db.count() == 34
    finally:
        srv.close()


def test_recheck_covers_the_last_numbers_only(tmp_path):
    """Elke ronde één keer de laatste RECHECK nummers, niet meer."""
    srv = server(RECHECK + 40)
    try:
        svc, db = service(tmp_path, srv)
        svc.sync()
        at = len(srv.commands)
        svc.sync()
        assert xovers(srv, at) == [f"XOVER 41-{RECHECK + 40}"]
    finally:
        srv.close()


# ---------- een laatkomer is ook nieuw ----------

def open_app(tmp_path, svc) -> TestClient:
    """De app zoals na (opnieuw) starten, in de browser op de pc zelf."""
    return TestClient(create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), service=svc,
                                 start_scheduler=False), base_url="http://127.0.0.1:8765")


def new_total(client) -> int:
    return sum(client.get("/api/status").json()["new_counts"].values())


def test_late_spot_counts_as_new(tmp_path):
    """Nummer 27 (een aflevering) en 28 (een film) geeft de server pas als 29 en 30 er al staan en gezien zijn. Hun
    nummers liggen onder de grens van 'nieuw'; toch zijn ze nieuw: in de tellers, onder Alleen nieuwe spots, bij een
    eigen filter en bij Series."""
    srv = server(30)
    srv.withheld = {27, 28}
    try:
        svc, db = service(tmp_path, srv)
        assert svc.sync(chunk=10) == 28
        client = open_app(tmp_path, svc)
        st = client.get("/api/status").json()  # de interface heeft alles tot en met 30 gezien
        assert st["new_after"] == 30 and st["new_also"] == [] and new_total(client) == 0
        fid = client.post("/api/filters", json={"name": "Films", "spec": {"q": "Film"}, "show_new": True}).json()["id"]
        srv.withheld = set()
        assert svc.sync(chunk=10) == 2
        st = client.get("/api/status").json()
        assert st["new_after"] == 30 and st["new_also"] == [27, 28]
        assert st["new_counts"]["series"] == 1 and st["new_counts"]["films"] == 1 and new_total(client) == 2
        only_new = client.get("/api/spots?only_new=true&group=false").json()["groups"]
        assert sorted(g["variants"][0]["artnum"] for g in only_new) == [27, 28]
        assert next(f for f in st["filters"] if f["id"] == fid)["new"] == 1
        assert [s["new"] for s in client.get("/api/series").json()["shows"]] == [True]
        assert len(client.get("/api/spots").json()["groups"]) > 2  # de gewone lijst blijft de gewone lijst
        # Opnieuw gestart nadat je ze zag: dan zijn ze niet meer nieuw, net als andere spots
        db.runtime_set("last_seen_at", int(time.time()) + 5)
        again = open_app(tmp_path, svc)
        assert again.get("/api/status").json()["new_also"] == [] and new_total(again) == 0
        assert again.get("/api/spots?only_new=true").json()["groups"] == []
        # Opnieuw gestart zonder dat je ze zag (ze kwamen binnen terwijl de interface dicht was): nog wel nieuw
        db.runtime_set("last_seen_at", int(time.time()) - 3600)
        unseen = open_app(tmp_path, svc)
        assert unseen.get("/api/status").json()["new_also"] == [27, 28] and new_total(unseen) == 2
    finally:
        srv.close()


def test_late_spot_is_not_new_again_after_a_quick_restart(tmp_path):
    """Een laatkomer verandert het hoogste artikelnummer niet. Het moment 'gezien' moet dan toch meteen bewaard
    worden, niet pas na een minuut: anders is hij na een snelle herstart nog een keer nieuw (sinds 9.6.4)."""
    srv = server(30)
    srv.withheld = {27, 28}
    try:
        svc, db = service(tmp_path, srv)
        svc.sync(chunk=10)
        client = open_app(tmp_path, svc)
        client.get("/api/status")
        now = int(time.time())
        db.runtime_set("last_seen_at", now - 30)      # (alsof de interface een halve minuut geleden voor het laatst keek)
        srv.withheld = set()
        assert svc.sync(chunk=10) == 2
        db.runtime_set(LATE_KEY, [[27, now - 10], [28, now - 10]])
        assert client.get("/api/status").json()["new_also"] == [27, 28]   # gezien, binnen dezelfde minuut
        assert db.runtime_get("last_seen_at") >= now
        again = open_app(tmp_path, svc)
        assert again.get("/api/status").json()["new_also"] == [] and new_total(again) == 0
    finally:
        srv.close()


def test_new_markers_reset_on_refresh_also_covers_late_spots(tmp_path, monkeypatch):
    """Met 'Nieuw-markeringen wissen bij Vernieuwen' begint nieuw bij een klik op Vernieuwen opnieuw: ook voor een
    laatkomer van daarvoor. Wat daarna alsnog binnenkomt, is wel nieuw."""
    srv = server(30)
    srv.withheld = {27, 28}
    try:
        svc, db = service(tmp_path, srv)
        svc.sync(chunk=10)
        db.save_settings({"new_reset_on_refresh": True})
        client = open_app(tmp_path, svc)
        client.get("/api/status")
        srv.withheld = {28}
        svc.sync(chunk=10)
        assert client.get("/api/status").json()["new_also"] == [27]
        db.runtime_set(LATE_KEY, [[27, int(time.time()) - 10]])  # (even geleden, zodat de klik er duidelijk na komt)
        monkeypatch.setattr(svc, "start_sync", lambda: None)
        assert client.post("/api/sync").status_code == 200
        assert client.get("/api/status").json()["new_also"] == []
        srv.withheld = set()
        svc.sync(chunk=10)
        assert client.get("/api/status").json()["new_also"] == [28]
    finally:
        srv.close()


def test_late_list_stays_small_and_sound(tmp_path):
    db = DB(tmp_path / "spots.db")
    now = int(time.time())
    assert db.late_since(0, 1 << 62) == ()
    db.add_late([5, 7, 7, 0], now - 100)
    db.add_late([7, 9], now)
    assert db.runtime_get(LATE_KEY) == [[5, now - 100], [7, now - 100], [9, now]]
    assert db.late_since(0, 100) == (5, 7, 9)
    assert db.late_since(now - 50, 100) == (9,)          # alleen wat daarna binnenkwam
    assert db.late_since(0, 7) == (5, 7)                 # alleen nummers tot en met de grens
    db.runtime_set(LATE_KEY, [[3, now - 40 * 86400], [4, now], "x", [1], [True, now], [6, "nu"]])
    assert db.late_since(0, 100) == (3, 4)               # vreemde regels tellen niet mee
    db.add_late([8], now)
    assert db.runtime_get(LATE_KEY) == [[4, now], [8, now]]  # ouder dan een maand: weg
    db.add_late(list(range(100, 100 + LATE_MAX + 50)), now)
    assert len(db.runtime_get(LATE_KEY)) == LATE_MAX
