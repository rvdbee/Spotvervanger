"""Sinds 9.6.1b3: de app echt in een browser openen en door de schermen klikken.

De andere tests lezen app.js als tekst. Dat ving niet dat Series, Verstuurd en Mijn spots in 9.6.1b1 en 9.6.1b2 niets
meer deden: een tweede functie met dezelfde naam verving de navigatie, en dat is pas in een browser te zien.

Nodig: node met Playwright (playwright of playwright-core). Zonder slaat deze test zichzelf over. In de workflow staat
playwright-core met de Chrome van GitHub (SPOTAPP_TEST_CHROME); hier lokaal is het de Chromium van Playwright.

Sinds 10.0b3 ook met WebKit, de motor van Safari: SPOTAPP_TEST_ENGINE=webkit (de job 'webkit' in de workflow, op een
Mac). Daar mag de test zichzelf niet overslaan: met SPOTAPP_TEST_BROWSER=required is een ontbrekende browser een fout.
Een echte iPhone is het niet: of het daar goed gaat, is alleen daar te zien."""
import json
import os
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

from spotapp.app import create_app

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
    for (const v of ["series", "history", "own", "list"]) {
      if (await page.isVisible("#btn-menu")) {
        await page.click("#btn-menu");
        await page.waitForTimeout(400);                       // het menu schuift in beeld
      }
      await page.click(`#cats a[data-view="${v}"]`);
      await page.waitForTimeout(300);
      steps.push({ view: v, shown: await page.evaluate(() => ["list", "series", "history", "own"]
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


@pytest.fixture
def demo_url(tmp_path):
    """De demo-app (voorbeeldspots, niets naar Usenet of SABnzbd) op een vrije poort van deze pc."""
    app = create_app(db_path=str(tmp_path / "spots.db"), data_dir=str(tmp_path), start_scheduler=False, demo=True)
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
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join(15)
    sock.close()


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
    if (mode === "found") return route.fulfill({ json: stored(Math.floor(Date.now() / 1000), [{ poster: "Piet", stamp: 1700000000, rating: 0, body: "Kwam toch binnen" }]) });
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


# Sinds 10.0b3: de opmaak van omschrijvingen en reacties (descHtml en bbcode in app.js) met tienduizenden willekeurige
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
        for (const [kind, html] of [["omschrijving", descHtml(text)], ["reactie", bbcode(smileys(esc(text)))]]) {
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
