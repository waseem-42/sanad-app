"use strict";
/* Sanad admin page, part 6 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ apps & words */
let appsInfo = null, appsFilter = "all", appsLoadId = 0, appsHiddenSaving = false;
let appAliasRows = [];
const jv = () => (cfg.settings.jarvis = cfg.settings.jarvis || { aliases: {}, words: [], corrections: [], hidden: [] });
async function loadApps() {
  const id = ++appsLoadId, msg = $("a-list-status");
  msg.hidden = false;
  msg.textContent = appsInfo ? "Refreshing apps…" : "Loading apps…";
  try {
    const info = await api("GET", "/api/admin/apps");
    if (id !== appsLoadId) return;
    appsInfo = info;
    msg.hidden = true;
    $("a-targets").innerHTML = info.apps.map((a) => `<option value="${esc(a.name)}">`).join("");
    renderAppList(); renderWhisper();
    if (aliasEd) aliasEd.notes();
    return info;
  } catch (e) {
    if (id !== appsLoadId) return;
    msg.hidden = false;
    msg.innerHTML = `<span>${appsInfo ? "Couldn't refresh apps. Showing the last list." : "Couldn't load apps."} ${esc(e.message)}</span> <button class="b sm" data-do="retry">Try again</button>`;
  }
}
const reloadAppsSoon = () => { clearTimeout(loadApps.t); loadApps.t = setTimeout(loadApps, 1100); };
const appState = (a) => a.hidden ? "hid" : a.known ? "known" : "skip";
/* Plausible targets in the displayed list. The phrase checker uses the hub's actual matcher. */
function appFor(v) {
  const t = (v || "").trim().toLowerCase().replace(/^(the|my)\s+/, "");
  if (!t || !appsInfo) return null;
  const apps = appsInfo.apps;
  const hit = apps.find((a) => a.name.toLowerCase() === t)
    || apps.filter((a) => a.name.toLowerCase().includes(t)).sort((a, b) => a.name.length - b.name.length)[0];
  if (hit) return { app: hit.name };
  if (appsInfo.web_apps.indexOf(t) >= 0) return { web: t };
  return null;
}
function nicknamesByApp() {
  const m = new Map();
  appAliasRows.forEach(([key, v]) => {
    const k = key.trim(), h = k && appFor(v);
    if (h && h.app) m.set(h.app, [...(m.get(h.app) || []), k]);
  });
  return m;
}
function renderAppList() {
  if (!appsInfo) return;
  const apps = appsInfo.apps, nick = nicknamesByApp();
  const cnt = { all: apps.length, known: 0, skip: 0, hid: 0 };
  apps.forEach((a) => cnt[appState(a)]++);
  $$("#a-filter button").forEach((b) => { b.querySelector("i").textContent = cnt[b.dataset.v]; });
  const eye = (off) => `<svg class="i" viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>${off ? '<path d="M4 4l16 16"/>' : ""}</svg>`;
  const plus = `<svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>`;
  const scroll = $("a-list").scrollTop;
  $("a-list").innerHTML = apps.map((a) => {
    const st = appState(a), al = nick.get(a.name) || [];
    const hideLabel = a.hidden ? "Restore " + a.name + " to Jarvis’s vocabulary" : "Hide " + a.name + " from Jarvis’s vocabulary";
    return `<div class="appit${st === "skip" ? " skip" : ""}${a.hidden ? " hid" : ""}" data-n="${esc(a.name)}" data-s="${st}" data-k="${esc((a.name + " " + al.join(" ")).toLowerCase())}">
      <span class="dotc${a.known ? " ok" : ""}"></span><span class="ax-name">
        <span class="nm" dir="auto" title="${esc(a.name)}">${esc(a.name)}</span>
        ${al.length ? `<span class="al" dir="auto" title="Nicknames: ${esc(al.join(", "))}">“${esc(al[0])}”${al.length > 1 ? " +" + (al.length - 1) : ""}</span>` : ""}
      </span>
      <span class="tools"><button class="b icon" data-do="open" title="Open ${esc(a.name)} now" aria-label="Open ${esc(a.name)} now"><svg class="i" viewBox="0 0 24 24"><path d="M7 5v14l11-7z"/></svg></button>
      ${a.known || a.hidden ? `<button class="b icon" data-do="nick" title="Add a nickname for ${esc(a.name)}" aria-label="Add a nickname for ${esc(a.name)}">${plus}</button>
      <button class="b icon${a.hidden ? " on" : ""}" data-do="hide" title="${esc(hideLabel)}" aria-label="${esc(hideLabel)}"${appsHiddenSaving ? " disabled" : ""}>${eye(a.hidden)}</button>` : ""}</span></div>`;
  }).join("");
  filterApps();
  $("a-list").scrollTop = scroll;
}
/* search + filter only toggle rows, no re-render: instant on a long list */
function filterApps() {
  const q = $("a-q").value.trim().toLowerCase(), rows = $$("#a-list .appit");
  $("a-q-x").hidden = !$("a-q").value;
  $$("#a-filter button").forEach((b) => {
    const active = b.dataset.v === appsFilter;
    b.classList.toggle("on", active);
    b.setAttribute("aria-pressed", String(active));
  });
  let n = 0;
  rows.forEach((r) => {
    const ok = (appsFilter === "all" || r.dataset.s === appsFilter) && (!q || r.dataset.k.indexOf(q) >= 0);
    r.style.display = ok ? "" : "none"; if (ok) n++;
  });
  const e = $("a-empty"), names = { known: "known", skip: "skipped", hid: "hidden" };
  e.hidden = n > 0 || !appsInfo;
  if (e.hidden) return;
  e.innerHTML = !rows.length ? "No Start menu apps found. Try rescanning."
    : q ? `No ${names[appsFilter] ? names[appsFilter] + " " : ""}app matches “${esc(q)}”.${appsFilter !== "all" ? ' <button class="b sm" data-do="all">Search all apps</button>' : ""}`
    : appsFilter === "hid" ? "No hidden apps." : "No apps in this filter.";
}
async function toggleHidden(name) {
  if (appsHiddenSaving) return;
  const a = appsInfo.apps.find((x) => x.name === name);
  const norm = (x) => x.trim().toLowerCase();
  const installed = new Set(appsInfo.apps.map((x) => norm(x.name)));
  const hidden = (jv().hidden || []).filter((x) => !installed.has(norm(x)));
  appsInfo.apps.forEach((x) => { if (x !== a && x.hidden) hidden.push(x.name); });
  if (!a.hidden) hidden.push(a.name);
  appsHiddenSaving = true;
  $$("#a-list [data-do='hide']").forEach((b) => { b.disabled = true; });
  try {
    await api("PUT", "/api/admin/settings", { jarvis: { hidden } });
    jv().hidden = hidden;
    toast(a.hidden ? `Restored ${name} to the vocabulary` : `Hid ${name} from the vocabulary`, "ok");
    await loadApps();
  } catch (e) {
    toast("Couldn't update visibility: " + e.message, "err");
  } finally {
    appsHiddenSaving = false;
    $$("#a-list [data-do='hide']").forEach((b) => { b.disabled = false; });
  }
}
function renderWhisper() {
  const w = appsInfo.whisper;
  if (!w) return;
  $("a-tok").textContent = `${w.tokens} / ${w.limit} tokens · ${w.names_used} of ${w.names_total} words`;
  $("a-tok-bar").style.width = Math.min(100, w.tokens / w.limit * 100) + "%";
  const i = w.prompt.indexOf("Names:");
  $("a-prompt").innerHTML = i < 0 ? esc(w.prompt) : esc(w.prompt.slice(0, i)) + "Names: <b>" + esc(w.prompt.slice(i + 6)) + "</b>";
  $("a-web").innerHTML = `<b>Not installed?</b> These open as websites instead: ${appsInfo.web_apps.map(esc).join(", ")}.`
    + (w.names_used < w.names_total ? ` <span style="color:var(--warn)">${w.names_total - w.names_used} words didn't fit (least important are dropped).</span>` : "");
}
/* two-column editors: nicknames (object) and fixes (list of {heard, means}).
   opt.note(row, i, rows) -> {text, ok, warn, test} shows a line under the row */
function pairEditor(boxId, rows, ph, onSave, opt) {
  const box = $(boxId), o = opt || {};
  const notes = () => {
    if (o.count) o.count(rows.filter((r) => r[0].trim()).length);
    if (!o.note) return;
    $$(".pair", box).forEach((el) => {
      const i = +el.dataset.i, n = o.note(rows[i], i, rows) || {}, p = el.querySelector(".pnote");
      el.querySelector('[data-c="1"]').classList.toggle("warn", !!n.warn);
      p.className = "pnote" + (n.ok ? " ok" : ""); p.hidden = !n.text;
      p.innerHTML = n.text ? esc(n.text) + (n.test ? ` <button class="b sm" type="button" data-test="${esc(n.test)}">Test</button>` : "") : "";
    });
  };
  const draw = () => {
    box.innerHTML = rows.length ? rows.map((r, i) => `<div class="pair" data-i="${i}">
        <input data-c="0" value="${esc(r[0])}" placeholder="${esc(ph[0])}" aria-label="${esc(ph[0])}" spellcheck="false"><span class="arrow" aria-hidden="true">→</span>
        <input data-c="1" value="${esc(r[1])}" placeholder="${esc(ph[1])}" aria-label="${esc(ph[1])}" spellcheck="false"${o.list ? ` list="${o.list}"` : ""}>
        <button class="b icon danger" type="button" data-remove aria-label="Remove row ${i + 1}" title="Remove"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        <div class="pnote" hidden></div></div>`).join("")
      : `<div class="empty" style="padding:0.75rem">${o.empty || "None yet."}</div>`;
    $$(".pair", box).forEach((el) => {
      const i = +el.dataset.i;
      $$("input", el).forEach((inp) => {
        inp.oninput = () => { rows[i][+inp.dataset.c] = inp.value; onSave(); notes(); };
        inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); if (inp.dataset.c === "0") el.querySelector('[data-c="1"]').focus(); else inp.blur(); } };
      });
      el.querySelector("[data-remove]").onclick = () => { rows.splice(i, 1); draw(); onSave(); };
    });
    notes();
  };
  box.onclick = (e) => { const t = e.target.closest("[data-test]"); if (t) tryPhrase(t.dataset.test); };
  draw();
  return {
    add(a = "", b = "") {
      let i = a ? rows.findIndex((r) => r[0].trim().toLowerCase() === a.toLowerCase()) : -1;
      if (i < 0) {
        i = rows.length; rows.push([a, b]); draw();
        if (a) onSave();
      }
      const f = box.querySelector(`[data-i="${i}"] [data-c="${a ? 1 : 0}"]`);
      f.focus(); f.scrollIntoView({ block: "nearest" });
    }, draw, notes,
  };
}
function tryPhrase(t) {
  const i = $("a-try"); i.value = t; i.focus(); i.scrollIntoView({ block: "center", behavior: "smooth" });
  if (i.onTry) i.onTry();
}
let aliasEd, fixEd;
function fillApps() {
  const j = jv();
  if (!appsInfo) $("a-targets").innerHTML = (cfg.apps || []).map((name) => `<option value="${esc(name)}">`).join("");
  appAliasRows = Object.entries(j.aliases || {});
  aliasEd = pairEditor("a-alias", appAliasRows, ["Nickname", "App name"], () => {
    const o = Object.fromEntries(appAliasRows.map(([k, v]) => [k.trim(), v.trim()]).filter(([k, v]) => k && v));
    jv().aliases = o; saveSettings({ jarvis: { aliases: o } }); reloadAppsSoon();
    renderAppList();
  }, {
    list: "a-targets",
    empty: "No nicknames yet. Add one here, or press <b>+</b> on an app in the list.",
    count: () => {
      const n = appAliasRows.filter(([k, v]) => k.trim() && v.trim()).length;
      $("a-alias-n").textContent = n ? n + (n === 1 ? " nickname" : " nicknames") : "";
    },
    note: (r, i, rows) => {
      const k = r[0].trim(), v = r[1].trim();
      if (!k && !v) return null;
      if (!k) return { text: "Enter the nickname you’ll say." };
      const norm = (s) => s.trim().toLowerCase().replace(/^(the|my)\s+/, "");
      if (rows.some(([other, target], n) => n !== i && target.trim() && norm(other) === norm(k))) return { text: "This nickname overlaps another row." };
      if (!v) return { text: "Enter the app to open.", warn: true };
      if (!appsInfo) return null;
      const h = appFor(v), test = "open " + k;
      if (!h) return { text: "No target in the app list. Check the nickname to see how Jarvis matches it.", warn: true, test };
      return { text: h.app ? "App in list: " + h.app : "Website name: " + h.web, ok: true, test };
    },
  });
  const fixRows = (j.corrections || []).map((c) => [c.heard || "", c.means || ""]);
  const getFixes = () => fixRows.filter(([a]) => a.trim()).map(([a, b]) => ({ heard: a.trim(), means: b.trim() }));
  const fixSave = $("a-fix-save"), fixStatus = $("a-fix-status");
  let savedFixes = JSON.stringify(getFixes()), savingFixes = false;
  const updateFixSave = () => {
    const dirty = JSON.stringify(getFixes()) !== savedFixes;
    const incomplete = fixRows.some(([a, b]) => !a.trim() && b.trim());
    fixSave.disabled = savingFixes || incomplete || !dirty;
    const message = savingFixes ? "Saving…" : incomplete ? "Enter what Whisper heard." : dirty ? "Unsaved fixes" : "";
    if (fixStatus.textContent !== message) fixStatus.textContent = message;
  };
  fixEd = pairEditor("a-fix", fixRows, ["Whisper heard…", "Replace with…"], updateFixSave, {
    empty: "No fixes yet.",
    count: (n) => { $("a-fix-n").textContent = n ? n + (n === 1 ? " fix" : " fixes") : ""; },
    note: (r) => (r[0].trim() && !r[1].trim() ? { text: `Removes “${r[0].trim()}” when saved.` } : null),
  });
  fixSave.onclick = async () => {
    const corrections = getFixes();
    savingFixes = true; updateFixSave();
    try {
      await api("PUT", "/api/admin/settings", { jarvis: { corrections } });
      jv().corrections = corrections;
      savedFixes = JSON.stringify(corrections);
      toast("Word fixes saved", "ok");
      $("a-try").onTry();
    } catch (e) {
      toast("Couldn't save word fixes: " + e.message, "err");
    } finally {
      savingFixes = false; updateFixSave();
    }
  };
  $("a-alias-add").onclick = () => aliasEd.add();
  $("a-fix-add").onclick = () => fixEd.add();
  const words = () => { const n = (jv().words || []).length; $("a-words-n").textContent = n ? n + (n === 1 ? " word" : " words") : ""; };
  $("a-words").value = (j.words || []).join(", "); words();
  $("a-words").oninput = (e) => {
    const entries = e.target.value.split(/[,\n]/).map((w) => w.trim()).filter(Boolean);
    jv().words = entries; words();
    saveSettings({ jarvis: { words: entries } }); reloadAppsSoon();
  };
  /* app list: search, filter, row buttons (one listener for the whole list) */
  $("a-q").oninput = filterApps;
  $("a-q").onkeydown = (e) => { if (e.key === "Escape" && $("a-q").value) { e.preventDefault(); $("a-q").value = ""; filterApps(); } };
  $("a-q-x").onclick = () => { $("a-q").value = ""; filterApps(); $("a-q").focus(); };
  $$("#a-filter button").forEach((b) => b.onclick = () => { appsFilter = b.dataset.v; filterApps(); });
  $("a-empty").onclick = (e) => {
    if (e.target.dataset.do === "all") { appsFilter = "all"; filterApps(); $("a-q").focus(); }
  };
  $("a-list-status").onclick = (e) => { if (e.target.dataset.do === "retry") loadApps(); };
  $("a-list").onclick = async (e) => {
    const btn = e.target.closest("[data-do]");
    if (!btn) return;
    const name = btn.closest(".appit").dataset.n;
    if (btn.dataset.do === "open") {
      btn.disabled = true;
      try {
        const r = await api("POST", "/api/admin/run", { action: "open_app", args: { name }, label: name });
        toast(r.text || "Open request finished", /^Opened /i.test(r.text) ? "ok" : "");
      } catch (error) {
        toast("Couldn't open app: " + error.message, "err");
      } finally {
        btn.disabled = false;
      }
    } else if (btn.dataset.do === "hide") toggleHidden(name);
    else if (btn.dataset.do === "nick") aliasEd.add("", name);
  };
  $("a-rescan").onclick = async () => {
    const b = $("a-rescan"); b.disabled = true; b.textContent = "Scanning…";
    try {
      await api("POST", "/api/admin/apps/rescan");
      const info = await loadApps();
      if (info) toast(`App list refreshed (${info.apps.length})`, "ok");
    } catch (e) {
      toast("Couldn't rescan: " + e.message, "err");
    } finally {
      b.disabled = false; b.textContent = "Rescan";
    }
  };
  /* try a phrase: checks as you type; only "Run it" sends it to Jarvis */
  let tt, seq = 0, sending = false;
  const input = $("a-try"), go = $("a-try-go"), m = $("a-match");
  const KIND = { app: "Instant", button: "Command", web: "Website", none: "Other" };
  const tryIt = async (q, my) => {
    try {
      const r = await api("GET", "/api/admin/apps/match?q=" + encodeURIComponent(q));
      if (my !== seq) return;
      m.className = "match on " + r.kind;
      const changed = r.q.toLowerCase() !== q.toLowerCase();
      const label = r.q ? KIND[r.kind] || "Preview" : "Empty";
      const detail = !r.q ? "No text left after fixes." : r.kind === "none" ? "No app or command match in this preview." : r.text;
      m.innerHTML = `<b class="k">${esc(label)}</b>${esc(detail)}`
        + (changed && r.q ? `<small>After fixes: “${esc(r.q)}”</small>` : "");
    } catch (e) {
      if (my !== seq) return;
      m.className = "match on none"; m.innerHTML = `<b class="k">Error</b>${esc(e.message)}`;
    }
  };
  const checkPhrase = (delay) => {
    const q = input.value.trim(), my = ++seq;
    clearTimeout(tt);
    go.disabled = sending || !q;
    m.className = q ? "match on" : "match";
    m.textContent = q ? "Checking…" : "";
    if (!q) return;
    if (delay) tt = setTimeout(() => tryIt(q, my), delay);
    else tryIt(q, my);
  };
  input.onTry = () => checkPhrase(0);
  input.oninput = () => checkPhrase(200);
  input.onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === "Enter") checkPhrase(0);
    else if (e.key === "Escape") { input.value = ""; checkPhrase(0); }
  };
  go.onclick = async () => {
    const t = input.value.trim();
    if (!t || sending) return;
    sending = true; go.disabled = true; go.textContent = "Sending…";
    try {
      if (await ask(t)) toast("Sent to Jarvis: " + t, "ok");
    } finally {
      sending = false; go.disabled = !input.value.trim(); go.textContent = "Run it";
    }
  };
  const ex = Object.keys(j.aliases || {}).slice(0, 2).map((k) => "open " + k).concat(["open photoshop", "open whatsapp", "volume up", "movie time"]).slice(0, 5);
  $("a-try-ex").innerHTML = ex.map((t) => `<button class="chip" type="button" title="Check this phrase">${esc(t)}</button>`).join("");
  $("a-try-ex").onclick = (e) => { if (e.target.classList.contains("chip")) tryPhrase(e.target.textContent); };
  filterApps();
  if (appsInfo) renderAppList();
}
function renderHeard() {
  if (!fixEd) return;
  const seen = new Set();
  const heard = ((status && status.history) || []).filter((i) => i.type === "heard" && i.text).map((i) => i.text).reverse()
    .map((t) => t.replace(/\s+📱$/, "").trim())
    .filter((t) => t && !seen.has(t) && seen.add(t)).slice(0, 10);
  $("a-heard").innerHTML = heard.length ? heard.map((t) => `<button class="chip" type="button" title="Add a fix for this">${esc(t)}</button>`).join("") : `<span class="dim">No recent phrases. Say “Hey Jarvis” to add one.</span>`;
  $$("#a-heard .chip").forEach((c) => c.onclick = () => {
    const phrase = c.textContent.replace(/[.?!]$/, "").trim();
    if (phrase) fixEd.add(phrase, "");
  });
}
