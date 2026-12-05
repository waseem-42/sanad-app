"use strict";
/* Sanad admin page, part 2 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ overview */
const FEED_KIND = { heard: "You", reply: "Jarvis", toast: "Phone", agent_result: "Agent", button: "Button", test: "Test", phone: "Phone", voice: "Voice", event: "Event",
  dictation: "Typed", night: "Night", timer: "Timer", brain: "Brain", prayer: "Prayer", network: "Network", pcaudio: "PC sound" };
let feedFilter = "all";
const O_FEED_MAX = 120;
const O_REPLY_ROUTE = { gemma: "Local", local: "Local", claude: "Claude", haiku: "Claude", groq: "Groq",
  codex: "Codex", quick: "Quick", button: "Quick", command: "Quick", repeat: "Quick", speaker: "Quick",
  "pc sound": "Quick", approval: "Quick", power: "Quick" };

function renderHomeState(state) {
  const home = $("tab-overview");
  if (home.dataset.homeState === state) return;
  home.dataset.homeState = state;
  const reason = { loading: "Loading…", error: "Couldn’t load this card", offline: "Hub offline" }[state];
  for (const card of $$(".card", home)) {
    let el = card.querySelector(":scope > .home-state");
    if (!el) {
      el = document.createElement("p");
      el.className = "home-state";
      card.append(el);
    }
    el.textContent = reason ? (card.classList.contains("stat") ? "— · " : "") + reason : "";
    el.hidden = !reason;
  }
}
renderHomeState("loading");
function feedMatch(it, f = feedFilter) {
  const k = it.type === "event" ? it.kind : it.type;
  if (f === "talk") return ["heard", "reply", "agent_result"].includes(k);
  if (f === "buttons") return ["button", "test"].includes(k);
  if (f === "system") return !["heard", "reply", "agent_result", "button", "test"].includes(k);
  return true;
}
/* the kind goes in data-k, not a class: class "phone" picked up the Buttons page's phone-mockup style */
function feedItem(it, fresh) {
  const k = it.type === "event" ? (it.kind || "event") : it.type;
  const text = it.type === "agent_result" ? `${it.who}: ${it.text}` : it.text;
  const source = it.source || it.route;
  const route = k === "reply" && Object.hasOwn(O_REPLY_ROUTE, source) ? O_REPLY_ROUTE[source] : "";
  return `<div class="it${fresh ? " new" : ""}"><span class="t">${hhmmss(it.ts)}</span><span class="k" data-k="${esc(k)}">${esc(FEED_KIND[k] || k)}</span><span class="x"><span dir="auto">${esc(text)}</span>${route ? ` <span class="o-route" title="Answer source">${route}</span>` : ""}</span></div>`;
}
const feedDay = (ts) => { const d = new Date(ts * 1000), t = new Date(); if (d.toDateString() === t.toDateString()) return "Today";
  t.setDate(t.getDate() - 1); return d.toDateString() === t.toDateString() ? "Yesterday" : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }); };
function renderFeedChips() {
  for (const button of $$("#feed-filter [data-f]")) {
    const filter = button.dataset.f;
    button.classList.toggle("on", filter === feedFilter);
    button.setAttribute("aria-pressed", String(filter === feedFilter));
    button.querySelector(".chip-n").textContent = status.history.filter((i) => feedMatch(i, filter)).length;
  }
}
$("feed-filter").onclick = (e) => {
  const button = e.target.closest("[data-f]");
  if (!status || !button || feedFilter === button.dataset.f) return;
  feedFilter = button.dataset.f;
  renderFeed();
  $("feed").scrollTop = 0;
};
function renderFeed(fresh) {
  renderFeedChips();
  const items = status.history.filter((i) => feedMatch(i)).slice(-O_FEED_MAX).reverse();
  let day = "";
  $("feed").innerHTML = items.length ? items.map((i) => {
    const date = new Date(i.ts * 1000).toDateString();
    const sep = date !== day ? `<div class="day" data-day="${esc(date)}">${esc(feedDay(i.ts))}</div>` : "";
    day = date;
    return sep + feedItem(i, i === fresh);
  }).join("")
    : `<div class="empty">${feedFilter === "all" ? "Nothing yet. Say “Hey Jarvis”, press a button, or send a command." : "Nothing here yet."}</div>`;
}
function addFeed(it, fresh) {
  if (!feedMatch(it)) { renderFeedChips(); return; }
  const feed = $("feed"), first = feed.firstElementChild;
  if (!first || first.dataset.day !== new Date(it.ts * 1000).toDateString()) {
    renderFeed(fresh ? it : null);
    return;
  }
  renderFeedChips();
  const top = feed.scrollTop;
  const row = first.nextElementSibling;
  const before = row ? row.getBoundingClientRect().top : 0;
  first.insertAdjacentHTML("afterend", feedItem(it, fresh));
  if (top > 0 && row) feed.scrollTop = top + row.getBoundingClientRect().top - before;
  const rows = $$(".it", feed);
  if (rows.length > O_FEED_MAX) {
    feed.lastElementChild.remove();
    if (feed.lastElementChild.classList.contains("day")) feed.lastElementChild.remove();
  }
}

function renderVoice() {
  if (!status) return;
  const v = status.voice, st = v.enabled ? v.state : "off";
  $("o-voice").textContent = VOICE_LABEL[st] || st;
  const listening = $("o-voice-on");
  listening.checked = v.enabled;
  listening.disabled = listening.classList.contains("busy");
  $("v-on").checked = v.enabled;
  const br = status.brain || {};
  const gName = ((br.groq_models || []).find((m) => m.id === br.groq_model) || {}).name || "Groq";
  if ((br.engine || "").startsWith("provider:")) $("o-brain").textContent = "Brain: " + br.engine_name;
  else if (br.engine === "groq") {
    $("o-brain").textContent = br.groq_ready ? `Brain: ${gName} on Groq (cloud) · ${br.server ? localName() : "Claude"} as backup` : "Brain: Groq picked but no key → backup answers";
  } else if (br.engine === "claude") {
    const name = "Claude " + (br.claude_model || "sonnet")[0].toUpperCase() + (br.claude_model || "sonnet").slice(1);
    $("o-brain").textContent = `Brain: ${name} (${br.claude_alive ? "ready" : "starting…"}) · ${localName()} as backup`;
  } else {
    $("o-brain").textContent = !br.server ? "Brain: Bionic offline → Claude Haiku" : br.loaded ? `Brain: ${localName()} loaded (GPU)` : `Brain: ${localName()} unloaded (loads on demand)`;
  }
  renderVoiceTab();   /* Jarvis tab: brain pill/now line, mic line, chat */
  $("v-dict").textContent = st === "dictating" ? "Stop typing" : "Start typing";
  renderDictation();
  $("v-dict").classList.toggle("danger", st === "dictating"); $("v-dict").classList.toggle("primary", st !== "dictating");
  renderPills();
}
/* typing mode: banner on every tab + what was typed */
function renderDictation() {
  if (!status) return;
  const on = status.voice.enabled && status.voice.state === "dictating";
  $("dict-banner").classList.toggle("on", on);
  const typed = status.history.filter((i) => i.type === "event" && i.kind === "dictation").slice(-6);
  const last = typed.length ? typed[typed.length - 1] : null;
  $("dict-last").textContent = on && last && Date.now() / 1000 - last.ts < 600 ? "Last: " + last.text : "Click into a text box on the PC and talk.";
  $("v-dict-live").innerHTML = typed.filter((i) => Date.now() / 1000 - i.ts < 1800).map((i) => `<div><small>${hhmmss(i.ts)}</small>${esc(i.text)}</div>`).join("");
}
$("dict-stop").onclick = () => run(api("POST", "/api/dictation/off"));

/* health: is everything that Jarvis needs alive? */
/* set innerHTML only when it really changed: live updates (every hook, every second for timers) must not
   rebuild buttons under the mouse or reset scroll; returns true when it rebuilt */
function oSet(el, html) { if (el._oh === html) return false; el._oh = html; el.innerHTML = html; return true; }
const oPending = new Set();
function oSyncActions() {
  for (const button of $$("#tab-overview [data-o-action]")) {
    button.disabled = oPending.has(button.dataset.oAction);
    button.classList.toggle("busy", button.disabled);
  }
}
async function oAction(button, path, { success, rejected } = {}) {
  const key = button.dataset.oAction;
  if (oPending.has(key)) return;
  oPending.add(key);
  oSyncActions();
  try {
    return await run(api("POST", path).then((r) => {
      if (r.ok === false) throw new Error(r.text || rejected || "Request failed");
      return r;
    }), success);
  } finally {
    oPending.delete(key);
    oSyncActions();
  }
}
function renderHealth() {
  if (!status || !$("health")) return;
  const rows = [], lv = [];
  const add = (cls, label, value, extra = "") => {
    lv.push(cls);
    rows.push(`<div class="o-health-row"><dt class="hl"><span class="dotc ${cls}"></span>${label}</dt><dd class="hv"><span>${esc(value)}</span>${extra}</dd></div>`);
  };
  const q = status.mic ? status.mic.quiet_s : null;
  const n = status.night || {};
  const v = status.voice || {};
  add(status.phone_linked ? "ok" : "bad", "Phone link", status.phone_linked ? "Connected" : "Check the USB cable");
  const pm = (status.mic && status.mic.pc) || {};
  if (status.mic && status.mic.source === "pc") {
    if (!v.enabled) add("", "PC mic", "Jarvis is switched off");
    else if (n.active && n.style === "off") add("", "PC mic", "Asleep (night mode)");
    else if (pm.error) add("bad", "PC mic", pm.error);
    else if (!pm.on) add("warn", "PC mic", "Opening…");
    else add("ok", "PC mic", "Live audio (" + (pm.device || "Windows default") + ")");
  }
  else if (!status.pages) add(status.phone_linked ? "warn" : "", "Phone mic", "Sanad page closed",
    status.phone_linked ? `<button class="b sm" data-hp="open" data-o-action="reopen">Reopen</button>` : "");
  else if (!v.enabled) add("", "Phone mic", "Jarvis is switched off");
  else if (n.active && n.style === "off") add("", "Phone mic", "Asleep (night mode)");
  else if (q == null || q > 60) add("warn", "Phone mic", q == null ? "No audio yet" : `No audio for ${dur(q)}`,
    `<button class="b sm" data-hp="reload" data-o-action="reload">Reload page</button>`);
  else add("ok", "Phone mic", "Live audio");
  const br = status.brain || {};
  if ((br.engine || "").startsWith("provider:")) add("ok", "Brain", br.engine_name + " selected");
  else if (br.engine === "groq") add(br.groq_ready ? "ok" : "bad", "Brain", br.groq_ready ? ((br.groq_models || []).find((m) => m.id === br.groq_model) || {}).name + " on Groq" : "Groq: no key in sanad/groq.key");
  else if (br.engine === "claude") add(br.claude_alive ? "ok" : "warn", "Brain", `Claude ${br.claude_model || ""} ${br.claude_alive ? "ready" : "starting"}`);
  else add(br.server ? (br.loaded ? "ok" : "") : "warn", "Brain", br.server ? (br.loaded ? localName() + " loaded" : localName() + " unloaded (loads when called)") : "Bionic offline: Claude Haiku answers instead");
  add(n.active ? "busy" : "", "Night mode", n.active ? `On (${n.style === "dim" ? "dim clock" : "screen off"})${n.until ? " until " + n.until : ""}` : n.next_start ? `Off · starts ${n.next_start}` : "Off",
      n.active ? `<button class="b sm" data-hn="off" data-o-action="night">Wake</button>` : "");
  const bad = lv.filter((c) => c === "bad").length, warn = lv.filter((c) => c === "warn").length;
  const sum = $("o-health-sum");
  sum.className = "right o-hsum " + (bad ? "bad" : warn ? "warn" : "ok");
  const issues = bad + warn;
  const summary = issues ? `${issues} issue${issues === 1 ? "" : "s"}` : "All good";
  if (sum.textContent !== summary) sum.textContent = summary;
  oSet($("health"), rows.join(""));
  renderSchedule();
}
$("health").onclick = async (e) => {
  const button = e.target.closest("[data-o-action]");
  if (!button) return;
  if (button.dataset.hp) {
    const result = await oAction(button, "/api/admin/phone/" + button.dataset.hp);
    if (result) setTimeout(refreshStatus, 3000);
  } else if (await oAction(button, "/api/night/off", { success: "Night mode off" })) {
    refreshStatus();
  }
};

function renderSchedule() {
  const timers = status.timers || [], reminders = status.reminders || [];
  const schedule = $("o-schedule"), cancel = schedule.querySelector("[data-ht]");
  const prayer = status.next_prayer;
  oSet($("o-prayer"), prayer ? `<div class="o-agenda-row"><b>Next prayer · ${esc(prayer.name)}</b><span>${esc(remWhen(prayer.at, false))}</span></div>`
    : `<div class="empty">Prayer time unavailable</div>`);
  cancel.hidden = !timers.length;
  cancel.textContent = timers.length > 1 ? "Cancel all timers" : "Cancel timer";
  oSet($("o-timers"), timers.map(([label, at]) =>
    `<div class="o-agenda-row" role="listitem"><b dir="auto">${esc(label || "Timer")}</b><span class="pill busy"><i></i><span data-ends="${esc(at)}"></span></span></div>`).join(""));
  oSet($("o-reminders"), reminders.length ? reminders.map(([label, at, daily, id], i) =>
    `<div class="o-agenda-row" role="listitem"><div><b dir="auto">${esc(label || "Reminder")}</b><div class="muted">${i === 0 ? "Next reminder · " : ""}${esc(remWhen(at, daily))}</div></div>
      <button class="b sm danger" data-hr="${esc(id)}" data-o-action="reminder-${esc(id)}" aria-label="Delete reminder: ${esc(label || remWhen(at, daily))}">Delete</button></div>`).join("")
    : `<div class="empty" role="listitem">No reminders scheduled</div>`);
  oTickTimers();
  oSyncActions();
}
function oTickTimers() {
  const now = Date.now();
  for (const timer of $$("#o-timers [data-ends]")) {
    const left = Math.max(0, Math.ceil((Number(timer.dataset.ends) - now) / 1000));
    const label = left < 3600 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left` : dur(left) + " left";
    if (timer.textContent !== label) timer.textContent = label;
  }
}
$("o-schedule").onclick = async (e) => {
  const button = e.target.closest("[data-o-action]");
  if (!button) return;
  if (button.hasAttribute("data-hr")) {
    const result = await oAction(button, `/api/admin/reminders/${encodeURIComponent(button.dataset.hr)}/delete`,
      { success: "Reminder deleted", rejected: "This reminder is no longer scheduled." });
    if (result) refreshStatus();
  } else if (await oAction(button, "/api/admin/timers/cancel")) {
    refreshStatus();
  }
};
/* reminder time: "5:30 PM" today, "Tomorrow 9 AM", "Fri 8 PM", "Every day 9 PM" */
function remWhen(ms, daily) {
  const d = new Date(ms), t = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(":00 ", " ");
  if (daily) return "Every day " + t;
  const days = Math.round((new Date(ms).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
  return days === 0 ? t : days === 1 ? "Tomorrow " + t : days < 7 ? d.toLocaleDateString("en-US", { weekday: "short" }) + " " + t
    : d.toLocaleDateString("en-US", { day: "numeric", month: "short" }) + " " + t;
}
/* button feedback while its request runs (no double sends) */
function oBusy(b, p) { b.classList.add("busy"); b.disabled = true; const end = () => { b.classList.remove("busy"); b.disabled = false; }; Promise.resolve(p).then(end, end); return p; }
setInterval(() => { if (tab === "overview" && !document.hidden) oTickTimers(); }, 1000);

async function setListening(on) {
  try { await api("POST", "/api/voice/" + (on ? "on" : "off")); status.voice.enabled = on; renderVoice(); }
  catch (e) { toast(e.message, "err"); }
}
$("o-voice-on").onchange = async (e) => {
  const control = e.currentTarget;
  await oBusy(control, setListening(control.checked));
  control.checked = status.voice.enabled;
};
$("v-on").onchange = (e) => setListening(e.target.checked);

function renderCam() {
  if (!status || !cfg) return;
  const c = status.webcam;
  renderCamTab();
  const error = c.on && /^error\b/.test(c.status);
  const waiting = c.on && (c.status === "waiting for phone" || !status.pages);
  $("o-cam").textContent = !c.on ? "Off" : error ? "Error" : waiting ? "Waiting" : c.status === "live" ? "Live" : "Starting";
  $("o-cam-sub").textContent = !c.on ? "Phone camera → OBS Virtual Camera"
    : error ? "Open Webcam for details" : waiting ? "Waiting for video from the phone"
    : `${cfg.settings.webcam.resolution} · ${cfg.settings.webcam.fps} fps`;
  const button = $("o-cam-btn");
  button.textContent = c.on ? "Stop" : "Start";
  button.disabled = button.classList.contains("busy");
}
async function camSwitch(on) {
  try { const r = await api("POST", "/api/admin/webcam/" + (on ? "on" : "off")); status.webcam.on = r.on; renderCam(); toast(r.text, "ok"); if (on) camPreviewLoop(); }
  catch (e) { toast(e.message, "err"); }
}
$("o-cam-btn").onclick = (e) => oBusy(e.currentTarget, camSwitch(!status.webcam.on).then(refreshStatus));

function renderSessions() {
  if (!status) return;
  const order = { waiting: 0, working: 1, done: 2, idle: 3 };
  const ss = (status.sessions || []).slice().sort((a, b) => ((order[a.state] ?? 9) - (order[b.state] ?? 9)) || (b.ts - a.ts));
  const lbl = { working: "Working", waiting: "Waiting for input", done: "Done", idle: "Idle" };
  const shown = oSessAll ? ss : ss.slice(0, O_SESS_MAX);
  oSet($("sessions"), ss.length ? shown.map((s) => `<div class="sess${s.state === "waiting" ? " waiting" : ""}"><span aria-hidden="true" class="dotc ${s.state === "working" ? "busy" : s.state === "waiting" ? "warn" : s.state === "done" ? "ok" : ""}">${s.state === "waiting" ? "!" : ""}</span>
    <div class="b2"><div><b>${esc(s.agent_name || (s.kind === "codex" ? "Codex" : "Claude"))}</b>${s.kind === "claude" && s.profile && s.profile !== "default" ? " · " + esc(s.profile) : ""}${s.project ? ' · <bdi dir="auto">' + esc(s.project) + "</bdi>" : ""}</div>
    <div class="muted" style="font-size:0.75rem" dir="auto" title="${esc(s.prompt || "")}">${esc(s.prompt || "")}</div></div>
    <div class="st ${esc(s.state)}">${lbl[s.state] || esc(s.state)}<br><span class="dim" title="Since the last session update">${dur(Math.max(0, Math.floor(Date.now() / 1000 - s.ts)))}</span></div></div>`).join("")
    : `<div class="empty">No Claude Code or Codex sessions running</div>`);
  const more = $("o-sess-more");
  more.style.display = ss.length > O_SESS_MAX ? "" : "none";
  more.textContent = oSessAll ? "Show fewer" : `Show all ${ss.length}`;
  oSet($("aiapps"), (status.apps || []).map((a) => `<span class="pill ${a.on ? "ok" : ""}"><i></i><span>${esc(a.name)}${a.on && a.detail ? " · " + esc(a.detail) : a.on ? "" : " off"}</span></span>`).join(""));
  // ideas from PhoneBox: permission prompts, Claude usage, now playing, on air
  const aps = status.approvals || [];
  $("o-appr-card").style.display = aps.length ? "" : "none";
  $("o-appr-n").textContent = aps.length > 1 ? aps.length + " requests" : "";
  oSet($("o-approvals"), aps.map((a) => `<div class="sess"><span class="dotc warn"></span>
    <div class="b2"><div><b>${esc(a.title)}</b> · Claude${a.profile !== "default" ? " " + esc(a.profile) : ""}${a.project ? " — " + esc(a.project) : ""}</div>
    <pre class="muted">${esc(a.detail || "")}</pre></div>
    <div class="row"><button class="b sm" data-ap="${esc(a.id)}" data-o-action="approval-${esc(a.id)}" data-d="deny">Deny</button>${a.always ? `<button class="b sm" data-ap="${esc(a.id)}" data-o-action="approval-${esc(a.id)}" data-d="always" title="Allow ${esc(a.always)} from now on, without asking">Always allow</button>` : ""}<button class="b sm primary" data-ap="${esc(a.id)}" data-o-action="approval-${esc(a.id)}" data-d="allow">Allow</button></div></div>`).join(""));
  oSyncActions();
  const until = (ms) => { if (!ms) return ""; const m = Math.max(0, Math.round((ms - Date.now()) / 60000)); return m < 60 ? m + "m" : m < 2880 ? Math.floor(m / 60) + "h " + (m % 60) + "m" : Math.round(m / 1440) + "d"; };
  oSet($("o-quota"), (status.quota || []).map((p) => `<span class="pill ${p.error ? "" : "ok"}"><i></i><span><b>${esc(p.profile)}</b>${p.plan ? " " + esc(p.plan) : ""}
    ${p.limits && p.limits.length ? p.limits.map((l) => `${esc(l.label)} ${Math.round(l.pct)}%${l.resets ? " (resets in " + until(l.resets) + ")" : ""}`).join(" · ") : esc(p.error || "")}</span></span>`).join(""));
  const md = status.media, oa = status.onair || {};
  oSet($("o-extra"), (md ? `<span class="pill ${md.playing ? "ok" : ""}"><i></i><span>${md.playing ? "Playing" : "Paused"}: ${esc(md.title)}${md.artist ? " — " + esc(md.artist) : ""} · ${esc(md.app)}</span></span>` : "")
    + ((oa.mic || []).length || (oa.cam || []).length ? `<span class="pill bad"><i></i><span>On air: ${esc([...(oa.cam || []), ...(oa.mic || [])].join(", "))}</span></span>` : ""));
  const working = ss.filter((s) => s.state === "working").length, waiting = ss.filter((s) => s.state === "waiting").length;
  $("o-ai").textContent = ss.length;
  oSet($("o-ai-sub"), aps.length ? `<span style="color:var(--warn)">${aps.length} waiting for your OK</span>`
    : ss.length ? `${working} working${waiting ? ` · <span style="color:var(--warn)">${waiting} need you</span>` : ""}` : "None running");
}
const O_SESS_MAX = 6;
let oSessAll = false;
$("o-approvals").onclick = (e) => {
  const button = e.target.closest("[data-ap]");
  if (!button) return;
  const { ap, d } = button.dataset;
  const success = { allow: "Allowed", always: "Allowed and saved as a rule", deny: "Denied" }[d];
  oAction(button, `/api/approval/${encodeURIComponent(ap)}/${d}`, { success, rejected: "This request is no longer pending." });
};
$("o-sess-more").onclick = () => { oSessAll = !oSessAll; renderSessions(); };
$$("#tab-overview [data-jump]").forEach((a) => a.onclick = (e) => {
  e.preventDefault();
  const target = $(a.dataset.jump);
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "start" });
});

$$("[data-phone]").forEach((b) => b.onclick = () => oBusy(b, run(api("POST", "/api/admin/phone/" + b.dataset.phone))).then(() => setTimeout(() => { loadPhone(true); }, 1500)));
$("o-saver").onclick = (e) => {
  if (!status || !status.pages) { toast("Open Sanad on the phone first.", "err"); return; }
  oBusy(e.currentTarget, run(api("POST", "/api/admin/saver-now"), "Screensaver requested for 15 s"));
};
let oPcAudioOn = false;
$("o-pcaudio").onclick = (e) => {
  const on = !oPcAudioOn;
  const request = api("POST", "/api/pcaudio/" + (on ? "on" : "off")).then((r) => {
    renderPcAudio(r.on);
    if (r.on !== on) throw new Error(r.text || "Couldn't change where PC sound plays.");
    return r;
  });
  return oBusy(e.currentTarget, run(request));
};
function renderPcAudio(on) {
  oPcAudioOn = !!on;
  const button = $("o-pcaudio");
  button.textContent = on ? "Return PC sound" : "Play PC sound on phone";
  button.classList.toggle("primary", oPcAudioOn);
  button.disabled = button.classList.contains("busy");
}
function bindInput(input, btn, fn) {
  const go = () => { const v = $(input).value.trim(); if (!v) return; fn(v); $(input).value = ""; };
  $(btn).onclick = go; $(input).onkeydown = (e) => { if (e.key === "Enter") go(); };
}
const ask = (t) => run(api("POST", "/api/ask", { text: t }), false);
let oAskLast = "";
bindInput("o-ask", "o-ask-go", (t) => { oAskLast = t; ask(t); });
$("o-ask").addEventListener("keydown", (e) => { if (e.key === "ArrowUp" && !e.target.value && oAskLast) { e.preventDefault(); e.target.value = oAskLast; } });
bindInput("v-ask", "v-ask-go", (t) => vAsk(t));
bindInput("o-msg", "o-msg-go", (t) => run(api("POST", "/api/admin/toast", { text: t }), "Shown on the phone"));
bindInput("o-say", "o-say-go", (t) => run(api("POST", "/api/admin/say", { text: t }), false));
bindInput("v-say", "v-say-go", (t) => run(api("POST", "/api/admin/say", { text: t }), false));

/* screenshots (phone) */
function loadShot(boxId, url, onDone) {
  const box = $(boxId), img = new Image(), t0 = Date.now();
  if (!box.querySelector("img")) box.innerHTML = `<div class="ph"><div class="spin"></div>Taking a screenshot…</div>`;
  img.onload = () => {
    box.innerHTML = "";
    img.alt = "Desk phone screen";
    box.append(img);
    box.insertAdjacentHTML("beforeend", `<span class="stamp">${new Date().toLocaleTimeString()} · ${Date.now() - t0} ms</span>`);
    if (onDone) onDone(true, url);
  };
  img.onerror = () => { box.innerHTML = `<div class="ph">Couldn't get a picture. Is the phone connected?</div>`; onDone && onDone(false); };
  img.src = url;
}
/* (2026-12-04) Home no longer has its own phone screenshot: Phone → Phone screen has it (with Auto), and Home took
   one over adb every time it opened */
let phAutoT = null, phBusy = false;
function phoneShot() {
  if (phBusy) return; phBusy = true;
  const url = "/api/admin/phone/screenshot?t=" + Date.now();
  loadShot("ph-shot", url, (ok) => { phBusy = false; if (ok) $("ph-shot-dl").href = url; });
}
$("ph-shot-btn").onclick = phoneShot;
$("ph-auto").onchange = (e) => {
  clearInterval(phAutoT);
  if (e.target.checked) { phoneShot(); phAutoT = setInterval(() => { if (tab === "phone" && !document.hidden) phoneShot(); }, 5000); }
};

/* ================================================================ phone info */
let phReadId = 0, phReading = false, phCheckedAt = null, phScreenBusy = false;
const phScreenButtons = $$("#tab-phone [data-phone]");
async function loadPhone(fresh) {
  if (phReading && !fresh) return;
  const readId = ++phReadId;
  phReading = true;
  const btn = $("ph-refresh");
  btn.disabled = true;
  if (fresh) { btn.textContent = "Checking…"; $("ph-read-status").textContent = "Reading phone status…"; }
  let p;
  try { p = await api("GET", "/api/admin/phone" + (fresh ? "?fresh=1" : "")); }
  catch (e) { p = { error: e.message || "Request failed" }; }
  if (readId !== phReadId) return;
  phoneInfo = p;
  phCheckedAt = new Date();
  phReading = false;
  btn.disabled = false;
  btn.textContent = "Refresh phone";
  renderPhone();
}
setInterval(() => { if ((tab === "phone" || tab === "overview") && !document.hidden) loadPhone(); }, 15000);
function battBar(el, b, acc) {
  el.querySelector("b").style.width = b.level + "%";
  el.querySelector("b").style.background = b.level < 20 ? "var(--bad)" : b.temp >= 42 ? "var(--warn)" : "var(--ok)";
  el.querySelectorAll(".mark").forEach((m) => m.remove());
  if (acc && acc.pause) for (const v of [acc.resume, acc.pause]) el.insertAdjacentHTML("beforeend", `<span class="mark" style="left:${v}%" title="ACC ${v === acc.pause ? "pause" : "resume"} ${v}%"></span>`);
}
function renderPhone() {
  const p = phoneInfo;
  renderPhoneTab(p);
  if (!cfg || !p) return;
  if (!p.battery || !p.linked || p.error) {
    $("o-batt").textContent = "—";
    $("o-batt-sub").textContent = p.error || (p.linked ? "Battery status unavailable" : "Phone not connected");
    $("o-batt-bar").querySelector("b").style.width = "0";
    $("o-batt-bar").querySelectorAll(".mark").forEach((m) => m.remove());
    return;
  }
  const b = p.battery, acc = p.acc || {};
  const state = b.status || "unknown";
  const chg = state === "charging" ? "Charging" : state === "full" ? "Full" : acc.running && acc.pause && b.level >= acc.resume ? "Holding (ACC)" : state[0].toUpperCase() + state.slice(1);
  const hot = b.temp >= 42;
  $("o-batt").innerHTML = `${b.level}%<small>${b.temp.toFixed(1)} °C</small>`;
  battBar($("o-batt-bar"), b, acc);
  $("o-batt-sub").innerHTML = `${esc(chg)}${acc.pause ? ` · ACC ${acc.resume}–${acc.pause}%` : ""}${hot ? ' · <span style="color:var(--warn)">warm</span>' : ""}`;
}

/* ---------------- tab-phone: battery / system / screen cards */
/* battery size comes from the phone itself (device.py); unknown → no time estimates */
function phMins(m) { return m < 1 ? "under a minute" : m < 90 ? "≈ " + Math.round(m) + " min" : "≈ " + (m / 60).toFixed(1).replace(/\.0$/, "") + " h"; }
function phBright(v) { return v + " · " + (v === 1 ? "<1%" : Math.round(v / 255 * 100) + "%"); }
function phMeter(id, total, free, used = total - free) {
  const fill = $(id).querySelector("b");
  const available = total > 0 && Number.isFinite(free) && Number.isFinite(used);
  const pct = available ? Math.max(0, Math.min(100, used / total * 100)) : 0;
  fill.style.width = pct + "%";
  fill.style.background = pct > 90 ? "var(--bad)" : pct > 80 ? "var(--warn)" : "";
  $(id + "-t").textContent = available ? `${gb(free)} free of ${gb(total)}` : "Unavailable";
}
function phSetScreenButtons() {
  for (const btn of phScreenButtons) {
    const available = btn.dataset.phone === "reload" && status && status.pages;
    btn.disabled = phScreenBusy || (!(phoneInfo && phoneInfo.linked) && !available);
  }
}
function phLinkState(cls, label, detail) {
  if ($("ph-link-state").lastChild.textContent !== label) setPill("ph-link-state", cls, label);
  $("ph-read-status").textContent = detail;
}
/* Other phones plugged in (2026-12-05, user: "when I plug any phone it puts me in Sanad web"): Sanad uses only its
   own phone; any other one is just listed here, with a button to make it Sanad's phone on purpose. */
function renderOtherPhones(p) {
  const box = $("ph-others"), list = (p && p.others) || [];
  box.hidden = !list.length;
  box.innerHTML = list.map((o) => `<div class="ph-other"><div><b>${esc(o.name)}</b> is plugged in
    <div class="muted">Not Sanad's phone, so Sanad leaves it alone.</div></div>
    <button class="b sm" type="button" data-desk="${esc(o.serial)}">Use as Sanad's phone</button></div>`).join("");
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest && e.target.closest("[data-desk]");
  if (!b) return;
  const ok = await confirmDialog("Sanad will put its panel on this phone and stop using the old one.", { title: "Use this phone for Sanad?", ok: "Use this phone" });
  if (!ok) return;
  try { await api("POST", "/api/admin/phone/desk", { serial: b.dataset.desk }); toast("This is Sanad's phone now"); loadPhone(true); }
  catch (err) { toast(err.message || "Couldn't change it"); }
});
function renderPhoneTab(p) {
  renderOtherPhones(p);
  const brightness = $("ph-bright");
  const savedBrightness = cfg && cfg.settings.phone && cfg.settings.phone.brightness;
  const br = (pending.phone || {}).brightness ?? savedBrightness ?? (p && p.brightness);
  brightness.disabled = !cfg;
  if (document.activeElement !== brightness) {
    if (br != null) brightness.value = br;
    $("ph-bright-val").textContent = br == null ? "—" : phBright(+brightness.value);
  }
  phSetScreenButtons();

  const bar = $("ph-batt-bar"), fill = bar.querySelector("b"), zone = bar.querySelector(".phb-zone");
  if (!p || !p.linked || p.error || !p.battery) {
    const offline = p && p.linked === false;
    if (offline) phLinkState("bad", "Phone not connected", "Reconnect the USB cable or restore Wi-Fi ADB, then refresh.");
    else if (!p && phReading) phLinkState("warn", "Checking phone", "Reading device and battery status…");
    else phLinkState("warn", "Phone status unavailable", "Use Refresh phone to retry.");
    setPill("ph-batt-state", "", "—");
    setPill("ph-scr-state", "", "—");
    for (const id of ["ph-batt-sub", "ph-batt-kv", "ph-batt-note", "ph-batt-scale", "ph-sys"]) $(id).textContent = "";
    $("ph-batt").textContent = "—";
    fill.style.width = "0";
    zone.style.display = "none";
    phMeter("ph-disk", 0);
    phMeter("ph-ram", 0);
    return;
  }
  phLinkState("ok", "Phone connected", "Checked at " + phCheckedAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }));

  const b = p.battery, acc = p.acc || {}, cur = b.current_ma;
  const dev = p.device || {}, capacity = dev.battery_mah;
  const hasLimits = Number.isFinite(acc.resume) && Number.isFinite(acc.pause) && acc.resume >= 0
    && acc.pause <= 100 && acc.resume < acc.pause;
  const limiting = hasLimits && acc.running;
  /* the hub reads ACC's charging switch; when it can't (paused: null), ACC running inside its window = paused */
  const paused = b.paused != null ? b.paused === true
    : !!(limiting && b.status !== "charging" && b.status !== "full" && b.level >= acc.resume - 1);
  const hot = b.temp >= 45, warm = b.temp >= 40;
  let pill, cls, sub = "";
  if (hasLimits && acc.running === false) {
    pill = "ACC stopped"; cls = "bad";
    sub = "Charging isn't limited: the battery will sit at 100%, which wears it fast.";
  } else if (paused) {
    pill = "Charging paused"; cls = "info";
    if (limiting) {
      sub = `Charging resumes at ${acc.resume}%`;
      if (capacity && cur < -20 && b.level > acc.resume) sub += ` (${phMins((b.level - acc.resume) / 100 * capacity / -cur * 60)})`;
      sub += ".";
    }
  } else if (b.status === "charging") {
    pill = "Charging"; cls = "ok";
    if (limiting) {
      sub = `ACC pauses charging at ${acc.pause}%`;
      if (capacity && cur > 20 && b.level < acc.pause) sub += ` (${phMins((acc.pause - b.level) / 100 * capacity / cur * 60)})`;
      sub += ".";
    }
  } else if (b.status === "full") { pill = "Full"; cls = "ok"; }
  else if (b.status === "discharging" || b.status === "not charging") {
    pill = b.usb ? "Not charging" : "On battery"; cls = "warn";
    if (limiting && b.level < acc.resume) sub = `Below the ${acc.resume}% charge threshold. Check power to the phone.`;
  } else { pill = "Charge state unknown"; cls = ""; }
  if (b.level < 20) cls = "bad";
  setPill("ph-batt-state", cls, pill);
  $("ph-batt").innerHTML = `${b.level}%<small>${b.temp.toFixed(1)} °C</small>`;
  $("ph-batt-sub").textContent = sub;
  /* bar: level + the ACC window (resume..pause) */
  fill.style.width = b.level + "%";
  fill.style.background = b.level < 20 ? "var(--bad)" : hot ? "var(--warn)" : paused ? "var(--accent)" : "var(--ok)";
  zone.style.display = limiting ? "block" : "none";
  if (limiting) { zone.style.left = acc.resume + "%"; zone.style.width = (acc.pause - acc.resume) + "%"; }
  $("ph-batt-scale").innerHTML = `<span class="l" style="left:0">0%</span><span class="r" style="left:100%">100%</span>`;
  const kv = (rows) => rows.filter(Boolean).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
  const tcol = hot ? "var(--bad)" : warm ? "var(--warn)" : "inherit";
  const health = b.health ? b.health[0].toUpperCase() + b.health.slice(1) : "—";
  $("ph-batt-kv").innerHTML = kv([
    ["Temperature", `<span style="color:${tcol}">${b.temp.toFixed(1)} °C${hot ? " · hot" : warm ? " · warm" : ""}</span>`],
    cur != null && ["Current", `${cur > 0 ? "+" : ""}${cur} mA`],
    ["Voltage", b.voltage.toFixed(2) + " V"],
    ["Health", `<span style="color:${b.health && !["good", "unknown"].includes(b.health) ? "var(--bad)" : "inherit"}">${esc(health)}</span>${b.cycles != null ? ` <span class="muted">· ${b.cycles.toLocaleString()} cycles</span>` : ""}`],
    ["ACC", acc.no_root ? '<span class="muted">Needs root · connect a rooted phone to use charge limits</span>'
      : limiting ? `<span style="color:var(--ok)">Running</span> <span class="muted">· ${acc.resume}–${acc.pause}%</span>`
      : acc.running ? "Running · limits unavailable"
      : acc.running === false && (hasLimits || dev.acc) ? '<span style="color:var(--warn)">Stopped</span>' : "Unavailable"],
  ]);
  const notes = [];
  if (hot) notes.push("Battery is hot: check the phone isn't in the sun or under something.");
  if (b.cycles != null && b.cycles > 800) notes.push(`Old battery (${b.cycles.toLocaleString()} charge cycles; Android only says “${b.health || "unknown"}”). Look at the phone now and then: if the back or screen starts to bulge, unplug it.`);
  $("ph-batt-note").textContent = notes.join(" ");
  /* system */
  const disk = p.storage || {}, ram = p.ram || {};
  const facts = [
    ["Model", dev.name || "Unknown"],
    ["Android", dev.android || "Unknown"],
    ["Chrome", dev.chrome_major || "Unknown"],
    ["Root", dev.root == null ? "Unknown" : dev.root ? "Available" : "Unavailable"],
    ["Watchdog", dev.root == null ? "Unknown" : !dev.root ? "Needs root" : dev.watchdog ? "Installed" : "Not installed"],
    ["Storage", disk.total_kb > 0 ? `${gb(disk.free_kb)} free of ${gb(disk.total_kb)}` : "Unavailable"],
    ["Link", status?.phone_transport === "wifi" ? "Wi-Fi ADB" : status?.phone_transport === "usb" ? "USB" : "Transport unknown"],
    typeof dev.card === "boolean" && ["SD card", dev.card ? "Detected" : "Not detected"],
    ["Uptime", dur(p.uptime_s)],
    p.cpu_temp != null && ["CPU temp", `${p.cpu_temp.toFixed(0)} °C`],
    ["Panel page", !status ? "Unknown" : status.pages ? "Open" : "Closed"],
  ];
  $("ph-sys").innerHTML = facts.filter(Boolean).map(([key, value]) =>
    `<div><dt>${key}</dt><dd dir="auto">${esc(value)}</dd></div>`).join("");
  phMeter("ph-disk", disk.total_kb, disk.free_kb, disk.used_kb);
  phMeter("ph-ram", ram.total_kb, ram.free_kb);
  /* screen */
  setPill("ph-scr-state", p.screen === "awake" ? "ok" : "", { awake: "On", asleep: "Off", dozing: "Dozing", dreaming: "Dreaming" }[p.screen] || "Unknown");
}
$("ph-bright").oninput = (e) => { $("ph-bright-val").textContent = phBright(+e.target.value); saveSettings({ phone: { brightness: +e.target.value } }); };
$("ph-refresh").onclick = () => loadPhone(true);
for (const btn of phScreenButtons) btn.onclick = async () => {
  if (btn.disabled) return;
  phScreenBusy = true;
  phSetScreenButtons();
  btn.setAttribute("aria-busy", "true");
  const cmd = btn.dataset.phone;
  try {
    const r = await api("POST", "/api/admin/phone/" + cmd);
    toast(r.text, "ok");
    if (cmd === "wake" || cmd === "sleep") await loadPhone(true);
    else setTimeout(() => { if (tab === "phone") loadPhone(true); }, cmd === "open" ? 10000 : 5000);
  } catch (e) { toast(e.message, "err"); }
  finally {
    phScreenBusy = false;
    btn.removeAttribute("aria-busy");
    phSetScreenButtons();
  }
};
