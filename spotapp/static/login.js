"use strict";
// Inlogpagina (vanaf 9.3b2, zie auth.py). Klein en los van app.js: deze pagina is er voordat je bent ingelogd.
const $ = (s) => document.querySelector(s);
let dict = {};
function t(s, p) {
  let r = dict[s] ?? s;
  if (p) r = r.replace(/\{(\w+)\}/g, (m, k) => (k in p ? p[k] : m));
  return r;
}
// Vaste teksten in login.html vertalen (zoals translatePage in app.js)
function translatePage(root) {
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const key = n.nodeValue.trim();
    if (key && dict[key] !== undefined) n.nodeValue = n.nodeValue.replace(key, () => dict[key]);
  }
}
let csrf = $('meta[name="csrf-token"]')?.content || "";
let timer = null;

function showError(text) {
  const el = $("#login-err");
  el.textContent = text;
  el.classList.toggle("hidden", !text);
}
// Te vaak een verkeerd wachtwoord: aftellen, en zolang niet opnieuw proberen
function wait(seconds) {
  clearInterval(timer);
  let left = Math.max(1, Math.ceil(seconds));
  const btn = $("#login-btn");
  const tick = () => {
    if (left <= 0) {
      clearInterval(timer);
      btn.disabled = false;
      showError("");
      return;
    }
    btn.disabled = true;
    showError(t("Te veel mislukte pogingen. Probeer het over {n} seconden opnieuw.", { n: left }));
    left -= 1;
  };
  tick();
  timer = setInterval(tick, 1000);
}

async function login(retried = false) {
  const pw = $("#login-pw").value;
  if (!pw) return $("#login-pw").focus();
  const btn = $("#login-btn");
  btn.disabled = true;
  let r, data = {};
  try {
    r = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ password: pw }),
    });
    try { data = await r.json(); } catch { /* leeg */ }
  } catch {
    btn.disabled = false;
    return showError(t("Spotvervanger is niet bereikbaar. Draait hij nog?"));
  }
  if (r.ok) return location.replace("/");
  btn.disabled = false;
  if (r.status === 403 && data.auth === "csrf" && !retried) {  // pagina verouderd (bijv. na een herstart)
    await loadAuth();
    return login(true);
  }
  if (r.status === 429) return wait(data.wait || 60);
  showError(data.detail || t("Fout {status}", { status: r.status }));
  $("#login-pw").select();
}

// Docker: het eerste wachtwoord via de instellink uit het log van de container (/login#setup=<code>)
function showSetup(code) {
  $("#setup-form").classList.remove("hidden");
  const err = (text) => { $("#setup-err").textContent = text; $("#setup-err").classList.toggle("hidden", !text); };
  $("#setup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pw = $("#setup-pw").value, pw2 = $("#setup-pw2").value;
    if (!pw) return $("#setup-pw").focus();
    if (pw !== pw2) return err(t("De twee wachtwoorden zijn niet gelijk"));
    const btn = $("#setup-btn");
    btn.disabled = true;
    let r, data = {};
    try {
      r = await fetch("/api/auth/setup", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ token: code, password: pw }),
      });
      try { data = await r.json(); } catch { /* leeg */ }
    } catch {
      btn.disabled = false;
      return err(t("Spotvervanger is niet bereikbaar. Draait hij nog?"));
    }
    if (r.ok) return location.replace("/");  // zonder de code in de adresbalk
    btn.disabled = false;
    err(data.detail || t("Fout {status}", { status: r.status }));
  });
  $("#setup-pw").focus();
}

async function loadAuth() {
  const a = await (await fetch("/api/auth")).json();
  csrf = a.csrf || csrf;
  return a;
}

(async function init() {
  try {
    const l = await (await fetch("/api/lang")).json();
    dict = l.dict || {};
    document.documentElement.lang = l.lang || "nl";
    if (Object.keys(dict).length) translatePage(document.body);
  } catch { /* dan Nederlands */ }
  document.body.classList.remove("i18n-wait");
  let a = null;
  try { a = await loadAuth(); } catch { /* dan gewoon het formulier */ }
  if (a && (!a.required || a.logged_in)) return location.replace("/");
  const code = new URLSearchParams(location.hash.slice(1)).get("setup");
  // Instellink geplakt terwijl deze pagina al open stond: alleen het deel na # verandert, dan laadt de browser de
  // pagina niet opnieuw. Zelf herladen, zodat de code wordt gelezen.
  window.addEventListener("hashchange", () => {
    if (new URLSearchParams(location.hash.slice(1)).get("setup")) location.reload();
  });
  if (a && !a.password) {  // nog geen wachtwoord: inloggen kan niet, uitleg wat wel
    $("#login-form").classList.add("hidden");
    $("#login-forgot").classList.add("hidden");
    if (a.docker && code) return showSetup(code);
    $(a.docker ? "#login-setup-docker" : "#login-setup").classList.remove("hidden");
    return;
  }
  if (code) history.replaceState(null, "", location.pathname);  // instellink al gebruikt: gewoon inloggen
  if (a && a.docker) {
    $("#login-forgot").classList.add("hidden");
    $("#login-forgot-docker").classList.remove("hidden");
  }
  if (a && a.wait) wait(a.wait);
  $("#login-form").addEventListener("submit", (e) => { e.preventDefault(); login(); });
  $("#login-pw").focus();
})();
