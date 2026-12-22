"""Sinds 9.6.1b3: de app echt in een browser openen en door de schermen klikken.

De andere tests lezen app.js als tekst. Dat ving niet dat Series, Verstuurd en Mijn spots in 9.6.1b1 en 9.6.1b2 niets
meer deden: een tweede functie met dezelfde naam verving de navigatie, en dat is pas in een browser te zien.

Nodig: node met Playwright (playwright of playwright-core). Zonder slaat deze test zichzelf over. In de workflow staat
playwright-core met de Chrome van GitHub (SPOTAPP_TEST_CHROME); hier lokaal is het de Chromium van Playwright."""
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
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const exe = process.env.SPOTAPP_TEST_CHROME;
const screens = [
  { name: "pc", width: 1280, height: 800, ios: false },
  { name: "telefoon", width: 402, height: 874, ios: false },
  { name: "iPhone", width: 402, height: 874, ios: true },
];
(async () => {
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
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
    out.push({ screen: s.name, ios, steps, errors });
    await ctx.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def _node_with_playwright() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is er niet")
    probe = "try { require.resolve('playwright') } catch { require.resolve('playwright-core') }"
    if subprocess.run([node, "-e", probe], capture_output=True, timeout=60).returncode:
        pytest.skip("Playwright is er niet (playwright of playwright-core voor node)")
    return node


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
    node = _node_with_playwright()
    script = tmp_path / "menu.js"
    script.write_text(BROWSER_JS, encoding="utf-8")
    res = subprocess.run([node, str(script), demo_url], capture_output=True, text=True, timeout=180,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert [s["screen"] for s in out] == ["pc", "telefoon", "iPhone"]
    for s in out:
        assert s["ios"] == (s["screen"] == "iPhone"), s
        assert not s["errors"], s
        for step in s["steps"]:
            assert step["shown"] == [step["view"]], (s["screen"], step)


# Sinds 9.6.2: de balk met de voortgang van het ophalen blijft op een pc onder de bovenbalk staan, ook als je scrolt
# (hij schoof met de pagina mee en zat dan achter de bovenbalk), en een spot die alsnog binnenkwam (zie test_stand.py)
# staat dikgedrukt. De status wordt hier onderweg aangepast: alsof het ophalen loopt, met één laatkomer.
BAR_JS = r"""
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const exe = process.env.SPOTAPP_TEST_CHROME;
const screens = [
  { name: "pc", width: 1280, height: 800 },
  { name: "telefoon", width: 402, height: 874 },
];
(async () => {
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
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
    node = _node_with_playwright()
    script = tmp_path / "balk.js"
    script.write_text(BAR_JS, encoding="utf-8")
    res = subprocess.run([node, str(script), demo_url], capture_output=True, text=True, timeout=180,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    pc, phone = json.loads(res.stdout.strip().splitlines()[-1])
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
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const exe = process.env.SPOTAPP_TEST_CHROME;
const TEXT = 'Mooi [b]vet[/b] en [url=https://example.org/a?b=1&c=2]een link[/url][br]regel twee '
  + '[url]javascript:alert(1)[/url] [url="http://example.org/q"]aanhaling[/url] [COLOR=red]rood[/COLOR] '
  + '<img src=x onerror="window.hacked=1"> [url=https://example.org/"onmouseover="window.hacked=2]x[/url]';
(async () => {
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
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
    node = _node_with_playwright()
    script = tmp_path / "spot.js"
    script.write_text(DETAIL_JS, encoding="utf-8")
    res = subprocess.run([node, str(script), demo_url], capture_output=True, text=True, timeout=180,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    out = json.loads(res.stdout.strip().splitlines()[-1])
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
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const exe = process.env.SPOTAPP_TEST_CHROME;
const FULL = 891, SEEN = 812;
(async () => {
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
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
    node = _node_with_playwright()
    script = tmp_path / "toetsenbord.js"
    script.write_text(KEYBOARD_JS, encoding="utf-8")
    res = subprocess.run([node, str(script), demo_url], capture_output=True, text=True, timeout=180,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    out = json.loads(res.stdout.strip().splitlines()[-1])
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
const url = process.argv[2];
let pw;
try { pw = require("playwright"); } catch { pw = require("playwright-core"); }
const exe = process.env.SPOTAPP_TEST_CHROME;
const screens = [
  { name: "breed", width: 1920, height: 1000 },
  { name: "laptop", width: 1536, height: 864 },
  { name: "smal", width: 1366, height: 768 },
];
(async () => {
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, args: ["--no-sandbox"] } : {});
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
    node = _node_with_playwright()
    script = tmp_path / "breed.js"
    script.write_text(WIDE_JS, encoding="utf-8")
    res = subprocess.run([node, str(script), demo_url], capture_output=True, text=True, timeout=180,
                         env={**os.environ, "NO_COLOR": "1"})
    assert res.returncode == 0, res.stderr[-2000:]
    wide, laptop, narrow = json.loads(res.stdout.strip().splitlines()[-1])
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
