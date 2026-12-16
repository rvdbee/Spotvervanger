"""Sinds 9.6b2: script en opmaak krijgen een kenmerk van hun inhoud in het adres (spotapp/assets.py), zodat de browser
na een update niet de bewaarde oude bestanden gebruikt, en antwoorden gaan verkleind naar apparaten via het netwerk
(spotapp/compress.py)."""
import hashlib
import os
import re
import shutil
import time

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from spotapp import app as appmod
from spotapp import spotnet
from spotapp.app import STATIC, create_app
from spotapp.assets import Assets
from spotapp.compress import MIN_SIZE, Compress
from spotapp.spotnet import genre_of

os.environ.setdefault("SPOTAPP_ALLOW_HOSTS", "testserver")
PW = "lange zin met woorden"
PHONE = ("192.168.1.20", 50000)


def digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


@pytest.fixture
def app(tmp_path):
    a = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    a.state.db.add_spots([spotnet.SpotHeader(messageid=f"m{i}@x", title=f"Een Film {1950 + i} 1080p", hcat=0,
                                             subcats={"a": [9], "z": [0]}, poster="Poster", artnum=i + 1,
                                             stamp=int(time.time()) - i * 3600, size=1 << 30) for i in range(60)],
                         genre_of)
    return a


def pc(app):
    return TestClient(app, base_url="http://127.0.0.1:8765")


def phone(app):
    """Een telefoon via het netwerk, ingelogd."""
    assert pc(app).post("/api/auth/settings", json={"password": PW}).status_code == 200
    c = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE)
    assert c.post("/api/login", json={"password": PW}).status_code == 200
    return c


# ---------- telefoon: niets hangt af van de onderrand ----------
def phone_css() -> str:
    """De regels voor een telefoonscherm (tot en met 600 px breed)."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    start = css.index("@media (max-width: 600px) {")
    return css[start:css.index("@media (max-width: 560px)", start)]


def rule(css: str, selector: str) -> str:
    m = re.search(r"(?m)^\s*" + re.escape(selector) + r" \{([^}]*)\}", css)
    assert m, selector
    return m.group(1)


def test_phone_keeps_the_selection_bar_and_messages_at_the_top():
    """Als app op het beginscherm van een iPhone (iOS 26) valt de onderrand van het scherm soms buiten beeld: de balk
    bij aangevinkte spots en de meldingen zaten daar en waren dan weg. Op de telefoon zitten ze daarom bovenaan."""
    css = phone_css()
    for selector in (".bulkbar", ".toasts"):
        body = rule(css, selector)
        assert re.search(r"\btop: \d+", body) and "bottom: auto" in body, selector


def test_windows_keep_room_at_the_bottom():
    """Van een venster kwam je op die iPhone niet bij de onderste knoppen (Opslaan bij een filter). Elk venster dat
    zelf scrolt, houdt onderaan ruimte vrij: wat de pagina meet (--vgap, app.js) en op een iPhone altijd minstens 96 px."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    phone = phone_css()
    assert "var(--vb)" in rule(phone, ".modal:not(.center) .modal-card")
    assert "var(--vb)" in rule(phone, ".drawer")
    assert "var(--vb)" in rule(phone, ".main")
    assert "var(--vb)" in rule(css, ".modal") and "var(--vb)" in rule(css, ".drawer")
    assert "padding-bottom: calc(12px + var(--vb))" in css          # het uitklapmenu
    ios = css[css.index("@supports (-webkit-touch-callout: none)"):]
    assert "--vb: max(96px, calc(var(--vgap) + 24px))" in ios[:300]
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'setProperty("--vgap"' in js and "visualViewport" in js
    assert 'id="vprobe"' in (STATIC / "index.html").read_text(encoding="utf-8")


def test_script_never_adds_a_form_to_the_page():
    """Safari op de iPhone bekijkt elk formulier dat in de pagina komt (automatisch invullen) en stond daar bij een
    lange lijst bijna een seconde voor stil: bij elke spot die je opende, door het reactievak. Het script maakt
    daarom zelf geen formulieren; het reactievak is een gewoon blok met losse velden en een knop die zelf verstuurt.
    De formulieren die er zijn, staan vast in de pagina."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"<form\s", js) and "</form>" not in js and 'createElement("form")' not in js
    assert '<div id="d-post" class="cmt-post">' in js
    assert 'type="button" data-post-send' in js and 'matches("[data-post-send]")' in js
    assert "requestSubmit" not in js and ".elements.body" not in js
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert html.count("<form ") == 4      # instellingen, filter, map, spot plaatsen


def test_spot_image_opens_inside_the_app():
    """Als app op het beginscherm van de iPhone is er geen tabblad: de afbeelding van een spot kwam in de plaats van
    de app en je kon niet terug. Een tik toont hem nu groot over de spot heen; de koppeling zelf blijft voor
    Ctrl+klik en de middelste muisknop."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    click = js[js.index('$("#drawer").addEventListener("click"'):]
    click = click[:click.index("});")]
    assert 'closest("a.d-img")' in click and "e.preventDefault()" in click and "openImage(" in click
    assert "!e.ctrlKey && !e.metaKey" in click
    assert "if (closeImage()) return;" in js                       # Escape sluit eerst de afbeelding
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    box = rule(css, ".imgview")
    assert "position: fixed" in box and "inset: 0" in box and "var(--vgap)" in box


def test_taps_do_not_wait_for_a_second_tap():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert "touch-action: manipulation" in rule(css, "html")


# ---------- het adres van script en opmaak volgt de inhoud ----------
def test_pages_carry_no_hand_numbered_addresses():
    """Het nummer achter app.js en style.css werd met de hand opgehoogd en is een paar keer vergeten (9.6b1).
    In de bestanden zelf staat daarom geen nummer meer: de server zet het kenmerk erachter."""
    for name in ("index.html", "login.html"):
        html = (STATIC / name).read_text(encoding="utf-8")
        assert "?v=" not in html, name
        assert re.search(r'"/static/[\w.-]+\.(js|css)"', html), name


def test_page_refers_to_files_by_their_content(app):
    c = pc(app)
    html = c.get("/").text
    refs = dict(re.findall(r'"/static/([\w.-]+\.(?:js|css))\?v=(\w+)"', html))
    assert refs == {"app.js": digest(STATIC / "app.js"), "style.css": digest(STATIC / "style.css")}
    r = c.get(f"/static/app.js?v={refs['app.js']}")
    assert r.status_code == 200 and r.content == (STATIC / "app.js").read_bytes()
    login = Assets(STATIC).stamp((STATIC / "login.html").read_text(encoding="utf-8"))
    assert f'"/static/login.js?v={digest(STATIC / "login.js")}"' in login


def test_changed_file_gets_a_new_address(tmp_path):
    (tmp_path / "app.js").write_text("let a = 1;")
    a = Assets(tmp_path)
    first = a.token("app.js")
    assert first == digest(tmp_path / "app.js") and a.token("app.js") == first
    (tmp_path / "app.js").write_text("let a = 1; let b = 2;")
    assert a.token("app.js") == digest(tmp_path / "app.js") != first
    # Een oud, met de hand gezet nummer wordt vervangen; een bestand dat er niet is, krijgt geen kenmerk
    html = '<script src="/static/app.js?v=21"></script><link href="/static/weg.css?v=3"><a href="/static/x.png">'
    assert a.stamp(html) == (f'<script src="/static/app.js?v={a.token("app.js")}"></script>'
                             '<link href="/static/weg.css"><a href="/static/x.png">')


def test_status_tells_the_page_when_the_code_changed(tmp_path, monkeypatch):
    """De pagina kent het kenmerk waarmee hij geladen is, de status geeft het huidige. Na een update (ook onder
    hetzelfde versienummer) verschillen ze en laadt app.js de pagina opnieuw."""
    static = tmp_path / "static"
    shutil.copytree(STATIC, static)
    monkeypatch.setattr(appmod, "STATIC", static)
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False)
    c = pc(app)

    def page_build():
        return re.search(r'<meta name="app-build" content="(\w+)">', c.get("/").text).group(1)
    before = page_build()
    assert len(before) == 12 and c.get("/api/status").json()["build"] == before
    with open(static / "app.js", "a", encoding="utf-8") as f:
        f.write("\n// nieuwe versie\n")
    after = c.get("/api/status").json()["build"]
    assert after != before and page_build() == after
    assert f'app.js?v={digest(static / "app.js")}"' in c.get("/").text
    with open(static / "index.html", "a", encoding="utf-8") as f:  # alleen de pagina veranderd: ook dan
        f.write("\n<!-- nieuw -->\n")
    assert c.get("/api/status").json()["build"] not in (before, after)


def test_app_js_reloads_on_another_build():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'meta[name="app-build"]' in js and "if (buildChanged(st.build)) return location.reload();" in js
    assert '<meta name="app-build" content="">' in (STATIC / "index.html").read_text(encoding="utf-8")


# ---------- verkleinde antwoorden via het netwerk ----------
def test_phone_gets_list_script_and_styles_compressed(app):
    c = phone(app)
    plain = pc(app).get("/api/spots")
    assert "content-encoding" not in plain.headers and len(plain.content) > 4 * MIN_SIZE
    r = c.get("/api/spots")
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in r.headers["vary"].lower()
    assert int(r.headers["content-length"]) < len(r.content) / 3  # httpx pakt het zelf uit
    assert [g["key"] for g in r.json()["groups"]] == [g["key"] for g in plain.json()["groups"]]
    for name in ("app.js", "style.css"):
        r = c.get("/static/" + name)
        assert r.headers["content-encoding"] == "gzip" and r.content == (STATIC / name).read_bytes(), name
        assert int(r.headers["content-length"]) < len(r.content) / 2, name


def test_this_pc_gets_everything_as_before(app):
    c = pc(app)
    for path in ("/api/spots", "/static/app.js", "/static/style.css", "/"):
        r = c.get(path)
        assert r.status_code == 200 and "content-encoding" not in r.headers, path
        assert int(r.headers["content-length"]) == len(r.content), path


def test_not_compressed_page_small_answers_head_and_on_request(app):
    c = phone(app)
    page = c.get("/")
    assert page.status_code == 200 and "content-encoding" not in page.headers  # de pagina bevat het CSRF-token
    assert len(page.content) > MIN_SIZE and 'name="csrf-token" content=""' not in page.text
    small = c.get("/api/newznab")
    assert small.status_code == 200 and len(small.content) < MIN_SIZE and "content-encoding" not in small.headers
    assert "content-encoding" not in c.head("/static/app.js").headers
    r = c.get("/api/spots", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in r.headers and int(r.headers["content-length"]) == len(r.content)
    # Niet opnieuw ophalen als het bestand gelijk is: het antwoord zonder inhoud blijft zoals het was
    etag = c.get("/static/app.js").headers["etag"]
    r = c.get("/static/app.js", headers={"If-None-Match": etag})
    assert r.status_code == 304 and "content-encoding" not in r.headers


def test_newznab_is_left_alone(app):
    from spotapp import newznab
    assert pc(app).post("/api/settings", json={"newznab_enabled": True}).status_code == 200
    key = pc(app).get("/api/newznab").json()["key"]
    r = TestClient(app, base_url="http://192.168.1.10:8765", client=PHONE).get(newznab.PATH, params={"t": "search", "apikey": key})
    assert r.status_code == 200 and r.text.count("<item>") == 60 and len(r.content) > MIN_SIZE
    assert "content-encoding" not in r.headers


def test_compress_only_touches_what_it_should():
    """De laag zelf, los van de app: alleen JSON, script en opmaak met een bekende lengte; al het andere ongemoeid."""
    big = b'{"a": "' + b"spot " * 2000 + b'"}'

    async def json_(request):
        return Response(big, media_type="application/json")

    async def zip_(request):
        return Response(big, media_type="application/zip")

    async def image(request):
        return Response(big, media_type="image/jpeg")

    async def html(request):
        return Response(big, media_type="text/html")

    async def packed(request):
        return Response(big, media_type="application/json", headers={"Content-Encoding": "br"})

    async def partial(request):
        return Response(big, media_type="application/json", status_code=206)

    async def error(request):
        return Response(big, media_type="application/json", status_code=500)

    async def stream(request):  # lengte vooraf onbekend
        async def parts():
            yield big[:5000]
            yield big[5000:]
        return StreamingResponse(parts(), media_type="application/json")

    async def pieces(request):  # in delen, lengte wel bekend (zo geeft de app zijn antwoorden door)
        async def parts():
            yield big[:5000]
            yield big[5000:]
        return StreamingResponse(parts(), media_type="application/json", headers={"Content-Length": str(len(big))})

    async def noise(request):  # wordt niet kleiner: dan gaat het origineel
        return Response(os.urandom(4000), media_type="application/json")

    inner = Starlette(routes=[Route("/" + f.__name__.strip("_"), f) for f in
                              (json_, zip_, image, html, packed, partial, error, stream, pieces, noise)])
    c = TestClient(Compress(inner, skip_paths=("/skip",)), client=PHONE)
    for path in ("/json", "/pieces"):
        r = c.get(path)
        assert r.headers["content-encoding"] == "gzip" and r.content == big, path
        assert int(r.headers["content-length"]) < 500, path
    for path in ("/zip", "/image", "/html", "/partial", "/error", "/stream"):
        r = c.get(path)
        assert "content-encoding" not in r.headers and r.content == big, path
    assert c.get("/packed", headers={"Accept-Encoding": "gzip"}).headers["content-encoding"] == "br"
    r = c.get("/noise")
    assert "content-encoding" not in r.headers and len(r.content) == 4000 == int(r.headers["content-length"])
    # Niet voor de pc zelf (ook IPv6), wel voor een onbekende naam
    for host, packs in (("127.0.0.1", False), ("::1", False), ("192.168.1.20", True), ("proxy", True)):
        r = TestClient(Compress(inner), client=(host, 1)).get("/json")
        assert ("content-encoding" in r.headers) is packs, host
    inner2 = Starlette(routes=[Route("/skip", json_)])
    assert "content-encoding" not in TestClient(Compress(inner2, skip_paths=("/skip",)), client=PHONE).get("/skip").headers
