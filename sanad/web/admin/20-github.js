"use strict";
/* Sanad admin page: PC → System → GitHub (2026-12-04), loaded before 14-init.js. hub/github_sync.py: is this PC in
   sync with the private repo, Upload to GitHub (saves edited files, checks no key or backup goes, pushes) and Get
   updates (pulls; rebuilds the phone app, restarts the hub when its code changed). Jarvis: "upload Sanad to GitHub". */
let ghBusy = false, ghLoaded = false;

async function loadGithub() {
  if (ghBusy) return;
  const notice = $("gh-status");
  if (!ghLoaded) { notice.hidden = false; notice.textContent = "Checking GitHub…"; }
  try {
    ghRender(await api("GET", "/api/admin/github"));
    ghLoaded = true;
  } catch (e) {
    notice.hidden = false;
    detailMessage(notice, "Couldn’t check GitHub.", loadGithub);
    setPill("gh-pill", "bad", "Unknown");
  }
}

function ghWhen(t) {
  if (!t) return "";
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 1440 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago";
}

function ghRender(s) {
  const notice = $("gh-status");
  const synced = !s.error && !s.ahead && !s.behind && !s.changes_count;
  setPill("gh-pill", s.error ? "bad" : synced ? "ok" : "busy",
    s.error ? "Can’t reach GitHub" : synced ? "In sync" : s.behind ? "Updates waiting" : "Not uploaded yet");
  notice.hidden = !s.error;
  if (s.error) notice.textContent = s.error;
  const n = (x, one, many) => x + " " + (x === 1 ? one : many);
  const facts = [
    ["On this PC, not on GitHub", s.ahead ? n(s.ahead, "saved change", "saved changes") : "Nothing"],
    ["Edited, not saved yet", s.changes_count ? n(s.changes_count, "file", "files") : "Nothing"],
    ["On GitHub, not on this PC", s.behind ? n(s.behind, "update", "updates") : "Nothing"],
    ["Last on GitHub", s.github ? `${s.github.text} · ${ghWhen(s.github.at)}` : "—"],
  ];
  $("gh-facts").innerHTML = facts.map(([k, v]) => `<li><span>${esc(k)}</span><b dir="auto">${esc(v)}</b></li>`).join("");
  const files = s.changes || [];
  $("gh-files").hidden = !files.length;
  $("gh-files").innerHTML = files.length ? `<summary>Edited files (${s.changes_count})</summary><ul>` +
    files.map((f) => `<li><code>${esc(f)}</code></li>`).join("") + "</ul>" : "";
  $("gh-upload").disabled = !!s.error || (!s.ahead && !s.changes_count);
  $("gh-update").disabled = !!s.error || !s.behind;
  $("gh-update").textContent = s.behind ? `Get ${n(s.behind, "update", "updates")}` : "Get updates";
  if (s.repo) $("gh-open").href = s.repo;
}

async function ghCmd(cmd, button) {
  if (ghBusy) return;
  ghBusy = true;
  const label = button.textContent;
  button.disabled = true;
  button.textContent = cmd === "upload" ? "Uploading…" : "Getting updates…";
  let j = null;
  try {
    j = await api("POST", "/api/admin/github/" + cmd, cmd === "upload" ? { save: true, message: $("gh-message").value } : {});
  } catch (e) {
    toast(e.message, "err");           // a refusal (a key in the changes, a conflict) or the hub restarting
  }
  ghBusy = false;
  button.textContent = label;
  button.disabled = false;
  if (!j) { loadGithub(); return; }
  toast(j.text, "ok");
  if (cmd === "upload") $("gh-message").value = "";
  if (j.status) ghRender(j.status);
}

$("gh-upload").addEventListener("click", (e) => ghCmd("upload", e.currentTarget));
$("gh-update").addEventListener("click", async (e) => {
  const ok = await confirmDialog("Get Sanad’s newer version from GitHub? If the hub’s code changed, it restarts by itself (a few seconds).",
    { title: "Get updates", ok: "Get updates" });
  if (ok) ghCmd("update", e.currentTarget);
});
$("gh-refresh").addEventListener("click", loadGithub);
