"""Sinds 9.6b2: script en opmaak krijgen een kenmerk van hun inhoud in het adres (spotapp/assets.py), zodat de browser
na een update niet de bewaarde oude bestanden gebruikt, en antwoorden gaan verkleind naar apparaten via het netwerk
(spotapp/compress.py). Sinds 10.0 noemt de app bij elk bestand zelf het soort, wat het besturingssysteem er ook van
zegt."""
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from spotapp import app as appmod
from spotapp import spotnet
from spotapp.app import STATIC, create_app
from spotapp.assets import TYPES, Assets, Static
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
    bij aangevinkte spots en de meldingen zaten daar en waren dan weg. Op de telefoon zitten ze daarom bovenaan: tegen
    de rand van wat je ziet (--vtop, sinds 9.6.1), want iOS schuift het beeld daar soms ook omlaag."""
    css = phone_css()
    assert "top: var(--vtop);" in rule(css, ".bulkbar") and "bottom: auto" in rule(css, ".bulkbar")
    assert "top: calc(60px + var(--vtop));" in rule(css, ".toasts") and "bottom: auto" in rule(css, ".toasts")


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
    assert 'gap: "--vgap"' in js and "style.setProperty(" in js and "visualViewport" in js
    assert 'id="vprobe"' in (STATIC / "index.html").read_text(encoding="utf-8")


def test_windows_start_where_the_visible_screen_starts():
    """Zelfde iPhone, 9.6.1: na het schermtoetsenbord schuift iOS het beeld soms omlaag binnen het (te hoge) scherm
    waar de opmaak mee rekent. De bovenrand van alles wat vastzit viel dan weg: de titel en het kruisje van het
    spotvenster, en de hele balk bij aangevinkte spots. Een venster scrolt zelf, dus je kreeg dat stuk niet terug.
    Alles wat bovenaan vastzit begint daarom waar het beeld begint (--vtop, gemeten in app.js), en houdt op waar het
    schermtoetsenbord begint (--kb), zodat het veld waarin je typt in beeld kan komen."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ":root { --vgap: 0px; --vb: var(--vgap); --vtop: 0px; --kb: 0px; }" in css   # pc en Android: alles 0
    for selector in (".drawer", ".modal"):
        body = rule(css, selector)
        assert "top: var(--vtop);" in body and "bottom: var(--kb);" in body, selector
    assert "top: var(--vtop);" in rule(css, ".imgview")
    menu = css[css.index("@media (max-width: 900px) {"):css.index("@media (max-width: 600px) {")]
    assert "top: var(--vtop);" in rule(menu, ".side") and "bottom: var(--kb);" in rule(menu, ".side")
    # het meetvlak zelf blijft het hele scherm vullen waar de opmaak mee rekent
    assert rule(css, ".vprobe").strip().startswith("position: fixed; inset: 0;") and "--v" not in rule(css, ".vprobe")
    # niets anders zit nog met een vast getal aan de bovenrand vast. Het kaartje bij het aanwijzen van een titel
    # (.hoverpic, sinds 10.0b5) zit niet aan een rand: het staat naast de muis, op de plek die app.js uitrekent.
    fixed = [m.group(1).strip() for m in re.finditer(r"(?m)^\s*([^{}\n]+) \{[^}]*position: fixed[^}]*\}", css)]
    assert sorted(set(fixed)) == [".bulkbar", ".copy-box", ".drawer", ".hoverpic", ".imgview", ".modal", ".side",
                                  ".toasts", ".vprobe", "body.menu-open .menu-backdrop"]
    assert "top:" not in rule(css, ".hoverpic") and "inset" not in rule(css, ".hoverpic")
    # Het tijdelijke tekstvak bij kopiëren (sinds 10.0) krijgt de cursor: staat het boven het beeld, dan schuift iOS
    assert "top: var(--vtop);" in rule(css, ".copy-box")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    fit = js[js.index("function fitView()"):js.index("let fitQueued")]
    assert 'top: "--vtop"' in js and 'kb: "--kb"' in js
    assert 'setVar("top", Math.max(0, Math.round(vv.offsetTop)))' in fit
    assert "const typing = full - vv.height > 160;" in fit and 'setVar("kb", typing ? below : 0)' in fit
    assert 'if (!typing) setVar("gap"' in fit                          # het toetsenbord telt niet als weggevallen rand
    # het veld waarin je typt: binnen het venster zelf in beeld schuiven, boven de balk van het toetsenbord
    assert 'el.closest(".drawer, .modal, .side")' in fit
    assert "Math.min(b.bottom, vv.offsetTop + vv.height) - KB_BAR" in fit
    assert "box.scrollTop += Math.round(d);" in fit
    # Sinds 9.6.1b3 ook als iOS het scherm kleiner maakt in plaats van het te verschuiven (dan is --kb 0)
    assert "if (moved) keepField();" in fit and "!view.kb" not in fit
    # en als iOS het toetsenbord helemaal niet meldt: dan toch in de bovenste helft, met ruimte onderaan het venster
    assert "if (vv.height > screen.height * 0.75) bottom = Math.min(bottom, vv.offsetTop + vv.height * KB_FREE);" in fit
    assert 'box.classList.add("kb-room");' in fit and 'box.classList.remove("kb-room")' in js
    assert ".drawer.kb-room::after, .side.kb-room::after { content: \"\"; display: block; height: 50vh; }" in css
    assert not re.search(r"kb-room \{[^}]*padding", css)   # padding zou het vaste venster zelf hoger maken
    # alleen op iOS wordt er gemeten en geluisterd
    listen = js[js.index("if (IOS) {", js.index("function fitSoon()")):js.index("function menuDot()")]
    for event in ('visualViewport.addEventListener("resize"', 'visualViewport.addEventListener("scroll"',
                  '"pageshow"', '"touchend"', '"focusin"', '"focusout"'):
        assert event in listen, event
    assert js.count("fitSoon") == js[js.index("function fitSoon()"):js.index("function menuDot()")].count("fitSoon")


def test_text_fields_on_a_phone_never_make_ios_zoom_in():
    """iOS zoomt in zodra je een veld aantikt met letters kleiner dan 16 px, en zoomt daarna niet terug. Op de telefoon
    zijn alle velden daarom 16 px. Het reactievak en Beschrijving bij Spot plaatsen hadden een eigen regel
    (font: inherit) die het van de algemene won: die bleven 14 en 13 px. Elke regel die een veld een eigen lettertype
    geeft, moet daarom met naam in de telefoonregel staan."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    phone = phone_css()
    m = re.search(r"(?m)^\s*(input, select, textarea[^{]*) \{ font-size: 16px; \}", phone)
    assert m, "de telefoonregel voor velden"
    listed = {x.strip() for x in m.group(1).split(",")}
    own = set()
    for sel, body in re.findall(r"(?m)^\s*([^{}@\n/][^{}\n]*?) \{([^}]*)\}", css):
        if not re.search(r"\bfont(-size)?:", body):
            continue
        for one in (x.strip() for x in sel.split(",")):
            last = re.split(r"[\s>+~]+", one)[-1]
            if re.match(r"(input|textarea|select)\b", last) and one not in ("input", "select", "textarea"):
                own.add(one)
    assert own == {".cmt-post textarea", "fieldset textarea"}        # komt er een bij: ook in de telefoonregel zetten
    assert own <= listed


def test_no_function_name_twice():
    """Twee functies met dezelfde naam in één script: de tweede vervangt de eerste, zonder foutmelding. Zo deden
    Series, Verstuurd en Mijn spots in 9.6.1b1 en 9.6.1b2 niets meer (setView). Elke naam dus maar één keer, en
    ook geen const of let met de naam van een functie."""
    for name in ("app.js", "login.js"):
        js = (STATIC / name).read_text(encoding="utf-8")
        funcs = re.findall(r"(?m)^(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(", js)
        twice = sorted({f for f in funcs if funcs.count(f) > 1})
        assert not twice, (name, twice)
        names = set(re.findall(r"(?m)^(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=", js))
        assert not names & set(funcs), (name, sorted(names & set(funcs)))
    assert "setView(key" not in (STATIC / "app.js").read_text(encoding="utf-8")


def test_no_screen_measurements_line():
    """De regel met schermmaten (alleen in de concepten 9.6.1b1 en 9.6.1b2, om fouten op de iPhone te meten) is er
    weer uit."""
    assert "view-info" not in (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "HOMEAPP" not in js and "showView" not in js and "Schermmaten" not in js
    assert not any("Schermmaten" in k for k in json.loads((STATIC / "lang" / "en.json").read_text(encoding="utf-8")))


# ---------- datum in de lijst ----------
AGE_JS = r"""
const L = { locale: "nl-NL" };
const t = (s, p) => s.replace(/\{(\w+)\}/g, (_, k) => p[k]);
const RealDate = Date;
let NOW = 0;
globalThis.Date = class extends RealDate {
  constructor(...a) { if (a.length) super(...a); else super(NOW); }
  static now() { return NOW; }
};
%s
const at = (iso) => Math.floor(new RealDate(iso).getTime() / 1000);
if (new RealDate(2027, 5, 1).getTimezoneOffset() !== -120) { console.log("GEEN-TIJDZONE"); process.exit(0); }
const out = {};
for (const [now, stamps] of Object.entries(JSON.parse(process.argv[1]))) {
  NOW = new RealDate(now).getTime();
  out[now] = stamps.map((iso) => fmtAge(at(iso)));
}
console.log(JSON.stringify(out));
"""


def test_age_counts_whole_days_also_in_the_summer_time_week():
    """De datum in de lijst: vandaag, gisteren, een aantal dagen, daarna de datum. Het aantal dagen werd naar beneden
    afgerond; in de week waarin de zomertijd ingaat duurt één dag 23 uur en telde de app een dag te weinig (een spot
    van gisteren stond er als 'vandaag'). De opmaak zelf wordt per taal één keer gemaakt en hergebruikt (per rij een
    nieuwe maken was het duurste van het tekenen van de lijst)."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    code = js[js.index("const ageFmt = {};"):js.index("function fmtFull(")]
    assert code.count("new Intl.DateTimeFormat(L.locale") == 3 and "toLocale" not in code and "toDateString" not in code
    assert "Math.round((dayStart(now) - dayStart(d)) / 864e5)" in code
    node = shutil.which("node")
    if not node:
        pytest.skip("node is er niet: alleen de tekst van het script nagekeken")
    cases = {
        # maandag 29 maart 2027, de dag na het verzetten van de klok (zondag duurde 23 uur)
        "2027-03-29T10:00:00+02:00": ["2027-03-29T09:00:00+02:00", "2027-03-28T12:00:00+02:00", "2027-03-27T12:00:00+01:00",
                                      "2027-03-23T12:00:00+01:00", "2027-03-22T12:00:00+01:00"],
        # wintertijd: zondag 31 oktober 2027 duurde 25 uur
        "2027-11-01T10:00:00+01:00": ["2027-10-31T12:00:00+01:00", "2027-10-30T12:00:00+02:00", "2027-10-25T12:00:00+02:00"],
        # net na middernacht en rond de jaarwisseling
        "2027-01-01T00:00:20+01:00": ["2027-01-01T00:00:05+01:00", "2026-12-31T23:59:50+01:00", "2026-12-26T08:00:00+01:00",
                                      "2026-12-25T08:00:00+01:00"],
        "2026-12-18T10:00:00+01:00": ["2026-12-11T10:00:00+01:00", "2025-12-18T10:00:00+01:00"],
    }
    import json as _json
    res = subprocess.run([node, "-e", AGE_JS % code, _json.dumps(cases)], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "TZ": "Europe/Amsterdam"}, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    if res.stdout.strip() == "GEEN-TIJDZONE":
        pytest.skip("node rekent hier niet in de Nederlandse tijdzone")
    got = _json.loads(res.stdout)
    assert got["2027-03-29T10:00:00+02:00"] == ["vandaag 09:00", "gisteren 12:00", "2 dagen", "6 dagen", "22 mrt"]
    assert got["2027-11-01T10:00:00+01:00"] == ["gisteren 12:00", "2 dagen", "25 okt"]
    assert got["2027-01-01T00:00:20+01:00"] == ["vandaag 00:00", "gisteren 23:59", "6 dagen", "25 dec 2026"]
    assert got["2026-12-18T10:00:00+01:00"] == ["11 dec", "18 dec 2025"]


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
def test_progress_bar_stays_under_the_top_bar_on_a_wide_screen():
    """Sinds 9.6.2: de balk met de voortgang van het ophalen schoof met de pagina mee en zat op een pc achter de
    bovenbalk zodra je iets gescrold was. Breder dan een telefoon blijft hij eronder staan; het menu links schuift
    mee op. (tests/test_browser.py bekijkt het in een echte browser, waar die er is.)"""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    wide = css[css.index("@media (min-width: 601px) {"):]
    sticky = rule(wide[:wide.index("\n}\n")], ".syncbar")
    assert "position: sticky" in sticky and "top: var(--top-h, 56px)" in sticky
    assert "position: sticky" not in rule(css, ".syncbar") and ".syncbar" not in phone_css()  # telefoon: zoals het was
    side = css[css.index("\n.side {"):]
    side = side[:side.index("}")]
    assert "top: calc(var(--top-h, 56px) + var(--sync-h, 0px))" in side
    assert "height: calc(100vh - var(--top-h, 56px) - var(--sync-h, 0px))" in side
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'setProperty("--top-h", top.offsetHeight + "px")' in js
    assert 'setProperty("--sync-h", bar.offsetHeight + "px")' in js


def test_late_spot_is_drawn_as_new():
    """Sinds 9.6.2: een spot die alsnog binnenkwam (new_also in de status) is ook dikgedrukt."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "const isNew = (s) => (s.artnum || 0) > state.newAfter || state.newAlso.has(s.artnum);" in js
    assert "state.newAlso = new Set(also);" in js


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


def test_browser_keeps_a_file_as_long_as_its_address_fits(app):
    """Sinds 10.0b3: met het kenmerk van de inhoud in het adres hoeft de browser script en opmaak niet meer na te
    vragen (een ander bestand heeft een ander adres). Zonder kenmerk, of met dat van een oudere versie, blijft het
    navragen; en de pagina zelf wordt nooit bewaard."""
    for client in (pc(app), phone(app)):
        refs = dict(re.findall(r'"/static/([\w.-]+\.(?:js|css))\?v=(\w+)"', client.get("/").text))
        assert set(refs) == {"app.js", "style.css"}
        for name, token in refs.items():
            r = client.get(f"/static/{name}?v={token}")
            assert r.status_code == 200 and r.content == (STATIC / name).read_bytes()
            assert r.headers["cache-control"] == "public, max-age=31536000, immutable", name
            again = client.get(f"/static/{name}?v={token}", headers={"If-None-Match": r.headers["etag"]})
            assert again.status_code == 304 and again.headers["cache-control"] == r.headers["cache-control"]
            for other in (f"/static/{name}", f"/static/{name}?v=", f"/static/{name}?v=0123456789ab",
                          f"/static/{name}?v={token}x"):
                assert "cache-control" not in client.get(other).headers, other
        assert "cache-control" not in client.get(f"/static/spotvervanger.ico?v={refs['app.js']}").headers
        assert client.get("/static/bestaat-niet.js?v=1").status_code == 404
        assert client.get("/").headers["cache-control"] == "no-store"
        assert client.get("/api/status").headers["cache-control"] == "no-store"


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


# ---------- het soort van elk bestand ligt vast in de app (sinds 10.0) ----------
def static_files() -> list[str]:
    return sorted(f.relative_to(STATIC).as_posix() for f in STATIC.rglob("*") if f.is_file())


def fixed_type(name: str) -> str:
    suffix = os.path.splitext(name)[1].lower()
    assert suffix in TYPES, f"{name}: zet {suffix or 'dit soort bestand'} in TYPES (spotapp/assets.py)"
    return TYPES[suffix]


@pytest.fixture
def system_says_otherwise(monkeypatch):
    """Een systeem dat van elk bestand in static iets anders zegt: zoals het register van Windows waarin een ander
    programma bij .js het soort text/plain heeft gezet. Python leest dat register na zijn eigen tabel, dus het wint."""
    table = mimetypes.MimeTypes()
    for suffix in TYPES:
        table.add_type("text/plain", suffix)
    monkeypatch.setattr(mimetypes, "inited", True)
    monkeypatch.setattr(mimetypes, "_db", table)


def test_every_static_file_has_its_type_in_the_app(app):
    """Bij elk bestand in static noemt de app het soort uit zijn eigen tabel, ook bij een vraag naar alleen de
    kopregels of naar een deel van het bestand. Komt er een nieuw soort bestand in static, dan hoort het in de tabel."""
    names = static_files()
    assert {"app.js", "login.js", "style.css", "index.html", "lang/en.json", "spotvervanger.ico"} <= set(names)
    assert TYPES[".js"].startswith("text/javascript") and TYPES[".css"].startswith("text/css")
    for client in (pc(app), phone(app)):
        for name in names:
            want, r = fixed_type(name), client.get("/static/" + name)
            assert r.status_code == 200 and r.content == (STATIC / name).read_bytes(), name
            assert r.headers["content-type"] == want, name
            assert r.headers["x-content-type-options"] == "nosniff", name  # daarom moet het soort kloppen
            assert client.head("/static/" + name).headers["content-type"] == want, name
            part = client.get("/static/" + name, headers={"Range": "bytes=0-9"})
            assert part.status_code == 206 and part.headers["content-type"] == want, name
            assert part.content == (STATIC / name).read_bytes()[:10], name
            same = client.get("/static/" + name, headers={"If-None-Match": r.headers["etag"]})
            assert same.status_code == 304 and not same.content, name


def test_type_does_not_follow_the_system(app, system_says_otherwise):
    """Een pc waar het systeem .js en .css text/plain noemt, kreeg een leeg kader zonder spots: de browser weigert
    dan het script en de opmaak. De app noemt nu zelf het soort."""
    names = static_files()
    # Eerst de toets of deze test iets test: zonder de tabel van de app volgt de server hier het systeem
    plain = TestClient(Starlette(routes=[Mount("/static", StaticFiles(directory=STATIC))]))
    for name in names:
        assert plain.get("/static/" + name).headers["content-type"].startswith("text/plain"), name
    for client in (pc(app), phone(app)):
        for name in names:
            assert client.get("/static/" + name).headers["content-type"] == fixed_type(name), name
        # Script en opmaak gaan nog steeds verkleind naar een telefoon: dat hangt aan het soort (compress.py)
        if client.base_url.host != "127.0.0.1":
            assert client.get("/static/app.js").headers["content-encoding"] == "gzip"
        html = client.get("/")
        assert html.headers["content-type"] == "text/html; charset=utf-8" and 'src="/static/app.js?v=' in html.text


def test_static_leaves_other_files_to_the_server(tmp_path):
    """Alleen het soort verandert, en alleen voor wat in de tabel staat. Een hoofdletter in de naam maakt niet uit;
    een bestand dat de tabel niet kent krijgt wat de server er zelf van maakt, en wat er niet is, is er niet."""
    (tmp_path / "GROOT.JS").write_text("// script\n", encoding="utf-8")
    (tmp_path / "plaatje.png").write_bytes(b"\x89PNG\r\n")
    (tmp_path / "zonder").write_bytes(b"x")
    ours = TestClient(Starlette(routes=[Mount("/static", Static(directory=tmp_path))]))
    plain = TestClient(Starlette(routes=[Mount("/static", StaticFiles(directory=tmp_path))]))
    assert ours.get("/static/GROOT.JS").headers["content-type"] == TYPES[".js"]
    for name in ("plaatje.png", "zonder"):
        a, b = ours.get("/static/" + name), plain.get("/static/" + name)
        assert a.status_code == 200 and a.content == b.content, name
        assert a.headers["content-type"] == b.headers["content-type"], name
    for name in ("GROOT.JS", "plaatje.png"):  # verder gelijk aan de server zelf: lengte, datum, kenmerk
        a, b = ours.get("/static/" + name), plain.get("/static/" + name)
        assert {k: v for k, v in a.headers.items() if k != "content-type"} == \
            {k: v for k, v in b.headers.items() if k != "content-type"}, name
    assert ours.get("/static/weg.js").status_code == 404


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
