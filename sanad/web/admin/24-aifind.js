"use strict";
/* Check for AI (2026-12-10, user: "detect which AI tools I use and add them automatically ... so anyone can use it").
   Home → Setup → AI on this PC: GET /api/admin/ai scans this PC (hub/aitools/aidetect.py) and lists every AI tool with its
   sign-in. Claude Code profiles + Codex: one Add / Remove for Usage AND AI Sessions (POST /api/admin/ai/usage,
   aisync.py: their hooks follow Usage's list; it asks first since it edits the tool's settings file). Other AIs: Add to
   AI Sessions (POST /api/admin/agents/<id>/hooks). "Add new ones automatically" = settings.quota.auto (both lists). */

let aiFound = null;

function aiRow(r) {
  const how = [r.how, r.plan, r.account].filter(Boolean).map(esc).join(" · ");
  const state = r.signed_in === true ? "ok" : r.signed_in === false ? "bad" : "";
  const btns = [];
  /* Claude Code profiles + Codex (r.linked): Usage and AI Sessions follow one list (hub/aitools/aisync.py), so one
     Add / Remove does both. Other AIs with hooks only keep their own "Add to AI Sessions". */
  const both = r.linked ? " &amp; AI Sessions" : "";
  if (r.usage && r.signed_in) {
    btns.push(r.in_usage
      ? `<button class="b sm" data-ai-usage="${esc(r.id)}" data-on="0">Remove from Usage${both}</button>`
      : `<button class="b sm primary" data-ai-usage="${esc(r.id)}" data-linked="${r.linked ? 1 : 0}" data-on="1">Add to Usage${both}</button>`);
  }
  if (r.sessions && !r.linked) {
    btns.push(r.connected
      ? `<span class="pill ok"><i></i><span>In AI Sessions</span></span>`
      : `<button class="b sm" data-ai-sessions="${esc(r.sessions)}">Add to AI Sessions</button>`);
  } else if (r.linked && r.connected) {
    btns.unshift(`<span class="pill ok"><i></i><span>In AI Sessions</span></span>`);
  }
  if (r.in_usage) btns.unshift(`<span class="pill ok"><i></i><span>In Usage</span></span>`);
  if (r.sync_error) btns.push(`<span class="pill bad" title="${esc(r.sync_error)}"><i></i><span>Couldn’t change its settings file: Check for AI tries again</span></span>`);
  return `<div class="workspace-entry"><b>${esc(r.name)}</b>` +
    `<span><span class="pill ${state}"><i></i><span>${how}</span></span> ${esc(r.kind)}</span>` +
    (btns.length ? `<div class="row">${btns.join("")}</div>` : "") + "</div>";
}

function renderAiFound() {
  const el = $("ai-found");
  if (!aiFound) return;
  $("ai-auto").checked = aiFound.auto;
  const rows = aiFound.rows || [];
  el.innerHTML = (rows.length ? rows.map(aiRow).join("") : `<p class="muted">No AI tools found on this PC.</p>`) +
    (aiFound.usage_on ? "" : `<p class="muted">Usage on the phone is off: Add to Usage switches it on.</p>`);
}

async function loadAiFound() {
  if (!$("ai-found").children.length) detailMessage($("ai-found"), "Checking this PC for AI…");
  try {
    aiFound = await api("GET", "/api/admin/ai");
    renderAiFound();
  } catch (e) {
    detailMessage($("ai-found"), "Couldn’t check for AI.", loadAiFound);
  }
}

$("ai-check").onclick = async (e) => {
  e.target.disabled = true;
  try { await loadAiFound(); toast(`Found ${(aiFound && aiFound.rows || []).length} AI tools`, "ok"); }
  finally { e.target.disabled = false; }
};

$("ai-auto").onchange = (e) => {
  saveSettings({ quota: { auto: e.target.checked } }, true);
  setTimeout(loadAiFound, 600);
};

$("ai-found").onclick = async (e) => {
  const u = e.target.closest("[data-ai-usage]"), s = e.target.closest("[data-ai-sessions]");
  if (u) {
    if (u.dataset.linked === "1" && !await confirmDialog("Add it to Usage and AI Sessions? Sanad adds its activity hooks to this AI’s settings for your Windows account.", { ok: "Add" })) return;
    u.disabled = true;
    try { toast((await api("POST", "/api/admin/ai/usage", { id: u.dataset.aiUsage, on: u.dataset.on === "1" })).text, "ok"); }
    catch (err) { toast(err.message, "err"); }
    await loadAiFound();
  } else if (s) {
    if (!await confirmDialog("Add Sanad’s activity hooks to this AI’s settings for your Windows account? Its sessions then show in AI Sessions.", { ok: "Add" })) return;
    s.disabled = true;
    try { toast((await api("POST", "/api/admin/agents/" + s.dataset.aiSessions + "/hooks", {})).text, "ok"); }
    catch (err) { toast(err.message, "err"); }
    await loadAiFound();
  }
};
