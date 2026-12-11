"use strict";
/* Sanad admin page: PC → System → GitHub (2026-12-04), loaded before 14-init.js. hub/github_sync.py: is this PC in
   sync with the private repo, Upload to GitHub (saves edited files, checks no key or backup goes, pushes) and Get
   updates (pulls; rebuilds the phone app, restarts the hub when its code changed). Jarvis: "upload Sanad to GitHub". */
let ghBusy = false, ghReading = false, ghLoaded = false, ghRetry = 0;

async function loadGithub() {
  if (ghBusy || ghReading) return;
  clearTimeout(ghRetry);
  ghReading = true;
  $("gh-refresh").disabled = true;
  const notice = $("gh-status");
  if (!ghLoaded) { notice.hidden = false; notice.textContent = "Checking GitHub…"; }
  try {
    const state = await api("GET", "/api/admin/github");
    if (state.ok !== true) throw new Error(state.text || "GitHub status is unavailable.");
    ghRender(state);
    ghLoaded = true;
    if (state.error) ghRetryLater();
  } catch (e) {
    notice.hidden = false;
    detailMessage(notice, e.message, loadGithub);
    setPill("gh-pill", "bad", "Unknown");
    $("gh-upload").disabled = $("gh-update").disabled = true;
    ghRetryLater();
  } finally { ghReading = false; $("gh-refresh").disabled = false; }
}

function ghRetryLater() {
  clearTimeout(ghRetry);
  ghRetry = setTimeout(() => { if (tab === "system" && !document.hidden) loadGithub(); }, 30000);
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && tab === "system" && !$("gh-status").hidden) loadGithub();
});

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
  if (ghBusy || ghReading || button.disabled) return;
  ghBusy = true;
  clearTimeout(ghRetry);
  const label = button.textContent;
  $("gh-upload").disabled = $("gh-update").disabled = $("gh-refresh").disabled = true;
  button.textContent = cmd === "upload" ? "Uploading…" : "Getting updates…";
  let status;
  try {
    const message = $("gh-message").value;
    // an upload runs the unit tests first (~1 min, up to 7): wait longer than the usual 3 min
    const j = await api("POST", "/api/admin/github/" + cmd, cmd === "upload" ? { save: true, message } : {},
                        { timeout: 540000 });
    status = j.status;
    if (!j.ok) throw new Error(j.text || "GitHub did not complete the request.");
    toast(j.text, "ok");
    if (cmd === "upload" && $("gh-message").value === message) $("gh-message").value = "";
  } catch (e) {
    toast(e.message, "err");
  } finally {
    ghBusy = false;
    button.textContent = label;
    $("gh-refresh").disabled = false;
    if (status) { ghRender(status); if (status.error) ghRetryLater(); }
    else loadGithub();
  }
}

$("gh-upload").addEventListener("click", (e) => ghCmd("upload", e.currentTarget));
$("gh-update").addEventListener("click", async (e) => {
  const button = e.currentTarget;
  const ok = await confirmDialog("Get Sanad’s newer version from GitHub? If the hub’s code changed, it restarts by itself (a few seconds).",
    { title: "Get updates", ok: "Get updates" });
  if (ok) ghCmd("update", button);
});
$("gh-refresh").addEventListener("click", loadGithub);
