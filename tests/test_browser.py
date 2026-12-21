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
