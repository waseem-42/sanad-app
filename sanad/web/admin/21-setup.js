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
  let act = "";
  if (s.action && !s.done) {
    act += s.action.input
      ? `<input class="setup-in" type="password" autocomplete="off" spellcheck="false" placeholder="${esc(s.action.input)}" aria-label="${esc(s.action.label)}" data-for="${esc(s.action.do)}">`
      : "";
    act += `<button class="b sm primary" type="button" data-do="${esc(s.action.do)}">${esc(s.action.label)}</button>`;
  }
  if (s.go) act += `<a class="b sm" href="#${esc(s.go)}">Open ${esc(TITLES[s.go] || s.go)}</a>`;
  if (!s.required && !s.done) act += `<button class="b sm" type="button" data-do="${s.skipped ? "unskip" : "skip"}" data-id="${esc(s.id)}">${s.skipped ? "Undo skip" : "Skip"}</button>`;
  return `<article class="card setup-step${s.done ? " done" : ""}" id="su-${esc(s.id)}">
    <h2><span class="dotc ${state}" aria-hidden="true"></span>${esc(s.title)}<span class="pill right ${state}"><i></i>${label}</span></h2>
    <p class="muted">${esc(s.text)}</p>${s.warn ? `<p class="setup-warn" role="alert">${esc(s.warn)}</p>` : ""}${how}
    ${act ? `<div class="row setup-act">${act}</div>` : ""}</article>`;
}

function renderSetup(r) {
  const focus = document.activeElement && document.activeElement.classList.contains("setup-in");
  if (focus) return;                      /* typing a key: don't redraw under the cursor */
  $("su-required").innerHTML = r.steps.filter((s) => s.required).map(suStep).join("");
  $("su-optional").innerHTML = r.steps.filter((s) => !s.required).map(suStep).join("");
  const pct = r.required ? Math.round(100 * r.required_done / r.required) : 100;
  $("su-bar").style.width = pct + "%";
  setPill("su-pill", r.complete ? "ok" : "warn", r.complete ? "Ready" : `${r.required_done} of ${r.required} done`);
  $("su-lead").textContent = r.complete
    ? "Sanad is ready. The optional steps below add more; do them any time."
    : "Each step shows if it's done. Press its button, or follow the steps under it. This page updates by itself.";
  $("su-finish").hidden = !r.complete || r.done;
  const u = r.update || {};
  $("su-ver").textContent = u.installed ? `Version ${u.version}` : "Running from source";
  $("su-update").hidden = !u.installed;
  $$("#tab-setup [data-do]").forEach((b) => { b.onclick = () => setupDo(b.dataset.do, b); });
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
  if (what === "finish") { show("overview"); }
  suBusy = true; btn.disabled = true;
  try {
    const r = await api("POST", "/api/admin/setup/" + what, body);
    toast(r.text || "Done", "ok");
  } catch (e) { toast(e.message, "err"); }
  suBusy = false; btn.disabled = false;
  if (tab === "setup") loadSetup();
}

async function loadSetup() {
  clearTimeout(suTimer);
  try { renderSetup(await api("GET", "/api/admin/setup")); }
  catch (e) { $("su-lead").textContent = "Couldn't read the setup state: " + e.message; }
  if (tab === "setup") suTimer = setTimeout(loadSetup, 4000);
}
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
