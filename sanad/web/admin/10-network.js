"use strict";
/* Sanad admin page, part 10 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ network (router device blocking) */
let net = null, st = null, netBusy = false, netRead = null, netSavedUser = null;
try { $("net-offline").checked = localStorage.getItem("sanad-net-offline") === "1"; } catch (e) {}
/* three sections on one page (devices / sites / ports), one shown at a time; the router login card covers the first two */
let netSec = "devices";
try { netSec = localStorage.getItem("sanad-net-sec") || "devices"; } catch (e) {}
function netSection(s) {
  if (["devices", "sites", "ports"].indexOf(s) < 0) s = "devices";
  netSec = s; $("tab-network").dataset.sec = s;
  seg("net-sec", s, netSection);
  $$("button", $("net-sec")).forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === s ? "true" : "false"));
  $("net-state").hidden = true;
  try { localStorage.setItem("sanad-net-sec", s); } catch (e) {}
  if (tab === "network") s === "ports" ? loadPorts() : netLoadRouter(s);
}
/* a dead hub makes fetch throw "Failed to fetch": say what is really wrong */
async function netFetch(url, opts) {
  try { return await fetch(url, opts); } catch (e) { throw new Error(HUB_DOWN); }
}
async function netApi(cmd, body) {
  if (cmd === "login") body.address = $("net-address").value.trim();
  const r = await netFetch("/api/admin/router/" + cmd, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (r.status === 401 && j.login) netHideRouterLists();
  if (!r.ok) throw new Error(j.text || r.statusText || "Request failed");
  return j;
}
$("net-address").oninput = () => { $("net-address").dataset.edited = "1"; };
$("net-address-save").onclick = async function () {
  this.disabled = true;
  try {
    const j = await netApi("address", { address: $("net-address").value });
    $("net-address").value = j.address;
    delete $("net-address").dataset.edited;
    await netLoadRouter(netSec);
    toast("Router address saved", "ok");
  } catch (e) { toast(e.message, "err"); }
  finally { this.disabled = false; }
};
function netHideRouterLists() {
  net = st = null;
  $("net-main").hidden = $("st-main").hidden = $("net-who").hidden = true;
  $("net-list").textContent = $("st-list").textContent = "";
  $("ns-devices").textContent = $("ns-sites").textContent = "";
  clearTimeout(netTrafficRetry); netTrafficRetry = 0; netTrafficRetried = false;
  stSetForce(""); $("st-msg").textContent = "";
}
function netShowLogin(savedUser, forceForm) {
  netHideRouterLists(); netSavedUser = savedUser || null;
  const quick = !!netSavedUser && !forceForm;
  $("net-login").hidden = false; $("net-pass").value = "";
  $("net-quick").hidden = !quick; $("net-form").hidden = quick;
  $("net-quick-user").textContent = netSavedUser || "";
  $("net-quick-msg").textContent = $("net-err").textContent = "";
}
function netState(message, retry) {
  $("net-state").hidden = !message; $("net-state-text").textContent = message;
  $("net-retry").hidden = !retry;
}
function netEndRead() {
  netRead = null;
  $("net-refresh").disabled = $("st-refresh").disabled = false;
}
function netStartAction() {
  netEndRead(); netBusy = true;
}
function netFinishAction() {
  netBusy = false;
  if (tab === "network") netLoadRouter(netSec, true);
}
const loadNet = (quiet) => netLoadRouter("devices", quiet);
const loadSites = (quiet) => netLoadRouter("sites", quiet);
async function netLoadRouter(section, quiet) {
  if (section !== netSec || section === "ports" || netBusy || (netRead && netRead.section === section)) return;
  if (section === "devices" && netEditing()) return;
  netEndRead();
  const read = netRead = { section }, devices = section === "devices";
  const refresh = $(devices ? "net-refresh" : "st-refresh");
  const current = () => netRead === read && netSec === section;
  refresh.disabled = true;
  if (!(devices ? net : st) && $("net-login").hidden) netState("Checking the router…");
  try {
    const url = "/api/admin/" + (devices ? "router" : "sites");
    let r = await netFetch(url, { cache: "no-store" });
    if (!current()) return;
    if (r.status === 401) {    // The first 401 clears the hub session. The next response includes the saved login.
      netHideRouterLists(); netState("Router session ended. Checking for a saved login…");
      r = await netFetch(url, { cache: "no-store" });
    }
    const j = await r.json().catch(() => ({}));
    if (!current()) return;
    if (r.status === 401 || j.logged_in === false) {
      if (j.address && document.activeElement !== $("net-address") && !$("net-address").dataset.edited) $("net-address").value = j.address;
      if ($("net-login").hidden || netSavedUser !== (j.saved_user || null)) netShowLogin(j.saved_user);
    } else {
      if (!r.ok || j.logged_in !== true) throw new Error(j.text || r.statusText || "Couldn't read the router.");
      $("net-login").hidden = true; $("net-who").hidden = false;
      if (devices) { net = j; $("net-main").hidden = false; renderNet(); }
      else { st = j; $("st-main").hidden = false; renderSites(); }
    }
    netState("");
  } catch (e) {
    if (!current()) return;
    if (devices ? net : st) {
      const w = $(devices ? "net-warn" : "st-warn");
      w.hidden = false; w.textContent = e.message + " Showing the last list.";
      netState("Couldn’t refresh the router’s list. Showing the last update.", true);
    } else netState(e.message, true);
    if (!quiet) toast(e.message, "err");
  } finally {
    if (netRead === read) netEndRead();
  }
}
const netEditing = () => !!$("net-list").querySelector(".nrename, .arm");
setInterval(() => {
  if (tab === "network" && !document.hidden && ((netSec === "devices" && net && !netEditing()) || (netSec === "sites" && st))) netLoadRouter(netSec, true);
}, 30000);
$("net-retry").onclick = () => netLoadRouter(netSec);

let netTrafficRetry = 0, netTrafficRetried = false;
const mbps = (v) => v >= 100 ? Math.round(v) : v >= 10 ? v.toFixed(1) : v.toFixed(2);
const netSignal = (dbm) => dbm >= -55 ? ["ok", "strong"] : dbm >= -67 ? ["ok", "good"] : dbm >= -75 ? ["warn", "fair"] : ["bad", "weak"];
const netCanBlock = () => net.filter.enabled && net.filter.blacklist;
function netOpenDetails(id) {
  return new Set($$("details[open]", $(id)).map((d) => d.dataset.key));
}
function renderNet() {
  const g = net.groups, cap = net.capacity;
  $("net-online").textContent = $("ns-devices").textContent = g.filter((x) => x.online).length;
  $("net-blocked").textContent = g.filter((x) => x.status === "blocked" || x.status === "partial").length;
  $("net-cap").innerHTML = ["2.4G", "5G"].map((b) => `<span title="${b}" class="${cap.used[b] >= cap.max ? "full" : cap.used[b] >= cap.max - 1 ? "near" : ""}">${cap.used[b]}<small>/${cap.max}</small></span>`).join(" · ");
  const t = net.traffic;
  if (t && t.bands) {
    clearTimeout(netTrafficRetry); netTrafficRetry = 0; netTrafficRetried = false;
    const sum = (k) => Object.keys(t.bands).reduce((a, b) => a + t.bands[b][k], 0);
    $("net-traffic").innerHTML = `↓ ${mbps(sum("down"))} <small>↑ ${mbps(sum("up"))} Mbps</small>`;
    $("net-traffic-sub").textContent = ["2.4G", "5G"].filter((b) => t.bands[b]).map((b) => `${b} ↓${mbps(t.bands[b].down)} ↑${mbps(t.bands[b].up)}`).join(" · ") + ` · last ${t.seconds} s`;
  } else {
    $("net-traffic").textContent = "—";
    $("net-traffic-sub").textContent = netTrafficRetried ? "Traffic data unavailable" : "Measuring…";
    if (!netTrafficRetry && !netTrafficRetried) netTrafficRetry = setTimeout(() => {
      netTrafficRetry = 0;
      if (tab === "network" && netSec === "devices" && net && !netBusy && !netEditing() && !document.hidden) {
        netTrafficRetried = true; loadNet(true);
      }
    }, 6000);
  }
  const w = $("net-warn");
  w.hidden = netCanBlock();
  w.textContent = !net.filter.enabled
    ? "The router’s Wi-Fi MAC filter is off. Turn it on in the router before changing device blocks."
    : "The router’s Wi-Fi MAC filter uses an allowlist. Switch it to Blacklist in the router before changing device blocks.";
  const open = netOpenDetails("net-list");
  $("net-list").innerHTML = g.map((x, i) => netRow(x, i, open.has(x.key))).join("");
  netFilterDevices();
}
function netFilterDevices() {
  if (!net) return;
  const query = $("net-query").value.trim().toLowerCase(), showOff = $("net-offline").checked;
  const normalizeMac = (s) => s.toLowerCase().replace(/[:-]/g, "");
  const macQuery = normalizeMac(query);
  let offline = 0, visible = 0;
  net.groups.forEach((x, i) => {
    const hiddenOffline = !x.online && x.status !== "blocked" && x.status !== "partial";
    const match = !query || [x.name, ...x.hosts].some((s) => s.toLowerCase().includes(query)) ||
      x.macs.some((m) => (m.ip || "").includes(query) || (macQuery && normalizeMac(m.mac).includes(macQuery)));
    const show = match && (showOff || !hiddenOffline);
    $("net-list").children[i].hidden = !show;
    if (match && hiddenOffline) offline++;
    if (show) visible++;
  });
  $("net-off-n").textContent = !showOff && offline ? ` (${offline})` : "";
  const empty = $("net-empty");
  empty.hidden = !!visible;
  empty.textContent = !net.groups.length ? "The router lists no devices." : offline && !showOff
    ? "Turn on Show offline to see matching devices." : "No devices match your search.";
}
function netRow(x, i, expanded) {
  const live = x.macs.filter((m) => m.online);
  const bands = [...new Set(live.map((m) => m.band).filter(Boolean))].join(" · ");
  const ips = [...new Set(live.map((m) => m.ip).filter(Boolean))].join(", ");
  const sub = [];
  if (x.named && x.hosts.length && !(x.hosts.length === 1 && x.hosts[0] === x.name)) sub.push(esc(x.hosts.join(", ")));
  if (bands) sub.push(esc(bands));
  if (ips) sub.push(esc(ips));
  const use = [];
  if (x.online && x.usage) use.push(`<span class="nuse">Using now ↓ ${mbps(x.usage.down)} ↑ ${mbps(x.usage.up)} Mbps</span>`);
  if (x.online && x.link) {
    const l = x.link, rate = Math.max(l.rx || 0, l.tx || 0);
    if (rate) use.push(`<span title="Wi-Fi link speed now (receive ${l.rx} / send ${l.tx} Mbps, ${esc(l.mode)}). The most it can move, not what it uses.">Link ${rate} Mbps</span>`);
    if (l.rssi != null) { const s = netSignal(l.rssi); use.push(`<span class="nsig ${s[0]}" title="${l.rssi} dBm">Signal ${s[1]}</span>`); }
  }
  const listed = x.status === "blocked" || x.status === "partial";
  const tags = (x.online ? '<span class="ntag on">Online</span>' : '<span class="ntag off">Offline</span>') +
    (listed && !netCanBlock() ? '<span class="ntag off">On filter list</span>' : x.status === "blocked" ? '<span class="ntag blk">Blocked</span>' : x.status === "partial" ? '<span class="ntag part">Partly blocked</span>' : "");
  let acts;
  if (x.status === "wired") acts = '<span class="dim" style="font-size:0.75rem">Wired</span>';
  else {
    const disabled = netCanBlock() ? "" : " disabled";
    acts = (x.status === "open" || x.status === "partial" ? `<button class="b danger" data-net="block" data-i="${i}"${disabled}>${x.status === "open" ? "Block" : "Finish block"}</button>` : "") +
      (x.status !== "open" ? `<button class="b okb" data-net="unblock" data-i="${i}"${disabled}>Unblock</button>` : "");
  }
  const macs = x.macs.map((m) => `<tr><td>${esc(m.mac)}${m.ip ? `<br>${esc(m.ip)}` : ""}</td><td>${esc(m.band || "—")}</td><td>${m.online ? "online" : "offline"}</td><td>${m.wired ? "" : m.blocked.length ? "listed on " + esc(m.blocked.join(" + ")) : "—"}</td></tr>`).join("");
  return `<div class="nrow${x.status === "blocked" ? " blk" : ""}">
    <div class="nm"><span class="t" dir="auto">${esc(x.named ? x.name : "Unnamed device")}</span>${tags}<button class="b icon sm" data-net="rename" data-i="${i}" title="Name this device" aria-label="Name this device">✎</button></div>
    <div class="acts">${acts}</div>
    <div class="sub nlink" dir="auto">${sub.concat(use).join(" · ")}</div>
    <details data-key="${esc(x.key)}"${expanded ? " open" : ""}><summary>Addresses (${x.macs.length})</summary><table>${macs}</table></details></div>`;
}
$("net-list").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-net]");
  if (!b || netBusy || !net) return;
  const editor = $("net-list").querySelector(".nrename input");
  if (editor) { editor.focus(); return; }
  const x = net.groups[+b.dataset.i], act = b.dataset.net;
  netEndRead();
  if (act === "rename") return netRename(b.closest(".nrow"), x);
  if (!netCanBlock()) return;
  if (act === "block") {    // the router keeps 8 addresses per network; say so before trying
    const cap = net.capacity, need = { "2.4G": 0, "5G": 0 };
    x.macs.filter((m) => !m.wired).forEach((m) => Object.keys(need).forEach((band) => { if (m.blocked.indexOf(band) < 0) need[band]++; }));
    const full = Object.keys(need).filter((band) => cap.used[band] + need[band] > cap.max);
    if (full.length) return toast("The block list is too full for this device: " + full.map((band) => `${band} needs ${need[band]}, ${Math.max(0, cap.max - cap.used[band])} left`).join("; ") + ". Unblock another device first.", "err");
  }
  const go = async () => {
    netStartAction(); b.disabled = true;
    const label = b.textContent;
    b.textContent = act === "block" ? "Blocking…" : "Unblocking…";
    const macs = x.macs.filter((m) => !m.wired).map((m) => m.mac);
    try { const r = await netApi(act, { macs, label: x.hosts[0] || (x.named ? x.name : ""), name: x.named ? x.name : "" }); toast(r.text, "ok"); }
    catch (err) { toast(err.message, "err"); }
    b.disabled = false; b.textContent = label; netFinishAction();
  };
  if (act === "block") armed(b, "Confirm block?", go); else go();
});
function netRename(row, x) {
  const f = document.createElement("form"); f.className = "nrename";
  f.innerHTML = '<input maxlength="40" dir="auto" aria-label="Device name" placeholder="Device name"><button class="b sm primary" type="submit">Save</button><button class="b sm" type="button">Cancel</button>';
  const inp = f.querySelector("input"), sub = row.querySelector(".sub");
  const close = () => { f.replaceWith(sub); row.querySelector('[data-net="rename"]').focus(); };
  inp.value = x.named ? x.name : "";
  sub.replaceWith(f); inp.focus(); inp.select();
  f.querySelector("button[type=button]").onclick = close;
  inp.onkeydown = (e) => { if (e.key === "Escape" && !netBusy) close(); };
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (netBusy) return;
    netStartAction();
    Array.from(f.elements).forEach((el) => { el.disabled = true; });
    try { await netApi("rename", { macs: x.macs.map((m) => m.mac), name: inp.value }); close(); toast("Name saved.", "ok"); }
    catch (err) { toast(err.message, "err"); }
    Array.from(f.elements).forEach((el) => { el.disabled = false; });
    netFinishAction();
  };
}
$("net-form").onsubmit = async (e) => {
  e.preventDefault();
  if (netBusy) return;
  netStartAction();
  const btn = $("net-go"); btn.disabled = true; $("net-err").textContent = "Logging in…";
  try {
    const r = await netApi("login", { user: $("net-user").value.trim(), password: $("net-pass").value, remember: $("net-remember").checked });
    $("net-pass").value = "";
    if (r.ok) { $("net-err").textContent = ""; $("net-login").hidden = true; if (r.saved) toast("Password saved on this PC.", "ok"); }
    else if (r.locked_seconds > 0) $("net-err").textContent = `Router locked login. Try again in ${r.locked_seconds} s.`;
    else $("net-err").textContent = "Wrong user name or password" + (/^\d+$/.test(r.attempts || "") && +r.attempts > 0 ? ` (try ${r.attempts} of 5).` : ".");
  } catch (err) { $("net-err").textContent = err.message; }
  $("net-pass").value = ""; btn.disabled = false; netFinishAction();
};
$("net-quick-go").onclick = async () => {
  if (netBusy) return;
  netStartAction();
  const btn = $("net-quick-go"); btn.disabled = true; $("net-quick-msg").textContent = "Logging in…";
  try {
    const r = await netApi("login", { saved: true });
    if (r.ok) { $("net-quick-msg").textContent = ""; $("net-login").hidden = true; }
    else if (r.locked_seconds > 0) $("net-quick-msg").textContent = `Router locked login. Try again in ${r.locked_seconds} s.`;
    else if (r.saved_rejected) { netShowLogin(null); $("net-err").textContent = "The router refused the saved password (it was deleted). Type the current one."; }
    else netShowLogin(null);
  } catch (err) { $("net-quick-msg").textContent = err.message; }
  btn.disabled = false; netFinishAction();
};
$("net-other").onclick = (e) => { e.preventDefault(); if (!netBusy) { netShowLogin(netSavedUser, true); $("net-pass").focus(); } };
$("net-forget").onclick = async (e) => {
  e.preventDefault();
  if (netBusy) return;
  netStartAction();
  try { const r = await netApi("forget"); netShowLogin(null); toast(r.text, "ok"); }
  catch (err) { toast(err.message, "err"); }
  netFinishAction();
};
$("net-refresh").onclick = () => loadNet();
$("net-logout").onclick = async () => {
  if (netBusy) return;
  netStartAction(); $("net-logout").disabled = true;
  try { const r = await netApi("logout"); netHideRouterLists(); toast(r.text, "ok"); }
  catch (err) { toast(err.message, "err"); }
  $("net-logout").disabled = false; netFinishAction();
};
$("net-query").oninput = netFilterDevices;
$("net-offline").onchange = (e) => { try { localStorage.setItem("sanad-net-offline", e.target.checked ? "1" : "0"); } catch (x) {} netFilterDevices(); };

/* ================================================================ open ports (UPnP) */
let pf = null, pfBusy = false, pfRead = null, pfProto = "TCP";
const protoLabel = (p) => p === "BOTH" ? "TCP + UDP" : p;
const portsText = (r) => r.start === r.end ? String(r.start) : `${r.start}-${r.end}`;
async function copyText(text) {
  try { await logCopy(text); toast("Copied " + text, "ok"); }
  catch (e) { toast("Couldn't copy. Select the address to copy it manually.", "err"); }
}
function pfSetProto(p) { pfProto = p; seg("pf-proto", p, (v) => { pfProto = v; }); }
pfSetProto("TCP");
async function loadPorts(quiet) {
  if (netSec !== "ports" || pfBusy || pfRead || $("pf-list").querySelector(".arm")) return;
  const read = pfRead = {};
  $("pf-refresh").disabled = true;
  if (!pf) $("pf-list").innerHTML = '<div class="empty">Checking the router…</div>';
  try {
    const data = await api("GET", "/api/admin/ports");
    if (pfRead !== read) return;
    pf = data;
    renderPorts();
  } catch (e) {
    if (pfRead !== read) return;
    $("pf-err").hidden = false; $("pf-err").textContent = e.message + (pf ? " Showing the last check." : "");
    if (!pf) $("pf-list").innerHTML = '<div class="empty">Couldn’t load port rules. Press Refresh to try again.</div>';
    if (!quiet) toast(e.message, "err");
  } finally {
    if (pfRead === read) { pfRead = null; $("pf-refresh").disabled = false; }
  }
}
const pfTest = {};
setInterval(() => { if (tab === "network" && !document.hidden) loadPorts(true); }, 30000);
function pfStartAction() {
  pfBusy = true; pfRead = null;
  $("pf-go").disabled = $("pf-refresh").disabled = true;
}
function pfFinishAction() {
  pfBusy = false;
  $("pf-go").disabled = !pf.upnp; $("pf-refresh").disabled = false;
  if (tab === "network") loadPorts(true);
}
function pfWhy(r) {    // one plain sentence: what state the rule is in and what to do next → [class, text]
  const t = pfTest[r.id], tested = t && t.ip === pf.public_ip;
  if (!r.enabled) return ["", "Closed on the router. Friends can't connect; switch it on to open it again."];
  if (!pf.upnp) return ["warn", "Can't check the router right now (see the message above)."];
  if (r.taken.length) return ["bad", "The router sends this port to a different address or port. Check the conflicting forward, or use a different port."];
  if (r.mapped !== r.entries) return ["warn", "Not on the router yet. Sanad adds it again by itself within 5 minutes; press Refresh to check."];
  if (r.fw_blocked) return ["bad", "A Windows Firewall rule blocks traffic for this port rule. Press “Allow in firewall” to check for a fix."];
  if (!r.firewall) return ["warn", "Windows Firewall has no matching allow rule for part or all of this forward. Press “Allow in firewall”."];
  if (r.on_pc && !r.listening.length) return ["warn", "Start the server on this PC. Then check the connection."];
  if (tested && !t.ok) return ["warn", `Nothing answered on TCP ${r.start} from your home network (${ago(t.at)}).`];
  if (tested) return ["ok", `TCP ${r.start} answered from your home network (${ago(t.at)}). Ask a friend to check from outside.`];
  if (r.proto === "UDP") return ["ok", "The router forward is set. Ask a friend to test the UDP connection from outside."];
  return ["ok", `Test checks TCP ${r.start} from home. Ask a friend to check from outside.`];
}
function renderPorts() {
  const sel = $("pf-preset");
  if (sel.options.length === 1) pf.presets.forEach(([n, p, r], i) => sel.add(new Option(`${n} · ${r} ${protoLabel(p)}`, i)));
  $("pf-ip").textContent = pf.public_ip || "unknown";
  $("pf-copyip").disabled = !pf.public_ip; $("pf-go").disabled = !pf.upnp;
  $("pf-pc").textContent = pf.pc_ip ? `· this PC is ${pf.pc_ip} at home` : "";
  $("pf-target").placeholder = pf.pc_ip ? `This PC (${pf.pc_ip})` : "This PC"; pfTargetSync();
  $("pf-err").hidden = pf.upnp; $("pf-err").textContent = pf.upnp_error || "";
  const rows = pf.rules.map((r) => {
    const live = r.enabled && r.mapped === r.entries;
    const tags = [];
    tags.push(!r.enabled ? '<span class="ntag off">Closed</span>' : !pf.upnp ? '<span class="ntag off">Router not answering</span>' : live ? '<span class="ntag on">Open</span>'
      : r.taken.length ? '<span class="ntag blk">Port taken</span>' : '<span class="ntag part">Not on router yet</span>');
    if (r.on_pc && r.enabled) {
      tags.push(r.listening.length ? `<span class="ntag acc">Server running · ${esc(r.listening.join(", "))}</span>` : '<span class="ntag off">No server running yet</span>');
      tags.push(r.firewall ? '<span class="ntag on">Firewall OK</span>' : r.fw_blocked ? `<span class="ntag blk" title="Windows Firewall rule: ${esc(r.fw_blocked)}">Firewall blocks it</span>` : '<span class="ntag part">Firewall not allowed</span>');
    }
    const addr = pf.public_ip ? `<span class="mono pf-address">${esc(pf.public_ip)}:${r.start}</span>` : "Outside address unknown";
    const sub = [addr, (r.start === r.end ? "" : `${portsText(r)} `) + protoLabel(r.proto), r.on_pc ? "→ this PC" : "→ " + esc(r.client)];
    if (r.taken.length) sub.push(`<span style="color:var(--bad)">already used by ${esc(r.taken.join(", "))}</span>`);
    const acts = [
      `<button class="b sm" data-pf="copy" data-id="${r.id}" title="Copy the outside address and first port"${pf.public_ip ? "" : " disabled"}>Copy address</button>`,
      r.on_pc && r.enabled && !r.firewall ? `<button class="b sm" data-pf="firewall" data-id="${r.id}">Allow in firewall</button>` : "",
      r.enabled && r.proto !== "UDP" ? `<button class="b sm" data-pf="test" data-id="${r.id}" title="Test TCP ${r.start} from your home network"${live && pf.public_ip ? "" : " disabled"}>Test TCP</button>` : "",
      `<label class="switch" title="${r.enabled ? "Close (keep the rule)" : "Open again"}"><input type="checkbox" data-pf="enable" data-id="${r.id}" aria-label="Open ${esc(r.name)}"${r.enabled ? " checked" : ""}><span></span></label>`,
      `<button class="b sm danger" data-pf="remove" data-id="${r.id}">Remove</button>`,
    ].join("");
    const why = pfWhy(r);
    return `<div class="nrow${r.enabled ? "" : " off"}"><div class="nm"><span class="t" dir="auto">${esc(r.name)}</span>${tags.join("")}</div>
      <div class="acts">${acts}</div><div class="sub">${sub.join(" · ")}</div><div class="pf-why ${why[0]}">${esc(why[1])}</div></div>`;
  });
  $("ns-ports").textContent = pf.rules.length;
  $("pf-list").innerHTML = rows.length ? rows.join("") : `<div class="empty">No saved port rules.${pf.upnp ? " Pick a game or enter a port to get started." : ""}</div>`;
  const o = pf.others || [];
  $("pf-others").hidden = !o.length; $("pf-others-n").textContent = o.length;
  $("pf-others-t").innerHTML = o.map((m) => `<tr><td>${m.port}/${esc(m.proto)}</td><td>→ ${esc(m.client)}:${m.internal}</td><td>${esc(m.desc)}</td></tr>`).join("");
}
$("pf-preset").onchange = (e) => {
  if (e.target.value === "") return;
  const [n, p, r] = pf.presets[+e.target.value];
  $("pf-name").value = n; $("pf-ports").value = r; pfSetProto(p); $("pf-msg").textContent = "";
};
$("pf-ports").oninput = () => { $("pf-msg").textContent = ""; };
function pfTargetSync() {    // the Windows Firewall switch only matters when the server runs on this PC
  const t = $("pf-target").value.trim(), here = !t || (pf && t === pf.pc_ip);
  $("pf-fw").disabled = !here; $("pf-fw-row").classList.toggle("pf-dis", !here);
  $("pf-fw-note").textContent = here ? "(Windows asks for admin once)" : "(only for servers on this PC)";
}
$("pf-target").oninput = () => { $("pf-msg").textContent = ""; pfTargetSync(); };
$("pf-copyip").onclick = () => pf && pf.public_ip && copyText(pf.public_ip);
$("pf-refresh").onclick = () => loadPorts();
$("pf-form").onsubmit = async (e) => {
  e.preventDefault();
  if (pfBusy || !pf || !pf.upnp) return;
  const ports = $("pf-ports").value.trim(), tgt = $("pf-target").value.trim(), msg = $("pf-msg");
  const bad = (t, el) => { msg.textContent = t; msg.className = "bad"; if (el) $(el).focus(); };
  const m = /^(\d{1,5})(?:\s*[-–:]\s*(\d{1,5}))?$/.exec(ports), maxR = pf.max_range;
  if (!ports) return bad("Type a port number, or pick a game.", "pf-ports");
  if (!m || +m[1] < 1 || +m[1] > 65535 || (m[2] && (+m[2] < 1 || +m[2] > 65535))) return bad("Port must be a number from 1 to 65535, or a range like 2456-2458.", "pf-ports");
  if (m[2] && Math.abs(m[2] - m[1]) + 1 > maxR) return bad(`At most ${maxR} ports in one rule.`, "pf-ports");
  if (tgt && !/^(\d{1,3}\.){3}\d{1,3}$/.test(tgt)) return bad("Enter a device address like 192.168.1.20, or leave it blank for this PC.", "pf-target");
  pfStartAction(); msg.className = "muted";
  msg.textContent = $("pf-fw").checked && !$("pf-fw").disabled ? "Opening… if Windows asks for admin, press Yes." : "Opening…";
  let failed = "";
  try {
    const r = await api("POST", "/api/admin/ports/add", { name: $("pf-name").value.trim(), ports, proto: pfProto, target: tgt, firewall: $("pf-fw").checked && !$("pf-fw").disabled });
    toast(r.text, "ok"); if (r.warn) toast(r.warn, "err");
    $("pf-name").value = ""; $("pf-ports").value = ""; $("pf-preset").value = "";
  } catch (err) { failed = err.message; }
  if (failed) bad(failed); else msg.textContent = "";
  pfFinishAction();
};
$("pf-list").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-pf]");
  if (!b || pfBusy || !pf) return;
  const r = pf.rules.find((x) => x.id === b.dataset.id), act = b.dataset.pf;
  if (!r) return;
  if (act === "copy") return pf.public_ip && copyText(`${pf.public_ip}:${r.start}`);
  const go = async () => {
    pfStartAction(); b.disabled = true;
    const old = b.textContent;
    b.textContent = act === "test" ? "Testing…" : act === "firewall" ? "Press Yes in Windows…" : "Removing…";
    try {
      const res = await api("POST", "/api/admin/ports/" + act, { id: r.id });
      toast(res.text, act === "test" && res.reachable === false ? "err" : "ok"); if (res.warn) toast(res.warn, "err");
      if (act === "test" && typeof res.reachable === "boolean") pfTest[r.id] = { ok: res.reachable, at: Date.now() / 1000, ip: res.ip || pf.public_ip };
      if (act === "remove") delete pfTest[r.id];
    } catch (err) { toast(err.message, "err"); }
    b.textContent = old; b.disabled = false; pfFinishAction();
  };
  if (act === "remove") {
    pfRead = null; $("pf-refresh").disabled = false;
    armed(b, "Confirm remove?", go);
  } else go();
});
$("pf-list").addEventListener("change", async (e) => {
  const c = e.target.closest("input[data-pf=enable]");
  if (!c || !pf) return;
  if (pfBusy) { c.checked = !c.checked; return; }
  pfStartAction(); c.disabled = true;
  try { const r = await api("POST", "/api/admin/ports/enable", { id: c.dataset.id, on: c.checked }); delete pfTest[c.dataset.id]; toast(r.text, "ok"); }
  catch (err) { toast(err.message, "err"); c.checked = !c.checked; }
  c.disabled = false; pfFinishAction();
});

/* ================================================================ blocked sites (router parental control, hub/net/sitefilter.py) */
let stForce = "";
async function stApi(cmd, body) {
  const r = await netFetch("/api/admin/sites/" + cmd, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (r.status === 401 && j.login) netHideRouterLists();
  if (!r.ok) { const e = new Error(j.text || r.statusText || "Request failed"); e.data = j; throw e; }
  return j;
}
function renderSites() {
  const c = $("st-count");
  c.textContent = `${st.used} of ${st.max}`; $("ns-sites").textContent = st.used;
  c.className = st.used >= st.max ? "full" : st.used >= st.max - 5 ? "near" : "";
  c.title = `The router holds at most ${st.max} blocked sites.`;
  const w = $("st-warn");
  w.textContent = st.problem || (!st.active && st.sites.length
    ? "The website block list is inactive. To turn it back on, enter an existing site and press Block." : "");
  w.hidden = !w.textContent;
  const open = netOpenDetails("st-list");
  $("st-list").innerHTML = st.sites.length ? st.sites.map((s, i) => {
    const when = s.added ? "Added " + ago(s.added) : "Added in the router";
    if (!s.app) return `<div class="nrow${st.active ? " blk" : ""}">
    <div class="nm"><span class="t" dir="ltr">${esc(s.name)}</span></div>
    <div class="acts"><button class="b okb" data-st="unblock" data-i="${i}">Unblock</button></div>
    <div class="sub">${when}${s.name !== s.host ? " · " + esc(s.host) : ""}</div></div>`;
    const part = s.missing > 0;
    const badge = !st.active ? '<span class="ntag off">Inactive</span>' : part ? '<span class="ntag part">Partial block</span>' : '<span class="ntag blk">Website + app</span>';
    return `<div class="nrow${st.active && !part ? " blk" : ""} stapp">
    <div class="nm"><span class="t">${esc(s.name)}</span>${badge}</div>
    <div class="acts">${part ? `<button class="b danger sm" data-st="block" data-i="${i}">Block the app too</button>` : ""}<button class="b okb" data-st="unblock" data-i="${i}">Unblock</button></div>
    <div class="sub">${part ? `${s.missing} app ${s.missing === 1 ? "address" : "addresses"} still missing from the block list.` : when}${s.note ? " · " + esc(s.note) : ""}</div>
    <details data-key="${esc(s.name)}"${open.has(s.name) ? " open" : ""}><summary>Addresses (${s.hosts.length})</summary><div class="sthosts">${s.hosts.map(esc).join(" · ")}</div></details></div>`;
  }).join("")
    : '<div class="empty">Nothing is blocked. Type a site above and press Block.</div>';
}
function stSetForce(site) { stForce = site; $("st-go").textContent = site ? "Block anyway" : "Block"; }
function stConfirm(site, message) {
  $("st-site").value = site; stSetForce(site);
  $("st-msg").className = "warn"; $("st-msg").textContent = message;
}
$("st-site").oninput = () => { if (stForce) stSetForce(""); $("st-msg").textContent = ""; };
$("st-form").onsubmit = async (e) => {
  e.preventDefault();
  if (netBusy || !st) return;
  const input = $("st-site"), site = input.value.trim(), msg = $("st-msg"), btn = $("st-go");
  if (!site) { msg.className = "bad"; msg.textContent = "Type a website address, like tiktok.com."; $("st-site").focus(); return; }
  netStartAction(); btn.disabled = true; input.readOnly = true;
  msg.className = "muted"; msg.textContent = "Blocking…";
  try {
    const r = await stApi("block", { site, force: stForce === site });
    toast(r.text, "ok"); $("st-site").value = ""; msg.textContent = ""; stSetForce("");
  } catch (err) {
    const d = err.data || {};
    if (d.confirm) stConfirm(site, err.message);
    else { msg.className = "bad"; msg.textContent = err.message; }
  }
  input.readOnly = false; btn.disabled = false; netFinishAction();
};
$("st-list").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-st]");
  const s = b && st && st.sites[+b.dataset.i];
  if (!s || netBusy) return;
  const act = b.dataset.st, label = b.textContent;
  netStartAction(); b.disabled = true; b.textContent = act === "block" ? "Blocking…" : "Unblocking…";
  try { const r = await stApi(act, { site: s.host }); toast(r.text, "ok"); }
  catch (err) { if (err.data && err.data.confirm) { stConfirm(s.host, err.message); $("st-site").focus(); } else toast(err.message, "err"); }
  b.disabled = false; b.textContent = label; netFinishAction();
});
$("st-refresh").onclick = () => loadSites();
netSection(netSec);
