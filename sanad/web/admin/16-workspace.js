"use strict";

const systemHistory = [];
let systemTimer, skillInventory;
let systemReading = false, systemProcesses = [], systemSort = { key: "cpu", descending: true };
const workspaceBytes = (bytes) => bytes >= 2 ** 30 ? `${(bytes / 2 ** 30).toFixed(1)} GB` : `${Math.round(bytes / 2 ** 20)} MB`;

function workspaceTab(name) {
  clearTimeout(systemTimer);
  if (name === "system") { loadSystem(); loadGithub(); }
  if (name === "skills") loadSkillInventory();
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
  const cols = [["name", "Process"], ["cpu", "CPU"], ["memory", "RAM"]];
  if (!systemProcesses.length) { detailMessage(box, "No processes reported."); return; }
  let table = box.querySelector("table");
  if (!table) {
    box.innerHTML = `<table><thead><tr>${cols.map(([key, label]) => `<th scope="col"><button type="button" data-sort="${key}">${label}<span aria-hidden="true"></span></button></th>`).join("")}</tr></thead><tbody></tbody></table>`;
    table = box.querySelector("table");
    table.tHead.onclick = (e) => {
      const button = e.target.closest("[data-sort]");
      if (!button) return;
      const key = button.dataset.sort;
      systemSort = { key, descending: key === systemSort.key ? !systemSort.descending : key !== "name" };
      renderSystemProcesses();
    };
  }
  const { key, descending } = systemSort;
  for (const button of $$("[data-sort]", table.tHead)) {
    const active = button.dataset.sort === key;
    button.closest("th").setAttribute("aria-sort", active ? descending ? "descending" : "ascending" : "none");
    button.querySelector("span").textContent = active ? (descending ? " ↓" : " ↑") : "";
  }
  const rows = systemProcesses.slice().sort((a, b) => (descending ? -1 : 1) *
    (key === "name" ? a.name.localeCompare(b.name) : a[key] - b[key]));
  table.tBodies[0].innerHTML = rows.map((p) => `<tr><th scope="row" dir="auto" title="PID ${esc(p.pid)}">${esc(p.name)}</th>
    <td>${esc(p.cpu)}%</td><td>${workspaceBytes(p.memory)}</td></tr>`).join("");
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
    systemProcesses = s.processes;
    renderSystemProcesses();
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
  const query = $("workspace-skill-search").value.toLowerCase().trim();
  const match = (...values) => values.join(" ").toLowerCase().includes(query);
  $("workspace-mcp").innerHTML = skillInventory.mcp.filter((s) => match(s.name, s.transport, s.note))
    .map((s) => `<div class="workspace-entry"><b dir="auto">${esc(s.name)}</b><span dir="auto">${esc(s.transport)} · ${esc(s.note)}</span></div>`).join("")
    || `<p class="muted">${query ? "No matching MCP servers." : "No project MCP servers configured."}</p>`;
  $("workspace-project-skills").innerHTML = skillInventory.project_skills.filter((s) => match(s.name, s.description))
    .map((s) => `<div class="workspace-entry"><b dir="auto">${esc(s.name)}</b><span dir="auto">${esc(s.description)}</span></div>`).join("")
    || `<p class="muted">${query ? "No matching project skills." : "No project skills found."}</p>`;
  const matches = skillInventory.tools.filter((tool) => [tool.name, tool.group, tool.description, ...tool.examples].join(" ").toLowerCase().includes(query));
  $("workspace-tools").innerHTML = matches.map((tool) => `<details class="workspace-entry"><summary><b>${esc(tool.name.replaceAll("_", " "))}</b><span>${esc(tool.group)}</span></summary><p>${esc(tool.description)}</p><ul>${tool.examples.map((phrase) => `<li>“${esc(phrase)}”</li>`).join("")}</ul></details>`).join("") || '<p class="muted">No matching tools.</p>';
}
$("workspace-skill-search").oninput = renderWorkspaceTools;

async function loadSkillInventory() {
  skillInventory = null;
  for (const id of ["workspace-mcp", "workspace-project-skills", "workspace-tools"]) detailMessage($(id), "Loading skills…");
  try {
    skillInventory = await api("GET", "/api/admin/skills");
    renderWorkspaceTools();
  } catch (e) {
    for (const id of ["workspace-mcp", "workspace-project-skills", "workspace-tools"]) detailMessage($(id), "Couldn’t load the inventory.", loadSkillInventory);
  }
}

