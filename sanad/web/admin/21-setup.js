"use strict";
/* Sanad admin page: Home → Setup (2026-12-05, user: "make sure when anyone uses the exe he can set up the app with
   every aspect they need"). The checklist comes from /api/admin/setup (hub/setup_guide.py): each step's state, what
   to do, and a button (POST /api/admin/setup/<do>) or a link to the page that does it. Polls every 4 s while open, so
   plugging the phone in or accepting a prompt ticks the step by itself. Also the update bar (hub/updates.py): an
   installed copy shows "Sanad X is out · Update now" on every page. */
let suTimer = null, suBusy = false;

async function setupWanted() {
  try {
    const r = await api("GET", "/api/admin/setup");
    return !r.done && !r.complete;
  } catch (e) { return false; }
}

function suStep(s) {
  const state = s.done ? "ok" : s.skipped ? "" : s.required ? "warn" : "";
  const label = s.done ? "Done" : s.skipped ? "Skipped" : s.required ? "To do" : "Optional";
  const how = s.done || !s.how.length ? "" : `<ol class="setup-how">${s.how.map((h) => `<li>${esc(h)}</li>`).join("")}</ol>`;
  /* links to open (Sanad Pocket's, moved here from the Files page 2026-12-07): shown even when the step is done */
  const links = (s.links || []).length ? `<div class="sh-links">${s.links.map((l) => `<div class="sh-link"><span class="muted">${esc(l.label)}</span>` +
    `<code>${esc(l.url)}</code><button class="b sm" data-copy="${esc(l.url)}" type="button">Copy</button></div>`).join("")}</div>` : "";
  let act = "";
  if (s.action && !s.done) {
    act += s.action.input
      ? `<input class="setup-in" type="password" autocomplete="off" spellcheck="false" placeholder="${esc(s.action.input)}" aria-label="${esc(s.action.label)}" data-for="${esc(s.action.do)}">`
      : "";
    act += `<button class="b sm primary" type="button" data-do="${esc(s.action.do)}">${esc(s.action.label)}</button>`;
  }
  if (s.apk) act += `<a class="b sm" href="/pocket.apk" download>Download Sanad Pocket APK</a>`;
  if (s.go) act += `<a class="b sm" href="#${esc(s.go)}">Open ${esc(TITLES[s.go] || s.go)}</a>`;
  if (!s.required && !s.done) act += `<button class="b sm" type="button" data-do="${s.skipped ? "unskip" : "skip"}" data-id="${esc(s.id)}">${s.skipped ? "Undo skip" : "Skip"}</button>`;
  return `<article class="card setup-step${s.done ? " done" : ""}" id="su-${esc(s.id)}">
    <h2><span class="dotc ${state}" aria-hidden="true"></span>${esc(s.title)}<span class="pill right ${state}"><i></i>${label}</span></h2>
    <p class="muted">${esc(s.text)}</p>${s.warn ? `<p class="setup-warn" role="alert">${esc(s.warn)}</p>` : ""}${how}${links}
    ${act ? `<div class="row setup-act">${act}</div>` : ""}</article>`;
}

function renderSetup(r) {
  const focus = document.activeElement && document.activeElement.classList.contains("setup-in");
  if (focus) return;                      /* typing a key: don't redraw under the cursor */
  $("su-required").innerHTML = r.steps.filter((s) => s.required).map(suStep).join("");
  const opened = $$("#su-optional details[open]").map((el) => el.dataset.group);
  $("su-optional").innerHTML = ["Voice assistant (Jarvis)", "Extras"].map((group) =>
    `<details class="setup-group" data-group="${esc(group)}"${opened.includes(group) ? " open" : ""}>
      <summary>${esc(group)} <span class="muted">Optional</span></summary>
      ${r.steps.filter((s) => s.group === group).map(suStep).join("")}</details>`).join("");
  $("su-path").innerHTML = r.steps.filter((s) => s.required).map((s, i) =>
    `<li class="${s.done ? "done" : ""}"${r.next && r.next.id === s.id ? ' aria-current="step"' : ""}>
      <a href="#su-${esc(s.id)}"><span>${s.done ? "✓" : i + 1}</span>${esc(s.short || s.title)}</a></li>`).join("");
  $$("#su-path a").forEach((link) => { link.onclick = (event) => {
    event.preventDefault();
    const card = $(link.getAttribute("href").slice(1));
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
  }; });
  const pct = r.required ? Math.round(100 * r.required_done / r.required) : 100;
  $("su-bar").style.width = pct + "%";
  const remote = r.mode === "remote";
  /* how Sanad is used (setup_guide.mode): asked until chosen; switching back and forth is always allowed */
  $$("#su-mode [data-mode]").forEach((b) => {
    const on = !!r.mode_chosen && b.dataset.mode === r.mode;
    b.setAttribute("aria-pressed", String(on));
    b.classList.toggle("primary", on);
    b.onclick = () => { b.dataset.id = b.dataset.mode; setupDo("mode", b); };
  });
  $("su-mode").classList.toggle("ask", !r.mode_chosen);
  $("su-req-h").textContent = remote ? "Control this PC from your laptop" : "Your first button";
  setPill("su-pill", r.complete ? "ok" : "warn", r.complete ? (remote ? "Remote ready" : "Panel ready") : "Let's get started");
  $("su-lead").textContent = r.complete
    ? (remote ? "Your laptop can control this PC. Add Tailscale to reach it from anywhere, and extras below."
      : "Your phone panel is ready. Add Jarvis or extras any time below.")
    : (remote ? "Set a password, let your devices in, then open the link on your laptop. No phone needed. This page updates by itself."
      : "Connect the phone, open the panel, then try a button. AI is optional. This page updates by itself.");
  const next = r.next;
  $("su-next").hidden = !next;
  $("su-next-label").textContent = next ? `${next.required ? "Next" : "Optional next"}: ${next.title}` : "You're ready";
  $("su-next").onclick = () => {
    if (!next) return;
    const card = $("su-" + next.id);
    const group = card && card.closest("details");
    if (group) group.open = true;
    if (next.action && !next.action.input) setupDo(next.action.do, $("su-next"));
    else if (card) { card.scrollIntoView({ behavior: "smooth", block: "start" }); const input = card.querySelector("input"); if (input) input.focus(); }
  };
  $("su-finish").hidden = !r.complete || r.done;
  const u = r.update || {};
  $("su-ver").textContent = u.installed ? `Version ${u.version}` : "Running from source";
  $("su-update").hidden = !u.installed;
  $$("#tab-setup [data-do]").forEach((b) => { b.onclick = () => setupDo(b.dataset.do, b); });
  $$("#tab-setup [data-copy]").forEach((b) => { b.onclick = () => drvCopy(b.dataset.copy, b); });
}

async function setupDo(what, btn) {
  if (suBusy) return;
  const body = { id: btn.dataset.id || "" };
  if (what === "groq_key") {
    const input = document.querySelector('#tab-setup .setup-in[data-for="groq_key"]');
    body.key = input ? input.value.trim() : "";
    if (!body.key) { toast("Paste your Groq key first (it starts with gsk_).", "err"); if (input) input.focus(); return; }
    if (input) input.value = "";
  }
  suBusy = true; btn.disabled = true;
  btn.setAttribute("aria-busy", "true");
  let ok = false;
  try {
    const r = await api("POST", "/api/admin/setup/" + what, body);
    toast(r.text || "Done", "ok");
    ok = true;
  } catch (e) { toast(e.message, "err"); }
  suBusy = false; btn.disabled = false;
  btn.removeAttribute("aria-busy");
  if (what === "finish" && ok) { show("overview"); return; }   /* only leave Setup once the hub has accepted it */
  if (tab === "setup") loadSetup();
}

let suLoaded = false;
async function loadSetup() {
  clearTimeout(suTimer);
  const lead = $("su-lead");
  if (!suLoaded) { setPill("su-pill", "", "Checking…"); $("su-next-label").textContent = "Finding your next step…"; }
  try {
    renderSetup(await api("GET", "/api/admin/setup"));
    suLoaded = true;
    lead.classList.remove("err");
  } catch (e) {
    /* offline or an error: say so, keep the last good checklist on screen, and try again by itself (every 4 s) */
    lead.textContent = (e.kind === "offline" ? "The hub is offline. " : "Couldn't read the setup state. ") + e.message + " Trying again…";
    lead.classList.add("err");
    setPill("su-pill", "bad", e.kind === "offline" ? "Hub offline" : "Can't check");
    $("su-next-label").textContent = suLoaded ? "Showing the last state" : "Waiting for the hub…";
  }
  /* a hidden window doesn't poll; it checks again the moment it is shown (visibilitychange below) */
  if (tab === "setup" && !document.hidden) suTimer = setTimeout(loadSetup, 4000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && tab === "setup") loadSetup(); });
$("su-recheck").onclick = loadSetup;
$("su-finish").onclick = () => setupDo("finish", $("su-finish"));
$("su-update").onclick = async () => {
  $("su-update").disabled = true;
  try {
    const u = await api("GET", "/api/admin/update?check=1");
    toast(u.available ? `Sanad ${u.latest} is out.` : u.error || `Up to date (version ${u.version}).`, u.error ? "err" : "ok");
    showUpdate(u);
  } catch (e) { toast(e.message, "err"); }
  $("su-update").disabled = false;
};

/* ---------------------------------------------------------------- the update bar (installed copies) */
function showUpdate(u) {
  let later = "";
  try { later = localStorage.getItem("sanad.updateLater") || ""; } catch (e) { /* storage off */ }
  const bar = $("updbar");
  bar.hidden = !(u && u.available && !u.installing && later !== u.latest);
  if (bar.hidden) return;
  $("updbar-t").textContent = `Sanad ${u.latest} is out (you have ${u.version}).`;
  $("updbar-notes").href = u.page || "https://github.com/waseem-42/sanad-app/releases/latest";
  $("updbar-go").onclick = () => armed($("updbar-go"), "Sure? Sanad restarts", async () => {
    try {
      const r = await api("POST", "/api/admin/update/install");
      toast(r.text, "ok");
      bar.hidden = true;
    } catch (e) { toast(e.message, "err"); }
  });
  $("updbar-x").onclick = () => {
    try { localStorage.setItem("sanad.updateLater", u.latest); } catch (e) { /* storage off */ }
    bar.hidden = true;
  };
}
async function updateBar() {
  try { showUpdate(await api("GET", "/api/admin/update")); } catch (e) { /* hub busy: next time */ }
  setTimeout(updateBar, 30 * 60 * 1000);
}
