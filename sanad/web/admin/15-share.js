"use strict";
/* Sanad admin page: Share (2026-12-03), loaded before 14-init.js. The notes between this PC and the phone's
   Sanad Pocket (/pocket) and the "something new from the phone" watch. Files (dropped, pasted, chosen) upload through
   11-drive.js's drvUpload, private until Get link (Files Q&A, 2026-12-07: one drop zone). The Pocket links card moved
   to Home -> Setup. Polls while the tab is open; a dot on the nav when something new arrives from the phone. */
let shItems = [], shSeen = null, shTimer = 0, shReading = false;

const shWhen = (t) => { const s = (Date.now() - t) / 1000; return s < 60 ? "just now" : ago(t / 1000); };
const shLink = (s) => esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);

async function loadShare() {
  clearInterval(shTimer);
  shTimer = setInterval(() => {
    if (tab === "share" && !document.hidden) shRefresh();
  }, 4000);
  await shRefresh();
}

async function shRefresh() {
  if (shReading) return;
  shReading = true;
  const note = $("sh-status");
  let j;
  try { j = await api("GET", "/api/share"); }
  catch (e) {
    detailMessage(note, e.message + (shSeen ? " Showing the last shelf." : ""), shRefresh);
    note.hidden = false;
    return;
  } finally { shReading = false; }
  note.hidden = true;
  const fresh = j.items || [];
  if (shSeen) {
    const news = fresh.filter((i) => !shSeen.has(i.id) && i.from === "phone");
    if (news.length) {
      toast("From your phone: " + (news[0].kind === "text" ? "a note" : news[0].name), "ok");
      if (tab !== "share") $("nav-share").classList.add("show");
      brandMood("happy", 2600);
    }
  }
  const first = !shSeen;
  shSeen = new Set(fresh.map((i) => i.id));
  if (first || JSON.stringify(fresh) !== JSON.stringify(shItems)) { shItems = fresh; shRender(); }
}

/* the files are rows of Drive's list (11-drive.js); this list shows the notes above them, as small rows, each with a
   tick box for select-many Delete (dvSel, keys "n:<id>") */
let shFiles = "";
function shRender() {
  const notes = shItems.filter((i) => i.kind === "text");
  $("sh-count").textContent = notes.length ? `${notes.length} note${notes.length > 1 ? "s" : ""}` : "";
  const files = shItems.filter((i) => i.kind === "file").map((i) => i.id + i.name + i.size).join("|");
  if (files !== shFiles) { shFiles = files; if (typeof loadDrive === "function" && tab === "share") loadDrive(true); }
  for (const k of [...dvSel]) if (k.indexOf("n:") === 0 && !notes.some((i) => "n:" + i.id === k)) dvSel.delete(k);
  $("sh-list").innerHTML = notes.map((i) => {
    const who = `<span class="sh-from ${i.from}">${i.from === "pc" ? "PC" : "Phone"}</span>`, on = dvSel.has("n:" + i.id);
    return `<div class="sh-item sh-noterow${on ? " sel" : ""}" data-id="${i.id}"><input type="checkbox" class="dv-sel" data-sel="n:${i.id}"${on ? " checked" : ""} aria-label="Select this note">` +
      `<div class="sh-meta"><div class="sh-textbody" dir="auto">${shLink(i.text)}</div><small>${who}${shWhen(i.t)}</small></div>` +
      `<div class="sh-acts"><button class="b sm" data-act="copy" type="button" title="Copy it to this PC's clipboard">Copy</button>` +
      `<button class="b icon sm danger" data-act="delete" type="button" title="Delete" aria-label="Delete note">${svg("trash")}</button></div></div>`;
  }).join("");
  if (typeof dvSelBar === "function") dvSelBar();
}

/* the sidebar cloud's mood (canvas "03 Motion"). At rest it mirrors Jarvis (like the tray cloud): listening,
   thinking, asleep when voice is off or night mode is on; a Share event takes over for a moment, then it goes back. */
let brandMoodT = 0, brandRest = "idle";
function brandMood(m, ms) {
  const cs = ["brand-cloud", "mchip-cloud", "hm-cloud"].map($).filter(Boolean);    /* the sidebar cloud + the top bar's Jarvis chip */
  if (!cs.length) return;
  cs.forEach((c) => c.setAttribute("class", "cloud m-" + m));
  clearTimeout(brandMoodT); brandMoodT = 0;
  if (ms) brandMoodT = setTimeout(() => { brandMoodT = 0; cs.forEach((c) => c.setAttribute("class", "cloud m-" + brandRest)); }, ms);
}
/* called from renderPills (01-core.js) with Jarvis's state */
function brandVoice(st, night, mood) {
  const m = mood || (night ? "sleep" : ({ recording: "listen", dictating: "listen", call: "listen", thinking: "think", off: "sleep", loading: "sleep" }[st] || "idle"));
  if (m === brandRest) return;
  brandRest = m;
  ["brand-cloud", "mchip-cloud", "hm-cloud"].forEach((id) => { const c = $(id); if (c && !brandMoodT) c.setAttribute("class", "cloud m-" + m); });
  const t = $("brand-cloud-t");
  if (t) t.textContent = "Sanad · Jarvis " + ((VOICE_LABEL[st] || st) + "").toLowerCase();
}

(function shWire() {
  $("brand-cloud").setAttribute("class", "cloud m-idle");
  /* the one drop zone: choose / paste here; a drop anywhere on the page is handled in 11-drive.js */
  $("sh-pick").addEventListener("change", function () { const f = [...this.files]; this.value = ""; drvUpload(f); });
  document.addEventListener("paste", (ev) => {
    if (tab !== "share" || !wsOk || ev.target.closest?.("input, textarea, [contenteditable]")) return;
    const files = Array.from(ev.clipboardData?.files || []);
    if (!files.length) return;
    ev.preventDefault();
    drvUpload(files);
  });
  $("sh-note-btn").addEventListener("click", () => {
    const box = $("sh-note"), open = box.hidden;
    box.hidden = !open;
    $("sh-note-btn").setAttribute("aria-expanded", String(open));
    $("sh-note-btn").classList.toggle("on", open);
    if (open) $("sh-text").focus();
  });
  const sendText = async () => {
    const t = $("sh-text").value.trim();
    if (!t) { $("sh-text").focus(); return; }
    const go = $("sh-text-send");
    if (go.disabled) return;
    go.disabled = true;
    const original = $("sh-text").value;
    try {
      await api("POST", "/api/share/text", { text: t, side: "pc" });
      if ($("sh-text").value === original) $("sh-text").value = "";
      toast("Sent to your phone", "ok"); shRefresh();
    }
    catch (e) { toast(e.message, "err"); }
    finally { go.disabled = false; }
  };
  $("sh-text-send").addEventListener("click", sendText);
  $("sh-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) sendText();
    if (e.key === "Escape") $("sh-note-btn").click();
  });
  $("sh-clip").addEventListener("click", () => run(api("POST", "/api/share/clipboard", {}), "Clipboard sent to your phone").then(shRefresh));
  $("sh-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn) return;
    const id = btn.closest(".sh-item").dataset.id, act = btn.dataset.act;
    btn.disabled = true;
    try {
      const r = await api("POST", "/api/share/" + act, { id });
      if (act === "delete") { shItems = shItems.filter((i) => i.id !== id); shRender(); }
      else toast(r.text || "Done", "ok");
    } catch (e) { toast(e.message, "err"); }
    btn.disabled = false;
  });
  document.querySelector('#subnav a[data-tab="share"]').addEventListener("click", () => $("nav-share").classList.remove("show"));
  document.querySelector('#nav a[data-group="files"]').addEventListener("click", () => $("nav-share").classList.remove("show"));
  /* watch for files from the phone on every tab (cheap: a small JSON every 10 s) */
  setInterval(() => { if (tab !== "share" && !document.hidden) shRefresh(); }, 10000);
  shRefresh();
})();
