"use strict";

const systemHistory = [];
let systemTimer, skillInventory;
let systemReading = false, systemProcesses = [], systemSort = { key: "cpu", descending: true };
const workspaceBytes = (bytes) => bytes >= 2 ** 30 ? `${(bytes / 2 ** 30).toFixed(1)} GB` : `${Math.round(bytes / 2 ** 20)} MB`;

function workspaceTab(name) {
  clearTimeout(systemTimer);
  if (name === "system") { loadSystem(); loadGithub(); systemToolsOpen(); }
  if (name === "setup") { loadSkillInventory(); loadAiFound(); }   /* AI agents (moved from the Skills page, 2026-12-08) + Check for AI (24-aifind.js) */
  if (name === "brain") loadBrain();
}
renderDetailState("loading");

/* the top bar (Mila look, 2026-12-04): "4 December" over "Friday · 2:47 AM", and a greeting on the right */
function workspaceClock() {
  const now = new Date(), h = now.getHours();
  $("workspace-time").textContent = now.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  $("workspace-date").textContent = now.toLocaleDateString("en-GB", { day: "numeric", month: "long" });
  $("workspace-day").textContent = now.toLocaleDateString("en-GB", { weekday: "long" });
  $("mgreet").textContent = h < 5 ? "Up late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}
workspaceClock();
setInterval(workspaceClock, 15000);

/* the last ~100 s of a metric, stretched across the card (a line + a soft Sanad Blue fill under it) */
function systemSparkline(key) {
  const vals = systemHistory.map((sample) => sample[key]).filter(Number.isFinite);
  if (vals.length < 2) return "";
  const step = 156 / (vals.length - 1);
  const pts = vals.map((v, i) => `${(i * step).toFixed(1)},${(29 - Math.max(0, Math.min(100, v)) * .27).toFixed(1)}`).join(" ");
  return `<svg class="system-trend" viewBox="0 0 156 30" preserveAspectRatio="none" aria-hidden="true"><polygon points="0,30 ${pts} 156,30"/><polyline points="${pts}"/></svg>`;
}
const systemTone = (value, warn, bad) => !Number.isFinite(value) ? "" : value >= bad ? "bad" : value >= warn ? "warn" : "";

function renderSystemProcesses() {
  const box = $("system-processes");
  const cols = [["name", "App"], ["cpu", "CPU"], ["memory", "RAM"]];
  const showAll = $("sys-show-protected").checked;
  const list = systemProcesses.filter((a) => showAll || !a.protected);
  if (!list.length) { detailMessage(box, "No apps reported."); return; }
  let table = box.querySelector("table");
  if (!table) {
    box.innerHTML = `<table><thead><tr>${cols.map(([key, label]) => `<th scope="col"><button type="button" data-sort="${key}">${label}<span aria-hidden="true"></span></button></th>`).join("")}<th scope="col"><span class="sys-sr">Actions</span></th></tr></thead><tbody></tbody></table>`;
    table = box.querySelector("table");
    table.tHead.onclick = (e) => {
      const button = e.target.closest("[data-sort]");
      if (!button) return;
      const key = button.dataset.sort;
      systemSort = { key, descending: key === systemSort.key ? !systemSort.descending : key !== "name" };
      renderSystemProcesses();
    };
    table.tBodies[0].onclick = systemAppAction;
  }
  const { key, descending } = systemSort;
  for (const button of $$("[data-sort]", table.tHead)) {
    const active = button.dataset.sort === key;
    button.closest("th").setAttribute("aria-sort", active ? descending ? "descending" : "ascending" : "none");
    button.querySelector("span").textContent = active ? (descending ? " ↓" : " ↑") : "";
  }
  const rows = list.slice().sort((a, b) => (descending ? -1 : 1) *
    (key === "name" ? a.name.localeCompare(b.name) : a[key] - b[key]));
  table.tBodies[0].innerHTML = rows.map((a) => {
    const n = esc(a.key);
    const acts = a.protected ? '<span class="muted sys-lock">Protected</span>' :
      `<button class="b sm ghost" type="button" data-app="${n}" data-do="${a.low ? "normal" : "lower"}" title="${a.low ? "Give it normal CPU priority again" : "Let other apps (your game) get the CPU first"}">${a.low ? "Normal priority" : "Low priority"}</button>` +
      `<button class="b sm danger" type="button" data-app="${n}" data-do="end" data-label="${esc(a.name)}">End task</button>`;
    return `<tr${a.low ? ' class="sys-low"' : ""}><th scope="row" dir="auto">${esc(a.name)}${a.count > 1 ? ` <small class="muted">×${a.count}</small>` : ""}${a.low ? ' <small class="sys-tag">low</small>' : ""}</th>` +
      `<td>${esc(a.cpu)}%</td><td>${workspaceBytes(a.memory)}</td><td class="sys-acts">${acts}</td></tr>`;
  }).join("");
}

async function systemAppAction(e) {
  const b = e.target.closest("[data-app]");
  if (!b) return;
  const name = b.dataset.app, act = b.dataset.do;
  if (act === "end" && !await confirmDialog(`Unsaved work in ${b.dataset.label} is lost.`,
    { title: `End ${b.dataset.label}?`, ok: "End task", danger: true })) return;
  b.disabled = true;
  try {
    const r = await api("POST", "/api/admin/system/app", { name, do: act });
    toast(r.text, r.ok ? "ok" : "err");
    clearTimeout(systemTimer);
    if (!systemReading) loadSystem();
  } catch (err) { toast(err.message, "err"); }
  finally { b.disabled = false; }
}
$("sys-show-protected").onchange = renderSystemProcesses;

/* ---------- "Why is it slow?" (pctools.diagnose: rules from the live numbers, no AI) */
$("sys-why").onclick = async () => {
  const out = $("sys-why-out"), b = $("sys-why");
  b.disabled = true;
  out.innerHTML = '<p class="muted">Checking…</p>';
  try {
    const r = await api("GET", "/api/admin/system/why");
    if (!r.findings.length) { out.innerHTML = `<p class="sys-fine">✓ ${esc(r.text)}</p>`; return; }
    out.innerHTML = r.findings.map((f) => {
      let fix = "";
      if (f.fix === "end" || f.fix === "lower") {
        fix = `<button class="b sm${f.fix === "end" ? " danger" : ""}" type="button" data-app="${esc(f.app)}" data-do="${f.fix}" data-label="${esc(f.name)}">` +
          (f.fix === "end" ? "End " + esc(f.name) : "Lower " + esc(f.name) + "’s priority") + "</button>";
      }
      if (f.fix === "clean") {
        fix = '<button class="b sm" type="button" data-jump="sys-clean-card">Free up space</button>' +
          `<button class="b sm ghost" type="button" data-jump="sys-big-card" data-drive="${esc(f.drive || "")}">Find big files</button>`;
      }
      return `<div class="sys-finding ${esc(f.level)}"><p dir="auto">${esc(f.text)}</p>${fix ? `<div class="row">${fix}</div>` : ""}</div>`;
    }).join("");
  } catch (err) { detailMessage(out, "Couldn’t check: " + err.message); }
  finally { b.disabled = false; }
};
$("sys-why-out").onclick = (e) => {
  const j = e.target.closest("[data-jump]");
  if (!j) { systemAppAction(e); return; }
  $(j.dataset.jump).scrollIntoView({ behavior: "smooth", block: "start" });
  if (j.dataset.jump === "sys-big-card" && j.dataset.drive) { $("sys-big-drive").value = j.dataset.drive; scanBig(j.dataset.drive); }
};

/* ---------- Free up space (sizes first; Clean asks) */
let junkLoaded = false;
async function loadJunk() {
  const box = $("sys-junk");
  detailMessage(box, "Measuring…");
  try { renderJunk(await api("GET", "/api/admin/system/junk")); junkLoaded = true; }
  catch (err) { detailMessage(box, "Couldn’t measure: " + err.message, loadJunk); }
}
function renderJunk(j) {
  const rows = j.items.map((i) => `<div class="workspace-entry sys-row"><div><b>${esc(i.label)}</b>` +
    `<span>${i.bytes ? workspaceBytes(i.bytes) + (i.count ? ` · ${i.count} item${i.count === 1 ? "" : "s"}` : "") : "Empty"}</span></div>` +
    (i.bytes ? `<button class="b sm" type="button" data-clean="${esc(i.id)}" data-size="${workspaceBytes(i.bytes)}" data-label="${esc(i.label)}">Clean</button>` : "") + "</div>").join("");
  $("sys-junk").innerHTML = rows + (j.total
    ? `<div class="row sys-junk-all"><button class="b primary" type="button" data-clean="all" data-size="${workspaceBytes(j.total)}" data-label="all of it">Clean all (${workspaceBytes(j.total)})</button></div>`
    : '<p class="sys-fine">✓ Nothing to clean.</p>');
}
$("sys-junk").onclick = async (e) => {
  const b = e.target.closest("[data-clean]");
  if (!b) return;
  if (!await confirmDialog(`Deletes ${b.dataset.label} for good (${b.dataset.size}). This can’t be undone.`,
    { title: `Free ${b.dataset.size}?`, ok: "Clean", danger: true })) return;
  $$("[data-clean]", $("sys-junk")).forEach((x) => { x.disabled = true; });
  try {
    const r = await api("POST", "/api/admin/system/clean", { what: b.dataset.clean });
    toast(r.text, "ok");
    renderJunk(r.junk);
  } catch (err) { toast(err.message, "err"); loadJunk(); }
};
$("sys-junk-scan").onclick = loadJunk;

/* ---------- Big files (shows only; Show = Explorer with the file selected) */
const bigTrail = [];
function bigDrives(disks) {
  const sel = $("sys-big-drive"), had = sel.value;
  const opts = disks.filter((d) => !d.phone).map((d) => d.path).concat(["~\\Downloads", "~\\Desktop", "~\\Videos", "~\\Documents"]);
  if (sel.options.length === opts.length) return;
  sel.innerHTML = opts.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
  if (had && opts.indexOf(had) >= 0) sel.value = had;
}
const bigName = (p) => p.split(/[\\/]/).filter(Boolean).pop() || p;
async function scanBig(path, keepTrail) {
  const box = $("sys-big"), b = $("sys-big-scan");
  if (!keepTrail) bigTrail.length = 0;
  b.disabled = true;
  box.innerHTML = `<p class="muted">Scanning ${esc(path)}… (up to 20 s on a big drive)</p>`;
  try {
    const r = await api("GET", "/api/admin/system/big?path=" + encodeURIComponent(path), null, { timeout: 60000 });
    if (!r.ok) { detailMessage(box, r.text); return; }
    bigTrail.push(r.root);
    const back = bigTrail.length > 1 ? '<button class="b sm ghost" type="button" data-bigback>← Back</button> ' : "";
    const folders = r.folders.map((f) => `<div class="workspace-entry sys-row"><div><button class="sys-link" type="button" data-bigdir="${esc(f.path)}" title="Look inside">${esc(bigName(f.path))}</button>` +
      `<span>${workspaceBytes(f.bytes)}</span></div><button class="b sm ghost" type="button" data-reveal="${esc(f.path)}">Show</button></div>`).join("");
    const files = r.files.map((f) => `<div class="workspace-entry sys-row"><div><b dir="auto">${esc(bigName(f.path))}</b>` +
      `<span>${workspaceBytes(f.bytes)} · <small dir="auto">${esc(f.path)}</small></span></div><button class="b sm ghost" type="button" data-reveal="${esc(f.path)}">Show</button></div>`).join("");
    box.innerHTML = `<p class="sub">${back}<b dir="auto">${esc(r.root)}</b>${r.partial ? " · stopped early: sizes are at least this big" : ""}</p>` +
      `<div class="workspace-split"><div><h3>Folders</h3>${folders || '<p class="muted">No folders.</p>'}</div>` +
      `<div><h3>Files</h3>${files || '<p class="muted">No files.</p>'}</div></div>`;
  } catch (err) { detailMessage(box, "Couldn’t scan: " + err.message); }
  finally { b.disabled = false; }
}
$("sys-big-scan").onclick = () => scanBig($("sys-big-drive").value);
$("sys-big").onclick = (e) => {
  const dir = e.target.closest("[data-bigdir]"), rev = e.target.closest("[data-reveal]"), back = e.target.closest("[data-bigback]");
  if (dir) scanBig(dir.dataset.bigdir, true);
  else if (back) { bigTrail.pop(); scanBig(bigTrail.pop(), true); }
  else if (rev) run(api("POST", "/api/admin/system/reveal", { path: rev.dataset.reveal }));
};

/* ---------- Alerts on the phone panel (settings.pc_alerts, pctools.Alerts) */
function renderPcAlerts() {
  const a = Object.assign({ enabled: true, temp_c: 85, ram_percent: 90, ram_minutes: 2, disk_free_gb: 10 },
    (cfg && cfg.settings && cfg.settings.pc_alerts) || {});
  $("sys-al-on").checked = !!a.enabled;
  $("sys-al-temp").value = a.temp_c; $("sys-al-ram").value = a.ram_percent;
  $("sys-al-ramm").value = a.ram_minutes; $("sys-al-disk").value = a.disk_free_gb;
  $$(".sys-al-fields input").forEach((i) => { i.disabled = !a.enabled; });
}
$("sys-al-on").onchange = () => {
  const on = $("sys-al-on").checked;
  saveSettings({ pc_alerts: { enabled: on } }, true);
  $$(".sys-al-fields input").forEach((i) => { i.disabled = !on; });
};
for (const [id, k] of [["sys-al-temp", "temp_c"], ["sys-al-ram", "ram_percent"], ["sys-al-ramm", "ram_minutes"], ["sys-al-disk", "disk_free_gb"]]) {
  $(id).onchange = () => {
    const el = $(id), v = Math.round(Number(el.value));
    if (!Number.isFinite(v) || v < +el.min || v > +el.max) { toast(`Use a number from ${el.min} to ${el.max}.`, "err"); renderPcAlerts(); return; }
    saveSettings({ pc_alerts: { [k]: v } });
  };
}

function systemToolsOpen() {
  renderPcAlerts();
  if (!junkLoaded) loadJunk();
}

async function loadSystem() {
  if (tab !== "system" || systemReading) return;
  if (!wsOk && wsEver) { systemTimer = setTimeout(loadSystem, 2500); return; }
  systemReading = true;
  try {
    const s = await api("GET", "/api/admin/system");
    if (tab !== "system") return;
    if (systemHistory[systemHistory.length - 1]?.ts !== s.ts) systemHistory.push(s);
    if (systemHistory.length > 40) systemHistory.shift();
    const diskBytes = s.disks.reduce((acc, disk) => [acc[0] + disk.used, acc[1] + disk.total], [0, 0]);
    const temp = (n) => Number.isFinite(n) ? n + "°C" : "—";
    const temperatures = [s.gpu_temp, s.cpu_temp].filter(Number.isFinite);
    const stats = [["CPU", s.cpu, "%", s.cores ? `${s.cores} cores · ${s.threads} threads` : "Processor", "cpu", 80, 95],
      ["RAM", s.ram, "%", `${s.ram_used} of ${s.ram_total} GB`, "ram", 80, 95],
      ["GPU", s.gpu, "%", s.gpu_name || "GPU metrics unavailable", "gpu", 85, 98],
      ["Temperature", temperatures.length ? Math.max(...temperatures) : null, "°C", `GPU ${temp(s.gpu_temp)} · CPU ${temp(s.cpu_temp)}`, "", 80, 90],
      ["Disk space", diskBytes[1] ? Math.round(100 * diskBytes[0] / diskBytes[1]) : null, "%",
        diskBytes[1] ? `${workspaceBytes(diskBytes[0])} of ${workspaceBytes(diskBytes[1])}` : "No drives reported", "", 80, 95]];
    $("system-metrics").innerHTML = stats.map(([label, value, unit, detail, key, warn, bad]) => {
      const tone = systemTone(value, warn, bad), number = Number.isFinite(value) ? `${value}<small>${unit}</small>` : "—";
      return `<article class="workspace-card system-metric ${tone}"><h2>${label}</h2><strong>${number}</strong><p dir="auto">${esc(detail)}${tone ? " · High" : ""}</p>${key ? systemSparkline(key) : ""}</article>`;
    }).join("");
    systemProcesses = s.apps || [];
    renderSystemProcesses();
    bigDrives(s.disks);
    $("system-drives").innerHTML = s.disks.map((d) => {               // free space first (user, 2026-12-04); the phone over USB too
      const free = d.free != null ? d.free : d.total - d.used;
      return `<div class="workspace-entry${d.phone ? " drive-phone" : ""}"><b>${esc(d.path)}</b>` +
        `<span><strong class="drive-free${d.percent >= 90 ? " low" : ""}">${workspaceBytes(free)} free</strong> of ${workspaceBytes(d.total)} · ${esc(d.format)}</span>` +
        `<progress max="100" value="${d.percent}" aria-label="${esc(d.path)}: ${Math.round(d.percent)}% used"></progress></div>`;
    }).join("") || '<p class="muted">No drives reported.</p>';
    $("system-status").textContent = `Updated ${hhmmss(s.ts)} · PC uptime ${dur(s.ts - s.boot_time)}`;
  } catch (e) {
    detailMessage($("system-status"), "Couldn’t refresh system data.", loadSystem);
    if (!systemHistory.length) for (const id of ["system-metrics", "system-processes", "system-drives"]) detailMessage($(id), "Data unavailable.");
  } finally {
    systemReading = false;
  }
  if (tab === "system") {
    clearTimeout(systemTimer);
    systemTimer = setTimeout(loadSystem, 2500);
  }
}

$("workspace-agents").onclick = async e => {
  const b = e.target.closest("[data-agent]");
  if (!b || !await confirmDialog("Add this integration to the agent’s settings for your Windows account?", { ok: "Connect" })) return;
  b.disabled = true;
  try { toast((await api("POST", "/api/admin/agents/" + b.dataset.agent + "/" + b.dataset.kind, {})).text, "ok"); }
  catch (err) { toast(err.message, "err"); } finally { b.disabled = false; }
};

function renderWorkspaceTools() {
  if (!skillInventory) return;
  $("workspace-agents").innerHTML = (skillInventory.agents || []).map(a =>
    `<div class="workspace-entry"><b>${esc(a.name)}</b><span>${a.installed ? esc(a.support) : "Not detected on this PC"}</span>` +
    (a.installed ? `<small>Hooks: ${esc(a.hooks)}<br>MCP: ${esc(a.mcp)}</small><div class="row"><button class="b sm" data-agent="${esc(a.id)}" data-kind="hooks">Connect activity</button>` +
      (a.can_mcp ? `<button class="b sm" data-agent="${esc(a.id)}" data-kind="mcp">Add Sanad MCP</button>` : "") + "</div>" : "") + "</div>").join("");
}

async function loadSkillInventory() {
  skillInventory = null;
  if (!$("workspace-agents").children.length) detailMessage($("workspace-agents"), "Checking installed agents…");
  try {
    skillInventory = await api("GET", "/api/admin/skills");
    renderWorkspaceTools();
  } catch (e) {
    detailMessage($("workspace-agents"), "Couldn’t check the agents.", loadSkillInventory);
  }
}

