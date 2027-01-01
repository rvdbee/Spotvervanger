"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// Alleen gewone weblinks of onze eigen afbeeldingen (een spot kan van iedereen komen)
const safeUrl = (u) => (/^(https?:\/\/|\/api\/image\/)/i.test(u || "") ? u : "");

// ---------- Taal ----------
// De teksten in dit bestand zijn Nederlands; t() zoekt de vertaling op in static/lang/<taal>.json
// (die stuurt de server mee via /api/lang). Ontbreekt een vertaling, dan blijft het Nederlands.
const L = { lang: "nl", locale: "nl-NL", choice: "", languages: [], dict: {} };
function t(s, p) {
  let r = L.dict[s] ?? s;
  if (p) r = r.replace(/\{(\w+)\}/g, (m, k) => (k in p ? p[k] : m));
  return r;
}
const tGenre = (g) => (g ? g.split(", ").map((x) => t(x)).join(", ") : "");
// Vaste teksten in index.html: alleen exacte, bekende zinnen. Dit gebeurt één keer bij het starten,
// voordat er spots op de pagina staan, dus de inhoud van spots komt hier nooit langs.
function translatePage(root) {
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const key = n.nodeValue.trim();
    if (key && L.dict[key] !== undefined) n.nodeValue = n.nodeValue.replace(key, () => L.dict[key]);
  }
  for (const el of root.querySelectorAll("[placeholder], [title]")) {
    for (const a of ["placeholder", "title"]) {
      const v = el.getAttribute(a);
      if (v && L.dict[v] !== undefined) el.setAttribute(a, L.dict[v]);
    }
  }
}
async function loadLanguage() {
  try { Object.assign(L, await api("/api/lang")); } catch { /* dan Nederlands */ }
  document.documentElement.lang = L.lang;
  if (Object.keys(L.dict).length) translatePage(document.body);
  const sel = $("#settings-form").elements.language;
  for (const x of L.languages) sel.add(new Option(x.name, x.code));
  fillProviders();
}

const state = {
  view: "list", category: "", q: "", days: 0, minRes: 0, nlsub: false, hideDl: false, group: true, onlyNew: false,
  groups: [], selected: new Set(), open: new Set(), lastMid: null, show: null, shows: [], status: null,
  newAfter: Infinity,  // spots met een hoger artikelnummer zijn nieuw (dikgedrukt); komt van de server
  newAlso: new Set(),  // ...en deze nummers daaronder ook: spots die later binnenkwamen dan hun nummer (sinds 9.6.2)
  detail: null,        // de geopende spot: { mid, seq, cmts }
  desc: false,         // vinkje "Ook zoeken in omschrijvingen" (bewaard in de browser)
  filter: 0,           // open eigen filter (Mijn filters), 0 = geen
  filters: [],         // Mijn filters, met het aantal nieuwe spots (komt met de status)
  folders: [],         // ...en hun mappen (sinds 9.6)
  sort: "new",         // volgorde van de lijst (klik op een kolomkop); "new" = nieuwste eerst
  next: null,          // verder laden: {before} of {offset} voor de volgende bladzijde, of null
  loaded: 0,           // aantal spots in de lijst (alle bladzijden samen)
};
const DESC_KEY = "spotapp-q-desc";
try { state.desc = localStorage.getItem(DESC_KEY) === "1"; } catch { /* leeg */ }
// Het vinkje "Varianten samenvoegen" blijft ook bewaard in de browser (sinds 10.0b3): het stond na F5 of opnieuw
// openen altijd weer aan. Alleen als het is uitgezet staat er iets; zonder keuze blijft het aan, zoals altijd.
const GROUP_KEY = "spotapp-group";
try { state.group = localStorage.getItem(GROUP_KEY) !== "0"; } catch { /* leeg */ }
// Alleen als zoeken in omschrijvingen in Instellingen aanstaat
const descOn = () => !!(state.desc && state.status?.desc_search);
const isNew = (s) => (s.artnum || 0) > state.newAfter || state.newAlso.has(s.artnum);

// ---------- Downloadprogramma ----------
// Waar spots naartoe gaan, kies je bij Instellingen: SABnzbd (standaard), NZBGet of een map (sinds 9.5). De
// knoppen en meldingen volgen die keuze; de server zegt welke het is (status.download).
const dlClient = () => state.status?.download || "sabnzbd";
const dlFolder = () => dlClient() === "folder";
const dlFollow = () => dlClient() === "sabnzbd";  // downloads volgen in de app (sinds 10.1) kan alleen met SABnzbd
const dlApp = () => (dlClient() === "nzbget" ? "NZBGet" : "SABnzbd");
const dlShort = () => (dlFolder() ? t("Opslaan") : dlClient() === "nzbget" ? "NZBGet" : "SAB");
const dlTo = () => (dlFolder() ? t("Opslaan in map") : t("Naar {app}", { app: dlApp() }));
let dlShown = null;
// De vaste teksten buiten de lijst: de knop bij een selectie, de kop boven Verstuurd en de wachtrij bovenin
function applyDownload() {
  if (dlShown === dlClient()) return false;
  const first = dlShown === null;
  dlShown = dlClient();
  const folder = dlFolder(), app = dlApp();
  $("#bulk-send").textContent = folder ? t("Opslaan in map") : t("Verstuur naar {app}", { app });
  $("#hist-title").textContent = folder ? t("Opgeslagen in de map") : t("Verstuurd naar {app}", { app });
  $("#hist-hint-app").textContent = folder ? t("De NZB-bestanden in je map blijven staan.")
    : dlFollow() ? t("De lijst met laatste downloads van SABnzbd maak je leeg bij Downloads.")
      : t("De geschiedenis in {app} zelf wis je in {app}.", { app });
  if (state.view === "downloads" && !dlFollow()) {  // alleen SABnzbd kun je hier volgen: terug naar de lijst
    setView("list");
    toTop();
    // Sinds 10.1.1 ook de lijst zelf ophalen. Downloads openen zet het menu op 'Alles'; koos je daarna in een ander
    // tabblad of op een ander apparaat een ander programma, dan stonden hier nog de rijen van de map waar je vandaan kwam.
    loadList().catch(toastError);
  } else renderCats();                              // Downloads erbij in het menu, of juist weg
  for (const box of [$("#queue"), $("#queue-m")]) {
    box.classList.toggle("hidden", folder);
    box.classList.toggle("go", dlFollow());
    if (!first) { box.textContent = ""; box.title = ""; box.classList.toggle("down", false); }
  }
  return !first;  // de keuze is veranderd terwijl de pagina openstond: knoppen in de lijst opnieuw tekenen
}

// Elke wijziging (POST e.d.) gaat met het CSRF-token van deze pagina; een andere website kan dat niet lezen.
// De server zet het in de pagina (meta-tag). Na inloggen, uitloggen of een herstart kan het wijzigen: dan
// haalt api() het opnieuw op en probeert het nog één keer.
const auth = { csrf: $('meta[name="csrf-token"]')?.content || "" };
async function refreshCsrf() {
  const r = await fetch("/api/auth", { headers: { "X-Spotapp-Background": "1" } });
  const d = await r.json();
  auth.csrf = d.csrf || "";
  return d;
}
// opts.background: automatisch verversen; telt niet als gebruik (voor automatisch uitloggen)
async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const headers = {};
  if (opts.body) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = auth.csrf;
  if (opts.background) headers["X-Spotapp-Background"] = "1";
  let r;
  try {
    r = await fetch(path, { method, headers, signal: opts.signal, body: opts.body ? JSON.stringify(opts.body) : undefined });
  } catch (err) {
    // Sinds 9.6.4: er kwam geen antwoord (de app staat uit, de verbinding viel weg, of de telefoon brak de aanvraag
    // af toen je van app wisselde). De browser meldt dat met een eigen Engelse tekst ("Load failed" in Safari,
    // "Failed to fetch" in Chrome); die kwam zo op het scherm. Een aanvraag die we zelf afbraken gaat ongewijzigd door.
    if (!(err instanceof TypeError)) throw err;
    const off = new TypeError(t("Geen verbinding met Spotvervanger. Kijk of hij nog draait en probeer het opnieuw."));
    off.offline = true;
    throw off;
  }
  let data = null;
  try { data = await r.json(); } catch { /* leeg */ }
  if (r.status === 401 && data?.auth) {  // (niet meer) ingelogd: naar de inlogpagina
    location.assign("/login");
    throw new Error(data.detail);
  }
  if (r.status === 403 && data?.auth === "csrf" && !opts.retried) {
    await refreshCsrf();
    return api(path, { ...opts, retried: true });
  }
  if (!r.ok) {
    const err = new Error((data && data.detail) || t("Fout {status}", { status: r.status }));
    err.data = data;
    throw err;
  }
  return data;
}
// Rondvragen (de status, de wachtrij, en bij Instellingen de voortgang): geen nieuwe zolang het antwoord op de vorige
// er nog niet is (sinds 10.0). Is de app trager dan het ritme van de rondvraag (een oude of overbelaste computer),
// dan stapelden ze zich op: een browser stuurt er hooguit zes tegelijk naar één adres, en al het andere (ook Opslaan
// bij Instellingen) stond dan achteraan in de rij. Blijft een antwoord ROUND_WAIT lang helemaal weg, dan vragen we het
// toch opnieuw: een aanvraag die nooit eindigt mag de rondvraag niet voor altijd stilzetten. Met anyway vragen we het
// hoe dan ook (je komt terug naar het tabblad: wat er nog liep van voor je wegging, kan zijn blijven hangen); die
// nieuwe vraag is dan de lopende. Alleen voor wat vanzelf gaat: wat je zelf aanklikt, vraagt altijd meteen.
const ROUND_WAIT = 60000;
const rounds = new Map();  // soort rondvraag -> de lopende: { since }
function round(kind, ask, anyway = false) {
  const now = Date.now(), last = rounds.get(kind);
  if (last && !anyway && Math.abs(now - last.since) < ROUND_WAIT) return;  // (abs: de klok kan zijn teruggezet)
  const mine = { since: now };
  rounds.set(kind, mine);
  new Promise((resolve) => resolve(ask())).finally(() => { if (rounds.get(kind) === mine) rounds.delete(kind); });
}

function toast(html, kind = "", ms = 4500) {
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.innerHTML = html;
  $("#toasts").appendChild(t);
  if (ms) setTimeout(() => t.remove(), ms);
  return t;
}

function fmtSize(b) {
  if (!b) return "";
  const gb = b / 1024 ** 3;
  return gb >= 1 ? gb.toFixed(1) + " GB" : Math.round(b / 1024 ** 2) + " MB";
}
// Datum in de lijst: "vandaag 14:05", "gisteren 09:30", "3 dagen", "12 mrt" of "12 mrt 2025". Dit loopt over elke
// rij, dus de opmakers worden per taal één keer gemaakt en hergebruikt (toLocaleTimeString maakte er per rij een
// nieuwe, en dat was het duurste van het tekenen van de lijst), en de tijd wordt alleen opgemaakt als hij getoond wordt.
const ageFmt = {};
function ageFmts() {
  return ageFmt[L.locale] || (ageFmt[L.locale] = {
    time: new Intl.DateTimeFormat(L.locale, { hour: "2-digit", minute: "2-digit" }),
    date: new Intl.DateTimeFormat(L.locale, { day: "numeric", month: "short" }),
    full: new Intl.DateTimeFormat(L.locale, { day: "numeric", month: "short", year: "numeric" }) });
}
// Hele dagen tussen twee data, geteld van middernacht tot middernacht. Afronden: in de week waarin de zomertijd
// ingaat duurt één van die dagen 23 uur, en naar beneden afronden telde dan een dag te weinig (een spot van gisteren
// stond er als "vandaag").
const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
const daysBetween = (d, now) => Math.round((dayStart(now) - dayStart(d)) / 864e5);
function fmtAge(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000), now = new Date(), f = ageFmts();
  const days = daysBetween(d, now);
  if (days === 0) return t("vandaag {time}", { time: f.time.format(d) });
  if (days === 1) return t("gisteren {time}", { time: f.time.format(d) });
  if (days < 7) return t("{n} dagen", { n: days });
  return (d.getFullYear() === now.getFullYear() ? f.date : f.full).format(d);
}
function fmtFull(ts) {
  return ts ? new Date(ts * 1000).toLocaleString(L.locale, { dateStyle: "medium", timeStyle: "short" }) : "";
}
const fmtNum = (n) => (n || 0).toLocaleString(L.locale);
// "S01 compleet" bij een seizoenpakket; "Compleet" (alle seizoenen) staat er al
const epText = (s) => (s.ep === "Compleet" ? t("Compleet") : s.is_pack ? t("{ep} compleet", { ep: s.ep }) : s.ep);
function badges(s, { withEp = true } = {}) {
  const b = [];
  if (withEp && s.ep) b.push(`<span class="badge ${s.is_pack ? "pack" : "ep"}">${esc(epText(s))}</span>`);
  if (s.resolution === 2160) b.push('<span class="badge res4k">4K</span>');
  else if (s.resolution === 1080) b.push('<span class="badge res1080">1080p</span>');
  else if (s.resolution === 720) b.push('<span class="badge">720p</span>');
  else if (s.resolution === 480) b.push('<span class="badge">SD</span>');
  if (s.hdr) b.push(`<span class="badge hdr">${s.hdr === "dv" ? "DV" : esc(String(s.hdr).toUpperCase())}</span>`);
  if (s.nlsub) b.push('<span class="badge nl">NLsub</span>');
  if (s.dutch) b.push('<span class="badge nl">NL</span>');
  if (s.is_3d) b.push('<span class="badge d3">3D</span>');
  if (s.source) b.push(`<span class="badge">${esc({ "web-dl": "WEB-DL", webrip: "WEB", bluray: "BluRay", remux: "Remux", hdtv: "HDTV", dvd: "DVD" }[s.source] || s.source)}</span>`);
  if (s.downloaded) b.push(`<span class="badge done">${esc(t("✓ verstuurd"))}</span>`);
  if (s.desc) b.push(`<span class="badge desc" title="${esc(t("Gevonden in de omschrijving"))}">${esc(t("omschrijving"))}</span>`);
  return b.join("");
}

// ---------- Lijst ----------
function readFilters() {
  return new URLSearchParams({
    category: state.category, q: state.q, days: state.days, min_res: state.minRes,
    nlsub: state.nlsub, hide_dl: state.hideDl, group: state.group, only_new: state.onlyNew,
    ...(descOn() && state.q ? { desc_q: true } : {}),
    ...(state.filter ? { filter: state.filter } : {}),
    ...(state.sort !== "new" ? { sort: state.sort } : {}),
  });
}
const curFilter = () => state.filters.find((f) => f.id === state.filter) || null;

let loadSeq = 0, listAbort = null, moreBusy = false;
// Bij het starten worden taal, status en lijst tegelijk opgehaald. De lijst wordt pas getekend als taal en
// status er zijn: translatePage moet klaar zijn voordat er spots op de pagina staan. Zie init().
let booted = null;
// append: de volgende bladzijde erbij (verder laden onderaan de lijst), anders de lijst opnieuw
async function loadList(append = false) {
  if (append && (!state.next || moreBusy)) return;
  const seq = append ? loadSeq : ++loadSeq;
  const params = readFilters();
  if (append) {
    for (const [k, v] of Object.entries(state.next)) params.set(k, v);
    moreBusy = true;
    renderMore();
  } else {
    if (listAbort) listAbort.abort();
    listAbort = new AbortController();
    moreBusy = false;
    $("#list-count").textContent = t("zoeken…");
  }
  let data;
  try {
    data = await api("/api/spots?" + params, append ? {} : { signal: listAbort.signal });
  } catch (err) {
    if (append && seq === loadSeq) { moreBusy = false; renderMore(); }
    if (err.name === "AbortError") return;
    // Mislukt (bijvoorbeeld een zoekopdracht die de app heeft gestopt): er wordt niet meer gezocht
    if (!append && seq === loadSeq) $("#list-count").textContent = "";
    throw err;
  } finally {
    if (append && seq !== loadSeq) moreBusy = false;
  }
  if (seq !== loadSeq) return;
  if (booted) {
    await booted;
    if (seq !== loadSeq) return;
  }
  const changed = new Set();  // titels die er al stonden en nu versies bijkregen
  if (append) {
    moreBusy = false;
    // Dezelfde titel kan op twee bladzijden staan: de versies komen dan bij de titel die er al staat. Een spot die
    // er al staat (er kwamen intussen spots bij en de volgorde schoof op) niet nog een keer.
    const byKey = new Map(state.groups.map((g) => [g.key, g]));
    const have = new Set(state.groups.flatMap((g) => g.variants.map((v) => v.messageid)));
    for (const g of data.groups) {
      const fresh = g.variants.filter((v) => !have.has(v.messageid));
      if (!fresh.length) continue;
      fresh.forEach((v) => have.add(v.messageid));
      state.loaded += fresh.length;
      const old = byKey.get(g.key);
      if (old) {
        old.variants.push(...fresh);
        old.count += fresh.length;
        old.downloaded = old.downloaded || g.downloaded;
        changed.add(old);
      } else {
        g.variants = fresh;
        g.count = fresh.length;
        g.best = fresh[0];
        state.groups.push(g);
        byKey.set(g.key, g);
      }
    }
  } else {
    for (const g of data.groups) g.best = g.variants[0];
    state.groups = data.groups;
    state.loaded = data.total;
  }
  state.next = data.next || null;
  if (data.new_after != null) state.newAfter = data.new_after;
  const f = curFilter();
  const label = (f ? (f.icon ? f.icon + " " : "") + f.name
    : state.category ? t(state.status?.labels[state.category] || state.category) : t("Alles"))
    + (state.onlyNew ? " · " + t("alleen nieuw") : "");
  $("#list-title").textContent = state.q ? `${label}: "${state.q}"` : label;
  const titles = state.groups.length;
  $("#list-count").textContent = state.group && state.loaded !== titles
    ? t("{titles} titels ({n} spots)", { titles: fmtNum(titles), n: fmtNum(state.loaded) })
    : t(state.loaded === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(state.loaded) });
  if (state.next) $("#list-count").textContent += " · " + t("scroll naar beneden voor meer");
  if (data.desc) $("#list-count").textContent += " · " + descNote(data.desc);
  renderFilterBar();
  if (append) appendRows(changed);
  else renderRows();
  renderMore();
}

// Verder laden: zodra de onderkant van de lijst in beeld komt de volgende bladzijde (ook met de knop)
const moreSeen = new IntersectionObserver((entries) => {
  if (entries.some((e) => e.isIntersecting) && state.view === "list") loadList(true).catch(toastError);
}, { rootMargin: "0px 0px 400px 0px" });
function renderMore() {
  const box = $("#more"), btn = $("#btn-more");
  box.classList.toggle("hidden", !state.next);
  btn.disabled = moreBusy;
  btn.textContent = moreBusy ? t("Laden…") : t("Meer laden");
  moreSeen.unobserve(box);  // opnieuw kijken: staat hij na het tekenen nog steeds in beeld, dan meteen verder
  if (state.next && !moreBusy) moreSeen.observe(box);
}
$("#btn-more").onclick = () => loadList(true).catch(toastError);

// Sorteren: klik op een kolomkop. Eerste klik A-Z (grootte: grootste eerst), tweede klik andersom, derde klik
// weer nieuwste eerst. Leeftijd: nieuwste eerst <-> oudste eerst.
const SORT_CYCLE = { title: ["title", "title_desc"], genre: ["genre", "genre_desc"], poster: ["poster", "poster_desc"],
  size: ["size", "size_asc"], age: ["new", "old"] };
const SORT_UP = new Set(["title", "genre", "poster", "size_asc", "new"]);  // ▲ = kleinste/eerste waarde bovenaan
function renderSortHeads() {
  for (const th of $$("#list-head-row th[data-sort]")) {
    const on = SORT_CYCLE[th.dataset.sort].includes(state.sort);
    th.classList.toggle("sorted", on);
    th.dataset.dir = on ? (SORT_UP.has(state.sort) ? "up" : "down") : "";
    th.setAttribute("aria-sort", on ? (SORT_UP.has(state.sort) ? "ascending" : "descending") : "none");
  }
}
$("#list-head-row").addEventListener("click", (e) => {
  const th = e.target.closest("th[data-sort]");
  if (!th) return;
  const cyc = SORT_CYCLE[th.dataset.sort], i = cyc.indexOf(state.sort);
  state.sort = i === -1 ? cyc[0] : i === 0 ? cyc[1] : "new";
  renderSortHeads();
  toTop();
  loadList().catch(toastError);
});
// Een andere lijst begint bovenaan. Bij een andere sortering was dat al zo; sinds 10.0 ook na een andere categorie
// of een ander scherm (Series, Verstuurd, Mijn spots), een filter openen of sluiten en een zoekopdracht. Wie
// halverwege een lange lijst stond, kreeg de nieuwe lijst anders op dezelfde hoogte te zien. Niet bij Vernieuwen,
// verder laden of een lijst die zichzelf bijwerkt: daar blijf je staan waar je was.
function toTop() {
  window.scrollTo({ top: 0 });
}

// ---------- Kolommen in de lijst zelf instellen (sinds 10.1) ----------
// Twee keuzes bij Instellingen, allebei standaard uit: zelf kiezen welke kolommen je ziet, en de breedte van een kolom
// verslepen. Ze gelden per apparaat (localStorage, net als Varianten samenvoegen): op een tablet wil je iets anders zien
// dan op een breed scherm. De titel, het vinkje en de knop om te versturen staan er altijd. Op een telefoon (tot 600 px)
// heeft de lijst een eigen indeling zonder kolommen en doet dit niets. Staat een keuze uit, dan is de lijst precies zoals
// hij zonder deze functie was; wat je had ingesteld blijft bewaard voor als je hem weer aanzet.
const COLS_KEY = "spotapp-cols";
const COLS = { genre: { width: 120, min: 50 }, poster: { width: 120, min: 50 }, size: { width: 80, min: 56 },
  age: { width: 135, min: 56 } };       // width: de standaardbreedte, dezelfde als in style.css
const COL_NAMES = Object.keys(COLS), COL_MAX = 600;
const TITLE_MIN = 100;                  // zoveel blijft er minstens over voor de titel
const cols = { own: false, show: null, drag: false, w: {} };  // show: null = nog nooit zelf gekozen
try {  // wat er bewaard is: alleen overnemen wat klopt
  const saved = JSON.parse(localStorage.getItem(COLS_KEY)) || {};
  cols.own = saved.own === true;
  cols.drag = saved.drag === true;
  if (Array.isArray(saved.show)) cols.show = COL_NAMES.filter((c) => saved.show.includes(c));
  for (const c of COL_NAMES) {
    const w = saved.w?.[c];
    if (Number.isFinite(w)) cols.w[c] = Math.round(Math.min(COL_MAX, Math.max(COLS[c].min, w)));
  }
} catch { /* leeg */ }
function saveCols() {
  try { localStorage.setItem(COLS_KEY, JSON.stringify(cols)); } catch { /* dan alleen voor nu */ }
}
const listTable = $("#view-list table.spots");
const colHead = (c) => $(`#list-head-row th.c-${c}`);
const colsShown = () => COL_NAMES.filter((c) => colHead(c).offsetWidth > 0);
const colWant = (c) => cols.w[c] || COLS[c].width;

// De breedtes in de lijst: wat je hebt ingesteld, zolang er genoeg voor de titel overblijft. Is het scherm daar te smal
// voor (gedraaide tablet, kleiner venster), dan worden de kolommen naar verhouding smaller. Je eigen breedtes blijven
// bewaard en zijn terug zodra er weer plek is.
function layoutCols() {
  if (!cols.drag || !listTable.offsetWidth) return;     // uit, of de lijst is nu niet in beeld
  const shown = colsShown();
  const fixed = $("#list-head-row th.c-chk").offsetWidth + $("#list-head-row th.c-act").offsetWidth;
  const room = listTable.clientWidth - fixed - TITLE_MIN;
  const total = shown.reduce((n, c) => n + colWant(c), 0), least = shown.reduce((n, c) => n + COLS[c].min, 0);
  const part = total <= room ? 1 : Math.max(0, (room - least) / (total - least));
  for (const c of shown) setCol(c, Math.floor(COLS[c].min + (colWant(c) - COLS[c].min) * part));
}
function setCol(c, w) {
  listTable.style.setProperty(`--w-${c}`, w + "px");
  $(".col-grip", colHead(c))?.setAttribute("aria-valuenow", w);
}
const colsWatch = window.ResizeObserver ? new ResizeObserver(layoutCols) : null;

// Alles volgens de twee keuzes neerzetten: bij het openen van de pagina, na Opslaan en na terugzetten.
function applyCols() {
  listTable.classList.toggle("own-cols", cols.own);
  listTable.classList.toggle("drag-cols", cols.drag);
  for (const c of COL_NAMES) {
    listTable.classList.toggle("hide-" + c, cols.own && !!cols.show && !cols.show.includes(c));
    listTable.style.removeProperty(`--w-${c}`);
    const head = colHead(c), grip = $(".col-grip", head);
    if (grip) head.removeChild(grip);
    if (cols.drag) head.append(colGrip(c));
  }
  colsWatch?.disconnect();
  if (cols.drag) colsWatch?.observe(listTable);
  layoutCols();
}

// Het streepje links van een kolomkop, te verslepen met de muis, een vinger of een pen (en met de pijltjestoetsen). De
// kolom rechts ervan wordt breder of smaller; de titel geeft of krijgt de ruimte, en wat verder naar rechts staat, blijft
// staan. Tijdens het slepen schuift een lijn mee en verandert de lijst zelf pas als je loslaat: een lange lijst opnieuw
// indelen kost te veel tijd om het bij elke beweging te doen (gemeten: 40 ms bij 500 rijen, 400 ms bij 5.000). Een tik
// zonder slepen is een gewone klik op de kop en sorteert dus.
function colGrip(c) {
  const g = document.createElement("span");
  g.className = "col-grip";
  g.tabIndex = 0;
  g.title = t("Versleep om de kolom breder of smaller te maken");
  g.setAttribute("role", "separator");
  g.setAttribute("aria-orientation", "vertical");
  g.setAttribute("aria-label", t("Breedte van de kolom {name}", { name: colHead(c).firstChild.textContent.trim() }));
  g.setAttribute("aria-valuemin", COLS[c].min);
  g.setAttribute("aria-valuemax", COL_MAX);
  let from = null, moved = false;
  const line = document.createElement("div");
  line.className = "col-line";
  const now = () => {  // hoe breed de kolom is, en hooguit kan worden (dan is de titel op zijn smalst)
    const width = colHead(c).offsetWidth, title = $('#list-head-row th[data-sort="title"]').offsetWidth;
    return { width, max: Math.max(width, Math.min(COL_MAX, width + title - TITLE_MIN)) };
  };
  const settle = () => {  // waren de kolommen naar verhouding smaller gemaakt, dan gaat het verder met wat je ziet
    for (const x of colsShown()) if (colHead(x).offsetWidth !== colWant(x)) cols.w[x] = colHead(x).offsetWidth;
  };
  const resize = (w, max) => { cols.w[c] = Math.round(Math.min(max, Math.max(COLS[c].min, w))); };
  g.addEventListener("pointerdown", (e) => {
    if (e.button || from) return;
    moved = false;
    from = { id: e.pointerId, x: e.clientX, left: colHead(c).getBoundingClientRect().left, ...now() };
    try { g.setPointerCapture(e.pointerId); } catch { /* dan volgt het streepje zolang je erop blijft */ }
  });
  g.addEventListener("pointermove", (e) => {
    if (!from || e.pointerId !== from.id) return;
    const by = from.x - e.clientX;
    if (!moved) {
      if (Math.abs(by) < 4) return;                      // een tik beweegt altijd een beetje
      moved = true;
      settle();
      document.body.classList.add("col-drag");
      line.style.top = listTable.getBoundingClientRect().top + scrollY + "px";
      line.style.height = listTable.offsetHeight + "px";
      document.body.append(line);
    }
    resize(from.width + by, from.max);
    line.style.left = from.left + scrollX - (cols.w[c] - from.width) + "px";
  });
  const end = (e) => {
    if (!from || e.pointerId !== from.id) return;
    from = null;
    document.body.classList.remove("col-drag");
    if (!moved) return;
    document.body.removeChild(line);
    setCol(c, cols.w[c]);
    saveCols();
  };
  g.addEventListener("pointerup", end);
  g.addEventListener("pointercancel", end);
  // Na het slepen geeft de browser ook nog een klik: die mag niet sorteren
  g.addEventListener("click", (e) => { if (moved) e.stopPropagation(); moved = false; });
  g.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: 10, ArrowRight: -10 }[e.key];
    if (!step) return;
    e.preventDefault();
    const { width, max } = now();
    settle();
    resize(width + step, max);
    setCol(c, cols.w[c]);
    saveCols();
  });
  return g;
}

// De keuzes in het venster Instellingen. Ze gaan in bij Opslaan; alleen terugzetten werkt meteen.
function syncColBoxes() {
  $("#cols-pick").classList.toggle("hidden", !$("#cols-own").checked);
  $("#cols-drag-more").classList.toggle("hidden", !$("#cols-drag").checked);
}
function loadColBoxes() {
  // Nog nooit zelf gekozen: aangevinkt staat wat dit scherm nu laat zien (tot 900 px breed alleen de leeftijd)
  const show = cols.show || (matchMedia("(max-width: 900px)").matches ? ["age"] : COL_NAMES);
  $("#cols-own").checked = cols.own;
  $("#cols-drag").checked = cols.drag;
  for (const el of $$("#cols-pick [data-col]")) el.checked = show.includes(el.dataset.col);
  $("#cols-reset-res").textContent = "";
  syncColBoxes();
}
function readColBoxes() {
  cols.own = $("#cols-own").checked;
  cols.drag = $("#cols-drag").checked;
  if (cols.own) cols.show = $$("#cols-pick [data-col]").filter((el) => el.checked).map((el) => el.dataset.col);
  saveCols();
  applyCols();
}
$("#cols-own").addEventListener("change", syncColBoxes);
$("#cols-drag").addEventListener("change", syncColBoxes);
$("#cols-reset").addEventListener("click", () => {
  cols.w = {};
  saveCols();
  applyCols();
  $("#cols-reset-res").textContent = t("De kolommen hebben weer hun standaardbreedte.");
});

// Icoontje van de categorie voor de titel (sinds 10.1, standaard uit). Per apparaat, net als de kolommen. Alleen in een
// lijst met alles door elkaar: in een categorie zou voor elke titel hetzelfde staan.
const ICONS_KEY = "spotapp-cat-icons";
let catIcons = false;
try { catIcons = localStorage.getItem(ICONS_KEY) === "1"; } catch { /* privémodus: standaard uit */ }
const catIcon = (k) => `<span class="ci ci-${esc(k)}" role="img" aria-label="${esc(catLabel(k))}" title="${esc(catLabel(k))}"></span>`;
const showIcons = () => catIcons && !state.category && !curFilter()?.spec.category;
function loadIconBox() {
  $("#cat-icons").checked = catIcons;
  $("#cat-legend").innerHTML = Object.keys(state.status?.labels || {}).filter((k) => !hiddenCat(k))
    .map((k) => `<span>${catIcon(k)} ${esc(catLabel(k))}</span>`).join("");
}
function readIconBox() {
  catIcons = $("#cat-icons").checked;
  try { if (catIcons) localStorage.setItem(ICONS_KEY, "1"); else localStorage.removeItem(ICONS_KEY); } catch { /* leeg */ }
}

function rowHtml(s, g, isVariant = false) {
  const sel = state.selected.has(s.messageid);
  const newOthers = isVariant ? 0 : g.variants.slice(1).filter(isNew).length;
  const more = !isVariant && g.count > 1
    ? `<span class="more" data-toggle="${esc(g.key)}">${state.open.has(g.key) ? "▾" : "▸"} ${esc(t(g.count > 2 ? "{n} andere versies" : "{n} andere versie", { n: g.count - 1 }))}${newOthers ? `, <b>${esc(t("{n} nieuw", { n: newOthers }))}</b>` : ""}</span>` : "";
  const name = s.kind === "serie" || s.kind === "film" ? (s.name || s.title) + (s.year && s.kind === "film" ? ` (${s.year})` : "") : s.title;
  const showLink = s.kind === "serie" ? `<button class="icon-btn" title="${esc(t("Hele serie bekijken"))}" data-show="${esc(s.messageid)}">▤ ${esc(t("serie"))}</button>` : "";
  const fresh = isVariant ? isNew(s) : g.variants.some(isNew);
  const cmts = s.comments ? `<span class="cmt-n" data-cmts title="${esc(t(s.comments === 1 ? "{n} reactie" : "{n} reacties", { n: s.comments }))}">💬 ${s.comments}</span>` : "";
  return `<tr data-mid="${esc(s.messageid)}" class="${sel ? "sel" : ""} ${s.downloaded ? "done" : ""} ${isVariant ? "variant" : ""} ${fresh ? "new" : ""} ${openMid() === s.messageid ? "open" : ""}">
    <td class="c-chk"><input type="checkbox" ${sel ? "checked" : ""} data-chk></td>
    <td class="t-title" title="${esc(s.title)}">${isVariant ? "" : `${showIcons() ? catIcon(s.category) : ""}<span class="t-name">${esc(name)}</span> `}${badges(s)}${cmts}${more}
      <span class="t-raw">${isVariant ? esc(s.title) : (name !== s.title ? esc(s.title) : "")}</span></td>
    <td class="c-genre">${esc(tGenre(s.genre))}</td>
    <td class="c-poster" title="${esc(s.poster)}">${s.poster ? `<button class="block-btn" data-block="${esc(s.poster)}" title="${esc(t("Afzender blokkeren: al zijn spots verbergen"))}">🚫</button>` : ""}${esc(s.poster)}</td>
    <td class="c-size">${fmtSize(s.size)}</td>
    <td class="c-age">${fmtAge(s.stamp)}</td>
    <td class="c-act">${showLink}<button class="btn send ${s.downloaded ? "" : "primary"}" data-send="${esc(s.messageid)}" title="${esc(dlTo())}">⬇ ${esc(dlShort())}</button></td>
  </tr>`;
}

// Een lange lijst in stukjes tekenen: eerst de rijen tot even onder het beeld (ook als je al naar beneden
// gescrold was, zodat de lijst niet verspringt), daarna de rest per beeldje. Zo reageert de pagina meteen.
// Sinds 9.6b2 gaat dat per titel (een titel met zijn opengeklapte versies is één blok rijen), en verandert een
// vinkje, het openklappen van versies of een bladzijde erbij alleen de rijen die het aangaat. Eerder werd dan
// de hele lijst opnieuw getekend: bij 5.000 rijen meer dan een seconde per vinkje.
const ROW_MIN_PX = 24;   // een rij is minstens zo hoog: liever iets te veel rijen in het eerste stuk
const ROW_CHUNK = 300;
let drawn = 0;       // zoveel titels uit state.groups staan in de tabel; de rest volgt per beeldje
let drawTimer = 0;   // de aanvraag voor het volgende stuk (0 = er staat niets klaar)
function rowList() {
  const out = [];
  for (const g of state.groups) {
    out.push([g.best, g, false]);
    if (state.open.has(g.key)) for (const v of g.variants.slice(1)) out.push([v, g, true]);
  }
  return out;
}
function groupHtml(g) {
  let html = rowHtml(g.best, g, false);
  if (state.open.has(g.key)) for (const v of g.variants.slice(1)) html += rowHtml(v, g, true);
  return html;
}
// De rijen van de volgende titels, tot het er minstens `min` zijn
function nextRows(min) {
  let html = "";
  for (let n = 0; drawn < state.groups.length && n < min;) {
    const g = state.groups[drawn++];
    html += groupHtml(g);
    n += state.open.has(g.key) ? g.variants.length : 1;
  }
  return html;
}
function drawRest() {
  if (drawTimer || drawn >= state.groups.length) return;
  drawTimer = requestAnimationFrame(() => {
    drawTimer = 0;
    $("#rows").insertAdjacentHTML("beforeend", nextRows(ROW_CHUNK));
    drawRest();
  });
}
// De hele lijst opnieuw: na het laden van een lijst, en bij de zeldzame wijziging die elke rij raakt
function renderRows() {
  drawn = 0;
  $("#rows").innerHTML = nextRows(Math.max(100, Math.ceil((window.scrollY + 2 * window.innerHeight) / ROW_MIN_PX)));
  drawRest();
  const empty = $("#empty");
  if (!state.groups.length) {
    empty.classList.remove("hidden");
    empty.innerHTML = state.status && !state.status.total
      ? (state.status.configured.nntp
        ? t("Nog geen spots. Klik op <b>Vernieuwen</b> om ze op te halen.")
        : t('Nog geen spots. Vul eerst je Usenet-gegevens in bij <a href="#" data-open-settings>Instellingen</a> en klik daarna op <b>Vernieuwen</b>.'))
      : state.onlyNew ? esc(t("Geen nieuwe spots sinds je de vorige keer keek."))
      : state.filter ? esc(t("Niets gevonden met dit filter."))
        + (state.q ? ` <a href="#" data-search-all>${esc(t("Zoek in alles"))}</a>` : "")
      : (state.category && state.q
        ? esc(t("Niets gevonden in {cat}.", { cat: t(state.status?.labels[state.category] || state.category) }))
          + ` <a href="#" data-search-all>${esc(t("Zoek in alle categorieën"))}</a>`
        : esc(t("Niets gevonden met deze filters.")));
  } else empty.classList.add("hidden");
  updateBulk();
}
// Een bladzijde erbij (verder laden): de titels die er al stonden en versies bijkregen opnieuw, de nieuwe titels
// onderaan erbij. Het eerste stuk meteen: dan schuift "Meer laden" uit beeld en komt niet direct de volgende bladzijde.
function appendRows(changed) {
  for (const g of changed) redrawGroup(g);
  $("#rows").insertAdjacentHTML("beforeend", nextRows(ROW_CHUNK));
  drawRest();
  updateBulk();
}
// De rijen van één titel opnieuw: versies open of dicht, er kwamen versies bij, of de teller van de reacties
function redrawGroup(g) {
  const i = state.groups.indexOf(g);
  if (i < 0 || i >= drawn) return;  // staat nog niet in de tabel: wordt straks meteen goed getekend
  const head = $(`#rows tr[data-mid="${CSS.escape(g.best.messageid)}"]`);
  if (!head) return;
  while (head.nextElementSibling?.classList.contains("variant")) head.nextElementSibling.remove();
  head.insertAdjacentHTML("beforebegin", groupHtml(g));
  head.remove();
}
// Een vinkje aan of uit in een rij die er al staat
function markRow(tr, on) {
  tr.classList.toggle("sel", on);
  const box = $("[data-chk]", tr);
  if (box) box.checked = on;
}

// Alle rijen van de lijst, in volgorde (ook die nog getekend worden). De rijen in de tabel staan in dezelfde
// volgorde: rij i van de tabel is spot i van deze lijst.
function visibleMids() { return rowList().map(([s]) => s.messageid); }

function updateBulk() {
  const n = state.selected.size;
  $("#bulkbar").classList.toggle("hidden", n === 0);
  $("#bulk-count").textContent = t("{n} geselecteerd", { n });
  $("#chk-all").checked = n > 0 && visibleMids().every((m) => state.selected.has(m));
}

$("#rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr");
  if (!tr) return;
  const mid = tr.dataset.mid;
  if (e.target.matches("[data-block]")) return blockPoster(e.target.dataset.block);
  if (e.target.matches("[data-send]")) return sendSpots([mid]);
  if (e.target.matches("[data-show]")) return openShowFromSpot(mid);
  const tog = e.target.closest("[data-toggle]");
  if (tog) {
    const k = tog.dataset.toggle;
    state.open.has(k) ? state.open.delete(k) : state.open.add(k);
    const g = state.groups.find((x) => x.key === k);
    if (g) redrawGroup(g);
    return updateBulk();
  }
  if (e.target.matches("[data-cmts]")) return openDetail(mid, { toComments: true });
  if (e.target.matches("[data-chk]")) {
    const mids = visibleMids();
    const idx = mids.indexOf(mid), last = state.lastMid === null ? -1 : mids.indexOf(state.lastMid);
    if (e.shiftKey && idx >= 0 && last >= 0) {  // Shift: alles vanaf het vorige vinkje tot en met dit
      const [a, b] = [Math.min(idx, last), Math.max(idx, last)], trs = $("#rows").rows;
      for (let i = a; i <= b; i++) {
        state.selected.add(mids[i]);
        if (trs[i]) markRow(trs[i], true);
      }
    } else {
      e.target.checked ? state.selected.add(mid) : state.selected.delete(mid);
      markRow(tr, e.target.checked);
    }
    state.lastMid = mid;
    return updateBulk();
  }
  if (e.target.closest(".t-title")) return openDetail(mid);
});

function markAll(on) {
  for (const tr of $("#rows").rows) markRow(tr, on);
  updateBulk();
}
$("#chk-all").addEventListener("change", (e) => {
  for (const m of visibleMids()) e.target.checked ? state.selected.add(m) : state.selected.delete(m);
  markAll(e.target.checked);
});
$("#bulk-clear").onclick = () => { state.selected.clear(); markAll(false); };
$("#bulk-send").onclick = () => sendSpots([...state.selected]);

// ---------- Afbeelding bij het aanwijzen van een titel (sinds 10.0b5; instelling, standaard uit) ----------
// Blijft de muis in de lijst een halve seconde op een titel staan, dan verschijnt naast de muis een kaartje met de
// afbeelding van de spot en de hele titel. De afbeelding komt van /api/image, net als bij een geopende spot: de app
// haalt hem bij de Usenet-server van de gebruiker. Daarom: alleen met de instelling aan, alleen met een muis (niet
// bij aanraken), pas na even stilstaan, hooguit één aanvraag tegelijk, en een spot zonder afbeelding (of waarvan het
// ophalen mislukte) wordt de eerste minuten niet opnieuw gevraagd. Een afbeelding op een andere website komt hier
// nooit, ook niet met 'Alle afbeeldingen': die website zou dan al bij het aanwijzen zien wie er kijkt (/api/image
// geeft alleen afbeeldingen van Usenet).
const HOVER_MS = 500;      // zo lang blijft de muis op dezelfde titel voordat het kaartje komt
const HOVER_KEEP = 24;     // zoveel opgehaalde afbeeldingen blijven klaarstaan voor een volgende keer
const HOVER_PIC = 340;     // de afbeelding is hooguit zo hoog (style.css bij hoverpic)
const HOVER_TEXT = 76;     // ruimte voor de titel eronder en de rand van het kaartje
const HOVER_WAIT = 15000;  // zo lang mag één afbeelding op zich laten wachten; daarna is de volgende aan de beurt
const HOVER_AGAIN = 5 * 60 * 1000;  // na zo lang mag een spot zonder afbeelding nog eens gevraagd worden
const hv = { cell: null, title: null, x: 0, y: 0, px: -1, py: -1, timer: 0, watch: 0, shown: "",
  imgs: new Map(), none: new Map(), loading: null, want: "" };
const hoverOn = () => !!state.status?.hover_image;
function hoverCard() {
  let card = $("#hoverpic");
  if (!card) {
    card = document.createElement("div");
    card.id = "hoverpic";
    card.className = "hoverpic hidden";
    card.setAttribute("aria-hidden", "true");
    card.innerHTML = '<div class="hp-img"></div><div class="hp-title"></div>';
    document.body.appendChild(card);
  }
  return card;
}
// De titel waar de muis op staat. Niet op een onderdeel met een eigen uitleg of actie (het aantal reacties, de
// andere versies, een label met uitleg): dat gaat voor. En niet bij de spot die al openstaat.
function hoverCell(el) {
  const cell = el instanceof Element ? el.closest("#rows td.t-title") : null;
  const mid = cell?.parentNode.dataset.mid;
  if (!mid || mid === openMid()) return null;
  const inner = el.closest("[title], [data-toggle], [data-cmts], button, a");
  return inner && inner !== cell && cell.contains(inner) ? null : cell;
}
function hoverLeave() {
  clearTimeout(hv.timer);
  clearInterval(hv.watch);
  // De uitleg van de browser (de titel) stond er zolang af: anders komt die over het kaartje heen te staan
  if (hv.cell && hv.title !== null && !hv.cell.hasAttribute("title")) hv.cell.setAttribute("title", hv.title);
  Object.assign(hv, { cell: null, title: null, timer: 0, watch: 0, shown: "", want: "" });
  $("#hoverpic")?.classList.add("hidden");
}
function hoverPoint(e) {
  if (e.pointerType !== "mouse" || e.buttons || !hoverOn()) return void (hv.cell && hoverLeave());
  const cell = hoverCell(e.target);
  if (cell === hv.cell) {
    if (cell && hv.timer) { hv.x = e.clientX; hv.y = e.clientY; }  // het kaartje komt waar de muis dan staat
    return;
  }
  hoverLeave();
  if (!cell) return;
  Object.assign(hv, { cell, title: cell.getAttribute("title"), x: e.clientX, y: e.clientY });
  cell.removeAttribute("title");
  hv.timer = setTimeout(hoverShow, HOVER_MS);
}
function hoverShow() {
  hv.timer = 0;
  const cell = hv.cell;
  if (!cell || !cell.isConnected || !hoverOn()) return hoverLeave();
  const card = hoverCard();
  hv.shown = cell.parentNode.dataset.mid;
  $(".hp-title", card).textContent = hv.title || "";
  hoverPicture(hv.shown);
  card.classList.remove("hidden");
  hoverPlace(card);
  // De lijst kan onder de muis opnieuw getekend worden (vernieuwen, andere versies openklappen): dan is de rij weg
  hv.watch = setInterval(() => { if (!hv.cell?.isConnected) hoverLeave(); }, 400);
}
// Rechts onder de muis; is daar geen plek, dan links of erboven. De plek ligt vast voordat de afbeelding er is:
// het kaartje groeit van de muis af en verspringt dus niet als hij binnenkomt.
function hoverPlace(card) {
  const vw = document.documentElement.clientWidth, vh = window.innerHeight, gap = 18, edge = 8, w = card.offsetWidth;
  let left = hv.x + gap;
  if (left + w > vw - edge) left = hv.x - gap - w;
  const below = vh - hv.y - gap - edge, above = hv.y - gap - edge;
  const down = below >= HOVER_PIC + HOVER_TEXT || below >= above;
  card.style.left = Math.max(edge, Math.min(left, vw - edge - w)) + "px";
  card.style.top = down ? hv.y + gap + "px" : "auto";
  card.style.bottom = down ? "auto" : vh - hv.y + gap + "px";
  card.style.setProperty("--hp-max", Math.max(60, Math.min(HOVER_PIC, (down ? below : above) - HOVER_TEXT)) + "px");
}
function hoverPicture(mid) {
  const img = hv.imgs.get(mid);
  $(".hp-img", hoverCard()).replaceChildren(...(img ? [img] : []));
  if (img) {  // het laatst gebruikte blijft het langst klaarstaan
    hv.imgs.delete(mid);
    hv.imgs.set(mid, img);
  } else if (!(Date.now() - hv.none.get(mid) < HOVER_AGAIN)) {
    hv.want = mid;
    hoverLoad();
  }
}
function hoverLoad() {
  if (hv.loading || !hv.want) return;  // één aanvraag tegelijk: de volgende wacht tot deze klaar is
  const mid = hv.want, img = new Image();
  const done = (found) => {
    if (hv.loading !== img) return;
    clearTimeout(wait);
    img.onload = img.onerror = null;
    hv.loading = null;
    if (hv.want === mid) hv.want = "";  // intussen nog eens aangewezen: dit antwoord is ook daarvoor
    if (found === true) {
      hv.imgs.set(mid, img);
      if (hv.imgs.size > HOVER_KEEP) hv.imgs.delete(hv.imgs.keys().next().value);
      if (hv.shown === mid) $(".hp-img", hoverCard()).replaceChildren(img);
    } else if (found === false) hv.none.set(mid, Date.now());  // geen afbeelding, of niet op te halen
    else img.removeAttribute("src");               // duurde te lang: loslaten, een volgende keer opnieuw
    hoverLoad();
  };
  const wait = setTimeout(done, HOVER_WAIT);
  hv.want = "";
  hv.loading = img;
  img.alt = "";
  img.referrerPolicy = "no-referrer";
  img.onload = () => done(true);
  img.onerror = () => done(false);
  img.src = "/api/image/" + encodeURIComponent(mid);
}
// Alleen een echte beweging van de muis telt. Schuift de lijst onder een stilstaande muis door (scrollen, een
// spot die binnenkomt), dan sturen sommige browsers ook een beweging: de plek in het venster is dan dezelfde.
document.addEventListener("pointermove", (e) => {
  const moved = e.clientX !== hv.px || e.clientY !== hv.py;
  hv.px = e.clientX;
  hv.py = e.clientY;
  if (moved) hoverPoint(e);
}, { passive: true });
for (const ev of ["scroll", "wheel", "pointerdown", "keydown"]) {
  document.addEventListener(ev, () => { if (hv.cell) hoverLeave(); }, { capture: true, passive: true });
}
document.documentElement.addEventListener("pointerleave", () => { if (hv.cell) hoverLeave(); });
window.addEventListener("blur", () => { if (hv.cell) hoverLeave(); });

// ---------- Versturen ----------
async function sendSpots(mids) {
  if (!mids.length) return;
  const one = mids.length === 1, app = dlApp(), n = mids.length;
  const note = toast(esc(dlFolder() ? (one ? t("NZB opslaan…") : t("{n} NZB's opslaan…", { n }))
    : one ? t("Versturen naar {app}…", { app }) : t("{n} spots versturen naar {app}…", { n, app })), "", 0);
  try {
    const res = await api("/api/send", { method: "POST", body: { messageids: mids } });
    note.remove();
    afterSend(res);
    for (const r of res.results) if (r.ok) state.selected.delete(r.messageid);
  } catch (err) {
    note.remove();
    toastError(err);
  }
  refreshCurrent();
}

function afterSend(res) {
  if (res.message) toast(esc(res.message));
  if (res.sent) {
    const one = res.sent === 1, p = { n: res.sent, app: dlApp() };
    toast(esc(dlFolder() ? (one ? t("✓ {n} NZB opgeslagen in de map", p) : t("✓ {n} NZB's opgeslagen in de map", p))
      : one ? t("✓ {n} spot naar {app} gestuurd", p) : t("✓ {n} spots naar {app} gestuurd", p)), "ok");
  }
  const fails = res.results.filter((r) => !r.ok);
  if (fails.length) toast(`${esc(t("✗ {n} mislukt:", { n: fails.length }))}<br>${fails.slice(0, 5).map((f) => esc((f.title || f.messageid) + ": " + f.error)).join("<br>")}`, "err", 10000);
  if (res.suggestion) suggest(res.suggestion);
}

function toastError(err) {
  const needsSettings = err.message.includes(t("Instellingen")) || /API.?key/i.test(err.message);
  toast(esc(err.message) + (needsSettings ? ` <a href="#" data-open-settings>${esc(t("Instellingen openen"))}</a>` : ""), "err", 8000);
}

function suggest(s) {
  const parts = [];
  const what = s.season_kind === "pakket" ? t("seizoenpakket") : t("{n} afl.", { n: s.season_count });
  if (s.season_count) parts.push(`<button class="btn small primary" data-sug="season">${esc(t("Rest van {season} ({what})", { season: s.season_label, what }))}</button>`);
  if (s.other_seasons.length) parts.push(`<button class="btn small" data-sug="all">${esc(t("Alle seizoenen"))}</button>`);
  parts.push(`<button class="btn small ghost" data-sug="show">${esc(t("Bekijk serie"))}</button>`);
  parts.push(`<button class="btn small ghost" data-sug="no">${esc(t("Nee"))}</button>`);
  const extra = s.other_seasons.length ? " " + esc(t("Er zijn ook spots voor {list}.", { list: s.other_seasons.join(", ") })) : "";
  const box = toast(`<b>${esc(s.name)}</b>: ${esc(t("ook de rest van {season} downloaden?", { season: s.season_label }))}${extra}<div class="actions">${parts.join("")}</div>`, "suggest", 20000);
  box.addEventListener("click", async (e) => {
    const a = e.target.dataset.sug;
    if (!a) return;
    box.remove();
    if (a === "season") await sendSeason(s.namekey, s.season);
    if (a === "all") await sendSeason(s.namekey, null);
    if (a === "show") openShow(s.namekey);
  });
}

async function sendSeason(namekey, season) {
  const note = toast(esc(season == null ? t("Alle seizoenen versturen…") : t("Seizoen {n} versturen…", { n: season })), "", 0);
  try {
    const res = await api("/api/send/season", { method: "POST", body: { namekey, season } });
    note.remove();
    afterSend(res);
  } catch (err) { note.remove(); toastError(err); }
  refreshCurrent();
}

// ---------- Detail ----------
function findSpot(mid) {
  for (const g of state.groups) for (const v of g.variants) if (v.messageid === mid) return v;
  return null;
}

// Afbeelding groot bekijken, binnen de app. Een tik op de afbeelding opende hem in een nieuw tabblad. Als app op het
// beginscherm van de iPhone is er geen tabblad: de afbeelding kwam dan in de plaats van de app en je kon niet terug.
// Daarom een eigen venster over de spot heen: tik, kruisje of Escape sluit het. Met Ctrl, Cmd, Shift of de middelste
// muisknop gaat de afbeelding nog wel in een nieuw tabblad open. Bewust geen <form> of iets wat de pagina verlaat.
function closeImage() {
  const v = $("#imgview");
  if (!v || v.classList.contains("hidden")) return false;
  v.classList.add("hidden");
  $("img", v).removeAttribute("src");
  $("#drawer .d-img")?.focus({ preventScroll: true });
  return true;
}
function openImage(src) {
  let v = $("#imgview");
  if (!v) {
    v = document.createElement("div");
    v.id = "imgview";
    v.className = "imgview hidden";
    v.setAttribute("role", "dialog");
    v.setAttribute("aria-modal", "true");
    v.innerHTML = `<button type="button" class="close" title="${esc(t("Sluiten"))}">×</button><img alt="" referrerpolicy="no-referrer">`;
    v.addEventListener("click", closeImage);
    document.body.appendChild(v);
  }
  $("img", v).src = src;
  v.classList.remove("hidden");
  $(".close", v).focus({ preventScroll: true });
}

// Afbeelding in de details geladen of mislukt. Geen onload= in de HTML: de Content-Security-Policy staat
// alleen scripts uit app.js toe. load en error borrelen niet op, maar zijn op document wel te vangen.
document.addEventListener("load", (e) => {
  if (e.target instanceof HTMLImageElement && e.target.parentNode?.classList?.contains("d-img")) e.target.parentNode.classList.add("loaded");
}, true);
document.addEventListener("error", (e) => {
  if (e.target instanceof HTMLImageElement && e.target.closest(".d-img")) e.target.closest(".d-top")?.classList.add("noimg");
}, true);

const hostOf = (url) => { try { return new URL(url).hostname; } catch { return ""; } };

// Spotter-ID en handtekening (sinds 9.3b5). In de lijst zit dit nog niet: pas bij het openen van de spot.
// sig is de status van de kop (bewaard bij het ophalen), signed die van het bericht zelf (nagekeken bij het
// openen, sinds 9.6b3): 1 klopt, 2 klopt niet, 3 niet na te kijken. Het vinkje staat er alleen als beide kloppen.
function spotterRow(s) {
  if (s.sig === undefined) return "";
  let txt;
  if (s.spotter) {
    const mark = s.sig === 2 || s.signed === 2 ? `<span class="sig bad" title="${esc(t("De handtekening klopt niet: iemand kan zich als deze spotter voordoen"))}">⚠ ${esc(t("handtekening klopt niet"))}</span>`
      : s.sig === 1 && s.signed === 1 ? `<span class="sig ok" title="${esc(t("De handtekening klopt: dit bericht is ondertekend met de sleutel van deze spotter"))}">✓</span>`
      : s.sig === 1 && s.signed === 3 ? `<span class="muted" title="${esc(t("Niet na te kijken of dit bericht van deze spotter komt: de handtekening over het bericht ontbreekt"))}">${esc(t("handtekening niet na te kijken"))}</span>` : "";
    // Vertrouwd (sinds 10.1b3): door jou, of op een whitelist die aan staat. Alleen als de handtekening klopt: anders kan
    // iemand zich als deze spotter voordoen.
    const good = s.sig === 1 && s.signed !== 2;
    const star = (text, why) => ` <span class="sig ok" title="${esc(why)}">★ ${esc(text)}</span>`;
    const trust = !good ? "" : s.spotter_trusted ? star(t("door jou vertrouwd"), t("Deze spotter staat op je eigen whitelist"))
      : s.white?.length ? star(t("vertrouwde spotter"), t("Staat op: {lists}", { lists: s.white.join(", ") })) : "";
    const n = s.spotter_spots ? ` <span class="muted">· ${esc(t(s.spotter_spots === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(s.spotter_spots) }))}</span>` : "";
    const btn = s.spotter_blocked ? ` <span class="muted">${esc(t("geblokkeerd"))}</span>`
      : ` <button class="btn small ghost" data-block-key="${esc(s.fingerprint)}" data-name="${esc(s.poster || "")}" title="${esc(t("Al zijn spots verbergen, ook onder een andere naam"))}">🚫 ${esc(t("Blokkeren"))}</button>`;
    const own = !good || s.spotter_blocked ? "" : s.spotter_trusted
      ? ` <button class="btn small ghost" data-trust-key="${esc(s.fingerprint)}" data-name="${esc(s.poster || "")}">${esc(t("Niet meer vertrouwen"))}</button>`
      : ` <button class="btn small ghost" data-trust-key="${esc(s.fingerprint)}" data-on="1" data-name="${esc(s.poster || "")}" title="${esc(t("Op je eigen whitelist zetten: een externe blacklist verbergt zijn spots dan niet"))}">★ ${esc(t("Vertrouwen"))}</button>`;
    txt = `<code title="${esc(t("Vingerafdruk (SHA-256): {fp}", { fp: s.fingerprint }))}">${esc(s.spotter)}</code> ${mark}${trust}${n}${btn}${own}`;
  } else {
    txt = esc({ 0: t("Nog niet nagekeken"), 1: t("Geen eigen sleutel (oudere spot), handtekening klopt"),
      2: t("Handtekening klopt niet"), 3: t("Niet na te kijken") }[s.sig] || "");
  }
  return `<div>${esc(t("Spotter-ID"))}</div><div>${txt}</div>`;
}

// Alle kenmerken die de afzender bij het plaatsen aanvinkte (sinds 10.1): formaat, bron, taal, alle genres en wat er
// verder bij de soort spot hoort. De server stuurt ze mee als de spot opengaat (details, al vertaald); tot die er zijn,
// staat hier het genre uit de lijst, met hooguit twee namen.
function featureRows(s) {
  const row = (label, value) => `<div>${esc(label)}</div><div>${esc(value) || "-"}</div>`;
  return s.details?.length ? s.details.map(([label, names]) => row(label, names.join(", "))).join("") : row(t("Genre"), tGenre(s.genre));
}

// external: een plaatje op een andere website dat niet vanzelf geladen wordt (instelling 'Alleen afbeeldingen
// van Usenet'). Alleen een link: wie erop klikt, kiest er zelf voor die website te bezoeken.
function detailHead(s, image, external = "") {
  const img = image ? `<a class="d-img" href="${esc(image)}" target="_blank" rel="noopener noreferrer" title="${esc(t("Afbeelding groot openen"))}">
      <img src="${esc(image)}" alt="" referrerpolicy="no-referrer"></a>` : "";
  const note = !image && external ? `<p class="d-imgnote muted">${esc(t("Afbeelding staat op een andere website ({host}) en is niet geladen.", { host: hostOf(external) }))}
      <a href="${esc(external)}" target="_blank" rel="noopener noreferrer">${esc(t("Toch bekijken"))}</a></p>` : "";
  return `<h3>${esc(s.title)}</h3><div>${badges(s)}</div>
    <div class="d-top ${image ? "" : "noimg"}">${img}<div>
      <div class="kv"><div>${esc(t("Afzender"))}</div><div>${esc(s.poster)}${s.poster ? ` <button class="btn small ghost" data-block-d="${esc(s.poster)}" title="${esc(t("Al zijn spots verbergen"))}">🚫 ${esc(t("Blokkeren"))}</button>` : ""}</div>${spotterRow(s)}${featureRows(s)}
      <div>${esc(t("Grootte"))}</div><div>${fmtSize(s.size) || "-"}</div><div>${esc(t("Geplaatst"))}</div><div>${fmtFull(s.stamp)}</div>
      ${s.tag ? `<div>${esc(t("Tag"))}</div><div>${esc(s.tag)}</div>` : ""}</div>
      ${s.nzb === false ? `<p class="d-nonzb">${esc(t("Bij deze spot zit geen NZB: er valt niets te downloaden."))}</p>` : ""}
      <p class="d-actions"><button class="btn primary" data-send-d="${esc(s.messageid)}" ${s.nzb === false ? "disabled" : ""}>⬇ ${esc(dlTo())}</button>
      ${s.nzb === false ? `<button class="btn ghost" disabled>${esc(t("NZB downloaden"))}</button>`
    : `<a class="btn ghost" data-nzb href="/api/nzb/${encodeURIComponent(s.messageid)}">${esc(t("NZB downloaden"))}</a>`}
      ${s.kind === "serie" ? `<button class="btn ghost" data-show-d="${esc(s.messageid)}">${esc(t("Hele serie"))}</button>` : ""}</p>
      ${note}
    </div></div>`;
}

// Spotnet-smileys in reacties ([img=cool]) als emoji tonen; een onbekende blijft gewoon tekst.
const SMILEYS = { cool: "😎", wink: "😉", klappen: "👏", vlag: "🇳🇱", respekt: "🙏", exactly: "👌", buigen: "🙇",
  smile: "🙂", biggrin: "😁", lol: "😂", sad: "🙁", cry: "😢", tong: "😛", thumbsup: "👍" };
const smileys = (html) => html.replace(/\[img=(\w+)\]/g, (m, k) => (SMILEYS[k] ? `<span title="${m}">${SMILEYS[k]}</span>` : m));
// Opmaak in reacties zoals Spotnet Modern: [quote="naam"]...[/quote] (ook een citaat in een citaat), [br] voor
// een nieuwe regel en [b], [i], [u]. Werkt op al ontsnapte tekst (" is dan &quot;), dus er komt geen HTML van buiten mee.
const QUOTE = /\[quote(?:=&quot;([^\]]*?)&quot;)?\]\n?((?:(?!\[quote[=\]])[\s\S])*?)\n?\[\/quote\]\n?/g;
function bbcode(html) {
  html = html.replace(/\[br\]/gi, "\n");
  for (let depth = 0; depth < 10; depth++) {  // van binnen naar buiten
    const next = html.replace(QUOTE, (m, who, text) => `<blockquote class="cmt-q">${who ? `<b>${who}</b>: ` : ""}${text}</blockquote>`);
    if (next === html) break;
    html = next;
  }
  return html.replace(/\[([biu])\]([\s\S]*?)\[\/\1\]/gi, (m, tag, text) => `<${tag.toLowerCase()}>${text}</${tag.toLowerCase()}>`);
}

// Sinds 9.6.4: de omschrijving van een spot krijgt dezelfde opmaak als de reacties (hij stond er als kale tekst, met
// de codes erin). Daarbovenop wat vooral in omschrijvingen staat: [url=adres]tekst[/url] en [url]adres[/url] worden
// een link, maar alleen naar http of https; al het andere blijft gewone tekst. Codes voor kleur, grootte, lettertype
// en uitlijning vallen weg; de tekst ertussen blijft staan. Werkt net als bbcode() op al ontsnapte tekst.
// Sinds 10.0b3 komt een link er als laatste in: eerst staat er een merkteken op zijn plek (twee tekens die in de
// tekst zelf niet voorkomen: ze worden er vooraf uit gehaald), zodat de overige opmaak nooit binnen het adres werkt.
// Sinds 10.1 ook voor de tekst van een reactie, en een los adres in de tekst (http://... of https://..., zonder codes)
// wordt vanzelf een link. Zo'n los adres loopt tot een spatie, een haak of een aanhalingsteken; leestekens aan het
// eind horen bij de zin en niet bij het adres, net als een sluithaakje waar in het adres geen openingshaakje bij hoort.
const DESC_URL = /\[url(?:=(?:&quot;)?([^\]]*?)(?:&quot;)?)?\]([\s\S]*?)\[\/url\]/gi;
const DESC_DROP = /\[\/?(?:color|size|font|center|left|right|align)(?:=[^\]]*)?\]/gi;
const BARE_URL = /https?:\/\/(?:(?!&(?:quot|lt|gt|#39);)[^\s[\]\uE000\uE001])+/gi;
function bareEnd(url) {  // waar het adres ophoudt (&amp; op het eind is een echt teken, geen leesteken)
  let n = url.length, loose = url.split(")").length - url.split("(").length;  // zoveel sluithaakjes te veel
  while (/[.,:!?]/.test(url[n - 1]) || (url[n - 1] === ")" && loose-- > 0)
         || (url[n - 1] === ";" && !/&\w+;$/.test(url.slice(Math.max(0, n - 8), n)))) n--;
  return n;
}
function descHtml(text) {
  const links = [];
  const keep = (url, shown) => {
    links.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${shown}</a>`);
    return `\uE000${links.length - 1}\uE001`;
  };
  const html = esc(String(text ?? "").replace(/[\uE000\uE001]/g, "")).replace(DESC_DROP, "").replace(DESC_URL, (m, addr, label) => {
    const url = (addr || label).trim(), shown = label.trim();
    if (!/^https?:\/\/\S+$/i.test(url)) return shown || url;
    return keep(url, addr && shown ? bbcode(smileys(shown)) : url);
  }).replace(BARE_URL, (m, at, all) => {
    const url = m.slice(0, bareEnd(m));
    if (!/^https?:\/\/[^/]/i.test(url) || /\w/.test(all[at - 1] || "")) return m;
    return keep(url, url) + m.slice(url.length);
  });
  return bbcode(smileys(html)).replace(/\uE000(\d+)\uE001/g, (m, i) => links[i]);
}

// Reacties worden alleen op verzoek opgehaald (knop), daarna staan ze bewaard.
function commentsHtml(info, { busy = false, error = "" } = {}) {
  const list = info?.comments || [];
  const fetched = !!info?.fetched_at;
  const btn = `<button class="btn small" data-fetch-cmts ${busy ? "disabled" : ""}>${esc(busy ? t("Bezig met ophalen…") : fetched ? t("Opnieuw ophalen") : t("Reacties ophalen"))}</button>`;
  const when = fetched && !busy ? `<span class="muted small">${esc(t("opgehaald {when}", { when: fmtAge(info.fetched_at) }))}</span>` : "";
  let body = list.map((c, i) => `<div class="cmt">
      <div class="cmt-h"><b>${esc(c.poster || t("Onbekend"))}</b> <span class="muted">${fmtAge(c.stamp)}</span>
        ${c.rating ? `<span class="rate" title="${esc(t("Waardering {n} van 10", { n: c.rating }))}">★ ${c.rating}</span>` : ""}
        <span class="cmt-act"><button type="button" class="icon-btn" data-reply="${i}">↩ ${esc(t("Beantwoorden"))}</button><button type="button" class="icon-btn" data-quote="${i}">❝ ${esc(t("Citeren"))}</button></span></div>
      ${c.body ? `<div class="cmt-b">${descHtml(c.body)}</div>` : `<div class="cmt-b muted">${esc(t("(lege reactie)"))}</div>`}
    </div>`).join("");
  const muted = (text) => `<p class="muted">${esc(text)}</p>`;
  if (busy) body = muted(t("Reacties zoeken op de server…")) + body;
  else if (!list.length) body = !info ? muted(t("Laden…"))
    : fetched ? muted(t("Geen reacties gevonden."))
    : muted(info.pending ? t(info.pending === 1 ? "{n} reactie bekend, klik op Reacties ophalen om ze te lezen." : "{n} reacties bekend, klik op Reacties ophalen om ze te lezen.", { n: info.pending })
      : t("Nog niet opgehaald."));
  if (error) body += `<p class="err-text">${esc(error)}</p>`;
  return `<div class="cmts-head"><h4>${esc(t("Reacties"))}${list.length ? ` <span class="muted">(${list.length})</span>` : ""}</h4>${btn}${when}</div>${body}`;
}

function setCommentCount(mid, n) {
  const s = findSpot(mid);
  if (s && (s.comments || 0) !== n) {
    s.comments = n;
    const g = state.groups.find((x) => x.variants.includes(s));
    if (g) redrawGroup(g);
  }
}

// Sinds 9.6.4: valt de verbinding weg terwijl de app nog naar reacties zoekt (op een iPhone al als je even van app
// wisselt), dan zoekt de app zelf gewoon door en bewaart wat hij vindt. In plaats van een foutmelding kijken we
// daarom een poos of de reacties er al staan. Seconden tussen de keren kijken: samen een minuut.
const CMT_LOOK = [2, 3, 5, 10, 15, 25];
async function awaitComments(mid, seq, before) {
  for (const wait of CMT_LOOK) {
    await new Promise((r) => setTimeout(r, wait * 1000));
    if (seq !== detailSeq) return null;
    try {
      const info = await api("/api/comments/" + encodeURIComponent(mid));
      if (info.fetched_at > before) return info;
    } catch (err) {
      if (!err.offline) return null;  // de app antwoordt weer, maar met een fout: niet blijven vragen
    }
  }
  return null;
}

async function fetchComments() {
  const { mid, seq } = state.detail;
  const before = state.detail.cmts?.fetched_at || 0;
  $("#d-cmts").innerHTML = commentsHtml(state.detail.cmts, { busy: true });
  let info, error = "";
  try {
    info = await api("/api/comments/" + encodeURIComponent(mid), { method: "POST" });
  } catch (err) {
    if (err.offline) info = await awaitComments(mid, seq, before);
    if (!info) error = err.offline ? t("De verbinding met Spotvervanger viel weg tijdens het ophalen. Probeer het opnieuw.") : err.message;
  }
  if (seq !== detailSeq) return;
  if (info) { state.detail.cmts = info; setCommentCount(mid, info.comments.length + info.pending); }
  $("#d-cmts").innerHTML = commentsHtml(state.detail.cmts, { error });
}

// Zelf reageren. Wat je typt blijft per spot bewaard, ook als je de spot sluit en later weer opent.
const drafts = new Map();
const COMMENT_MAX = 900;  // tekens, zoals Spotnet Modern; de server controleert het ook
function postFormHtml(mid) {
  return `<textarea name="body" rows="3" maxlength="${COMMENT_MAX}" placeholder="${esc(t("Schrijf een reactie…"))}">${esc(drafts.get(mid) || "")}</textarea>
    <div class="cmt-post-row">
      <input name="name" maxlength="30" autocomplete="nickname" placeholder="${esc(t("Je naam"))}" title="${esc(t("Naam bij je reacties"))}" value="${esc(state.commentName || "")}">
      <button class="btn primary small" type="button" data-post-send title="Ctrl+Enter">${esc(t("Plaatsen"))}</button>
      <span class="muted small">${esc(t("Openbaar, en niet meer te verwijderen."))}</span>
      <span class="muted small cmt-left" data-post-left></span>
    </div>
    <p class="err-text hidden" data-post-err></p>`;
}

// Het reactievak is bewust geen <form>: Safari op de iPhone bekijkt elk formulier dat in de pagina komt (voor
// automatisch invullen) en staat daar bij een lange lijst bijna een seconde voor stil, bij elke spot die je opent.
// Losse velden kosten niets. De velden staan daarom in een gewoon blok en worden hier op naam opgezocht.
const postField = (box, name) => $(`[name="${name}"]`, box);

// Hoeveel tekens er nog bij kunnen, zoals de teller in Spotnet Modern.
function showLeft(form) {
  const el = $("[data-post-left]", form);
  if (!el) return;
  const n = COMMENT_MAX - postField(form, "body").value.length;
  el.textContent = n >= 0 ? t(n === 1 ? "Nog {n} teken" : "Nog {n} tekens", { n })
    : t(n === -1 ? "{n} teken te veel" : "{n} tekens te veel", { n: -n });
  el.classList.toggle("err-text", n < 0);
}

// Beantwoorden en citeren zoals Spotnet Modern: "@naam: " en [quote="naam"]tekst[/quote], met [br] voor een
// nieuwe regel binnen het citaat. Komt op de plek van de cursor, of achteraan als je nog niet in het vak hebt geklikt.
function replyTo(index, quote) {
  const c = state.detail.cmts?.comments?.[index];
  const form = $("#d-post");
  if (!c || !form) return;
  const ta = postField(form, "body");
  const name = (c.poster || "").replace(/["[\]]/g, "").trim();
  let text = quote ? `[quote${name ? `="${name}"` : ""}]${(c.body || "").replace(/\r?\n/g, "[br]")}[/quote]`
    : name ? `@${name}: ` : "";
  const start = ta.dataset.used ? ta.selectionStart : ta.value.length;
  const end = ta.dataset.used ? ta.selectionEnd : start;
  if (text && start > 0 && !/\s/.test(ta.value[start - 1])) text = " " + text;
  ta.setRangeText(text, start, end, "end");
  ta.focus();
  ta.dispatchEvent(new Event("input", { bubbles: true }));  // concept bewaren en teller bijwerken
  ta.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function loadCommentName() {
  if (state.commentName !== undefined) return;
  state.commentName = "";
  try { state.commentName = (await api("/api/settings")).comment_name || ""; } catch { /* dan leeg */ }
  const el = $("#d-post") && postField($("#d-post"), "name");
  if (el && !el.value) el.value = state.commentName;
}

async function postComment(form) {
  const { mid, seq } = state.detail;
  const btn = $("[data-post-send]", form), err = $("[data-post-err]", form);
  if (btn.disabled) return;  // wordt al geplaatst
  const name = postField(form, "name").value.trim();
  err.classList.add("hidden");
  if (!name) {
    postField(form, "name").focus();
    err.textContent = t("Vul je naam in, die staat bij je reactie");
    return err.classList.remove("hidden");
  }
  btn.disabled = true;
  btn.textContent = t("Plaatsen…");
  let info;
  try {
    info = await api("/api/post-comment", { method: "POST", body: { messageid: mid, body: postField(form, "body").value, name } });
  } catch (e) {
    err.textContent = e.message;
    err.classList.remove("hidden");
  }
  btn.disabled = false;
  btn.textContent = t("Plaatsen");
  if (!info) return;
  drafts.delete(mid);
  state.commentName = name;
  toast(esc(info.demo ? t("Demo: je reactie is niet echt geplaatst") : t("Je reactie is geplaatst")), "ok");
  setCommentCount(mid, info.comments.length + info.pending);
  if (seq !== detailSeq) return;  // intussen een andere spot geopend
  postField(form, "body").value = "";
  showLeft(form);
  state.detail.cmts = info;
  $("#d-cmts").innerHTML = commentsHtml(info);
}

// NZB downloaden (sinds 10.1b3): eerst laten ophalen, en pas de link volgen als dat gelukt is. Lukt het niet, dan staat
// er een melding. Eerder opende de browser het foutantwoord als een kale pagina, en was je zoekopdracht weg.
async function downloadNzb(a) {
  if (a.dataset.busy) return;
  a.dataset.busy = "1";
  a.textContent = t("Bezig…");
  try {
    await api(a.getAttribute("href") + "?check=1");
    location.assign(a.href);  // een bestand (Content-Disposition): de pagina blijft staan
  } catch (err) { toastError(err); }
  delete a.dataset.busy;
  a.textContent = t("NZB downloaden");
}

let detailSeq = 0;
async function openDetail(mid, { toComments = false } = {}) {
  closeImage();
  const seq = ++detailSeq;
  state.detail = { mid, seq, cmts: null };
  const s = findSpot(mid);
  $("#drawer").classList.remove("hidden");
  markOpenRow();
  $("#drawer-body").innerHTML = `<div id="d-head">${s ? detailHead(s, null) : ""}</div>
    <div id="d-desc"><p class="muted">${esc(t("Beschrijving laden…"))}</p></div>
    <section id="d-cmts" class="cmts">${commentsHtml(null)}</section>
    <div id="d-post" class="cmt-post">${postFormHtml(mid)}</div>`;
  $("#drawer").scrollTop = 0;
  markScrolled();
  showLeft($("#d-post"));
  loadCommentName();
  const comments = api("/api/comments/" + encodeURIComponent(mid)).catch((err) => err);
  try {
    const d = await api("/api/spot/" + encodeURIComponent(mid));
    if (seq !== detailSeq) return;
    $("#d-head").innerHTML = detailHead(d, safeUrl(d.image), safeUrl(d.image_external));
    $("#d-desc").innerHTML = (d.description ? `<div class="d-text">${descHtml(d.description)}</div>` : `<p class="muted">${esc(d.description_error || t("Geen beschrijving"))}</p>`)
      + (safeUrl(d.website) ? `<p><a href="${esc(d.website)}" target="_blank" rel="noopener noreferrer">${esc(d.website)}</a></p>` : "");
  } catch (err) {
    if (seq === detailSeq) $("#d-desc").innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
  const c = await comments;
  if (seq !== detailSeq) return;
  if (c instanceof Error) $("#d-cmts").innerHTML = commentsHtml({ comments: [], pending: 0 }, { error: c.message });
  else { state.detail.cmts = c; $("#d-cmts").innerHTML = commentsHtml(c); }
  if (toComments) $("#d-cmts").scrollIntoView({ behavior: "smooth", block: "start" });
}
// Het kruisje van het spotvenster blijft in beeld terwijl je scrolt (sinds 10.0b4, style.css bij drawer-close). Is er
// gescrold, dan krijgt het een eigen achtergrond: zo blijft het leesbaar boven de tekst die eronderdoor schuift.
function markScrolled() {
  $(".drawer-close").classList.toggle("scrolled", $("#drawer").scrollTop > 2);
}
$("#drawer").addEventListener("scroll", markScrolled, { passive: true });
// Telefoon (sinds 9.5): zolang het spotvenster open is, staat de lijst erachter stil. Breed scherm (sinds 10.0): de
// lijst schuift dan in, naast het venster (style.css, drawer-open). Het venster gaat op meer plekken open en dicht;
// daarom hier op één plek bijgehouden.
new MutationObserver(() => {
  document.body.classList.toggle("drawer-open", !$("#drawer").classList.contains("hidden"));
  markOpenRow();
}).observe($("#drawer"), { attributes: true, attributeFilter: ["class"] });
// De rij van de spot die open is, krijgt een kleur (sinds 10.0): met de lijst naast het venster zie je zo waar je bent.
function openMid() {
  return state.detail && !$("#drawer").classList.contains("hidden") ? state.detail.mid : null;
}
function markOpenRow() {
  const mid = openMid();
  for (const tr of document.querySelectorAll("#rows tr")) tr.classList.toggle("open", !!mid && tr.dataset.mid === mid);
}
$("#drawer").addEventListener("click", (e) => {
  const pic = e.target.closest("a.d-img");
  if (pic && e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    return openImage(pic.getAttribute("href"));
  }
  if (e.target.matches("[data-fetch-cmts]")) return fetchComments();
  if (e.target.matches("[data-post-send]")) return postComment($("#d-post"));
  const act = e.target.closest("[data-reply], [data-quote]");
  if (act) return replyTo(+(act.dataset.reply ?? act.dataset.quote), act.dataset.quote !== undefined);
  if (e.target.dataset.sendD) sendSpots([e.target.dataset.sendD]);
  if (e.target.matches("[data-nzb]") && !e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); downloadNzb(e.target); }
  if (e.target.dataset.showD) { $("#drawer").classList.add("hidden"); openShowFromSpot(e.target.dataset.showD); }
  if (e.target.dataset.blockD) { $("#drawer").classList.add("hidden"); blockPoster(e.target.dataset.blockD); }
  if (e.target.dataset.blockKey) { $("#drawer").classList.add("hidden"); blockKey(e.target.dataset.blockKey, e.target.dataset.name); }
  if (e.target.dataset.trustKey) trustKey(e.target.dataset.trustKey, !!e.target.dataset.on, e.target.dataset.name);
});
$("#drawer").addEventListener("input", (e) => {
  if (e.target.name === "body" && e.target.closest("#d-post")) {
    drafts.set(state.detail.mid, e.target.value);
    showLeft($("#d-post"));
  }
});
$("#drawer").addEventListener("focusin", (e) => {  // vanaf nu komt een citaat op de plek van de cursor
  if (e.target.name === "body" && e.target.closest("#d-post")) e.target.dataset.used = "1";
});
$("#drawer").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing || !e.target.closest("#d-post")) return;
  if (e.ctrlKey || e.metaKey || e.target.name === "name") {
    e.preventDefault();
    postComment($("#d-post"));
  }
});

// ---------- Afzenders blokkeren ----------
async function blockPoster(name) {
  let r;
  try { r = await api("/api/blocked", { method: "POST", body: { name } }); } catch (err) { return toastError(err); }
  const low = name.toLowerCase();  // geselecteerde spots van deze afzender zijn straks niet meer te zien
  for (const g of state.groups) for (const v of g.variants) if ((v.poster || "").toLowerCase() === low) state.selected.delete(v.messageid);
  const who = `<b>${esc(name)}</b>`;  // in de vertaling staat {name} op de plek van de naam
  const msg = !r.hidden ? t("{name} geblokkeerd.", { name: who })
    : t(r.hidden === 1 ? "{name} geblokkeerd, {n} spot verborgen." : "{name} geblokkeerd, {n} spots verborgen.", { name: who, n: fmtNum(r.hidden) });
  const note = toast(`🚫 ${msg}
    <div class="actions"><button class="btn small" data-undo>${esc(t("Ongedaan maken"))}</button></div>`, "ok", 10000);
  $("[data-undo]", note).onclick = async () => {
    note.remove();
    try {
      await api("/api/unblock", { method: "POST", body: { name } });
      toast(t("{name} is weer zichtbaar", { name: who }), "ok");
    } catch (err) { toastError(err); }
    afterBlockChange();
  };
  afterBlockChange();
}
// Spotter blokkeren op zijn sleutel (sinds 9.3b5): werkt ook als hij een andere afzendernaam gebruikt
async function blockKey(fingerprint, name) {
  let r;
  try { r = await api("/api/blocked/key", { method: "POST", body: { fingerprint, name } }); } catch (err) { return toastError(err); }
  const who = `<b>${esc(name || t("Spotter"))}</b>`;
  const msg = t(r.hidden === 1 ? "Spotter {name} geblokkeerd, {n} spot verborgen." : "Spotter {name} geblokkeerd, {n} spots verborgen.",
    { name: who, n: fmtNum(r.hidden) });
  const note = toast(`🚫 ${msg}
    <div class="actions"><button class="btn small" data-undo>${esc(t("Ongedaan maken"))}</button></div>`, "ok", 10000);
  $("[data-undo]", note).onclick = async () => {
    note.remove();
    try {
      await api("/api/unblock/key", { method: "POST", body: { fingerprint } });
      toast(t("{name} is weer zichtbaar", { name: who }), "ok");
    } catch (err) { toastError(err); }
    afterBlockChange();
  };
  afterBlockChange();
}
function afterBlockChange() {
  refreshCurrent();
  if (!$("#settings").classList.contains("hidden")) { loadBlocked(); loadLists(); }
}
// Je eigen whitelist (sinds 10.1b3): een spotter die je vertrouwt, wordt niet verborgen door een externe blacklist
async function trustKey(fingerprint, on, name) {
  try {
    await api(on ? "/api/trusted" : "/api/untrust", { method: "POST", body: { fingerprint, name } });
  } catch (err) { return toastError(err); }
  toast(t(on ? "{name} staat op je eigen whitelist." : "{name} staat niet meer op je eigen whitelist.", { name: `<b>${esc(name || t("Spotter"))}</b>` }), "ok");
  if (openMid()) openDetail(openMid());
  afterBlockChange();
}

async function loadBlocked() {
  const box = $("#blocked-list");
  try {
    const d = await api("/api/blocked");
    box.innerHTML = d.items.map((b) => `<div class="blocked-item"><span>🚫 <b>${esc(b.name)}</b><span class="muted">${esc(t(b.spots === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(b.spots) }))}</span></span>
        <button type="button" class="btn small ghost" data-unblock="${esc(b.name)}">${esc(t("Verwijderen"))}</button></div>`).join("")
      + (d.keys || []).map((k) => `<div class="blocked-item"><span>🚫 ${esc(t("Spotter-ID"))} <code title="${esc(k.fingerprint)}">${esc(k.spotter)}</code>${k.name ? ` <b>${esc(k.name)}</b>` : ""}<span class="muted">${esc(t(k.spots === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(k.spots) }))}</span></span>
        <button type="button" class="btn small ghost" data-unblock-key="${esc(k.fingerprint)}">${esc(t("Verwijderen"))}</button></div>`).join("")
      || `<p class="hint">${esc(t("Nog niemand geblokkeerd."))}</p>`;
    const h = d.hidden;
    $("#hidden-info").textContent = [
      !h.total ? ""
        : h.new ? t("Nu verborgen: {n} spots, waarvan {new} van nieuwe afzenders.", { n: fmtNum(h.total), new: fmtNum(h.new) })
        : t("Nu verborgen: {n} spots.", { n: fmtNum(h.total) }),
      h.withdrawn ? t("Ingetrokken door de spotter of een moderator, en daarom niet getoond: {n}.", { n: fmtNum(h.withdrawn) }) : "",
      h.lists ? t("Door een externe blacklist: {n}.", { n: fmtNum(h.lists) }) : "",
      h.bare ? t("Films, series en andere spots in Beeld met maar één kenmerk, die Spotnet ook niet toont: {n}.", { n: fmtNum(h.bare) }) : "",
    ].filter(Boolean).join(" ");
  } catch (err) { box.innerHTML = `<p class="err-text">${esc(err.message)}</p>`; }
}
$("#blocked-list").addEventListener("click", async (e) => {
  const name = e.target.dataset.unblock, fingerprint = e.target.dataset.unblockKey;
  if (name === undefined && fingerprint === undefined) return;
  e.target.disabled = true;
  try {
    if (fingerprint !== undefined) await api("/api/unblock/key", { method: "POST", body: { fingerprint } });
    else await api("/api/unblock", { method: "POST", body: { name } });
  } catch (err) { toastError(err); }
  afterBlockChange();
});
async function addBlocked() {
  const inp = $("#block-name"), name = inp.value.trim();
  if (!name) return;
  try { await api("/api/blocked", { method: "POST", body: { name } }); inp.value = ""; } catch (err) { toastError(err); }
  afterBlockChange();
}
$("#block-add").onclick = addBlocked;
$("#block-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addBlocked(); } });

// ---------- Externe black- en whitelists (sinds 10.1b3, zie extlists.py) ----------
// open: van welke lijst je ziet wie erop staat, met die spotters erbij; edit: van welke lijst je het adres wijzigt, en
// wat je tot nu toe typte (de regels worden opnieuw getekend zolang er iets loopt). asked en shown: een antwoord dat
// onderweg werd ingehaald door een nieuwer antwoord of door een wijziging, telt niet meer; anders verdween een lijst die
// je net toevoegde weer van het scherm.
const ext = { data: null, timer: null, open: 0, people: null, edit: 0, url: "", asked: 0, shown: 0 };
async function loadLists(data) {
  const nr = ++ext.asked;
  let was = false;
  try {
    data ||= await api("/api/lists", { background: true });
    if (nr < ext.shown) return;
    ext.shown = nr;
    was = ext.data?.busy;
    ext.data = data;
  } catch (err) {
    if (nr < ext.shown) return;
    $("#ext-lists").innerHTML = `<p class="err-text">${esc(err.message)}</p>`;
    return;
  }
  renderLists();
  clearTimeout(ext.timer);
  if (ext.data.busy) ext.timer = setTimeout(() => loadLists(), 1000);
  else if (was) { refreshCurrent(); loadBlocked(); if (ext.open) showPeople(ext.open); }  // de spots volgden net
}
function renderLists() {
  const { lists, trusted, busy } = ext.data;
  const hiddenText = (n) => t(n === 1 ? "{n} spot verborgen" : "{n} spots verborgen", { n: fmtNum(n) });
  $("#ext-lists").innerHTML = lists.map((x) => {
    const info = [
      x.updated ? t(x.keys === 1 ? "{n} spotter" : "{n} spotters", { n: fmtNum(x.keys) }) : t("nog niet opgehaald"),
      x.updated && x.known ? t("{n} daarvan in jouw database", { n: fmtNum(x.known) }) : "",
      x.enabled && x.kind === "black" && x.updated ? hiddenText(x.hidden) : "",
      x.updated ? t("bijgewerkt {when}", { when: fmtAge(x.updated) }) : "",
    ].filter(Boolean).join(" · ");
    const people = ext.open !== x.id ? "" : !ext.people ? `<p class="muted">${esc(t("Laden…"))}</p>`
      : `<div class="blocked-list">${ext.people.items.map((k) => `<div class="blocked-item"><span><b>${esc(k.name || "?")}</b> <code title="${esc(k.fingerprint)}">${esc(k.spotter)}</code><span class="muted">${esc(k.trusted ? t("door jou vertrouwd") : k.blocked ? t("ook door jou geblokkeerd") : hiddenText(k.hidden))}</span></span>
          ${k.trusted || k.blocked ? "" : `<button type="button" class="btn small ghost" data-trust-key="${esc(k.fingerprint)}" data-name="${esc(k.name)}">★ ${esc(t("Vertrouwen"))}</button>`}</div>`).join("")}</div>`
        + (ext.people.count > ext.people.items.length ? `<p class="muted">${esc(t("En nog {n}.", { n: fmtNum(ext.people.count - ext.people.items.length) }))}</p>` : "");
    return `<div class="ext-item" data-list="${x.id}">
      <label class="chk"><input type="checkbox" data-list-on ${x.enabled ? "checked" : ""}> ${esc(x.name)}</label>
      <p class="muted">${esc(info)}</p>
      ${x.error && x.enabled ? `<p class="err-text">${esc(t("Bijwerken lukte niet: {err}.", { err: x.error }) + (x.updated ? " " + t("De vorige versie blijft gelden.") : ""))}</p>` : ""}
      ${x.kind === "black" && x.known ? `<button type="button" class="btn small ghost" data-list-people>${esc(ext.open === x.id ? t("Sluiten") : t("Wie staat erop?"))}</button>` : ""}
      <button type="button" class="btn small ghost" data-list-edit>${esc(t("Adres wijzigen"))}</button>
      ${x.builtin ? "" : `<button type="button" class="btn small ghost" data-list-del>${esc(t("Verwijderen"))}</button>`}
      ${ext.edit === x.id ? `<div class="row-add"><input data-list-url value="${esc(ext.url)}" autocomplete="off" inputmode="url"><button type="button" class="btn small" data-list-save>${esc(t("Opslaan"))}</button></div>
        ${x.builtin ? `<p class="muted">${esc(t("Leeg laten = het gewone adres."))}</p>` : ""}` : ""}
      ${people}</div>`;
  }).join("");
  $("#ext-refresh").disabled = busy || !lists.some((x) => x.enabled);
  put($("#ext-res"), busy ? t("Bezig…") : "");
  $("#trusted-list").innerHTML = trusted.map((k) => `<div class="blocked-item"><span>★ <b>${esc(k.name || "?")}</b> <code title="${esc(k.fingerprint)}">${esc(k.spotter)}</code><span class="muted">${esc(t(k.spots === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(k.spots) }))}</span></span>
      <button type="button" class="btn small ghost" data-untrust-key="${esc(k.fingerprint)}">${esc(t("Verwijderen"))}</button></div>`).join("")
    || `<p class="hint">${esc(t("Nog niemand. Open een spot en klik bij Spotter-ID op Vertrouwen."))}</p>`;
}
async function showPeople(id) {
  ext.open = id;
  ext.people = null;
  renderLists();
  let people = null;
  try { people = await api(`/api/lists/${id}/spotters`); } catch (err) { toastError(err); }
  if (ext.open !== id) return;  // intussen dicht, of een andere lijst geopend
  ext.people = people;
  if (!people) ext.open = 0;
  renderLists();
}
async function listDo(path, body, method = "POST") {
  try { loadLists(await api("/api/lists" + path, { method, body })); } catch (err) { toastError(err); loadLists(); return false; }
  if (!ext.data.busy) { refreshCurrent(); loadBlocked(); }
  return true;
}
$("#ext-lists").addEventListener("change", (e) => {
  if (e.target.matches("[data-list-on]")) listDo("/" + e.target.closest("[data-list]").dataset.list, { enabled: e.target.checked });
});
$("#ext-lists").addEventListener("input", (e) => { if (e.target.matches("[data-list-url]")) ext.url = e.target.value; });
$("#ext-lists").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("[data-list-url]")) { e.preventDefault(); $("[data-list-save]", e.target.closest("[data-list]")).click(); }
});
$("#ext-lists").addEventListener("click", async (e) => {
  const b = e.target.closest("button"), id = +(e.target.closest("[data-list]")?.dataset.list || 0);
  if (!b || !id) return;
  if (b.matches("[data-list-people]")) {
    if (ext.open === id) { ext.open = 0; return renderLists(); }
    return showPeople(id);
  }
  if (b.matches("[data-trust-key]")) return trustKey(b.dataset.trustKey, true, b.dataset.name).then(() => showPeople(id));
  if (b.matches("[data-list-edit]")) {
    ext.edit = ext.edit === id ? 0 : id;
    ext.url = ext.data.lists.find((x) => x.id === id)?.url || "";
    return renderLists();
  }
  if (b.matches("[data-list-save]")) {
    b.disabled = true;  // de app haalt de lijst op het nieuwe adres eerst op
    if (await listDo("/" + id, { url: ext.url })) { ext.edit = 0; renderLists(); toast(esc(t("Het adres is gewijzigd")), "ok"); }
    return;
  }
  if (b.matches("[data-list-del]")) {
    if (b.dataset.sure) return listDo("/" + id, undefined, "DELETE");
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, t("Verwijderen")); }, 5000);
  }
});
$("#trusted-list").addEventListener("click", async (e) => {
  const fingerprint = e.target.dataset.untrustKey;
  if (!fingerprint) return;
  e.target.disabled = true;
  try { await api("/api/untrust", { method: "POST", body: { fingerprint } }); } catch (err) { toastError(err); }
  afterBlockChange();
});
$("#ext-refresh").onclick = () => listDo("/refresh");
async function addList() {
  const b = $("#ext-add");
  b.disabled = true;
  b.textContent = t("Lijst ophalen…");
  const ok = await listDo("", { kind: $("#ext-kind").value, name: $("#ext-name").value, url: $("#ext-url").value });
  b.disabled = false;
  b.textContent = t("Lijst toevoegen");
  if (!ok) return;
  $("#ext-name").value = $("#ext-url").value = "";
  $("#ext-more").open = false;
  toast(esc(t("De lijst is toegevoegd. Zet hem aan als je hem wilt gebruiken.")), "ok", 8000);
}
$("#ext-add").onclick = addList;
for (const id of ["#ext-name", "#ext-url"]) {
  $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addList(); } });
}
// Eenmalige melding dat de lijsten van Spotnet aan staan: na het bijwerken en bij de eerste start. Hij blijft staan tot
// je iets kiest.
let listsToast = null;
function listsNotice() {
  if (!state.status?.lists_notice) { listsToast?.remove(); listsToast = null; return; }
  if (listsToast) return;
  listsToast = toast(`<b>${esc(t("Spotvervanger gebruikt nu de blacklist en de whitelist van Spotnet"))}</b><br>
    ${esc(t("Spots van spotters op de blacklist zie je niet meer. Ze zijn alleen verborgen. De lijsten komen één keer per dag van spotlist.store; er gaat niets over jou mee."))}
    <div class="actions"><button class="btn small primary" data-lists-ok>${esc(t("Prima"))}</button>
      <button class="btn small" data-lists-off>${esc(t("Uitzetten"))}</button> <a href="#" data-open-settings>${esc(t("Instellingen"))}</a></div>`, "", 0);
  const answer = async (off) => {
    listsToast?.remove();
    listsToast = null;
    if (state.status) state.status.lists_notice = false;
    try { await api("/api/lists/notice", { method: "POST", body: { off } }); } catch (err) { return toastError(err); }
    if (off) { toast(esc(t("De lijsten staan uit. Aanzetten kan bij Instellingen.")), "ok"); refreshCurrent(); }
  };
  $("[data-lists-ok]", listsToast).onclick = () => answer(false);
  $("[data-lists-off]", listsToast).onclick = () => answer(true);
  $("[data-open-settings]", listsToast).addEventListener("click", () => answer(false));  // daar kun je alles uitzetten
}

// ---------- Series ----------
async function loadShows() {
  const p = new URLSearchParams({ days: state.days, q: $("#show-q").value.trim() });
  const data = await api("/api/series?" + p);
  state.shows = data.shows;
  state.newAfter = data.new_after;
  renderShows();
}
function renderShows() {
  const list = state.shows;
  $("#shows").innerHTML = list.map((s) => `<div class="show-item ${state.show?.namekey === s.namekey ? "on" : ""} ${s.new ? "new" : ""}" data-key="${esc(s.namekey)}">
      <div class="sn">${esc(s.name)}</div>
      <div class="ss">${s.seasons.map((x) => `${x.label} (${x.episodes})`).join(" · ")}${s.packs.length ? (s.seasons.length ? " · " : "") + esc(t("pakket {list}", { list: s.packs.map((p) => (p === "Compleet" ? t("Compleet") : p)).join(", ") })) : ""}</div>
      <div class="ss">${fmtAge(s.latest)}${s.downloaded ? " · " + esc(t("{n} verstuurd", { n: s.downloaded })) : ""}</div></div>`).join("")
    || `<div class="empty">${esc(t("Geen series gevonden."))}</div>`;
}
$("#shows").addEventListener("click", (e) => { const it = e.target.closest(".show-item"); if (it) openShow(it.dataset.key); });
let sqTimer;
$("#show-q").addEventListener("input", () => { clearTimeout(sqTimer); sqTimer = setTimeout(() => loadShows().catch(toastError), 250); });

async function openShowFromSpot(mid) {
  for (const g of state.groups) for (const v of g.variants) if (v.messageid === mid) return openShow(v.namekey);
  try { const d = await api("/api/spot/" + encodeURIComponent(mid)); openShow(d.namekey); } catch (err) { toastError(err); }
}

async function openShow(namekey) {
  setView("series");
  if (!state.shows.length) loadShows().catch(() => {});
  const box = $("#show-detail");
  box.innerHTML = `<div class="empty">${esc(t("Laden…"))}</div>`;
  try {
    const show = await api("/api/series/" + encodeURIComponent(namekey));
    state.show = show;
    renderShow();
    renderShows();
    if (narrow.matches) box.scrollIntoView({ block: "start" });  // telefoon: de lijst met series staat erboven
  } catch (err) { box.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}

function renderShow() {
  const s = state.show;
  const box = $("#show-detail");
  const seasonsLabel = s.season_numbers.length > 1
    ? t("{from} t/m {to}", { from: "S" + String(s.season_numbers[0]).padStart(2, "0"), to: "S" + String(s.season_numbers.at(-1)).padStart(2, "0") }) : "";
  state.newAfter = s.new_after;
  const multi = s.multi_packs.length
    ? `<div class="packline">${esc(t("Pakketten:"))} ${s.multi_packs.slice(0, 3).map((p) => `${badges(p)} <span class="muted">${esc(p.title)}</span> <button class="btn small" data-send-one="${esc(p.messageid)}">⬇</button>`).join("<br>")}</div>` : "";
  box.innerHTML = `<h2>${esc(s.name)}</h2>
    <div class="muted">${esc(t(s.seasons.length === 1 ? "{n} seizoen gevonden" : "{n} seizoenen gevonden", { n: s.seasons.length }))} · ${esc(t("laatste spot {when}", { when: fmtAge(s.latest) }))}</div>
    <div class="show-actions">
      ${s.seasons.length + s.multi_packs.length > 0 ? `<button class="btn primary" data-all>⬇ ${esc(dlFolder() ? t("Alles opslaan") : t("Alles naar {app}", { app: dlApp() }))}${seasonsLabel ? " (" + esc(seasonsLabel) + ")" : ""} · ${esc(t(s.all_plan.length === 1 ? "{n} NZB" : "{n} NZB's", { n: s.all_plan.length }))}</button>` : ""}
      <span class="muted">${esc(t("Kiest per aflevering de versie die het best bij je voorkeuren past, of een seizoenpakket als dat er is."))}</span>
    </div>
    ${multi}
    ${s.seasons.map(seasonHtml).join("")}`;
}

function seasonHtml(se) {
  const max = Math.max(0, ...se.episode_numbers);
  const chips = [];
  for (let n = 1; n <= max; n++) {
    const e = se.episodes.find((x) => x.episode === n);
    if (!e) chips.push(`<span class="ep missing" title="${esc(t("Niet gevonden"))}">E${String(n).padStart(2, "0")}</span>`);
    else chips.push(`<span class="ep ${e.downloaded ? "done" : ""} ${e.best.resolution === 2160 ? "k4" : ""} ${e.variants.some(isNew) ? "new" : ""}" data-ep="${se.season}:${n}" title="${esc(e.best.title)} (${esc(t(e.variants.length > 1 ? "{n} versies" : "{n} versie", { n: e.variants.length }))})">E${String(n).padStart(2, "0")}</span>`);
  }
  const plan = se.plan_kind === "pakket"
    ? `${esc(t("Seizoenpakket:"))} ${badges(se.packs[0], { withEp: false })}`
    : esc(t(se.plan.length === 1 ? "{n} aflevering, beste versie per aflevering" : "{n} afleveringen, beste versie per aflevering", { n: se.plan.length }))
      + (se.missing.length ? " · " + esc(t("ontbreekt: {list}", { list: se.missing.map((m) => "E" + String(m).padStart(2, "0")).join(", ") })) : "");
  return `<div class="season" data-season="${se.season}">
    <div class="season-head"><h3>${esc(se.label)}</h3>${se.downloaded ? `<span class="badge done">${esc(t("✓ verstuurd"))}</span>` : ""}
      <span class="plan">${plan}</span>
      <button class="btn small" data-toggle-season="${se.season}">${esc(t("Details"))}</button>
      <button class="btn small primary" data-season-send="${se.season}">⬇ ${esc(dlFolder() ? t("Seizoen opslaan") : t("Seizoen naar {app}", { app: dlShort() }))}</button></div>
    <div class="eps">${chips.join("")}</div>
    <div class="season-table hidden"></div>
  </div>`;
}

function seasonTable(se) {
  const rows = [];
  for (const p of se.packs) rows.push(epRow(p, t("Pakket")));
  for (const e of se.episodes) e.variants.forEach((v, i) => rows.push(epRow(v, i === 0 ? `E${String(e.episode).padStart(2, "0")}` : "", i > 0)));
  return `<table class="spots"><tbody>${rows.join("")}</tbody></table>`;
}
function epRow(s, label, variant = false) {
  return `<tr class="${variant ? "variant" : ""} ${s.downloaded ? "done" : ""} ${isNew(s) ? "new" : ""}"><td class="c-ep"><b>${esc(label)}</b></td>
    <td class="t-title" title="${esc(s.title)}">${badges(s, { withEp: false })} <span class="t-raw">${esc(s.title)}</span></td>
    <td class="c-size">${fmtSize(s.size)}</td><td class="c-age">${fmtAge(s.stamp)}</td>
    <td class="c-act"><button class="btn send ${s.downloaded ? "" : "primary"}" data-send-one="${esc(s.messageid)}">⬇ ${esc(dlShort())}</button></td></tr>`;
}

$("#show-detail").addEventListener("click", (e) => {
  const s = state.show;
  const d = e.target.dataset;
  if (d.sendOne) return sendSpots([d.sendOne]);
  if (e.target.matches("[data-all]")) return sendSeason(s.namekey, null);
  if (d.seasonSend) return sendSeason(s.namekey, +d.seasonSend);
  if (d.toggleSeason || d.ep) {
    const sn = +(d.toggleSeason || d.ep.split(":")[0]);
    const box = $(`.season[data-season="${sn}"] .season-table`);
    if (box.classList.contains("hidden") || d.toggleSeason) {
      box.innerHTML = seasonTable(s.seasons.find((x) => x.season === sn));
      box.classList.toggle("hidden", !box.classList.contains("hidden") && !!d.toggleSeason);
      if (d.ep) box.classList.remove("hidden");
    }
  }
});

// ---------- Geschiedenis ----------
const catLabel = (k) => (k ? t(state.status?.labels?.[k] || k) : "");
async function loadHistory() {
  const data = await api("/api/history");
  $("#history").innerHTML = data.items.map((h) => `<tr><td>${esc(h.title)}</td><td class="c-genre">${esc(catLabel(h.category))}</td>`
    + `<td class="c-age">${fmtAge(h.sent_at)}</td></tr>`).join("")
    || `<tr><td class="empty">${esc(t("Nog niets verstuurd."))}</td></tr>`;
  renderHistoryTools(data.counts || {});
}
// Geschiedenis wissen: alles of één categorie (bijvoorbeeld alleen series)
function renderHistoryTools(counts) {
  const sel = $("#hist-cat"), keep = sel.value;
  const total = Object.values(counts).reduce((a, n) => a + n, 0);
  sel.innerHTML = `<option value="">${esc(t("Alles ({n})", { n: fmtNum(total) }))}</option>`
    + Object.keys(state.status?.labels || {}).filter((k) => counts[k])
      .map((k) => `<option value="${esc(k)}">${esc(catLabel(k))} (${fmtNum(counts[k])})</option>`).join("");
  sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "";
  $("#hist-clear").disabled = !total;
}
const clearLabel = () => t("Geschiedenis wissen");
function unsure(b, label) {
  delete b.dataset.sure;
  b.classList.remove("danger");
  b.textContent = label;
}
$("#hist-cat").onchange = () => unsure($("#hist-clear"), clearLabel());
$("#hist-clear").onclick = async (e) => {
  const b = e.currentTarget;
  if (!b.dataset.sure) {  // eerst bevestigen
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, clearLabel()); }, 5000);
    return;
  }
  unsure(b, t("Bezig met wissen…"));
  b.disabled = true;
  try {
    const r = await api("/api/history/clear", { method: "POST", body: { category: $("#hist-cat").value } });
    toast(esc(t(r.deleted === 1 ? "{n} verstuurde spot gewist" : "{n} verstuurde spots gewist", { n: fmtNum(r.deleted) })), "ok");
  } catch (err) { toastError(err); }
  b.textContent = clearLabel();
  loadHistory().catch(toastError);
};

// ---------- Downloads volgen in SABnzbd (sinds 10.1, zie Sab.downloads) ----------
// Zolang dit scherm open is, komt de stand elke 3 seconden binnen. De rijen blijven daarbij staan en krijgen alleen
// andere tekst: werden ze vervangen, dan ging een klik precies op dat moment verloren, en ook 'Zeker weten?'.
// asked telt de aanvragen; een antwoord van voor je laatste klik (from) telt niet meer, anders sprong een download die
// je net pauzeerde nog even terug.
const dls = { asked: 0, from: 0, seen: 0, paused: false, busy: false };
const put = (el, text) => { if (el.textContent !== text) el.textContent = text; };
const showEl = (el, on) => el.classList.toggle("hidden", !on);
const jobLeft = (s) => (s && !/^[0:]*$/.test(s) ? t("nog {time}", { time: s }) : "");  // 0:00:00 = weet SABnzbd niet

async function loadDownloads(background = true) {
  const n = ++dls.asked;
  let d;
  try {
    d = await api("/api/downloads", { background });
  } catch (err) {
    if (err.name === "AbortError") return;
    d = { ok: false, error: err.message };
  }
  if (n < dls.from || n < dls.seen || d.none || !dlFollow()) return;
  dls.seen = n;
  if (d.sab?.embedded) loadEmbedded(d.sab);
  else if (d.sab) renderOwnSab(d);
  showEl($("#dls-off"), !d.ok);
  showEl($("#dls-body"), d.ok);
  showEl($("#dls-all"), d.ok && (d.queue.length > 0 || d.paused));
  if (!d.ok) {
    put($("#dls-off"), d.error || "");
    return put($("#dls-state"), "");
  }
  dls.paused = d.paused;
  put($("#dls-all"), d.paused ? t("Alles hervatten") : t("Alles pauzeren"));
  put($("#dls-state"), (d.paused ? [t("Alles is gepauzeerd"), d.left ? t("nog {size}", { size: fmtSize(d.left) }) : ""]
    : d.queue.length ? [`${d.speed || "0"}B/s`, d.left ? t("nog {size}", { size: fmtSize(d.left) }) : "", jobLeft(d.timeleft)]
      : []).filter(Boolean).join(" · "));
  syncJobs($("#dls-queue"), d.queue, queueJob);
  syncJobs($("#dls-history"), d.history, doneJob);
  showEl($("#dls-none"), !d.queue.length);
  showEl($("#dls-hnone"), !d.history.length);
  // Leegmaken kan alleen wat klaar of mislukt is; wat nog wordt uitgepakt, blijft staan
  showEl($("#dls-clear"), d.history.some((job) => !job.busy));
  const rest = d.count - d.queue.length;
  showEl($("#dls-rest"), rest > 0);
  put($("#dls-rest"), rest > 0 ? t("En nog {n} in de wachtrij van SABnzbd.", { n: fmtNum(rest) }) : "");
}

function syncJobs(box, jobs, fill) {
  const have = new Map([...box.children].map((el) => [el.dataset.job, el])), used = new Set();
  let at = box.firstElementChild;
  for (const job of jobs) {
    let el = have.get(job.id);
    if (el) have.delete(job.id);
    else {
      el = document.createElement("div");
      el.className = "dl";
      el.dataset.job = job.id;
      el.innerHTML = `<div class="dl-top"><span class="dl-name"></span><span class="dl-acts"></span></div>
        <div class="dl-bar hidden" role="progressbar" aria-valuemin="0" aria-valuemax="100"><span></span></div>
        <div class="dl-info muted"></div><div class="dl-err err-text hidden"></div>`;
    }
    used.add(el);
    if (el === at) at = at.nextElementSibling;
    else box.insertBefore(el, at);
    put($(".dl-name", el), job.name);
    fill(el, job);
  }
  for (const el of [...box.children]) if (!used.has(el)) el.remove();
}
function queueJob(el, job) {
  const acts = $(".dl-acts", el), bar = $(".dl-bar", el);
  if (!acts.firstChild) {
    acts.innerHTML = `<button type="button" class="btn small" data-job-do></button>
      <button type="button" class="btn small" data-job-do="cancel">${esc(t("Annuleren"))}</button>`;
  }
  const b = acts.firstElementChild;
  b.dataset.jobDo = job.paused ? "resume" : "pause";
  put(b, job.paused ? t("Hervatten") : t("Pauzeren"));
  el.classList.toggle("paused", job.paused || job.status !== "Downloading");
  showEl(bar, true);
  bar.setAttribute("aria-valuenow", job.percentage);
  bar.setAttribute("aria-label", job.name);
  $("span", bar).style.width = job.percentage + "%";
  put($(".dl-info", el), (job.percentage || job.status === "Downloading"
    ? [job.label, job.percentage + "%",
      job.size ? t("{a} van {b}", { a: fmtSize(job.size - job.left) || "0 MB", b: fmtSize(job.size) }) : "",
      job.status === "Downloading" ? jobLeft(job.timeleft) : ""]
    : [job.label, fmtSize(job.size)]).filter(Boolean).join(" · "));  // nog niet begonnen: alleen hoe groot hij is
}
function doneJob(el, job) {
  el.classList.toggle("failed", job.failed);
  el.classList.toggle("busy", job.busy);
  put($(".dl-info", el), [job.label, job.size ? fmtSize(job.size) : "", job.busy ? "" : fmtAge(job.when)].filter(Boolean).join(" · "));
  put($(".dl-err", el), job.error);
  showEl($(".dl-err", el), !!job.error);
}

async function steer(what, id, b) {
  b.disabled = true;
  try {
    await api("/api/downloads/" + what, { method: "POST", body: { id } });
  } catch (err) { toastError(err); }
  b.disabled = false;
  dls.from = dls.asked + 1;
  await loadDownloads(false);
  loadQueue();
}
$("#dls-all").addEventListener("click", (e) => steer(dls.paused ? "resume" : "pause", "", e.currentTarget));
$("#dls-queue").addEventListener("click", (e) => {
  const b = e.target.closest("[data-job-do]");
  if (!b) return;
  const what = b.dataset.jobDo, id = b.closest(".dl").dataset.job;
  if (what === "cancel" && !b.dataset.sure) {  // eerst bevestigen: wat er al van binnen is, gaat weg
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, t("Annuleren")); }, 5000);
    return;
  }
  if (what === "cancel") unsure(b, t("Annuleren"));
  steer(what, id, b);
});
const clearListLabel = () => t("Lijst leegmaken");
$("#dls-clear").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  if (!b.dataset.sure) {
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, clearListLabel()); }, 5000);
    return;
  }
  unsure(b, clearListLabel());
  b.disabled = true;
  try {
    await api("/api/downloads/clear", { method: "POST" });
    toast(esc(t("De lijst is leeggemaakt. Je bestanden staan er nog.")), "ok");
  } catch (err) { toastError(err); }
  b.disabled = false;
  dls.from = dls.asked + 1;
  loadDownloads(false);
});

// SABnzbd zelf (sinds 10.1b3): draait hij, en de knoppen om hem te bedienen. Kiezen, ophalen en verwijderen blijft bij
// Instellingen. Een eigen SABnzbd kan de app niet starten of stoppen: daar staat alleen hoe het ermee is, en een link.
function sabCard({ on, name, info, open = "", update = "", toggle = "", first = "", error = "", pct = null }) {
  showEl($("#dls-sab"), true);
  $("#dls-sab").classList.toggle("on", on);
  put($("#sab-name"), name);
  put($("#sab-info"), info);
  put($("#sab-err"), error);
  showEl($("#sab-err"), !!error);
  showEl($("#sab-bar"), pct !== null);
  $("#sab-bar span").style.width = `${pct || 0}%`;
  for (const [id, text] of [["update", update], ["toggle", toggle]]) {
    showEl($("#sab-" + id), !!text);
    put($("#sab-" + id), text);
  }
  showEl($("#sab-open"), !!open);
  if (open) $("#sab-open").href = open;
  for (const id of ["update", "toggle", "setup"]) $("#sab-" + id).classList.toggle("primary", id === first);
}
function renderOwnSab(d) {
  sabCard({
    on: d.ok, info: t("Je eigen SABnzbd op {url}", { url: d.sab.address }), open: d.ok ? d.sab.url : "",
    name: !d.ok ? (d.down ? t("SABnzbd draait niet") : t("Geen verbinding met SABnzbd"))
      : d.version ? t("SABnzbd {v} draait", { v: d.version }) : t("SABnzbd draait"),
  });
}
$("#sab-update").onclick = () => embDo("/api/sabnzbd/update");
$("#sab-toggle").onclick = () => embDo(emb.info?.running ? "/api/sabnzbd/stop" : "/api/sabnzbd/start");
$("#sab-setup").onclick = async () => {
  try { await openSettings(); } catch (err) { return toastError(err); }
  $("#dl-box").scrollIntoView({ block: "start" });
};
// De tekst over de wachtrij bovenin (op een telefoon: in het menu) opent dit scherm
for (const box of [$("#queue"), $("#queue-m")]) {
  box.addEventListener("click", () => { if (dlFollow()) openView("downloads"); });
}

// ---------- Eigen spots: plaatsen en intrekken (zie SpotService.post_spot) ----------
const own = { data: null, chosen: {}, busy: false };
async function loadOwn() {
  own.data = await api("/api/own-spots");
  renderOwn();
}
function ownStatus(s) {
  if (s.withdrawn_at) return t("Ingetrokken {when}", { when: fmtAge(s.withdrawn_at) });
  if (s.can_withdraw) return t("In te trekken tot {when}", { when: fmtFull(s.withdraw_until) });
  return t("Niet meer in te trekken");
}
const withdrawLabel = () => t("Intrekken");
function renderOwn() {
  const items = own.data?.items || [];
  $("#own-rows").innerHTML = items.map((s) => `<tr data-mid="${esc(s.messageid)}">
      <td>${s.known && !s.withdrawn_at ? `<a href="#" data-own-open="${esc(s.messageid)}">${esc(s.title)}</a>` : esc(s.title)}
        ${s.demo ? `<span class="badge">${esc(t("Demo"))}</span>` : ""}
        <div class="muted">${esc(s.poster)} · ${esc(ownStatus(s))}</div></td>
      <td class="c-genre">${esc(catLabel(s.category))}</td>
      <td class="c-size">${esc(fmtSize(s.size))}</td>
      <td class="c-age">${fmtAge(s.posted_at)}</td>
      <td class="c-act">${s.can_withdraw ? `<button type="button" class="btn small" data-withdraw="${esc(s.messageid)}">${esc(withdrawLabel())}</button>` : ""}</td>
    </tr>`).join("")
    || `<tr><td class="empty">${esc(t("Je hebt nog geen spots geplaatst met Spotvervanger."))}</td></tr>`;
}
$("#own-rows").addEventListener("click", async (e) => {
  const open = e.target.closest("[data-own-open]");
  if (open) { e.preventDefault(); return openDetail(open.dataset.ownOpen); }
  const b = e.target.closest("[data-withdraw]");
  if (!b) return;
  if (!b.dataset.sure) {  // eerst bevestigen: intrekken kan niet ongedaan worden gemaakt
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, withdrawLabel()); }, 5000);
    return;
  }
  unsure(b, t("Intrekken…"));
  b.disabled = true;
  try {
    const r = await api("/api/own-spots/withdraw", { method: "POST", body: { messageid: b.dataset.withdraw } });
    own.data.items = r.items;
    toast(esc(r.demo ? t("Demo: de spot is niet echt ingetrokken") : t("Je spot is ingetrokken")), "ok");
    loadStatus();
  } catch (err) { toastError(err); }
  renderOwn();
});

// Het formulier: soort, afzender, titel, tag, website, de keuzes (formaat, bron, taal, genre) en twee bestanden
const kindInfo = () => (own.data?.kinds || []).find((k) => k.kind === $("#post-form").elements.kind.value);
function renderSubs() {
  const k = kindInfo();
  $("#post-subs").innerHTML = (k ? k.fields : []).map((f) => `<label>${esc(f.label)}${f.required ? "" : ` <span class="muted">${esc(t("(niet verplicht)"))}</span>`}
      <select data-sub="${esc(f.letter)}">${f.required ? "" : `<option value="">–</option>`}
        ${f.required ? `<option value="" disabled selected>${esc(t("Kies…"))}</option>` : ""}
        ${f.options.map((o) => `<option value="${o.value}">${esc(o.label)}</option>`).join("")}</select></label>`).join("");
  for (const sel of $$("[data-sub]", $("#post-subs"))) {  // keuzes van een andere soort onthouden, als ze ook hier bestaan
    const v = own.chosen[sel.dataset.sub];
    if (v !== undefined && [...sel.options].some((o) => o.value === String(v) && !o.disabled)) sel.value = String(v);
  }
}
const postLabel = () => t("Spot plaatsen");
function postLeft() {
  const n = 9000 - $("#post-form").elements.description.value.length;
  $("#post-left").textContent = n >= 0 ? t("Nog {n} tekens", { n: fmtNum(n) }) : t("{n} tekens te veel", { n: fmtNum(-n) });
}
async function openPostSpot() {
  try { if (!own.data) await loadOwn(); } catch (err) { return toastError(err); }
  const f = $("#post-form");
  if (!f.elements.kind.options.length) {
    for (const k of own.data.kinds) f.elements.kind.add(new Option(k.label, k.kind));
    f.elements.name.value = own.data.name || "";
    renderSubs();
    postLeft();
  }
  $("#post-err").classList.add("hidden");
  $("#post-spot").classList.remove("hidden");
  (f.elements.name.value ? f.elements.title : f.elements.name).focus();
}
$("#own-new").onclick = () => openPostSpot();
$("#post-form").elements.kind.onchange = () => renderSubs();
$("#post-subs").addEventListener("change", (e) => {
  if (e.target.dataset.sub) own.chosen[e.target.dataset.sub] = e.target.value;
});
$("#post-form").elements.description.addEventListener("input", postLeft);
$("#post-form").addEventListener("input", () => unsure($("#post-submit"), postLabel()));

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).replace(/^data:[^,]*,/, ""));
    r.onerror = () => reject(new Error(t("Het bestand kon niet worden gelezen")));
    r.readAsDataURL(file);
  });
}
function postProblem(f) {  // de belangrijkste controles alvast hier; de server controleert alles
  const v = (n) => f.elements[n].value.trim();
  if (!/^\S{3,22}$/.test(v("name").replace(/\s+/g, ""))) return [f.elements.name, t("Gebruik als afzender 3 tot 22 letters zonder accenten, cijfers en eenvoudige leestekens, zonder spaties")];
  if (v("title").length < 5) return [f.elements.title, t("De titel moet 5 tot 300 tekens lang zijn")];
  for (const sel of $$("[data-sub]", $("#post-subs"))) {
    const field = kindInfo()?.fields.find((x) => x.letter === sel.dataset.sub);
    if (field?.required && !sel.value) return [sel, t("Kies een waarde bij {veld}", { veld: field.label })];
  }
  if (v("description").length < 30) return [f.elements.description, t("De beschrijving is te kort: minstens 30 tekens")];
  const img = f.elements.image.files[0], nzb = f.elements.nzb.files[0];
  if (!img) return [f.elements.image, t("Kies een afbeelding")];
  if (img.size > 1024 * 1024) return [f.elements.image, t("De afbeelding is groter dan 1 MB")];
  if (!nzb) return [f.elements.nzb, t("Kies een NZB-bestand")];
  if (nzb.size > 32 * 1024 * 1024) return [f.elements.nzb, t("Het NZB-bestand is te groot")];
  return null;
}
$("#post-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.currentTarget, b = $("#post-submit"), err = $("#post-err");
  if (own.busy) return;
  err.classList.add("hidden");
  const problem = postProblem(f);
  if (problem) {
    problem[0].focus();
    err.textContent = problem[1];
    return err.classList.remove("hidden");
  }
  if (!b.dataset.sure) {  // eerst bevestigen: een spot is openbaar
    b.dataset.sure = "1";
    b.textContent = own.data?.demo ? t("Klik nogmaals (demo: er wordt niets geplaatst)") : t("Klik nogmaals om openbaar te plaatsen");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) unsure(b, postLabel()); }, 8000);
    return;
  }
  unsure(b, t("Plaatsen… (dit kan even duren)"));
  b.disabled = own.busy = true;
  let r = null;
  try {
    const sub = {};
    for (const sel of $$("[data-sub]", $("#post-subs"))) if (sel.value) sub[sel.dataset.sub] = sel.value;
    const body = { kind: f.elements.kind.value, name: f.elements.name.value, title: f.elements.title.value,
      tag: f.elements.tag.value, website: f.elements.website.value, description: f.elements.description.value, sub,
      image: await readBase64(f.elements.image.files[0]), nzb: await readBase64(f.elements.nzb.files[0]) };
    r = await api("/api/own-spots", { method: "POST", body });
  } catch (x) {
    err.textContent = x.message;
    err.classList.remove("hidden");
    if (/Mijn spots|Vernieuwen/.test(x.message)) loadOwn().catch(() => {});
  }
  b.disabled = own.busy = false;
  b.textContent = postLabel();
  if (!r) return;
  toast(esc(r.demo ? t("Demo: je spot is niet echt geplaatst") : t("Je spot is geplaatst. Na Vernieuwen staat hij ook in de lijst.")), "ok", 8000);
  own.data.items = r.items;
  for (const n of ["title", "tag", "website", "description", "image", "nzb"]) f.elements[n].value = "";
  postLeft();
  $("#post-spot").classList.add("hidden");
  if (state.view !== "own") setView("own");
  renderOwn();
});

// ---------- Navigatie ----------
function setView(v) {
  state.view = v;
  for (const id of ["list", "series", "history", "own", "downloads"]) $("#view-" + id).classList.toggle("hidden", id !== v);
  renderCats();
}
function refreshCurrent() {
  if (state.view === "list") loadList().catch(toastError);
  else if (state.view === "series") { loadShows().catch(() => {}); if (state.show) openShow(state.show.namekey); }
  else if (state.view === "own") loadOwn().catch(toastError);
  else if (state.view === "downloads") loadDownloads();
  else loadHistory();
  loadStatus();
}

// Erotiek: niet onder "Alles" (alleen in de eigen categorie), of helemaal niet
const hiddenCat = (k) => k === "erotiek" && !!state.status?.hide_erotiek_all;
const notInAll = (k) => k === "erotiek" && !!(state.status?.hide_erotiek || state.status?.hide_erotiek_all);

let catsHtml = "";
function renderCats() {
  const st = state.status;
  if (!st) return;
  const nnHtml = (nn, cap = 0) => (nn ? `<b class="nn" title="${esc(t("{n} nieuw", { n: fmtNum(nn) }))}">+${fmtNum(nn)}${cap && nn >= cap ? "+" : ""}</b>` : "");
  const item = (key, label, n, nn = 0, view = "list", tag = "") => `<a href="#" data-cat="${key}" data-view="${view}"
      class="${state.view === view && !state.filter && (view !== "list" || state.category === key) ? "on" : ""} ${nn ? "has-new" : ""}">
    <span class="lbl">${esc(label)}</span><span class="n">${nnHtml(nn)}${n === "" ? "" : fmtNum(n)}${tag}</span></a>`;
  const sabTag = st.sab_update ? `<span class="nav-tag" title="${esc(t("Er is een nieuwere SABnzbd"))}">${esc(t("update"))}</span>` : "";
  const sum = (obj) => Object.entries(obj || {}).reduce((a, [k, n]) => a + (notInAll(k) ? 0 : n), 0);
  const nc = st.new_counts || {};
  // Mijn filters: alleen het aantal nieuwe spots (een totaal per filter zou bij elke keer verversen te lang duren)
  const fitem = (f) => `<a href="#" data-filter="${f.id}" class="f-item ${state.view === "list" && state.filter === f.id ? "on" : ""} ${f.new ? "has-new" : ""}">
    <span class="lbl"><span class="f-ico">${esc(f.icon || "▸")}</span>${esc(f.name)}</span><span class="n">${nnHtml(f.new, 1000)}<span class="f-edit" data-edit-filter="${f.id}" title="${esc(t("Filter bewerken"))}">✎</span></span></a>`;
  // Mappen (sinds 9.6): in- en uitklappen onthoudt deze browser. Dichtgeklapt staat het aantal nieuwe ernaast.
  const closed = foldersClosed();
  const inFolder = (id) => state.filters.filter((f) => (f.folder || 0) === id);
  const folderItem = (d) => {
    const fs = inFolder(d.id), open = !closed.has(d.id), nn = fs.reduce((a, f) => a + (f.new || 0), 0);
    return `<a href="#" data-folder="${d.id}" class="fo-item ${!open && nn ? "has-new" : ""}" aria-expanded="${open}">
      <span class="lbl"><span class="fo-arrow">${open ? "▾" : "▸"}</span><span class="f-ico">${esc(d.icon || "📁")}</span>${esc(d.name)}</span><span class="n">${open ? "" : nnHtml(nn, 1000)}<span class="f-edit" data-edit-folder="${d.id}" title="${esc(t("Map bewerken"))}">✎</span></span></a>`
      + (open ? `<div class="fo-kids">${fs.map(fitem).join("") || `<span class="f-empty muted">${esc(t("Lege map"))}</span>`}</div>` : "");
  };
  const html = item("", t("Alles"), sum(st.counts), sum(nc))
    + Object.entries(st.labels).filter(([k]) => !hiddenCat(k)).map(([k, l]) => item(k, t(l), st.counts[k], nc[k])).join("")
    + `<div class="cats-head"><span>${esc(t("Mijn filters"))}</span><span><button type="button" class="icon-btn fo-new" data-new-folder title="${esc(t("Nieuwe map"))}">📁</button><button type="button" class="icon-btn" data-new-filter title="${esc(t("Nieuw filter"))}">+</button></span></div>`
    + (state.filters.length || state.folders.length ? state.folders.map(folderItem).join("") + inFolder(0).map(fitem).join("")
      : `<a href="#" class="f-empty muted" data-new-filter>${esc(t("Nog geen filters. Maak er een met +"))}</a>`)
    + "<hr>" + item("", t("Series per seizoen"), "", 0, "series") + item("", t("Verstuurd"), "", 0, "history")
    + (dlFollow() ? item("", t("Downloads"), "", 0, "downloads", sabTag) : "")
    + item("", t("Mijn spots"), "", 0, "own");
  // Alleen opnieuw als er iets veranderd is (sinds 10.1, zoals renderFilterBar al deed). De status komt elke 3 seconden:
  // viel dat precies tussen het indrukken en loslaten van de muis, dan was de regel onder de muis vervangen en deed de
  // klik niets.
  if (html !== catsHtml) $("#cats").innerHTML = catsHtml = html;
}
$("#cats").addEventListener("click", (e) => {
  if (e.target.closest("[data-new-filter]")) { e.preventDefault(); return openFilterDialog(0); }
  if (e.target.closest("[data-new-folder]")) { e.preventDefault(); return openFolderDialog(0); }
  const edit = e.target.closest("[data-edit-filter]");
  if (edit) { e.preventDefault(); return openFilterDialog(+edit.dataset.editFilter); }
  const editFolder = e.target.closest("[data-edit-folder]");
  if (editFolder) { e.preventDefault(); return openFolderDialog(+editFolder.dataset.editFolder); }
  const a = e.target.closest("a");
  if (!a) return;
  e.preventDefault();
  if (a.dataset.folder) return toggleFolder(+a.dataset.folder);
  if (a.dataset.filter) return openFilter(+a.dataset.filter);
  openView(a.dataset.view, a.dataset.cat);
});
function openView(view, category = "") {
  leaveFilter();
  state.category = category;
  state.selected.clear();
  setView(view);
  toTop();
  refreshCurrent();
  setMenu(false);
}

// ---------- Mappen voor Mijn filters (sinds 9.6) ----------
const FOLDERS_CLOSED = "spotapp-folders-closed";
function foldersClosed() {
  try { return new Set(JSON.parse(localStorage.getItem(FOLDERS_CLOSED) || "[]")); } catch { return new Set(); }
}
function toggleFolder(id) {
  const closed = foldersClosed();
  if (closed.has(id)) closed.delete(id); else closed.add(id);
  try { localStorage.setItem(FOLDERS_CLOSED, JSON.stringify([...closed])); } catch { /* dan alleen nu */ }
  renderCats();
}
function setFilters(r) {
  state.filters = r.filters;
  state.folders = r.folders || state.folders;
}
const fo = { id: 0, icon: "", del: false };
const foForm = $("#fo-form");
async function openFolderDialog(id) {
  let opt;
  try { opt = await ensureOptions(); } catch (err) { return toastError(err); }
  const d = id ? state.folders.find((x) => x.id === id) : null;
  if (id && !d) return toast(esc(t("Deze map bestaat niet meer")), "err");
  Object.assign(fo, { id: d ? d.id : 0, icon: d ? d.icon : "", del: false });
  $("#fo-title").textContent = d ? t("Map bewerken") : t("Nieuwe map");
  foForm.elements.name.value = d ? d.name : "";
  $("#fo-icons").innerHTML = opt.icons.map((ic) => `<button type="button" data-icon="${esc(ic)}" title="${esc(ic ? "" : t("Geen"))}">${ic ? esc(ic) : "∅"}</button>`).join("");
  renderFoIcons();
  $("#fo-delete").classList.toggle("hidden", !d);
  $("#fo-delete").textContent = t("Verwijderen");
  $("#fo-del-box").classList.add("hidden");
  $("#fo-move").classList.toggle("hidden", !d || state.folders.length < 2);
  foError("");
  $("#folder-dlg").classList.remove("hidden");
  foForm.elements.name.focus();
}
function renderFoIcons() {
  for (const b of $$("#fo-icons button")) b.classList.toggle("on", b.dataset.icon === fo.icon);
}
function foError(text) {
  $("#fo-err").textContent = text || "";
  $("#fo-err").classList.toggle("hidden", !text);
}
$("#fo-icons").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-icon]");
  if (!b) return;
  fo.icon = b.dataset.icon;
  renderFoIcons();
});
foForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#fo-save");
  btn.disabled = true;
  try {
    const r = await api(fo.id ? `/api/folders/${fo.id}` : "/api/folders",
      { method: fo.id ? "PUT" : "POST", body: { name: foForm.elements.name.value, icon: fo.icon } });
    setFilters(r);
    if (!fo.id) {  // een nieuwe map staat open
      const closed = foldersClosed();
      closed.delete(r.id);
      try { localStorage.setItem(FOLDERS_CLOSED, JSON.stringify([...closed])); } catch { /* leeg */ }
    }
    $("#folder-dlg").classList.add("hidden");
    renderCats();
    toast(esc(t("Map opgeslagen")), "ok");
  } catch (err) { foError(err.message); } finally { btn.disabled = false; }
});
$("#fo-delete").onclick = async () => {
  const b = $("#fo-delete"), n = state.filters.filter((f) => f.folder === fo.id).length;
  if (!fo.del) {  // eerst vragen wat er met de filters erin moet gebeuren, en bevestigen
    fo.del = true;
    if (n) {
      $("#fo-del-hint").textContent = t(n === 1 ? "In deze map staat {n} filter. Wat moet daarmee gebeuren?"
        : "In deze map staan {n} filters. Wat moet daarmee gebeuren?", { n: fmtNum(n) });
      foForm.elements.del.value = "keep";
      $("#fo-del-box").classList.remove("hidden");
    }
    b.textContent = t("Zeker weten? Klik nog een keer");
    return;
  }
  try {
    const what = n ? foForm.elements.del.value : "keep";
    const r = await api(`/api/folders/${fo.id}?filters=${what}`, { method: "DELETE" });
    setFilters(r);
    $("#folder-dlg").classList.add("hidden");
    if (state.filter && !curFilter()) { leaveFilter(); loadList().catch(toastError); }
    renderCats();
    toast(esc(t("Map verwijderd")), "ok");
  } catch (err) { foError(err.message); }
};
for (const [id, step] of [["#fo-up", -1], ["#fo-down", 1]]) {
  $(id).onclick = async () => {
    try {
      setFilters(await api(`/api/folders/${fo.id}/move`, { method: "POST", body: { step } }));
      renderCats();
    } catch (err) { foError(err.message); }
  };
}

// ---------- Mijn filters ----------
// Een filter openen zet periode, kwaliteit, NL-ondertitels en "verberg verstuurd" in de zijbalk op de waarden van
// het filter (daar kun je ze even aanpassen). Wat er in de zijbalk stond, komt terug als je het filter weer verlaat.
let sideSaved = null;
const SIDE_KEYS = ["days", "minRes", "nlsub", "hideDl"];
function syncSide() {
  $$("#f-days button").forEach((b) => b.classList.toggle("on", +b.dataset.v === state.days));
  $$("#f-res button").forEach((b) => b.classList.toggle("on", +b.dataset.v === state.minRes));
  $("#f-nlsub").checked = state.nlsub;
  $("#f-hidedl").checked = state.hideDl;
  menuDot();
}
function openFilter(id) {
  const f = state.filters.find((x) => x.id === id);
  if (!f) return;
  if (!state.filter) sideSaved = Object.fromEntries(SIDE_KEYS.map((k) => [k, state[k]]));
  state.filter = id;
  state.category = "";
  Object.assign(state, { days: f.spec.days, minRes: f.spec.min_res, nlsub: f.spec.nlsub, hideDl: f.spec.hide_dl });
  syncSide();
  state.selected.clear();
  state.open.clear();
  setView("list");
  toTop();
  loadList().catch(toastError);
  setMenu(false);
  ensureOptions().then(renderFilterBar).catch(() => {});
}
function leaveFilter() {
  if (!state.filter) return;
  state.filter = 0;
  if (sideSaved) Object.assign(state, sideSaved);
  sideSaved = null;
  syncSide();
  renderFilterBar();
}

// Wat het open filter doet, als kleine labels boven de lijst (periode enz. staan al in de zijbalk)
const fmtGb = (n) => n.toLocaleString(L.locale, { maximumFractionDigits: 3 });
function filterChips(spec) {
  const chips = [];
  const chip = (text, cls = "") => chips.push(`<span class="chip ${cls}">${esc(text)}</span>`);
  const opt = filterOpts.data;
  if (spec.category) chip(opt?.categories.find((c) => c.key === spec.category)?.label || catLabel(spec.category));
  for (const [letter, sel] of Object.entries(spec.sub || {})) {
    const field = opt?.sub[spec.category]?.find((x) => x.letter === letter);
    const name = (v) => field?.options.find(([k]) => k === v)?.[1] ?? String(v);
    for (const v of sel.in || []) chip(name(v), "in");
    for (const v of sel.out || []) chip(t("niet {x}", { x: name(v) }), "out");
  }
  if (spec.q) chip(`"${spec.q}"` + (spec.desc ? " · " + t("ook in omschrijvingen") : ""));
  if (spec.posters.length) chip(t("Afzender: {x}", { x: spec.posters.join(", ") }));
  if (spec.spotters.length) chip(t("Spotter-ID: {x}", { x: spec.spotters.join(", ") }));
  const lo = spec.size_min, hi = spec.size_max;
  if (lo != null && hi != null) chip(t("{a} tot {b} GB", { a: fmtGb(lo), b: fmtGb(hi) }));
  else if (lo != null) chip(t("vanaf {a} GB", { a: fmtGb(lo) }));
  else if (hi != null) chip(t("tot {b} GB", { b: fmtGb(hi) }));
  return chips.join("");
}
let barHtml = "";
function renderFilterBar() {
  const bar = $("#filter-bar"), f = curFilter();
  bar.classList.toggle("hidden", !f);
  const html = !f ? "" : filterChips(f.spec)
    + (f.broken ? `<span class="chip out">${esc(t("Dit filter klopt niet meer, pas het aan"))}</span>` : "")
    + `<button type="button" class="btn small" data-edit-filter="${f.id}">${esc(t("Filter bewerken"))}</button>`
    + `<button type="button" class="btn small" data-leave-filter>${esc(t("Filter sluiten"))}</button>`;
  if (html !== barHtml) bar.innerHTML = barHtml = html;  // niet bij elke status opnieuw (een klik zou verloren gaan)
}
$("#filter-bar").addEventListener("click", (e) => {
  const edit = e.target.closest("[data-edit-filter]");
  if (edit) return openFilterDialog(+edit.dataset.editFilter);
  if (e.target.closest("[data-leave-filter]")) {
    leaveFilter();
    renderCats();
    toTop();
    loadList().catch(toastError);
  }
});

// Keuzes voor het venster (categorieën, subcategorieën, pictogrammen), vertaald: één keer per taal ophalen
const filterOpts = { data: null, lang: "" };
async function ensureOptions() {
  if (!filterOpts.data || filterOpts.lang !== L.lang) {
    filterOpts.data = await api("/api/filters/options");
    filterOpts.lang = L.lang;
  }
  return filterOpts.data;
}

// Het venster: nieuw filter (id 0, eventueel met de huidige zoekopdracht als begin) of een filter bewerken
const fd = { id: 0, icon: "", sub: {}, days: 0, res: 0, timer: 0, seq: 0, del: false };
const fdForm = $("#fd-form");
const EMPTY_SPEC = { category: "", sub: {}, q: "", desc: false, posters: [], spotters: [], days: 0, min_res: 0,
  nlsub: false, hide_dl: false, size_min: null, size_max: null };
async function openFilterDialog(id, preset = null) {
  let opt;
  try { opt = await ensureOptions(); } catch (err) { return toastError(err); }
  const f = id ? state.filters.find((x) => x.id === id) : null;
  if (id && !f) return toast(esc(t("Dit filter bestaat niet meer")), "err");
  const spec = { ...EMPTY_SPEC, ...(f ? f.spec : preset || {}) };
  Object.assign(fd, { id: f ? f.id : 0, icon: f ? f.icon : "", sub: structuredClone(spec.sub || {}),
    days: spec.days, res: spec.min_res, del: false });
  $("#fd-title").textContent = f ? t("Filter bewerken") : t("Nieuw filter");
  const el = fdForm.elements;
  el.name.value = f ? f.name : (preset?.name || "");
  const sel = el.category;
  sel.innerHTML = `<option value="">${esc(t("Alles"))}</option>` + opt.categories
    .filter((c) => !hiddenCat(c.key) || c.key === spec.category)
    .map((c) => `<option value="${esc(c.key)}">${esc(c.label)}</option>`).join("");
  sel.value = spec.category;
  el.q.value = spec.q;
  el.desc.checked = spec.desc;
  el.posters.value = spec.posters.join(", ");
  el.spotters.value = spec.spotters.join(", ");
  el.size_min.value = spec.size_min ?? "";
  el.size_max.value = spec.size_max ?? "";
  el.nlsub.checked = spec.nlsub;
  el.hide_dl.checked = spec.hide_dl;
  el.show_new.checked = f ? f.show_new : true;
  el.folder.innerHTML = `<option value="">${esc(t("Geen map"))}</option>`
    + state.folders.map((d) => `<option value="${d.id}">${esc((d.icon ? d.icon + " " : "") + d.name)}</option>`).join("");
  el.folder.value = String(f ? f.folder || "" : preset?.folder || "");
  $("#fd-folder-box").classList.toggle("hidden", !state.folders.length);
  $("#fd-desc-box").classList.toggle("hidden", !state.status?.desc_search && !spec.desc);
  $("#fd-icons").innerHTML = opt.icons.map((ic) => `<button type="button" data-icon="${esc(ic)}" title="${esc(ic ? "" : t("Geen"))}">${ic ? esc(ic) : "∅"}</button>`).join("");
  $("#fd-delete").classList.toggle("hidden", !f);
  $("#fd-delete").textContent = t("Verwijderen");
  $("#fd-move").classList.toggle("hidden", !f || state.filters.length < 2);
  $("#fd-err").classList.add("hidden");
  renderFdIcons();
  renderFdSegs();
  renderFdSub();
  $("#filter-dlg").classList.remove("hidden");
  el.name.focus();
  fdPreview(0);
}
function renderFdIcons() {
  for (const b of $$("#fd-icons button")) b.classList.toggle("on", b.dataset.icon === fd.icon);
}
function renderFdSegs() {
  $$("#fd-days button").forEach((b) => b.classList.toggle("on", +b.dataset.v === fd.days));
  $$("#fd-res button").forEach((b) => b.classList.toggle("on", +b.dataset.v === fd.res));
}
// Subcategorieën als knopjes: klikken wisselt tussen niets, "moet" (groen) en "juist niet" (rood)
function renderFdSub() {
  const cat = fdForm.elements.category.value;
  const fields = filterOpts.data?.sub[cat] || [];
  for (const k of Object.keys(fd.sub)) if (!fields.some((x) => x.letter === k)) delete fd.sub[k];
  $("#fd-sub").innerHTML = fields.length
    ? `<p class="hint">${esc(t("Klik één keer: moet erbij horen (groen). Twee keer: juist niet (rood). Drie keer: maakt niet uit. Binnen één rij is één groene keuze genoeg."))}</p>`
      + fields.map((x) => `<div class="fd-lbl">${esc(x.label)}</div><div class="chips" data-letter="${esc(x.letter)}">`
        + x.options.map(([v, label]) => {
          const s = fd.sub[x.letter] || {};
          const cls = (s.in || []).includes(v) ? "in" : (s.out || []).includes(v) ? "out" : "";
          return `<button type="button" class="chip ${cls}" data-v="${v}">${esc(label)}</button>`;
        }).join("") + "</div>").join("")
    : `<p class="hint">${esc(t("Kies een categorie voor genres, formaat, bron, taal en ondertitels."))}</p>`;
}
$("#fd-sub").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b) return;
  const letter = b.parentElement.dataset.letter, v = +b.dataset.v;
  const s = fd.sub[letter] || (fd.sub[letter] = { in: [], out: [] });
  if (s.in.includes(v)) { s.in = s.in.filter((x) => x !== v); s.out.push(v); b.className = "chip out"; }
  else if (s.out.includes(v)) { s.out = s.out.filter((x) => x !== v); b.className = "chip"; }
  else { s.in.push(v); b.className = "chip in"; }
  if (!s.in.length && !s.out.length) delete fd.sub[letter];
  fdPreview();
});
$("#fd-icons").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-icon]");
  if (!b) return;
  fd.icon = b.dataset.icon;
  renderFdIcons();
});
for (const [id, key] of [["#fd-days", "days"], ["#fd-res", "res"]]) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    fd[key] = +b.dataset.v;
    renderFdSegs();
    fdPreview();
  });
}
fdForm.elements.category.addEventListener("change", () => { renderFdSub(); fdPreview(); });
fdForm.addEventListener("input", (e) => { if (e.target.name !== "name") fdPreview(); });
const gbValue = (v) => (v.trim() === "" ? null : Number(v.trim().replace(",", ".")));
function fdSpec() {
  const el = fdForm.elements;
  const list = (v) => v.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);
  return { category: el.category.value, sub: fd.sub, q: el.q.value.trim(), desc: el.desc.checked && !!el.q.value.trim(),
    posters: list(el.posters.value), spotters: list(el.spotters.value), days: fd.days, min_res: fd.res,
    nlsub: el.nlsub.checked, hide_dl: el.hide_dl.checked, size_min: gbValue(el.size_min.value), size_max: gbValue(el.size_max.value) };
}
// Grootte alvast hier nakijken (de server doet het ook): dan geen foutmelding van de server bij elke toets
function sizeProblem(spec) {
  const lo = spec.size_min, hi = spec.size_max;
  if ([lo, hi].some((x) => x !== null && !(Number.isFinite(x) && x >= 0 && x <= 1000))) return t("Grootte: vul een getal in (GB)");
  if (lo !== null && hi !== null && lo > hi) return t("Grootte: 'van' is groter dan 'tot'");
  return "";
}
function fdError(text) {
  const p = $("#fd-err");
  p.textContent = text || "";
  p.classList.toggle("hidden", !text);
}
// Voorbeeld onder in het venster: hoeveel spots dit filter nu geeft. Pas na even niet typen, en alleen het laatste telt.
function fdPreview(wait = 400) {
  clearTimeout(fd.timer);
  const seq = ++fd.seq;
  fd.timer = setTimeout(async () => {
    const spec = fdSpec(), problem = sizeProblem(spec);
    if (problem) {
      $("#fd-preview").textContent = "";
      return fdError(problem);
    }
    $("#fd-preview").textContent = t("tellen…");
    try {
      const r = await api("/api/filters/preview?" + new URLSearchParams({ spec: JSON.stringify(spec) }));
      if (seq !== fd.seq) return;
      fdError("");
      const n = r.more ? t("meer dan {n} spots", { n: fmtNum(r.spots) }) : t(r.spots === 1 ? "{n} spot" : "{n} spots", { n: fmtNum(r.spots) });
      $("#fd-preview").textContent = t("Dit filter geeft nu {n}, waarvan {m} nieuw.", { n, m: fmtNum(r.new) });
    } catch (err) {
      if (seq !== fd.seq) return;
      $("#fd-preview").textContent = "";
      fdError(err.message);
    }
  }, wait);
}
fdForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const spec = fdSpec(), problem = sizeProblem(spec);
  if (problem) return fdError(problem);
  const body = { name: fdForm.elements.name.value, icon: fd.icon, show_new: fdForm.elements.show_new.checked, spec,
    folder: +fdForm.elements.folder.value || null };
  const btn = $("#fd-save");
  btn.disabled = true;
  try {
    const r = await api(fd.id ? `/api/filters/${fd.id}` : "/api/filters", { method: fd.id ? "PUT" : "POST", body });
    clearTimeout(fd.timer);
    fd.seq++;
    setFilters(r);
    $("#filter-dlg").classList.add("hidden");
    if (fd.id && state.filter === fd.id) {  // het open filter is aangepast: zijbalk en lijst opnieuw
      state.filter = 0;
      const saved = sideSaved;
      openFilter(r.id);
      sideSaved = saved;
    } else openFilter(r.id);
    toast(esc(t("Filter opgeslagen")), "ok");
  } catch (err) { fdError(err.message); } finally { btn.disabled = false; }
});
$("#fd-delete").onclick = async () => {
  const b = $("#fd-delete");
  if (!fd.del) {  // eerst bevestigen (nog een keer klikken)
    fd.del = true;
    b.textContent = t("Zeker weten? Klik nog een keer");
    return;
  }
  try {
    const r = await api(`/api/filters/${fd.id}`, { method: "DELETE" });
    setFilters(r);
    $("#filter-dlg").classList.add("hidden");
    if (state.filter === fd.id) { leaveFilter(); loadList().catch(toastError); }
    renderCats();
    toast(esc(t("Filter verwijderd")), "ok");
  } catch (err) { fdError(err.message); }
};
for (const [id, step] of [["#fd-up", -1], ["#fd-down", 1]]) {
  $(id).onclick = async () => {
    try {
      setFilters(await api(`/api/filters/${fd.id}/move`, { method: "POST", body: { step } }));
      renderCats();
    } catch (err) { fdError(err.message); }
  };
}
// "Bewaar als filter…": de huidige categorie, zoekwoorden en zijbalk als begin van een nieuw filter
$("#btn-save-filter").onclick = () => {
  const base = curFilter()?.spec || EMPTY_SPEC;
  const words = [base.q, state.q].filter(Boolean).join(" ");
  setMenu(false);
  openFilterDialog(0, { ...base, category: state.filter ? base.category : state.category, q: words,
    desc: base.desc || (descOn() && !!state.q), days: state.days, min_res: state.minRes, nlsub: state.nlsub,
    hide_dl: state.hideDl, name: state.q || "", folder: curFilter()?.folder || "" });
};
// Instellingen > Mijn filters > Filters importeren: een bestand van Spotvervanger (JSON) komt meteen binnen; een
// XML-bestand van Spotweb of Spotnet eerst in een venster, waarin je per filter ziet wat er overkomt (sinds 9.6)
$("#filters-import").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const res = $("#filters-res");
  res.textContent = "";
  try {
    if (file.size > 1 << 20) throw new Error(t("Dit is geen filterbestand van Spotvervanger"));
    const buf = new Uint8Array(await file.arrayBuffer());
    const head = new TextDecoder().decode(buf.slice(0, 200)).replace(/[\ufeff\ufffd\0]/g, "").trimStart();
    if (head.startsWith("<") || /\.xml$/i.test(file.name)) return await previewImport(buf);
    const text = new TextDecoder().decode(buf);
    let doc;
    try { doc = JSON.parse(text); } catch { throw new Error(t("Dit is geen filterbestand van Spotvervanger")); }
    const r = await api("/api/filters/import", { method: "POST", body: doc });
    setFilters(r);
    renderCats();
    res.textContent = t(r.added === 1 ? "{n} filter toegevoegd" : "{n} filters toegevoegd", { n: fmtNum(r.added) });
  } catch (err) { res.textContent = err.message; }
});
const im = { items: [] };
async function previewImport(buf) {
  await ensureOptions();
  let bin = "";  // als base64: zo komt het bestand byte voor byte aan (Spotnet kan UTF-16 gebruiken)
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
  const data = await api("/api/filters/import/preview", { method: "POST", body: { b64: btoa(bin) } });
  im.items = data.items;
  $("#im-title").textContent = data.source === "spotweb" ? t("Filters overnemen uit Spotweb") : t("Filters overnemen uit Spotnet");
  $("#im-hint").textContent = t("Kies welke filters je wilt toevoegen. Bij elk filter staat wat er niet overkwam.")
    + (data.more ? " " + t("Het bestand heeft meer dan {n} filters; alleen de eerste {n} staan hier.", { n: fmtNum(im.items.length) }) : "");
  $("#im-list").innerHTML = im.items.map((it, i) => {
    const notes = it.notes.map((n) => `<li>${esc(n)}</li>`).join("");
    return `<label class="im-item ${it.skip ? "skip" : ""}"><input type="checkbox" data-i="${i}" ${it.on ? "checked" : ""} ${it.skip ? "disabled" : ""}>
      <span class="im-body"><b>${esc(it.icon || "▸")} ${esc(it.name)}</b>${it.folder ? ` <span class="muted small">📁 ${esc(it.folder.name)}</span>` : ""}
      <span class="im-chips">${it.skip ? "" : filterChips(it.spec) || `<span class="chip">${esc(t("Alles"))}</span>`}</span>
      ${it.skip ? `<span class="err-text small">${esc(it.skip)}</span>` : ""}${notes ? `<ul class="im-notes muted small">${notes}</ul>` : ""}</span></label>`;
  }).join("") || `<p class="muted">${esc(t("Geen filters gevonden in dit bestand."))}</p>`;
  $("#im-err").classList.add("hidden");
  $("#import-dlg").classList.remove("hidden");
}
$("#im-all").onclick = () => $$("#im-list input:not(:disabled)").forEach((x) => { x.checked = true; });
$("#im-none").onclick = () => $$("#im-list input").forEach((x) => { x.checked = false; });
$("#im-add").onclick = async () => {
  const items = $$("#im-list input:checked").map((x) => im.items[+x.dataset.i])
    .map((it) => ({ name: it.name, icon: it.icon, show_new: it.show_new, spec: it.spec, folder: it.folder }));
  const err = $("#im-err");
  if (!items.length) { err.textContent = t("Vink eerst een of meer filters aan."); return err.classList.remove("hidden"); }
  try {
    const r = await api("/api/filters/import/apply", { method: "POST", body: { items } });
    setFilters(r);
    renderCats();
    $("#import-dlg").classList.add("hidden");
    const msg = t(r.added === 1 ? "{n} filter toegevoegd" : "{n} filters toegevoegd", { n: fmtNum(r.added) });
    $("#filters-res").textContent = msg;
    toast(esc(msg), "ok");
  } catch (e) { err.textContent = e.message; err.classList.remove("hidden"); }
};

for (const [id, key] of [["#f-days", "days"], ["#f-res", "minRes"]]) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $$("button", $(id)).forEach((x) => x.classList.toggle("on", x === b));
    state[key] = +b.dataset.v;
    refreshCurrent();
  });
}
// ---------- Menu op een smal scherm (telefoon): categorieën en filters klappen uit van links ----------
// Op de pc staat alles gewoon links; daar doet dit niets. Een stip bij de menuknop: er staat een filter aan.
const narrow = window.matchMedia("(max-width: 900px)");
function setMenu(open) {
  document.body.classList.toggle("menu-open", !!open && narrow.matches);
  $("#btn-menu").setAttribute("aria-expanded", String(!!open && narrow.matches));
}
// iPhone en iPad als app op het beginscherm: iOS rekent daar soms met een hoger scherm dan je ziet (gezien bij iOS 26,
// in Safari zelf niet). Wat je ziet is dan een uitsnede van dat hogere scherm, en alles wat aan het scherm vastzit
// (position: fixed) zit vast aan het hogere scherm:
// - staat de uitsnede bovenaan, dan valt de onderrand buiten beeld (9.6b2): style.css houdt die ruimte vrij (--vgap);
// - schuift iOS de uitsnede omlaag (na het schermtoetsenbord), dan valt de bovenrand weg: de titel en het kruisje van
//   een venster, en de balk bij aangevinkte spots. Een venster scrolt zelf, dus dat stuk kreeg je niet terug (alleen
//   met een tik op de klok bovenaan). --vtop is hoe ver het beeld is opgeschoven: vensters en balk beginnen daar;
// - is het schermtoetsenbord open, dan houden de vensters op waar het toetsenbord begint (--kb) en schuift keepField
//   het veld waarin je typt in beeld. iOS doet dat zelf, maar in de webapp te weinig: het veld bleef achter de balk
//   boven het toetsenbord.
// Gemeten met het vlak #vprobe (vult het scherm waar de opmaak mee rekent) en visualViewport (wat je ziet). Alleen op
// iOS (te herkennen aan -webkit-touch-callout, net als in style.css); op een pc en op Android verandert er niets.
// Scheelt de hoogte meer dan 160, dan is dat het schermtoetsenbord.
const IOS = !!window.CSS && CSS.supports("-webkit-touch-callout", "none");
// Let op: setView is de navigatie (lijst, series, verstuurd, mijn spots); deze heet daarom setVar.
const view = { gap: 0, top: 0, kb: 0, height: 0 };
function setVar(key, px) {
  if (view[key] === px) return false;
  view[key] = px;
  document.documentElement.style.setProperty({ gap: "--vgap", top: "--vtop", kb: "--kb" }[key], px + "px");
  return true;
}
function fitView() {
  const vv = window.visualViewport;
  if (!IOS || !vv || Math.abs(vv.scale - 1) > 0.01) return;
  const full = $("#vprobe").getBoundingClientRect().bottom;                // het scherm waar de opmaak mee rekent
  const below = Math.max(0, Math.round(full - vv.offsetTop - vv.height));   // wat daarvan onder je beeld valt
  const typing = full - vv.height > 160;                                    // het schermtoetsenbord is open
  let moved = setVar("top", Math.max(0, Math.round(vv.offsetTop)));
  if (setVar("kb", typing ? below : 0)) moved = true;
  if (!typing) setVar("gap", below >= 4 ? below : 0);
  // Ook als alleen de zichtbare hoogte verandert: iOS kan het scherm met toetsenbord ook zelf kleiner maken in plaats
  // van het te verschuiven, en dan is er geen --kb.
  const h = Math.round(vv.height);
  if (h !== view.height) { view.height = h; moved = true; }
  stickPost();
  if (moved) keepField();
}
// Heeft iOS het beeld kleiner gemaakt voor het schermtoetsenbord? Vergeleken met het hoogste beeld dat we bij deze
// breedte zagen (bij kantelen begint dat opnieuw), dus het werkt of iOS nu het beeld verschuift of het scherm zelf
// kleiner maakt.
let tall = { w: 0, h: 0 };
function kbOpen(vv) {
  const w = Math.round(vv.width);
  if (w !== tall.w) tall = { w, h: 0 };
  tall.h = Math.max(tall.h, vv.height);
  return tall.h - vv.height > 160;
}
// Sinds 9.6.4: typ je een reactie en staat het toetsenbord open, dan staat het hele reactievak (tekst, naam en
// Plaatsen) vast tegen de onderrand van het spotvenster, dus direct boven het toetsenbord (kb-stick in style.css).
// Tot 9.6.3 schoof keepField het vak daarheen, maar iOS schuift na ons zelf ook nog: in de app op het beginscherm
// bleef alleen de bovenrand van het vak in beeld, in Safari vielen de naam en Plaatsen onder het toetsenbord. Nu maakt
// het niet meer uit hoe ver het venster gescrold is. --stick: steekt het venster nog onder het zichtbare beeld uit
// (iOS meldt niet elke verandering), dan zoveel hoger.
function stickPost() {
  const vv = window.visualViewport, box = $("#drawer"), post = $("#d-post");
  const open = IOS && !!vv && kbOpen(vv);  // altijd meten, ook als je niet typt: zo kennen we het beeld zonder toetsenbord
  const on = open && !!post && post.contains(document.activeElement);
  if (on) box.style.setProperty("--stick", Math.max(0, Math.round(box.getBoundingClientRect().bottom - vv.offsetTop - vv.height)) + "px");
  box.classList.toggle("kb-stick", on);
  return on;
}
// Het veld waarin je typt boven het schermtoetsenbord houden, in een venster dat zelf scrolt. Met het label erbij, en
// bij het reactievak ook de knop Plaatsen, als dat past. Gerekend met het deel van het venster dat je ziet (binnen
// het venster én binnen het zichtbare beeld), dus los van --kb: zo werkt het of iOS het beeld nu verschuift of het
// scherm kleiner maakt. KB_BAR: ruimte voor de zwevende balk boven het toetsenbord (pijltjes en vinkje, iOS 26).
// Is het zichtbare beeld nog bijna zo hoog als het scherm, dan heeft iOS het toetsenbord (nog) niet gemeld: het veld
// dan toch in de bovenste helft zetten (KB_FREE), want daar komt het toetsenbord niet. Zolang je typt, krijgt het
// venster onderaan extra ruimte (kb-room in style.css), zodat ook een veld helemaal onderaan zo hoog kan komen.
const KB_BAR = 56, KB_FREE = 0.5;
function keepField() {
  const vv = window.visualViewport, el = document.activeElement;
  if (!IOS || !vv || !el || !el.matches("input, textarea, select")) return;
  const box = el.closest(".drawer, .modal, .side");
  if (!box || stickPost()) return;  // het reactievak staat al vast boven het toetsenbord
  box.classList.add("kb-room");
  const b = box.getBoundingClientRect();
  const top = Math.max(b.top, vv.offsetTop) + 8;
  let bottom = Math.min(b.bottom, vv.offsetTop + vv.height) - KB_BAR;
  if (vv.height > screen.height * 0.75) bottom = Math.min(bottom, vv.offsetTop + vv.height * KB_FREE);
  let r = (el.closest(".cmt-post, label") || el).getBoundingClientRect();
  if (r.height > bottom - top) r = el.getBoundingClientRect();
  let d = r.bottom > bottom ? r.bottom - bottom : 0;
  if (r.top - d < top) d = r.top - top;                                     // de bovenkant gaat voor
  if (Math.abs(d) >= 1) box.scrollTop += Math.round(d);
}
// Niet vaker dan één keer per beeld: tijdens scrollen komen deze gebeurtenissen snel achter elkaar.
let fitQueued = false;
function fitSoon() {
  if (fitQueued) return;
  fitQueued = true;
  requestAnimationFrame(() => { fitQueued = false; fitView(); });
}
if (IOS) {
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", fitSoon);
    window.visualViewport.addEventListener("scroll", fitSoon);
  }
  window.addEventListener("resize", fitSoon);
  window.addEventListener("pageshow", fitSoon);
  // iOS meldt het verschuiven niet altijd zelf: ook kijken bij scrollen en na elke tik (dus ook als er een venster opengaat)
  window.addEventListener("scroll", fitSoon, { passive: true });
  document.addEventListener("touchend", fitSoon, { passive: true });
  // Een veld aangetikt. Stond het toetsenbord al open, dan verandert het beeld niet en komt er geen melding: zelf
  // kijken. Gaat het nu pas open, dan nog eens als het er staat (iOS schuift zelf ook, en meldt dat niet altijd).
  // Sinds 9.6.4 blijven we een paar seconden kijken: het toetsenbord van iOS 26 staat er soms pas na een seconde, en
  // in de app op het beginscherm komt daar geen melding van. Scrol je intussen zelf, dan schuiven we het veld niet
  // meer terug; de maten van het beeld blijven we wel volgen.
  let kbTimers = [], handsOff = false;
  document.addEventListener("focusin", () => {
    kbTimers.forEach(clearTimeout);
    handsOff = false;
    kbTimers = [60, 400, 800, 1300, 2000, 3000].map((ms) => setTimeout(() => { fitView(); if (!handsOff) keepField(); }, ms));
  });
  document.addEventListener("touchmove", () => { handsOff = true; }, { passive: true });
  document.addEventListener("focusout", () => setTimeout(() => {  // na het schermtoetsenbord
    const el = document.activeElement;
    for (const box of document.querySelectorAll(".kb-room")) {
      if (!(el && el.matches("input, textarea, select") && box.contains(el))) box.classList.remove("kb-room");
    }
    fitView();
  }, 400));
  fitView();
}

function menuDot() {
  const on = state.days || state.minRes || state.nlsub || state.hideDl || !state.group || state.onlyNew || state.filter;
  $("#menu-dot").classList.toggle("hidden", !on);
}
$("#btn-menu").onclick = () => setMenu(!document.body.classList.contains("menu-open"));
$("#menu-backdrop").onclick = () => setMenu(false);
$("#menu-close").onclick = () => setMenu(false);
narrow.addEventListener("change", () => setMenu(false));
$(".side-section").addEventListener("change", menuDot);
$(".side-section").addEventListener("click", () => setTimeout(menuDot));

$("#f-nlsub").onchange = (e) => { state.nlsub = e.target.checked; refreshCurrent(); };
$("#f-hidedl").onchange = (e) => { state.hideDl = e.target.checked; refreshCurrent(); };
$("#f-group").checked = state.group;  // zoals het de vorige keer stond (zie GROUP_KEY)
menuDot();
$("#f-group").onchange = (e) => {
  state.group = e.target.checked;
  try { localStorage.setItem(GROUP_KEY, state.group ? "1" : "0"); } catch { /* dan alleen voor nu */ }
  refreshCurrent();
};
$("#f-new").onchange = (e) => { state.onlyNew = e.target.checked; if (state.view !== "list") setView("list"); refreshCurrent(); };

let qTimer;
function searchNow() {
  clearTimeout(qTimer);
  state.q = $("#q").value.trim();
  if (state.view !== "list") setView("list");
  toTop();
  loadList().catch(toastError);
}
$("#q").addEventListener("input", () => {
  clearTimeout(qTimer);
  qTimer = setTimeout(searchNow, 180);
});
$("#q").addEventListener("keydown", (e) => {
  if (e.key === "Enter") searchNow();
});
// Het kruisje in het zoekveld (sinds 10.0b3): veld leeg, de lijst meteen zonder zoekwoorden, en de cursor terug in
// het veld. Het staat er alleen als er tekst in het veld staat (style.css).
$("#q-clear").onclick = () => {
  $("#q").value = "";
  searchNow();
  $("#q").focus();
};
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); $("#q").focus(); }
  if (e.key === "Escape") {
    // Het bovenste venster eerst: de grote afbeelding ligt boven alles, Overzetten ligt boven Instellingen
    if (closeImage()) return;
    if (!$("#transfer").classList.contains("hidden")) return closeTransfer();
    for (const id of ["#folder-dlg", "#import-dlg", "#filter-dlg"]) {
      if (!$(id).classList.contains("hidden")) return $(id).classList.add("hidden");
    }
    for (const id of ["#drawer", "#settings", "#update", "#post-spot"]) $(id).classList.add("hidden");
    closeNotice();
    setMenu(false);
  }
});
document.addEventListener("click", (e) => {
  if (e.target.dataset.close === "transfer") return closeTransfer();
  if (e.target.dataset.close) $("#" + e.target.dataset.close).classList.add("hidden");
  if (e.target.matches("[data-open-settings]")) { e.preventDefault(); setMenu(false); openSettings(); }
  if (e.target.matches("[data-open-update]")) { e.preventDefault(); setMenu(false); openUpdate(); }
  if (e.target.matches("[data-restart-now]")) { e.preventDefault(); e.target.closest(".toast")?.remove(); restartNow(); }
  if (e.target.matches("[data-xfer]")) { e.preventDefault(); openTransfer(e.target.dataset.xfer); }
  if (e.target.matches("[data-search-all]")) { e.preventDefault(); leaveFilter(); state.category = ""; renderCats(); loadList().catch(toastError); }
});

// ---------- Status, sync en wachtrij ----------
let wasRunning = false;
// Tijdens het aanvullen van de spotteridentiteit loopt het ophaalproces lang door. Vernieuwen blijft dan bruikbaar:
// het proces haalt eerst de nieuwe spots op (fase "fetch") en gaat daarna verder met aanvullen.
let fetchAsk = null;     // {forwards, added} op het moment van klikken, tot die ronde klaar is
let addedSeen = null;    // aantal opgehaalde spots bij de vorige status tijdens het aanvullen
// Het kenmerk van pagina, script en opmaak waarmee dit tabblad geladen is (de server zet het in de pagina). Geeft
// de status een ander kenmerk, dan draait er inmiddels andere code (bijgewerkt terwijl dit tabblad op de
// achtergrond stond) en laadt de pagina zichzelf opnieuw. Eén keer per kenmerk, zodat het nooit blijft herladen.
const BUILD = $('meta[name="app-build"]')?.content || "";
function buildChanged(now) {
  if (!BUILD || !now || now === BUILD) return false;
  try {
    if (sessionStorage.getItem("spotapp-build-reload") === now) return false;
    sessionStorage.setItem("spotapp-build-reload", now);
  } catch { /* geen opslag: dan zonder deze rem */ }
  return true;
}
// De balk met de voortgang van het ophalen blijft onder de bovenbalk staan, ook als je scrolt (sinds 9.6.2, zie
// style.css). Daarvoor moet de opmaak weten hoe hoog de bovenbalk en de balk zelf zijn: die veranderen met de breedte
// van het venster en met de tekst. Zonder ResizeObserver blijft het zoals het was.
(function trackBars() {
  if (!window.ResizeObserver) return;
  const top = $("header.top"), bar = $("#syncbar");
  const fit = () => {
    document.documentElement.style.setProperty("--top-h", top.offsetHeight + "px");
    document.documentElement.style.setProperty("--sync-h", bar.offsetHeight + "px");
  };
  const ro = new ResizeObserver(fit);
  ro.observe(top);
  ro.observe(bar);
  fit();
})();
let lastRun = null;      // wanneer het ophalen voor het laatst klaar was, volgens de vorige status
async function loadStatus(pending, background = false) {
  const st = await (pending || api("/api/status", { background }));
  if (buildChanged(st.build)) return location.reload();
  state.status = st;
  state.filters = st.filters || [];
  state.folders = st.folders || [];
  if (applyDownload()) {  // ander downloadprogramma gekozen (ook in een ander tabblad): knoppen opnieuw
    if (state.view === "list") renderRows();
    else if (state.view === "series" && state.show) renderShow();
    loadQueue();
  }
  if (state.filter && !curFilter()) {  // het open filter is net verwijderd (bijv. in een ander tabblad)
    leaveFilter();
    if (state.view === "list") loadList().catch(() => {});
  } else if (state.filter) renderFilterBar();
  const also = st.new_also || [];  // alsnog binnengekomen spots die ook nieuw zijn (sinds 9.6.2)
  const alsoChanged = also.length !== state.newAlso.size || also.some((a) => !state.newAlso.has(a));
  if (st.new_after !== state.newAfter || alsoChanged) {  // bijv. programma opnieuw gestart terwijl dit tabblad openstond
    const first = state.newAfter === Infinity;
    state.newAfter = st.new_after;
    state.newAlso = new Set(also);
    if (!first && state.view === "list") renderRows();
    else if (!first && state.view === "series") { renderShows(); if (state.show) renderShow(); }
  }
  if (hiddenCat(state.category)) {  // categorie is net verborgen terwijl hij open stond
    state.category = "";
    if (state.view === "list") loadList().catch(() => {});
  }
  const nc = st.new_counts || {};
  const fresh = Object.entries(nc).reduce((a, [k, n]) => a + (notInAll(k) ? 0 : n), 0);
  document.title = fresh ? `(${fresh > 999 ? "999+" : fresh}) Spotvervanger` : "Spotvervanger";
  $("#new-total").textContent = fresh ? `(${fmtNum(fresh)})` : "";
  renderCats();
  $("#side-total").innerHTML = esc(t("{n} spots in database", { n: fmtNum(st.total) }))
    + (st.hidden ? ` · <a href="#" data-open-settings title="${esc(t("Geblokkeerde en nieuwe afzenders, zie Instellingen"))}">${esc(t("{n} verborgen", { n: fmtNum(st.hidden) }))}</a>` : "");
  const bar = $("#syncbar");
  const sy = st.sync;
  if (sy.running || sy.error) {
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!sy.error);
    bar.textContent = sy.message;
  } else bar.classList.add("hidden");
  renderVersionButton(st.update);
  $("#btn-logout").classList.toggle("hidden", !st.login);
  $("#btn-logout-m").classList.toggle("hidden", !st.login);
  importedNotice(st.imported);
  const box = $("#q-desc-box"), wasOn = !box.classList.contains("hidden") && state.desc;
  box.classList.toggle("hidden", !st.desc_search);
  $("#q-desc").checked = state.desc;
  if (wasOn !== descOn() && state.q && state.view === "list") loadList().catch(() => {});
  if (!sy.running) fetchAsk = null;
  if (fetchAsk && sy.phase === "backfill" && (sy.forwards || 0) > fetchAsk.forwards) {
    toast(esc(t("Klaar: {n} nieuwe spots", { n: fmtNum(Math.max(0, (sy.added || 0) - fetchAsk.added)) })), "ok");
    fetchAsk = null;
  }
  if (sy.running && sy.phase === "backfill") {  // tussendoor nieuwe spots binnen (ook vanzelf, elke paar minuten)
    if (addedSeen !== null && (sy.added || 0) > addedSeen && state.view === "list") loadList().catch(() => {});
    addedSeen = sy.added || 0;
  } else if (!sy.running) addedSeen = null;
  const filling = sy.running && sy.phase === "backfill" && !fetchAsk;
  const btn = $("#btn-sync");
  btn.disabled = sy.running && !filling;
  btn.textContent = sy.running && !filling ? t("Bezig…") : t("Vernieuwen");
  btn.title = filling ? t("De spotteridentiteit wordt aangevuld. Vernieuwen haalt eerst de nieuwe spots op.") : "";
  if (wasRunning && !sy.running) {
    toast(esc(sy.message), sy.error ? "err" : "ok");
    if (state.view === "list") loadList().catch(() => {});
  } else if (!sy.running && lastRun !== null && sy.last_run !== lastRun && sy.added && state.view === "list") {
    // Er zijn spots opgehaald terwijl dit tabblad niet keek (op de achtergrond vraagt het de status niet op):
    // de lijst bijwerken, zonder melding.
    loadList().catch(() => {});
  }
  wasRunning = sy.running;
  if (!sy.running) lastRun = sy.last_run ?? 0;
}
$("#btn-sync").onclick = async () => {
  const sy = state.status && state.status.sync;
  const filling = !!(sy && sy.running && sy.phase === "backfill");
  try {
    await api("/api/sync", { method: "POST" });
    if (filling) fetchAsk = { forwards: sy.forwards || 0, added: sy.added || 0 };
    wasRunning = true;
    // Met 'Nieuw-markeringen wissen bij Vernieuwen' (Instellingen) is nu niets meer nieuw: loadStatus ziet de
    // nieuwe grens (new_after) en tekent de lijst en de tellers opnieuw.
    loadStatus();
  } catch (err) { toastError(err); }
};

async function loadQueue(background = true) {
  if (dlFolder()) return;  // een map heeft geen wachtrij
  try {
    const q = await api("/api/queue", { background });
    if (q.none || (q.client || "sabnzbd") !== dlClient()) return;  // intussen een ander programma gekozen
    const name = dlShort(), n = q.count ?? q.slots?.length ?? 0;
    for (const box of [$("#queue"), $("#queue-m")]) {  // bovenaan, en op een telefoon in het menu
      box.innerHTML = q.ok
        ? (n ? `${name}: ${t("{n} in wachtrij", { n: `<b>${n}</b>` })} · ${esc(q.speed || "0")}B/s · ${esc(q.timeleft)}` : `${name}: ` + esc(t("wachtrij leeg")))
        : q.down ? `${name}: ` + esc(t("draait niet")) : "";
      box.title = q.ok ? t("Wachtrij van {app}", { app: dlApp() }) : q.down ? q.error : "";
      box.classList.toggle("down", !q.ok && !!q.down);
    }
  } catch { /* stil */ }
}

// ---------- Instellingen ----------
// Bekende providers: kies er een en server, poort (563) en SSL staan goed. De server om te plaatsen regelt
// de app zelf (Eweka: post.eweka.nl). Anders… = zelf invullen.
const PROVIDERS = [["Eweka", "news.eweka.nl"], ["Newshosting", "news.newshosting.com"], ["XS News", "reader.xsnews.nl"],
  ["Tweaknews", "news.tweaknews.eu"], ["Usenet.Farm", "news.usenet.farm"], ["Sunny Usenet", "news.sunnyusenet.com"],
  ["Frugal Usenet", "news.frugalusenet.com"], ["NewsDemon", "news.newsdemon.com"], ["UsenetServer", "news.usenetserver.com"],
  ["Easynews", "secure.news.easynews.com"], ["Giganews", "news.giganews.com"], ["UsenetExpress", "news.usenetexpress.com"],
  ["Newsgroup Ninja", "news.newsgroup.ninja"]];
function fillProviders() {
  const sel = $("#nntp-provider");
  for (const [name] of PROVIDERS) sel.add(new Option(name, name));
  sel.add(new Option(t("Anders…"), ""));
}
function syncProvider() {  // de keuzelijst volgt wat er bij Server staat
  const host = $("#settings-form").elements.nntp_host.value.trim().toLowerCase();
  $("#nntp-provider").value = PROVIDERS.find(([, h]) => h === host)?.[0] || "";
}
$("#nntp-provider").addEventListener("change", (e) => {
  const f = $("#settings-form"), p = PROVIDERS.find(([n]) => n === e.target.value);
  if (!p) return f.elements.nntp_host.focus();
  f.elements.nntp_host.value = p[1];
  f.elements.nntp_port.value = 563;
  f.elements.nntp_ssl.checked = true;
});
$("#settings-form").elements.nntp_host.addEventListener("input", syncProvider);

async function openSettings() {
  const s = await api("/api/settings");
  const f = $("#settings-form");
  for (const el of f.elements) {
    if (!el.name || !(el.name in s)) continue;
    if (el.type === "checkbox") el.checked = !!s[el.name];
    else el.value = s[el.name];
  }
  f.elements.language.value = L.choice || "";
  if (f.dataset.images === undefined) f.dataset.images = s.images;  // de keuze waarmee deze pagina geladen is
  // De ingebouwde SABnzbd (sinds 10.0, alleen als de app onder Windows draait): een eigen keuze in de lijst. Voor
  // de app is het "sabnzbd" met sab_embedded aan (zie saveSettings).
  const dlSel = f.elements.download_client;
  let embOpt = dlSel.querySelector('option[value="embedded"]');
  if (state.status?.sab_embed && !embOpt) {
    embOpt = new Option(t("Ingebouwde SABnzbd (Spotvervanger regelt het)"), "embedded");
    dlSel.insertBefore(embOpt, dlSel.options[1]);
  } else if (!state.status?.sab_embed && embOpt) { embOpt.remove(); embOpt = null; }
  if (embOpt && s.sab_embedded && s.download_client === "sabnzbd") dlSel.value = "embedded";
  syncProvider();
  syncEroticBoxes();
  syncDownloadBoxes();
  // Meer categorieën of submappen (sinds 10.0b3): opengeklapt als daar iets is ingevuld, anders dicht
  for (const more of $$("#dl-box details")) more.open = $$("input", more).some((el) => el.value.trim());
  f.elements.nzb_dir.placeholder = state.status?.nzb_example || "";
  $("#dl-docker").classList.toggle("hidden", !state.status?.docker);
  for (const which of ["sab", "nzbget", "folder", "nntp"]) $(`#test-${which}-res`).textContent = "";
  $("#purge-res").textContent = "";
  $("#block-name").value = "";
  loadBlocked();
  ext.open = ext.edit = 0;
  loadLists();
  loadWindows();
  loadEmbedded();
  loadSecurity();
  loadDesc(true);
  loadXferState();
  loadNewznab();
  loadColBoxes();
  loadIconBox();
  $("#settings").classList.remove("hidden");
}

// ---------- Newznab-API (sinds 9.6): wat je in Sonarr, Radarr of Prowlarr invult ----------
const nz = { info: null };
async function loadNewznab(info) {
  try { nz.info = info || await api("/api/newznab"); } catch { nz.info = null; }
  renderNewznab();
}
function renderNewznab() {
  const on = $("#nz-on").checked, i = nz.info;
  $("#nz-info").classList.toggle("hidden", !on || !i || !i.key);
  if (!i) return;
  $("#nz-url").textContent = location.origin + i.path;
  $("#nz-path").textContent = i.api_path;
  $("#nz-key").textContent = i.key;
}
$("#nz-on").addEventListener("change", async () => {
  if ($("#nz-on").checked && nz.info && !nz.info.key) {  // meteen een key, dan kun je hem alvast overnemen
    try { nz.info = await api("/api/newznab/key", { method: "POST" }); } catch (err) { toastError(err); }
  }
  renderNewznab();
});
$("#nz-new").onclick = async (e) => {
  const b = e.target;
  if (!b.dataset.sure) {  // eerst bevestigen: de oude key werkt daarna niet meer
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Sonarr en dergelijke hebben dan de nieuwe nodig");
    return;
  }
  delete b.dataset.sure;
  b.textContent = t("Nieuwe API-key maken");
  try { loadNewznab(await api("/api/newznab/key", { method: "POST" })); toast(esc(t("Nieuwe API-key gemaakt")), "ok"); }
  catch (err) { toastError(err); }
};
// Tekst naar het klembord; geeft terug of het gelukt is. De gewone weg (navigator.clipboard) bestaat alleen op een
// veilig adres: https, of de pc zelf. Wie de app via http op een IP-adres opent (Docker, een andere computer in
// huis) heeft hem niet: de knop hieronder kopieerde daar niets (gemeld bij bèta 10.0b5). Daar gaat het sinds 10.0 op
// de oude manier: een tijdelijk tekstvak selecteren en de browser dat laten kopiëren. Dat mag alleen meteen in de
// klik zelf, dus zonder eerst ergens op te wachten.
async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch { /* geweigerd: dan de oude manier proberen */ }
  }
  const back = document.activeElement, box = document.createElement("textarea");
  box.value = text;
  box.readOnly = true;                    // een telefoon schuift er geen schermtoetsenbord voor in beeld
  box.className = "copy-box";             // niet te zien, zie style.css
  document.body.append(box);
  let ok = false;
  try {
    box.focus({ preventScroll: true });
    box.select();
    box.setSelectionRange(0, text.length);  // iOS selecteert een alleen-lezen vak niet met select()
    ok = document.execCommand("copy");
  } catch { /* dan lukt het hier niet */ }
  box.remove();
  if (back && back.focus) back.focus({ preventScroll: true });
  return ok;
}
$("#nz-copy").onclick = async () => {
  if (await copyText(nz.info?.key || "")) toast(esc(t("API-key gekopieerd")), "ok");
  else toast(esc(t("Kopiëren lukt hier niet; selecteer de key en kopieer hem zelf.")), "err");
};

// ---------- De ingebouwde SABnzbd (sinds 10.0, alleen als de app onder Windows draait; zie sabembed.py) ----------
const emb = { info: null, timer: null, sure: null };
const EMB_PHASES = () => ({
  download: t("SABnzbd ophalen… {pct}%", { pct: emb.info.progress || 0 }), unpack: t("SABnzbd uitpakken…"),
  start: t("SABnzbd starten…"), stop: t("SABnzbd stoppen…"), remove: t("SABnzbd verwijderen…"),
});
async function loadEmbedded(info) {
  if (!state.status?.sab_embed) return;
  const was = emb.info?.phase;
  try { emb.info = info || await api("/api/sabnzbd", { background: true }); } catch { return; }
  renderEmbedded();
  if (was && !emb.info.phase) {  // klaar met ophalen, starten of stoppen: de wachtrij en het merkje in het menu kloppen weer
    loadQueue();
    loadStatus();
    if (state.view === "downloads") loadDownloads();
  }
  // Zolang er iets loopt (ophalen, starten) of het paneel in beeld is: bijhouden
  const open = !$("#settings").classList.contains("hidden") && !$("#emb-box").classList.contains("hidden");
  clearTimeout(emb.timer);
  if (open || emb.info.phase) emb.timer = setTimeout(() => loadEmbedded(), emb.info.phase ? 700 : 3000);
}
function renderEmbedded() {
  const i = emb.info;
  if (!i || !i.available) return;
  const busy = !!i.phase, here = !!i.installed;
  if (i.enabled) {  // bovenaan Downloads
    sabCard({
      on: i.running && !busy, name: busy ? EMB_PHASES()[i.phase] || "SABnzbd" : !here ? t("SABnzbd is nog niet opgehaald")
        : i.running ? t("SABnzbd {v} draait", { v: i.installed }) : t("SABnzbd {v} staat uit", { v: i.installed }),
      info: i.folder ? t("Ingebouwd · downloads komen in {path}", { path: i.folder }) : t("Ingebouwd"),
      open: i.running && !busy ? i.url : "", pct: i.phase === "download" ? Math.min(i.progress || 0, 100) : null,
      update: i.update && i.can_manage && !busy ? t("Bijwerken naar {v}", { v: i.pinned }) : "",
      toggle: !here || busy ? "" : i.running ? t("Stoppen") : t("Starten"),
      first: !here ? "setup" : i.running ? "update" : "toggle", error: i.error,
    });
  }
  $("#emb-state").textContent = busy ? EMB_PHASES()[i.phase] || ""
    : !here ? t("SABnzbd is nog niet opgehaald (versie {v}, ongeveer {mb} MB).", { v: i.pinned, mb: Math.round(i.size / 1048576) })
      : i.running ? t("SABnzbd {v} draait.", { v: i.installed }) : t("SABnzbd {v} staat klaar, maar draait nu niet.", { v: i.installed });
  $("#emb-bar").classList.toggle("hidden", i.phase !== "download");
  $("#emb-fill").style.width = `${Math.min(i.progress || 0, 100)}%`;
  $("#emb-err").textContent = i.error || (here && !busy && !i.server ? t("Vul hierboven eerst je Usenet-gegevens in en klik op Opslaan; SABnzbd neemt ze dan over.") : "");
  $("#emb-err").classList.toggle("hidden", !$("#emb-err").textContent);
  $("#emb-install").classList.toggle("hidden", here || busy);
  $("#emb-install").disabled = !i.can_manage;
  $("#emb-daily").classList.toggle("hidden", !here || busy || !i.enabled);
  $("#emb-remove").classList.toggle("hidden", !here || busy);
  $("#emb-remove").disabled = !i.can_manage;
  if (!emb.sure) $("#emb-remove").textContent = t("Verwijderen");
  $("#emb-folder").textContent = i.folder ? t("Downloads komen in {path}. Een andere map kies je in SABnzbd zelf (Config → Folders).", { path: i.folder }) : "";
  $("#emb-folder").classList.toggle("hidden", !i.folder || busy);
  $("#emb-local").classList.toggle("hidden", !!i.can_manage);
}
async function embDo(path, method = "POST") {
  try { loadEmbedded(await api(path, { method })); } catch (err) { toastError(err); loadEmbedded(); }
}
$("#emb-install").onclick = async (e) => {
  e.currentTarget.disabled = true;
  try {
    // Eerst bewaren wat er is ingevuld (je Usenet-gegevens gaan mee naar SABnzbd), zoals de testknoppen doen
    const saved = await saveSettings();
    if (await secretForgotten(saved)) return;
    if (state.status) state.status.download = saved.download_client;
    applyDownload();
    welcomeToast?.remove();
  } catch (err) { toastError(err); return loadEmbedded(); }
  await embDo("/api/sabnzbd/install");
  loadQueue();
};
$("#emb-go").onclick = (e) => {
  e.preventDefault();
  $("#settings").classList.add("hidden");
  openView("downloads");
};
$("#emb-remove").onclick = (e) => {
  const b = e.currentTarget;
  if (!emb.sure) {  // eerst bevestigen: de wachtrij en geschiedenis van deze SABnzbd verdwijnen ook
    b.textContent = t("Zeker weten? Ook de wachtrij en geschiedenis van deze SABnzbd verdwijnen; je downloads blijven staan");
    b.classList.add("danger");
    emb.sure = setTimeout(() => { emb.sure = null; b.classList.remove("danger"); b.textContent = t("Verwijderen"); }, 6000);
    return;
  }
  clearTimeout(emb.sure);
  emb.sure = null;
  b.classList.remove("danger");
  embDo("/api/sabnzbd", "DELETE");
};

// ---------- Windows-integratie: snelkoppeling op het bureaublad (alleen onder Windows) ----------
async function loadWindows(info) {
  try { info = info || await api("/api/windows"); } catch { info = { available: false }; }
  $("#win-box").classList.toggle("hidden", !info.available);
  if (!info.available) return;
  const st = info.shortcut;
  $("#win-state").textContent = info.error || (st === "ours" ? t("De snelkoppeling staat op je bureaublad.")
    : st === "foreign" ? t("Er staat al een andere snelkoppeling met de naam Spotvervanger op je bureaublad.")
      : t("Er staat nog geen snelkoppeling op je bureaublad."));
  $("#win-make").textContent = st === "ours" ? t("Snelkoppeling opnieuw maken") : t("Snelkoppeling op bureaublad maken");
  $("#win-make").disabled = !info.local || st === "foreign";
  $("#win-remove").classList.toggle("hidden", st !== "ours");
  $("#win-remove").disabled = !info.local;
  $("#win-local").classList.toggle("hidden", !!info.local);
  // Systeemvak en starten bij aanmelden (vanaf 9.3b7)
  $("#win-tray").checked = !!info.tray;
  $("#win-tray").disabled = !info.local;
  const pending = !!info.tray !== !!info.tray_now;  // ingesteld, maar nog niet zo gestart
  $("#win-tray-state").textContent = !pending ? "" : info.tray
    ? t("Het pictogram verschijnt bij de volgende start van Spotvervanger.")
    : t("Bij de volgende start draait Spotvervanger weer in het zwarte venster.");
  $("#win-tray-state").classList.toggle("hidden", !pending);
  $("#win-restart").classList.toggle("hidden", !pending || !info.can_restart);
  $("#win-restart").disabled = !info.local;
  $("#win-autostart").checked = info.autostart === "ours";
  $("#win-autostart").disabled = !info.local || info.autostart === "foreign" || !!info.autostart_error;
}
$("#win-tray").onchange = async (e) => {
  try { loadWindows(await api("/api/windows/tray", { method: "POST", body: { on: e.target.checked } })); }
  catch (err) { toastError(err); loadWindows(); }
};
$("#win-autostart").onchange = async (e) => {
  const on = e.target.checked;
  try {
    loadWindows(await api("/api/windows/autostart", { method: on ? "POST" : "DELETE" }));
    toast(esc(on ? t("Spotvervanger start voortaan bij het aanmelden in Windows.")
      : t("Spotvervanger start niet meer bij het aanmelden in Windows.")), "ok");
  } catch (err) { toastError(err); loadWindows(); }
};
$("#win-restart").onclick = async (e) => {
  e.currentTarget.disabled = true;
  try {
    await api("/api/windows/restart", { method: "POST" });
    toast(esc(t("Spotvervanger start opnieuw…")), "ok");
    setTimeout(() => location.reload(), 8000);
  } catch (err) { toastError(err); loadWindows(); }
};
for (const [id, method] of [["#win-make", "POST"], ["#win-remove", "DELETE"]]) {
  $(id).onclick = async (e) => {
    e.currentTarget.disabled = true;
    try {
      const info = await api("/api/windows/shortcut", { method });
      toast(esc(method === "POST" ? t("De snelkoppeling staat op je bureaublad.") : t("Snelkoppeling verwijderd")), "ok");
      loadWindows(info);
    } catch (err) { toastError(err); loadWindows(); }
  };
}
// ---------- Beveiliging: wachtwoord, sessies en HTTPS (zie auth.py) ----------
let sec = null;
async function loadSecurity(info) {
  try { sec = info || await api("/api/auth"); } catch { return; }
  if (sec.csrf) auth.csrf = sec.csrf;
  for (const id of ["#sec-new", "#sec-new2", "#sec-current"]) $(id).value = "";
  $("#sec-network-ok").checked = false;
  secError("");
  renderSecurity();
}
function secError(text) {
  $("#sec-err").textContent = text;
  $("#sec-err").classList.toggle("hidden", !text);
}
function renderSecurity() {
  const s = sec;
  if (!s || s.ask_network === undefined) return;
  const lines = [s.here ? t("Je gebruikt Spotvervanger nu op deze pc.")
    : t("Je gebruikt Spotvervanger nu via het netwerk (vanaf {ip}).", { ip: s.client })];
  lines.push(s.password ? t("Er is een wachtwoord ingesteld.") : t("Er is nog geen wachtwoord ingesteld."));
  if (s.listen === "local") lines.push(t("Spotvervanger is nu alleen op deze pc bereikbaar."));
  else if (s.ask_network && !s.password) lines.push(t("Telefoon en laptop krijgen pas toegang als je hier een wachtwoord instelt."));
  if (s.sessions) lines.push(t("Actieve inlogsessies: {n}.", { n: fmtNum(s.sessions) }));
  $("#sec-state").textContent = lines.join(" ");
  $("#sec-unavailable").classList.toggle("hidden", s.available);
  // Docker: geen 'pc zelf', de container luistert altijd op het netwerk en herstart via docker (zie runtime.py)
  $("#sec-listen-box").classList.toggle("hidden", !!s.docker);
  $("#sec-local-box").classList.toggle("hidden", !!s.docker);
  $("#sec-https-hint").classList.toggle("hidden", !!s.docker);
  $("#sec-https-docker").classList.toggle("hidden", !s.docker);
  $("#sec-listen").checked = !!s.network;
  $("#sec-listen").disabled = !s.here;
  const listenInfo = s.host_arg ? t("Deze keer gestart met --host; dat gaat voor deze instelling.")
    : !!s.network !== (s.listen === "network") ? t("Wordt actief na een herstart van Spotvervanger.")
      : s.network && s.ask_network && !s.password ? t("Telefoon en laptop krijgen pas toegang als je hier een wachtwoord instelt.") : "";
  $("#sec-listen-info").textContent = listenInfo;
  $("#sec-listen-info").classList.toggle("hidden", !listenInfo);
  $("#sec-network").checked = s.ask_network;
  $("#sec-local").checked = s.ask_local;
  $("#sec-idle").value = String(s.idle_min);
  $("#sec-https").checked = s.https;
  const h = s.https_info || {};
  let info = "";
  if (h.error) info = t("HTTPS kon niet worden gestart, de app draait nu zonder: {err}", { err: h.error });
  else if (h.on) {
    info = t("HTTPS staat aan. Vingerafdruk van het certificaat (SHA-256): {fp}", { fp: h.fingerprint })
      + " " + (h.self_made ? t("Zelfgemaakt certificaat, geldig tot {date}.", { date: fmtFull(h.until) })
        : t("Eigen certificaat (cert.pem en key.pem)."));
  }
  const httpsPending = !h.error && s.https !== !!h.on;
  if (httpsPending) info += (info ? " " : "") + (s.docker ? t("Wordt actief na een herstart van de container.")
    : t("Wordt actief na een herstart van Spotvervanger."));
  $("#sec-https-info").textContent = info;
  // Nu herstarten: als netwerk of HTTPS anders is ingesteld dan waarmee de app nu draait
  const netPending = !s.host_arg && !!s.network !== (s.listen === "network");
  $("#sec-restart").classList.toggle("hidden", !(s.here && s.can_restart && (netPending || httpsPending)));
  $("#sec-restart").disabled = false;
  $("#sec-current-box").classList.toggle("hidden", !s.password);
  $("#sec-current-hint").textContent = s.trusted ? t("Vergeten? Op deze pc mag je dit leeg laten.")
    : t("Nodig om het wachtwoord te wijzigen of te verwijderen, om een wachtwoordvraag of HTTPS uit te zetten, of om langer ingelogd te blijven.");
  $("#sec-remove").classList.toggle("hidden", !s.password);
  $("#sec-logout-all").classList.toggle("hidden", !s.sessions);
  syncSecurity();
}
// Wachtwoord via het netwerk uitzetten: eerst de waarschuwing, met "Ik begrijp het risico"
function syncSecurity() {
  const off = !$("#sec-network").checked;
  $("#sec-network-warn").classList.toggle("hidden", !off);
  $("#sec-network-ok-box").classList.toggle("hidden", !(off && sec?.ask_network));
  $("#sec-local").disabled = !sec?.password && !$("#sec-new").value;
}
for (const id of ["#sec-network", "#sec-new"]) $(id).addEventListener("input", syncSecurity);
for (const id of ["#sec-new", "#sec-new2", "#sec-current"]) {  // Enter: deze knop, niet het hele formulier
  $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#sec-save").click(); } });
}
async function saveSecurity(body, done) {
  secError("");
  body.current = $("#sec-current").value;
  let r;
  try { r = await api("/api/auth/settings", { method: "POST", body }); } catch (err) { secError(err.message); return false; }
  await loadSecurity(r);
  if (r.required && !r.logged_in) { location.assign("/login"); return false; }  // bijv. net het wachtwoord verwijderd
  const restart = ("network" in body || "https" in body) && r.here && r.can_restart;
  toast(esc(done) + (restart ? ` <a href="#" data-restart-now>${esc(t("Nu herstarten"))}</a>` : ""), "ok",
    restart ? 15000 : 6000);
  return true;
}
// Nu herstarten (netwerk of HTTPS meteen laten gelden). Zonder nieuw browservenster; deze pagina laadt daarna opnieuw.
async function restartNow(btn) {
  if (btn) btn.disabled = true;
  try {
    await api("/api/restart", { method: "POST" });
    toast(esc(t("Spotvervanger start opnieuw…")), "ok");
    setTimeout(() => location.reload(), 8000);
  } catch (err) {
    toastError(err);
    if (btn) btn.disabled = false;
  }
}
$("#sec-restart").onclick = (e) => restartNow(e.currentTarget);
// Wat er bij Beveiliging is veranderd: { body, msg }, { error } of {} (niets). Ook voor de knop Opslaan onderaan,
// anders zou een wijziging hier stil verloren gaan.
function securityChanges() {
  const s = sec, body = {};
  if (!s || s.ask_network === undefined) return {};
  const net = $("#sec-network").checked, here = $("#sec-local").checked;
  const idle = Number($("#sec-idle").value), https = $("#sec-https").checked;
  if (net !== s.ask_network) {
    body.ask_network = net;
    if (!net && !$("#sec-network-ok").checked) return { error: t("Bevestig eerst dat je het risico begrijpt") };
    body.confirm = !net;
  }
  if (here !== s.ask_local) body.ask_local = here;
  if (idle !== s.idle_min) body.idle_min = idle;
  if (https !== s.https) body.https = https;
  const listen = $("#sec-listen").checked;
  if (listen !== !!s.network) body.network = listen;
  const pw = $("#sec-new").value, pw2 = $("#sec-new2").value;
  if (pw || pw2) {
    if (pw !== pw2) return { error: t("De twee wachtwoorden zijn niet gelijk") };
    body.password = pw;
  }
  if (!Object.keys(body).length) return {};
  const msg = body.password ? t("Wachtwoord opgeslagen. Andere apparaten moeten opnieuw inloggen.")
    : "https" in body ? (s.docker ? t("Opgeslagen. Herstart de container om HTTPS aan of uit te zetten.")
      : t("Opgeslagen. Start Spotvervanger opnieuw om HTTPS aan of uit te zetten."))
      : "network" in body ? t("Opgeslagen. Het geldt na een herstart van Spotvervanger.")
        : t("Beveiliging opgeslagen");
  return { body, msg };
}
$("#sec-save").onclick = () => {
  const c = securityChanges();
  if (c.error) return secError(c.error);
  if (!c.body) return secError(t("Er is niets gewijzigd"));
  saveSecurity(c.body, c.msg);
};
const removeLabel = () => t("Wachtwoord verwijderen");
$("#sec-remove").onclick = (e) => {
  const b = e.currentTarget;
  if (!b.dataset.sure) {  // eerst bevestigen
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) { delete b.dataset.sure; b.textContent = removeLabel(); b.classList.remove("danger"); } }, 5000);
    return;
  }
  delete b.dataset.sure;
  b.textContent = removeLabel();
  b.classList.remove("danger");
  saveSecurity({ remove: true }, t("Wachtwoord verwijderd. Via het netwerk is er geen toegang meer tot je een nieuw instelt."));
};
$("#sec-logout-all").onclick = async () => {
  let r;
  try { r = await api("/api/auth/logout-all", { method: "POST" }); } catch (err) { return secError(err.message); }
  if (r.required) return location.assign("/login");
  toast(esc(t("Iedereen is uitgelogd")), "ok");
  loadSecurity();
};
$("#btn-logout-m").onclick = () => $("#btn-logout").click();
$("#btn-logout").onclick = async () => {
  try { await api("/api/logout", { method: "POST" }); } catch (err) { return toastError(err); }
  location.assign("/login");
};
$("#btn-settings").onclick = openSettings;
// "Helemaal verbergen" omvat "niet onder Alles"
function syncEroticBoxes() {
  const f = $("#settings-form");
  f.elements.hide_erotiek.disabled = f.elements.hide_erotiek_all.checked;
}
$("#settings-form").elements.hide_erotiek_all.addEventListener("change", syncEroticBoxes);
// Downloadprogramma: alleen de velden van het gekozen programma tonen (de andere blijven bewaard)
function syncDownloadBoxes() {
  const kind = $("#settings-form").elements.download_client.value || "sabnzbd";
  for (const box of $$("#dl-box [data-dl]")) box.classList.toggle("hidden", !box.dataset.dl.split(" ").includes(kind));
  if (kind === "embedded") loadEmbedded();  // de ingebouwde SABnzbd: het paneel bijwerken
}
$("#settings-form").elements.download_client.addEventListener("change", syncDownloadBoxes);

const purgeLabel = () => t("Opgeslagen reacties wissen");
$("#purge-cmts").onclick = async (e) => {
  const b = e.currentTarget, out = $("#purge-res");
  if (!b.dataset.sure) {  // eerst bevestigen
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) { delete b.dataset.sure; b.textContent = purgeLabel(); b.classList.remove("danger"); } }, 5000);
    return;
  }
  delete b.dataset.sure;
  b.classList.remove("danger");
  b.disabled = true;
  b.textContent = t("Bezig met wissen…");
  out.textContent = "";
  try {
    const r = await api("/api/purge/comments", { method: "POST" });
    out.textContent = r.deleted ? t("{n} reacties gewist", { n: fmtNum(r.deleted) }) : t("Er waren geen reacties opgeslagen");
    for (const g of state.groups) for (const v of g.variants) v.comments = 0;
    if (state.view === "list") renderRows();
  } catch (err) { out.textContent = "✗ " + err.message; }
  b.disabled = false;
  b.textContent = purgeLabel();
};
$("#settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#settings-form .modal-actions button");  // kan even duren als 'nieuwe afzenders verbergen' omgaat
  btn.disabled = true;
  btn.textContent = t("Opslaan…");
  let saved;
  try {
    // Eerst wat er bij Beveiliging is veranderd (die heeft een eigen knop, maar Opslaan moet het ook bewaren)
    const sc = securityChanges();
    if (sc.error) secError(sc.error);
    if (sc.error || (sc.body && !(await saveSecurity(sc.body, sc.msg)))) {
      $("#sec-box").scrollIntoView({ block: "center" });
      return;
    }
    saved = await saveSettings();
    readColBoxes();  // de kolommen en de icoontjes (sinds 10.1): alleen voor dit apparaat, dus niet naar de server
    readIconBox();
  } catch (err) { return toastError(err); } finally { btn.disabled = false; btn.textContent = t("Opslaan"); }
  if (await secretForgotten(saved)) return;
  const f = $("#settings-form");
  // Andere taal, of andere keuze voor afbeeldingen (die zit in de Content-Security-Policy van de pagina): opnieuw laden
  if ((f.elements.language.value || "") !== (L.choice || "") || saved.images !== f.dataset.images) return location.reload();
  applyTheme(saved.theme);
  $("#settings").classList.add("hidden");
  welcomeToast?.remove();
  toast(esc(t("Instellingen opgeslagen")), "ok");
  if (state.status) state.status.download = saved.download_client;  // knoppen meteen goed, vóór de volgende status
  applyDownload();
  refreshCurrent();
  loadQueue();
});
// Thema: "auto" volgt Windows of de telefoon (style.css), "light" en "dark" altijd. De server zet het ook al in de
// pagina (data-theme), zodat die meteen in de goede kleuren verschijnt.
function applyTheme(theme) {
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}
async function saveSettings() {
  const body = {};
  for (const el of $("#settings-form").elements) {
    if (!el.name) continue;
    body[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  // De ingebouwde SABnzbd is voor de app "sabnzbd" met sab_embedded aan (adres en API-key regelt de app dan zelf)
  body.sab_embedded = body.download_client === "embedded";
  if (body.sab_embedded) body.download_client = "sabnzbd";
  return api("/api/settings", { method: "POST", body });
}
// Andere server: het opgeslagen wachtwoord of de API-key is gewist en moet opnieuw worden ingevuld
async function secretForgotten(saved) {
  if (!saved?.notice) return false;
  await openSettings();
  toast(esc(saved.notice), "err", 15000);
  $("#settings-form").elements[saved.forgotten?.[0] || "nntp_pass"]?.focus();
  return true;
}
// De testknoppen bewaren eerst wat er is ingevuld (ook de keuze van het downloadprogramma) en testen daarna
for (const which of ["sab", "nzbget", "folder", "nntp"]) {
  $("#test-" + which).onclick = async () => {
    const out = $(`#test-${which}-res`);
    out.textContent = t("Testen…");
    let r;
    try {
      const saved = await saveSettings();
      if (await secretForgotten(saved)) {
        out.textContent = "";
        return;
      }
      if (state.status) state.status.download = saved.download_client;
      if (applyDownload()) { refreshCurrent(); loadQueue(); }
      r = await api("/api/test/" + which);
    } catch (err) {
      out.textContent = "✗ " + err.message;
      return;
    }
    const app = which === "nzbget" ? "NZBGet" : "SABnzbd";
    out.textContent = r.ok ? (r.message || t("OK, {app} {version}", { app, version: r.version }) + (r.categories?.length ? " · " + t("categorieën: {list}", { list: r.categories.join(", ") }) : "")
      // Een ingevulde categorie die SABnzbd niet kent, slaat hij stil over (sinds 10.0b3 zegt de test het erbij)
      + (r.unknown?.length ? " · " + t("✗ onbekend in {app}: {list}", { app, list: r.unknown.join(", ") }) : ""))
      : "✗ " + r.error;
  };
}

// ---------- Zoeken in omschrijvingen (aparte zoekdatabase, zie descindex.py) ----------
$("#q-desc").onchange = (e) => {
  state.desc = e.target.checked;
  try { localStorage.setItem(DESC_KEY, state.desc ? "1" : "0"); } catch { /* leeg */ }
  if (state.q) { if (state.view !== "list") setView("list"); loadList().catch(toastError); }
};
function descNote(d) {  // achter het aantal gevonden spots
  if (d.error === "slow") return t("omschrijvingen overgeslagen (te traag)");
  if (d.error) return t("omschrijvingen overgeslagen (zoekdatabase niet bereikbaar)");
  return d.complete ? t("ook in omschrijvingen gezocht") : t("ook in omschrijvingen gezocht ({pct}% opgehaald)", { pct: fmtPct(d.pct) });
}
const fmtPct = (p) => (p >= 10 ? Math.floor(p) : Math.floor((p || 0) * 10) / 10).toLocaleString(L.locale);  // nooit 100 als het nog niet klaar is
function fmtDuration(sec) {
  if (sec < 60) return t("minder dan een minuut");
  const m = Math.round(sec / 60);
  if (m < 60) return t("{n} min", { n: m });
  return t("{h} uur {m} min", { h: Math.floor(m / 60), m: m % 60 });
}
let descTimer = null;
async function loadDesc(first = false) {
  if ($("#settings").classList.contains("hidden") && !first) { clearInterval(descTimer); descTimer = null; return; }
  let st;
  try { st = await api("/api/desc", { background: !first }); } catch { return; }
  renderDesc(st);
  if (first && !descTimer) descTimer = setInterval(() => round("desc", loadDesc), 2000);
  await loadIdentity();  // het aanvullen van de spotteridentiteit (zelfde ritme; de rondvraag wacht ook hierop)
}
function renderDesc(st) {
  const f = $("#settings-form");
  $("#desc-unavailable").classList.toggle("hidden", st.available);
  for (const n of ["desc_search", "desc_days", "desc_connections"]) f.elements[n].disabled = !st.available;
  const panel = $("#desc-panel");
  panel.classList.toggle("hidden", !st.available || !(st.enabled || st.exists));
  panel.classList.toggle("done", st.state === "done");
  $("#desc-fill").style.width = `${Math.min(st.pct || 0, 100)}%`;
  const texts = {
    off: t("Uit. De zoekdatabase blijft bewaard tot je hem wist."),
    starting: t("Wordt gestart…"),
    cleanup: t("Zoekdatabase bijwerken…"),
    compacting: t("Zoekdatabase opruimen…"),
    running: st.rate ? t("Omschrijvingen ophalen: {n} per seconde, nog ongeveer {eta}", { n: fmtNum(st.rate), eta: fmtDuration(st.eta) })
      : t("Omschrijvingen ophalen…"),
    wait_sync: t("Wacht tot het ophalen van spots klaar is"),
    wait_sab: t("Wacht tot {app} klaar is met downloaden", { app: dlApp() }),
    done: t("Klaar. Nieuwe spots worden vanzelf meegenomen."),
    // Sinds 9.6.3: pas klaar als er geen spots meer apart staan die de server (nog) niet gaf
    waiting: t(st.waiting === 1 ? "Klaar, op {n} spot na: daarvan gaf je provider nog geen omschrijving. De app probeert het later vanzelf opnieuw."
      : "Klaar, op {n} spots na: daarvan gaf je provider nog geen omschrijving. De app probeert het later vanzelf opnieuw.", { n: fmtNum(st.waiting) }),
    paused: t("Gepauzeerd. Ook na een herstart blijft het gepauzeerd tot je op Hervatten klikt."),
    error: t("Probleem: {err}. Het wordt later vanzelf opnieuw geprobeerd.", { err: st.error }),
    no_server: t("Vul eerst je Usenet-server en inloggegevens in bij Instellingen"),
    demo: t("Niet in de demo: daar is geen Usenet-server."),
  };
  const line = $("#desc-state");
  line.textContent = texts[st.state] || "";
  line.classList.toggle("err", st.state === "error");
  $("#desc-numbers").textContent = st.total || st.exists ? [
    t("{done} van {total} spots verwerkt ({pct}%)", { done: fmtNum(st.done), total: fmtNum(st.total), pct: fmtPct(st.pct) }),
    t("{n} doorzoekbaar", { n: fmtNum(st.indexed) }),
    ...(st.missing ? [t("{n} niet meer bij je provider", { n: fmtNum(st.missing) })] : []),
    ...(st.waiting ? [t("{n} later opnieuw", { n: fmtNum(st.waiting) })] : []),
    t("zoekdatabase {size}", { size: fmtSize(st.size) || "0 MB" }),
  ].join(" · ") : "";
  const pause = $("#desc-pause");
  pause.textContent = st.paused ? t("Hervatten") : t("Pauzeren");
  pause.dataset.paused = st.paused ? "1" : "";
  pause.disabled = !st.enabled && !st.paused;
  $("#desc-wipe").disabled = !st.exists;
}
$("#desc-pause").onclick = async (e) => {
  const b = e.currentTarget;
  b.disabled = true;
  try {
    renderDesc(await api(b.dataset.paused ? "/api/desc/resume" : "/api/desc/pause", { method: "POST" }));
  } catch (err) { toastError(err); b.disabled = false; }
};
// Spotteridentiteit van oudere spots aanvullen (sinds 9.3b5): alleen te zien zolang er iets te doen is
async function loadIdentity() {
  let st;
  try { st = await api("/api/identity", { background: true }); } catch { return; }
  renderIdentity(st);
}
function renderIdentity(st) {
  $("#id-box").classList.toggle("hidden", st.done);
  if (st.done) return;
  $("#id-fill").style.width = `${Math.min(st.pct || 0, 100)}%`;
  $("#id-state").textContent = !st.enabled ? t("Uit. Spots van vóór 9.3b5 houden dan 'nog niet nagekeken'.")
    : st.paused ? t("Gepauzeerd tot je op Hervatten klikt of Spotvervanger opnieuw start.")
    : st.running ? t("Bezig: {done} van {total} spots ({pct}%)", { done: fmtNum(st.checked), total: fmtNum(st.todo), pct: fmtPct(st.pct) })
    : st.todo ? t("{done} van {total} spots ({pct}%). Gaat verder na het volgende ophalen van spots.", { done: fmtNum(st.checked), total: fmtNum(st.todo), pct: fmtPct(st.pct) })
    : t("Begint na het volgende ophalen van spots.");
  const b = $("#id-pause");
  b.textContent = st.paused ? t("Hervatten") : t("Pauzeren");
  b.dataset.paused = st.paused ? "1" : "";
  b.disabled = !st.enabled;
}
$("#id-pause").onclick = async (e) => {
  const b = e.currentTarget;
  b.disabled = true;
  try { renderIdentity(await api(b.dataset.paused ? "/api/identity/resume" : "/api/identity/pause", { method: "POST" })); }
  catch (err) { toastError(err); b.disabled = false; }
};

const wipeLabel = () => t("Zoekdatabase wissen");
$("#desc-wipe").onclick = async (e) => {
  const b = e.currentTarget;
  if (!b.dataset.sure) {  // eerst bevestigen
    b.dataset.sure = "1";
    b.textContent = t("Zeker weten? Klik nogmaals");
    b.classList.add("danger");
    setTimeout(() => { if (b.dataset.sure) { delete b.dataset.sure; b.textContent = wipeLabel(); b.classList.remove("danger"); } }, 5000);
    return;
  }
  delete b.dataset.sure;
  b.classList.remove("danger");
  b.disabled = true;
  b.textContent = t("Bezig met wissen…");
  try {
    renderDesc(await api("/api/desc/wipe", { method: "POST" }));
    $("#settings-form").elements.desc_search.checked = false;
    toast(esc(t("Zoekdatabase gewist. Zoeken in omschrijvingen staat nu uit.")), "ok");
    loadStatus().catch(() => {});
  } catch (err) { toastError(err); }
  b.textContent = wipeLabel();
};

// ---------- Overzetten: database en spotteridentiteit (zie transfer.py) ----------
// Vier knoppen onder Instellingen openen elk dit venster in hun eigen stand (xfer.mode). Een export of import
// loopt op de server op de achtergrond; zolang dat zo is, vraagt de pagina elke seconde de voortgang op.
const xfer = { mode: "", st: null, timer: 0, upload: null, confirm: null, waiting: false, idFile: null, exp: { history: true, key: false } };
const fmtBytes = (n) => (n >= 1024 ** 3 ? (n / 1024 ** 3).toFixed(1) + " GB" : Math.max(1, Math.round(n / 1024 ** 2)) + " MB");
async function loadXferState() {
  const out = $("#xfer-state");
  try { xfer.st = await api("/api/transfer", { background: true }); } catch (err) { out.textContent = err.message; return; }
  const p = xfer.st.pending;
  out.textContent = p ? t("Er staat een geïmporteerde database klaar ({n} spots). Start Spotvervanger opnieuw om hem te gebruiken.", { n: fmtNum(p.spots) }) : "";
}
async function openTransfer(mode) {
  xfer.mode = mode;
  xfer.confirm = null;
  xfer.idFile = null;
  $("#transfer-body").innerHTML = `<p class="muted">${esc(t("Laden…"))}</p>`;
  $("#transfer").classList.remove("hidden");
  await refreshTransfer(true);
}
function closeTransfer() {
  $("#transfer").classList.add("hidden");
  clearTimeout(xfer.timer);
  if (xfer.upload) { xfer.upload.abort(); xfer.upload = null; }
  xfer.mode = "";
  if (!$("#settings").classList.contains("hidden")) loadXferState();
}
async function refreshTransfer(full = false) {
  clearTimeout(xfer.timer);
  if (!xfer.mode) return;
  try { xfer.st = await api("/api/transfer", { background: true }); } catch (err) {
    if (xfer.waiting) {  // Spotvervanger start opnieuw: even weg. Daarna laadt de pagina zichzelf opnieuw.
      xfer.timer = setTimeout(() => refreshTransfer(), 1500);
      return;
    }
    $("#transfer-body").innerHTML = `<p class="err-text">${esc(err.message)}</p>`;
    return;
  }
  const job = xfer.st.job, running = job && job.state === "running";
  if (full || !running || !$("#xfer-progress")) renderTransfer();
  else renderXferProgress(job);
  if (running || xfer.waiting) xfer.timer = setTimeout(() => refreshTransfer(), xfer.waiting ? 1500 : 800);
}
function xferError(text) {
  const el = $("#xfer-err");
  if (!el) return toast(esc(text), "err", 10000);
  el.textContent = text;
  el.classList.toggle("hidden", !text);
}
function renderXferProgress(job) {
  const box = $("#xfer-progress");
  if (!box) return;
  box.classList.remove("hidden");
  $("#xfer-fill").style.width = Math.min(100, job.pct || 0) + "%";
  $("#xfer-phase").textContent = job.phase || "";
}
const xferBar = (hidden = true) => `<div id="xfer-progress" class="desc-panel ${hidden ? "hidden" : ""}"><div class="desc-bar"><span id="xfer-fill"></span></div>
  <p id="xfer-phase" class="desc-state"></p></div>`;
const pwFields = (id, note) => `<div class="row2"><label>${esc(t("Wachtwoord"))} <input id="${id}1" type="password" autocomplete="new-password" maxlength="1024"></label>
  <label>${esc(t("Wachtwoord herhalen"))} <input id="${id}2" type="password" autocomplete="new-password" maxlength="1024"></label></div>
  <p class="hint">${esc(note)}</p>`;
function readPassword(id) {  // nieuw wachtwoord, twee keer ingevuld
  const a = $(`#${id}1`).value, b = $(`#${id}2`).value;
  if (a.length < 8) { xferError(t("Kies een wachtwoord van minstens {n} tekens", { n: 8 })); return null; }
  if (a !== b) { xferError(t("De twee wachtwoorden zijn niet gelijk")); return null; }
  return a;
}
function identityLine(idn) {
  return idn.exists
    ? (idn.name ? t("Je spotter-ID is {id}, met de naam {name}.", { id: idn.spotter_id, name: idn.name }) : t("Je spotter-ID is {id}.", { id: idn.spotter_id }))
    : t("Er is nog geen spotteridentiteit op dit apparaat. Die maakt Spotvervanger bij je eerste reactie of spot.");
}
function saveText(name, text) {  // een bestand uit de pagina zelf opslaan (downloaden)
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
function renderTransfer() {
  const st = xfer.st, job = st.job, mode = xfer.mode;
  const mine = job && ({ "db-export": ["export"], "db-import": ["check", "import"] }[mode] || []).includes(job.kind);
  const running = mine && job.state === "running", failed = mine && job.state === "error";
  const other = job && job.state === "running" && !mine;
  let h = "";
  if (mode === "db-export") {
    h += `<h2>${esc(t("Database exporteren"))}</h2>
      <p class="hint">${esc(t("Een bestand met je spots, ingetrokken spots, geblokkeerde afzenders, opgehaalde reacties en voorkeuren. Zonder de gegevens van je Usenet-server en je downloadprogramma: die vul je op het andere apparaat zelf in."))}</p>
      <label class="chk"><input type="checkbox" id="xe-history" ${xfer.exp.history ? "checked" : ""} ${running ? "disabled" : ""}> ${esc(t("Downloadgeschiedenis meenemen (wat je hebt verstuurd)"))}</label>
      <label class="chk"><input type="checkbox" id="xe-key" ${xfer.exp.key && st.identity.exists ? "checked" : ""} ${st.identity.exists && !running ? "" : "disabled"}> ${esc(t("Ook mijn spotteridentiteit meenemen (versleuteld met een wachtwoord)"))}</label>
      <div id="xe-pw" class="${xfer.exp.key && st.identity.exists && !running ? "" : "hidden"}">${pwFields("xe-pw", t("Minstens 8 tekens. Dit wachtwoord heb je nodig bij het importeren; zonder kan de identiteit niet meer worden gebruikt."))}</div>
      <p class="err-text hidden" id="xfer-err"></p>
      <div class="update-actions"><button type="button" class="btn primary" id="xe-go" ${running || other ? "disabled" : ""}>${esc(t("Exporteren"))}</button></div>
      ${xferBar(!running)}`;
    if (!running && st.export) {
      h += `<div class="xfer-done"><p>${esc(t("Klaar: {name} ({size})", { name: st.export.name, size: fmtBytes(st.export.size) }))}</p>
        <div class="update-actions"><a class="btn primary" href="/api/transfer/export/file" download>${esc(t("Downloaden"))}</a></div>
        <p class="hint">${esc(t("Zet het bestand op het andere apparaat en kies daar Database importeren. Het blijft tot morgen ook in de map data/transfer/export staan."))}</p></div>`;
    }
  } else if (mode === "db-import") {
    h += `<h2>${esc(t("Database importeren"))}</h2>
      <p class="sec-warn">${esc(t("Importeren vervangt de spotdatabase op dit apparaat door die uit het bestand. De instellingen van je Usenet-server en je downloadprogramma, het wachtwoord van de app en de zoekdatabase voor omschrijvingen blijven zoals ze zijn. Je spotteridentiteit ook, tenzij je die uit het bestand kiest."))}</p>`;
    const p = st.pending, c = st.checked;
    if (p) {
      h += `<p><b>${esc(t("Er staat een geïmporteerde database klaar ({n} spots).", { n: fmtNum(p.spots) }))}</b> `
        + esc(st.can_restart ? t("Spotvervanger start opnieuw…") : t("Sluit Spotvervanger en start hem opnieuw; dan wordt de nieuwe database gebruikt.")) + `</p>
        <div class="update-actions"><button type="button" class="btn small" id="xi-cancel">${esc(t("Annuleren"))}</button></div>`;
      xfer.waiting = st.can_restart;
    } else if (c && !running) {
      const n = c.counts || {};
      const parts = [t("{n} spots", { n: fmtNum(n.spots) }), t("{n} intrekkingen", { n: fmtNum(n.withdrawn) }),
        t("{n} geblokkeerde afzenders", { n: fmtNum(n.blocked) }), t("{n} reacties", { n: fmtNum(n.comments) })];
      if (c.history) parts.push(t("{n} verstuurde spots", { n: fmtNum(n.downloads) }));
      h += `<p>${esc(t("Export van {date} (Spotvervanger {v}):", { date: fmtFull(c.created), v: c.app_version || "?" }))} ${esc(parts.join(", "))}.</p>`;
      // Sinds 9.6.4 een vinkje: het adres komt uit het bestand, dus je neemt het alleen over als je het herkent
      if (!c.configured && c.server) h += `<label class="chk"><input type="checkbox" id="xi-server"> ${esc(t("Ook de Usenet-server uit het bestand instellen: {server}, poort {port}, {ssl}", { server: c.server, port: c.port || "?", ssl: c.ssl ? t("versleuteld") : t("niet versleuteld") }))}</label>
        <p class="hint">${esc(t("Vink dit alleen aan als dit het adres van je eigen provider is. Het ophalen sluit dan aan op de spots uit het bestand; vul daarna bij Instellingen je gebruikersnaam en wachtwoord in. Zonder vinkje stel je de server zelf in bij Instellingen, en loopt de app de geschiedenis daarna nog een keer na."))}</p>`;
      else if (!c.same_server) h += `<p class="sec-warn">${esc(t("Dit apparaat gebruikt een andere Usenet-server dan het apparaat van de export ({server}). Nieuwe spots worden gewoon opgehaald, maar de app loopt daarna de hele geschiedenis nog een keer na (spots die er al zijn, worden overgeslagen). Dat kan uren duren.", { server: c.server || "?" }))}</p>`;
      h += `<label class="chk"><input type="checkbox" id="xi-backup"> ${esc(t("Eerst een reservekopie van mijn huidige database maken (in de map data/backup)"))}</label>`;
      if (c.identity) {
        h += `<label class="chk"><input type="checkbox" id="xi-id"> ${esc(t("Ook de spotteridentiteit uit het bestand gebruiken (spotter-ID {id})", { id: c.identity_id || "?" }))}</label>
          <div id="xi-id-box" class="hidden"><label>${esc(t("Wachtwoord van het exportbestand"))} <input id="xi-pw" type="password" autocomplete="off" maxlength="1024"></label>`;
        if (c.current_id && c.current_id !== c.identity_id) {
          h += `<div class="sec-warn"><p>${esc(t("Je huidige spotteridentiteit (spotter-ID {id}) wordt dan vervangen. Exporteer die eerst als je hem wilt houden.", { id: c.current_id }))}</p>
            <label class="chk"><input type="checkbox" id="xi-replace"> ${esc(t("Ja, vervang mijn huidige spotteridentiteit"))}</label>
            <button type="button" class="btn small" data-xfer="id-export">${esc(t("Huidige identiteit eerst exporteren…"))}</button></div>`;
        }
        h += "</div>";
      }
      h += `<p class="err-text hidden" id="xfer-err"></p>
        <div class="update-actions"><button type="button" class="btn danger" id="xi-go">${esc(t("Database vervangen"))}</button>
        <button type="button" class="btn small" id="xi-cancel">${esc(t("Annuleren"))}</button></div>`;
    } else {
      h += `<p class="hint">${esc(t("Importeer alleen een exportbestand dat je zelf hebt gemaakt. De app neemt de spots en voorkeuren uit het bestand over zoals ze erin staan."))}</p>
        <label>${esc(t("Exportbestand (.zip)"))} <input type="file" id="xi-file" accept=".zip,application/zip" ${running || other ? "disabled" : ""}></label>
        <p class="err-text hidden" id="xfer-err"></p>
        <div class="update-actions"><button type="button" class="btn primary" id="xi-check" ${running || other ? "disabled" : ""}>${esc(t("Bestand controleren"))}</button>
        ${running ? `<button type="button" class="btn small" id="xi-cancel">${esc(t("Annuleren"))}</button>` : ""}</div>`;
    }
    h += xferBar(!running);
  } else if (mode === "id-export") {
    h += `<h2>${esc(t("Spotteridentiteit exporteren"))}</h2><p>${esc(identityLine(st.identity))}</p>
      <p class="hint">${esc(t("Het bestand bevat alleen je spotternaam, je spotter-ID en je sleutelpaar, plus je eigen spots van de afgelopen 5 dagen (zodat je die ook op het andere apparaat kunt intrekken). Geen gegevens van je Usenet-server of downloadprogramma en geen database."))}</p>
      <p class="sec-warn">${esc(t("Met dit bestand en het wachtwoord kan iemand onder jouw naam reageren en spots plaatsen. Bewaar het goed en geef het aan niemand."))}</p>`;
    if (st.identity.exists) {
      h += `${pwFields("ie-pw", t("Minstens 8 tekens. Zonder dit wachtwoord kan niemand het bestand gebruiken, jij ook niet."))}
        <p class="err-text hidden" id="xfer-err"></p>
        <div class="update-actions"><button type="button" class="btn primary" id="ie-go">${esc(t("Exporteren"))}</button></div>`;
    }
  } else if (mode === "id-import") {
    h += `<h2>${esc(t("Spotteridentiteit importeren"))}</h2><p>${esc(identityLine(st.identity))}</p>
      <label>${esc(t("Bestand met je spotteridentiteit (.json)"))} <input type="file" id="ii-file" accept=".json,application/json"></label>
      ${xfer.idFile ? `<p class="hint">${esc(t("Gekozen: {name}", { name: xfer.idFile.name }))}</p>` : ""}
      <label>${esc(t("Wachtwoord"))} <input id="ii-pw" type="password" autocomplete="off" maxlength="1024"></label>`;
    if (xfer.confirm) {
      h += `<div class="sec-warn"><p>${esc(t("Op dit apparaat staat al een andere spotteridentiteit (spotter-ID {current}). Die wordt vervangen door {new}.", { current: xfer.confirm.current, new: xfer.confirm.new }))} ${esc(t("Exporteer je huidige identiteit eerst als je hem wilt houden."))}</p>
        <label class="chk"><input type="checkbox" id="ii-replace"> ${esc(t("Ja, vervang mijn huidige spotteridentiteit"))}</label>
        <button type="button" class="btn small" data-xfer="id-export">${esc(t("Huidige identiteit eerst exporteren…"))}</button></div>`;
    } else if (st.identity.exists) {
      h += `<p class="hint">${esc(t("Is het een andere identiteit dan die van dit apparaat, dan vraagt Spotvervanger eerst of je die wilt vervangen."))}</p>`;
    }
    h += `<p class="err-text hidden" id="xfer-err"></p>
      <div class="update-actions"><button type="button" class="btn primary" id="ii-go">${esc(t("Importeren"))}</button></div>`;
  }
  if (other) h += `<p class="hint">${esc(t("Er loopt al een export of import; wacht tot die klaar is"))}</p>`;
  $("#transfer-body").innerHTML = h;
  if (running) renderXferProgress(job);
  if (failed) xferError(job.error);
}
// Wachtwoordvelden tonen bij "ook mijn spotteridentiteit"
$("#transfer-body").addEventListener("change", (e) => {
  if (e.target.id === "xe-key") $("#xe-pw").classList.toggle("hidden", !e.target.checked);
  if (e.target.id === "xi-id") $("#xi-id-box").classList.toggle("hidden", !e.target.checked);
});
// Een bestand uploaden met voortgang (fetch kan dat niet laten zien)
function uploadFile(file, progress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    xfer.upload = x;
    x.open("POST", "/api/transfer/upload");
    x.setRequestHeader("X-CSRF-Token", auth.csrf);
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = (e) => { if (e.lengthComputable) progress(e.loaded / e.total); };
    x.onload = () => {
      let d = null;
      try { d = JSON.parse(x.responseText); } catch { /* leeg */ }
      xfer.upload = null;
      if (x.status === 401 && d?.auth) location.assign("/login");
      x.status < 300 ? resolve(d) : reject(new Error(d?.detail || t("Fout {status}", { status: x.status })));
    };
    x.onerror = () => { xfer.upload = null; reject(new Error(t("Uploaden mislukt"))); };
    x.onabort = () => { xfer.upload = null; reject(new Error(t("Geannuleerd"))); };
    x.send(file);
  });
}
$("#transfer-body").addEventListener("click", async (e) => {
  const id = e.target.id;
  if (!["xe-go", "xi-check", "xi-go", "xi-cancel", "ie-go", "ii-go"].includes(id)) return;
  xferError("");
  const b = e.target;
  if (id === "xe-go") {
    const body = { history: $("#xe-history").checked, password: "" };
    if ($("#xe-key").checked && (body.password = readPassword("xe-pw")) === null) return;
    xfer.exp = { history: body.history, key: !!body.password };  // zo blijft het staan tijdens het exporteren
    b.disabled = true;
    try { await api("/api/transfer/export", { method: "POST", body }); } catch (err) { b.disabled = false; return xferError(err.message); }
    return refreshTransfer(true);
  }
  if (id === "xi-check") {
    const f = $("#xi-file").files[0];
    if (!f) return xferError(t("Kies eerst een exportbestand"));
    b.disabled = true;
    const bar = $("#xfer-progress");
    bar.classList.remove("hidden");
    try {
      await refreshCsrf();
      await uploadFile(f, (p) => renderXferProgress({ pct: 100 * p, phase: t("Uploaden: {pct}%", { pct: Math.floor(100 * p) }) }));
    } catch (err) { b.disabled = false; bar.classList.add("hidden"); return xferError(err.message); }
    return refreshTransfer(true);
  }
  if (id === "xi-cancel") {
    if (xfer.upload) xfer.upload.abort();
    xfer.waiting = false;
    try { await api("/api/transfer/cancel", { method: "POST" }); } catch (err) { return xferError(err.message); }
    return refreshTransfer(true);
  }
  if (id === "xi-go") {
    const useId = !!$("#xi-id")?.checked;
    const body = { backup: $("#xi-backup").checked, identity: useId, password: "", replace: false, server: !!$("#xi-server")?.checked };
    if (useId) {
      body.password = $("#xi-pw").value;
      if (!body.password) return xferError(t("Vul het wachtwoord van het exportbestand in"));
      if ($("#xi-replace")) {
        if (!$("#xi-replace").checked) return xferError(t("Bevestig eerst dat je je huidige spotteridentiteit wilt vervangen"));
        body.replace = true;
      }
    }
    if (!b.dataset.sure) {  // eerst bevestigen: dit vervangt je database
      b.dataset.sure = "1";
      b.textContent = t("Zeker weten? Klik nogmaals");
      setTimeout(() => { if (b.dataset.sure) { delete b.dataset.sure; b.textContent = t("Database vervangen"); } }, 6000);
      return;
    }
    delete b.dataset.sure;
    b.disabled = true;
    b.textContent = t("Bezig…");
    try { await api("/api/transfer/import", { method: "POST", body }); } catch (err) {
      b.disabled = false;
      b.textContent = t("Database vervangen");
      return xferError(err.message);
    }
    return refreshTransfer(true);
  }
  if (id === "ie-go") {
    const password = readPassword("ie-pw");
    if (password === null) return;
    b.disabled = true;
    try {
      const r = await api("/api/transfer/identity/export", { method: "POST", body: { password } });
      saveText(r.name, r.content);
      toast(esc(t("Spotteridentiteit geëxporteerd: {name}", { name: r.name })), "ok", 8000);
      closeTransfer();
    } catch (err) { b.disabled = false; xferError(err.message); }
    return;
  }
  if (id === "ii-go") {
    const f = $("#ii-file").files[0], password = $("#ii-pw").value;
    if (f) {
      if (f.size > 2 * 1024 * 1024) return xferError(t("Dit is geen spotteridentiteit van Spotvervanger"));
      xfer.idFile = { name: f.name, text: await f.text() };
    }
    if (!xfer.idFile) return xferError(t("Kies eerst het bestand met je spotteridentiteit"));
    if (!password) return xferError(t("Vul het wachtwoord in"));
    const replace = !!$("#ii-replace")?.checked;
    if (xfer.confirm && !replace) return xferError(t("Bevestig eerst dat je je huidige spotteridentiteit wilt vervangen"));
    b.disabled = true;
    try {
      const r = await api("/api/transfer/identity/import", { method: "POST", body: { file: xfer.idFile.text, password, replace } });
      xfer.confirm = null;
      toast(esc(t("Spotteridentiteit geïmporteerd: spotter-ID {id}", { id: r.spotter_id })), "ok", 8000);
      closeTransfer();
    } catch (err) {
      b.disabled = false;
      if (err.data?.confirm) {  // er staat al een andere: eerst bevestigen
        xfer.confirm = { current: err.data.current, new: err.data.new };
        renderTransfer();
        $("#ii-pw").value = password;
        return;
      }
      xferError(err.message);
    }
  }
});
// Na een herstart: één keer melden dat de database is geïmporteerd (of dat het niet lukte)
function importedNotice(r) {
  if (!r || !r.at) return;
  const key = "spotapp-imported";
  try { if (localStorage.getItem(key) === String(r.at)) return; localStorage.setItem(key, String(r.at)); } catch { return; }
  if (r.ok) {
    toast(esc(t("Database geïmporteerd: {n} spots.", { n: fmtNum(r.spots) }))
      + (r.backup ? " " + esc(t("De vorige staat in {path}.", { path: r.backup })) : ""), "ok", 15000);
  } else {
    toast(esc(t("Importeren is niet gelukt: {err}. De vorige database is nog in gebruik.", { err: r.error || "?" })), "err", 0);
  }
}

// ---------- Versie en bijwerken (zie update.py) ----------
const upd = { loaded: "", info: null, down: false };
const LATER = "spotapp-update-later";  // "Later" geklikt bij deze versie
const later = () => { try { return localStorage.getItem(LATER) || ""; } catch { return ""; } };
function phaseText(u) {
  return u.phase === "download" ? t("Downloaden… {p}%", { p: u.progress })
    : u.phase === "test" ? t("Nieuwe versie testen…") : t("Opnieuw starten…");
}
function renderVersionButton(u) {
  if (!u || !u.version) return;
  if (!upd.loaded) upd.loaded = u.version;
  if (u.version !== upd.loaded) return location.reload();  // inmiddels draait er een andere versie
  const b = $("#btn-version"), fresh = u.available && u.available !== later();
  b.textContent = u.phase ? phaseText(u) : fresh ? t("Nieuwe versie {v}", { v: u.available }) : "v" + u.version;
  b.classList.toggle("new", !!(u.phase || fresh));
  const m = $("#btn-version-m");  // in het menu op een telefoon
  m.textContent = u.phase || fresh ? b.textContent : t("Versie {v}", { v: u.version });
  m.classList.toggle("primary", !!(u.phase || fresh));
  if (u.notice && !u.phase) showNotice(u.notice);
}

// Pop-up bij een belangrijke beveiligingsupdate of een grote nieuwe versie (alleen stabiele versies, nooit een
// bèta; zie update.py). Per pagina één keer; 'Later herinneren' (24 uur) en 'gezien' onthoudt de app zelf.
const noticeShown = new Set();
async function showNotice(n) {
  const key = n.kind + " " + n.target;
  if (noticeShown.has(key)) return;
  noticeShown.add(key);
  let info = null;
  try { info = await api("/api/update"); } catch { /* dan zonder knop om bij te werken */ }
  const sec = n.kind === "security", url = safeUrl(n.url), out = [];
  out.push(`<h2>${esc(sec ? t("Belangrijke beveiligingsupdate") : t("Nieuwe versie: Spotvervanger {v}", { v: n.target }))}</h2>`);
  out.push(`<p>${esc(sec ? t("Versie {v} lost een beveiligingsprobleem op. Werk Spotvervanger zo snel mogelijk bij.", { v: n.target })
    : t("Er is een grote nieuwe versie van Spotvervanger, met veel nieuwe functies."))}</p>`);
  const btns = [];
  if (info && info.can_install && info.latest && !info.phase) btns.push(`<button type="button" class="btn primary" data-notice-install>${esc(t("Nu bijwerken"))}</button>`);
  if (url) btns.push(`<a class="btn" href="${esc(url)}" target="_blank" rel="noopener" data-notice-link>${esc(sec ? t("Wat is er opgelost?") : t("Bekijk wat er nieuw is"))}</a>`);
  btns.push(`<button type="button" class="btn ghost" data-notice-later>${esc(sec ? t("Later herinneren") : t("Sluiten"))}</button>`);
  out.push(`<div class="update-actions">${btns.join("")}</div>`);
  if (info && !info.can_install && info.reason) out.push(`<p class="hint">${esc(info.reason)}</p>`);
  $("#notice-body").innerHTML = out.join("");
  $("#notice").dataset.kind = n.kind;
  $("#notice").classList.remove("hidden");
}
function closeNotice() {
  const box = $("#notice");
  if (box.classList.contains("hidden")) return;
  box.classList.add("hidden");
  api("/api/update/notice", { method: "POST", body: { kind: box.dataset.kind } }).catch(() => {});
}
$("#notice").addEventListener("click", async (e) => {
  if (e.target.closest("[data-notice-later], [data-close-notice]")) return closeNotice();
  if (e.target.closest("[data-notice-link]")) {  // grote versie: gezien; beveiliging: de pop-up blijft staan
    if ($("#notice").dataset.kind === "major") closeNotice();
    return;
  }
  if (e.target.closest("[data-notice-install]")) {
    closeNotice();
    await openUpdate();
    const b = $("#update-body [data-update-install]");
    if (b) runUpdate("/api/update/install", b);
  }
});
async function openUpdate(check = false) {
  $("#update").classList.remove("hidden");
  const body = $("#update-body");
  if (!upd.info) body.innerHTML = `<p class="muted">${esc(t("Laden…"))}</p>`;
  try {
    upd.info = await api(check ? "/api/update/check" : "/api/update", check ? { method: "POST" } : {});
  } catch (err) {
    body.innerHTML = `<p class="err-text">${esc(err.message)}</p>`;
    return;
  }
  renderUpdate();
}
function renderUpdate() {
  const i = upd.info, out = [];
  if (i.failed && i.failed.version) {
    out.push(`<p class="err-text">${esc(t("Bijwerken naar {v} is mislukt, je gebruikt weer {cur}.", { v: i.failed.version, cur: i.version }))}<br><span class="small">${esc(i.failed.error)}</span></p>`);
  }
  out.push(`<p>${esc(t("Je gebruikt Spotvervanger {v}.", { v: i.version }))}</p>`);
  if (i.phase) {
    out.push(`<p><b>${esc(phaseText(i))}</b></p><progress max="100" value="${i.phase === "download" ? i.progress : 100}"></progress>`);
    if (i.phase === "restart") out.push(`<p class="hint">${esc(t("De pagina laadt vanzelf opnieuw zodra de nieuwe versie draait."))}</p>`);
  } else if (i.latest) {
    const n = i.latest, url = safeUrl(n.url);
    const when = Date.parse(n.published || "");
    out.push(`<p><b>${esc(t("Nieuwe versie beschikbaar: {v}", { v: n.version }))}</b>${n.beta ? ` <span class="badge">${esc(t("bèta"))}</span>` : ""}<br>`
      + `<span class="muted">${esc(t("Downloadgrootte: {size}", { size: fmtSize(n.size) }))}`
      + `${when ? " · " + esc(t("uitgebracht {when}", { when: fmtAge(when / 1000) })) : ""}</span></p>`);
    const btns = [];
    if (url) btns.push(`<a class="btn small" href="${esc(url)}" target="_blank" rel="noopener">${esc(t("Release notes bekijken"))}</a>`);
    if (i.can_install) btns.push(`<button type="button" class="btn small primary" data-update-install>${esc(t("Nu bijwerken"))}</button>`);
    btns.push(`<button type="button" class="btn small" data-update-later>${esc(t("Later"))}</button>`);
    out.push(`<div class="update-actions">${btns.join("")}</div>`);
    if (!i.can_install) out.push(`<p class="hint">${esc(i.reason)}</p>`);
  } else {
    out.push(`<p>${esc(i.checked ? t("Dit is de nieuwste versie.") : t("Nog niet gecontroleerd."))}</p>`);
  }
  if (i.error) out.push(`<p class="err-text">${esc(i.error)}</p>`);
  if (!i.phase) {
    out.push(`<div class="update-actions"><button type="button" class="btn small" data-update-check>${esc(t("Nu controleren"))}</button>`
      + (i.checked ? ` <span class="muted small">${esc(t("Laatst gecontroleerd: {when}", { when: fmtAge(i.checked) }))}</span>` : "") + `</div>`);
    if (i.previous) {
      out.push(`<p class="hint">${esc(t("Werkt deze versie niet goed? Dan kun je terug naar {v}.", { v: i.previous }))} `
        + `<button type="button" class="btn small" data-update-rollback>${esc(t("Terug naar {v}", { v: i.previous }))}</button></p>`);
    }
  }
  $("#update-body").innerHTML = out.join("");
}
$("#btn-version").onclick = () => openUpdate();
$("#update-body").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.matches("[data-update-check]")) {
    b.disabled = true;
    b.textContent = t("Controleren…");
    openUpdate(true);
  } else if (b.matches("[data-update-later]")) {
    try { localStorage.setItem(LATER, upd.info.latest.version); } catch { /* dan blijft de melding staan */ }
    $("#update").classList.add("hidden");
    renderVersionButton(state.status && state.status.update);
  } else if (b.matches("[data-update-install]")) {
    runUpdate("/api/update/install", b);
  } else if (b.matches("[data-update-rollback]")) {
    if (!b.dataset.sure) {  // eerst bevestigen
      b.dataset.sure = "1";
      b.textContent = t("Zeker weten? Klik nogmaals");
      b.classList.add("danger");
      return;
    }
    runUpdate("/api/update/rollback", b);
  }
});
// Installeren of terugzetten en de voortgang volgen. Daarna start de server opnieuw en laadt de pagina
// zichzelf opnieuw (ook als de nieuwe versie niet startte en de vorige terugkwam: die meldt waarom).
async function runUpdate(path, b) {
  b.disabled = true;
  try { upd.info = await api(path, { method: "POST" }); } catch (err) { b.disabled = false; return toastError(err); }
  renderUpdate();
  let down = false;
  for (const until = Date.now() + 5 * 60e3; Date.now() < until;) {
    await new Promise((r) => setTimeout(r, 1000));
    try {
      upd.info = await api("/api/update", { background: true });
    } catch (err) {
      if (err instanceof TypeError) down = true;  // server is even weg (herstart)
      continue;
    }
    if (down || upd.info.version !== upd.loaded) return location.reload();
    renderUpdate();
    if (!upd.info.phase) return;  // mislukt: de foutmelding staat in het venster
  }
}

// ---------- Start ----------
// Meteen typen in de zoekbalk, als je nog nergens anders bent begonnen. Niet op een telefoon of tablet: daar
// zou het toetsenbord meteen over de lijst schuiven.
function focusSearch() {
  if (matchMedia("(pointer: coarse)").matches && !matchMedia("(pointer: fine)").matches) return;
  if (document.activeElement === document.body && state.view === "list") $("#q").focus({ preventScroll: true });
}
// De melding bij het openen noemt alleen wat er echt nog ontbreekt (sinds 9.5): je Usenet-gegevens, en wat het
// gekozen downloadprogramma nodig heeft. Wie NZBGet of een map kiest, krijgt niets over SABnzbd te lezen.
let welcomeToast = null;  // gaat weg zodra je de instellingen opslaat (dan klopt hij niet meer)
function welcome() {
  const c = state.status?.configured;
  if (!c || (c.nntp && c.download)) return;
  // Onder Windows hoef je geen eigen SABnzbd te hebben (sinds 10.0): de app kan hem zelf ophalen
  const what = dlFolder() ? t("de map voor je NZB-bestanden") : dlClient() === "nzbget" ? t("het adres van NZBGet")
    : state.status.sab_embed ? t("de API-key van SABnzbd (of kies bij Downloadprogramma de ingebouwde SABnzbd)")
      : t("de API-key van SABnzbd");
  const msg = !c.nntp && !c.download ? t("Welkom! Vul eerst je Usenet-gegevens en {what} in.", { what })
    : !c.nntp ? t("Welkom! Vul eerst je Usenet-gegevens in.")
      : t("Versturen werkt nog niet: vul eerst {what} in.", { what });
  welcomeToast = toast(esc(msg) + ` <a href="#" data-open-settings>${esc(t("Instellingen openen"))}</a>`, "", 15000);
}
(async function init() {
  renderSortHeads();
  applyCols();
  focusSearch();  // in het Nederlands staat de pagina er al (de server laat i18n-wait dan weg)
  const status = api("/api/status");  // taal, status en lijst tegelijk ophalen
  status.catch(() => {});  // een fout komt via loadStatus
  booted = loadLanguage().then(() => {
    document.body.classList.remove("i18n-wait");
    if (cols.drag) applyCols();  // de streepjes nog eens, nu met vertaalde tekst
    focusSearch();
    return loadStatus(status);
  }).catch(toastError);
  await loadList().catch(toastError);
  await booted;
  welcome();
  listsNotice();
  loadQueue();
  // De status elke 3 seconden en de wachtrij elke 10, maar alleen zolang het tabblad te zien is (sinds 9.6b2):
  // een tabblad op de achtergrond of een telefoon in je zak vraagt niets op. Kom je terug, dan meteen weer.
  // Sinds 10.0 wacht elke rondvraag op het antwoord op de vorige (zie round).
  const poll = () => loadStatus(null, true)
    .then(() => { if (upd.down) location.reload(); })  // de server was even weg (opnieuw gestart)
    .catch((err) => { if (err instanceof TypeError) upd.down = true; });
  setInterval(() => { if (!document.hidden) round("status", poll); }, 3000);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    round("status", poll, true);
    round("queue", loadQueue, true);
    if (state.view === "downloads") round("downloads", loadDownloads, true);
  });
  api("/api/update", { background: true }).then((i) => {  // net bijgewerkt, of is het mislukt? (één keer per sessie melden)
    const once = (key) => {
      try { if (sessionStorage.getItem(key)) return false; sessionStorage.setItem(key, "1"); } catch { /* leeg */ }
      return true;
    };
    if (i.failed && i.failed.version && once("spotapp-update-failed-" + i.failed.version)) {
      toast(esc(t("Bijwerken naar {v} is mislukt, je gebruikt weer {cur}.", { v: i.failed.version, cur: i.version }))
        + ` <a href="#" data-open-update>${esc(t("Meer weten"))}</a>`, "err", 15000);
    } else if (i.updated_from && once("spotapp-updated-" + i.version)) {
      toast(esc(t("Bijgewerkt naar {v}.", { v: i.version })), "ok", 8000);
    }
  }).catch(() => {});
  setInterval(() => { if (!document.hidden) round("queue", loadQueue); }, 10000);
  setInterval(() => { if (!document.hidden && state.view === "downloads") round("downloads", loadDownloads); }, 3000);
})();
