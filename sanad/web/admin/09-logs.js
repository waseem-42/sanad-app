"use strict";
/* Sanad admin page, part 9 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ logs */
/* Group physical lines into entries so a traceback stays with its header. Poll the short tail
   and keep the existing rows when possible to preserve scroll position and text selection. */
const LOG_TAIL = 200;
const LOG_RE = /^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d),(\d+) (\S+)\s+([A-Z]+) (.*)$/;
const LOG_REGEX_QUERY = /^\/(.+)\/(?:\s+lg:(\S+))?$/;
const LOG_WORDS = /-?"[^"]*"?|\S+/g;
const LOG_RANK = { WARNING: 1, ERROR: 2, CRITICAL: 2 };
const LOG_LV = { INFO: "INFO", DEBUG: "DEBUG", WARNING: "WARNING", ERROR: "ERROR", CRITICAL: "CRITICAL" };
const LOG_PRESETS = {
  jarvis: (e) => e.kind === "heard" || e.kind === "reply",
  voice: (e) => e.lg === "voice" || e.lg === "faster_whisper" || /^(mic |mic\(|spoke on|whisper)/.test(e.msg),
  brain: (e) => e.lg === "brain" || e.lg === "claude" || e.kind === "reply" || e.msg.startsWith("brain:"),
  phone: (e) => /^(adb|device|phone|phonestore|kiosk|power|night|webcam|pcaudio)$/.test(e.lg) || /^(phone|camera|spoke on phone)/.test(e.msg),
  net: (e) => /^(router|ports|drive|phonestore|httpx2?)$/.test(e.lg),
  agents: (e) => e.lg === "agents" || e.lg === "approvals",
};
const LOG_HEARD = /^heard (['"])(.*)\1 \(([\d.]+)s\)$/, LOG_REPLY = /^reply \[(\S+) ([\d.]+)s\] (['"])(.*)\3$/;
let logLines = [], logEntries = [], logLevel = "", logPreset = "", logQ = null, logNew = 0, logLastDate = "";
let logBusy = false, logRefreshing = false, logQueued = false, logLimit = 0, logChecked = "", logErr = "";
let logLatestPending = false;

function logParse(lines, into) {
  for (const raw of lines) {
    const m = LOG_RE.exec(raw);
    if (m) {
      const e = { date: m[1], t: m[2], lg: m[4], lv: m[5], msg: m[6], extra: [], raw };
      e.kind = e.lg === "voice" && e.msg.startsWith("heard ") ? "heard" : e.msg.startsWith("reply [") ? "reply"
             : e.lg === "power" && e.msg.startsWith("watching PC shutdown") ? "start" : "";
      e.noise = !LOG_RANK[e.lv] && ((e.lg === "agents" && e.msg.startsWith("hook "))
             || (e.lg === "hub" && e.msg.startsWith("mic rate "))
             || e.lg === "faster_whisper" || (/^httpx/.test(e.lg) && e.msg.includes("huggingface.co")));
      into.push(e);
    } else if (into.length) { const p = into[into.length - 1]; p.extra.push(raw); p.raw += "\n" + raw; }
    else into.push({ date: "", t: "", lg: "", lv: "INFO", msg: raw, extra: [], raw, kind: "", noise: false });
  }
  return into;
}
/* words (all must match), -word excludes, "quoted phrase", lg:brain = logger, /regex/ */
function logQuery(text) {
  text = text.trim(); if (!text) return null;
  const rx = LOG_REGEX_QUERY.exec(text);
  if (rx) {
    try {
      const r = new RegExp(rx[1], "i"), logger = rx[2] && rx[2].toLowerCase();
      return { test: (e) => (!logger || logger === e.lg.toLowerCase()) && r.test(e.raw), hl: new RegExp(rx[1], "gi") };
    }
    catch (x) { return { bad: true, test: () => false, hl: null }; }
  }
  const pos = [], neg = [], lgs = [], nlgs = [];
  for (let t of text.match(LOG_WORDS) || []) {
    const not = t.length > 1 && t[0] === "-"; if (not) t = t.slice(1);
    t = t.replace(/^"|"$/g, "").toLowerCase(); if (!t) continue;
    if (/^lg:./.test(t)) (not ? nlgs : lgs).push(t.slice(3)); else (not ? neg : pos).push(t);
  }
  const hl = pos.length ? new RegExp(pos.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi") : null;
  return { hl, test: (e) => {
    if (lgs.length && !lgs.includes(e.lg.toLowerCase())) return false;
    if (nlgs.includes(e.lg.toLowerCase())) return false;
    const s = e.raw.toLowerCase();
    return pos.every((t) => s.includes(t)) && !neg.some((t) => s.includes(t));
  } };
}
function logHl(s, re) {
  if (!re || !s) return esc(s);
  let out = "", last = 0, m; re.lastIndex = 0;
  while ((m = re.exec(s))) {
    if (!m[0].length) { re.lastIndex++; continue; }
    out += esc(s.slice(last, m.index)) + "<mark>" + esc(m[0]) + "</mark>"; last = m.index + m[0].length;
  }
  return out + esc(s.slice(last));
}
function logDay(d) {
  const day = new Date(d + "T00:00:00"), today = new Date(); today.setHours(0, 0, 0, 0);
  if (isNaN(day)) return d;
  const diff = Math.round((today - day) / 86400000), nice = day.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  return diff === 0 ? "Today · " + nice : diff === 1 ? "Yesterday · " + nice : nice;
}
function logFilter() { return { level: logLevel, preset: logPreset, noise: $("l-noise").checked, q: logQ }; }
function logVisible(e, f) {
  if (f.level && (LOG_RANK[e.lv] || 0) < LOG_RANK[f.level]) return false;
  if (f.preset && !LOG_PRESETS[f.preset](e)) return false;
  if (f.noise && e.noise && f.preset !== "agents") return false;
  return !f.q || f.q.test(e);
}
function logMsg(e, re) {
  let m, h;
  if (e.kind === "heard" && (m = LOG_HEARD.exec(e.msg)))
    h = `<span class="tag heard">heard</span><span class="q">${m[2] ? logHl(m[2], re) : "<i>(nothing)</i>"}</span> <span class="sec">${m[3]}s</span>`;
  else if (e.kind === "reply" && (m = LOG_REPLY.exec(e.msg)))
    h = `<span class="tag reply">reply</span><span class="rt${+m[2] >= 5 ? " slow" : ""}" title="route · seconds to answer">${logHl(m[1], re)} · ${m[2]}s</span><span class="q">${logHl(m[4], re)}</span>`;
  else h = logHl(e.msg, re);
  return h + e.extra.map((x) => `<span class="lx">${logHl(x, re)}</span>`).join("");
}
/* HTML for the visible ones among `list`; marks e.vis and inserts day / hub-start separators */
function logHtml(list, f) {
  const re = f.q && f.q.hl, out = [];
  for (const e of list) {
    e.el = null; e.vis = logVisible(e, f); if (!e.vis) continue;
    if (e.date && e.date !== logLastDate) { out.push(`<div class="lday">${esc(logDay(e.date))}</div>`); logLastDate = e.date; }
    if (e.kind === "start") out.push(`<div class="lsep">Hub started ${e.t}</div>`);
    const logger = e.lg ? `<button type="button" class="ln" title="Filter by ${esc(e.lg)}" aria-label="Filter by ${esc(e.lg)}">${esc(e.lg)}</button>` : '<span></span>';
    out.push(`<div class="ll ${e.lv} ${e.kind}${e.noise ? " noisy" : ""}"><span class="lt">${e.t}</span>${logger}<span class="lv">${LOG_LV[e.lv] != null ? LOG_LV[e.lv] : esc(e.lv)}</span><span class="lm">${logMsg(e, re)}</span></div>`);
  }
  return out.join("");
}
function logBind(root, list) {
  const nodes = [...root.children].filter((n) => n.classList.contains("ll")); let i = 0;
  for (const e of list) if (e.vis) { e.el = nodes[i++]; if (e.kind === "start" && e.el) e.sep = e.el.previousElementSibling; }
}
const logAtBottom = () => { const b = $("logs"); return b.scrollHeight - b.scrollTop - b.clientHeight < 30; };
function logGoLatest() {
  const box = $("logs");
  logLatestPending = !box.clientHeight;
  if (logLatestPending) return;
  box.scrollTop = box.scrollHeight;
  logJump(); logStatus();
}
function openLogs() {
  logGoLatest();
  loadLogs(true);
}
function logJump() {
  const j = $("l-jump"), bottom = logAtBottom();
  if (bottom) logNew = 0;
  j.hidden = bottom;
  j.textContent = "Jump to latest" + (logNew ? ` · ${logNew} new` : "");
}
function logEmpty() {
  logLastDate = "";
  const msg = !logLimit && logBusy ? "Loading logs…"
    : !logLimit && logErr ? "Logs are unavailable. Select Refresh to try again."
    : !logEntries.length ? "No log entries yet."
    : logQ && logQ.bad ? "Invalid regular expression."
    : "No entries match these filters.";
  const reset = logEntries.length ? '<button class="b sm" id="l-reset" type="button">Clear filters</button>' : "";
  $("logs").innerHTML = `<div class="empty"><span>${msg}</span>${reset}</div>`;
}
function renderLogs(keepScroll = false) {
  const box = $("logs"), f = logFilter(), stay = !keepScroll || logAtBottom(), top = box.scrollTop;
  logLastDate = "";
  box.innerHTML = logHtml(logEntries, f);
  if (!box.firstElementChild) logEmpty();
  logBind(box, logEntries);
  box.scrollTop = stay ? box.scrollHeight : top;
  logNew = 0;
  logJump(); logStat();
}
function appendLogs(add, cap) {
  let trim = Math.max(0, logLines.length + add.length - cap), expired = 0;
  logLines = logLines.concat(add).slice(-cap);
  while (trim > 0 && logEntries[expired].extra.length < trim) {
    trim -= 1 + logEntries[expired].extra.length;
    expired++;
  }
  // A continuation or a partially expired entry changes the grouping at the edge of the window.
  if (trim || !LOG_RE.test(add[0])) {
    logEntries = logParse(logLines, []);
    renderLogs(true);
    return;
  }
  const box = $("logs"), f = logFilter(), stay = logAtBottom(), fresh = logParse(add, []);
  const hadEntries = logEntries.length > 0, top = box.scrollTop;
  logEntries.push(...fresh);
  const html = logHtml(fresh, f);
  if (html) {
    if (!box.querySelector(".ll")) box.innerHTML = "";
    const tmp = document.createElement("div"); tmp.innerHTML = html; logBind(tmp, fresh);
    box.append(...tmp.childNodes);
    if (!stay) logNew += fresh.filter((e) => e.vis).length;
  }
  let gone = 0;
  for (const e of logEntries.splice(0, expired)) {
    if (e.el) { gone += e.el.offsetHeight; e.el.remove(); }
    if (e.sep) { gone += e.sep.offsetHeight; e.sep.remove(); }
  }
  let first;
  while ((first = box.firstElementChild) && first.classList.contains("lday") && first.nextElementSibling && first.nextElementSibling.classList.contains("lday")) { gone += first.offsetHeight; first.remove(); }
  if (!box.querySelector(".ll") && (!hadEntries || !box.querySelector(".empty"))) logEmpty();
  box.scrollTop = stay ? box.scrollHeight : top - gone;
  logJump(); logStat();
}
function logStatus() {
  const live = $("l-auto").checked, el = $("l-status");
  const text = logRefreshing || (logBusy && !logLimit) ? (logLimit ? "Refreshing…" : "Loading…")
    : logErr ? `${logLimit ? "Refresh failed. Showing the last update." : "Couldn’t load logs."} ${logErr}`
    : !logLimit ? "Waiting for logs…"
    : !live ? "Live off · checked at " + logChecked
    : !logAtBottom() ? "Live · auto-scroll paused"
    : "Live · refreshes every 2 seconds";
  el.className = logErr && !logRefreshing ? "e" : "";
  if (el.textContent !== text) el.textContent = text;
}
function logStat() {
  let shown = 0, err = 0, warn = 0, noise = 0, last = "";
  const counts = {}, f = logFilter();
  for (const e of logEntries) {
    if (e.vis) shown++;
    const r = LOG_RANK[e.lv] || 0; if (r >= 2) err++; else if (r === 1) warn++;
    if (e.noise) noise++;
    if (e.t) last = e.t;
    for (const k in LOG_PRESETS) if ((!e.noise || k === "agents" || !f.noise) && LOG_PRESETS[k](e)) counts[k] = (counts[k] || 0) + 1;
  }
  $$("#l-pre .chip").forEach((c) => {
    const k = c.dataset.p; let b = c.querySelector("b");
    if (!k) return;
    if (!b) { b = document.createElement("b"); c.appendChild(b); }
    b.textContent = counts[k] || 0;
  });
  $("l-copy").disabled = $("l-dl").disabled = !shown;
  const total = logEntries.length;
  $("l-stat").innerHTML = [
    logLimit ? `<span>${shown === total ? total : shown + " of " + total} ${total === 1 ? "entry" : "entries"}</span>` : "",
    err ? `<button class="e" data-lv="ERROR" title="Show errors only">${err} error${err === 1 ? "" : "s"}</button>` : "",
    warn ? `<button class="w" data-lv="WARNING" title="Show warnings and errors">${warn} warning${warn === 1 ? "" : "s"}</button>` : "",
    f.noise && noise && f.preset !== "agents" ? `<button data-noise="1" title="Show routine messages">${noise} hidden as noise</button>` : "",
    last ? `<span>Last entry ${last}</span>` : "",
  ].join("");
  logStatus();
}
/* Match the previous suffix to the new prefix, so a repeated last line cannot by itself skip new entries. */
function logOverlap(previous, tail) {
  for (let size = Math.min(previous.length, tail.length); size > 0; size--) {
    const offset = previous.length - size;
    let i = 0;
    while (i < size && previous[offset + i] === tail[i]) i++;
    if (i === size) return size;
  }
  return 0;
}
async function logFetch(n) {
  const r = await api("GET", "/api/admin/logs?n=" + n);
  if (!Array.isArray(r.lines)) throw new Error("Unexpected log response.");
  return r.lines;
}
async function loadLogs(full) {
  if (logBusy) {
    if (full) logQueued = true;
    return;
  }
  logBusy = true;
  const n = +$("l-n").value;
  logRefreshing = full || n !== logLimit;
  if (!logLimit) logEmpty();
  logStatus();
  try {
    let lines, add;
    if (logRefreshing) lines = await logFetch(n);
    else {
      const tail = await logFetch(LOG_TAIL);
      if (logQueued || !$("l-auto").checked) return;
      const overlap = logOverlap(logLines, tail);
      if (tail.length < LOG_TAIL) {
        if (overlap === logLines.length) add = tail.slice(overlap);
        else lines = tail;
      } else if (overlap && tail.slice(0, overlap).some((line) => LOG_RE.test(line))) add = tail.slice(overlap);
      else lines = await logFetch(n);
    }
    if (logQueued || (!full && !$("l-auto").checked)) return;
    const wasLoaded = !!logLimit;
    const latest = full && (!wasLoaded || !$("l-auto").checked || logAtBottom());
    logLimit = n;
    logChecked = new Date().toLocaleTimeString();
    logErr = "";
    if (add) {
      if (add.length) appendLogs(add, n);
    } else if (!wasLoaded || lines.length !== logLines.length || lines.some((line, i) => line !== logLines[i])) {
      logLines = lines;
      logEntries = logParse(logLines, []);
      renderLogs(true);
    }
    if (latest) logGoLatest();
    else logJump();
  } catch (e) {
    if (!logQueued && (full || $("l-auto").checked)) logErr = e.message;
  } finally {
    logBusy = logRefreshing = false;
    if (logQueued) {
      logQueued = false;
      loadLogs(true);
    } else {
      if (!logLimit) logEmpty();
      logStatus();
    }
  }
}
function logSave() {
  try { localStorage.setItem("sanad-logs", JSON.stringify({ q: $("l-q").value, level: logLevel, preset: logPreset, noise: $("l-noise").checked, n: $("l-n").value, live: $("l-auto").checked })); } catch (e) {}
}
function logReadQuery() {
  const q = $("l-q");
  logQ = logQuery(q.value);
  const invalid = !!(logQ && logQ.bad);
  q.classList.toggle("bad", invalid);
  q.setAttribute("aria-invalid", String(invalid));
  $("l-qx").hidden = !q.value;
}
function logSetQuery(v) {
  $("l-q").value = v;
  logReadQuery(); renderLogs(); logSave();
}
function logMarkPreset() {
  $$("#l-pre .chip").forEach((c) => {
    const active = c.dataset.p === logPreset;
    c.classList.toggle("on", active);
    c.setAttribute("aria-pressed", String(active));
  });
}
function logMarkLevel() {
  seg("l-level", logLevel, logSetLevel);
  $$("#l-level button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === logLevel)));
}
function logSetPreset(p) {
  logPreset = p; logMarkPreset(); renderLogs(); logSave();
}
function logSetLevel(v) { logLevel = v; logMarkLevel(); renderLogs(); logSave(); }
function logLines2Text() { return logEntries.filter((e) => e.vis).map((e) => e.raw).join("\n"); }
function logCopy(text) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  return new Promise((ok, no) => {        /* http://<LAN IP> isn't a secure context: no Clipboard API there */
    const ta = document.createElement("textarea"); ta.value = text; ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.appendChild(ta);
    try {
      ta.select();
      document.execCommand("copy") ? ok() : no(new Error("Copy failed"));
    } finally { ta.remove(); }
  });
}
(function () {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("sanad-logs") || "{}") || {}; } catch (e) {}
  if (saved.n && $$("#l-n option").some((o) => o.value === saved.n)) $("l-n").value = saved.n; else $("l-n").value = "1500";
  if (saved.noise === false) $("l-noise").checked = false;
  if (saved.live === false) $("l-auto").checked = false;
  logLevel = saved.level === "WARNING" || saved.level === "ERROR" ? saved.level : "";
  logPreset = Object.prototype.hasOwnProperty.call(LOG_PRESETS, saved.preset) ? saved.preset : "";
  $("l-q").value = saved.q || "";
  logReadQuery(); logMarkLevel(); logMarkPreset();
  $$("#l-pre .chip").forEach((c) => { c.onclick = () => logSetPreset(c.dataset.p); });

  let qt;
  $("l-q").oninput = () => { clearTimeout(qt); qt = setTimeout(() => logSetQuery($("l-q").value), 160); $("l-qx").hidden = !$("l-q").value; };
  $("l-q").onkeydown = (e) => { if (e.key === "Escape") { e.preventDefault(); clearTimeout(qt); logSetQuery(""); } };
  $("l-qx").onclick = () => { clearTimeout(qt); logSetQuery(""); $("l-q").focus(); };
  $("l-n").onchange = () => { logSave(); loadLogs(true); };
  $("l-noise").onchange = () => { logSave(); renderLogs(); };
  $("l-auto").onchange = () => { logSave(); logStatus(); if ($("l-auto").checked) loadLogs(false); };
  $("l-refresh").onclick = () => loadLogs(true);
  $("l-jump").onclick = () => {
    $("logs").focus({ preventScroll: true }); logGoLatest();
  };
  $("logs").addEventListener("scroll", () => { logJump(); logStatus(); }, { passive: true });
  $("logs").addEventListener("click", (e) => {
    if (e.target.id === "l-reset") {
      $("l-noise").checked = false;
      logLevel = logPreset = "";
      logMarkLevel(); logMarkPreset(); logSetQuery("");
      $("l-q").focus();
      return;
    }
    const ln = e.target.closest(".ln");
    if (!ln || window.getSelection().toString()) return;
    const tok = "lg:" + ln.textContent, cur = $("l-q").value.trim();
    const rx = LOG_REGEX_QUERY.exec(cur);
    if (rx) {
      const sameLogger = rx[2] && rx[2].toLowerCase() === ln.textContent.toLowerCase();
      logSetQuery("/" + rx[1] + "/" + (sameLogger ? "" : " " + tok));
      return;
    }
    const tokens = cur.match(LOG_WORDS) || [];
    const next = tokens.filter((t) => !/^lg:./i.test(t));
    if (!tokens.some((t) => t.toLowerCase() === tok.toLowerCase())) next.push(tok);
    logSetQuery(next.join(" "));
  });
  $("l-stat").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.lv) logSetLevel(logLevel === b.dataset.lv ? "" : b.dataset.lv);
    if (b.dataset.noise) { $("l-noise").checked = false; logSave(); renderLogs(); }
  });
  $("l-copy").onclick = () => {
    const t = logLines2Text(); if (!t) return toast("Nothing to copy", "err");
    logCopy(t).then(() => toast("Copied " + t.split("\n").length + " lines", "ok"), (x) => toast(x.message, "err"));
  };
  $("l-dl").onclick = () => {
    const t = logLines2Text(); if (!t) return toast("Nothing to download", "err");
    const d = new Date(), p = (x) => String(x).padStart(2, "0");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([t + "\n"], { type: "text/plain" }));
    a.download = `sanad-hub-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}.log`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    toast("Log download started", "ok");
  };
  document.addEventListener("keydown", (e) => {   /* "/" jumps to the filter on this tab */
    if (tab !== "logs" || e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    const el = document.activeElement; if (el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || (el && el.isContentEditable)) return;
    e.preventDefault(); $("l-q").focus(); $("l-q").select();
  });
})();
setInterval(() => { if (tab === "logs" && $("l-auto").checked && !document.hidden) loadLogs(false); }, 2000);

/* ================================================================ restart */
$("restart").onclick = async () => {
  if (!await confirmDialog("Jarvis, the phone panel and the webcam stop for about 20 seconds while it starts again.",
    { title: "Restart the hub?", ok: "Restart" })) return;
  hubRestarting = true; renderConn();
  $("overlay").classList.add("on");
  $("overlay-t").textContent = "Restarting the hub…";
  $("overlay-x").hidden = true;
  try { await api("POST", "/api/admin/restart"); } catch (err) {}
  await new Promise((r) => setTimeout(r, 2500));
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch("/api/ping", { cache: "no-store" }); if (r.ok) { location.reload(); return; } } catch (err) {}
    $("overlay-t").textContent = `Restarting the hub… ${i + 3} s`;
    await new Promise((r) => setTimeout(r, 1000));
  }
  $("overlay-t").textContent = "The hub didn't come back. Start it from the Sanad tray icon or the Startup shortcut.";
  $("overlay-x").hidden = false;
};
$("overlay-x").onclick = () => { $("overlay").classList.remove("on"); hubRestarting = false; retryNow(); };

/* ================================================================ page size */
const NARROW = window.innerWidth <= 860;                 /* phones: own size, starting at 100% (the PC starts at 125%) */
const ZOOM0 = NARROW ? 1 : 1.25, ZOOM_KEY = NARROW ? "sanad-zoom-phone" : "sanad-zoom";
let zoom = ZOOM0;
try { zoom = parseFloat(localStorage.getItem(ZOOM_KEY)) || ZOOM0; } catch (e) {}
function applyZoom() {
  zoom = Math.min(1.7, Math.max(0.85, Math.round(zoom * 20) / 20));
  document.documentElement.style.setProperty("--zoom", zoom);
  $("z-val").textContent = Math.round(zoom * 100) + "%";
  try { localStorage.setItem(ZOOM_KEY, zoom); } catch (e) {}
}
$("z-in").onclick = () => { zoom += 0.05; applyZoom(); };
$("z-out").onclick = () => { zoom -= 0.05; applyZoom(); };
applyZoom();
