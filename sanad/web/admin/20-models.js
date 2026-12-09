"use strict";
/* Sanad admin page: Jarvis → AI models (2026-12-08). Layout after Mila's AI Models page (github.com/Faris372/Mila,
   CC BY-NC 4.0, FatihMakes; design only, no code copied), in Sanad's colours. Overview / On this PC / Voice /
   Helpers; the views show and hide cards by their data-am (models.css). The hub side is routes_models.py + models.py:
   one ordered chain of brains (#1 answers, the next when it's down or out of its limit), Add an API, the scan for
   model apps on this PC, and "Hear him" for a Kokoro voice. Talks with (phase 3): Sanad's own voice, or Google's
   Gemini Live (gemini_live.py) with its model and 30 voices. API keys never come back to this page. */
/* 2026-12-08 (Jarvis Q&A): the header of the one Jarvis page + the ⚙ drawer's Brain and Voice panes (23-jarvis.js).
   The old Overview / On this PC / Voice / Helpers views are gone: each card is in one place only. */
const am = { data: null, scanned: false };
async function amShow() {
  await amLoad();
}
async function amLoad() {
  try { am.data = await api("GET", "/api/admin/ai-models"); amRender(); }
  catch (e) { $("am-status").textContent = e.message; }
}
async function amCmd(cmd, body, ok) {
  try {
    const r = await api("POST", "/api/admin/ai-models/" + cmd, body || {}, { timeout: 60000 });
    if (r && r.chain) { am.data = r; amRender(); }
    if (ok) toast(ok, "ok");
    if (typeof refreshStatus === "function") setTimeout(refreshStatus, 700);
    return r;
  } catch (e) { toast(e.message, "err"); return null; }
}
const amVoiceName = (label) => String(label || "").split(" (")[0];
const amVoiceNote = (label) => (/\(([^)]*)\)/.exec(label || "") || ["", ""])[1];
function amState(row) {
  const cls = row.status === "Ready" ? "ok" : row.status === "Rate limited" ? "warn" : "bad";
  return `<span class="pill ${cls}"><i></i>${esc(row.status)}</span>`;
}

function amRender() {
  const d = am.data;
  if (!d) return;
  const first = d.chain[0] || {}, voices = d.voice.voices || [];
  const g = d.gemini || {};
  const vName = g.talk && g.ready ? "Gemini · " + g.voice : d.voice.engine === "piper" ? "Old voice"
    : amVoiceName((voices.find((x) => x.id === d.voice.voice) || {}).name || d.voice.voice);
  const used = d.chain.reduce((n, r) => n + r.today.requests, 0);
  /* the model he talks with now */
  $("am-now-name").textContent = first.name || "—";
  $("am-now-where").textContent = (first.where || "") + (first.status && first.status !== "Ready" ? " · " + first.status : "");
  $("am-stats").innerHTML = [["Voice", vName], ["Backups", String(Math.max(0, d.chain.length - 1))], ["Today", String(used)]]
    .map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
  $("am-menu").innerHTML = d.chain.concat(d.others).map((r) =>
    `<button type="button" role="menuitemradio" aria-checked="${r.id === first.id}" data-id="${esc(r.id)}"${r.ok ? "" : " disabled"}>`
    + `<span>${r.id === first.id ? "✓ " : ""}${esc(r.name)}</span><small>${esc(r.where)}</small></button>`).join("");
  $$("#am-menu button").forEach((b) => { b.onclick = () => { amMenu(false); amCmd("use", { id: b.dataset.id }, "Jarvis now thinks with " + b.querySelector("span").textContent.replace("✓ ", "") + " first"); }; });
  /* Helpers: the chain, in order */
  const rows = d.chain.map((r, i) => {
    const cap = r.cap, n = r.today.requests, pct = cap ? Math.min(100, Math.round(n * 100 / cap)) : (n ? 3 : 0);
    return `<div class="am-row" data-id="${esc(r.id)}">
      <span class="am-num">${i + 1}</span>
      <div class="am-grow"><div class="am-rname">${esc(r.name)}</div><div class="am-faint">${esc(r.where)}${r.kind === "local" ? " · starts when needed" : ""}</div></div>
      <div class="am-use"><div class="am-use-top"><span>Today</span><span>${n}${cap ? " / " + (cap >= 1000 ? cap / 1000 + "K" : cap) : ""}</span></div><div class="am-bar"><i style="width:${pct}%"></i></div></div>
      <div class="am-st">${amState(r)}</div>
      <div class="am-rowacts">
        <button class="b sm" type="button" data-move="-1" aria-label="Move ${esc(r.name)} up"${i ? "" : " disabled"}>↑</button>
        <button class="b sm" type="button" data-move="1" aria-label="Move ${esc(r.name)} down"${i < d.chain.length - 1 ? "" : " disabled"}>↓</button>
        <button class="b sm" type="button" data-remove aria-label="Take ${esc(r.name)} out of the list"${d.chain.length > 1 ? "" : " disabled"}>✕</button>
      </div></div>`;
  }).join("");
  const lr = d.last_resort;
  $("am-chain").innerHTML = rows + `<div class="am-row am-last"><span class="am-num">∞</span><div class="am-grow"><div class="am-rname">${esc(lr.name)}</div><div class="am-faint">${esc(lr.where)}</div></div></div>`;
  $$("#am-chain .am-row[data-id]").forEach((row) => {
    const id = row.dataset.id;
    $$("[data-move]", row).forEach((b) => { b.onclick = () => amCmd("move", { id, dir: +b.dataset.move }); });
    const rm = row.querySelector("[data-remove]");
    if (rm) rm.onclick = () => amCmd("remove", { id }, "Taken out of the list (it stays under All models)");
  });
  /* All models */
  const all = d.chain.map((r, i) => [r, i]).concat(d.others.map((r) => [r, -1]));
  $("am-all-n").textContent = String(all.length);
  $("am-all").innerHTML = all.map(([r, i]) => {
    const badge = i === 0 ? '<span class="am-badge ok">In use · answers first</span>' : i > 0 ? `<span class="am-badge">Backup ${i}${r.kind === "local" ? " · local" : ""}</span>`
      : '<span class="am-badge dim">Not in the list</span>';
    const act = i === 0 ? "" : `<button class="b sm primary" type="button" data-use="${esc(r.id)}"${r.ok ? "" : " disabled"}>Use</button>`
      + (i < 0 ? `<button class="b sm" type="button" data-add="${esc(r.id)}"${r.ok ? "" : " disabled"}>Add as backup</button>` : "");
    return `<div class="card am-mcard${i === 0 ? " sel" : ""}"><div class="am-mtop">${badge}<span class="am-grow"></span>${act}</div>
      <div class="am-mname">${esc(r.name)}</div><div class="am-faint">${esc(r.where)}</div>
      ${r.id.indexOf("provider:") === 0 ? `<button class="b sm am-mtest" type="button" data-test="${esc(r.id)}">Test</button>` : ""}</div>`;
  }).join("");
  $$("#am-all [data-use]").forEach((b) => { b.onclick = () => amCmd("use", { id: b.dataset.use }, "Answers first now"); });
  $$("#am-all [data-add]").forEach((b) => { b.onclick = () => amCmd("add", { id: b.dataset.add }, "Added as a backup"); });
  $$("#am-all [data-test]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true; b.textContent = "Testing…";
      const r = await amCmd("test", { id: b.dataset.test });
      b.disabled = false; b.textContent = "Test";
      if (r && r.text) toast(r.text, "ok");
    };
  });
  /* Voice */
  $("am-voices-n").textContent = voices.length + " voices";
  $("am-voices").innerHTML = voices.map((v) => {
    const on = d.voice.engine !== "piper" && v.id === d.voice.voice;
    return `<div class="card am-vcard${on ? " sel" : ""}" role="button" tabindex="0" data-voice="${esc(v.id)}" aria-pressed="${on}">
      <div class="am-mtop"><div class="am-grow"><div class="am-mname">${esc(amVoiceName(v.name))}</div><div class="am-faint">${esc(amVoiceNote(v.name))}</div></div>
      <button class="b sm" type="button" data-hear="${esc(v.id)}" aria-label="Hear ${esc(amVoiceName(v.name))}">▶</button></div>
      ${on ? '<span class="am-badge ok">In use</span>' : ""}</div>`;
  }).join("");
  $$("#am-voices [data-hear]").forEach((b) => { b.onclick = (e) => { e.stopPropagation(); amCmd("hear", { voice: b.dataset.hear }, "Playing " + b.getAttribute("aria-label").slice(5)); }; });
  $$("#am-voices [data-voice]").forEach((c) => {
    const pick = () => {
      if (c.classList.contains("sel")) return;
      saveSettings({ tts: { engine: "kokoro", voice: c.dataset.voice } }, true);
      am.data.voice = Object.assign({}, am.data.voice, { engine: "kokoro", voice: c.dataset.voice });
      amRender();
      toast("Jarvis speaks with " + amVoiceName((voices.find((x) => x.id === c.dataset.voice) || {}).name), "ok");
      setTimeout(loadVoices, 600);
    };
    c.onclick = pick;
    c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
  });
  amGemini(d.gemini);
}

/* Talks with: Sanad voice (Kokoro + the list above) | Gemini Live */
function amGemini(g) {
  if (!g) return;
  const vname = g.voice || "";
  $("am-talk-note").textContent = g.talk && g.ready ? "Gemini Live · " + vname + " voice" + (g.error ? " · last error: " + g.error : "")
    : g.ready ? "His own brains and Kokoro voice" : "His own brains and Kokoro voice · Gemini needs a key";
  seg("am-talk", g.talk && g.ready ? "gemini" : "sanad", (v) => {
    if (v === "gemini" && !g.ready) { toast("Add your Gemini key first: Home → Setup.", "err"); amGemini(g); return; }
    amCmd("talk", { engine: v }).then((r) => { if (r && r.text) toast(r.text, r.gemini && r.gemini.talk === (v === "gemini") ? "ok" : "err"); });
  });
  $("am-talk-more").hidden = !(g.talk && g.ready);
  $("am-talk-key").hidden = !!g.ready;
  /* Voice pane: one "His voice" picker that follows Talks with (Kokoro voices | Gemini Live voices) */
  const gem = !!(g.talk && g.ready);
  $("am-voices").hidden = $("am-voices-n").hidden = gem;
  $("am-gvoices").hidden = $("am-gvoices-n").hidden = $("am-voice-for").hidden = !gem;
  $("am-call-row").hidden = !g.ready;
  const callBtn = (on) => {
    $("am-call").textContent = on ? "Hang up" : "Start a live call";
    $("am-call").classList.toggle("danger", on); $("am-call").classList.toggle("primary", !on);
  };
  callBtn(!!(status && status.voice && status.voice.state === "call"));
  $("am-call").onclick = async () => {
    const inCall = !!(status && status.voice && status.voice.state === "call");
    try {
      const r = await api("POST", "/api/live_call/" + (inCall ? "off" : "on"), {}, { timeout: 30000 });
      toast(r.text, r.on === !inCall ? "ok" : "err");
      callBtn(!!r.on);
      if (status && status.voice) status.voice.state = r.on ? "call" : "idle";
    } catch (e) { toast(e.message, "err"); }
    if (typeof refreshStatus === "function") setTimeout(refreshStatus, 500);
  };
  const sel = $("am-gmodel");
  sel.innerHTML = g.models.map((m) => `<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.note)}</option>`).join("");
  sel.value = g.model;
  sel.onchange = () => amCmd("talk", { engine: "", model: sel.value }, "Gemini Live model saved");
  $("am-gvoices-n").textContent = g.voices.length + " voices" + (g.ready ? "" : " · add a Gemini key to hear them");
  $("am-gvoices").innerHTML = g.voices.map((v) => {
    const on = v.id === vname;
    return `<div class="card am-vcard${on ? " sel" : ""}" role="button" tabindex="0" data-gvoice="${esc(v.id)}" aria-pressed="${on}">
      <div class="am-mtop"><div class="am-grow"><div class="am-mname">${esc(v.id)}</div><div class="am-faint">${esc(v.style)} · ${esc(v.who)}</div></div>
      <button class="b sm" type="button" data-ghear="${esc(v.id)}" aria-label="Hear ${esc(v.id)}"${g.ready ? "" : " disabled"}>▶</button></div>
      ${on ? '<span class="am-badge ok">' + (g.talk ? "In use" : "Picked") + "</span>" : ""}</div>`;
  }).join("");
  $$("#am-gvoices [data-ghear]").forEach((b) => {
    b.onclick = async (e) => {
      e.stopPropagation();
      b.disabled = true; b.textContent = "…";
      await amCmd("ghear", { voice: b.dataset.ghear }, "Playing " + b.dataset.ghear);
      b.disabled = false; b.textContent = "▶";
    };
  });
  $$("#am-gvoices [data-gvoice]").forEach((c) => {
    const pick = () => {
      if (c.classList.contains("sel")) return;
      amCmd("talk", { engine: "", voice: c.dataset.gvoice }, "Gemini's voice is " + c.dataset.gvoice + " now");
    };
    c.onclick = pick;
    c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
  });
}

/* Switch ▾ menu */
function amMenu(open) {
  $("am-menu").hidden = !open;
  $("am-switch").setAttribute("aria-expanded", open ? "true" : "false");
}
$("am-switch").onclick = (e) => { e.stopPropagation(); amMenu($("am-menu").hidden); };
document.addEventListener("click", (e) => { if (!$("am-menu").hidden && !e.target.closest(".am-menu-wrap")) amMenu(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("am-menu").hidden) { amMenu(false); $("am-switch").focus(); } });
$("am-hear").onclick = () => amCmd("hear", { voice: (am.data && am.data.voice.voice) || "bm_george" }, "Playing his voice");

/* Add an API */
function amCatalog() { return (am.data && am.data.catalog) || []; }
function amEntry() { return amCatalog().find((e) => e.id === $("am-service").value) || {}; }
function amService() {
  const e = amEntry();
  $("am-url").value = e.url || "";
  $("am-url-f").hidden = !(e.id === "custom" || e.local === true);
  $("am-key").disabled = e.local === true;
  $("am-key").placeholder = e.local === true ? "Not needed: it runs on this PC" : "Paste the API key";
  $("am-model").value = e.model || "";
  $("am-model-list").innerHTML = "";
  amMsg("", "");
}
function amMsg(kind, text) { const m = $("am-msg"); m.className = "am-msg " + kind; m.textContent = text; }
function amForm() { return { service: $("am-service").value, url: $("am-url").value.trim(), key: $("am-key").value.trim(), model: $("am-model").value.trim() }; }
async function amAddOpen(open) {
  $("am-add").hidden = !open;
  if (!open) return;
  if (!am.data) await amLoad();
  const sel = $("am-service");
  if (!sel.options.length) {
    sel.innerHTML = amCatalog().map((e) => `<option value="${esc(e.id)}">${esc(e.label)} · ${esc(e.note)}</option>`).join("");
    sel.value = "gemini";              /* Groq is built in already (sanad/groq.key); Gemini has a free tier */
    sel.onchange = amService;
    amService();
  }
  $("am-add").scrollIntoView({ block: "nearest" });
  sel.focus();
}
$("am-add-btn").onclick = () => amAddOpen(true);
$("am-add-close").onclick = () => amAddOpen(false);
$("am-load").onclick = async function () {
  const f = amForm();
  if (!f.url) return amMsg("err", "Write the address first.");
  this.disabled = true; amMsg("", "Asking the service for its models…");
  try {
    const r = await api("POST", "/api/admin/ai-models/list", f, { timeout: 30000 });
    $("am-model-list").innerHTML = r.models.map((m) => `<option value="${esc(m)}">`).join("");
    if (!f.model && r.models.length) $("am-model").value = r.models[0];
    amMsg(r.models.length ? "ok" : "err", r.models.length ? r.models.length + " models found: pick one in the Model box." : "It answered but listed no models: type the name.");
  } catch (e) { amMsg("err", e.message); }
  finally { this.disabled = false; }
};
$("am-test").onclick = async function () {
  const f = amForm();
  if (!f.model) return amMsg("err", "Pick a model first.");
  this.disabled = true; amMsg("", "Testing " + f.model + "…");
  try { amMsg("ok", (await api("POST", "/api/admin/ai-models/test", f, { timeout: 45000 })).text); }
  catch (e) { amMsg("err", "Didn't work: " + e.message); }
  finally { this.disabled = false; }
};
$("am-save").onclick = async function () {
  this.disabled = true;
  try {
    const r = await api("POST", "/api/admin/ai-models/save", amForm(), { timeout: 30000 });
    am.data = r; amRender();
    $("am-key").value = "";
    amAddOpen(false);
    toast(r.text || "Added", "ok");
  } catch (e) { amMsg("err", e.message); }
  finally { this.disabled = false; }
};

/* On this PC: model apps answering here */
async function amScan() {
  am.scanned = true;
  const box = $("am-found");
  box.innerHTML = '<p class="hint">Looking for model apps on this PC…</p>';
  $("am-scan").disabled = $("am-find").disabled = true;
  let servers;
  try { servers = (await api("POST", "/api/admin/ai-models/scan", { extra: $("am-extra").value.trim() }, { timeout: 20000 })).servers; }
  catch (e) { box.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
  finally { $("am-scan").disabled = $("am-find").disabled = false; }
  if (!servers.length) {
    box.innerHTML = `<p class="am-rname">No model app is running on this PC.</p><ol class="hint am-steps">
      <li>Install Ollama (ollama.com) or LM Studio (lmstudio.ai). Jarvis's own Bionic counts too.</li>
      <li>Get a model, e.g. in a terminal: <code>ollama pull qwen3:8b</code></li>
      <li>Keep the app open and press “Scan again”.</li></ol>`;
    return;
  }
  const s = (cfg && cfg.settings.brain) || {}, first = am.data && am.data.chain[0];
  box.innerHTML = servers.map((srv, si) => `<div class="am-srv"><div class="am-faint">${esc(srv.label)} · ${esc(srv.url)}</div>`
    + (srv.models.length ? srv.models.slice(0, 12).map((m) => {
      const using = srv.bionic ? first && first.id === "gemma" && (s.local_model || "") === m : first && first.detail === m && first.kind === "local";
      return `<div class="am-lrow"><span class="am-grow am-rname">${esc(m)}</span>${using ? '<span class="am-badge ok">Answers first</span>'
        : `<button class="b sm primary" type="button" data-srv="${si}" data-model="${esc(m)}">Use</button>`}</div>`;
    }).join("") : '<p class="hint">Running, but no models are loaded in it yet.</p>') + "</div>").join("");
  $$("#am-found [data-srv]").forEach((b) => {
    b.onclick = async () => {
      const srv = servers[+b.dataset.srv];
      b.disabled = true;
      const r = await amCmd("uselocal", { url: srv.url, model: b.dataset.model, bionic: !!srv.bionic }, b.dataset.model + " answers first now");
      if (r) amScan();
      else b.disabled = false;
    };
  });
}
$("am-scan").onclick = amScan;
$("am-find").onclick = amScan;
$("am-extra").onkeydown = (e) => { if (e.key === "Enter") amScan(); };
/* Brain → Advanced (backups, local model, API keys) remembers open/closed in this browser (2026-12-09) */
(function () {
  const el = $("am-adv");
  if (!el) return;
  try { el.open = localStorage.getItem("sanad-brain-adv") === "1"; } catch (e) { /* private window: closed */ }
  el.addEventListener("toggle", () => { try { localStorage.setItem("sanad-brain-adv", el.open ? "1" : "0"); } catch (e) { /* not kept */ } });
})();
