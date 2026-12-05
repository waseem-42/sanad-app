"use strict";
/* Sanad admin page: Share (2026-12-03), loaded before 14-init.js. The shelf between this PC and the phone's
   Sanad Pocket (/pocket): drop files / send a note or the clipboard; open, show, copy, save or delete what's there.
   Polls while the tab is open; a dot on the nav when something new arrives from the phone. */
let shItems = [], shSeen = null, shTimer = 0, shClearArmed = 0, shReading = false;

const SH_KIND = (name) => {
  const e = (name.split(".").pop() || "").toLowerCase();
  if (/^(png|jpe?g|gif|webp|avif|bmp)$/.test(e)) return "image";
  if (/^(mp4|mov|mkv|webm|avi|m4v|3gp)$/.test(e)) return "video";
  if (/^(mp3|m4a|wav|ogg|opus|flac|aac)$/.test(e)) return "audio";
  return "file";
};
const shSize = (n) => { const u = ["bytes", "KB", "MB", "GB"]; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; };
const shWhen = (t) => { const s = (Date.now() - t) / 1000; return s < 60 ? "just now" : ago(t / 1000); };
/* "asleep on an empty page" (canvas 04 In use) */
const SH_SLEEPY = '<svg class="cloud m-sleep" viewBox="0 0 64 64" aria-hidden="true"><g class="body">' +
  '<image href="/brand/cloud-body-dim.png" width="64" height="64"/><path d="M23 34q4 3 8 0M34 34q4 3 8 0" stroke="#0a0c0f" ' +
  'stroke-width="2.2" fill="none" stroke-linecap="round"/></g></svg>';
const shLink = (s) => esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);

async function loadShare() {
  clearInterval(shTimer);
  shTimer = setInterval(() => { if (tab === "share" && !document.hidden) shRefresh(); }, 4000);
  await shRefresh();
  shLoadLinks();
}
async function shLoadLinks() {
  if (!$("sh-links").dataset.done) {
    detailMessage($("sh-links"), "Loading Pocket links…");
    try {
      const w = await api("GET", "/api/share/where");
      $("sh-links").innerHTML = w.links.map((l) => `<div class="sh-link"><span class="muted">${esc(l.label)}</span>` +
        `<code>${esc(l.url)}</code><button class="b sm" data-copy="${esc(l.url)}" type="button">Copy</button></div>`).join("") +
        (w.apk ? '<p><a class="b sm" href="/pocket.apk" download>Download Sanad Pocket APK</a></p>' : "") ||
        '<p class="muted">No Pocket links available.</p>';
      $("sh-links").dataset.done = "1";
    } catch (e) { detailMessage($("sh-links"), "Couldn’t find this PC’s address.", shLoadLinks); }
  }
}

async function shRefresh() {
  if (shReading) return;
  shReading = true;
  const note = $("sh-status");
  let j;
  try { j = await api("GET", "/api/share"); }
  catch (e) {
    detailMessage(note, shSeen ? "Couldn’t refresh. Showing the last shelf." : "Couldn’t load the shelf.", shRefresh);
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

/* Share + Drive are one Files page (2026-12-05): the files are rows of Drive's list (11-drive.js, with who sent them
   and Get link); this list shows the notes above them. */
let shFiles = "";
function shRender() {
  const notes = shItems.filter((i) => i.kind === "text"), shelf = shItems.filter((i) => i.kind === "text" || i.shelf);
  $("sh-count").textContent = notes.length ? `${notes.length} note${notes.length > 1 ? "s" : ""}` : "";
  $("sh-clear").hidden = !shelf.length;
  const files = shItems.filter((i) => i.kind === "file").map((i) => i.id + i.name + i.size).join("|");
  if (files !== shFiles) { shFiles = files; if (typeof loadDrive === "function" && tab === "share") loadDrive(true); }
  if (!notes.length) { $("sh-list").innerHTML = ""; return; }
  $("sh-list").innerHTML = notes.map((i) => {
    const who = `<span class="sh-from ${i.from}">${i.from === "pc" ? "PC" : "Phone"}</span>`;
    if (i.kind === "text") {
      return `<div class="sh-item" data-id="${i.id}"><div class="sh-thumb">${svg("clipboard")}</div>` +
        `<div class="sh-meta"><div class="sh-textbody" dir="auto">${shLink(i.text)}</div><small>${who}${shWhen(i.t)}</small></div>` +
        `<div class="sh-acts"><button class="b sm" data-act="copy" type="button">Copy</button>` +
        `<button class="b sm danger" data-act="delete" type="button" aria-label="Delete">${svg("trash")}</button></div></div>`;
    }
    const k = SH_KIND(i.name), src = `/api/share/file/${i.id}`;
    const thumb = k === "image" ? `<img loading="lazy" alt="" src="${src}">` : svg(k === "video" ? "video" : k === "audio" ? "music" : "file");
    return `<div class="sh-item" data-id="${i.id}"><div class="sh-thumb">${thumb}</div>` +
      `<div class="sh-meta"><b class="sh-name" dir="auto" title="${esc(i.name)}">${esc(i.name)}</b><small>${who}${shSize(i.size)} · ${shWhen(i.t)}</small></div>` +
      `<div class="sh-acts"><button class="b sm" data-act="open" type="button">Open</button>` +
      `<button class="b sm" data-act="reveal" type="button">Show in folder</button>` +
      `<a class="b sm" href="${src}?dl=1" download="${esc(i.name)}">Save as…</a>` +
      `<button class="b sm danger" data-act="delete" type="button" aria-label="Delete">${svg("trash")}</button></div></div>`;
  }).join("");
}

function shUpload(file, row) {
  return new Promise((resolve) => {
    if (!row) {
      row = document.createElement("div");
      $("sh-uploads").appendChild(row);
    }
    row.className = "sh-up";
    row.innerHTML = `<span dir="auto">${esc(file.name)}</span><progress value="0" max="100" aria-label="Upload progress for ${esc(file.name)}"></progress><span class="muted" role="status">Uploading…</span>`;
    const bar = row.querySelector("progress"), pct = row.querySelector('[role="status"]');
    const finish = (ok, text) => {
      pct.textContent = text;
      row.classList.add(ok ? "done" : "fail");
      if (ok) {
        bar.value = 100;
        setTimeout(() => row.remove(), 4000);
      } else {
        const retry = document.createElement("button"), dismiss = document.createElement("button");
        for (const button of [retry, dismiss]) { button.className = "b sm"; button.type = "button"; }
        retry.textContent = "Retry";
        retry.setAttribute("aria-label", "Retry upload of " + file.name);
        retry.onclick = async () => {
          if (await shUpload(file, row)) { brandMood("happy", 2400); shRefresh(); }
        };
        dismiss.textContent = "Dismiss";
        dismiss.setAttribute("aria-label", "Dismiss failed upload of " + file.name);
        dismiss.onclick = () => row.remove();
        row.append(retry, dismiss);
      }
      resolve(ok);
    };
    const x = new XMLHttpRequest();
    x.open("POST", "/api/share/upload?side=pc&name=" + encodeURIComponent(file.name));
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = (e) => { if (e.lengthComputable && e.total) bar.value = Math.round(e.loaded * 100 / e.total); };
    x.onload = () => {
      const ok = x.status >= 200 && x.status < 300;
      let msg = ""; try { msg = JSON.parse(x.responseText).text || ""; } catch (e) { msg = ""; }
      finish(ok, ok ? "On the shelf" : (msg || "Upload failed"));
    };
    x.onerror = () => finish(false, "Connection lost during upload");
    x.onabort = () => finish(false, "Upload interrupted");
    x.send(file);
  });
}
async function shSendFiles(files) {
  if (!files.length) return;
  brandMood("think");
  let ok = 0;
  for (const f of files) ok += (await shUpload(f)) ? 1 : 0;
  brandMood(ok ? "happy" : "idle", ok ? 2400 : 0);
  if (ok) toast(ok === 1 ? "On the shelf for your phone" : `${ok} files on the shelf for your phone`, "ok");
  shRefresh();
}

/* the sidebar cloud's mood (canvas "03 Motion"). At rest it mirrors Jarvis (like the tray cloud): listening,
   thinking, asleep when voice is off or night mode is on; a Share event takes over for a moment, then it goes back. */
let brandMoodT = 0, brandRest = "idle";
function brandMood(m, ms) {
  const cs = ["brand-cloud", "mchip-cloud"].map($).filter(Boolean);    /* the sidebar cloud + the top bar's Jarvis chip */
  if (!cs.length) return;
  cs.forEach((c) => c.setAttribute("class", "cloud m-" + m));
  clearTimeout(brandMoodT); brandMoodT = 0;
  if (ms) brandMoodT = setTimeout(() => { brandMoodT = 0; cs.forEach((c) => c.setAttribute("class", "cloud m-" + brandRest)); }, ms);
}
/* called from renderPills (01-core.js) with Jarvis's state */
function brandVoice(st, night, mood) {
  const m = mood || (night ? "sleep" : ({ recording: "listen", dictating: "listen", thinking: "think", off: "sleep", loading: "sleep" }[st] || "idle"));
  if (m === brandRest) return;
  brandRest = m;
  ["brand-cloud", "mchip-cloud"].forEach((id) => { const c = $(id); if (c && !brandMoodT) c.setAttribute("class", "cloud m-" + m); });
  const t = $("brand-cloud-t");
  if (t) t.textContent = "Sanad · Jarvis " + ((VOICE_LABEL[st] || st) + "").toLowerCase();
}

(function shWire() {
  $("brand-cloud").setAttribute("class", "cloud m-idle");
  $("sh-pick").addEventListener("change", function () { const f = [...this.files]; this.value = ""; shSendFiles(f); });
  const drop = $("sh-drop");
  ["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (ev) => { ev.preventDefault(); shSendFiles([...ev.dataTransfer.files]); });
  document.addEventListener("paste", (ev) => {
    if (tab !== "share" || !wsOk || ev.target.closest?.("input, textarea, [contenteditable]")) return;
    const files = Array.from(ev.clipboardData?.files || []);
    if (!files.length) return;
    ev.preventDefault();
    shSendFiles(files);
  });
  const sendText = async () => {
    const t = $("sh-text").value.trim();
    if (!t) { $("sh-text").focus(); return; }
    try { await api("POST", "/api/share/text", { text: t, side: "pc" }); $("sh-text").value = ""; toast("Sent to your phone", "ok"); shRefresh(); }
    catch (e) { toast(e.message, "err"); }
  };
  $("sh-text-send").addEventListener("click", sendText);
  $("sh-text").addEventListener("keydown", (e) => { if (e.key === "Enter") sendText(); });
  $("sh-clip").addEventListener("click", () => run(api("POST", "/api/share/clipboard", {}), "Clipboard sent to your phone").then(shRefresh));
  $("sh-folder").addEventListener("click", () => run(api("POST", "/api/share/folder", {})));
  $("sh-clear").addEventListener("click", () => {
    const b = $("sh-clear");
    if (Date.now() - shClearArmed > 3000) { shClearArmed = Date.now(); b.textContent = "Click again to clear"; setTimeout(() => { b.textContent = "Clear all"; }, 3000); return; }
    shClearArmed = 0; b.textContent = "Clear all";
    run(api("POST", "/api/share/clear", {})).then(shRefresh);
  });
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
  $("sh-links").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-copy]");
    if (b) logCopy(b.dataset.copy).then(() => toast("Link copied", "ok"), () => toast("Couldn’t copy the link", "err"));
  });
  document.querySelector('#subnav a[data-tab="share"]').addEventListener("click", () => $("nav-share").classList.remove("show"));
  document.querySelector('#nav a[data-group="files"]').addEventListener("click", () => $("nav-share").classList.remove("show"));
  /* watch for files from the phone on every tab (cheap: a small JSON every 10 s) */
  setInterval(() => { if (tab !== "share" && !document.hidden) shRefresh(); }, 10000);
  shRefresh();
})();
