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
