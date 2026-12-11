"use strict";
/* Sanad admin page: PC → Remote (2026-12-04), loaded before 14-init.js. Sanad Remote (hub/pc/remote_view.py,
   routes_remote.py; the page /remote = Pocket → Remote or a laptop's browser): the main switch, who's connected (End),
   signed-in devices (Forget), and the remote password (write-only: never shown on a page; only this PC or a signed-in
   device may change it). Jarvis: "is remote desktop on", "who is connected to my PC". */
let rdTimer = 0, rdReading = false, rdLoaded = false, rdBusy = false;

async function loadRemote() {
  clearInterval(rdTimer);
  rdTimer = setInterval(() => { if (tab === "remote" && !document.hidden) rdRefresh(); }, 5000);
  await rdRefresh();
}

async function rdRefresh() {
  if (rdReading || rdBusy) return;
  rdReading = true;
  try {
    const state = await api("GET", "/api/admin/remote");
    if (rdBusy) return;
    if (!state.ok) throw new Error(state.text || "Remote status is unavailable.");
    rdRender(state);
    rdLoaded = true;
    $("sr-status").hidden = true;
  } catch (e) {
    const notice = $("sr-status");
    notice.hidden = false;
    detailMessage(notice, e.message + (rdLoaded ? " Showing the last update." : ""), rdRefresh);
    setPill("sr-pill", "bad", "Status unavailable");
  } finally { rdReading = false; }
}

function rdAgo(t) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 1440 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago";
}

function rdRender(s) {
  const live = s.sessions || [], devs = s.devices || [];
  setPill("sr-pill", !s.enabled ? "bad" : live.length ? "busy" : "ok",
    !s.enabled ? "Off" : live.length ? "On · " + live.length + " connected" : "On");
  $("sr-on").hidden = s.enabled;
  $("sr-off").hidden = !s.enabled;
  $("sr-open").hidden = !s.enabled || !!s.same_pc;     /* on the PC itself it would only mirror this screen into itself */
  $("sr-end").hidden = !live.length;
  $("sr-link").textContent = s.tailscale ? "http://" + s.tailscale + ":" + (location.port || "8765") + "/remote" : location.origin + "/remote";
  $("sr-live").innerHTML = live.length ? live.map((x) =>
    `<li><span><bdi dir="auto">${esc(x.device || "A device")}</bdi><small>${esc(x.ip)} · connected ${esc(rdAgo(x.since))}</small></span></li>`).join("")
    : '<li class="none">Nobody</li>';
  $("sr-devs").innerHTML = devs.length ? devs.map((d) =>
    `<li><span><bdi dir="auto">${esc(d.name || "A device")}</bdi><small>${d.live ? "Connected" : "Seen " + esc(rdAgo(d.seen || d.added))}</small></span>` +
    `<button class="b sm" type="button" data-forget="${esc(d.id)}">Forget</button></li>`).join("")
    : '<li class="none">None yet: a device signs in the first time it opens the remote screen.</li>';
  $("rd-pw-state").textContent = s.password_set ? "A remote password is set." : "No password yet: make one so your devices can sign in.";
  $("rd-pw-open").disabled = !s.password_set;
}

async function rdCmd(cmd, body) {
  if (rdBusy || !rdLoaded) return false;
  rdBusy = true;
  try {
    const j = await api("POST", "/api/admin/remote/" + cmd, body || {});
    if (!j.ok) throw new Error(j.text || "Remote did not complete the request.");
    toast(j.text, "ok");
    return true;
  } catch (e) { toast(e.message, "err"); return false; }
  finally { rdBusy = false; rdRefresh(); }
}

$("sr-on").onclick = () => rdCmd("on");
$("sr-off").onclick = async () => {
  if (await confirmDialog("Turn remote control off? Nobody (you included) can see or control this PC from another device until it's on again.", { ok: "Turn off", danger: true })) rdCmd("off");
};
$("sr-end").onclick = () => rdCmd("end");
$("sr-devs").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-forget]");
  if (!b) return;
  if (await confirmDialog("Sign this device out? It needs the remote password again to connect.", { ok: "Forget", danger: true })) rdCmd("forget", { id: b.dataset.forget });
});
$("rd-pw-open").onclick = () => rdCmd("open-password");
$("rd-pw-new").onclick = async () => {
  if (await confirmDialog("Make a new random password? Every signed-in device must sign in again with the new one.", { ok: "New password" })) rdCmd("password");
};
$("rd-pw-set").onclick = async () => {
  const v = $("rd-pw").value;
  if (v.length < 8) { toast("At least 8 characters.", "err"); return; }
  if (await rdCmd("password", { password: v }) && $("rd-pw").value === v) $("rd-pw").value = "";
};
