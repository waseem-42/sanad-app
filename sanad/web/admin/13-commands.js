"use strict";
/* Sanad admin page, part 13 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ my commands */
const STEP_INFO = {
  jarvis: { label: "Tell Jarvis", desc: "A sentence Jarvis runs as if you said it: “set a timer for 10 minutes”, “good night”, “what's the weather”.", args: [{ k: "text", label: "Sentence", ph: "set a timer for 10 minutes" }] },
  say: { label: "Say", desc: "Jarvis says this out loud.", args: [{ k: "text", label: "Text", ph: "Good morning!" }] },
  wait: { label: "Wait", desc: "Pauses before the next step (max 60 s).", args: [{ k: "seconds", type: "num", label: "Seconds" }] },
  open_app: ACTION_INFO.open_app, close_app: ACTION_INFO.close_app, open_path: ACTION_INFO.open_path, open_url: ACTION_INFO.open_url,
  web_search: ACTION_INFO.web_search, media: ACTION_INFO.media, hotkey: ACTION_INFO.hotkey, type_text: ACTION_INFO.type_text,
  lock_pc: ACTION_INFO.lock_pc, set_volume: ACTION_INFO.set_volume, webcam_mode: ACTION_INFO.webcam_mode, phone_audio: ACTION_INFO.phone_audio,
  soundboard: ACTION_INFO.soundboard, play_sound: ACTION_INFO.play_sound, stop_sounds: ACTION_INFO.stop_sounds, dictation: ACTION_INFO.dictation,
  button: { label: "Press a phone button", desc: "Runs one of the phone's buttons.", args: [{ k: "id", type: "button", label: "Button" }] },
  command: { label: "Run another command", desc: "Runs one of your other commands.", args: [{ k: "id", type: "command", label: "Command" }] },
};
const CMD_STEP_DEFAULTS = { media: { key: "play_pause", times: 1 }, wait: { seconds: 1 }, webcam_mode: { on: true } };
const CMD_LIMIT = 20;
const cm = { list: [], buttons: [], examples: [], edit: null, exN: 0, phrasesText: "", words: "", dirty: false,
  loaded: false, loading: false, loadError: "", saving: false, running: null };
const cmdHasWildcard = (c) => (c.phrases || []).some((p) => p.includes("*"));
function stepText(st) {
  const info = STEP_INFO[st.action] || { label: st.action }, a = st.args || {};
  const v = { open_app: a.name, close_app: a.name, open_path: a.path, open_url: a.url, web_search: a.query, hotkey: a.keys,
    type_text: a.text, set_volume: a.percent != null && a.percent + "%", jarvis: a.text && `“${a.text}”`, say: a.text && `“${a.text}”`, wait: a.seconds && a.seconds + " s",
    media: a.key && (MEDIA_KEYS[a.key] || a.key) + (a.times > 1 ? " ×" + a.times : ""), webcam_mode: a.on === false ? "off" : "on",
    button: a.id && ((cm.buttons.find((b) => b.id === a.id) || {}).label || a.id), command: a.id && ((cm.list.find((c) => c.id === a.id) || {}).name || a.id) }[st.action];
  return info.label + (v ? " " + String(v).slice(0, 40) : "");
}
async function loadCmds() {
  if (cm.loading || cm.saving) return;
  cm.loading = true;
  cm.loadError = "";
  renderCmds();
  try {
    const r = await api("GET", "/api/admin/commands");
    cm.list = r.commands || []; cm.buttons = r.buttons || []; cm.examples = r.examples || [];
    cm.loaded = true;
  } catch (e) { cm.loadError = e.message || "Request failed"; }
  cm.loading = false;
  if (!cm.loadError) {
    renderCmdEditor();
    checkCmdPhrase();
  }
  renderCmds();
}
function updateCmdControls() {
  const blocked = !cm.loaded || cm.loading || !!cm.loadError || cm.saving;
  $("cm-add").disabled = blocked;
  $("cm-ex").disabled = blocked || !cm.examples.length;
  $$("#cm-list [data-do='en'], #cm-list [data-do='edit']").forEach((el) => { el.disabled = blocked; });
  $$("#cm-list [data-do='run']").forEach((el) => {
    el.disabled = blocked || cm.running !== null;
    el.textContent = cm.running && cm.running.id === el.closest(".cm-row").dataset.id ? "Running…" : el.dataset.label;
  });
  if (!cm.edit) return;
  $("cm-fields").disabled = cm.saving;
  $("cm-save").disabled = blocked;
  if ($("cm-del")) $("cm-del").disabled = blocked;
  $("cm-test").disabled = blocked || cm.running !== null;
  $("cm-test").textContent = cm.running && cm.running.command === cm.edit ? "Running…" : "Run draft";
}
function renderCmds() {
  $("cm-count").textContent = cm.list.length || "";
  const notice = cm.loadError ? `<div class="empty" role="status">Couldn't load commands. ${esc(cm.loadError)} <button class="b sm" id="cm-retry">Retry</button></div>`
    : cm.loading ? `<div class="empty" role="status">Loading commands…</div>` : "";
  const query = $("cm-search").value.trim().toLowerCase();
  const rows = cm.list.map((c, i) => {
    if (query && ![c.name, ...(c.phrases || []), ...(c.steps || []).map(stepText)].join(" ").toLowerCase().includes(query)) return "";
    const on = c.enabled !== false, runLabel = cmdHasWildcard(c) ? "Run…" : "Run";
    return `<div class="cm-row${on ? "" : " off"}${cm.edit && cm.edit.id === c.id ? " sel" : ""}" data-i="${i}" data-id="${esc(c.id)}">
      <label class="switch" title="Voice trigger"><input type="checkbox" role="switch" aria-label="Voice trigger for ${esc(c.name)}" data-do="en"${on ? " checked" : ""}><span></span></label>
      <div class="cm-main"><b dir="auto">${esc(c.name)}</b>${on ? "" : `<small class="cm-off">Voice off</small>`}<div class="cm-ph">${(c.phrases || []).map((p, j) => `<button type="button" class="b sm" data-phrase="${j}" dir="auto" title="Try this phrase">${esc(p)}</button>`).join("")}</div>
        <div class="cm-st" dir="auto">${esc((c.steps || []).map(stepText).join("  →  ") || "No steps")}</div></div>
      <div class="cm-btns"><button class="b sm" data-do="run" data-label="${runLabel}" aria-label="Run ${esc(c.name)}">${runLabel}</button><button class="b sm" data-do="edit" aria-label="Edit ${esc(c.name)}">Edit</button></div></div>`;
  }).join("");
  $("cm-list").innerHTML = notice + (rows || (notice ? "" : `<div class="empty">${query && cm.list.length ? "No matching commands." : "No commands yet. Add one or start with an example."}</div>`));
  if ($("cm-retry")) $("cm-retry").onclick = loadCmds;
  $$("#cm-list .cm-row").forEach((row) => {
    const i = +row.dataset.i, c = cm.list[i];
    row.querySelector('[data-do="en"]').onchange = (e) => {
      const l = cm.list.slice(), on = e.target.checked;
      l[i] = { ...c, enabled: on };
      putCmds(l, on ? "Voice trigger on" : "Voice trigger off");
    };
    row.querySelector('[data-do="run"]').onclick = () => {
      if (cmdHasWildcard(c)) openCmd(c, "cm-words");
      else if (c.steps && c.steps.length) runCmdNow({ id: c.id });
      else toast("Add a step before running this command", "err");
    };
    row.querySelector('[data-do="edit"]').onclick = () => openCmd(c);
    $$("[data-phrase]", row).forEach((el) => { el.onclick = () => trySavedPhrase(c.phrases[+el.dataset.phrase]); });
  });
  updateCmdControls();
}
$("cm-search").oninput = renderCmds;
async function putCmds(list, msg, closeEditor) {
  if (cm.saving || cm.loading || cm.loadError) return;
  cm.saving = true;
  updateCmdControls();
  try {
    cm.list = (await api("PUT", "/api/admin/commands", list)).commands;
    if (closeEditor) {
      cm.edit = null;
      renderCmdEditor();
    }
    toast(msg, "ok");
    checkCmdPhrase();
  } catch (e) { toast("Couldn't save: " + e.message, "err"); }
  finally {
    cm.saving = false;
    renderCmds();
    if (closeEditor && !cm.edit && tab === "cmds") $("cm-add").focus();
  }
}
async function runCmdNow(body) {
  if (cm.running) return;
  cm.running = body;
  updateCmdControls();
  try {
    const r = await api("POST", "/api/admin/commands/run", body);
    toast(r.text || "Done", r.ok === false ? "err" : "");
  } catch (e) { toast(e.message, "err"); }
  finally { cm.running = null; updateCmdControls(); }
}
async function openCmd(from, focusId = "cm-name") {
  if (!cm.edit || !from || !from.id || from.id !== cm.edit.id) {
    if (cm.edit && cm.dirty && !await confirmDialog("The command you're editing has changes that aren't saved.",
      { title: "Discard your changes?", ok: "Discard", cancel: "Keep editing", danger: true })) return false;
    cm.edit = JSON.parse(JSON.stringify(from || { id: "", name: "", phrases: [], steps: [{ action: "open_app", args: {} }], reply: "", enabled: true }));
    cm.phrasesText = (cm.edit.phrases || []).join("\n");
    cm.words = "";
    cm.dirty = false;
    cm.edit.steps = (cm.edit.steps || []).map((st) => ({ ...st, args: { ...CMD_STEP_DEFAULTS[st.action], ...st.args } }));
    renderCmdEditor();
  }
  renderCmds();
  const focus = focusId === "cm-words" && cmdHasWildcard(cm.edit) ? $(focusId) : $("cm-name");
  focus.focus({ preventScroll: true });
  focus.scrollIntoView({ block: "nearest" });
  return true;
}
function argInput(a, v, si) {
  const at = `data-s="${si}" data-k="${a.k}"`;
  const input = `${at} id="cm-arg-${si}-${a.k}" required`;
  if (a.type === "media") return `<div class="two"><label>Media key<select ${input}>${cmdOptions(Object.entries(MEDIA_KEYS), v, "Pick a key…")}</select></label>`
    + `<label>Times<input type="number" min="1" max="20" data-s="${si}" data-k="times" value="${esc(cm.edit.steps[si].args.times)}" required></label></div>`;
  if (a.type === "times") return "";
  let field;
  if (a.type === "onoff") field = `<select ${input} data-bool="1"><option value="true"${v !== false ? " selected" : ""}>Turn on</option><option value="false"${v === false ? " selected" : ""}>Turn off</option></select>`;
  else if (a.type === "button") field = `<select ${input}>${cmdOptions(cm.buttons.map((b) => [b.id, b.label]), v, "Pick a button…")}</select>`;
  else if (a.type === "command") field = `<select ${input}>${cmdOptions(cm.list.filter((c) => c.id !== cm.edit.id).map((c) => [c.id, c.name]), v, "Pick a command…")}</select>`;
  else if (a.type === "num") field = `<input type="number" min="0" max="60" step="any" ${input} value="${esc(v)}">`;
  else if (a.type === "text") field = `<textarea rows="2" ${input} placeholder="${esc(a.ph || a.label)}">${esc(v)}</textarea>`;
  else {
    const list = a.type === "app" ? ' list="apps"' : a.type === "path" ? ' list="paths"' : "";
    field = `<input ${input}${list} placeholder="${esc(a.ph || "")}" value="${esc(v)}" autocomplete="off" spellcheck="false">`;
  }
  return `<label for="cm-arg-${si}-${a.k}">${esc(a.label || "State")}${field}</label>`;
}
function cmdOptions(options, value, placeholder) {
  const missing = value && !options.some(([id]) => id === value);
  return `<option value=""${missing ? " selected" : ""}>${esc(missing ? `Unavailable (${value})` : placeholder)}</option>`
    + options.map(([id, label]) => `<option value="${esc(id)}"${id === value ? " selected" : ""}>${esc(label)}</option>`).join("");
}
function renderCmdEditor() {
  const ed = $("cm-ed"), c = cm.edit;
  if (!c) { ed.innerHTML = `<h2>Command editor</h2><div class="empty">Select Edit or add a command to get started.</div>`; return; }
  ed.innerHTML = `<h2>${c.id ? "Edit command" : "New command"}</h2><fieldset id="cm-fields" class="cm-fields">
    <div class="cm-f"><label for="cm-name">Name</label><input id="cm-name" value="${esc(c.name)}" maxlength="60" placeholder="e.g. Movie time" autocomplete="off"></div>
    <div class="cm-f"><label for="cm-phrases">What you say (one phrase per line)</label>
      <textarea id="cm-phrases" rows="3" placeholder="movie time&#10;let's watch a movie&#10;play * on youtube" aria-describedby="cm-wildcard-help">\n${esc(cm.phrasesText)}</textarea>
      <div class="hint" id="cm-wildcard-help">A <b>*</b> captures words, as in “play * on youtube”. Use <b>{}</b> in a step or reply to insert them.</div></div>
    <div class="cm-f"><div class="cm-field-title">Steps</div>
      <div class="cm-steps">${(c.steps || []).map((st, si) => {
        const info = STEP_INFO[st.action] || { label: st.action, args: [] };
        return `<div class="cm-step"><div class="top"><span class="n">${si + 1}</span>
          <select data-act="${si}" aria-label="Action for step ${si + 1}" required>${STEP_INFO[st.action] ? "" : `<option value="" selected>${esc(`Unavailable (${st.action})`)}</option>`}${Object.entries(STEP_INFO).map(([k, x]) => `<option value="${k}"${k === st.action ? " selected" : ""}>${esc(x.label)}</option>`).join("")}</select>
          <span class="sb"><button class="b sm icon" data-mv="${si},-1" title="Move up" aria-label="Move step ${si + 1} up"${si === 0 ? " disabled" : ""}>↑</button><button class="b sm icon" data-mv="${si},1" title="Move down" aria-label="Move step ${si + 1} down"${si === c.steps.length - 1 ? " disabled" : ""}>↓</button><button class="b sm icon" data-rm="${si}" title="Remove step" aria-label="Remove step ${si + 1}">✕</button></span></div>
          <div class="args">${(info.args || []).map((a) => argInput(a, (st.args || {})[a.k], si)).join("")}</div>
          ${info.desc ? `<div class="desc">${esc(info.desc)}</div>` : ""}</div>`; }).join("")}</div>
      <div><button class="b sm" id="cm-step-add"${c.steps.length >= CMD_LIMIT ? " disabled" : ""}><svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>Add step</button>${c.steps.length >= CMD_LIMIT ? `<span class="hint"> ${CMD_LIMIT}-step limit reached</span>` : ""}</div></div>
    <div class="cm-f"><label for="cm-reply">Jarvis's reply (optional)</label><input id="cm-reply" value="${esc(c.reply || "")}" maxlength="300" placeholder="e.g. Enjoy the movie." autocomplete="off"></div>
    <div class="cm-f" id="cm-words-field"${cmdHasWildcard(c) ? "" : " hidden"}><label for="cm-words">Words to use for * when running the draft</label><input id="cm-words" value="${esc(cm.words)}" placeholder="e.g. lofi beats" autocomplete="off"></div>
    <div id="cm-error" role="alert"></div>
    <div class="cm-acts"><button class="b primary" id="cm-save">Save</button><button class="b" id="cm-test" title="Run these steps now, including unsaved edits">Run draft</button><span class="grow"></span>
      ${c.id ? `<button class="b danger" id="cm-del">Delete</button>` : ""}<button class="b" id="cm-cancel">Cancel</button></div></fieldset>`;
  const changed = () => { cm.dirty = true; $("cm-error").textContent = ""; };
  $("cm-name").oninput = (e) => { c.name = e.target.value; changed(); };
  $("cm-reply").oninput = (e) => { c.reply = e.target.value; changed(); };
  $("cm-phrases").oninput = (e) => {
    cm.phrasesText = e.target.value;
    c.phrases = cm.phrasesText.split("\n").map((x) => x.trim()).filter(Boolean);
    $("cm-words-field").hidden = !cmdHasWildcard(c);
    changed();
  };
  $("cm-words").oninput = (e) => { cm.words = e.target.value; $("cm-error").textContent = ""; };
  $$("#cm-ed [data-act]").forEach((el) => el.onchange = () => {
    const i = +el.dataset.act;
    c.steps[i] = { action: el.value, args: { ...CMD_STEP_DEFAULTS[el.value] } };
    stepChanged(i);
  });
  $$("#cm-ed [data-k]").forEach((el) => el.oninput = el.onchange = () => {
    const st = c.steps[+el.dataset.s]; st.args = st.args || {};
    let v = el.value;
    if (el.dataset.bool) v = v === "true"; else if (el.type === "number" && v !== "") v = el.valueAsNumber;
    st.args[el.dataset.k] = v;
    el.setCustomValidity("");
    changed();
  });
  const stepChanged = (i) => {
    changed();
    renderCmdEditor();
    (ed.querySelector(`[data-act="${i}"]`) || $("cm-step-add")).focus();
  };
  $$("#cm-ed [data-mv]").forEach((b) => b.onclick = () => {
    const [i, d] = b.dataset.mv.split(",").map(Number), steps = c.steps;
    [steps[i], steps[i + d]] = [steps[i + d], steps[i]];
    stepChanged(i + d);
  });
  $$("#cm-ed [data-rm]").forEach((b) => b.onclick = () => { const i = +b.dataset.rm; c.steps.splice(i, 1); stepChanged(i); });
  $("cm-step-add").onclick = () => { c.steps.push({ action: "jarvis", args: {} }); stepChanged(c.steps.length - 1); };
  $("cm-cancel").onclick = () => {
    cm.edit = null;
    renderCmdEditor();
    renderCmds();
    $("cm-add").focus();
  };
  $("cm-test").onclick = () => {
    if (!checkCmdSteps(c)) return;
    const wildcard = cmdHasWildcard(c), words = wildcard ? cm.words.trim() : "";
    if (wildcard && !words) return cmdError("Enter the words to use for *.", "cm-words");
    runCmdNow({ command: c, words });
  };
  if ($("cm-del")) $("cm-del").onclick = (e) => armed(e.currentTarget, "Click again to delete", () => {
    putCmds(cm.list.filter((x) => x.id !== c.id), "Command deleted", true);
  });
  $("cm-save").onclick = () => saveCmdDraft(c);
  updateCmdControls();
}
function cmdError(message, focusId) {
  $("cm-error").textContent = message;
  $(focusId).focus();
  return false;
}
function checkCmdSteps(c) {
  $("cm-error").textContent = "";
  if (!c.steps.length) return cmdError("Add at least one step.", "cm-step-add");
  if (c.steps.length > CMD_LIMIT) return cmdError(`Keep up to ${CMD_LIMIT} steps.`, "cm-name");
  for (const el of $$("#cm-ed [data-act], #cm-ed [data-k]")) {
    let message = "";
    if (!el.value.trim() && !el.validity.badInput) message = "Fill in this step field.";
    else if (el.dataset.k === "seconds" && el.valueAsNumber === 0) message = "Enter a wait longer than 0 seconds.";
    el.setCustomValidity(message);
    if (!el.reportValidity()) return false;
  }
  return true;
}
function saveCmdDraft(c) {
  if (!c.phrases.length) return cmdError("Add at least one phrase.", "cm-phrases");
  if (c.phrases.length > CMD_LIMIT) return cmdError(`Keep up to ${CMD_LIMIT} phrases.`, "cm-phrases");
  const phrases = new Set(c.phrases.map((p) => p.toLowerCase()));
  const dup = cm.list.find((x) => x.id !== c.id && (x.phrases || []).some((p) => phrases.has(p.toLowerCase())));
  if (dup) return cmdError(`“${dup.name}” already uses one of these phrases.`, "cm-phrases");
  const saved = cm.list.find((x) => x.id === c.id);
  if (c.id && !saved) return cmdError("This command was removed. Copy any changes you want to keep before closing the draft.", "cm-name");
  if (!checkCmdSteps(c)) return;
  const draft = { ...c, name: c.name.trim() || c.phrases[0].slice(0, 60), enabled: saved ? saved.enabled : c.enabled };
  const list = saved ? cm.list.map((x) => x.id === draft.id ? draft : x) : [...cm.list, draft];
  putCmds(list, "Command saved", true);
}
$("cm-add").onclick = () => openCmd();
$("cm-ex").onclick = () => {
  const ex = cm.examples[cm.exN % cm.examples.length];
  if (ex) openCmd({ ...ex, id: "", enabled: true }).then((opened) => { if (opened) cm.exN++; });
};
function trySavedPhrase(phrase) {
  const input = $("cm-try"), star = phrase.indexOf("*");
  input.value = phrase;
  input.focus();
  if (star >= 0) input.setSelectionRange(star, star + 1);
  checkCmdPhrase(true);
}
let cmTryT, cmTryId = 0;
function checkCmdPhrase(immediate) {
  clearTimeout(cmTryT);
  const id = ++cmTryId, out = $("cm-try-out");
  const q = $("cm-try").value.trim();
  out.className = "match";
  out.textContent = "";
  if (!q) return;
  out.classList.add("on");
  if (q.includes("*")) { out.textContent = "Replace * with the words you'd say."; return; }
  out.textContent = "Checking…";
  cmTryT = setTimeout(async () => {
    try {
      const r = await api("GET", "/api/admin/apps/match?q=" + encodeURIComponent(q));
      if (id !== cmTryId) return;
      out.textContent = r.text;
      if (["app", "button", "web", "none"].includes(r.kind)) out.classList.add(r.kind);
    } catch (e) {
      if (id !== cmTryId) return;
      out.textContent = "Couldn't check this phrase. Try again.";
      out.classList.add("none");
    }
  }, immediate ? 0 : 250);
}
$("cm-try").oninput = () => checkCmdPhrase();
$("cm-try").onkeydown = (e) => { if (e.key === "Enter" && !e.isComposing) checkCmdPhrase(true); };
