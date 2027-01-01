"""Sinds 9.6.1b3: de app echt in een browser openen en door de schermen klikken.

De andere tests lezen app.js als tekst. Dat ving niet dat Series, Verstuurd en Mijn spots in 9.6.1b1 en 9.6.1b2 niets
meer deden: een tweede functie met dezelfde naam verving de navigatie, en dat is pas in een browser te zien.

Nodig: node met Playwright (playwright of playwright-core). Zonder slaat deze test zichzelf over. In de workflow staat
playwright-core met de Chrome van GitHub (SPOTAPP_TEST_CHROME); hier lokaal is het de Chromium van Playwright.

Sinds 10.0b3 ook met WebKit, de motor van Safari: SPOTAPP_TEST_ENGINE=webkit (de job 'webkit' in de workflow, op een
Mac). Daar mag de test zichzelf niet overslaan: met SPOTAPP_TEST_BROWSER=required is een ontbrekende browser een fout.
Een echte iPhone is het niet: of het daar goed gaat, is alleen daar te zien."""
import base64
import contextlib
import json
import os
import shutil
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from spotapp import spotnet
from spotapp.app import create_app
from spotapp.db import DB
from spotapp.service import SpotService
from spotapp.spotnet import special_zip

from fake_nntp import FakeNNTPServer
from fake_sab_jobs import KEY, SECOND, JobsSab
from test_lists import Web, spot, xml
from test_post import form

# Op een pc (breed scherm) en op een telefoon, daar ook alsof het een iPhone is: dan loopt ook de code die alleen op
# iOS meet (fitView en keepField) mee.
BROWSER_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800, ios: false },
  { name: "telefoon", width: 402, height: 874, ios: false },
  { name: "iPhone", width: 402, height: 874, ios: true },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height } });
    if (s.ios) await ctx.addInitScript(() => {
      const real = CSS.supports.bind(CSS);
      CSS.supports = (a, b) => (a === "-webkit-touch-callout" ? true : b === undefined ? real(a) : real(a, b));
    });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector('#cats a[data-view="own"]', { state: "attached" });
    const steps = [];
    for (const v of ["series", "history", "own", "downloads", "list"]) {
      if (await page.isVisible("#btn-menu")) {
        await page.click("#btn-menu");
        await page.waitForTimeout(400);                       // het menu schuift in beeld
      }
      await page.click(`#cats a[data-view="${v}"]`);
      await page.waitForTimeout(300);
      steps.push({ view: v, shown: await page.evaluate(() => ["list", "series", "history", "own", "downloads"]
        .filter((id) => !document.querySelector("#view-" + id).classList.contains("hidden"))) });
    }
    const ios = await page.evaluate(() => CSS.supports("-webkit-touch-callout", "none"));
    out.push({ screen: s.name, ios, steps, errors, agent: await page.evaluate(() => navigator.userAgent) });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


ENGINE = os.environ.get("SPOTAPP_TEST_ENGINE", "chromium")

# Het begin van elk script hieronder: het adres van de app en de browser waarin getest wordt.
START_JS = r"""
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const engine = process.env.SPOTAPP_TEST_ENGINE || "chromium";
const exe = process.env.SPOTAPP_TEST_CHROME;
const launch = () => pw[engine].launch(engine === "chromium" && exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
// Wachten tot de browser echt opnieuw getekend heeft: pas dan komen de meldingen 'er is gescrold' en 'de maat is anders'
// bij de pagina. Een vaste wachttijd is op een drukke testcomputer soms te kort (gezien bij de bouw van 10.1b1).
const frame = (page) => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
"""


def _node_with_playwright() -> str:
    missing = pytest.fail if os.environ.get("SPOTAPP_TEST_BROWSER") == "required" else pytest.skip
    node = shutil.which("node")
    if not node:
        missing("node is er niet")
    probe = "try { require.resolve('playwright') } catch { require.resolve('playwright-core') }"
    if subprocess.run([node, "-e", probe], capture_output=True, timeout=60).returncode:
        missing("Playwright is er niet (playwright of playwright-core voor node)")
    return node


def _run_js(tmp_path, name: str, js: str, url: str, *args: str, timeout: int = 180):
    """Draait één van de scripts hieronder met node en geeft terug wat het als laatste regel (JSON) meldt."""
    node = _node_with_playwright()
    script = tmp_path / name
    script.write_text(START_JS + js, encoding="utf-8")
    res = subprocess.run([node, str(script), url, *args], capture_output=True, text=True, timeout=timeout,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    return json.loads(res.stdout.strip().splitlines()[-1])


@contextlib.contextmanager
def _serve(app):
    """De app op een vrije poort van deze pc, zolang het blok duurt. Geeft het adres."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "de app start niet"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        server.should_exit = True
        thread.join(15)
        sock.close()


@pytest.fixture
def demo_url(tmp_path):
    """De demo-app (voorbeeldspots, niets naar Usenet of SABnzbd) op een vrije poort van deze pc."""
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
    with _serve(app) as url:
        yield url


def test_menu_opens_every_screen(demo_url, tmp_path):
    """Lijst, Series per seizoen, Verstuurd en Mijn spots: elk menu-item toont precies dat scherm, op een pc, op een
    telefoon en op een (nagebootste) iPhone, zonder fouten in het script."""
    out = _run_js(tmp_path, "menu.js", BROWSER_JS, demo_url)
    assert [s["screen"] for s in out] == ["pc", "telefoon", "iPhone"]
    # Het is ook echt de gevraagde browser (SPOTAPP_TEST_ENGINE): een tikfout daarin zou anders stil Chromium testen
    assert ENGINE in ("chromium", "webkit") and ("Chrome" in out[0]["agent"]) == (ENGINE == "chromium"), out[0]["agent"]
    assert "AppleWebKit" in out[0]["agent"], out[0]["agent"]
    for s in out:
        assert s["ios"] == (s["screen"] == "iPhone"), s
        assert not s["errors"], s
        for step in s["steps"]:
            assert step["shown"] == [step["view"]], (s["screen"], step)


# Sinds 9.6.2: de balk met de voortgang van het ophalen blijft op een pc onder de bovenbalk staan, ook als je scrolt
# (hij schoof met de pagina mee en zat dan achter de bovenbalk), en een spot die alsnog binnenkwam (zie test_stand.py)
# staat dikgedrukt. De status wordt hier onderweg aangepast: alsof het ophalen loopt, met één laatkomer.
BAR_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800 },
  { name: "telefoon", width: 402, height: 874 },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height } });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    let busy = false, late = 0;
    await page.route("**/api/status*", async (route) => {
      const res = await route.fetch();
      const j = await res.json();
      if (busy) {
        j.sync = { ...j.sync, running: true, error: "", phase: "", message: "Geschiedenis ophalen: 75%",
                   msg: ["Geschiedenis ophalen: 75%", {}] };
        j.new_also = [late];
      }
      await route.fulfill({ response: res, json: j });
    });
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForTimeout(500);
    // Een spot die nu niet nieuw is: de onderste rij van de lijst
    const pick = await page.evaluate(() => {
      const rows = [...document.querySelectorAll("#rows tr[data-mid]")].filter((r) => !r.classList.contains("new"));
      const row = rows[rows.length - 1];
      const spot = state.groups.map((g) => g.variants[0]).find((v) => v.messageid === row.dataset.mid);
      return { mid: row.dataset.mid, artnum: spot.artnum };
    });
    late = pick.artnum;
    await page.mouse.move(s.width / 2, s.height / 2);
    await page.mouse.wheel(0, 5);              // een paar pixels gescrold als de balk verschijnt
    await page.waitForTimeout(300);
    busy = true;
    await page.waitForFunction(() => !document.querySelector("#syncbar").classList.contains("hidden"), null, { timeout: 15000 });
    await page.waitForTimeout(600);
    const look = () => page.evaluate((mid) => {
      const bar = document.querySelector("#syncbar").getBoundingClientRect();
      const top = document.querySelector("header.top").getBoundingClientRect();
      const at = document.elementFromPoint(bar.left + 40, bar.top + bar.height / 2);
      const side = document.querySelector("#side").getBoundingClientRect();
      return { scrollY: Math.round(scrollY), barTop: Math.round(bar.top), headerBottom: Math.round(top.bottom),
               barBottom: Math.round(bar.bottom), sideTop: Math.round(side.top),
               seen: !!at && at.id === "syncbar", sticky: getComputedStyle(document.querySelector("#syncbar")).position,
               bold: document.querySelector(`#rows tr[data-mid="${mid}"]`).classList.contains("new") };
    }, pick.mid);
    const little = await look();
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(400);
    const far = await look();
    // Sinds 9.6.4: verder dan één schermhoogte. Daar lieten de bovenbalk en de voortgangsbalk op de pc alsnog los.
    await page.evaluate((y) => window.scrollTo(0, y), 2 * s.height + 300);
    await page.waitForTimeout(400);
    const deep = await look();
    deep.searchTop = await page.evaluate(() => Math.round(document.querySelector("#q").getBoundingClientRect().top));
    // Het inlogscherm (zonder zijn script, dat hier meteen zou doorsturen): het kader hoort midden op het scherm
    await page.route("**/login.js*", (route) => route.abort());
    await page.goto(url + "static/login.html");
    const login = await page.evaluate(() => {
      document.body.classList.remove("i18n-wait");
      const card = document.querySelector(".login-card").getBoundingClientRect();
      return { above: Math.round(card.top), below: Math.round(innerHeight - card.bottom) };
    });
    out.push({ screen: s.name, little, far, deep, login, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_progress_bar_stays_in_view_and_late_spot_is_bold(demo_url, tmp_path):
    pc, phone = _run_js(tmp_path, "balk.js", BAR_JS, demo_url)
    assert (pc["screen"], phone["screen"]) == ("pc", "telefoon")
    assert not pc["errors"] and not phone["errors"], (pc["errors"], phone["errors"])
    for where in (pc["little"], pc["far"], pc["deep"]):  # pc: de balk staat direct onder de bovenbalk, wat je ook scrolt
        assert where["sticky"] == "sticky" and where["seen"], where
        assert where["barTop"] == where["headerBottom"], where
    # Verder dan één scherm gescrold: de bovenbalk met het zoekveld staat er nog, het menu links ook
    assert pc["deep"]["scrollY"] > 800 and pc["deep"]["headerBottom"] > 40 and pc["deep"]["searchTop"] >= 0, pc["deep"]
    assert pc["deep"]["sideTop"] >= pc["deep"]["barBottom"] - 1, pc["deep"]
    assert pc["far"]["scrollY"] > 300 and pc["far"]["sideTop"] >= pc["far"]["barBottom"] - 1, pc["far"]  # menu eronder
    assert pc["little"]["bold"] and phone["little"]["bold"]  # de laatkomer is dikgedrukt
    for screen in (pc, phone):  # het inlogkader staat midden op het scherm
        assert screen["login"]["above"] > 100 and abs(screen["login"]["above"] - screen["login"]["below"]) <= 2, screen
    assert phone["little"]["sticky"] != "sticky" and not phone["far"]["seen"], phone  # telefoon: zoals het was


# Sinds 9.6.4: de omschrijving van een spot toont opmaak in plaats van de kale codes, en valt de verbinding weg
# tijdens "Reacties ophalen", dan kijkt de pagina zelf of de reacties er al staan in plaats van de Engelse fout van
# de browser te tonen. De antwoorden van de app worden hier onderweg aangepast.
DETAIL_JS = r"""
const TEXT = 'Mooi [b]vet[/b] en [url=https://example.org/a?b=1&c=2]een link[/url][br]regel twee '
  + '[url]javascript:alert(1)[/url] [url="http://example.org/q"]aanhaling[/url] [COLOR=red]rood[/COLOR] '
  + '<img src=x onerror="window.hacked=1"> [url=https://example.org/"onmouseover="window.hacked=2]x[/url]';
// Sinds 10.1: ook links in een reactie, en een los adres in de tekst wordt vanzelf een link
const COMMENT = 'Kwam toch binnen, zie [url=https://example.org/uitleg]de uitleg[/url] [size=4]of[/size] https://example.org/a_(b)?x=1&y=2. '
  + '(http://example.org/los) "http://example.org/q", [b]http://example.org/vet[/b] nohttp://example.org/ javascript:alert(1) http://';
(async () => {
  const browser = await launch();
  // De meldingen worden in het Nederlands nagekeken, dus de taal van de browser staat vast
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL" })).newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.route("**/api/spot/**", async (route) => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), description: TEXT } });
  });
  let mode = "", posts = 0;
  const stored = (at, list) => ({ comments: list, pending: 0, fetched_at: at, complete: true });
  await page.route("**/api/comments/**", async (route) => {
    if (route.request().method() === "POST") { posts++; return route.abort("connectionreset"); }
    if (mode === "found") return route.fulfill({ json: stored(Math.floor(Date.now() / 1000), [{ poster: "Piet", stamp: 1700000000, rating: 0, body: COMMENT }]) });
    if (mode === "broken") return route.fulfill({ status: 502, json: { detail: "Reacties konden niet worden opgehaald" } });
    return route.fulfill({ json: stored(0, []) });
  });
  await page.goto(url);
  await page.waitForSelector("#rows tr[data-mid] .t-title");
  await page.click("#rows tr[data-mid] .t-title");
  await page.waitForSelector("#d-desc .d-text");
  const desc = await page.evaluate(() => {
    const box = document.querySelector("#d-desc .d-text");
    return { text: box.textContent, bold: [...box.querySelectorAll("b")].map((b) => b.textContent),
             links: [...box.querySelectorAll("a")].map((a) => [a.getAttribute("href"), a.textContent, a.rel, a.target]),
             other: [...box.querySelectorAll("*")].map((e) => e.tagName).filter((n) => !["B", "A"].includes(n)),
             attrs: [...box.querySelectorAll("a")].flatMap((a) => a.getAttributeNames()), hacked: window.hacked ?? null };
  });
  const cmts = async () => page.evaluate(() => ({ text: document.querySelector("#d-cmts").textContent,
    err: document.querySelector("#d-cmts .err-text")?.textContent || "",
    links: [...document.querySelectorAll("#d-cmts .cmt-b a")].map((a) => [a.getAttribute("href"), a.textContent, a.rel, a.target]),
    bold: [...document.querySelectorAll("#d-cmts .cmt-b b")].map((b) => b.textContent),
    busy: !!document.querySelector("#d-cmts [data-fetch-cmts]").disabled }));
  mode = "found";
  await page.click("#d-cmts [data-fetch-cmts]");
  await page.waitForTimeout(700);
  const waiting = await cmts();
  await page.waitForFunction(() => !document.querySelector("#d-cmts [data-fetch-cmts]").disabled, null, { timeout: 15000 });
  const found = await cmts();
  mode = "broken";
  await page.click("#d-cmts [data-fetch-cmts]");
  await page.waitForFunction(() => !document.querySelector("#d-cmts [data-fetch-cmts]").disabled, null, { timeout: 15000 });
  const broken = await cmts();
  await browser.close();
  console.log(JSON.stringify({ desc, waiting, found, broken, posts, errors }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_description_shows_markup_and_lost_connection_finds_the_comments(demo_url, tmp_path):
    out = _run_js(tmp_path, "spot.js", DETAIL_JS, demo_url)
    assert not out["errors"], out["errors"]
    desc = out["desc"]
    assert desc["bold"] == ["vet"] and "[b]" not in desc["text"] and "[url" not in desc["text"], desc
    assert "[COLOR" not in desc["text"] and "rood" in desc["text"] and "\nregel twee" in desc["text"], desc
    # Een link alleen naar http of https. Een aanhalingsteken in het adres blijft deel van het adres: er komt geen
    # eigenschap bij (zie attrs hieronder). De rest blijft tekst.
    assert desc["links"] == [["https://example.org/a?b=1&c=2", "een link", "noopener noreferrer", "_blank"],
                             ["http://example.org/q", "aanhaling", "noopener noreferrer", "_blank"],
                             ['https://example.org/"onmouseover="window.hacked=2', "x", "noopener noreferrer", "_blank"]], desc
    assert sorted(set(desc["attrs"])) == ["href", "rel", "target"] and not desc["other"] and desc["hacked"] is None, desc
    assert "javascript:alert(1)" in desc["text"] and "<img src=x" in desc["text"], desc
    # De verbinding valt weg: eerst blijft de knop op bezig staan, daarna staan de reacties er, zonder foutmelding
    assert out["waiting"]["busy"] and not out["waiting"]["err"], out["waiting"]
    assert "Kwam toch binnen" in out["found"]["text"] and not out["found"]["err"], out["found"]
    # Sinds 10.1 ook links in een reactie, met of zonder code eromheen. Leestekens en haakjes van de zin horen er niet
    # bij, haakjes in het adres zelf wel; iets anders dan http of https blijft tekst.
    rest = ["noopener noreferrer", "_blank"]
    assert out["found"]["links"] == [["https://example.org/uitleg", "de uitleg", *rest]] + [
        [u, u, *rest] for u in ("https://example.org/a_(b)?x=1&y=2", "http://example.org/los", "http://example.org/q",
                                "http://example.org/vet")], out["found"]
    assert out["found"]["bold"] == ["http://example.org/vet"] and "[" not in out["found"]["text"], out["found"]
    assert "nohttp://example.org/ javascript:alert(1) http://" in out["found"]["text"], out["found"]
    # Komen ze niet, dan een Nederlandse melding in plaats van de tekst van de browser
    assert "verbinding met Spotvervanger viel weg" in out["broken"]["err"], out["broken"]
    assert "fetch" not in out["broken"]["err"].lower() and out["posts"] == 2, out


# Sinds 9.6.4: typ je op een iPhone een reactie, dan staat het hele reactievak (tekst, naam, Plaatsen) vast boven het
# schermtoetsenbord, hoe ver het spotvenster ook gescrold is. Chromium heeft geen schermtoetsenbord: hier krijgt de
# pagina een nagemaakt visualViewport dat we zelf kleiner maken en verschuiven, zoals iOS dat doet. Het scherm waar de
# opmaak mee rekent is hoger (891) dan wat je ziet (812), zoals in de app op het beginscherm. Of het op een echte
# iPhone goed gaat, is alleen daar te zien.
KEYBOARD_JS = r"""
const FULL = 891, SEEN = 812;
(async () => {
  const browser = await launch();
  const out = [];
  // naam, hoe ver iOS het beeld verschuift, zichtbare hoogte met toetsenbord, meldt iOS de verandering?
  for (const [name, top, height, told] of [["bovenaan", 0, 477, true], ["verschoven", 240, 477, true], ["zonder melding", 0, 403, false]]) {
    const ctx = await browser.newContext({ viewport: { width: 402, height: FULL }, hasTouch: true, isMobile: true });
    await ctx.addInitScript((seen) => {
      const real = CSS.supports.bind(CSS);
      CSS.supports = (a, b) => (a === "-webkit-touch-callout" ? true : b === undefined ? real(a) : real(a, b));
      const vv = new EventTarget();
      Object.assign(vv, { offsetTop: 0, offsetLeft: 0, height: seen, width: 402, scale: 1 });
      Object.defineProperty(window, "visualViewport", { value: vv });
      window.__vv = (o, told) => { Object.assign(vv, o); if (told) vv.dispatchEvent(new Event("resize")); };
    }, SEEN);
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid] .t-title");
    await page.click("#rows tr[data-mid] .t-title");
    await page.waitForSelector("#d-post textarea");
    await page.waitForTimeout(500);
    const look = () => page.evaluate(() => {
      const r = (sel) => { const b = document.querySelector(sel).getBoundingClientRect(); return [Math.round(b.top), Math.round(b.bottom)]; };
      const d = document.querySelector("#drawer");
      return { drawer: r("#drawer"), parts: [r("#d-post"), r("#d-post textarea"), r('#d-post [name="name"]'), r("#d-post [data-post-send]")],
               stick: d.classList.contains("kb-stick"), room: d.classList.contains("kb-room"), pad: getComputedStyle(d).paddingBottom };
    });
    await page.focus("#d-post textarea");
    await page.waitForTimeout(150);
    await page.evaluate(({ top, height, told }) => window.__vv({ offsetTop: top, height }, told), { top, height, told });
    await page.waitForTimeout(told ? 400 : 1200);
    const seen = [];
    for (const y of [null, 0, 99999, 120]) {     // daarna scrolt iOS (of jij) het venster nog: het vak blijft staan
      if (y !== null) await page.evaluate((y) => { document.querySelector("#drawer").scrollTop = y; }, y);
      await page.waitForTimeout(80);
      seen.push(await look());
    }
    await page.focus('#d-post [name="name"]');
    await page.waitForTimeout(300);
    seen.push(await look());
    await page.evaluate(() => { document.activeElement.blur(); window.__vv({ offsetTop: 0, height: 812 }, true); });
    await page.waitForTimeout(700);
    out.push({ name, top, bottom: top + height, seen, after: await look(), errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_comment_box_stays_above_the_keyboard_on_an_iphone(demo_url, tmp_path):
    out = _run_js(tmp_path, "toetsenbord.js", KEYBOARD_JS, demo_url)
    assert [s["name"] for s in out] == ["bovenaan", "verschoven", "zonder melding"]
    for s in out:
        assert not s["errors"], s
        for look in s["seen"]:
            assert look["stick"] and look["drawer"] == [s["top"], s["bottom"]], (s["name"], look)
            for top, bottom in look["parts"]:  # tekst, naam en Plaatsen: alles binnen wat je boven het toetsenbord ziet
                assert s["top"] <= top and bottom <= s["bottom"], (s["name"], look)
        # Toetsenbord weg: het venster is weer zoals het was
        assert not s["after"]["stick"] and not s["after"]["room"] and s["after"]["pad"] != "0px", s["after"]
        assert s["after"]["drawer"] == [0, 891], s["after"]



# Sinds 10.0: op een breed scherm schuift de lijst in, naast een geopende spot in plaats van eronder, zodat grootte,
# leeftijd en de knoppen in beeld blijven. De rij van de open spot krijgt een kleur. En een nieuwe spot valt meer op
# (een gekleurd streepje links en een andere achtergrond), ook in het donkere thema: alleen dikgedrukt was daar te
# weinig.
WIDE_JS = r"""
const screens = [
  { name: "breed", width: 1920, height: 1000 },
  { name: "laptop", width: 1536, height: 864 },
  { name: "smal", width: 1366, height: 768 },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height } });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid] .t-title");
    await page.waitForTimeout(400);
    const look = () => page.evaluate(() => {
      const box = (sel) => { const e = document.querySelector(sel); const b = e.getBoundingClientRect();
        return { left: Math.round(b.left), right: Math.round(b.right), width: Math.round(b.width), shown: b.width > 0 }; };
      const open = [...document.querySelectorAll("#rows tr.open")];
      return { main: box("main.main"), table: box("#view-list table.spots"), drawer: box("#drawer"),
               title: box("#rows tr[data-mid] td.t-title"), size: box("#rows tr[data-mid] td.c-size"),
               age: box("#rows tr[data-mid] td.c-age"), act: box("#rows tr[data-mid] td.c-act"),
               genre: box("#rows tr[data-mid] td.c-genre"), poster: box("#rows tr[data-mid] td.c-poster"),
               genreHead: box("#list-head-row th.c-genre"),
               open: open.map((r) => r.dataset.mid), bodyOpen: document.body.classList.contains("drawer-open"),
               openColor: open[0] ? getComputedStyle(open[0].querySelector("td.t-title")).backgroundColor : "" };
    });
    const before = await look();
    // Kleuren van een nieuwe en een gewone rij, licht en donker
    const colors = {};
    for (const theme of ["light", "dark"]) {
      colors[theme] = await page.evaluate((theme) => {
        document.documentElement.dataset.theme = theme;
        const fresh = document.querySelector("#rows tr.new:not(.variant)");
        const plain = document.querySelector("#rows tr[data-mid]:not(.new):not(.variant)");
        const bg = (el) => getComputedStyle(el).backgroundColor;
        return { fresh: !!fresh, plain: !!plain, newRow: fresh && bg(fresh), plainRow: plain && bg(plain),
                 panel: bg(document.querySelector("#view-list table.spots")),
                 stripe: fresh && getComputedStyle(fresh.querySelector("td")).boxShadow,
                 plainStripe: plain && getComputedStyle(plain.querySelector("td")).boxShadow,
                 weight: fresh && getComputedStyle(fresh.querySelector(".t-name")).fontWeight };
      }, theme);
    }
    await page.evaluate(() => { delete document.documentElement.dataset.theme; });
    const mid = await page.evaluate(() => document.querySelector("#rows tr[data-mid]").dataset.mid);
    await page.click("#rows tr[data-mid] .t-title");
    await page.waitForSelector("#d-post textarea");
    await page.waitForTimeout(400);
    const opened = await look();
    // Een andere spot aanklikken in de lijst ernaast: het venster wisselt, de kleur verhuist mee
    let second = null;
    if (opened.main.right <= opened.drawer.left) {
      const next = await page.evaluate(() => document.querySelectorAll("#rows tr[data-mid]")[1].dataset.mid);
      await page.click(`#rows tr[data-mid="${next}"] .t-title`);
      await page.waitForTimeout(500);
      second = { want: next, ...(await look()) };
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
    const closed = await look();
    out.push({ screen: s.name, width: s.width, mid, before, opened, second, closed, colors, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_list_slides_in_next_to_an_open_spot_and_new_spots_stand_out(demo_url, tmp_path):
    wide, laptop, narrow = _run_js(tmp_path, "breed.js", WIDE_JS, demo_url)
    assert (wide["screen"], laptop["screen"], narrow["screen"]) == ("breed", "laptop", "smal")
    for s in (wide, laptop, narrow):
        assert not s["errors"], s["errors"]
        before, opened, closed = s["before"], s["opened"], s["closed"]
        assert not before["drawer"]["shown"] and not before["bodyOpen"] and before["open"] == []
        assert opened["drawer"]["shown"] and opened["drawer"]["width"] == 560 and opened["bodyOpen"]
        assert opened["open"] == [s["mid"]], opened["open"]  # de rij van de open spot heeft een kleur
        # Dicht: alles weer zoals het was
        assert closed["main"] == before["main"] and closed["table"] == before["table"], (before, closed)
        assert closed["open"] == [] and not closed["bodyOpen"] and closed["genre"]["shown"]
    for s in (wide, laptop):  # de lijst staat naast het venster: alles wat ertoe doet is nog te zien
        opened = s["opened"]
        assert opened["main"]["right"] <= opened["drawer"]["left"], opened
        assert opened["table"]["right"] <= opened["drawer"]["left"], opened
        for col in ("size", "age", "act"):
            assert opened[col]["shown"] and opened[col]["right"] <= opened["drawer"]["left"], (col, opened)
        assert opened["title"]["width"] >= 250, opened["title"]
        assert s["second"] and s["second"]["open"] == [s["second"]["want"]], s["second"]
        assert s["second"]["drawer"]["shown"]
    assert wide["opened"]["genre"]["shown"] and wide["opened"]["poster"]["shown"]  # ruimte genoeg: alle kolommen
    # Minder breed: genre en afzender wijken zolang de spot open is (kop en rijen samen)
    assert not laptop["opened"]["genre"]["shown"] and not laptop["opened"]["poster"]["shown"]
    assert not laptop["opened"]["genreHead"]["shown"]
    # Smaller dan 1500 px: zoals het was, het venster over de lijst
    assert narrow["opened"]["main"] == narrow["before"]["main"] and narrow["opened"]["table"] == narrow["before"]["table"]
    assert narrow["opened"]["main"]["right"] > narrow["opened"]["drawer"]["left"]
    # Een nieuwe spot: andere achtergrond dan een gewone rij en een streepje links, licht en donker
    colors = wide["colors"]
    for theme in ("light", "dark"):
        c = colors[theme]
        assert c["fresh"] and c["plain"], "de demo heeft nieuwe en gewone spots nodig"
        assert c["newRow"] not in (c["plainRow"], c["panel"], "rgba(0, 0, 0, 0)"), c
        assert c["stripe"] != "none" and "inset" in c["stripe"] and c["plainStripe"] == "none", c
        assert c["weight"] in ("700", "bold"), c
    assert colors["light"]["newRow"] != colors["dark"]["newRow"]
    assert wide["opened"]["openColor"] not in ("", "rgba(0, 0, 0, 0)")


# Sinds 10.0b3: de opmaak van omschrijvingen en reacties (descHtml in app.js, met bbcode erin) met tienduizenden willekeurige
# teksten, in de echte pagina. Er mag alleen uitkomen wat de app zelf maakt: vet, schuin, onderstreept, een citaat,
# een smiley en een link naar http of https, elk met alleen de eigenschappen die daarbij horen. De teksten zijn elke
# keer dezelfde (een vast begingetal), dus een fout komt bij een tweede keer draaien precies zo terug. Twee soorten:
# losse stukjes door elkaar, en teksten waar altijd een link in zit met van alles in en om het adres.
FUZZ_JS = r"""
const N = parseInt(process.argv[3], 10);
(async () => {
  const browser = await launch();
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(url);
  await page.waitForFunction(() => typeof descHtml === "function" && typeof bbcode === "function");
  const out = await page.evaluate((N) => {
    const tokens = ["<", ">", '"', "'", "&", "&lt;", "&quot;", "&#x22;", "[url]", "[url=", '[url="', "]", "[/url]", "[b]", "[/b]",
      "[i]", "[/i]", "[u]", "[/u]", "[quote]", '[quote="', '"]', "[/quote]", "[br]", "[img=cool]", "[img=wink]", "[img=x]",
      "[img=", "[color=red]", "[/color]", "[size=", "[center]", "http://x.nl/", "https://y.nl/a?b=c&d=e",
      "javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "HTTP://Z/", " ", "\n", "\t",
      "onmouseover=alert(1)", "onerror=", "style=", "src=", "href=", "<script>", "</script>",
      "<img src=x onerror=alert(1)>", "<svg/onload=alert(1)>", "a", "tekst", "=", "/", "\\", "`", "\u0000", "\u202e",
      "\uE000", "\uE0000\uE001", "\uE001", "%22", "%3C", "//", ":", ";", "(", ")", "{", "}", "[", "[/", "*", "#"];
    const allowed = { A: ["href", "rel", "target"], B: [], I: [], U: [], SPAN: ["title"], BLOCKQUOTE: ["class"] };
    const run = (seed, make) => {
      const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
      const pick = (k) => { let r = ""; for (let i = 0; i < k; i++) r += tokens[Math.floor(rnd() * tokens.length)]; return r; };
      const tags = {}, wrong = [];
      const tpl = document.createElement("template");
      for (let n = 0; n < N; n++) {
        const text = make(rnd, pick);
        for (const [kind, html] of [["omschrijving", descHtml(text)], ["opmaak", bbcode(smileys(esc(text)))]]) {
          tpl.innerHTML = html;
          for (const el of tpl.content.querySelectorAll("*")) {
            tags[el.tagName] = (tags[el.tagName] || 0) + 1;
            const ok = allowed[el.tagName];
            let odd = !ok ? "element" : [...el.attributes].map((a) => a.name).find((name) => !ok.includes(name)) || "";
            if (!odd && el.tagName === "A" && !/^https?:\/\/\S+$/i.test(el.getAttribute("href") || "")) odd = "adres";
            if (!odd && el.tagName === "A" && (el.rel !== "noopener noreferrer" || el.target !== "_blank")) odd = "rel";
            if (odd && wrong.length < 5) wrong.push({ kind, text, html, tag: el.tagName, odd });
          }
          // De twee tekens waarmee descHtml de plek van een link onthoudt, blijven nooit in de omschrijving staan
          if (kind === "omschrijving" && /[\uE000\uE001]/.test(html) && wrong.length < 5) wrong.push({ kind, text, html, odd: "merkteken" });
        }
      }
      return { tags, wrong };
    };
    const noSpace = (x) => x.replace(/\s/g, "");
    return {
      loose: run(12345, (rnd, pick) => pick(1 + Math.floor(rnd() * 14))),
      links: run(54321, (rnd, pick) => {
        const before = pick(Math.floor(rnd() * 3)), after = pick(Math.floor(rnd() * 3));
        const addr = (rnd() < 0.5 ? "http://x.nl/" : "https://y.nl/?q=") + noSpace(pick(Math.floor(rnd() * 5)));
        const label = rnd() < 0.5 ? pick(1 + Math.floor(rnd() * 4)) : addr;
        const form = Math.floor(rnd() * 4);
        return before + (form === 0 ? `[url=${addr}]${label}[/url]` : form === 1 ? `[url]${addr}[/url]`
          : form === 2 ? `[url="${addr}"]${label}[/url]` : `[b][url]${addr}[/url][/b]`) + after;
      }),
    };
  }, N);
  await browser.close();
  console.log(JSON.stringify({ ...out, errors }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_markup_of_random_texts_is_only_what_the_app_makes(demo_url, tmp_path):
    count = 50000
    out = _run_js(tmp_path, "willekeurig.js", FUZZ_JS, demo_url, str(count), timeout=300)
    assert not out["errors"], out["errors"]
    loose, links = out["loose"], out["links"]
    assert loose["wrong"] == [] and links["wrong"] == [], (loose["wrong"], links["wrong"])
    # De proef stelt alleen iets voor als de opmaak ook echt ontstaat: alle soorten komen voor, en bijna elke tekst
    # van de tweede soort levert een link op
    for tag in ("A", "B", "I", "U", "SPAN", "BLOCKQUOTE"):
        assert loose["tags"].get(tag, 0) > 0, loose["tags"]
    assert links["tags"].get("A", 0) > count // 2, links["tags"]


# Sinds 10.0b3, drie wensen van een gebruiker. (1) Een kruisje in het zoekveld: het staat er alleen als er tekst staat,
# en een klik maakt het veld leeg en toont meteen weer alles. (2) Het vinkje "Varianten samenvoegen" staat na
# opnieuw laden zoals je het achterliet (het stond altijd weer aan). (3) Bij Instellingen heeft elke categorie een
# eigen veld; die voor boeken, muziek enz. zitten ingeklapt en klappen open als daar iets is ingevuld.
WISHES_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800 },
  { name: "telefoon", width: 402, height: 874 },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" });
    const page = await ctx.newPage();
    const errors = [], asked = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("request", (r) => { if (r.url().includes("/api/spots?")) asked.push(new URL(r.url()).searchParams); });
    const rows = () => page.evaluate(() => document.querySelectorAll("#rows tr[data-mid]").length);
    const settle = async (n) => {
      await page.waitForFunction((want) => document.querySelectorAll("#rows tr[data-mid]").length === want, n);
      return rows();
    };
    const look = () => page.evaluate(() => {
      const q = document.querySelector("#q"), x = document.querySelector("#q-clear");
      const a = q.getBoundingClientRect(), b = x.getBoundingClientRect();
      return { value: q.value, q: state.q, shown: getComputedStyle(x).display !== "none", size: Math.round(b.width),
               inside: b.left > a.left + a.width / 2 && b.right <= a.right && b.top >= a.top && b.bottom <= a.bottom,
               focus: document.activeElement === q };
    });
    const menu = async () => {
      if (await page.isVisible("#btn-menu")) { await page.click("#btn-menu"); await page.waitForTimeout(400); }
    };
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForTimeout(300);
    await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));  // de welkomstmelding
    const all = await rows();

    // (1) Het kruisje
    const empty = await look();
    await page.fill("#q", "Diepzee");
    await page.waitForFunction(() => state.q === "Diepzee" && document.querySelector("#list-title").textContent.includes("Diepzee"));
    await page.waitForTimeout(300);
    const typed = { ...(await look()), rows: await rows() };
    // Chrome en Safari zetten zelf ook een kruisje in een zoekveld; dat mag er niet naast staan. Een foto van het
    // stukje links van ons kruisje is daarom gelijk aan die met het kruisje van de browser uitdrukkelijk weg, en
    // anders dan die met het kruisje van de browser uitdrukkelijk aan (zo is te zien dat de proef iets meet).
    const strip = async (css) => {
      // (een regel erbij in het eigen stijlblad: een los stukje stijl houdt de app tegen)
      const at = css ? await page.evaluate((rule) => document.styleSheets[0].insertRule(rule, document.styleSheets[0].cssRules.length),
                                           `#q::-webkit-search-cancel-button { ${css} }`) : -1;
      const clip = await page.evaluate(() => {
        const q = document.querySelector("#q").getBoundingClientRect();
        const x = document.querySelector("#q-clear").getBoundingClientRect();
        return { x: Math.round(x.left) - 44, y: Math.round(q.top) + 4, width: 40, height: Math.round(q.height) - 8 };
      });
      const shot = (await page.screenshot({ clip })).toString("base64");
      if (at >= 0) await page.evaluate((n) => document.styleSheets[0].deleteRule(n), at);
      return shot;
    };
    const own = await strip("");
    const twin = { none: own === await strip("display: none !important;"),
                   forced: own === await strip("display: block !important; -webkit-appearance: auto !important; appearance: auto !important; opacity: 1 !important;") };
    await page.click("#q-clear");
    const cleared = { rows: await settle(all), ...(await look()) };
    // Typen en meteen op het kruisje, vóór het zoeken na een tel begint: er volgt geen zoekopdracht alsnog
    await page.type("#q", "Krimp");
    await page.click("#q-clear");
    await page.waitForTimeout(600);
    const quick = { ...(await look()), rows: await rows(), searched: asked.some((p) => p.get("q") === "Krimp") };

    // (2) Varianten samenvoegen
    await menu();
    const first = await page.isChecked("#f-group");
    await page.uncheck("#f-group");
    await page.waitForFunction((n) => document.querySelectorAll("#rows tr[data-mid]").length > n, all);
    const loose = await rows();
    await page.reload();
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForTimeout(400);
    const kept = { checked: await page.evaluate(() => document.querySelector("#f-group").checked),
                   group: await page.evaluate(() => state.group), rows: await rows(), asked: asked.at(-1).get("group"),
                   dot: await page.evaluate(() => !document.querySelector("#menu-dot").classList.contains("hidden")) };
    await menu();
    await page.check("#f-group");
    await settle(all);
    await page.reload();
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForTimeout(400);
    const back = { checked: await page.evaluate(() => document.querySelector("#f-group").checked), rows: await rows(),
                   asked: asked.at(-1).get("group"),
                   dot: await page.evaluate(() => !document.querySelector("#menu-dot").classList.contains("hidden")) };

    // (3) Instellingen: de velden per categorie
    const boxes = () => page.evaluate(() => {
      const seen = (el) => !!el && el.checkVisibility();   // ook niet in een ingeklapt deel
      const f = document.querySelector("#settings-form");
      return { open: [...document.querySelectorAll("#dl-box details")].map((d) => d.open),
               boeken: seen(f.elements.sab_cat_boeken), films: seen(f.elements.sab_cat_films),
               fields: ["sab_cat_", "nzbget_cat_", "nzb_dir_"].map((p) => ["boeken", "muziek", "spellen", "applicaties", "erotiek"]
                 .every((c) => f.elements[p + c] instanceof HTMLInputElement)),
               hints: [...document.querySelectorAll("#dl-box p.hint[data-dl]")].map((p) => [p.dataset.dl, seen(p)]) };
    });
    const openSettings = async () => {
      await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));
      await page.click("#btn-settings");
      await page.waitForSelector("#settings:not(.hidden)");
      await page.waitForTimeout(300);
    };
    await openSettings();
    const closed = await boxes();
    await page.click('#dl-box [data-dl~="sabnzbd"] summary');
    await page.fill('#settings-form [name="sab_cat_boeken"]', "boeken");
    const opened = await boxes();
    await page.click("#settings-form .modal-actions button");
    await page.waitForSelector("#settings", { state: "hidden" });
    await openSettings();
    const again = { ...(await boxes()), value: await page.inputValue('#settings-form [name="sab_cat_boeken"]') };
    await page.fill('#settings-form [name="sab_cat_boeken"]', "");   // weer zoals het was
    await page.click("#settings-form .modal-actions button");
    await page.waitForSelector("#settings", { state: "hidden" });

    out.push({ screen: s.name, all, empty, typed, twin, cleared, quick, first, loose, kept, back, closed, opened, again, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_search_cross_remembered_variants_and_fields_per_category(demo_url, tmp_path):
    out = _run_js(tmp_path, "wensen.js", WISHES_JS, demo_url)
    assert [s["screen"] for s in out] == ["pc", "telefoon"]
    for s in out:
        assert not s["errors"], s
        # (1) Zonder tekst geen kruisje; met tekst staat het rechts in het veld, groot genoeg om te raken
        assert not s["empty"]["shown"] and s["empty"]["value"] == "", s["empty"]
        assert s["typed"]["shown"] and s["typed"]["inside"] and s["typed"]["q"] == "Diepzee", s["typed"]
        assert 0 < s["typed"]["rows"] < s["all"] and s["typed"]["size"] >= (36 if s["screen"] == "telefoon" else 28), s
        assert s["twin"] == {"none": True, "forced": False}, s["twin"]   # geen tweede kruisje van de browser ernaast
        # Eén klik: veld leeg, alles staat er weer, het kruisje is weg en de cursor staat in het veld
        assert s["cleared"] == {"rows": s["all"], "value": "", "q": "", "shown": False, "size": 0, "inside": False,
                                "focus": True}, s["cleared"]
        assert s["quick"]["value"] == "" and s["quick"]["q"] == "" and s["quick"]["rows"] == s["all"], s["quick"]
        assert not s["quick"]["searched"] and not s["quick"]["shown"], s["quick"]
        # (2) Uitgezet blijft uitgezet na opnieuw laden (meer regels: elke variant apart), en weer aangezet ook
        assert s["first"] is True and s["loose"] > s["all"], s
        # (de stip op de menuknop van de telefoon zegt dat er links iets anders staat dan gewoonlijk)
        assert s["kept"] == {"checked": False, "group": False, "rows": s["loose"], "asked": "false", "dot": True}, s["kept"]
        assert s["back"] == {"checked": True, "rows": s["all"], "asked": "true", "dot": False}, s["back"]
        # (3) Elke categorie heeft een veld bij SABnzbd, NZBGet en de map. Ingeklapt zolang er niets is ingevuld;
        # films en series staan er gewoon. Is er iets ingevuld, dan staat dat deel de volgende keer open.
        assert s["closed"]["open"] == [False, False, False] and s["closed"]["fields"] == [True, True, True], s["closed"]
        assert s["closed"]["films"] and not s["closed"]["boeken"], s["closed"]
        assert s["closed"]["hints"] == [["sabnzbd", True], ["embedded", False]], s["closed"]  # de uitleg bij deze keuze
        assert s["opened"]["open"] == [True, False, False] and s["opened"]["boeken"], s["opened"]
        assert s["again"]["open"] == [True, False, False] and s["again"]["boeken"] and s["again"]["value"] == "boeken", s["again"]


# Sinds 10.0b4: het kruisje van een geopende spot blijft in beeld terwijl je scrolt. Het zat vast aan de bovenkant van
# de spot: bij een lange spot of veel reacties moest je eerst helemaal terug naar boven, en op een telefoon is er geen
# andere manier om de spot te sluiten. De proef klikt daarom op de plek op het scherm waar het kruisje stond, niet op
# het kruisje zelf (dan zou de browser er eerst naartoe scrollen en zag je het verschil niet).
CLOSE_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800, touch: false },
  { name: "breed", width: 1700, height: 900, touch: false },
  { name: "telefoon", width: 402, height: 874, touch: true },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL", hasTouch: s.touch });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    const open = async () => {
      await page.click("#rows tr[data-mid] .t-title");
      await page.waitForFunction(() => state.detail && state.detail.cmts);   // de reacties komen als laatste binnen
    };
    const look = () => page.evaluate(() => {
      const d = document.querySelector("#drawer"), btn = d.querySelector(".close"), h3 = d.querySelector("h3");
      const r = (el) => { const b = el.getBoundingClientRect(); return { left: Math.round(b.left), top: Math.round(b.top), right: Math.round(b.right), bottom: Math.round(b.bottom) }; };
      const c = r(btn), cs = getComputedStyle(btn);
      return { hidden: d.classList.contains("hidden"), bodyOpen: document.body.classList.contains("drawer-open"),
               scrollTop: Math.round(d.scrollTop), room: d.scrollHeight - d.clientHeight, drawer: r(d), cross: c,
               title: r(h3), titlePad: parseFloat(getComputedStyle(h3).paddingRight), pad: parseFloat(getComputedStyle(d).paddingTop),
               size: [c.right - c.left, c.bottom - c.top], label: btn.title,
               onTop: document.elementFromPoint((c.left + c.right) / 2, (c.top + c.bottom) / 2) === btn,
               scrolled: btn.parentNode.classList.contains("scrolled"), plain: cs.backgroundColor === "rgba(0, 0, 0, 0)",
               ring: cs.boxShadow !== "none" };
    });
    const scroll = async (y) => {
      await page.evaluate((y) => { const d = document.querySelector("#drawer"); d.scrollTop = y === null ? d.scrollHeight : y; }, y);
      await frame(page);
      await page.waitForTimeout(250);
      return look();
    };
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid] .t-title");
    await page.waitForTimeout(300);
    await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));  // de welkomstmelding
    await open();
    // Een lange spot: veel tekst onder de reacties (de voorbeeldspots zijn kort)
    await page.evaluate(() => {
      const more = document.createElement("div");
      more.className = "d-text";
      more.textContent = Array.from({ length: 150 }, (_, i) => `Regel ${i + 1} van een lange spot, breed genoeg om tot de rechterrand te lopen.`).join(" ");
      document.querySelector("#drawer-body").append(more);
    });
    const rest = await look();
    const mid = await scroll(400);
    const end = await scroll(null);
    // Klikken waar het kruisje stond toen de spot openging: de spot gaat dicht
    await page.mouse.click((rest.cross.left + rest.cross.right) / 2, (rest.cross.top + rest.cross.bottom) / 2);
    await page.waitForTimeout(250);
    const closed = await look();
    let again = null;
    if (closed.hidden) {   // opnieuw geopend: weer bovenaan, het kruisje weer zonder achtergrond
      await open();
      again = await look();
    }
    out.push({ screen: s.name, rest, mid, end, closed, again, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_close_cross_of_an_opened_spot_stays_in_view(demo_url, tmp_path):
    out = _run_js(tmp_path, "sluiten.js", CLOSE_JS, demo_url)
    assert [s["screen"] for s in out] == ["pc", "breed", "telefoon"]
    for s in out:
        assert not s["errors"], s
        rest, mid, end = s["rest"], s["mid"], s["end"]
        # Net geopend: het kruisje staat rechtsboven in het venster, naast de titel en niet eroverheen, zonder eigen
        # achtergrond. Op de telefoon is het groot genoeg voor een duim. De inhoud begint waar hij altijd begon.
        assert not rest["hidden"] and rest["bodyOpen"] and rest["scrollTop"] == 0 and rest["room"] > 1500, rest
        assert rest["drawer"]["top"] <= rest["cross"]["top"] <= rest["drawer"]["top"] + 12, rest
        assert rest["drawer"]["right"] - 20 <= rest["cross"]["right"] <= rest["drawer"]["right"], rest
        assert min(rest["size"]) >= (44 if s["screen"] == "telefoon" else 36), rest
        assert (rest["cross"]["left"] + rest["cross"]["right"]) / 2 > rest["title"]["right"] - rest["titlePad"], rest
        assert rest["title"]["top"] == rest["drawer"]["top"] + rest["pad"], rest
        assert rest["onTop"] and rest["plain"] and not rest["ring"] and not rest["scrolled"] and rest["label"] == "Sluiten", rest
        # Omlaag gescrold, halverwege en helemaal onderaan: de titel is uit beeld, het kruisje staat nog op dezelfde
        # plek, bovenop de tekst, nu met een eigen achtergrond en een rand
        for seen in (mid, end):
            assert seen["scrollTop"] >= 400 and seen["title"]["bottom"] < seen["drawer"]["top"], seen
            assert seen["cross"] == rest["cross"] and seen["onTop"], (s["screen"], seen, rest)
            assert seen["scrolled"] and not seen["plain"] and seen["ring"], seen
        assert end["scrollTop"] == end["room"] > mid["scrollTop"], end
        # Eén klik op die plek sluit de spot, ook van helemaal onderaan
        assert s["closed"]["hidden"] and not s["closed"]["bodyOpen"], s["closed"]
        again = s["again"]
        assert not again["hidden"] and again["scrollTop"] == 0 and again["cross"] == rest["cross"], again
        assert again["plain"] and not again["ring"] and not again["scrolled"], again


# Sinds 10.0b5: met de instelling 'Afbeelding tonen als je een titel aanwijst' verschijnt de afbeelding van een spot
# als de muis in de lijst even op de titel blijft staan. Elke afbeelding kost een vraag aan de Usenet-server van de
# gebruiker. De proef telt daarom vooral wat er gevraagd wordt: niets met de instelling uit, niets bij snel langs de
# titels gaan, niets bij aanraken of scrollen, nooit twee tegelijk en niet twee keer dezelfde. De voorbeeldspots
# hebben geen afbeelding: de browser krijgt hier een nagemaakte (of 'geen afbeelding') in plaats van het antwoord
# van de app. Tijden komen uit de pagina zelf (window.__log), zodat een trage testmachine de uitslag niet verandert.
HOVER_PNG = ("iVBORw0KGgoAAAANSUhEUgAAAMgAAAEsCAIAAAAJmGvpAAACI0lEQVR42u3SQQkAAAgEwYtjJtMZ1RKCn4FJsGyqB85FAoyFsTAWGAtjYSwwFsbC"
             "WGAsjIWxwFgYC2OBsTAWxgJjYSyMBcbCWBgLjIWxMBYYC2NhLDAWxsJYYCyMhbHAWBgLY4GxMBbGAmNhLIwFxsJYGAuMhbEwFhgLY2EsMBbGwlhg"
             "LIyFscBYGAtjgbEwFsYCY2EsjAXGwlgYC4yFsTAWGAtjYSwwFsbCWGAsjIWxwFgYC2NhLBUwFsbCWGAsjIWxwFgYC2OBsTAWxgJjYSyMBcbCWBgL"
             "jIWxMBYYC2NhLDAWxsJYYCyMhbHAWBgLY4GxMBbGAmNhLIwFxsJYGAuMhbEwFhgLY2EsMBbGwlhgLIyFscBYGAtjgbEwFsYCY2EsjAXGwlgYC4yF"
             "sTAWGAtjYSwwFsbCWGAsjIWxwFgYC2OBsTAWxsJYKmAsjIWxwFgYC2OBsTAWxgJjYSyMBcbCWBgLjIWxMBYYC2NhLDAWxsJYYCyMhbHAWBgLY4Gx"
             "MBbGAmNhLIwFxsJYGAuMhbEwFhgLY2EsMBbGwlhgLIyFscBYGAtjgbEwFsYCY2EsjAXGwlgYC4yFsTAWGAtjYSwwFsbCWGAsjIWxwFgYC2OBsTAW"
             "xgJjYSyMhbEkwFgYC2OBsTAWxgJjYSyMBcbCWBgLjIWxMBYYC2NhLDAWxsJYYCyMhbHAWBgLY4GxMBbGAmNhLIwFxsJYGAuMhbEwFhiLfwuJL5BI"
             "7LLnpQAAAABJRU5ErkJggg==")   # 200 x 300 punten, effen blauw
HOVER_JS = r"""
const png = Buffer.from(process.argv[3], "base64");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// In de pagina: wanneer de muis (echt, niet nagemaakt) op een andere rij kwam en wanneer het kaartje kwam of ging.
// Bij het komen ook of de afbeelding er op dat moment al in stond.
const logger = () => addEventListener("DOMContentLoaded", () => {
  window.__log = [];
  // Het eerste onderdeel van die soort in een titel dat helemaal te zien is (een lange titel kapt de kolom af)
  window.__part = (sel) => {
    for (const el of document.querySelectorAll("#rows tr[data-mid] td.t-title " + sel)) {
      const r = el.getBoundingClientRect(), c = el.closest("td").getBoundingClientRect();
      if (r.width > 0 && r.left >= c.left && r.right <= c.right - 8) return el;
    }
    return null;
  };
  document.addEventListener("pointermove", (e) => {
    if (!e.isTrusted) return;
    const tr = e.target instanceof Element ? e.target.closest("#rows tr[data-mid]") : null;
    const mid = tr ? tr.dataset.mid : "", last = window.__log.filter((x) => x.kind === "at").pop();
    if (!last || last.mid !== mid) window.__log.push({ kind: "at", mid, t: performance.now() });
  }, true);
  new MutationObserver(() => {
    const c = document.querySelector("#hoverpic"), shown = !!c && !c.classList.contains("hidden");
    const last = window.__log.filter((x) => x.kind === "card").pop();
    if ((last ? last.shown : false) !== shown) {
      window.__log.push({ kind: "card", shown, img: shown && !!c.querySelector("img"), t: performance.now() });
    }
  }).observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });
});
(async () => {
  const browser = await launch();
  const out = { errors: [] };
  const asked = [];          // elke vraag om een afbeelding: welke spot, begin en einde
  const kind = {};           // per spot: "none" (geen afbeelding), "slow" (lang onderweg) of "slownone"; anders een afbeelding
  const start = async (opts) => {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL", ...opts });
    await ctx.addInitScript(logger);
    const page = await ctx.newPage();
    page.on("pageerror", (e) => out.errors.push(String(e)));
    await page.route("**/api/image/**", async (route) => {
      const mid = decodeURIComponent(route.request().url().split("/api/image/")[1]);
      const rec = { mid, begin: Date.now(), end: 0 }, k = kind[mid] || "";
      asked.push(rec);
      await sleep(k.startsWith("slow") ? 4000 : 150);
      rec.end = Date.now();
      const answer = k.endsWith("none") ? { status: 404, contentType: "application/json", body: '{"detail":"Geen afbeelding"}' }
        : { status: 200, contentType: "image/png", body: png };
      return route.fulfill(answer).catch(() => {});   // de pagina kan intussen dicht zijn
    });
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid] .t-title");
    await page.waitForFunction(() => typeof state !== "undefined" && !!state.status);
    await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));  // de welkomstmelding
    return { ctx, page };
  };
  // De titel van rij i: waar hij staat (in de tekst van de titel), welke spot het is en wat de browser als uitleg heeft
  const row = (page, i) => page.evaluate((i) => {
    const tr = document.querySelectorAll("#rows tr[data-mid]")[i], cell = tr.querySelector("td.t-title");
    const r = cell.querySelector(".t-name").getBoundingClientRect();
    return { mid: tr.dataset.mid, x: Math.round(r.left + 12), y: Math.round(r.top + r.height / 2), attr: cell.getAttribute("title") };
  }, i);
  const card = (page) => page.evaluate(() => {
    const c = document.querySelector("#hoverpic");
    if (!c || c.classList.contains("hidden")) return null;
    const r = c.getBoundingClientRect(), img = c.querySelector("img");
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, title: c.querySelector(".hp-title").textContent,
             img: img ? [img.naturalWidth, img.naturalHeight, Math.round(img.getBoundingClientRect().height)] : null,
             inView: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
             catchesMouse: getComputedStyle(c).pointerEvents !== "none" };
  });
  const point = async (page, p) => { await page.mouse.move(p.x - 5, p.y - 1); await page.mouse.move(p.x, p.y); };
  // Wachten tot het kaartje er staat (met of zonder afbeelding) of weg is. Zo lang als nodig: een trage testmachine
  // verandert de uitslag dan niet. Komt het niet, dan zegt de controle daarna wat er wel stond.
  const appears = (page, title, withImg) => page.waitForFunction(([title, withImg]) => {
    const c = document.querySelector("#hoverpic"), img = c && c.querySelector("img");
    return !!c && !c.classList.contains("hidden") && c.querySelector(".hp-title").textContent === title
      && (!withImg || (!!img && img.naturalWidth > 0));
  }, [title, withImg], { timeout: 15000 }).catch(() => {});
  const gone = (page) => page.waitForFunction(() => {
    const c = document.querySelector("#hoverpic");
    return !c || c.classList.contains("hidden");
  }, null, { timeout: 5000 }).catch(() => {});
  const answered = async (mid, from = 0) => {   // tot de vraag om deze afbeelding (gesteld na de eerste `from`) beantwoord is
    for (let i = 0; i < 300 && !asked.slice(from).some((a) => a.mid === mid && a.end); i++) await sleep(50);
  };
  const save = (page, values) => page.evaluate((v) => api("/api/settings", { method: "POST", body: v }), values);
  const count = () => asked.length;
  const mids = () => asked.map((a) => a.mid);
  // Een nagemaakte beweging in de pagina, voor wat de testbrowser niet zelf kan: een pen die boven het scherm zweeft,
  // en de beweging die een browser kan melden als de lijst onder een stilstaande muis doorschuift
  const fake = (page, x, y, pointerType) => page.evaluate(([x, y, pointerType]) => {
    const el = document.elementFromPoint(x, y), tr = el && el.closest("#rows tr[data-mid]");
    if (el) el.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, composed: true, pointerType, clientX: x, clientY: y }));
    return tr ? tr.dataset.mid : "";
  }, [x, y, pointerType]);
  // Een onderdeel in een titel midden in beeld zetten: waar het staat, en waar de naam in dezelfde titel staat
  const part = async (page, sel) => {
    const found = await page.evaluate((sel) => {
      const el = window.__part(sel);
      if (el) scrollBy(0, el.getBoundingClientRect().top - innerHeight / 2);
      return !!el;
    }, sel);
    if (!found) return null;
    await page.waitForTimeout(400);
    return page.evaluate((sel) => {
      const el = window.__part(sel), r = el.getBoundingClientRect();
      const cell = el.closest("td"), n = cell.querySelector(".t-name").getBoundingClientRect();
      return { mid: el.closest("tr").dataset.mid, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
               inView: r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth,
               name: { x: Math.round(n.left + 12), y: Math.round(n.top + n.height / 2) }, title: cell.getAttribute("title") };
    }, sel);
  };

  // 1. De instelling staat uit (standaard): aanwijzen doet wat het altijd deed
  let { ctx, page } = await start({});
  const first = await row(page, 0);
  await point(page, first);
  await page.waitForTimeout(1100);
  out.off = { status: await page.evaluate(() => state.status.hover_image), card: await card(page), attr: (await row(page, 0)).attr,
              title: first.attr, asked: count() };
  // Het vinkje aanzetten in Instellingen: het werkt meteen, zonder de pagina opnieuw te laden
  await page.evaluate(() => { window.__same = true; });
  await page.click("#btn-settings");
  await page.waitForSelector("#settings:not(.hidden)");
  await page.waitForTimeout(300);
  const box = '#settings-form [name="hover_image"]';
  const wasChecked = await page.isChecked(box);
  await page.check(box);
  await page.click("#settings-form .modal-actions button");
  await page.waitForSelector("#settings", { state: "hidden" });
  await page.waitForTimeout(700);   // de lijst wordt na het opslaan opnieuw geladen
  await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));
  const second = await row(page, 1);
  await point(page, second);
  await appears(page, second.attr, true);
  out.ticked = { wasChecked, status: await page.evaluate(() => state.status.hover_image), card: await card(page), asked: mids(),
                 mid: second.mid, samePage: await page.evaluate(() => window.__same === true) };
  await ctx.close();
  asked.length = 0;

  // 2. Aan, met een muis
  ({ ctx, page } = await start({}));
  const rows = [];
  for (let i = 0; i < 12; i++) rows.push(await row(page, i));
  kind[rows[1].mid] = "none";
  kind[rows[2].mid] = "slownone";
  kind[rows[3].mid] = "slow";
  out.on = { status: await page.evaluate(() => state.status.hover_image), rows: rows.map((r) => r.mid) };
  // Snel langs vijf titels en dan van de lijst af: er wordt niets gevraagd
  for (const r of rows.slice(7, 12)) { await point(page, r); await page.waitForTimeout(40); }
  await page.mouse.move(640, 20);
  await page.waitForTimeout(900);
  out.pass = { card: await card(page), asked: mids(), ...(await page.evaluate(() => ({ log: window.__log.slice(), t: performance.now() }))) };
  // Blijven staan op een titel met een afbeelding
  await point(page, rows[0]);
  await appears(page, rows[0].attr, true);
  out.rest = { card: await card(page), attr: (await row(page, 0)).attr, asked: mids(), mouse: rows[0] };
  // Een toets: het kaartje gaat weg en de uitleg van de browser staat er weer
  await page.keyboard.press("Shift");
  out.key = { card: await card(page), attrBack: (await row(page, 0)).attr };
  // Naar een titel zonder afbeelding: het kaartje komt met alleen de titel
  await point(page, rows[1]);
  await appears(page, rows[1].attr);
  await answered(rows[1].mid);
  await page.waitForTimeout(400);
  out.none = { card: await card(page), asked: mids() };
  // Het muiswiel, ook als de pagina er niet door schuift (hij staat al bovenaan): het kaartje gaat weg
  await page.mouse.wheel(0, -120);
  await gone(page);
  out.wheelUp = { card: await card(page), scrolled: await page.evaluate(() => scrollY) };
  // Terug naar de eerste: de afbeelding staat er meteen bij, zonder nieuwe vraag. Dan wordt de lijst opnieuw getekend
  // (zoals na Vernieuwen): de rij is weg, dus het kaartje ook. En nog eens de tweede: ook die wordt niet opnieuw gevraagd.
  const n0 = await page.evaluate(() => window.__log.length);
  await point(page, rows[0]);
  await appears(page, rows[0].attr, true);
  const back = await card(page);
  const atOnce = await page.evaluate((n) => (window.__log.slice(n).find((x) => x.kind === "card" && x.shown) || {}).img, n0);
  await page.evaluate(() => renderRows());
  await gone(page);
  const redrawn = await card(page);
  await point(page, rows[1]);
  await appears(page, rows[1].attr);
  await page.waitForTimeout(600);
  out.again = { first: back, atOnce, redrawn, second: await card(page), asked: mids() };
  // Een antwoord dat lang op zich laat wachten (en dan 'geen afbeelding' is). Even van de titel af en er weer op
  // terwijl de vraag nog loopt: dat wordt geen tweede vraag, ook niet als het antwoord er is.
  await point(page, rows[2]);
  await appears(page, rows[2].attr);
  const pending = await card(page);
  await page.mouse.move(640, 20);
  await gone(page);
  await point(page, rows[2]);
  await appears(page, rows[2].attr);
  await answered(rows[2].mid);
  await page.waitForTimeout(700);
  out.twice = { pending, card: await card(page), asked: asked.map((a) => ({ ...a })) };
  // Een afbeelding die lang onderweg is, en intussen al op de volgende titel staan: die wacht op zijn beurt
  await point(page, rows[3]);
  await appears(page, rows[3].attr);
  const waiting = await card(page);
  await point(page, rows[4]);
  await appears(page, rows[4].attr);
  await page.waitForTimeout(300);
  const queued = { card: await card(page), asked: mids() };
  await appears(page, rows[4].attr, true);
  out.turn = { waiting, queued, card: await card(page), asked: asked.map((a) => ({ ...a })) };
  // Scrollen onder een stilstaande muis: het kaartje gaat weg en er komt geen ander, ook niet als de browser daarbij
  // zelf een beweging meldt (hier nagemaakt, op dezelfde plek). Pas als de muis echt beweegt, komt het kaartje van
  // de titel die er dan staat.
  await point(page, rows[5]);
  await appears(page, rows[5].attr, true);
  const before = { card: await card(page), n: count(), asked: mids() };
  await page.mouse.wheel(0, 150);
  let settled = -1;
  for (let i = 0; i < 30; i++) {   // tot de pagina stilstaat
    await page.waitForTimeout(150);
    const y = await page.evaluate(() => scrollY);
    if (y === settled && y > 0) break;
    settled = y;
  }
  const fakeMid = await fake(page, rows[5].x, rows[5].y, "mouse");
  await page.waitForTimeout(1100);
  const under = await page.evaluate(([x, y]) => {
    const el = document.elementFromPoint(x, y), tr = el && el.closest("#rows tr[data-mid]");
    if (!tr) return null;
    const cell = tr.querySelector("td.t-title"), r = cell.querySelector(".t-name").getBoundingClientRect();
    return { mid: tr.dataset.mid, title: cell.getAttribute("title"), x: Math.round(r.left + 15), y: Math.round(r.top + r.height / 2) };
  }, [rows[5].x, rows[5].y]);
  const still = { card: await card(page), n: count(), scrolled: await page.evaluate(() => scrollY), settled, fakeMid };
  if (under) { await page.mouse.move(under.x, under.y); await appears(page, under.title, true); }
  out.wheel = { before, still, under, moved: await card(page), asked: mids() };
  // Op 'andere versies' en op het aantal reacties in een titel: die hebben een eigen actie of uitleg, daar komt geen
  // kaartje. Op de naam in dezelfde titel wel (anders zou dit ook slagen als er daar nooit een kaartje kwam). In een
  // breed venster, zodat die onderdelen ook achter een lange titel passen. De voorbeeldspots hebben geen reacties:
  // het aantal wordt hier in de lijst gezet.
  await page.setViewportSize({ width: 1800, height: 800 });
  await page.evaluate(() => { for (const g of state.groups) for (const v of g.variants) v.comments = 3; renderRows(); });
  await page.waitForTimeout(500);
  out.parts = {};
  for (const [name, sel] of [["more", ".more"], ["cmts", "[data-cmts]"]]) {
    const p = await part(page, sel);
    const n = count();
    if (p) { await point(page, p); await page.waitForTimeout(1100); }
    const on = { card: await card(page), added: count() - n };
    if (p) { await point(page, p.name); await appears(page, p.title); }
    out.parts[name] = { found: p, on, name: await card(page) };
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.evaluate(() => scrollTo(0, 0));
  await page.waitForTimeout(500);
  // Klikken op de titel: het kaartje gaat weg, de spot gaat open, en bij de open spot komt het niet terug
  await point(page, rows[6]);
  await appears(page, rows[6].attr, true);
  const shown = await card(page);
  const nClick = count();
  await page.mouse.down();
  await page.mouse.up();
  await page.waitForFunction(() => state.detail && state.detail.cmts);
  const clicked = { card: await card(page), open: await page.evaluate(() => state.detail.mid) };
  await page.mouse.move(rows[6].x + 4, rows[6].y);
  await page.waitForTimeout(1100);
  out.click = { shown, clicked, after: await card(page), added: count() - nClick, mid: rows[6].mid };
  out.log = await page.evaluate(() => window.__log);
  out.asked = mids();
  // 'Geen afbeeldingen' gaat voor: dan staat het uit, wat het vinkje ook zegt
  await save(page, { images: "none" });
  await ctx.close();
  ({ ctx, page } = await start({}));
  const nNone = count();
  await point(page, await row(page, 0));
  await page.waitForTimeout(1100);
  out.noImages = { status: await page.evaluate(() => state.status.hover_image), card: await card(page), added: count() - nNone };
  await save(page, { images: "usenet" });
  await ctx.close();

  // 3. Aan, op een telefoon. Een vinger of een pen boven het scherm is geen muis: geen kaartje en geen vraag (de
  // beweging is nagemaakt; dezelfde beweging van een muis geeft het kaartje wel). Een tik opent de spot, zoals altijd.
  ({ ctx, page } = await start({ viewport: { width: 402, height: 874 }, hasTouch: true }));
  const nTouch = count();
  const tap = await row(page, 0), other = await row(page, 1);
  const kinds = {};
  for (const [i, type] of ["touch", "pen", "mouse"].entries()) {
    await fake(page, other.x + 2 * i, other.y, type);
    if (type === "mouse") { await appears(page, other.attr); await answered(other.mid, nTouch); } else await page.waitForTimeout(900);
    kinds[type] = { card: await card(page), added: count() - nTouch };
  }
  const nTap = count();
  await page.touchscreen.tap(tap.x, tap.y);
  await page.waitForFunction(() => state.detail && state.detail.cmts);
  await page.waitForTimeout(900);
  out.touch = { status: await page.evaluate(() => state.status.hover_image), kinds, card: await card(page), added: count() - nTap,
                open: await page.evaluate(() => state.detail.mid), mid: tap.mid, title: other.attr };
  await ctx.close();
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_picture_of_a_spot_when_the_mouse_rests_on_its_title(demo_url, tmp_path):
    out = _run_js(tmp_path, "aanwijzen.js", HOVER_JS, demo_url, HOVER_PNG)
    assert not out["errors"], out["errors"]
    pic = [200, 300, 300]   # de nagemaakte afbeelding, op ware grootte in het kaartje
    # Uit (standaard): geen kaartje, de uitleg van de browser staat er nog en er is niets gevraagd
    off = out["off"]
    assert off["status"] is False and off["card"] is None and off["asked"] == 0, off
    assert off["attr"] == off["title"] and off["title"], off
    # Het vinkje in Instellingen: stond uit, en werkt na Opslaan meteen (dezelfde pagina, niet opnieuw geladen)
    ticked = out["ticked"]
    assert ticked["wasChecked"] is False and ticked["status"] is True and ticked["samePage"], ticked
    assert ticked["card"] and ticked["card"]["img"] == pic and ticked["asked"] == [ticked["mid"]], ticked
    # Aan. Snel langs vijf titels: geen kaartje en niets gevraagd (tenzij de testmachine zo haperde dat de muis toch
    # een halve seconde op een titel stond)
    rows = out["on"]["rows"]
    assert out["on"]["status"] is True and len(set(rows)) == 12, out["on"]
    quick = out["pass"]
    lingered = {mid for mid, ms in _stays(quick["log"], quick["t"]) if ms >= 450}
    assert quick["card"] is None and set(quick["asked"]) <= lingered <= set(rows[7:]), (quick, lingered)
    seen = quick["asked"]
    # Blijven staan: één vraag, het kaartje met de afbeelding en de hele titel, binnen beeld, niet onder de muis, en
    # het vangt zelf geen muis. De uitleg van de browser is er zolang af (anders staan er twee over elkaar).
    rest = out["rest"]
    seen = _one_more(seen, rest["asked"], rows[0])
    c, m = rest["card"], rest["mouse"]
    assert c and c["img"] == pic and c["title"] == off["title"] and c["inView"] and not c["catchesMouse"], rest
    assert not (c["left"] <= m["x"] <= c["right"] and c["top"] <= m["y"] <= c["bottom"]) and rest["attr"] is None, rest
    # Een toets: weg, en de uitleg van de browser staat er weer
    assert out["key"] == {"card": None, "attrBack": off["title"]}, out["key"]
    # Geen afbeelding: het kaartje met alleen de titel
    none = out["none"]
    seen = _one_more(seen, none["asked"], rows[1])
    assert none["card"] and none["card"]["img"] is None and none["card"]["title"], none
    # Het muiswiel: weg, ook als de pagina niet verder kan
    assert out["wheelUp"] == {"card": None, "scrolled": 0}, out["wheelUp"]
    # Nog eens dezelfde twee: de afbeelding staat er meteen bij en er komt geen nieuwe vraag. Wordt de lijst opnieuw
    # getekend, dan gaat het kaartje weg.
    again = out["again"]
    assert again["first"] and again["first"]["img"] == pic and again["atOnce"] is True and again["redrawn"] is None, again
    assert again["second"] and again["second"]["img"] is None and again["asked"] == seen, again
    # Nog eens aanwijzen terwijl de vraag loopt: het blijft bij die ene vraag, ook als het antwoord er is
    twice = out["twice"]
    seen = _one_more(seen, [a["mid"] for a in twice["asked"]], rows[2])
    assert twice["pending"] and twice["pending"]["img"] is None and twice["card"] and twice["card"]["img"] is None, twice
    assert twice["asked"][-1]["end"] > twice["asked"][-1]["begin"], twice
    # Eén tegelijk: zolang de trage onderweg is, wordt de volgende niet gevraagd; daarna wel, en dan staat hij er
    turn = out["turn"]
    assert turn["waiting"] and turn["waiting"]["img"] is None, turn
    seen = _one_more(seen, turn["queued"]["asked"], rows[3])
    assert turn["queued"]["card"] and turn["queued"]["card"]["img"] is None, turn
    seen = _one_more(seen, [a["mid"] for a in turn["asked"]], rows[4])
    slow, nxt = turn["asked"][-2], turn["asked"][-1]
    assert nxt["begin"] >= slow["end"] > slow["begin"] and turn["card"]["img"] == pic, turn
    # Scrollen onder een stilstaande muis: weg, en niets nieuws tot de muis echt beweegt (de nagemaakte beweging op
    # dezelfde plek telt niet, en na die beweging schoof de pagina niet meer); dan de titel die er nu staat
    wheel = out["wheel"]
    still, under = wheel["still"], wheel["under"]
    seen = _one_more(seen, wheel["before"]["asked"], rows[5])
    assert wheel["before"]["card"] and wheel["before"]["card"]["img"] and still["scrolled"] == still["settled"] > 0, wheel
    assert still["card"] is None and still["n"] == wheel["before"]["n"], wheel
    assert under and under["mid"] != rows[5] and still["fakeMid"] == under["mid"], wheel
    assert wheel["moved"] and wheel["moved"]["title"] == under["title"], wheel
    seen = _one_more(seen, wheel["asked"], under["mid"])
    # Op 'andere versies' en op het aantal reacties: geen kaartje en geen vraag; op de naam in dezelfde titel wel
    for name in ("more", "cmts"):
        part = out["parts"][name]
        assert part["found"] and part["found"]["inView"], (name, part)
        assert part["on"] == {"card": None, "added": 0}, (name, part)
        assert part["name"] and part["name"]["title"] == part["found"]["title"], (name, part)
    # Klikken: weg, de spot is open, en bij de open spot komt het kaartje niet terug
    click = out["click"]
    assert click["shown"] and click["clicked"]["card"] is None and click["clicked"]["open"] == click["mid"], click
    assert click["after"] is None and click["added"] == 0, click
    # Elk kaartje kwam pas nadat de muis een halve seconde op die rij stond
    log = out["log"]
    cards = [i for i, e in enumerate(log) if e["kind"] == "card" and e["shown"]]
    assert len(cards) >= 10, log
    for i in cards:
        at = [x for x in log[:i] if x["kind"] == "at"][-1]
        assert at["mid"] and log[i]["t"] - at["t"] >= 450, (at, log[i])
    # Geen spot is twee keer gevraagd
    asked = out["asked"]
    assert asked[:len(seen)] == seen and len(asked) == len(set(asked)), asked
    # 'Geen afbeeldingen' gaat voor
    assert out["noImages"] == {"status": False, "card": None, "added": 0}, out["noImages"]
    # Telefoon: een vinger of een pen geeft niets, een muis wel; de tik opent de spot en haalt het kaartje weg
    touch = out["touch"]
    kinds = touch["kinds"]
    assert touch["status"] is True and kinds["touch"] == kinds["pen"] == {"card": None, "added": 0}, touch
    assert kinds["mouse"]["card"] and kinds["mouse"]["card"]["title"] == touch["title"] and kinds["mouse"]["added"] == 1, touch
    assert touch["card"] is None and touch["added"] == 0 and touch["open"] == touch["mid"], touch


def _stays(log, end):
    """Uit het logboek van de pagina: hoe lang de muis telkens op een rij bleef, per spot (ms)."""
    at = [e for e in log if e["kind"] == "at"]
    return [(a["mid"], (at[i + 1]["t"] if i + 1 < len(at) else end) - a["t"]) for i, a in enumerate(at) if a["mid"]]


def _one_more(before, after, mid):
    """In deze stap is precies deze ene spot gevraagd, of niets als hij al eerder gevraagd was. Geeft de nieuwe lijst."""
    assert after == before + ([] if mid in before else [mid]), (before, after, mid)
    return after


# De proef hierboven geeft de browser een nagemaakt antwoord in plaats van /api/image. Hier de hele weg, één keer: de
# afbeelding staat (in stukken, zoals Spotnet dat doet) op een nagemaakte Usenet-server, de app haalt hem daar op en
# de browser toont hem in het kaartje. Bij de tweede keer aanwijzen gaat er niets meer naar de server.
USENET_HOVER_JS = r"""
(async () => {
  const browser = await launch();
  const out = { errors: [], answers: [] };
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL" });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => out.errors.push(String(e)));
  page.on("response", (r) => {
    if (r.url().includes("/api/image/")) out.answers.push([r.url().split("/api/image/")[1], r.status(), r.headers()["content-type"]]);
  });
  await page.goto(url);
  await page.waitForSelector("#rows tr[data-mid] .t-title");
  await page.waitForFunction(() => typeof state !== "undefined" && !!state.status);
  await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));
  const cell = await page.evaluate(() => {
    const tr = document.querySelector("#rows tr[data-mid]"), r = tr.querySelector(".t-name").getBoundingClientRect();
    return { mid: tr.dataset.mid, x: Math.round(r.left + 12), y: Math.round(r.top + r.height / 2) };
  });
  const card = () => page.evaluate(() => {
    const c = document.querySelector("#hoverpic"), img = c && c.querySelector("img");
    if (!c || c.classList.contains("hidden")) return null;
    return { title: c.querySelector(".hp-title").textContent, img: img ? [img.naturalWidth, img.naturalHeight] : null };
  });
  const point = async () => { await page.mouse.move(cell.x - 5, cell.y - 1); await page.mouse.move(cell.x, cell.y); };
  out.mid = cell.mid;
  out.before = out.answers.length;
  await point();
  await page.waitForFunction(() => {
    const c = document.querySelector("#hoverpic"), img = c && c.querySelector("img");
    return !!img && !c.classList.contains("hidden") && img.naturalWidth > 0;
  }, null, { timeout: 20000 });
  out.first = await card();
  await page.mouse.move(640, 20);
  await page.waitForTimeout(200);
  out.away = await card();
  await point();
  await page.waitForFunction(() => {
    const c = document.querySelector("#hoverpic");
    return !!c && !c.classList.contains("hidden") && !!c.querySelector("img");
  }, null, { timeout: 20000 });
  await page.waitForTimeout(300);
  out.second = await card();
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.fixture
def usenet_app(tmp_path):
    """De app met een nagemaakte Usenet-server waarop één spot staat, met een afbeelding in twee stukken. De
    instelling 'Afbeelding tonen als je een titel aanwijst' staat aan. Geeft het adres van de app en die server."""
    title, mid = "Whalefall.2026.2160p.WEB.NLsubs", "w1@spot.net"
    xml = (f"<Spotnet><Posting><Title>{title}</Title><Description>Mooie film</Description><Image Width='200' Height='300'>"
           "<Segment>w1-img1@spot.net</Segment><Segment>w1-img2@spot.net</Segment></Image>"
           "<Category>01<Sub>01a09</Sub></Category><NZB><Segment>w1-nzb@spot.net</Segment></NZB></Posting></Spotnet>")
    png = base64.b64decode(HOVER_PNG)
    enc = png.replace(b"=", b"=D").replace(b"\n", b"=C").replace(b"\r", b"=B").replace(b"\x00", b"=A")  # zoals Spotnet
    srv = FakeNNTPServer(
        "free.pt", [{"num": 1, "subject": title, "from": "Bart <k@17a09d07z00.1000.1.1.0.S>", "mid": mid,
                     "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(time.time() - 3600))}],
        {mid: ["Subject: " + title, "X-XML: " + xml]},
        {"w1-img1@spot.net": enc[:400], "w1-img2@spot.net": enc[400:]}, groups={"free.usenet": []})
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "hover_image": True})
    svc = SpotService(db, tmp_path / "nzb-cache")
    svc.sync()
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    app.state.lists.seen()  # de melding over de black- en whitelists is al gezien
    with _serve(app) as url:
        yield url, srv, title
    srv.close()


def test_picture_when_pointing_comes_from_usenet_once(usenet_app, tmp_path):
    url, srv, title = usenet_app
    asked_before = [c for c in srv.commands if "-img" in c]
    out = _run_js(tmp_path, "aanwijzen-usenet.js", USENET_HOVER_JS, url)
    assert not out["errors"], out["errors"]
    # Vóór het aanwijzen is er niets gevraagd, niet aan de app en niet aan de server
    assert out["before"] == 0 and asked_before == [] and out["mid"] == "w1@spot.net", (out, asked_before)
    # Het kaartje met de afbeelding van Usenet en de titel; weg als de muis weggaat; terug zonder nieuwe vraag
    assert out["first"] == {"title": title, "img": [200, 300]} and out["away"] is None and out["second"] == out["first"], out
    assert out["answers"] == [["w1%40spot.net", 200, "image/png"]], out["answers"]
    # De server kreeg elk stuk van de afbeelding precies één keer gevraagd
    bodies = sorted(c.split("<")[1].rstrip(">") for c in srv.commands if c.upper().startswith("BODY") and "-img" in c)
    assert bodies == ["w1-img1@spot.net", "w1-img2@spot.net"], srv.commands


# Sinds 10.0: het vakje 'Ook zoeken in omschrijvingen' naast het zoekveld is een gewoon vakje. De opmaak van het
# zoekveld (breedte 100%) gold ook voor dit vakje. Chrome maakte er toch een gewoon vakje van, maar Safari op een Mac
# maakte het zo breed als zijn hele tekst, die daardoor over de wachtrij van SABnzbd heen stond (macOS 14), of juist
# zo smal dat het niet te zien was (later). De instelling en het antwoord van SABnzbd worden hier onderweg nagemaakt.
DESCBOX_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800 },
  { name: "smal", width: 950, height: 800 },
  { name: "telefoon", width: 402, height: 874 },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.route("**/api/status*", async (route) => {
      try {
        const res = await route.fetch();
        const j = await res.json();
        j.desc_search = true;
        await route.fulfill({ response: res, json: j });
      } catch { /* de pagina kan intussen dicht zijn */ }
    });
    await page.route("**/api/queue*", (route) => route.fulfill({ json: { ok: true, client: "sabnzbd", count: 0 } }).catch(() => {}));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForFunction(() => !document.querySelector("#q-desc-box").classList.contains("hidden")
      && document.querySelector("#queue").textContent.trim() !== "");
    await page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));  // de welkomstmelding
    const seen = await page.evaluate(() => {
      const r = (b) => Object.fromEntries(["left", "top", "right", "bottom", "width", "height"].map((k) => [k, Math.round(b[k] * 10) / 10]));
      const box = document.querySelector("#q-desc"), label = document.querySelector("#q-desc-box");
      // De tekst zelf, niet het label eromheen: de tekst kan buiten zijn label staan
      const words = [...label.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
      const range = document.createRange();
      range.selectNodeContents(words);
      // Regels uit het stijlblad van de app die het vakje een breedte geven (ook binnen @media)
      const sized = [];
      const walk = (rules) => {
        for (const rule of rules) {
          if (!rule.selectorText) { if (rule.cssRules) walk(rule.cssRules); continue; }
          if (!rule.style.width && !rule.style.minWidth) continue;
          try { if (box.matches(rule.selectorText)) sized.push(rule.selectorText); } catch { /* geen kiezer voor matches() */ }
        }
      };
      walk(document.styleSheets[0].cssRules);
      const b = box.getBoundingClientRect(), queue = document.querySelector("#queue");
      return { box: r(b), text: r(range.getBoundingClientRect()), label: r(label.getBoundingClientRect()),
               search: r(document.querySelector(".search").getBoundingClientRect()),
               field: r(document.querySelector("#q").getBoundingClientRect()),
               queue: queue.checkVisibility() ? { ...r(queue.getBoundingClientRect()), text: queue.textContent } : null,
               onTop: document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2) === box,
               words: words.textContent.trim(), sized, inner: innerWidth };
    });
    await page.mouse.click(seen.box.left + seen.box.width / 2, seen.box.top + seen.box.height / 2);
    await page.waitForFunction(() => document.querySelector("#q-desc").checked, null, { timeout: 5000 }).catch(() => {});
    const clicked = await page.evaluate(() => ({ checked: document.querySelector("#q-desc").checked, desc: state.desc }));
    out.push({ screen: s.name, ...seen, clicked, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_box_for_searching_descriptions_is_a_plain_box_before_its_text(demo_url, tmp_path):
    out = _run_js(tmp_path, "vakje.js", DESCBOX_JS, demo_url)
    assert [s["screen"] for s in out] == ["pc", "smal", "telefoon"]
    for s in out:
        box, text, label, search, field, queue = (s[k] for k in ("box", "text", "label", "search", "field", "queue"))
        assert not s["errors"] and s["words"] == "Ook zoeken in omschrijvingen", s
        # Een gewoon vakje: klein en vierkant, te zien, en geen regel van de app die het een breedte geeft
        assert 10 <= box["width"] <= 20 and 10 <= box["height"] <= 20 and s["onTop"], (s["screen"], box)
        assert s["sized"] == [], (s["screen"], s["sized"])
        # De tekst staat er vlak achter op dezelfde regel. Samen blijven ze binnen hun eigen plek in de bovenbalk.
        assert 0 <= text["left"] - box["right"] <= 16, (s["screen"], box, text)
        assert box["top"] < text["bottom"] and text["top"] < box["bottom"], (s["screen"], box, text)
        assert label["left"] - 1 <= box["left"] and text["right"] <= label["right"] + 1, (s["screen"], box, text, label)
        assert label["right"] <= search["right"] + 1, (s["screen"], label, search)
        if s["screen"] == "telefoon":  # daar staat het onder het zoekveld, en de wachtrij staat in het menu
            assert queue is None and box["top"] >= field["bottom"] and text["right"] <= s["inner"], s
        else:                          # naast het zoekveld, en niet tot aan (of over) de wachtrij van SABnzbd
            assert box["left"] >= field["right"] and queue["text"] == "SAB: wachtrij leeg", s
            assert queue["left"] - text["right"] >= 8, (s["screen"], text, queue)
        # Aanklikken werkt
        assert s["clicked"] == {"checked": True, "desc": True}, (s["screen"], s["clicked"])


# Een trage computer nagemaakt (sinds 10.0): de antwoorden op de rondvragen van de pagina blijven liggen tot de test
# ze loslaat. De klok van de pagina staat stil en gaat alleen vooruit als de test dat zegt: een minuut wachten duurt
# hier geen minuut. Wachten op de pagina zelf gaat in de echte tijd, met de klok van node.
ROUNDS_JS = r"""
const KINDS = ["status", "queue", "desc", "identity"];
const zero = () => Object.fromEntries(KINDS.map((k) => [k, 0]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const browser = await launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL" });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.clock.install();
  let hold = false, asked = zero(), most = zero(), held = [];
  const open = zero();
  for (const kind of KINDS) {
    await page.route(`**/api/${kind}*`, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const nth = ++asked[kind];
      most[kind] = Math.max(most[kind], ++open[kind]);
      if (hold) await new Promise((go) => held.push({ nth, go }));
      try {
        if (kind === "queue") await route.fulfill({ json: { ok: true, client: "sabnzbd", count: 0 } });
        else await route.fulfill({ response: await route.fetch() });
      } catch { /* de pagina kan intussen dicht zijn */ }
      open[kind]--;
    });
  }
  const until = async (what, fn) => {
    for (const end = Date.now() + 15000; !(await fn()); await sleep(20)) {
      if (Date.now() > end) throw new Error("te lang gewacht op: " + what + " " + JSON.stringify({ asked, open }));
    }
  };
  // Rustig: geen aanvraag onderweg en geen rondvraag die nog loopt, twee keer achter elkaar gezien
  const still = async () => !Object.values(open).some(Boolean) && await page.evaluate(() => rounds.size === 0);
  const quiet = () => until("rust", async () => (await still()) && (await sleep(40), await still()));
  const seconds = async (n) => { for (let i = 0; i < n; i++) { await page.clock.runFor(1000); await quiet(); } };
  const count = () => { const c = { asked, most }; asked = zero(); most = zero(); return c; };
  const settled = async () => { await sleep(400); return { ...asked }; };  // (wat er te veel zou zijn, is er dan ook)
  const release = (which = () => true) => {
    const go = held.filter(which);
    held = held.filter((h) => !go.includes(h));
    go.forEach((h) => h.go());
  };

  await page.goto(url);
  await page.waitForSelector("#rows tr[data-mid]");
  await until("de eerste status en wachtrij", () => asked.status >= 1 && asked.queue >= 1);
  await page.click("#btn-settings");
  await page.waitForSelector("#settings:not(.hidden)");
  await until("de eerste voortgang bij Instellingen", () => asked.desc >= 1 && asked.identity >= 1);
  await quiet();
  await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);
  await quiet();
  count();

  // 1. Een vlotte server: een halve minuut, seconde voor seconde
  await seconds(30);
  const fast = count();

  // 2. Een trage server: er komt geen enkel antwoord. Na een halve minuut, en na 59 seconden
  hold = true;
  await page.clock.runFor(30000);
  await until("de eerste vragen aan de trage server", () => asked.status >= 1 && asked.queue >= 1 && asked.desc >= 1);
  const slow = await settled();
  await page.clock.runFor(29000);
  const almost = await settled();
  // 3. Een minuut zonder antwoord: de pagina vraagt het één keer opnieuw
  await page.clock.runFor(11000);
  await until("de tweede vraag na een minuut", () => asked.status >= 2 && asked.queue >= 2 && asked.desc >= 2);
  const minute = { asked: await settled(), most: { ...most }, open: { ...open } };
  // Het eerste antwoord komt alsnog; het tweede is nog onderweg, dus er komt geen derde vraag bij
  release((h) => h.nth === 1);
  await until("de identiteit na het eerste antwoord", () => asked.identity >= 1);
  await page.clock.runFor(10000);
  const first = await settled();

  // 4. Alle antwoorden komen: daarna het gewone ritme
  hold = false;
  release();
  await quiet();
  const freed = count().asked;
  await seconds(30);
  const after = count();

  // 5. Terug naar het tabblad terwijl de antwoorden op zich laten wachten: dat vraagt de status en de wachtrij meteen,
  // en die nieuwe vraag is dan de lopende
  hold = true;
  await page.clock.runFor(10000);
  await until("de vragen voor het terugkomen", () => asked.status >= 1 && asked.queue >= 1 && asked.desc >= 1);
  const away = await settled();
  const hidden = await page.evaluate(() => { document.dispatchEvent(new Event("visibilitychange")); return document.hidden; });
  await until("de vragen bij het terugkomen", () => asked.status >= 2 && asked.queue >= 2);
  const back = await settled();
  release((h) => h.nth === 1);  // wat er al liep, komt nu binnen: de nieuwe vraag loopt nog
  await until("de identiteit na het eerste antwoord", () => asked.identity >= 1);
  await page.clock.runFor(30000);
  const stay = await settled();
  hold = false;
  release();
  await quiet();

  await browser.close();
  console.log(JSON.stringify({ fast, slow, almost, minute, first, freed, after, away, hidden, back, stay, errors }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_page_waits_for_an_answer_before_it_asks_the_same_again(demo_url, tmp_path):
    """Op een trage computer (melding bij bèta 10.0b5: een Mac die 13 seconden over elk antwoord deed) stapelden de
    rondvragen van de pagina zich op tot de browser vol zat, en Opslaan bij Instellingen stond achteraan in de rij."""
    out = _run_js(tmp_path, "rondvraag.js", ROUNDS_JS, demo_url)
    assert not out["errors"], out["errors"]

    def asked(status, queue, desc, identity):
        return {"status": status, "queue": queue, "desc": desc, "identity": identity}

    rhythm = {"asked": asked(10, 3, 15, 15), "most": asked(1, 1, 1, 1)}  # elke 3 s, elke 10 s, bij Instellingen elke 2 s
    # Een vlotte server: het ritme is zoals het was, en er is er nooit meer dan één van een soort onderweg
    assert out["fast"] == rhythm, out["fast"]
    # Een trage server: van elke soort gaat er één de deur uit, en daar blijft het bij tot het antwoord er is
    # (de identiteit volgt pas op het antwoord op desc)
    assert out["slow"] == asked(1, 1, 1, 0), out["slow"]
    assert out["almost"] == asked(1, 1, 1, 0), out["almost"]
    # Blijft het antwoord een minuut weg, dan vraagt de pagina het één keer opnieuw, en wacht dan weer: ook als het
    # eerste antwoord alsnog komt terwijl het tweede nog onderweg is
    twice = asked(2, 2, 2, 0)
    assert out["minute"] == {"asked": twice, "most": twice, "open": twice}, out["minute"]
    assert out["first"] == asked(2, 2, 2, 1), out["first"]
    # Komen alle antwoorden, dan volgt op elke desc zijn identiteit en loopt het gewone ritme verder
    assert out["freed"] == asked(2, 2, 2, 2), out["freed"]
    assert out["after"] == rhythm, out["after"]
    # Kom je terug naar het tabblad, dan vraagt de pagina de status en de wachtrij meteen, ook als er nog een antwoord
    # onderweg is (dat kan zijn blijven hangen toen je wegging); daarna wacht de rondvraag op dat nieuwe antwoord
    assert out["away"] == asked(1, 1, 1, 0), out["away"]
    assert out["hidden"] is False
    assert out["back"] == asked(2, 2, 1, 0), out["back"]
    assert out["stay"] == asked(2, 2, 1, 1), out["stay"]


# Sinds 10.0: een andere lijst begint bovenaan. Gemeld bij bèta 10.0b5: wie ver naar beneden stond in Series en dan
# Alles koos, zag de nieuwe lijst op dezelfde hoogte. Hier staat de pagina steeds 1500 punten naar beneden (de
# bovenbalk en het menu blijven dan in beeld) en volgt er een keuze die een andere lijst geeft. Daarna wat de pagina
# juist niet mag verplaatsen: een lijst die zichzelf bijwerkt en Vernieuwen.
TOP_JS = r"""
const screens = [
  { name: "pc", width: 1280, height: 800 },
  { name: "telefoon", width: 402, height: 874 },
];
const DEEP = 1500;
(async () => {
  const browser = await launch();
  const out = [];
  for (const s of screens) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    // Een eigen filter dat alles toont, gemaakt zoals de pagina dat zelf doet
    await page.evaluate(async () => {
      setFilters(await api("/api/filters", { method: "POST", body: { name: "Alles bij elkaar" } }));
      renderCats();
    });
    const y = () => page.evaluate(() => Math.round(scrollY));
    const loaded = async () => {
      await page.waitForTimeout(350);                         // een zoekopdracht wacht even op de volgende toets
      await page.waitForFunction(() => document.querySelector("#list-count").textContent !== "zoeken…");
      await page.waitForTimeout(100);
    };
    const down = async () => {
      await page.evaluate((d) => window.scrollTo(0, d), DEEP);
      await page.waitForTimeout(100);
      return y();
    };
    const pick = async (sel) => {                             // een regel in het menu links (telefoon: eerst openen)
      if (await page.isVisible("#btn-menu")) {
        await page.click("#btn-menu");
        await page.waitForTimeout(400);
      }
      await page.click("#cats " + sel);
      await loaded();
    };
    const press = async (sel) => {                            // een knop die uit beeld kan staan: zonder ernaartoe te scrollen
      await page.evaluate((q) => document.querySelector(q).click(), sel);
      await loaded();
    };
    const seen = () => page.evaluate(() => ({ title: document.querySelector("#list-title").textContent, view: state.view,
      filter: state.filter, sort: state.sort, rows: document.querySelectorAll("#rows tr[data-mid]").length }));
    const moved = [], stayed = [];
    const step = async (list, name, act) => {
      const from = await down();
      await act();
      list.push({ name, from, to: await y(), ...(await seen()) });
    };
    await loaded();
    await step(moved, "categorie", () => pick('a[data-view="list"][data-cat="series"]'));
    await step(moved, "alles", () => pick('a[data-view="list"][data-cat=""]'));
    await step(moved, "zoeken", async () => {
      await page.evaluate(() => {
        const q = document.querySelector("#q");
        q.value = "web";
        q.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await loaded();
    });
    await step(moved, "zoekveld leeg", () => press("#q-clear"));
    await step(moved, "filter", () => pick("a[data-filter]"));
    await step(moved, "filter sluiten", () => press("[data-leave-filter]"));
    await step(moved, "sorteren", () => press('#list-head-row th[data-sort="title"]'));
    await step(moved, "verstuurd", () => pick('a[data-view="history"]'));
    await pick('a[data-view="list"][data-cat=""]');
    await step(stayed, "de lijst werkt zichzelf bij", async () => {
      await page.evaluate(() => loadList());
      await loaded();
    });
    await step(stayed, "vernieuwen", async () => {
      await press("#btn-sync");
      await page.waitForTimeout(1500);
      await loaded();
    });
    out.push({ screen: s.name, moved, stayed, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_another_list_starts_at_the_top(demo_url, tmp_path):
    out = _run_js(tmp_path, "bovenaan.js", TOP_JS, demo_url)
    assert [s["screen"] for s in out] == ["pc", "telefoon"]
    for s in out:
        assert not s["errors"], s
        moved = {m["name"]: m for m in s["moved"]}
        assert list(moved) == ["categorie", "alles", "zoeken", "zoekveld leeg", "filter", "filter sluiten", "sorteren",
                               "verstuurd"], list(moved)
        for name, m in moved.items():  # steeds van ver naar beneden naar het begin van de nieuwe lijst
            assert m["from"] == 1500 and m["to"] == 0, (s["screen"], name, m)
        # En het is ook echt de andere lijst
        assert moved["categorie"]["title"] == "Series" and moved["alles"]["title"] == "Alles", moved
        assert moved["zoeken"]["title"] == 'Alles: "web"' and moved["zoekveld leeg"]["title"] == "Alles", moved
        assert moved["filter"]["filter"] and moved["filter"]["title"] == "Alles bij elkaar", moved["filter"]
        assert not moved["filter sluiten"]["filter"] and moved["filter sluiten"]["title"] == "Alles", moved
        assert moved["sorteren"]["sort"] == "title" and moved["verstuurd"]["view"] == "history", moved
        for name in ("categorie", "alles", "zoeken", "filter", "sorteren"):
            assert moved[name]["rows"] >= 50, (s["screen"], name, moved[name])
        # Wat de pagina zelf ververst, laat je staan waar je was
        assert [m["name"] for m in s["stayed"]] == ["de lijst werkt zichzelf bij", "vernieuwen"]
        for m in s["stayed"]:
            assert m["from"] == m["to"] == 1500 and m["view"] == "list" and m["rows"] >= 50, (s["screen"], m)


# Sinds 10.1: de pagina vraagt elke 3 seconden de status op en tekende daarbij het menu links opnieuw. Viel dat tussen het
# indrukken en loslaten van de muis, dan ging de klik verloren (gezien in de bouw van 10.1b1: na een klik op Alles stond
# Verstuurd er nog). Hier komt de status precies op dat moment binnen. Verandert er wel iets, dan is dat ook te zien.
CLICK_JS = r"""
(async () => {
  const browser = await launch();
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL" })).newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  let more = 0;
  await page.route("**/api/status*", async (route) => {
    const res = await route.fetch(), j = await res.json();
    j.counts = { ...j.counts, films: (j.counts.films || 0) + more };
    await route.fulfill({ response: res, json: j });
  });
  await page.goto(url);
  await page.waitForSelector("#rows tr[data-mid]");
  const views = [];
  for (const sel of ['[data-view="history"]', '[data-view="list"][data-cat=""]', '[data-view="own"]', '[data-view="list"][data-cat="films"]']) {
    const box = await page.locator("#cats a" + sel).boundingBox();
    await page.mouse.move(box.x + 20, box.y + box.height / 2);
    await page.mouse.down();
    await page.evaluate(() => loadStatus(null, true));
    await page.mouse.up();
    views.push(await page.evaluate(() => [state.view, state.category, document.querySelector("#cats a.on .lbl").textContent]));
  }
  const films = () => page.evaluate(() => parseInt(document.querySelector('#cats a[data-cat="films"] .n').lastChild.textContent, 10));
  const before = await films();
  more = 7;
  await page.evaluate(() => loadStatus(null, true));
  const after = await films();
  await page.unrouteAll({ behavior: "ignoreErrors" });   // er kan nog een rondvraag onderweg zijn
  await browser.close();
  console.log(JSON.stringify({ views, before, after, errors }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_click_in_the_menu_survives_the_status_poll(demo_url, tmp_path):
    out = _run_js(tmp_path, "menuklik.js", CLICK_JS, demo_url)
    assert not out["errors"], out["errors"]
    assert out["views"] == [["history", "", "Verstuurd"], ["list", "", "Alles"], ["own", "", "Mijn spots"],
                            ["list", "films", "Films"]], out["views"]
    assert out["after"] == out["before"] + 7, out


# Sinds 10.0: de knop "API-key kopiëren" (Instellingen, Newznab) werkt ook op een adres zonder klembord. Gemeld bij
# bèta 10.0b5: via http op een IP-adres (Docker, een andere computer in huis) kopieerde de knop niets. Een browser
# geeft een pagina het klembord (navigator.clipboard) alleen op een veilig adres: https, of de pc zelf. De test draait
# op de pc zelf, dus hier wordt het klembord uit de pagina weggehaald voordat haar script start, zoals het op zo'n
# adres ontbreekt. De browser meldt zelf wat hij kopieert (de gebeurtenis "copy"): dat wordt hier bijgehouden.
COPY_JS = r"""
const cases = [
  { name: "zonder klembord", clipboard: "none" },      // http op een IP-adres
  { name: "met klembord", clipboard: "works" },        // https, of de pc zelf
  { name: "klembord weigert", clipboard: "refuses" },  // de browser staat het daar niet toe
  { name: "niets lukt", clipboard: "none", command: "refuses" },
];
(async () => {
  const browser = await launch();
  const out = [];
  for (const c of cases) {
    for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
      const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" });
      await ctx.addInitScript((c) => {
        window.__copied = [];
        window.__written = [];
        window.__clicked = null;
        // Waar de cursor stond toen de klik bij de knop aankwam. Meestal op de knop zelf, maar niet overal: in WebKit
        // op een Mac krijgt een knop de cursor niet van een muisklik
        document.addEventListener("click", (e) => {
          if (e.target.id === "nz-copy") window.__clicked = document.activeElement ? document.activeElement.id : null;
        }, true);
        const fake = { writeText: (text) => (c.clipboard === "works"
          ? (window.__written.push(text), Promise.resolve()) : Promise.reject(new DOMException("mag niet", "NotAllowedError"))) };
        Object.defineProperty(Navigator.prototype, "clipboard", { configurable: true, get: () => (c.clipboard === "none" ? undefined : fake) });
        document.addEventListener("copy", () => {
          const el = document.activeElement, look = el ? getComputedStyle(el) : null;
          window.__copied.push({ text: el && typeof el.value === "string" ? el.value.slice(el.selectionStart, el.selectionEnd) : String(getSelection()),
            box: !!el && el.tagName === "TEXTAREA" && el.className === "copy-box" && el.readOnly,
            look: look ? [look.position, look.opacity, look.fontSize] : null });
        }, true);
        if (c.command === "refuses") document.execCommand = () => false;
      }, c);
      const page = await ctx.newPage();
      const errors = [];
      page.on("pageerror", (e) => errors.push(String(e)));
      await page.goto(url);
      await page.waitForSelector("#rows tr[data-mid]");
      await page.evaluate(() => window.scrollTo(0, 300));
      await page.evaluate(() => document.querySelector("#btn-settings").click());
      await page.waitForSelector("#settings:not(.hidden)");
      await page.waitForTimeout(400);
      if (!(await page.isChecked("#nz-on"))) await page.check("#nz-on");
      await page.waitForSelector("#nz-info:not(.hidden)");
      const key = await page.textContent("#nz-key");
      const place = () => page.evaluate(() => [Math.round(scrollY), Math.round(document.querySelector("#settings").scrollTop)]);
      const texts = () => page.evaluate(() => [...document.querySelectorAll(".toast")].map((t) => t.textContent.trim()));
      await page.locator("#nz-copy").scrollIntoViewIfNeeded();
      const before = { place: await place(), toasts: await texts() };
      await page.click("#nz-copy");
      await page.waitForTimeout(400);
      const toasts = (await texts()).filter((t) => !before.toasts.includes(t));
      out.push({ name: c.name, screen: s.name, keyLength: key.length, toasts, before: before.place, after: await place(),
        clipboard: await page.evaluate(() => typeof navigator.clipboard),
        copied: await page.evaluate((key) => window.__copied.map((x) => ({ key: x.text === key, box: x.box, look: x.look })), key),
        written: await page.evaluate((key) => window.__written.map((x) => x === key), key),
        left: await page.evaluate(() => document.querySelectorAll(".copy-box").length),
        clicked: await page.evaluate(() => window.__clicked),
        focus: await page.evaluate(() => document.activeElement && document.activeElement.id), errors });
      await ctx.close();
    }
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_copy_button_for_the_api_key_also_works_without_a_clipboard(demo_url, tmp_path):
    out = _run_js(tmp_path, "kopieren.js", COPY_JS, demo_url)
    assert [(c["name"], c["screen"]) for c in out] == [(n, s) for n in ("zonder klembord", "met klembord",
                                                                        "klembord weigert", "niets lukt")
                                                       for s in ("pc", "telefoon")]
    done, failed = ["API-key gekopieerd"], ["Kopiëren lukt hier niet; selecteer de key en kopieer hem zelf."]
    # De browser kopieerde precies de key, uit het tijdelijke tekstvak: alleen-lezen (geen schermtoetsenbord), niet te
    # zien, vast in beeld (de pagina verschuift er niet van) en met letters waar iOS niet op inzoomt
    via_box = [{"key": True, "box": True, "look": ["fixed", "0", "16px"]}]
    for c in out:
        where = (c["name"], c["screen"])
        assert not c["errors"] and c["keyLength"] == 32, c
        # Hoe het ook afloopt: het tekstvak is weer weg, de cursor staat waar hij bij de klik stond en er is niets
        # verschoven. Meestal is dat op de knop; in WebKit op een Mac krijgt een knop de cursor niet van een klik
        assert c["clicked"] is not None, c
        assert c["left"] == 0 and c["focus"] == c["clicked"] and c["after"] == c["before"], c
        if c["name"] == "zonder klembord":      # de melding van 10.0b5: nu wel gekopieerd
            assert c["clipboard"] == "undefined" and c["copied"] == via_box and c["toasts"] == done, c
        elif c["name"] == "met klembord":       # zoals het was: via het klembord van de browser, zonder tekstvak
            assert c["written"] == [True] and c["copied"] == [] and c["toasts"] == done, c
        elif c["name"] == "klembord weigert":   # dan alsnog met het tekstvak
            assert c["written"] == [] and c["copied"] == via_box and c["toasts"] == done, c
        else:                                   # en lukt ook dat niet, dan zegt de app dat
            assert c["copied"] == [] and c["written"] == [] and c["toasts"] == failed, where


# Sinds 10.1: alle kenmerken die de afzender aanvinkte in een geopende spot, en de kolommen van de lijst zelf instellen
# (kiezen welke je ziet, en de breedte verslepen; allebei standaard uit, en per apparaat bewaard in de browser).
COLS_JS = r"""
(async () => {
  const browser = await launch();
  const out = {};
  const KEY = "spotapp-cols";
  const open = async (width, height, saved, more = {}) => {
    const ctx = await browser.newContext({ viewport: { width, height }, locale: "nl-NL", ...more });
    if (saved) await ctx.addInitScript(([k, v]) => { if (localStorage.getItem(k) === null) localStorage.setItem(k, v); }, [KEY, saved]);
    const page = await ctx.newPage();
    page.errors = [];
    page.on("pageerror", (e) => page.errors.push(String(e)));
    page.done = async (name, result) => { out[name] = { ...result, errors: page.errors }; await ctx.close(); };
    await page.goto(url);
    await ready(page);
    return page;
  };
  const ready = async (page) => {
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForFunction(() => state.status);
    await page.waitForTimeout(200);
    await toasts(page);
  };
  const toasts = (page) => page.evaluate(() => document.querySelectorAll(".toasts > *").forEach((n) => n.remove()));
  // De breedte van elke kolom, in de kop en in de eerste rij (0 = niet te zien)
  const look = (page) => page.evaluate(() => {
    const names = ["title", "genre", "poster", "size", "age", "act"];
    const w = (el) => (el ? Math.round(el.getBoundingClientRect().width) : 0);
    const row = document.querySelector("#rows tr[data-mid]"), head = document.querySelector("#list-head-row");
    const table = document.querySelector("#view-list table.spots");
    return { head: Object.fromEntries(names.map((n) => [n, w(head.querySelector(n === "title" ? '[data-sort="title"]' : ".c-" + n))])),
             row: Object.fromEntries(names.map((n) => [n, w(row.querySelector(n === "title" ? ".t-title" : ".c-" + n))])),
             right: Math.round(head.querySelector(".c-act").getBoundingClientRect().right), table: Math.round(table.getBoundingClientRect().right),
             grips: [...head.querySelectorAll(".col-grip")].filter((g) => g.offsetWidth).length, sort: state.sort,
             line: document.querySelectorAll(".col-line").length, saved: JSON.parse(localStorage.getItem("spotapp-cols")) };
  });
  const settings = async (page, change) => {
    await toasts(page);
    await page.click("#btn-settings");
    await page.waitForSelector("#settings:not(.hidden)");
    const boxes = await page.evaluate(() => ({ shown: document.querySelector("#cols-box").offsetHeight > 0,
      own: document.querySelector("#cols-own").checked, drag: document.querySelector("#cols-drag").checked,
      pick: document.querySelector("#cols-pick").offsetHeight > 0, more: document.querySelector("#cols-drag-more").offsetHeight > 0,
      ticks: [...document.querySelectorAll("#cols-pick [data-col]")].filter((e) => e.checked).map((e) => e.dataset.col) }));
    const extra = change ? await change() : null;
    await page.click("#settings-form .modal-actions button");
    await page.waitForSelector("#settings", { state: "hidden" });
    await toasts(page);
    return { boxes, extra };
  };
  const pull = async (page, col, dx) => {
    const b = await page.locator(`th.c-${col} .col-grip`).boundingBox();
    const x = b.x + 3, y = b.y + b.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    for (let i = 1; i <= 4; i++) await page.mouse.move(x + (dx * i) / 4, y);
    const during = await page.evaluate(() => ({ line: Math.round(document.querySelector(".col-line")?.getBoundingClientRect().left ?? -1),
      body: document.body.classList.contains("col-drag") }));
    await page.mouse.up();
    await page.waitForTimeout(60);
    return { ...during, x: Math.round(b.x + dx) };
  };

  {  // Een pc: van standaard naar eigen kolommen en breedtes, opnieuw laden, terugzetten en weer uitzetten
    const page = await open(1280, 800);
    const plain = await look(page);
    const first = await settings(page, async () => { await page.check("#cols-own"); await page.check("#cols-drag"); });
    const same = await look(page);
    const second = await settings(page, async () => { await page.uncheck('#cols-pick [data-col="genre"]'); });
    const hidden = await look(page);
    const guide = await pull(page, "poster", 40);
    const dragged = await look(page);
    await pull(page, "age", 500);                       // veel te ver: niet smaller dan het kan
    const least = await look(page);
    await pull(page, "poster", -3000);                  // de andere kant op: de titel houdt genoeg over
    const most = await look(page);
    await page.reload();
    await ready(page);
    const kept = await look(page);
    await page.locator("th.c-size .col-grip").click({ position: { x: 3, y: 12 } });   // een tik zonder slepen sorteert
    await page.waitForFunction(() => state.sort === "size");
    await page.locator("th.c-size .col-grip").focus();
    await page.keyboard.press("ArrowRight");
    const key = await look(page);
    const reset = await settings(page, async () => {
      await page.click("#cols-reset");
      return { text: await page.textContent("#cols-reset-res"), now: await look(page) };
    });
    const off = await settings(page, async () => { await page.uncheck("#cols-own"); await page.uncheck("#cols-drag"); });
    const end = await look(page);
    const again = await settings(page);
    await page.done("pc", { plain, first, same, second, hidden, guide, dragged, least, most, kept, key, reset, off, end, again });
  }
  {  // Een tablet: rechtop vallen er standaard kolommen weg, die kun je hier juist aanzetten; daarna gedraaid en smal
    const page = await open(1180, 820, JSON.stringify({ own: true, show: ["genre", "size", "age"], drag: true, w: { genre: 400, size: 100 } }), { hasTouch: true });
    const wide = await look(page);
    const turn = async (width, height) => {
      await page.setViewportSize({ width, height });
      await page.waitForFunction((w) => innerWidth === w, width);
      await frame(page);
    };
    await turn(820, 1180);
    const upright = await look(page);
    await turn(402, 874);
    const narrow = { ...(await look(page)), hasGenre: await page.evaluate(() => document.querySelector("#rows .c-genre").offsetWidth > 0) };
    const box = await settings(page);
    await turn(1180, 820);
    await page.done("tablet", { wide, upright, narrow, box, back: await look(page) });
  }
  {  // Voor het eerst kiezen op een tablet rechtop: aangevinkt staat wat je daar ziet
    const page = await open(820, 1180);
    await page.done("first", { plain: await look(page), box: await settings(page) });
  }
  {  // Onzin in de opslag van de browser: dan gewoon de standaard
    const page = await open(1280, 800, '{"own":1,"show":"x","drag":true,"w":{"genre":"9","poster":1e9,"size":-5,"x":3}}');
    await page.done("odd", { look: await look(page), cols: await page.evaluate(() => cols) });
  }
  {  // De kenmerken in een geopende spot, met de talen Nederlands en Engels
    const page = await open(1280, 800);
    const rows = async () => {
      await page.waitForSelector("#d-desc .d-text, #d-desc p");
      return page.evaluate(() => { const c = [...document.querySelectorAll("#d-head .kv > div")].map((d) => d.textContent.trim());
        return Object.fromEntries(c.filter((_, i) => i % 2 === 0).map((k, i) => [k, c[2 * i + 1]])); });
    };
    await page.route("**/api/spot/**", async (route) => {
      const res = await route.fetch(), j = await res.json();
      if (page.names) j.details = page.names;
      await route.fulfill({ response: res, json: j });
    });
    await page.click("#rows tr[data-mid] .t-title");
    await page.waitForFunction(() => document.querySelector("#d-head .kv").textContent.includes("Formaat"));
    const real = await rows();
    await page.keyboard.press("Escape");
    page.names = [["Formaat", ["x264"]], ["Taal", ["Engels gesproken", '<img src=x onerror="window.hacked=1">']]];
    await page.click("#rows tr[data-mid]:nth-child(2) .t-title");
    await page.waitForFunction(() => document.querySelector("#d-head .kv").textContent.includes("Taal"));
    await page.done("details", { real, odd: await rows(), hacked: await page.evaluate(() => window.hacked ?? null) });
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_columns_of_the_list_and_details_of_a_spot(demo_url, tmp_path):
    out = _run_js(tmp_path, "kolommen.js", COLS_JS, demo_url)
    for name, part in out.items():
        assert not part["errors"], (name, part["errors"])
    pc = out["pc"]
    default = {"genre": 120, "poster": 120, "size": 80, "age": 135, "act": 170}
    widths = lambda s: {k: v for k, v in s["head"].items() if k != "title"}
    for name in ("plain", "same", "hidden", "dragged", "least", "most", "kept", "key", "end"):  # kop en rijen gelijk, niets buiten de tabel
        assert pc[name]["head"] == pc[name]["row"] and abs(pc[name]["right"] - pc[name]["table"]) <= 1, (name, pc[name])
        assert pc[name]["line"] == 0, name
    # Standaard uit: niets te slepen, alles zoals het was. Aanzetten verandert nog niets aan wat je ziet.
    assert widths(pc["plain"]) == default and pc["plain"]["grips"] == 0 and pc["plain"]["saved"] is None, pc["plain"]
    assert pc["first"]["boxes"] == {"shown": True, "own": False, "drag": False, "pick": False, "more": False,
                                    "ticks": ["genre", "poster", "size", "age"]}, pc["first"]
    assert pc["same"]["head"] == pc["plain"]["head"] and pc["same"]["grips"] == 4, pc["same"]
    assert pc["second"]["boxes"]["own"] and pc["second"]["boxes"]["drag"] and pc["second"]["boxes"]["pick"], pc["second"]
    # Genre weg: de titel krijgt de ruimte, de rest blijft staan
    title = pc["plain"]["head"]["title"]
    assert widths(pc["hidden"]) == {**default, "genre": 0} and pc["hidden"]["head"]["title"] == title + 120, pc["hidden"]
    assert pc["hidden"]["grips"] == 3, pc["hidden"]
    # Slepen: een lijn schuift mee, daarna is de kolom smaller en de titel breder. Het sorteert niet.
    assert pc["guide"]["body"] and abs(pc["guide"]["line"] - pc["guide"]["x"]) <= 1, pc["guide"]
    assert widths(pc["dragged"]) == {**default, "genre": 0, "poster": 80} and pc["dragged"]["sort"] == "new", pc["dragged"]
    assert pc["dragged"]["head"]["title"] == title + 160 and pc["dragged"]["saved"]["w"] == {"poster": 80}, pc["dragged"]
    assert pc["least"]["head"]["age"] == 56 and pc["most"]["head"]["title"] >= 100, (pc["least"], pc["most"])
    assert pc["most"]["head"]["poster"] > 300 and pc["most"]["sort"] == "new", pc["most"]
    assert pc["kept"]["head"] == pc["most"]["head"], (pc["most"], pc["kept"])   # ook na opnieuw laden
    assert pc["key"]["sort"] == "size" and pc["key"]["head"]["size"] == 70, pc["key"]   # tik sorteert, pijltje maakt smaller
    # Terugzetten werkt meteen en laat de keuze van de kolommen staan; daarna alles uit: weer precies zoals het was
    assert widths(pc["reset"]["extra"]["now"]) == {**default, "genre": 0} and pc["reset"]["extra"]["now"]["saved"]["w"] == {}, pc["reset"]
    assert "standaardbreedte" in pc["reset"]["extra"]["text"], pc["reset"]
    assert pc["end"]["head"] == pc["plain"]["head"] and pc["end"]["grips"] == 0, pc["end"]
    assert pc["again"]["boxes"]["ticks"] == ["poster", "size", "age"] and not pc["again"]["boxes"]["own"], pc["again"]
    tablet = out["tablet"]
    assert tablet["wide"]["head"]["poster"] == 0 and tablet["wide"]["head"]["genre"] > 200, tablet["wide"]
    assert tablet["wide"]["head"]["title"] >= 100 and tablet["upright"]["head"]["title"] >= 100, tablet
    up = tablet["upright"]["head"]   # rechtop: te weinig plek, dus naar verhouding smaller, maar alles staat er
    assert 50 < up["genre"] < 400 and 56 <= up["size"] <= 100 and up["poster"] == 0 and up["age"] >= 56, up
    assert tablet["upright"]["head"] == tablet["upright"]["row"], tablet["upright"]
    assert tablet["upright"]["saved"]["w"] == {"genre": 400, "size": 100}, tablet["upright"]   # je eigen breedte blijft bewaard
    assert tablet["back"]["head"] == tablet["wide"]["head"], tablet
    # Telefoon: de eigen indeling, zonder kolommen, streepjes of de keuze bij Instellingen
    assert tablet["narrow"]["grips"] == 0 and not tablet["narrow"]["hasGenre"] and tablet["narrow"]["row"]["poster"] > 0, tablet["narrow"]
    assert not tablet["box"]["boxes"]["shown"], tablet["box"]
    first = out["first"]
    assert widths(first["plain"]) == {**default, "genre": 0, "poster": 0, "size": 0}, first
    assert first["box"]["boxes"]["ticks"] == ["age"], first
    odd = out["odd"]  # alleen wat klopt is overgenomen, binnen de grenzen, en de titel houdt genoeg over
    assert odd["cols"] == {"own": False, "show": None, "drag": True, "w": {"poster": 600, "size": 56}}, odd
    assert odd["look"]["head"]["title"] >= 100 and min(widths(odd["look"]).values()) >= 50, odd
    details = out["details"]
    assert details["real"]["Formaat"] == "x264" and details["real"]["Genre"] and "Grootte" in details["real"], details
    assert list(details["real"]).index("Formaat") < list(details["real"]).index("Genre"), details
    assert details["odd"]["Taal"] == 'Engels gesproken, <img src=x onerror="window.hacked=1">' and details["hacked"] is None, details
    assert "Genre" not in details["odd"], details


# Sinds 10.1: downloads volgen in SABnzbd. De stand komt elke 3 seconden binnen; een klik precies op dat moment en de
# vraag 'Zeker weten?' moeten dat overleven, en een antwoord van voor je klik mag de rij niet terugzetten.
SAB_CARD_JS = r"""
const card = () => {
  const el = (id) => document.getElementById(id), shown = (id) => !el(id).classList.contains("hidden");
  return { shown: shown("dls-sab"), on: el("dls-sab").classList.contains("on"), name: el("sab-name").textContent, info: el("sab-info").textContent,
    err: shown("sab-err") ? el("sab-err").textContent : "", bar: shown("sab-bar") ? document.querySelector("#sab-bar span").style.width : null,
    buttons: ["sab-update", "sab-open", "sab-toggle", "sab-setup"].filter(shown).map((id) => el(id).textContent + (el(id).classList.contains("primary") ? "*" : "")),
    href: shown("sab-open") ? el("sab-open").getAttribute("href") : "", wide: document.documentElement.scrollWidth - innerWidth,
    tag: document.querySelector('#cats a[data-view="downloads"] .nav-tag')?.textContent || "" };
};
"""
DOWNLOADS_JS = SAB_CARD_JS + r"""
(async () => {
  const browser = await launch();
  const out = {};
  for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
    const page = await (await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" })).newPage();
    const errors = [], o = out[s.name] = { errors };
    page.on("pageerror", (e) => errors.push(String(e)));
    let polls = 0, hold = null;
    await page.route("**/api/downloads", async (route) => {
      polls++;
      const res = await route.fetch();
      if (hold) { const h = hold; hold = null; h.got(); await h.go; }
      await route.fulfill({ response: res }).catch(() => {});
    });
    const look = () => page.evaluate(() => ({ view: state.view, state: document.querySelector("#dls-state").textContent,
      all: document.querySelector("#dls-all").textContent, off: document.querySelector("#dls-off").textContent,
      shown: ["dls-off", "dls-body", "dls-none", "dls-all", "dls-rest"].filter((id) => !document.getElementById(id).classList.contains("hidden")),
      wide: document.documentElement.scrollWidth - innerWidth,
      rows: [...document.querySelectorAll("#dls-queue .dl, #dls-history .dl")].map((el) => ({
        name: el.querySelector(".dl-name").textContent, info: el.querySelector(".dl-info").textContent,
        bar: el.querySelector(".dl-bar").classList.contains("hidden") ? null : el.querySelector(".dl-bar span").style.width,
        buttons: [...el.querySelectorAll("button")].map((b) => b.textContent),
        err: el.querySelector(".dl-err").textContent })) }));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForFunction(() => /3 in wachtrij/.test(document.querySelector("#queue").textContent));
    const phone = s.name === "telefoon";
    if (phone) { await page.click("#btn-menu"); await page.waitForTimeout(400); }
    await page.click(phone ? "#queue-m" : "#queue");          // de tekst over de wachtrij opent het scherm
    await page.waitForSelector("#dls-queue .dl");
    o.open = await look();
    // Vanzelf bijgewerkt, zonder dat de rijen vervangen worden
    await page.evaluate(() => { window.first = document.querySelector("#dls-queue .dl"); });
    const n = polls;
    await page.waitForFunction(() => performance.now() > 0);
    while (polls < n + 2) await page.waitForTimeout(100);
    o.same = await page.evaluate(() => window.first === document.querySelector("#dls-queue .dl"));
    // Pauzeren, met een verversing tussen het indrukken en loslaten
    const first = page.locator("#dls-queue .dl").nth(0), second = page.locator("#dls-queue .dl").nth(1);
    const box = await first.locator("button").nth(0).boundingBox();
    await page.mouse.move(box.x + 10, box.y + 10);
    await page.mouse.down();
    await page.evaluate(() => loadDownloads());
    // Een oud antwoord dat pas na de klik binnenkomt (de download liep toen nog) telt niet meer
    let got, go;
    const old = new Promise((r) => { got = r; });
    hold = { got, go: new Promise((r) => { go = r; }) };
    await page.evaluate(() => { window.late = loadDownloads(); });
    await old;
    await page.mouse.up();
    await page.waitForFunction(() => /^Gepauzeerd/.test(document.querySelector("#dls-queue .dl .dl-info").textContent));
    go();
    await page.evaluate(() => window.late);
    o.paused = await look();
    await first.locator("button").nth(0).click();
    await page.waitForFunction(() => /^Wordt gedownload/.test(document.querySelector("#dls-queue .dl .dl-info").textContent));
    // Annuleren vraagt eerst of je het zeker weet, ook als de stand intussen binnenkomt
    await second.locator("button").nth(1).click();
    await page.evaluate(() => loadDownloads());
    o.sure = await look();
    await second.locator("button").nth(1).click();
    await page.waitForFunction(() => document.querySelectorAll("#dls-queue .dl").length === 2);
    o.cancelled = await look();
    await page.click("#dls-all");
    await page.waitForFunction(() => document.querySelector("#dls-all").textContent === "Alles hervatten");
    o.allPaused = await look();
    await page.click("#dls-all");
    await page.waitForFunction(() => document.querySelector("#dls-all").textContent === "Alles pauzeren");
    o.back = await look();
    // Bovenaan staat hoe het met je eigen SABnzbd is; de lijst leegmaken vraagt eerst of je het zeker weet
    o.card = await page.evaluate(card);
    await page.click("#dls-clear");
    o.clearAsk = await page.evaluate(() => [document.querySelector("#dls-clear").textContent, document.querySelectorAll("#dls-history .dl").length]);
    await page.click("#dls-clear");
    await page.waitForFunction(() => document.querySelectorAll("#dls-history .dl").length === 1);
    o.cleared = await look();
    o.clearGone = await page.evaluate(() => document.querySelector("#dls-clear").classList.contains("hidden"));
    // Ander scherm: dan vraagt hij niets meer
    await page.evaluate(() => openView("list"));
    await page.waitForTimeout(300);
    const m = polls;
    await page.waitForTimeout(3500);
    o.quiet = polls === m;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    if (!phone) await (await fetch(url + "test/reset")).text();
  }
  // Kiest iemand een ander downloadprogramma (hier zoals vanuit een ander tabblad: niet via het venster Instellingen),
  // dan is het scherm weg, ook als het openstond. Je staat dan op 'Alles', met de spots van Alles: tot 10.1.1 stonden
  // daar nog de rijen van de map waar je vandaan kwam.
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "nl-NL" })).newPage();
  await page.goto(url);
  await page.waitForSelector('#cats a[data-view="downloads"]');
  await page.waitForSelector("#rows tr[data-mid]");
  const list = () => page.evaluate(() => ({ on: document.querySelector("#cats a.on")?.dataset.cat, n: state.groups.length,
    cats: [...new Set(state.groups.map((g) => g.best.category))].sort(),
    rows: [...document.querySelectorAll("#rows tr[data-mid]")].slice(0, 5).map((r) => r.dataset.mid) }));
  const all = await list();
  await page.click('#cats a[data-view="list"][data-cat="films"]');
  await page.waitForFunction(() => state.groups.length && state.groups.every((g) => g.best.category === "films"));
  const films = await list();
  await page.click('#cats a[data-view="downloads"]');
  await page.waitForSelector("#dls-queue .dl");
  await page.evaluate(() => api("/api/settings", { method: "POST", body: { download_client: "nzbget" } }));
  await page.waitForFunction(() => state.view === "list");
  await page.waitForFunction(() => !document.querySelector("#list-count").textContent.includes("zoeken"));
  out.nzbget = await page.evaluate(() => ({ menu: document.querySelectorAll('#cats a[data-view="downloads"]').length,
    go: document.querySelector("#queue").classList.contains("go") }));
  out.jump = { all, films, after: await list(), top: await page.evaluate(() => scrollY) };
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_follow_and_steer_downloads(tmp_path):
    sab = JobsSab()
    data = tmp_path / "data"
    data.mkdir()
    path = str(data / "spots.db")
    create_app(db_path=path, data_dir=str(data), start_scheduler=False, demo=True)   # voorbeeldspots
    db = DB(path)
    db.save_settings({"sab_apikey": KEY, "sab_url": "http://sab.local:8080"})
    svc = SpotService(db, data / "cache", sab_transport=httpx.MockTransport(sab))
    app = create_app(db_path=path, data_dir=str(data), service=svc, start_scheduler=False)
    app.state.lists.seen()  # de melding over de black- en whitelists is al gezien

    @app.get("/test/reset")
    def reset():
        sab.__init__()
        return {}
    app.router.routes.insert(0, app.router.routes.pop())
    with _serve(app) as url:
        out = _run_js(tmp_path, "downloads.js", DOWNLOADS_JS, url)
    for name in ("pc", "telefoon"):
        o = out[name]
        assert not o["errors"], o["errors"]
        assert o["open"]["view"] == "downloads" and o["open"]["shown"] == ["dls-body", "dls-all"], o["open"]
        assert o["open"]["state"] == "10.5 MB/s · nog 950 MB · nog 0:02:30" and o["open"]["all"] == "Alles pauzeren"
        rows = o["open"]["rows"]
        assert [r["name"] for r in rows] == ["Eerste download", "Tweede download", "Derde download",
                                             "Wordt uitgepakt", "Ging mis", "Is klaar"], rows
        assert rows[0]["info"] == "Wordt gedownload · 60% · 600 MB van 1000 MB · nog 0:01:40" and rows[0]["bar"] == "60%"
        assert rows[1]["info"] == "Wacht · 500 MB" and rows[1]["buttons"] == ["Pauzeren", "Annuleren"], rows[1]
        assert rows[2]["info"] == "Gepauzeerd · 75% · 150 MB van 200 MB", rows[2]
        assert rows[2]["buttons"] == ["Hervatten", "Annuleren"]
        assert rows[3]["info"] == "Uitpakken · 3.0 GB" and rows[3]["bar"] is None and rows[3]["buttons"] == []
        assert rows[4]["info"].startswith("Mislukt · ") and rows[4]["err"] == "Aborted, cannot be completed", rows[4]
        assert rows[5]["info"].startswith("Klaar · 5.0 GB · ") and rows[5]["err"] == "", rows[5]
        assert o["same"] is True and o["quiet"] is True
        assert all(o[k]["wide"] <= 0 for k in ("open", "paused", "sure", "cancelled")), o
        assert o["paused"]["rows"][0]["info"].startswith("Gepauzeerd · 60%"), o["paused"]
        assert o["paused"]["rows"][0]["buttons"] == ["Hervatten", "Annuleren"], o["paused"]
        assert o["sure"]["rows"][1]["buttons"] == ["Pauzeren", "Zeker weten? Klik nogmaals"], o["sure"]
        assert [r["name"] for r in o["cancelled"]["rows"]][:2] == ["Eerste download", "Derde download"], o["cancelled"]
        assert o["allPaused"]["state"] == "Alles is gepauzeerd · nog 450 MB", o["allPaused"]
        assert o["allPaused"]["rows"][0]["info"] == "Wacht · 60% · 600 MB van 1000 MB", o["allPaused"]
        assert o["back"]["state"].startswith("10.5 MB/s"), o["back"]
        assert o["card"] == {"shown": True, "on": True, "name": "SABnzbd 5.2.1 draait", "bar": None, "err": "", "tag": "",
                             "info": "Je eigen SABnzbd op http://sab.local:8080", "href": "http://sab.local:8080/",
                             "buttons": ["SABnzbd openen", "Instellen…"], "wide": o["card"]["wide"]}, o["card"]
        assert o["card"]["wide"] <= 0 and o["clearAsk"] == ["Zeker weten? Klik nogmaals", 3], o
        assert [r["name"] for r in o["cleared"]["rows"]][2:] == ["Wordt uitgepakt"] and o["clearGone"], o["cleared"]
    assert out["nzbget"] == {"menu": 0, "go": False}, out["nzbget"]
    jump = out["jump"]
    assert jump["all"]["on"] == "" and len(jump["all"]["cats"]) > 1 and jump["films"]["cats"] == ["films"], jump
    assert jump["films"]["n"] < jump["all"]["n"] and jump["films"]["rows"] != jump["all"]["rows"], jump
    assert jump["after"] == jump["all"] and jump["top"] == 0, jump
    # Precies deze opdrachten kwamen bij SABnzbd aan (die van de telefoon; na de pc begon de wachtrij opnieuw)
    assert sab.steered() == [("queue", "pause", "SABnzbd_nzo_aaa", None), ("queue", "resume", "SABnzbd_nzo_aaa", None),
                             ("queue", "delete", SECOND, "1"), ("pause", None, None, None),
                             ("resume", None, None, None), ("history", "delete", "all", None)], sab.steered()


# Sinds 10.1b3: de ingebouwde SABnzbd bedien je bovenaan Downloads. Hier met nagemaakte antwoorden (de ingebouwde zelf
# is er alleen onder Windows; de server erachter: tests/test_sabembed.py).
EMBEDDED_JS = SAB_CARD_JS + r"""
(async () => {
  const browser = await launch();
  const out = {};
  for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
    const page = await (await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" })).newPage();
    const errors = [], posts = [], o = out[s.name] = { errors, posts };
    page.on("pageerror", (e) => errors.push(String(e)));
    const sab = { embedded: true, available: true, enabled: true, installed: "5.2.0", pinned: "5.2.1", size: 1 << 25, update: true,
      running: true, phase: "", progress: 0, error: "", can_manage: true, local: true, server: true, keep: false,
      folder: "o:\\downloads", url: "http://127.0.0.1:8099" };
    await page.route("**/api/status", async (r) => {
      const res = await r.fetch(), j = await res.json();
      await r.fulfill({ response: res, json: { ...j, sab_embed: true, sab_update: sab.update && sab.can_manage, configured: { nntp: true, download: true } } });
    });
    const down = () => (sab.running ? { ok: true, queue: [], history: [], count: 0, paused: false, speed: "", left: 0, version: "5.2.0" }
      : { ok: false, down: true, error: "De ingebouwde SABnzbd is gestopt. Hij start vanzelf als je een spot verstuurt." });
    await page.route("**/api/downloads", (r) => r.fulfill({ json: { client: "sabnzbd", ...down(), sab } }));
    await page.route("**/api/queue", (r) => r.fulfill({ json: { client: "sabnzbd", ...down() } }));
    await page.route("**/api/sabnzbd**", (r) => r.fulfill({ json: sab }));
    await page.route("**/api/sabnzbd/*", (r) => {
      const what = new URL(r.request().url()).pathname.split("/").pop();
      posts.push(what);
      if (what === "update") Object.assign(sab, { phase: "download", progress: 40 });
      else sab.running = what === "start";
      return r.fulfill({ json: sab });
    });
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    const phone = s.name === "telefoon";
    if (phone) { await page.click("#btn-menu"); await page.waitForTimeout(400); }
    await page.click('#cats a[data-view="downloads"]');
    const named = (text) => page.waitForFunction((x) => document.querySelector("#sab-name").textContent === x, text);
    await named("SABnzbd 5.2.0 draait");
    o.running = await page.evaluate(card);
    await page.click("#sab-toggle");
    await named("SABnzbd 5.2.0 staat uit");
    await page.waitForFunction(() => !document.querySelector("#dls-off").classList.contains("hidden"));
    o.stopped = await page.evaluate(card);
    o.off = await page.textContent("#dls-off");
    await page.click("#sab-toggle");
    await named("SABnzbd 5.2.0 draait");
    await page.click("#sab-update");
    await named("SABnzbd ophalen… 40%");
    o.busy = await page.evaluate(card);
    Object.assign(sab, { phase: "", installed: "5.2.1", update: false });
    await named("SABnzbd 5.2.1 draait");
    await page.waitForFunction(() => !document.querySelector(".nav-tag"));
    o.done = await page.evaluate(card);
    // Instellen… opent Instellingen bij het downloadprogramma; daar staat alleen nog het instellen
    await page.route("**/api/settings", async (r) => {
      const res = await r.fetch();
      await r.fulfill({ response: res, json: { ...(await res.json()), download_client: "sabnzbd", sab_embedded: true } });
    });
    await page.click("#sab-setup");
    await page.waitForFunction(() => !document.querySelector("#emb-daily").classList.contains("hidden"));
    await page.waitForTimeout(200);
    o.settings = await page.evaluate(() => ({ top: Math.round(document.querySelector("#dl-box").getBoundingClientRect().top),
      buttons: [...document.querySelectorAll("#emb-box button, #emb-box a")].filter((b) => b.offsetParent).map((b) => b.textContent) }));
    await page.click("#emb-go");
    o.back = await page.evaluate(() => [state.view, document.querySelector("#settings").classList.contains("hidden")]);
    // Wie hem niet mag bijwerken (netwerk zonder wachtwoord), ziet daar ook geen knop of merkje voor
    Object.assign(sab, { installed: "5.2.0", update: true, can_manage: false, url: "" });
    await named("SABnzbd 5.2.0 draait");
    o.phone = await page.evaluate(card);
    Object.assign(sab, { installed: "", update: false, running: false, folder: "" });
    await named("SABnzbd is nog niet opgehaald");
    o.none = await page.evaluate(card);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_operate_the_embedded_sabnzbd(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(db_path=str(data / "spots.db"), data_dir=str(data), start_scheduler=False, demo=True)
    with _serve(app) as url:
        out = _run_js(tmp_path, "embedded.js", EMBEDDED_JS, url)
    for name in ("pc", "telefoon"):
        o = out[name]
        assert not o["errors"], o["errors"]
        assert all(o[k]["wide"] <= 0 for k in ("running", "stopped", "busy", "done", "phone", "none")), o
        r = o["running"]
        assert r["on"] and r["info"] == "Ingebouwd · downloads komen in o:\\downloads" and r["tag"] == "update", r
        assert r["buttons"] == ["Bijwerken naar 5.2.1*", "SABnzbd openen", "Stoppen", "Instellen…"], r
        assert r["href"] == "http://127.0.0.1:8099", r
        assert not o["stopped"]["on"] and o["stopped"]["buttons"] == ["Bijwerken naar 5.2.1", "Starten*", "Instellen…"], o["stopped"]
        assert "start vanzelf" in o["off"], o["off"]
        assert o["busy"]["bar"] == "40%" and o["busy"]["buttons"] == ["Instellen…"], o["busy"]
        assert o["done"]["tag"] == "" and o["done"]["buttons"] == ["SABnzbd openen", "Stoppen", "Instellen…"], o["done"]
        assert o["posts"] == ["stop", "start", "update"], o["posts"]
        assert -40 < o["settings"]["top"] < 200 and o["settings"]["buttons"] == ["Verwijderen", "Naar Downloads"], o["settings"]
        assert o["back"] == ["downloads", True], o["back"]
        assert o["phone"]["tag"] == "" and o["phone"]["buttons"] == ["Stoppen", "Instellen…"], o["phone"]
        assert not o["none"]["on"] and o["none"]["info"] == "Ingebouwd" and o["none"]["buttons"] == ["Instellen…*"], o["none"]


# Sinds 10.1: een icoontje per categorie voor de titel, zelf aan te zetten en per apparaat.
ICONS_JS = r"""
(async () => {
  const browser = await launch();
  const out = {};
  for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
    const page = await (await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL" })).newPage();
    const errors = [], o = out[s.name] = { errors };
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
    const look = () => page.evaluate(() => {
      const rows = [...document.querySelectorAll("#rows tr:not(.variant)")], icons = [...document.querySelectorAll("#rows .ci")];
      return { rows: rows.length, icons: icons.length, first: rows.every((r) => !r.querySelector(".ci") || r.querySelector(".t-title").firstElementChild.classList.contains("ci")),
        kinds: [...new Set(icons.map((i) => i.className + "|" + i.getAttribute("aria-label")))].sort(),
        drawn: icons.every((i) => i.offsetWidth === 18 && i.offsetHeight === 18 && getComputedStyle(i).backgroundImage.startsWith("url(\"data:image/svg+xml,")),
        wide: document.documentElement.scrollWidth - innerWidth };
    });
    const choose = async (on) => {
      await page.click("#btn-settings");
      await page.waitForSelector("#settings:not(.hidden)");
      const was = await page.evaluate(() => ({ on: document.querySelector("#cat-icons").checked,
        shown: !!document.querySelector("#icons-box").offsetHeight, legend: document.querySelectorAll("#cat-legend .ci").length }));
      await page.setChecked("#cat-icons", on);
      await page.click("#settings-form .modal-actions button");
      await page.waitForSelector("#settings", { state: "hidden" });
      await page.waitForTimeout(500);
      return was;
    };
    const go = async (cat) => {
      await page.evaluate((c) => openView("list", c), cat);
      await page.waitForFunction((c) => state.category === c && document.querySelector("#list-title").textContent === (c ? "Films" : "Alles"), cat);
      await page.waitForTimeout(400);
    };
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.waitForTimeout(300);
    o.plain = await look();
    o.box = await choose(true);
    o.on = await look();
    await go("films");
    o.films = await look();
    await go("");
    o.back = await look();
    await page.reload();                                       // onthouden
    await page.waitForSelector("#rows tr .ci");
    o.again = await look();
    o.boxAgain = await choose(false);
    o.off = await look();
    o.saved = await page.evaluate(() => localStorage.getItem("spotapp-cat-icons"));
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_icon_per_category_in_the_mixed_list(demo_url, tmp_path):
    out = _run_js(tmp_path, "icoontjes.js", ICONS_JS, demo_url)
    for name in ("pc", "telefoon"):
        o = out[name]
        assert not o["errors"], o["errors"]
        assert o["plain"]["rows"] >= 50 and o["plain"]["icons"] == 0, o["plain"]          # standaard uit
        assert o["box"] == {"on": False, "shown": True, "legend": 7}, o["box"]
        for step in ("on", "back", "again"):
            assert o[step]["icons"] == o[step]["rows"] >= 50 and o[step]["first"] and o[step]["drawn"], (name, step, o[step])
            assert o[step]["wide"] <= 0, (name, step, o[step])
        assert {"ci ci-films|Films", "ci ci-series|Series"} <= set(o["on"]["kinds"]), o["on"]
        assert o["films"]["rows"] > 0 and o["films"]["icons"] == 0, o["films"]   # daar is alles een film
        assert o["boxAgain"]["on"] is True and o["off"]["icons"] == 0 and o["saved"] is None, o


# Sinds 10.1.1: bij Mijn spots blijft de knop Intrekken in zijn kolom, ook als hij na één klik 'Zeker weten? Klik
# nogmaals' heet. In 10.1 was die tekst breder dan de kolom: op een pc viel de knop rechts half achter de rand van de
# lijst, en op een telefoon brak de tekst midden in een woord. In het Nederlands en het Engels.
OWN_JS = r"""
const form = JSON.parse(process.argv[3]);
(async () => {
  const browser = await launch();
  const out = [];
  for (const locale of ["nl-NL", "en-US"]) for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    if (!out.length) await page.evaluate((body) => api("/api/own-spots", { method: "POST", body }), form);
    await page.evaluate(() => openView("own"));
    await page.waitForSelector("#own-rows [data-withdraw]");
    const look = () => page.evaluate(() => {
      const b = document.querySelector("#own-rows [data-withdraw]"), r = b.getBoundingClientRect();
      const td = b.closest("td").getBoundingClientRect(), table = b.closest("table").getBoundingClientRect();
      // Een woord dat over twee regels verdeeld is, bestaat uit meer dan één rechthoek
      const node = b.firstChild, text = node.data, broken = [];
      for (const m of text.matchAll(/\S+/g)) {
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        if (new Set([...range.getClientRects()].map((x) => Math.round(x.top))).size > 1) broken.push(m[0]);
      }
      return { text, broken, danger: b.classList.contains("danger"), width: Math.round(r.width),
        inCell: r.left >= td.left - 0.5 && r.right <= td.right + 0.5, inTable: r.right <= table.right + 0.5 && r.right <= innerWidth,
        wide: document.documentElement.scrollWidth - innerWidth };
    });
    const before = await look();
    await page.click("#own-rows [data-withdraw]");
    out.push({ locale, screen: s.name, before, sure: await look(), errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_withdraw_button_of_my_spots_stays_inside_the_list(demo_url, tmp_path):
    out = _run_js(tmp_path, "mijnspots.js", OWN_JS, demo_url, json.dumps(form()))
    assert [(o["locale"], o["screen"]) for o in out] == [("nl-NL", "pc"), ("nl-NL", "telefoon"), ("en-US", "pc"), ("en-US", "telefoon")]
    for o in out:
        assert not o["errors"], o
        first, sure = ("Intrekken", "Zeker weten? Klik nogmaals") if o["locale"] == "nl-NL" else ("Withdraw", "Are you sure? Click again")
        assert (o["before"]["text"], o["before"]["danger"]) == (first, False), o
        assert (o["sure"]["text"], o["sure"]["danger"]) == (sure, True) and o["sure"]["width"] > o["before"]["width"], o
        for step in ("before", "sure"):
            assert o[step]["inCell"] and o[step]["inTable"] and o[step]["broken"] == [] and o[step]["wide"] <= 0, (step, o)


# Sinds 10.1b3: NZB downloaden. Ging dat mis, dan opende de browser het foutantwoord als een kale pagina en was je
# zoekopdracht weg. Nu komt er een melding, en bij een spot zonder NZB staat dat er vooraf.
NZB_JS = r"""
(async () => {
  const browser = await launch();
  const out = {};
  for (const s of [{ name: "pc", width: 1280, height: 800 }, { name: "telefoon", width: 402, height: 874 }]) {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, locale: "nl-NL", acceptDownloads: true });
    const page = await ctx.newPage();
    const errors = [], asked = [], o = out[s.name] = { errors, asked };
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("request", (r) => { const u = new URL(r.url()); if (u.pathname.startsWith("/api/nzb/")) asked.push(u.search); });
    await page.goto(url);
    await page.waitForSelector("#rows tr[data-mid]");
    await page.fill("#q", "film");
    await page.waitForFunction(() => state.q === "film" && document.querySelectorAll("#rows tr[data-mid]").length === 4);
    const open = async (mid) => {
      await page.evaluate((m) => openDetail(m), mid);
      await page.waitForFunction(() => !document.querySelector("#d-desc").textContent.includes("Beschrijving laden"));
      return page.evaluate(() => ({ note: document.querySelector(".d-nonzb")?.textContent || "",
        send: document.querySelector("#d-head [data-send-d]").disabled, link: !!document.querySelector("#d-head a[data-nzb]"),
        off: [...document.querySelectorAll("#d-head .d-actions button")].filter((b) => b.disabled).length,
        wide: document.documentElement.scrollWidth - innerWidth }));
    };
    const state_ = () => page.evaluate(() => ({ url: location.pathname, q: state.q, toast: [...document.querySelectorAll(".toast")].map((x) => x.textContent).join("|"),
      text: document.querySelector("#d-head a[data-nzb]")?.textContent }));
    o.good = await open("goed@x");
    const [file] = await Promise.all([page.waitForEvent("download"), page.click("#d-head a[data-nzb]")]);
    o.file = [file.suggestedFilename(), require("fs").readFileSync(await file.path(), "utf8")];
    o.after = await state_();
    o.gone = await open("weg@x");
    await page.click("#d-head a[data-nzb]");
    await page.waitForSelector(".toast.err");
    o.failed = await state_();
    await page.evaluate(() => document.querySelectorAll(".toast").forEach((x) => x.remove()));
    o.none = await open("geen@x");
    o.unknown = await open("bericht-weg@x");
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_nzb_download_fails_with_a_message_and_not_with_a_bare_page(tmp_path):
    names = {"goed@x": "Goede Film 2026", "weg@x": "Verdwenen Film 2026", "geen@x": "Lege Film 2026",
             "bericht-weg@x": "Oude Film 2026"}
    xml = "<Spotnet><Posting><Title>{t}</Title><Description>Tekst</Description>{n}</Posting></Spotnet>"
    heads = {mid: ["Subject: " + title, "X-XML: " + xml.format(t=title, n="" if mid == "geen@x" else
                                                               f"<NZB><Segment>nzb-{mid}</Segment></NZB>")]
             for mid, title in names.items() if mid != "bericht-weg@x"}
    when = time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(time.time() - 3600))
    srv = FakeNNTPServer("free.pt", [{"num": i, "subject": title, "from": "Bart <k@17a09d07z00.1000.1.1.0.S>", "mid": mid,
                                      "date": when} for i, (mid, title) in enumerate(names.items(), 1)],
                         heads, {"nzb-goed@x": special_zip(b"<nzb>goed</nzb>")}, groups={"free.usenet": []})
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_port": srv.port, "nntp_ssl": False, "nntp_user": "u",
                      "nntp_pass": "geheim", "sab_apikey": KEY, "sab_url": "http://sab.local:8080"})
    svc = SpotService(db, tmp_path / "nzb-cache", sab_transport=httpx.MockTransport(JobsSab()))
    svc.sync()
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    app.state.lists.seen()  # de melding over de black- en whitelists is al gezien
    try:
        with _serve(app) as url:
            assert httpx.get(url + "api/nzb/goed@x?check=1").json() == {"ok": True}
            r = httpx.get(url + "api/nzb/geen@x?check=1")
            assert r.status_code == 400 and r.json()["detail"] == "Spot verwijst niet naar een NZB"
            assert httpx.get(url + "api/nzb/onbekend@x?check=1").status_code == 404
            assert [httpx.get(url + "api/spot/" + mid).json().get("nzb") for mid in names] == [True, True, False, None]
            out = _run_js(tmp_path, "nzb.js", NZB_JS, url)
    finally:
        srv.close()
    for name in ("pc", "telefoon"):
        o = out[name]
        assert not o["errors"], o["errors"]
        fine = {"note": "", "send": False, "link": True, "off": 0, "wide": 0}
        assert o["good"] == fine and o["gone"] == fine and o["unknown"] == fine, o   # niet te lezen: dan weten we het niet
        assert o["file"] == ["Goede Film 2026.nzb", "<nzb>goed</nzb>"], o["file"]
        assert o["after"] == {"url": "/", "q": "film", "toast": "", "text": "NZB downloaden"}, o["after"]
        # Mislukt: een melding, en de lijst met je zoekopdracht staat er nog
        assert o["failed"]["url"] == "/" and o["failed"]["q"] == "film" and o["failed"]["text"] == "NZB downloaden", o["failed"]
        assert "niet (meer) beschikbaar" in o["failed"]["toast"], o["failed"]
        assert o["none"] == {"note": "Bij deze spot zit geen NZB: er valt niets te downloaden.", "send": True, "link": False,
                             "off": 2, "wide": 0}, o["none"]
        assert o["asked"] == ["?check=1", "", "?check=1"], o["asked"]


# Sinds 10.1b3: de externe black- en whitelists bij Instellingen, de melding erover en vertrouwen bij een spot. Er gaat
# niets naar buiten: de lijsten komen uit het nep-internet van test_lists.py.
LISTS_JS = r"""
(async () => {
  const browser = await launch();
  const out = {}, shots = process.argv[3];
  const phone = process.argv[4] === "telefoon";
  const page = await (await browser.newContext({ viewport: phone ? { width: 402, height: 874 } : { width: 1280, height: 900 }, locale: "nl-NL",
    deviceScaleFactor: shots ? 2 : 1, colorScheme: process.argv[5] || "light" })).newPage();
  const errors = out.errors = [], posts = out.posts = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("400")) errors.push(m.text()); });
  page.on("request", (r) => { if (r.method() !== "GET") posts.push(r.method() + " " + new URL(r.url()).pathname); });
  const shot = async (name) => { if (shots) { await frame(page); await page.screenshot({ path: `${shots}/${name}.png` }); } };
  const list = (names) => page.waitForFunction((n) => [...document.querySelectorAll("#rows tr[data-mid]")].map((x) => x.dataset.mid).sort().join() === n,
    names.map((x) => x + "@x").sort().join());
  const item = (name) => page.locator(".ext-item", { hasText: name });
  const wide = () => page.evaluate(() => [document.documentElement, document.querySelector("#settings"), ...document.querySelectorAll("#ext-box, #ext-box .ext-item, #toasts .toast")]
    .filter(Boolean).map((x) => x.scrollWidth - x.clientWidth).filter((x) => x > 1).length);
  await page.goto(url);

  // De melding: hij blijft staan tot je iets kiest
  await page.waitForSelector(".toast [data-lists-ok]");
  await list(["Goed", "Gewoon"]);
  out.notice = (await page.textContent(".toast:has([data-lists-ok])")).replace(/\s+/g, " ").trim();
  out.wide1 = await wide();
  await shot("melding");
  await page.click(".toast [data-open-settings]");
  await page.waitForSelector("#ext-lists .ext-item");
  out.toastGone = await page.locator("[data-lists-ok]").count() === 0;
  out.texts = await page.evaluate(() => [...document.querySelectorAll(".ext-item p.muted")].map((x) => x.textContent));
  out.wide2 = await wide();
  await page.locator("#ext-box").scrollIntoViewIfNeeded();
  await page.evaluate(() => document.querySelector("#ext-box").scrollIntoView());
  await shot("instellingen");

  // Uit: de spot is er meteen weer. Aan: weer weg.
  await item("Blacklist van Spotnet").locator("[data-list-on]").uncheck();
  await list(["Fout", "Goed", "Gewoon"]);
  await item("Blacklist van Spotnet").locator("[data-list-on]").check();
  await list(["Goed", "Gewoon"]);
  out.hiddenInfo = await page.waitForFunction(() => { const x = document.querySelector("#hidden-info").textContent; return x.includes("externe blacklist") && x; }).then((x) => x.jsonValue());

  // Wie staat erop, en iemand daarvan vertrouwen
  await item("Blacklist van Spotnet").locator("[data-list-people]").click();
  await page.waitForSelector(".ext-item .blocked-item");
  out.people = (await page.textContent(".ext-item .blocked-item span")).trim();
  out.wide3 = await wide();
  await shot("wie-staat-erop");
  await page.click(".ext-item [data-trust-key]");
  await list(["Fout", "Goed", "Gewoon"]);
  await page.waitForSelector("#trusted-list [data-untrust-key]");
  out.trusted = await page.textContent("#trusted-list");
  await page.click("#trusted-list [data-untrust-key]");
  await list(["Goed", "Gewoon"]);

  // Een eigen lijst: eerst een verkeerd adres, dan met Enter toevoegen; hij staat uit
  await page.click("#ext-more summary");
  // Op een trage computer kan het antwoord op een eerdere vraag pas binnenkomen als de lijst er al bij staat: dat oude
  // antwoord mag hem niet weer weghalen (gezien op GitHub bij de bouw van 10.1b3)
  await page.route("**/api/lists", async (r) => {
    if (r.request().method() !== "GET") return r.continue();
    const res = await r.fetch();
    await new Promise((done) => setTimeout(done, 700));
    await r.fulfill({ response: res });
  });
  await page.fill("#ext-name", "Mijn lijst");
  await page.fill("#ext-url", "http://lijst.example/een.xml");
  await page.click("#ext-add");
  await page.waitForSelector(".toast.err");
  out.wrong = await page.textContent(".toast.err");
  await page.fill("#ext-url", "https://lijst.example/een.xml");
  await shot("lijst-toevoegen");
  await page.press("#ext-url", "Enter");
  await item("Mijn lijst").waitFor();
  await page.waitForTimeout(1000);
  out.stays = await item("Mijn lijst").count();
  await page.unroute("**/api/lists");
  out.added = await item("Mijn lijst").locator("[data-list-on]").isChecked();
  out.stillOpen = await page.isVisible("#settings");
  await item("Mijn lijst").locator("[data-list-on]").check();
  await list(["Goed"]);
  // Een ander adres; wat je typt blijft staan als de regels opnieuw worden getekend
  await item("Mijn lijst").locator("[data-list-edit]").click();
  await item("Mijn lijst").locator("[data-list-url]").fill("https://lijst.example/twee.xml");
  await page.evaluate(() => loadLists());
  out.typed = await item("Mijn lijst").locator("[data-list-url]").inputValue();
  await shot("adres-wijzigen");
  await item("Mijn lijst").locator("[data-list-url]").press("Enter");
  await list(["Goed", "Gewoon"]);
  await item("Mijn lijst").locator("[data-list-url]").waitFor({ state: "detached" });
  await item("Mijn lijst").locator("[data-list-del]").click();
  out.sure = await item("Mijn lijst").locator("[data-list-del]").textContent();
  await item("Mijn lijst").locator("[data-list-del]").click();
  await item("Mijn lijst").waitFor({ state: "detached" });
  await page.click("#ext-refresh");
  await page.waitForFunction(() => !ext.data.busy && !document.querySelector("#ext-refresh").disabled);

  // In het spotvenster: het merkje van de whitelist, en zelf vertrouwen
  await page.evaluate(() => document.querySelectorAll(".toast").forEach((x) => x.remove()));
  await page.evaluate(() => { document.querySelector("#settings").classList.add("hidden"); });
  const sheet = async (mid) => {
    await page.evaluate((m) => openDetail(m), mid);
    await page.waitForFunction(() => document.querySelector("#d-head [data-block-key]") && !document.querySelector("#d-desc").textContent.includes("Beschrijving laden"));
    return page.evaluate(() => { const x = document.querySelector("#d-head [data-block-key]").parentElement;
      return { marks: [...x.querySelectorAll(".sig")].map((y) => y.textContent.trim()), btn: x.querySelector("[data-trust-key]")?.textContent || "" }; });
  };
  out.good = await sheet("Goed@x");
  await shot("spot-whitelist");
  out.plain = await sheet("Gewoon@x");
  await page.click("#d-head [data-trust-key]");
  await page.waitForFunction(() => document.querySelector("#d-head [data-trust-key]")?.textContent === "Niet meer vertrouwen");
  out.mine = await sheet("Gewoon@x");
  await shot("spot-vertrouwd");
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.mark.parametrize("screen", ["pc", "telefoon"])
def test_external_lists_in_the_settings_and_trust_at_a_spot(tmp_path, screen):
    db = DB(tmp_path / "spots.db")
    db.save_settings({"nntp_host": "127.0.0.1", "nntp_user": "u", "nntp_pass": "p", "sab_apikey": KEY})
    db.add_spots([spot("Fout", "Boef", 1), spot("Goed", "Trouw", 2), spot("Gewoon", "Piet", 3)], spotnet.genre_of)
    svc = SpotService(db, tmp_path / "nzb-cache", sab_transport=httpx.MockTransport(JobsSab()))
    svc.spot_full = lambda m: spotnet.SpotFull(description="Tekst")
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), service=svc, start_scheduler=False)
    web = app.state.lists.fetch = Web()
    web.pages |= {"https://lijst.example/een.xml": xml("Piet"), "https://lijst.example/twee.xml": xml("Klaas")}
    app.state.lists.WAIT = 0  # zo ziet de pagina ook 'Bezig' en vraagt hij het vanzelf nog eens
    app.state.lists._run(app.state.lists._due)
    shots = os.environ.get("SPOTAPP_TEST_SHOTS", "")
    with _serve(app) as url:
        out = _run_js(tmp_path, "lists.js", LISTS_JS, url, shots, screen, os.environ.get("SPOTAPP_TEST_SCHEME", "light"))
    assert not out["errors"], out["errors"]
    assert "blacklist en de whitelist van Spotnet" in out["notice"] and "spotlist.store" in out["notice"], out["notice"]
    assert out["toastGone"] and out["wide1"] == out["wide2"] == out["wide3"] == 0, out
    assert out["texts"][0].startswith("1 spotter · 1 daarvan in jouw database · 1 spot verborgen · bijgewerkt"), out["texts"]
    assert out["texts"][1].startswith("1 spotter · 1 daarvan in jouw database · bijgewerkt"), out["texts"]
    assert "Door een externe blacklist: 1." in out["hiddenInfo"], out["hiddenInfo"]
    assert out["people"].startswith("Boef") and "1 spot verborgen" in out["people"], out["people"]
    assert "Boef" in out["trusted"] and "https://" in out["wrong"], out
    assert out["stays"] == 1 and out["added"] is False and out["stillOpen"] and out["typed"].endswith("/twee.xml"), out
    assert out["sure"] == "Zeker weten? Klik nogmaals", out["sure"]
    assert "★ vertrouwde spotter" in out["good"]["marks"] and out["good"]["btn"] == "★ Vertrouwen", out["good"]
    assert out["plain"] == {"marks": out["plain"]["marks"][:1], "btn": "★ Vertrouwen"}, out["plain"]
    assert "★ door jou vertrouwd" in out["mine"]["marks"] and out["mine"]["btn"] == "Niet meer vertrouwen", out["mine"]
    assert "/api/settings" not in " ".join(out["posts"]), out["posts"]  # Enter in een vak slaat de instellingen niet op
