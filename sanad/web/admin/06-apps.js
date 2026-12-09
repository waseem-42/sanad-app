"use strict";
/* Sanad admin page, part 6 (classic scripts loaded in order by admin.html; they share one global scope).
   ================================================================ Jarvis ⚙ → Words: fix misheard words
   (2026-12-08, the user's Jarvis Q&A: the Apps & words page, nicknames, extra words and Whisper's vocabulary list
   are gone; apps are still found by themselves and the fixes still work. The chat's Fix button adds a row here.) */
const jv = () => (cfg.settings.jarvis = cfg.settings.jarvis || { aliases: {}, words: [], corrections: [], hidden: [] });

/* rows = list of [heard, means]; onSave() after every edit; opt.note(row) -> {text} shows a line under the row */
function pairEditor(boxId, rows, ph, onSave, opt) {
  const box = $(boxId), o = opt || {};
  const notes = () => {
    if (o.count) o.count(rows.filter((r) => r[0].trim()).length);
    if (!o.note) return;
    $$(".pair", box).forEach((el) => {
      const n = o.note(rows[+el.dataset.i]) || {}, p = el.querySelector(".pnote");
      p.hidden = !n.text; p.textContent = n.text || "";
    });
  };
  const draw = () => {
    box.innerHTML = rows.length ? rows.map((r, i) => `<div class="pair" data-i="${i}">
        <input data-c="0" value="${esc(r[0])}" placeholder="${esc(ph[0])}" aria-label="${esc(ph[0])}" spellcheck="false"><span class="arrow" aria-hidden="true">→</span>
        <input data-c="1" value="${esc(r[1])}" placeholder="${esc(ph[1])}" aria-label="${esc(ph[1])}" spellcheck="false">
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

let fixEd;
function fillApps() {
  const fixRows = (jv().corrections || []).map((c) => [c.heard || "", c.means || ""]);
  const getFixes = () => fixRows.filter(([a]) => a.trim()).map(([a, b]) => ({ heard: a.trim(), means: b.trim() }));
  const fixSave = $("a-fix-save"), fixStatus = $("a-fix-status");
  let savedFixes = JSON.stringify(getFixes()), savingFixes = false;
  const updateFixSave = () => {
    const dirty = JSON.stringify(getFixes()) !== savedFixes;
    const incomplete = fixRows.some(([a, b]) => !a.trim() && b.trim());
    fixSave.disabled = savingFixes || incomplete || !dirty;
    const message = savingFixes ? "Saving…" : incomplete ? "Enter what he heard." : dirty ? "Unsaved fixes" : "";
    if (fixStatus.textContent !== message) fixStatus.textContent = message;
  };
  fixEd = pairEditor("a-fix", fixRows, ["He heard…", "You meant…"], updateFixSave, {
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
    } catch (e) {
      toast("Couldn't save word fixes: " + e.message, "err");
    } finally {
      savingFixes = false; updateFixSave();
    }
  };
  $("a-fix-add").onclick = () => fixEd.add();
}
/* the last things he heard, as chips: one click starts a fix for it */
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
