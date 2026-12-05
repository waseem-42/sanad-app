"use strict";
/* Sanad admin page, part 4 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ voice */
const V_ROUTE = { custom: "Custom provider", quick: "Quick", gemma: "Local", local: "Local", groq: "Groq", claude: "Claude", haiku: "Claude", codex: "Codex",
  "pc sound": "Quick", speaker: "Quick", button: "Quick", command: "Quick", repeat: "Quick",
  approval: "Quick", power: "Quick", adhan: "Quick" };
const V_AI = ["custom", "gemma", "local", "groq", "claude", "haiku", "codex"];
/* answers that mean Jarvis didn't get it: the bubble is marked and what you said gets a Fix button */
const V_MISS = /^Sorry, I didn't (catch|get|do) that|^Sorry, I didn't catch|^I couldn't find a command called/;
let vSec = "brain", vAskLast = "", vWarmed = 0;
try { vSec = localStorage.getItem("sanad-v-sec") || "brain"; } catch (e) {}
function vSection(s) {
  /* 3 tabs since 2026-12-04: Typing lives under Voice & typing, "What you can say" is a fold in the conversation */
  if (s === "typing") s = "voice";
  if (["brain", "voice", "memory"].indexOf(s) < 0) s = "brain";
  vSec = s; $("tab-voice").dataset.sec = s;
  seg("v-sec", s, vSection);
  try { localStorage.setItem("sanad-v-sec", s); } catch (e) {}
}
vSection(vSec);
let vPartialText = "", vPartialFor = -1, vWaiting = false, vStick = true, vLastChatKey = "", vRefT = 0, vSending = false, vBrainBusy = false;
let vTalking = false, vTalkTimer, vLooking = false;
const vCloud = $("brand-cloud").cloneNode(true);
vCloud.id = "v-live-cloud";
vCloud.querySelector("title").remove();
vCloud.removeAttribute("role");
vCloud.removeAttribute("aria-label");
$("v-cloud-slot").append(vCloud);
for (const cloud of [vCloud, $("brand-cloud"), $("mchip-cloud")]) {
  const mouth = document.createElementNS("http://www.w3.org/2000/svg", "ellipse");
  for (const [key, value] of Object.entries({ class: "mouth", cx: 32.5, cy: 42.5, rx: 3.2, ry: 2.4 })) mouth.setAttribute(key, value);
  cloud.querySelector(".body").append(mouth);
}
function vLiveMessage(m) {
  if (m.type === "screen_look") vLooking = !!m.active;
  else {
    clearTimeout(vTalkTimer);
    vTalking = m.type === "talking" && m.ms > 0;
    if (vTalking) vTalkTimer = setTimeout(() => { vTalking = false; vRenderLive(); }, m.ms);
  }
  vRenderLive();
}
function vRenderLive() {
  const voice = status?.voice, night = !!status?.night?.active;
  const st = !wsOk ? (wsEver || document.body.classList.contains("hub-down") ? "offline" : "connecting")
    : !voice ? "loading" : !voice.enabled ? "off" : voice.state;
  const mood = st === "offline" ? "alert" : night ? "sleep" : ["recording", "dictating"].includes(st) ? "listen"
    : vTalking && wsOk ? "talk" : st === "thinking" ? "think" : ["off", "loading", "connecting"].includes(st) ? "sleep" : "idle";
  const label = mood === "talk" ? "Speaking" : night && wsOk ? "Asleep" :
    st === "offline" ? "Hub offline" : st === "connecting" ? "Connecting…" : VOICE_LABEL[st] || st;
  vCloud.setAttribute("class", "cloud m-" + mood);
  setPill("v-state", ({ alert: "bad", idle: "ok", listen: "busy", think: "busy", talk: "busy" })[mood] || "", label);
  $("v-look-live").hidden = !wsOk || !vLooking;
  brandVoice(st, night, mood);
}
const vTitle = (m) => { m = m || "sonnet"; return m[0].toUpperCase() + m.slice(1); };
const vSecs = (s) => (s < 10 ? s.toFixed(1) : Math.round(s)) + " s";
/* Route attribution belongs to the reply. Timing proximity can match an unrelated answer. */
function vAnswerFor(it, prev) {
  const source = it.source || it.route;
  const secs = it.secs ?? (prev && prev.type === "heard" && it.ts - prev.ts < 90 ? it.ts - prev.ts : null);
  return { route: Object.hasOwn(V_ROUTE, source) ? source : "", secs };
}
function vMeta(it, prev) {
  const a = vAnswerFor(it, prev);
  return (a.route ? `<span class="vr ${esc(a.route)}" title="Answered by">${V_ROUTE[a.route]}</span>` : "")
    + (it.looked_at_screen ? '<span class="vr look-meta">Looked at the screen</span>' : "")
    + (a.secs != null ? `<span class="vr${a.secs > 8 ? " slow" : ""}" title="From what you said to the answer">${vSecs(a.secs)}</span>` : "");
}
const vChatKey = (item) => `${item.type}:${item.ts}:${item.text}`;
function vChatItems() {
  const relevant = (status ? status.history : []).filter((i) => ["heard", "reply", "agent_result", "toast", "screen"].includes(i.type));
  const all = Array.from(new Map(relevant.map((i) => [vChatKey(i), i])).values());
  /* a phone toast right after something you said is the answer to a silent command (typing, key presses) */
  return all.filter((it, k) => it.type !== "toast" || (all[k - 1] && all[k - 1].type === "heard" && it.ts - all[k - 1].ts < 30));
}
function vDay(ts) {
  const d = new Date(ts * 1000), t = new Date(), y = new Date(Date.now() - 864e5);
  return d.toDateString() === t.toDateString() ? "Today" : d.toDateString() === y.toDateString() ? "Yesterday"
    : d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
}
function vMissed(i) { return i && i.type !== "heard" && V_MISS.test(i.text || ""); }
/* one line over the chat: how Jarvis did in the last 24 h (from the same history) */
function renderVStats(list) {
  const el = $("v-stats"); if (!el) return;
  const since = Date.now() / 1000 - 864e5 / 1000, recent = list.filter((i) => i.ts >= since);
  const asked = recent.filter((i) => i.type === "heard").length;
  if (!asked) { el.innerHTML = ""; return; }
  const answers = recent.map((i, k) => (i.type === "heard" || i.type === "screen" ? null : { i, a: vAnswerFor(i, recent[k - 1]) })).filter((x) => x && x.a.route);
  const ai = answers.filter((x) => V_AI.includes(x.a.route) && x.a.secs != null).map((x) => x.a.secs).sort((a, b) => a - b);
  const instant = answers.filter((x) => !V_AI.includes(x.a.route) && x.a.route !== "limit" && x.a.secs === 0).length;
  const missed = recent.filter(vMissed).length;
  const parts = [`<b>${asked}</b> asked in 24 h`];
  if (answers.length) parts.push(`<b>${Math.round(100 * instant / answers.length)}%</b> instant`);
  if (ai.length) parts.push(`AI usually <b>${vSecs(ai[Math.floor(ai.length / 2)])}</b>` + (ai[ai.length - 1] > 15 ? ` <span class="warn">(slowest ${vSecs(ai[ai.length - 1])})</span>` : ""));
  parts.push(missed ? `<span class="warn"><b>${missed}</b> not understood</span>` : `nothing missed`);
  el.innerHTML = parts.join(`<span class="sep">·</span>`);
}
function vRecentChips(list) {   /* the last things you said, to send again; examples until there are some */
  const seen = new Set(), mine = [];
  for (let k = list.length - 1; k >= 0 && mine.length < 6; k--) {
    const t = list[k].type === "heard" ? (list[k].text || "").trim() : "";
    if (t && t.length <= 40 && !seen.has(t.toLowerCase()) && !vMissed(list[k + 1])) { seen.add(t.toLowerCase()); mine.push(t); }
  }
  const ex = mine.length ? mine : ["what are my AIs doing?", "what are my reminders", "prayer time"];
  const html = `<span class="dim v-ex-l">${mine.length ? "Send again" : "Try"}</span>` + ex.map((t) => `<button type="button" class="chip">${esc(t)}</button>`).join("");
  const box = $("v-examples");
  if (box.dataset.h !== html) { box.dataset.h = html; box.innerHTML = html; $$("#v-examples .chip").forEach((c) => c.onclick = () => vAsk(c.textContent)); }
}
function vFix(text) {   /* "Fix": Apps & words → a new correction row starting with what Whisper wrote */
  show("apps"); window.scrollTo(0, 0);
  setTimeout(() => {
    if (typeof fixEd === "undefined" || !fixEd) { toast("Open Apps & words once the page has loaded, then try again", "err"); return; }
    fixEd.add(text.replace(/[.?!]+$/, ""), "");
    const f = $("a-fix"); if (f) f.scrollIntoView({ block: "center" });
    toast("Type what you meant on the right");
  }, 50);
}
function vSyncChat(box, rows, follow) {
  const existing = new Map(Array.from(box.children, (el) => [el.dataset.key, el]));
  const anchor = !follow && Array.from(existing.values()).find((el) => el.dataset.key && el.offsetTop + el.offsetHeight > box.scrollTop);
  const offset = anchor ? anchor.offsetTop - box.scrollTop : 0;
  const anchorKey = anchor && anchor.dataset.key;
  const keys = new Set(rows.map(([key]) => key));
  for (const [key, el] of existing) if (!keys.has(key)) el.remove();
  let next = box.firstElementChild;
  for (const [key, markup] of rows) {
    let el = existing.get(key);
    if (!el || el.vMarkup !== markup) {
      const template = document.createElement("template");
      template.innerHTML = markup;
      const fresh = template.content.firstElementChild;
      fresh.dataset.key = key; fresh.vMarkup = markup;
      if (el) { el.replaceWith(fresh); if (el === next) next = fresh; }
      el = fresh;
      existing.set(key, el);
    }
    if (el !== next) box.insertBefore(el, next);
    next = el.nextElementSibling;
  }
  if (follow) box.scrollTop = box.scrollHeight;
  else if (keys.has(anchorKey)) box.scrollTop = existing.get(anchorKey).offsetTop - offset;
}
function renderChat() {
  const box = $("chat"); if (!box || !status) return;
  const near = vStick || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const history = vChatItems(), list = history.slice(-60);
  let day = "";
  const rows = [];
  list.forEach((i, k) => {
    const d = new Date(i.ts * 1000).toDateString();
    const key = vChatKey(i);
    if (d !== day) { day = d; rows.push(["day:" + d, `<div class="bubble sys">${esc(vDay(i.ts))}</div>`]); }
    if (i.type === "heard") {
      const miss = vMissed(list[k + 1]);
      rows.push([key, `<div class="bubble me${miss ? " miss" : ""}"><div dir="auto">${esc(i.text)}</div><small>${miss ? `<button class="vfix" data-fix="${esc(i.text)}" title="Jarvis misheard this? Teach him what you meant">Fix</button>` : ""}${hhmmss(i.ts)}</small></div>`]);
    } else if (i.type === "screen") {   /* what Jarvis looked at: a small copy; gone after 30 looks / a week */
      const src = "/api/admin/seen/" + encodeURIComponent(i.img || "");
      rows.push([key, `<div class="bubble bot shot"><a href="${src}" target="_blank" rel="noopener" aria-label="Open full-size screenshot"><img src="${src}" alt="${esc(i.text)}" loading="lazy" onerror="this.closest('a').outerHTML='<div class=&quot;gone&quot;>Screenshot no longer kept (only the last 30, for a week)</div>'"></a><small><time>${hhmmss(i.ts)}</time><span class="vr look-meta" title="${esc(i.text)}">Looked at the screen</span></small></div>`]);
    } else {
      rows.push([key, `<div class="bubble bot${vMissed(i) ? " miss" : ""}"><div dir="auto">${esc(i.type === "agent_result" ? i.who + ": " + i.text : i.text)}</div><small><time>${hhmmss(i.ts)}</time>${i.type === "toast" ? `<span class="vr" title="Typed or pressed keys: not spoken">silent</span>` : ""}${vMeta(i, list[k - 1])}</small></div>`]);
    }
  });
  renderVStats(history); vRecentChips(list);
  const last = list[list.length - 1], now = Date.now() / 1000, v = status.voice, st = v.enabled ? v.state : "off";
  const dots = `<span class="dots"><i></i><i></i><i></i></span>`;
  vWaiting = false;
  /* fresh answer: fetch status once so its route/time chip (brain.answers) shows right away */
  if (last && last.type !== "heard" && now - last.ts < 5 && vRefT < last.ts) { vRefT = last.ts; setTimeout(refreshStatus, 400); }
  /* a screenshot he just took doesn't answer what you said: still thinking after it */
  const asked = last && last.type === "screen" ? list[list.length - 2] : last;
  if (asked && asked.type === "heard" && now - asked.ts < 45) {
    vWaiting = true;
    const part = vPartialFor === asked.ts ? esc(vPartialText) + " " : "";
    rows.push(["waiting", `<div class="bubble bot wait" aria-hidden="true"><div dir="auto">${part}${dots}</div><small>${part ? "answering" : "thinking"} · ${Math.max(0, Math.round(now - asked.ts))} s</small></div>`]);
  } else if (st === "recording") rows.push(["waiting", `<div class="bubble me wait">Listening ${dots}</div>`]);
  else if (st === "thinking") rows.push(["waiting", `<div class="bubble me wait">Transcribing ${dots}</div>`]);
  if (!rows.length) rows.push(["empty", `<div class="empty">No conversation yet. Say “Hey Jarvis” near the phone, or type below.</div>`]);
  const newest = last ? vChatKey(last) : "";
  vSyncChat(box, rows, near);
  if (near) $("v-jump").hidden = true;
  else if (newest && newest !== vLastChatKey) $("v-jump").hidden = false;
  vLastChatKey = newest; vStick = false;
}
function vPartial(text) {   /* Gemma streams: show the answer while it is being written */
  const h = status && status.history.filter((i) => i.type === "heard").pop();
  vPartialText = text; vPartialFor = h ? h.ts : -1;
  if (tab === "voice") renderChat();
}
async function vAsk(text) {
  if (vSending) return false;
  const button = $("v-ask-go");
  vSending = button.disabled = true;
  button.textContent = "Sending…";
  vStick = true;
  try {
    await api("POST", "/api/ask", { text });
    vAskLast = text;
    return true;
  } catch (e) {
    toast("Couldn't send: " + e.message, "err");
    return false;
  } finally {
    vSending = button.disabled = false;
    button.textContent = "Send";
  }
}
setInterval(() => { if (tab === "voice" && vWaiting) renderChat(); }, 1000);
/* Jarvis tab: mic + brain + voice-output state (called from renderVoice) */
/* One list: the phone's mic + every PC mic. Values: "phone" | "pc:<device name>" ("pc:" = Windows default). */
function fillMicPick() {
  const s = cfg.settings, mics = cfg.mic_devices || [], md = s.pc_mic_device || "";
  const cur = s.mic === "pc" ? "pc:" + md : "phone";
  const opt = (v, label) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(label)}</option>`;
  let h = opt("phone", `Phone mic (${cfg.phone_name || "phone"})`);
  h += mics.map((d) => opt("pc:" + d, d + (d === cfg.mic_default ? "  · Windows default" : ""))).join("");
  if (md && !mics.includes(md)) h += opt("pc:" + md, md + " (not found)");
  h += opt("pc:", "Whatever Windows uses" + (cfg.mic_default ? ` (now ${cfg.mic_default})` : ""));
  $("v-mic-pick").innerHTML = h;
  $("v-mic-pick").onchange = (e) => {
    const v = e.target.value, patch = v === "phone" ? { mic: "phone" } : { mic: "pc", pc_mic_device: v.slice(3) };
    Object.assign(cfg.settings, patch);
    saveSettings(patch, true);
    $("v-mic-note").textContent = "Switching…";
  };
  vMicMeter();
}
let vMicT = null;
function vMicMeter() {
  clearTimeout(vMicT);
  const card = $("v-mic-pick");
  if (!card || tab !== "voice" || document.hidden || !card.offsetParent) { vMicT = setTimeout(vMicMeter, 1000); return; }
  api("GET", "/api/admin/mic-level").then((m) => {
    const pct = Math.min(100, Math.round(Math.sqrt(m.level / 6000) * 100));   /* sqrt: speech lands mid-bar */
    $("v-mic-bar").style.width = pct + "%";
    $("v-mic-bar").classList.toggle("hot", pct > 12);
    $("v-mic-lvl").textContent = m.live ? pct + "%" : "—";
    const p = m.pc || {};
    let note = "";
    if (m.source === "pc") note = p.error ? "Problem: " + p.error : p.on ? "" : "Opening the mic…";
    else if (!m.live) note = "No audio from the phone (Sanad page closed or screen off?)";
    $("v-mic-note").textContent = note;
  }).catch(() => {}).finally(() => { vMicT = setTimeout(vMicMeter, 250); });
}
function renderVoiceTab() {
  if (!status || !$("v-mic")) return;
  const v = status.voice, q = status.mic ? status.mic.quiet_s : null, n = status.night || {};
  if (status.mic && status.mic.source === "pc") {
    const p = status.mic.pc || {};
    let c = "ok", t = `PC mic: live audio (${p.device || "Windows default"})`;
    if (!v.enabled) { c = ""; t = "PC mic: not listening (switched off)"; }
    else if (n.active && n.style === "off") { c = ""; t = "PC mic: asleep (night mode)"; }
    else if (v.state === "loading") { c = "warn"; t = "Loading the speech models…"; }
    else if (p.error) { c = "bad"; t = "PC mic: " + p.error; }
    else if (!p.on) { c = "warn"; t = "PC mic: opening…"; }
    $("v-mic").innerHTML = `<span class="dotc ${c}"></span><span>${esc(t)}</span>`;
    vBrainUi();
    if (cfg) vSpeakerUi(cfg.settings.speaker);
    if (tab === "voice") renderChat();
    return;
  }
  let cls = "ok", txt = "Phone mic: live audio";
  if (!status.pages) { cls = "bad"; txt = "Phone mic: the Sanad page is closed on the phone"; }
  else if (!v.enabled) { cls = ""; txt = "Phone mic: connected, not listening (switched off)"; }
  else if (n.active && n.style === "off") { cls = ""; txt = "Phone mic: asleep (night mode)"; }
  else if (v.state === "loading") { cls = "warn"; txt = "Loading the speech models…"; }
  else if (q == null || q > 60) { cls = "warn"; txt = q == null ? "Phone mic: no audio yet" : `Phone mic: no audio for ${dur(q)} (phone screen off?)`; }
  $("v-mic").innerHTML = `<span class="dotc ${cls}"></span><span>${esc(txt)}</span>`;
  vBrainUi();
  if (cfg) vSpeakerUi(cfg.settings.speaker);
  if (tab === "voice") renderChat();
}
function vLastAnswer() {
  const list = vChatItems();
  for (let k = list.length - 1; k >= 0; k--) {
    if (["reply", "toast"].includes(list[k].type)) return { ts: list[k].ts, ...vAnswerFor(list[k], list[k - 1]) };
  }
  return null;
}
function vBrainUi() {
  const br = status.brain || {}, s = (cfg && cfg.settings.brain) || {};
  const engine = br.engine || s.engine || "gemma", model = "Claude " + vTitle(br.claude_model || s.claude_model);
  let cls, label, now;
  const gm = (br.groq_models || []), gName = (gm.find((m) => m.id === br.groq_model) || {}).name || "Groq";
  const gBusy = gm.filter((m) => m.busy_s > 0);
  if (engine.startsWith("provider:")) {
    cls = ""; label = br.engine_name || "Custom provider";
    now = "Questions go to " + esc(label) + ". If unavailable, Jarvis tries the local server, then Claude.";
  } else if (engine === "groq") {
    const backup = br.server ? esc(localName()) : model;
    cls = !br.groq_ready ? "bad" : gBusy.length === gm.length ? "warn" : "ok";
    label = !br.groq_ready ? "Groq · no key" : gName + (gBusy.length === gm.length ? " · limit, back soon" : " · ready");
    now = !br.groq_ready ? `Groq is picked, but there's no key in <code>sanad/groq.key</code>, so <b>${backup}</b> answers.`
      : `Questions go to <b>${esc(gName)}</b> on Groq (~1 s per answer). Out of the free minute limit: the other Groq models, then ${backup}.`;
    if (br.groq_ready && gBusy.length) now += `<br>Waiting out the limit: ${gBusy.map((m) => esc(m.name) + " " + m.busy_s + " s").join(", ")}.`;
  } else if (engine === "claude") {
    cls = br.claude_alive ? "ok" : "warn"; label = model + (br.claude_alive ? " · ready" : " · starting");
    now = `Questions go to <b>${model}</b>, kept open (~1 s per answer). If it fails: ${esc(localName())}, then one-shot Claude Haiku.`;
  } else if (!br.server) {
    cls = "warn"; label = "Bionic closed · " + model;
    now = `Bionic isn't running, so <b>${model}</b> answers instead of ${esc(localName())}. The hub starts Bionic by itself (hidden); if it doesn't come up, open it.`;
  } else {
    const ln = localName();
    cls = br.loaded ? "ok" : ""; label = br.loaded ? ln + " · loaded" : ln + " · unloaded";
    now = br.loaded ? `Questions go to <b>${esc(ln)}</b>, loaded on the GPU${br.context ? ` (${br.context} ctx)` : ""}.`
      : `Questions go to <b>${esc(ln)}</b>. It's unloaded and starts loading on “Hey Jarvis” (a few seconds extra).`;
  }
  setPill("v-brain", cls, label);
  const la = vLastAnswer();
  if (la && la.secs != null) now += `<br>Last answer: ${la.route ? `<b>${V_ROUTE[la.route]}</b>, ` : ""}${vSecs(la.secs)}, ${ago(la.ts)}.`;
  $("v-brain-now").innerHTML = now;
  const ct = $("v-cmodel-tag");
  ct.textContent = engine === "claude" ? "answers" : !br.server && engine === "gemma" ? "answers now" : "backup";
  ct.classList.toggle("on", engine === "claude" || (!br.server && engine === "gemma"));
  const gt = $("v-groq-state");
  gt.textContent = !br.groq_ready ? "· no key" : engine === "groq" ? "· answers" : "· not used";
  gt.classList.toggle("on", engine === "groq" && !!br.groq_ready);
  $("v-groq").classList.toggle("v-off", engine !== "groq");
  const gs = $("v-gemma-state");
  gs.textContent = !br.server ? "· Bionic closed" : br.loaded ? "· loaded" : "· unloaded";
  gs.classList.toggle("on", !!br.loaded);
  $("v-brain-load").disabled = vBrainBusy || !br.server || !!br.loaded;
  $("v-brain-unload").disabled = vBrainBusy || !br.loaded;
  $("v-brain-load").title = !br.server ? "Open Bionic first" : br.loaded ? "Already loaded" : "Load " + localName() + " on the GPU now";
}
function vSpeakerUi(sp) {
  const pc = sp !== "phone";
  [["v-dev-f", pc], ["v-vol-f", pc], ["v-volp-f", !pc]].forEach(([id, on]) => {
    $(id).classList.toggle("v-off", !on);
    const t = $(id).querySelector(".v-tag"); if (t) { t.textContent = on ? "in use" : ""; t.classList.toggle("on", on); }
  });
  $("v-test").textContent = "Play a test on the " + (pc ? "PC" : "phone");
  $("v-test-note").textContent = !pc && status && !status.pages ? "The phone page is closed: nothing will play." : "";
}
let savedProviders = [];
function providerForm() {
  const row = savedProviders.find(p => p.id === $("provider-pick").value) || {};
  ["name", "model", "url"].forEach(k => { $("provider-" + k).value = row[k] || ""; });
  $("provider-key").value = ""; $("provider-clear").checked = false;
  $("provider-key").placeholder = row.has_key ? "Saved key ••••" + row.suffix + " (leave blank to keep)" : "Optional for local servers";
  $("provider-remove").disabled = $("provider-test").disabled = !row.id;
}
function brainChoices() {
  seg("v-engine", cfg.settings.brain.engine, v => {
    saveSettings({ brain: { engine: v } }, true);
    setTimeout(refreshStatus, 800);
  });
}
async function loadProviders(select) {
  brainChoices();
  try {
    savedProviders = (await api("GET", "/api/admin/providers")).providers;
    const picker = $("provider-pick"), old = picker.value;
    picker.innerHTML = '<option value="">Add a provider</option>';
    $$("#v-engine [data-provider]").forEach(b => b.remove());
    savedProviders.forEach(p => {
      picker.add(new Option(p.name, p.id));
      const b = document.createElement("button");
      b.dataset.v = "provider:" + p.id; b.dataset.provider = ""; b.textContent = p.name;
      $("v-engine").appendChild(b);
    });
    picker.value = select === undefined ? old : select;
    if (select !== undefined) providerForm();
    brainChoices();
  } catch (e) { $("provider-msg").textContent = e.message; }
}
$("provider-pick").onchange = () => { $("provider-msg").textContent = ""; providerForm(); };
["save", "test", "remove"].forEach(cmd => {
  $("provider-" + cmd).onclick = async function () {
    const id = $("provider-pick").value;
    if (cmd === "remove" && !await confirmDialog("Remove this provider and its saved key?", { ok: "Remove", danger: true })) return;
    const body = { id };
    if (cmd === "save") {
      ["name", "model", "url", "key"].forEach(k => { body[k] = $("provider-" + k).value; });
      body.clear_key = $("provider-clear").checked;
    }
    this.disabled = true;
    $("provider-msg").textContent = cmd === "test" ? "Waiting for a short reply…" : "Saving changes…";
    try {
      const r = await api("POST", "/api/admin/providers/" + cmd, body);
      if (cmd === "remove" && cfg.settings.brain.engine === "provider:" + id) cfg.settings.brain.engine = "gemma";
      if (cmd !== "test") await loadProviders(cmd === "save" ? r.provider.id : "");
      $("provider-msg").textContent = r.text || (cmd === "save" ? "Saved. Select its name under Thinks with to use it." : "Provider removed.");
      refreshStatus();
    } catch (e) { $("provider-msg").textContent = e.message; }
    finally { this.disabled = cmd !== "save" && !$("provider-pick").value; }
  };
});
function fillVoice() {
  const s = cfg.settings;
  seg("v-speaker", s.speaker, (v) => saveSettings({ speaker: v }));
  $("v-device").innerHTML = `<option value="">Windows default</option>` + cfg.audio_devices.map((d) => `<option${d === s.audio_device ? " selected" : ""}>${esc(d)}</option>`).join("")
    + (s.audio_device && !cfg.audio_devices.includes(s.audio_device) ? `<option selected>${esc(s.audio_device)}</option>` : "");
  $("v-device").onchange = (e) => saveSettings({ audio_device: e.target.value }, true);
  fillMicPick();
  $("v-volume").value = s.voice_volume; $("v-vol-val").textContent = s.voice_volume + "%";
  $("v-volume").oninput = (e) => { $("v-vol-val").textContent = e.target.value + "%"; saveSettings({ voice_volume: +e.target.value }); };
  const vp = s.voice_volume_phone ?? s.voice_volume;
  $("v-volume-phone").value = vp; $("v-volp-val").textContent = vp + "%";
  $("v-volume-phone").oninput = (e) => { $("v-volp-val").textContent = e.target.value + "%"; saveSettings({ voice_volume_phone: +e.target.value }); };
  loadVoices();
  $("v-test").onclick = async () => { saveSettings({}, true); await new Promise((r) => setTimeout(r, 150)); run(api("POST", "/api/admin/test-voice"), "Playing a test sentence"); };
  seg("v-dict-lang", s.dictation_language || "en", (v) => saveSettings({ dictation_language: v }));
  seg("v-reply", s.reply_display || "big", (v) => saveSettings({ reply_display: v }));
  seg("v-unload", String((s.brain || {}).idle_unload_minutes ?? 10), (v) => saveSettings({ brain: { idle_unload_minutes: +v } }));
  $("v-chime").checked = s.wake_sound !== false;
  $("v-chime").onchange = (e) => saveSettings({ wake_sound: e.target.checked }, true);
  loadProviders();
  seg("v-gmodel", (s.brain || {}).groq_model || "openai/gpt-oss-120b", (v) => { saveSettings({ brain: { groq_model: v } }, true); toast("Groq answers with " + $("v-gmodel").querySelector(".on").textContent); setTimeout(refreshStatus, 800); });
  seg("v-vision", (s.vision || {}).engine || "claude", (v) => { saveSettings({ vision: { engine: v } }, true); toast("Jarvis sees the screen with " + ({ codex: "Codex", local: "the local model (free)" }[v] || "Claude")); });
  seg("v-cmodel", (s.brain || {}).claude_model || "sonnet", (v) => { saveSettings({ brain: { claude_model: v } }, true); toast("Switching to " + v + "…"); setTimeout(refreshStatus, 6000); });
  $("v-dict").onclick = () => run(api("POST", "/api/dictation/" + (status.voice.state === "dictating" ? "off" : "on")));
  const brainCmd = async (c) => {
    if (vBrainBusy) return;
    const button = $("v-brain-" + c), label = button.textContent;
    vBrainBusy = true;
    button.textContent = c === "load" ? "Loading…" : "Unloading…";
    vBrainUi();
    try {
      await run(api("POST", "/api/admin/brain/" + c).then((r) => {
        status.brain = { ...(status.brain || {}), ...r.brain };
        renderVoice();
        return r;
      }));
    } finally {
      button.textContent = label;
      vBrainBusy = false;
      vBrainUi();
    }
  };
  $("v-brain-unload").onclick = () => brainCmd("unload");
  $("v-brain-load").onclick = () => brainCmd("load");
  $("v-lmodel").onchange = (e) => { saveSettings({ brain: { local_model: e.target.value } }, true); toast("Next answer uses " + (e.target.selectedOptions[0].textContent.split(" · ")[0])); setTimeout(loadModels, 1500); };
  $("v-mem-go").onclick = () => memAdd();
  $("v-mem-add").onkeydown = (e) => { if (e.key === "Enter" && !e.isComposing) memAdd(); };
  const pw = s.power || {};
  $("pw-shut").checked = pw.follow_shutdown !== false; $("pw-disp").checked = !!pw.follow_display;
  $("pw-shut").onchange = (e) => saveSettings({ power: { follow_shutdown: e.target.checked } }, true);
  $("pw-disp").onchange = (e) => saveSettings({ power: { follow_display: e.target.checked } }, true);
  const idle = (s.phone || {}).idle_dim ?? 50;
  $("ph-idle").value = idle; $("ph-idle-val").textContent = idle >= 100 ? "no change" : idle + "%";
  $("ph-idle").oninput = (e) => { const v = +e.target.value; $("ph-idle-val").textContent = v >= 100 ? "no change" : v + "%"; saveSettings({ phone: { idle_dim: v } }); };
  seg("v-dict-timeout", String(s.dictation_timeout_minutes ?? 10), (v) => saveSettings({ dictation_timeout_minutes: +v }, true));
  fillNight();
  $("ph-pcstats").checked = (s.phone_ui || {}).pc_stats === true;
  $("ph-pcstats").onchange = (e) => saveSettings({ phone_ui: { pc_stats: e.target.checked } }, true);
  $("ph-media").checked = (s.phone_ui || {}).now_playing !== false;
  $("ph-media").onchange = (e) => saveSettings({ phone_ui: { now_playing: e.target.checked } }, true);
  $("ph-onair").checked = (s.phone_ui || {}).onair !== false;
  const onairBox = () => $("ph-onair-box").classList.toggle("off", !$("ph-onair").checked);
  $("ph-onair").onchange = (e) => { onairBox(); saveSettings({ phone_ui: { onair: e.target.checked } }, true); };
  onairBox();
  $("ph-onair-ignore").value = (s.onair_ignore || []).join(", ");
  $("ph-onair-ignore").onchange = (e) => {   /* split on commas or new lines, drop blanks and repeats */
    const list = [...new Set(e.target.value.split(/[,\n]/).map((x) => x.trim()).filter(Boolean))];
    e.target.value = list.join(", "); saveSettings({ onair_ignore: list }, true);
  };
  const ap = s.approvals || {};
  $("ap-on").checked = ap.enabled !== false; $("ap-away").checked = !!ap.only_when_away; $("ap-sound").checked = ap.sound !== false;
  const apMore = () => $("ap-more").classList.toggle("off", !$("ap-on").checked);
  apMore();
  $("ap-on").onchange = (e) => { apMore(); saveSettings({ approvals: { enabled: e.target.checked } }, true); };
  $("ap-away").onchange = (e) => saveSettings({ approvals: { only_when_away: e.target.checked } }, true);
  $("ap-sound").onchange = (e) => saveSettings({ approvals: { sound: e.target.checked } }, true);
  seg("ap-timeout", String(ap.timeout_seconds || 300), (v) => saveSettings({ approvals: { timeout_seconds: +v } }, true));
  $("ap-rules-on").checked = ap.rules !== false;
  $("ap-rules-on").onchange = (e) => saveSettings({ approvals: { rules: e.target.checked } }, true);
  $("ap-r-go").onclick = () => apRuleAdd();
  $("ap-r-value").onkeydown = (e) => { if (e.key === "Enter") apRuleAdd(); };
  $("ap-r-kind").onchange = () => { $("ap-r-value").placeholder = { command: "git status", edit: "D:\Projects\my-app", read: "D:\Projects\my-app", fetch: "docs.python.org", tool: "WebSearch" }[$("ap-r-kind").value]; };
  loadRules();
  const lm = (s.memory || {}).learn || "ask";
  seg("v-learn", lm, (v) => saveSettings({ memory: { learn: v } }, true));
  $("q-on").checked = !!(s.quota || {}).enabled;
  $("q-on").onchange = (e) => saveSettings({ quota: { enabled: e.target.checked } }, true);
  const draft = $("v-ask");
  const send = async () => {
    const value = draft.value;
    if (value.trim() && await vAsk(value.trim()) && draft.value === value) draft.value = "";
  };
  draft.disabled = $("v-ask-go").disabled = false;
  $("v-ask-go").onclick = send;
  /* typing = about to ask: the model loads now, not after Send (~5 s after it was idle-unloaded) */
  draft.oninput = () => {
    if (!draft.value.trim() || Date.now() - vWarmed < 60000) return;
    vWarmed = Date.now();
    api("POST", "/api/admin/brain/warm").catch(() => {});
  };
  draft.onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === "Enter") { e.preventDefault(); send(); }
    if (e.key === "ArrowUp" && !draft.value && vAskLast) { e.preventDefault(); draft.value = vAskLast; }
  };
  $$("#tab-voice .says q").forEach((q) => { if (!q.textContent.startsWith("…")) { q.title = "Send it to Jarvis"; q.onclick = () => vAsk(q.textContent); } });
  $("v-jump").onclick = () => { vStick = true; renderChat(); $("chat").focus({ preventScroll: true }); };
  $("chat").onclick = (e) => { const b = e.target.closest(".vfix"); if (b) vFix(b.dataset.fix); };
  $("chat").onscroll = () => { const b = $("chat"); if (b.scrollHeight - b.scrollTop - b.clientHeight < 60) $("v-jump").hidden = true; };
  renderVoiceTab();
}

/* ================================================================ night mode */
let nightToggleBusy = false;
function fillNight() {
  const n = cfg.settings.night || (cfg.settings.night = { enabled: false, start: "00:30", end: "fajr", style: "off" });
  const save = (patch) => { saveSettings({ night: patch }, true); setTimeout(refreshStatus, 900); };
  const sched = () => { $("n-start-field").hidden = !$("n-on").checked; };
  $("n-on").checked = !!n.enabled; sched();
  $("n-on").onchange = (e) => { sched(); save({ enabled: e.target.checked }); };
  $("n-start").value = n.start || "00:30"; $("n-start").onchange = (e) => e.target.value && save({ start: e.target.value });
  const end = n.end || "fajr";
  const kind = ["fajr", "sunrise"].includes(end) ? end : "time";
  $("n-end").value = kind === "time" ? end : "07:00";
  $("n-end").hidden = kind !== "time";
  const nightSeg = (id, value, onPick) => {
    const pressed = (v) => $$("button", $(id)).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
    pressed(value);
    seg(id, value, (v) => { pressed(v); onPick(v); });
  };
  nightSeg("n-endkind", kind, (v) => {
    $("n-end").hidden = v !== "time";
    save({ end: v === "time" ? ($("n-end").value || "07:00") : v });
  });
  $("n-end").onchange = (e) => e.target.value && save({ end: e.target.value });
  nightSeg("n-style", n.style || "off", (v) => save({ style: v }));
  $("n-now").onclick = async () => {
    if (!status || nightToggleBusy) return;
    const on = !(status.night || {}).active;
    nightToggleBusy = true;
    renderNight();
    try {
      status.night = await api("POST", "/api/night/" + (on ? "on" : "off"));
      renderHealth();
      toast(on ? "Night mode started" : "Night mode ended", "ok");
    } catch (e) { toast(e.message, "err"); }
    finally { nightToggleBusy = false; renderNight(); }
  };
  renderNight();
}
function renderNight() {
  const btn = $("n-now");
  btn.disabled = !status || nightToggleBusy;
  if (!status) return;
  const n = status.night || {};
  const mode = n.style === "dim" ? "Dim clock" : "Screen off";
  const label = n.active ? mode + (n.until ? " until " + n.until : "") : n.next_start ? `Starts at ${n.next_start}` : "Off";
  if ($("n-state").lastChild.textContent !== label) setPill("n-state", n.active ? "warn" : "", label);
  btn.textContent = nightToggleBusy ? "Working…" : n.active ? "Wake now" : "Start now";
  renderPills();
}
