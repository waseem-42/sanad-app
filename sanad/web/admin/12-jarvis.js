"use strict";
/* Sanad admin page, part 12 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ start */

/* ================================================================ Jarvis's voice: the speed slider (⚙ → Voice; the voice
   itself is picked on the voice cards, 20-models.js; the old dropdown duplicated them, removed 2026-12-08) */
function loadVoices() {
  const t = (cfg && cfg.settings.tts) || {}, sp = +(t.speed || 1);
  $("v-speed").value = sp; $("v-speed-val").textContent = sp.toFixed(2) + "×";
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
/* "Always allow" rules for Claude Code permission prompts (hub approvals.py) */
let apRules = [];
const RULE_KIND = { command: "Command", edit: "Edit", read: "Read", fetch: "Fetch", tool: "Tool" };
async function loadRules() {
  try { apRules = (await api("GET", "/api/admin/approval-rules")).rules || []; renderRules(); } catch (e) {
    const el = $("ap-rules");
    if (el && !apRules.length) el.innerHTML = `<div class="empty" style="padding:0.5rem">Couldn't load the rules. ${esc(e.message)}</div>`;
  }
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
