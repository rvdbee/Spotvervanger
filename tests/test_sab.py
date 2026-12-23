"""SABnzbd sneller bereiken (9.2): bij precies de naam localhost meteen 127.0.0.1, met terugvallen als
SABnzbd alleen op IPv6 luistert, en één verbinding die wordt hergebruikt zolang adres en API-key gelijk blijven."""
import httpx
import pytest

from spotapp.db import DB
from spotapp.sab import Sab, SabError, direct_url
from spotapp.service import SpotService


@pytest.mark.parametrize("url,direct", [
    ("http://localhost:8080/api", "http://127.0.0.1:8080/api"),
    ("http://LocalHost:8081/sabnzbd/api", "http://127.0.0.1:8081/sabnzbd/api"),
    ("http://localhost/api", "http://127.0.0.1/api"),
    # Alles wat niet precies de naam localhost is, blijft zoals het is
    ("http://127.0.0.1:8080/api", None),
    ("http://127.0.0.2:8080/api", None),
    ("http://[::1]:8080/api", None),
    ("http://localhost.:8080/api", None),
    ("http://sab.localhost:8080/api", None),
    ("http://localhost.example.nl:8080/api", None),
    ("http://mijn-pc:8080/api", None),
    ("http://192.168.1.10:8080/api", None),
    ("https://localhost:9090/api", None),  # certificaat hoort bij de naam
    ("localhost:8080/api", None),
    ("", None),
])
def test_direct_url(url, direct):
    assert direct_url(url) == direct


def _recorder(fail_hosts=()):
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.headers.get("host")))
        if request.url.host in fail_hosts:
            raise httpx.ConnectError("geweigerd", request=request)
        if request.url.params.get("mode") == "addfile":
            return httpx.Response(200, json={"status": True, "nzo_ids": ["SABnzbd_nzo_1"]})
        return httpx.Response(200, json={"version": "4.5.1", "queue": {"slots": []}})
    return seen, httpx.MockTransport(handler)


def test_localhost_goes_to_127_with_same_host_header():
    seen, transport = _recorder()
    sab = Sab("http://localhost:8081", "KEY", transport=transport)
    assert sab.version() == "4.5.1" and sab.add_nzb(b"<nzb/>", "Film") == "SABnzbd_nzo_1"
    assert seen == [("127.0.0.1", "localhost:8081")] * 2
    assert sab.url == "http://localhost:8081/api"  # meldingen noemen het ingestelde adres


def test_other_address_unchanged():
    seen, transport = _recorder()
    Sab("http://nas.local:8080/sabnzbd", "KEY", transport=transport).version()
    Sab("http://[::1]:8080", "KEY", transport=transport).version()
    assert seen == [("nas.local", "nas.local:8080"), ("::1", "[::1]:8080")]


def test_falls_back_to_localhost_when_sab_only_on_ipv6():
    seen, transport = _recorder(fail_hosts={"127.0.0.1"})
    sab = Sab("http://localhost:8080", "KEY", transport=transport)
    assert sab.add_nzb(b"<nzb/>", "Film") == "SABnzbd_nzo_1"  # geweigerd = niets verstuurd: veilig opnieuw
    sab.queue()
    # Eén keer 127.0.0.1, daarna voortaan via de naam
    assert seen == [("127.0.0.1", "localhost:8080"), ("localhost", "localhost:8080"), ("localhost", "localhost:8080")]


def test_sab_down_after_it_worked_no_extra_attempt():
    state = {"down": False}
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if state["down"]:
            raise httpx.ConnectError("geweigerd", request=request)
        return httpx.Response(200, json={"version": "4.5.1"})
    sab = Sab("http://localhost:8080", "KEY", transport=httpx.MockTransport(handler))
    sab.version()
    state["down"] = True  # SABnzbd gestopt: niet ook nog via localhost proberen (op Windows weer seconden)
    with pytest.raises(SabError, match="niet bereikbaar op http://localhost:8080/api"):
        sab.version()
    assert seen == ["127.0.0.1", "127.0.0.1"]
    state["down"] = False  # weer gestart: gewoon weer 127.0.0.1
    sab.version()
    assert seen[-1] == "127.0.0.1"


def test_sab_down_from_start():
    seen, transport = _recorder(fail_hosts={"127.0.0.1", "localhost"})
    sab = Sab("http://localhost:8080", "KEY", transport=transport)
    for _ in range(2):
        with pytest.raises(SabError, match="niet bereikbaar"):
            sab.queue()
    # Zolang 127.0.0.1 nog nooit werkte, ook via de naam proberen; daarna blijft 127.0.0.1 eerst
    assert [h for h, _ in seen] == ["127.0.0.1", "localhost"] * 2


def test_service_reuses_connection(tmp_path):
    seen, transport = _recorder()
    db = DB(tmp_path / "s.db")
    db.save_settings({"sab_apikey": "KEY", "sab_url": "http://localhost:8080"})
    svc = SpotService(db, tmp_path / "c", sab_transport=transport)
    first = svc.sab()
    assert svc.sab() is first and svc.sab().client is first.client
    db.save_settings({"sab_url": "http://localhost:9090"})  # ander adres: nieuwe koppeling
    second = svc.sab()
    assert second is not first and second.url == "http://localhost:9090/api"
    db.save_settings({"sab_apikey": "ANDER"})  # andere API-key: ook
    assert svc.sab() is not second and svc.sab().apikey == "ANDER"
    db.save_settings({"sab_apikey": ""})
    with pytest.raises(SabError, match="API-key"):
        svc.sab()


def test_queue_is_asked_once_when_two_parts_want_it(tmp_path):
    """De pagina vraagt de wachtrij elke 10 seconden op. Wat de wachtrij daarnaast wil weten (het ophalen van
    omschrijvingen wacht zolang er gedownload wordt), neemt dat antwoord als het vers genoeg is."""
    asked, down = [], []

    def handler(request):
        asked.append(request.url.params.get("mode"))
        if down:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"queue": {"status": "Downloading", "paused": False, "slots": []}})
    db = DB(tmp_path / "s.db")
    db.save_settings({"sab_apikey": "KEY", "sab_url": "http://127.0.0.1:8080"})
    svc = SpotService(db, tmp_path / "c", sab_transport=httpx.MockTransport(handler))
    assert svc.queue()["status"] == "Downloading" and asked == ["queue"]
    assert svc.queue(max_age=15)["status"] == "Downloading" and asked == ["queue"]   # het antwoord van zojuist
    assert svc.queue()["status"] == "Downloading" and asked == ["queue"] * 2          # de pagina vraagt altijd zelf
    target, when, out = svc._queue_seen
    svc._queue_seen = (target, when - 16, out)                                         # te oud: opnieuw vragen
    svc.queue(max_age=15)
    assert asked == ["queue"] * 3
    db.save_settings({"sab_url": "http://127.0.0.1:9090"})                             # een ander adres: ook
    svc.queue(max_age=15)
    assert asked == ["queue"] * 4
    down.append(1)                                                                     # niet bereikbaar: dan is er
    with pytest.raises(SabError):                                                      # ook geen ouder antwoord meer
        svc.queue()
    with pytest.raises(SabError):
        svc.queue(max_age=15)
    assert asked == ["queue"] * 6
