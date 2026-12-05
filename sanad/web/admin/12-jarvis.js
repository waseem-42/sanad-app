"use strict";
/* Sanad admin page, part 12 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ start */

/* ================================================================ Jarvis's voice (Kokoro / Piper) */
async function loadVoices() {
  const picker = $("v-tts-voice"), retry = $("v-voices-retry"), note = $("v-voices-note");
  retry.onclick = loadVoices;
  retry.disabled = true;
  picker.disabled = true;
  note.textContent = "Loading voices…";
  let r;
  try { r = await api("GET", "/api/admin/voices"); }
  catch (e) {
    picker.innerHTML = "<option>Voices unavailable</option>";
    $("v-voices-status").hidden = false;
    note.textContent = "Couldn't load voices.";
    return;
  } finally { retry.disabled = false; }
  $("v-voices-status").hidden = true;
  note.textContent = "";
  picker.disabled = false;
  const t = r.selected || {}, cur = t.engine === "piper" ? "piper" : (t.voice || "bm_george");
  picker.innerHTML = r.voices.map((v) => `<option value="${esc(v.id)}"${v.id === cur ? " selected" : ""}>${esc(v.name)}</option>`).join("")
    + `<option value="piper"${cur === "piper" ? " selected" : ""}>Old voice (Piper, robotic)</option>`;
  const sp = +(t.speed || 1);
  $("v-speed").value = sp; $("v-speed-val").textContent = sp.toFixed(2) + "×";
  $("v-speed-f").style.display = cur === "piper" ? "none" : "";
  $("v-tts-voice").onchange = async (e) => {
    const v = e.target.value;
    saveSettings({ tts: v === "piper" ? { engine: "piper" } : { engine: "kokoro", voice: v } }, true);
    $("v-speed-f").style.display = v === "piper" ? "none" : "";
    await new Promise((res) => setTimeout(res, 300));
    run(api("POST", "/api/admin/test-voice"), "Playing " + e.target.selectedOptions[0].textContent.split(" (")[0]);
  };
  $("v-speed").oninput = (e) => { $("v-speed-val").textContent = (+e.target.value).toFixed(2) + "×"; saveSettings({ tts: { speed: +e.target.value } }); };
}

/* ================================================================ local model + memory (Jarvis tab) */
let vModels = [], vModelsRequest = 0;
function friendlyLocalModel(key) {
  if (!key) return "Local model";
  const id = key.split("/").pop();
  const model = vModels.find((m) => [m.key, m.key.split("/").pop()].some((value) => value.toLowerCase() === id.toLowerCase()));
  if (model) return model.name;
  const qwen = /^(?:qwen[_-])?qwen([0-9.]+)[-_](\d+(?:\.\d+)?b)$/i.exec(id);
  return qwen ? "Qwen" + qwen[1] + " " + qwen[2].toUpperCase() : id;
}
function localName() {
  const key = ((cfg && cfg.settings.brain) || {}).local_model || "";
  const m = vModels.find((x) => key && x.key.toLowerCase() === key.toLowerCase())
    || vModels.find((x) => key && x.key.toLowerCase().includes(key.toLowerCase()))
    || vModels.find((x) => x.key.toLowerCase().includes("gemma")) || vModels[0];
  return m ? m.name : friendlyLocalModel(key);
}
async function loadModels() {
  const request = ++vModelsRequest;
  const sel = $("v-lmodel"), hint = $("v-lmodel-hint"), refresh = $("v-lmodel-refresh");
  refresh.onclick = loadModels;
  refresh.disabled = sel.disabled = true;
  hint.textContent = "Checking Bionic…";
  let r;
  try { r = await api("GET", "/api/admin/models"); }
  catch (e) {
    if (request !== vModelsRequest) return;
    if (!vModels.length) sel.innerHTML = "<option>Models unavailable</option>";
    hint.textContent = "Couldn't load the model list.";
    refresh.hidden = refresh.disabled = false;
    return;
  }
  if (request !== vModelsRequest) return;
  vModels = r.models || [];
  const cur = r.selected || "";
  const opts = [`<option value="">Automatic</option>`].concat(vModels.map((m) =>
    `<option value="${esc(m.key)}"${m.key === cur ? " selected" : ""}>${esc(m.name)}${m.params ? " · " + esc(m.params) : ""}${m.gb ? " · " + m.gb + " GB" : ""}${m.loaded ? " · loaded" : ""}</option>`));
  if (cur && !vModels.some((m) => m.key === cur)) opts.push(`<option value="${esc(cur)}" selected>${esc(cur)}${r.bionic && vModels.length ? " (saved selection)" : ""}</option>`);
  sel.innerHTML = opts.join("");
  sel.disabled = !r.bionic || !vModels.length;
  hint.textContent = !r.bionic ? "Open Bionic, then refresh models."
    : !vModels.length ? "Bionic returned no models. Check its downloads and refresh." : "";
  refresh.hidden = refresh.disabled = false;
  if (typeof vBrainUi === "function" && status) vBrainUi();
}
let memFacts = [], vMemRequest = 0, vMemBusy = false;
function vMemBadge() {   /* Memory section button: facts waiting for Keep / Skip first, else how many are saved */
  const b = $("vs-memory"); if (!b) return;
  b.textContent = learnedItems.length ? learnedItems.length + " new" : memFacts.length ? String(memFacts.length) : "";
  b.classList.toggle("new", learnedItems.length > 0);
}
function renderMemory() {
  vMemBadge();
  $("v-mem-n").textContent = memFacts.length ? memFacts.length + " saved" : "";
  $("v-mem").innerHTML = memFacts.length ? memFacts.map((f) => `<div class="mem-row"><span dir="auto">${f.title ? "<b>" + esc(f.title) + "</b> · " : ""}${esc(f.text)}${f.learned ? ' <span class="muted" style="font-size:0.6875rem">· learned</span>' : ""}</span><button class="b sm icon" data-id="${esc(f.id)}" aria-label="Forget: ${esc(f.text)}" title="Forget this"${vMemBusy ? " disabled" : ""}><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`).join("")
    : `<div class="empty v-list-note">No saved facts yet.</div>`;
  $$("#v-mem button").forEach((b) => b.onclick = () => saveMemory({ forget: b.dataset.id }));
}
async function loadMemory() {
  const request = ++vMemRequest, retry = $("v-mem-retry"), note = $("v-mem-note");
  retry.onclick = loadMemory;
  retry.disabled = true;
  const [saved, learned] = await Promise.allSettled([api("GET", "/api/admin/memory"), api("GET", "/api/admin/learned")]);
  if (request !== vMemRequest) return;
  if (saved.status === "fulfilled") {
    memFacts = saved.value.facts || [];
    renderMemory();
  } else if (!memFacts.length) $("v-mem").textContent = "";
  if (learned.status === "fulfilled") {
    learnedItems = learned.value.items || [];
    renderLearned();
  }
  const errors = [];
  if (saved.status === "rejected") errors.push("saved facts");
  if (learned.status === "rejected") errors.push("facts waiting for review");
  note.textContent = errors.length ? "Couldn't load " + errors.join(" or ") + "." : "";
  retry.hidden = !errors.length;
  retry.disabled = false;
}
/* facts Jarvis learned by himself, waiting for Keep / Skip (hub learn.py) */
let learnedItems = [];
function renderLearned() {
  const el = $("v-learned");
  if (!el) return;
  vMemBadge();
  el.innerHTML = learnedItems.length ? `<div class="row v-learned-head"><span class="muted">Ready to review (${learnedItems.length})</span>
      ${learnedItems.length > 1 ? '<span class="row v-learned-actions"><button class="b sm" data-lall="skip">Skip all</button><button class="b sm primary" data-lall="keep">Keep all</button></span>' : ""}</div>`
    + learnedItems.map((f) => `<div class="mem-row learned"><span>${esc(f.text)}</span><span class="row v-learned-actions">
      <button class="b sm" data-lid="${esc(f.id)}" data-d="skip">Skip</button><button class="b sm primary" data-lid="${esc(f.id)}" data-d="keep">Keep</button></span></div>`).join("") : "";
  $$("#v-learned [data-lid]").forEach((b) => b.onclick = () => learnedDecide(b.dataset.lid, b.dataset.d));
  $$("#v-learned [data-lall]").forEach((b) => b.onclick = () => learnedDecide("all", b.dataset.lall));
  $$("#v-learned button").forEach((b) => { b.disabled = vMemBusy; });
}
async function learnedDecide(id, d) {
  if (vMemBusy) return;
  vMemoryBusy(true);
  try {
    const r = await api("POST", `/api/learned/${encodeURIComponent(id)}/${d}`);
    if (!r.count) toast("Already reviewed");
    else toast((d === "keep" ? "Kept " : "Skipped ") + r.count + (r.count === 1 ? " fact" : " facts"), "ok");
  } catch (e) { toast("Couldn't save: " + e.message, "err"); }
  finally {
    await loadMemory();
    vMemoryBusy(false);
  }
}

/* "Always allow" rules for Claude Code permission prompts (hub approvals.py) */
let apRules = [];
const RULE_KIND = { command: "Command", edit: "Edit", read: "Read", fetch: "Fetch", tool: "Tool" };
async function loadRules() {
  try { apRules = (await api("GET", "/api/admin/approval-rules")).rules || []; renderRules(); } catch (e) { /* hub too old */ }
}
function renderRules() {
  const el = $("ap-rules");
  if (!el) return;
  el.innerHTML = apRules.length ? apRules.map((r, i) => `<div class="mem-row"><span><span class="muted">${RULE_KIND[r.kind] || esc(r.kind)} ·</span> ${esc(r.label || r.value)}
      <span class="muted" style="font-size:0.6875rem">· used ${r.uses || 0}×</span></span>
      <button class="b sm icon" data-i="${i}" aria-label="Delete this rule" title="Delete this rule (ask again)"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`).join("")
    : `<div class="empty" style="padding:0.5rem">No rules yet. Tap <b>Always</b> on a prompt, or add one here.</div>`;
  $$("#ap-rules button").forEach((b) => b.onclick = () => saveRules(apRules.filter((_, i) => i !== +b.dataset.i), "Rule deleted"));
}
async function saveRules(list, msg) {
  try { apRules = (await api("PUT", "/api/admin/approval-rules", list)).rules || []; renderRules(); toast(msg, "ok"); }
  catch (e) { toast("Couldn't save: " + e.message, "err"); }
}
function apRuleAdd() {
  const kind = $("ap-r-kind").value, value = $("ap-r-value").value.trim(), project = $("ap-r-proj").value.trim();
  if (!value) return;
  $("ap-r-value").value = "";
  saveRules(apRules.concat([{ kind, value, project: kind === "edit" || kind === "read" || kind === "fetch" ? "" : project }]), "Rule added");
}
function vMemoryBusy(busy) {
  vMemBusy = $("v-mem-go").disabled = busy;
  $$("#v-mem button, #v-learned button").forEach((b) => { b.disabled = busy; });
}
async function saveMemory(patch) {
  if (vMemBusy) return false;
  vMemoryBusy(true);
  try {
    const r = await api("PATCH", "/api/admin/memory", patch);
    const msg = patch.text ? (r.changed ? "Fact saved" : "Jarvis already remembers that")
      : (r.changed ? "Fact forgotten" : "Already forgotten");
    toast(msg, "ok");
    await loadMemory();
    return true;
  } catch (e) {
    toast("Couldn't save: " + e.message, "err");
    return false;
  } finally { vMemoryBusy(false); }
}
async function memAdd() {
  const input = $("v-mem-add"), value = input.value;
  if (value.trim() && await saveMemory({ text: value.trim() }) && input.value === value) input.value = "";
}
