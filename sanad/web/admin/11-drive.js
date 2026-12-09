"use strict";
/* Sanad admin page, part 11 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ Drive (redesigned 2026-11-19)
   Simplified 2026-12-07 (user's Files Q&A): one status line + a gear (settings drawer: sharing, connection, storage,
   where uploads are kept), one list of files (every upload private until Get link; rows: Preview, Download, Get/Copy
   link, Delete, ⋯ for the rest; tick boxes for select-many Delete), Shared folders (never expire) and Trash folded
   below. Shared folders' own page /u/<token> is the folder browser. Rows keep a "⋯" drawer open across polls (dvOpen).
   Previews load from the share server on this host (http://<this host>:<drive port>/d/<token>?p=1, not counted). */
let drv = null, drvPending = 0, drvReading = false, drvReadId = 0;
const fsize = (b) => b < 1024 ? b + " B" : b < 1048576 ? (b / 1024).toFixed(0) + " KB" : b < 1073741824 ? (b / 1048576).toFixed(1) + " MB" : (b / 1073741824).toFixed(2) + " GB";
const ext = (n) => { const m = /\.([A-Za-z0-9]{1,5})$/.exec(n); return m ? m[1].toUpperCase().slice(0, 4) : "FILE"; };
const DV_I = {
  more: '<svg class="i" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/></svg>',
  copy: '<svg class="i" viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>',
  open: '<svg class="i" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/></svg>',
  phone: '<svg class="i" viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/></svg>',
  x: '<svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  prev: '<svg class="i" viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>',
  next: '<svg class="i" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>',
  play: '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l10.5-6.5z"/></svg>',
  restore: '<svg class="i" viewBox="0 0 24 24"><path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5"/></svg>',
};
let drvSig = "", drvAt = 0, drvScroll = "";
const drvNew = {};          /* key -> time it was added here (highlight the new row) */
const dvOpen = new Set();   /* rows whose "⋯" drawer is open: "f:<key>" / "r:<id>" */
const dvSel = new Set();    /* ticked rows for select-many Delete: "f:<file key>" / "n:<note id>" (15-share.js) */
let drvTo = (function () { try { return localStorage.getItem("sanad-drive-to") === "phone" ? "phone" : "pc"; } catch (e) { return "pc"; } })();
function drvCanPoll() {
  return !drvPending && $("dvv").hidden
    && !document.querySelector("#tab-share select:focus, #tab-share input:focus:not(#dr-filter, #sh-text, .dv-sel), #tab-share .arm");
}
async function loadDrive(quiet) {
  if (quiet && (drvReading || !drvCanPoll())) return;
  const id = ++drvReadId, retry = $("dr-retry");
  drvReading = true;
  retry.disabled = true;
  try {
    const d = await api("GET", "/api/admin/drive"), sig = JSON.stringify(d);
    if (id !== drvReadId || drvPending || (quiet && !drvCanPoll())) return;
    const first = !drv;
    /* polls re-render only when something changed (or once a minute for the countdowns), so hover and clicks aren't lost */
    if (first || !quiet || sig !== drvSig || Date.now() - drvAt >= 60000) {
      drv = d; drvSig = sig; drvAt = Date.now(); renderDrive();
    }
    if (first) ["dr-enable", "dr-gear", "rq-new", "tr-days"].forEach((key) => { $(key).disabled = false; });
    $("dr-retry").hidden = true;
    return true;
  } catch (e) {
    if (id !== drvReadId) return;
    const msg = drv ? "Couldn't refresh Drive. Showing the last update." : "Couldn't load Drive.";
    const label = $("dr-status-t");
    const detail = msg + " " + e.message;
    if (label.textContent !== detail) label.textContent = detail;
    $("dr-status").dataset.tone = "bad";
    retry.hidden = false;
    return false;
  } finally {
    if (id === drvReadId) { drvReading = false; retry.disabled = false; }
  }
}
async function drvAction(cmd, body, control, ok) {
  drvPending++;
  control.disabled = true;
  try {
    return await run(api("POST", "/api/admin/drive/" + cmd, body), ok);
  } finally {
    control.disabled = false;
    if (--drvPending === 0 && await loadDrive() === false && drv) renderDrive();
  }
}
$("dr-retry").onclick = () => loadDrive();
setInterval(() => {
  if (tab === "share" && !document.hidden) loadDrive(true);
}, 8000);
function drvReady() { return drv.enabled && drv.running && drv.public_ip; }
function drvOutside(d, now = Date.now() / 1000) {
  const hs = d.https || {}, seconds = hs.until ? hs.until - now : null;
  const valid = hs.on && (seconds == null || seconds > 0);
  const blocked = !d.enabled ? "Turn on sharing to make outside links available."
    : !d.running ? "The Drive server isn’t running."
    : !d.public_ip ? "The router hasn’t reported an outside IP address."
    : !valid && !d.mapped ? "The router hasn’t forwarded the Drive port to this PC."
    : !valid && d.fw_blocked ? "Windows Firewall blocks the HTTP Drive port." : "";
  const reason = blocked || (!d.firewall && !valid ? "Windows Firewall access hasn’t been confirmed."
    : valid ? "HTTPS links are configured. Reachability depends on your internet connection."
    : hs.wanted ? "HTTPS isn’t ready. Links currently use unencrypted HTTP."
    : "Links use unencrypted HTTP.");
  const cert = !hs.wanted && !hs.on ? "Off" : seconds != null && seconds <= 0 ? "Expired" : valid ?
    (seconds != null ? `Valid · ${Math.ceil(seconds / 86400)} day${seconds > 86400 ? "s" : ""} left` : "Active · expiry unknown")
    : hs.error ? "Certificate unavailable" : hs.wanted ? "Waiting for certificate" : "Off";
  return { label: blocked ? "Outside links unavailable" : !d.firewall && !valid ? "Outside access unconfirmed" :
    valid ? "Outside links ready · HTTPS" : "Outside links ready · HTTP", reason, cert,
    ports: `${d.port}/TCP ${d.mapped ? "forwarded" : "not forwarded"}${valid ? " · 443/TCP HTTPS" : ""}`,
    tone: blocked || !d.firewall && !valid ? "warn" : "ok" };
}
const shareBase = () => `http://${location.hostname}:${drv.port}`;
const tokenOf = (f) => (f.local || "").split("/d/")[1] || "";
/* links with a password: /admin's own previews and "Open" carry ?a=<auth> (the server's cookie value) */
const authQ = (x, first) => x && x.auth ? (first ? "?" : "&") + "a=" + encodeURIComponent(x.auth) : "";
const pinTag = (x) => x.pin ? `<button type="button" class="ntag pin" data-pin="${esc(x.pin)}" title="Needs this password. Click to copy it." aria-label="Copy link password">${svg("lock")} ${esc(x.pin)}</button>` : "";
const pinBox = (kind, i, x) => `<label class="sw" title="Empty = no password. Changing it asks everyone for the new one.">Password <input type="text" class="dv-pin" data-${kind}="pin" data-i="${i}" maxlength="32" value="${esc(x.pin || "")}" placeholder="None" spellcheck="false" autocomplete="off"></label>`;
const withPin = (url, x) => x.pin ? `${url}\nPassword / الرقم السري: ${x.pin}` : url;
const fkind = (n) => {
  const e = (/\.([^.]+)$/.exec(n) || [, ""])[1].toLowerCase();
  if (/^(jpe?g|png|gif|webp|bmp|avif|svg)$/.test(e)) return "img";
  if (/^(mp4|webm|m4v|mov|mkv|ogv)$/.test(e)) return "vid";
  if (/^(mp3|m4a|wav|ogg|oga|opus|aac|flac|weba)$/.test(e)) return "aud";
  if (e === "pdf") return "pdf";
  if (/^(txt|md|json|csv|tsv|log|xml|html?|css|js|ts|py|ini|cfg|conf|yaml|yml|toml|srt|vtt|sql|bat|ps1|sh)$/.test(e)) return "txt";
  return "";
};
function linkState(d, expired) {   /* one tag for a link: works / why not */
  return !d.enabled ? '<span class="ntag off">Sharing off</span>'
    : expired ? '<span class="ntag blk">Expired</span>'
    : !drvReady() ? '<span class="ntag part">Link not ready</span>' : "";
}
function expSelect(kind, i, expires, expired, words) {
  const left = expires ? expires - Date.now() / 1000 : 0;
  return `<select data-${kind}="expiry" data-i="${i}" title="How long the link works, counted from now">`
    + (expired ? '<option value="keep" selected disabled>Expired</option>' : expires ? `<option value="keep" selected>${words[0]} ${dur(left)}</option>` : "")
    + [[0, "Never expires"], [1, words[1] + " 1 day"], [7, words[1] + " 7 days"], [30, words[1] + " 30 days"]].map(([v, l]) => `<option value="${v}"${!expires && !v ? " selected" : ""}>${l}</option>`).join("") + "</select>";
}
function renderDrive() {
  const d = drv, ph = d.phone || {};
  /* status strip */
  $("dr-enable").checked = d.enabled;
  const hs = d.https || {};
  const outside = drvOutside(d);
  $("dr-on").textContent = outside.label;
  $("dr-on").dataset.tone = outside.tone;
  $("dr-on-sub").textContent = outside.reason;
  $("dr-outside").innerHTML = [["Public IP", d.public_ip || "Unknown"], ["HTTPS certificate", outside.cert], ["Ports", outside.ports]]
    .map(([label, value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join("");
  const v = ph.vols || {}, used = (x) => x ? x.used : 0, cap = (x) => x ? x.size : 0;
  const pcBar = `<div class="dv-st"><b>This PC</b> · ${fsize(d.free)} free<div class="bar"><b style="width:${d.disk_total ? Math.round((1 - d.free / d.disk_total) * 100) : 0}%"></b></div></div>`;
  const phTot = cap(v.int) + cap(v.card), phUsed = used(v.int) + used(v.card);
  const phBar = ph.ok ? `<div class="dv-st" title="Phone storage for Drive: ${fsize(cap(v.int))} of its own storage${v.card ? " + the memory card (" + fsize(cap(v.card)) + ")" : ""}"><b>Phone</b> · ${fsize(ph.free)} free of ${fsize(phTot)}
      <div class="bar"><b style="width:${phTot ? Math.min(100, Math.round(phUsed / phTot * 100)) : 0}%"></b></div></div>`
    : '<div class="dv-st"><b>Phone</b> · not connected<div class="bar"></div></div>';
  $("dr-store").innerHTML = pcBar + phBar;
  /* the page's one status line (the rest is behind the gear) */
  const line = !d.enabled ? "Links off (turn sharing on in Settings)" : outside.label;
  const room = [`${fsize(d.free)} free on this PC`, ph.ok ? `${fsize(ph.free)} on the phone` : ""].filter(Boolean).join(" · ");
  const status = line + " · " + room;
  if ($("dr-status-t").textContent !== status) $("dr-status-t").textContent = status;
  $("dr-status").dataset.tone = !d.enabled ? "off" : outside.tone;
  $("dr-status").title = outside.reason;
  /* settings drawer */
  if (document.activeElement !== $("dr-port")) $("dr-port").value = d.port;
  const ck = (cls, text, btn) => `<div class="ck"><i class="${cls}"></i><span>${text}</span><span>${btn || ""}</span></div>`;
  $("dr-checks").innerHTML = [
    ck(d.running ? "ok" : d.enabled ? "bad" : "", d.running ? `Share server running on port ${d.port}` : d.enabled ? esc(d.error || "Share server not running") : "Share server off"),
    ck(d.mapped ? "ok" : d.enabled ? "bad" : "", d.mapped ? `Router forwards port ${d.port} to this PC` : d.enabled ? esc(d.upnp_error || "Router forward missing (retries every 5 min)") : "Router forward closed"),
    ck(d.firewall ? "ok" : d.fw_blocked ? "bad" : "warn", d.firewall ? "Windows Firewall allows it" : d.fw_blocked ? `Windows Firewall blocks it (rule “${esc(d.fw_blocked)}”)` : "Windows Firewall may block people from outside",
      d.firewall ? "" : '<button class="b sm" id="dr-fw">Allow in firewall</button>'),
    ck(d.public_ip ? "ok" : "bad", d.public_ip ? `Outside address <span class="mono">${esc(d.public_ip)}</span>` : "Outside address unknown (router UPnP didn't answer)"),
    ck(hs.on ? "ok" : hs.wanted && d.enabled ? "warn" : "",
      hs.on ? `HTTPS on: links are encrypted (free Let's Encrypt certificate, renews by itself; this one until ${new Date(hs.until * 1000).toLocaleString()})`
        : hs.wanted ? esc(hs.error || "HTTPS: getting a certificate (tries every 5 min)") : "HTTPS off: links are plain http (not encrypted)",
      `<button class="b sm" id="dr-https">${hs.wanted ? "Turn HTTPS off" : "Turn HTTPS on"}</button>`),
  ].join("");
  $("dr-https").onclick = () => drvHttps(!hs.wanted);
  if ($("dr-fw")) $("dr-fw").onclick = drvFirewall;
  if (ph.ok && document.activeElement !== $("dr-ph-gb") && $("dr-ph-own").hidden) {
    /* sizes offered follow the phone that's plugged in (up to its own size); "auto" = half of it, "all" = all of it,
       "Choose an amount" = any number of GB (2026-12-05, user: "let me put it all the storage") */
    const auto = ph.gb === "auto", all = ph.gb === "all", max = ph.data_gb || 16;
    const gbs = [0, 1, 2, 4, 5, 8, 12, 16, 24, 32, 48, 64, 96, 128, 256, 512].filter((g) => g < max);
    if (!auto && !all && gbs.indexOf(+ph.gb) < 0) gbs.push(+ph.gb);
    gbs.sort((a, b) => a - b);
    $("dr-ph-gb").innerHTML = `<option value="auto"${auto ? " selected" : ""}>Auto: half of ${esc(ph.phone || "the phone")} (${ph.auto_gb} GB)</option>`
      + `<option value="all"${all ? " selected" : ""}>All of its storage (${ph.data_gb ? ph.data_gb + " GB" : "all"})</option>`
      + gbs.map((g) => `<option value="${g}"${!auto && !all && g === +ph.gb ? " selected" : ""}>${g ? g + " GB of its storage" : "none of its storage"}</option>`).join("")
      + `<option value="own">Choose an amount…</option>`;
    $("dr-ph-own-gb").max = max;
    $("dr-ph-note").textContent = (v.int ? `Phone storage: ${fsize(v.int.used)} used of ${fsize(v.int.size)} (the phone has ${fsize(v.int.fs_free)} free). ` : "")
      + (v.card ? `Memory card: ${fsize(v.card.used)} used of ${fsize(v.card.size)}. ` : "No memory card. ") + "New files go to the phone's storage first (faster), then the card.";
  }
  $("dr-ph-gb").disabled = !ph.ok;
  if (!ph.ok) $("dr-ph-note").textContent = "The phone isn't connected.";
  /* where uploads go */
  renderDrvDestination();
  if (!$("rq-form").hidden) $("rq-to").options[1].disabled = !ph.ok;
  /* copy jobs */
  const what = { upload: "Copying to the phone", inbox: "Received, copying to the phone", to_phone: "Moving to the phone", to_pc: "Moving to this PC" };
  $("dr-jobs").innerHTML = (d.jobs || []).map((j) => `<div class="j"><span class="ntag part">${j.state === "copying" ? "Copying…" : j.state === "failed" ? "Failed" : "Waiting"}</span><span class="t" dir="auto">${esc(what[j.what] || "Copying")}: ${esc(j.name)}</span><small>${fsize(j.size)}${j.state === "copying" ? " · about " + dur(Math.max(5, j.size / 5e6)) : ""}</small>${j.error ? `<small class="err" title="${esc(j.error)}">${j.state === "failed" ? esc(j.error) : "retrying (phone unplugged?)"}</small>` : ""}</div>`).join("");
  renderReqs();
  renderFiles();
  renderTrash();
}
function renderDrvDestination() {
  const ph = drv.phone || {}, offline = drvTo === "phone" && !ph.ok;
  seg("dr-to", drvTo, (x) => {
    drvTo = x;
    try { localStorage.setItem("sanad-drive-to", x); } catch (e) {}
    renderDrvDestination();
  });
  $$("#dr-to button").forEach((b) => {
    b.disabled = b.dataset.v === "phone" && !ph.ok;
    b.setAttribute("aria-pressed", String(b.dataset.v === drvTo));
  });
  const note = $("dr-to-note");
  note.hidden = drvTo !== "phone";
  note.textContent = offline ? "Phone disconnected: uploads go to this PC until it's back." : drvTo === "phone"
    ? `${fsize(ph.free)} free on the phone. Files go to the PC first, then copy to the phone (Sanad Pocket only lists files on this PC).` : "";
}
/* ---------- trash (2026-11-23, like Immich): deleted things wait here, Restore brings them back with their link */
function renderTrash() {
  const d = drv, items = d.trash || [], now = Date.now() / 1000;
  $("tr-count").textContent = items.length ? `${items.length} item${items.length === 1 ? "" : "s"}` : "";
  const tdays = $("tr-days");
  if (![...tdays.options].some((o) => o.value === String(d.trash_days))) tdays.add(new Option(`Keep ${d.trash_days} days`, String(d.trash_days)));
  if (document.activeElement !== tdays) tdays.value = String(d.trash_days);
  $("tr-empty").hidden = !items.length;
  const rows = items.map((t, i) => {
    const from = t.what === "share" ? "Shared folder (with its link)" : t.what === "req"
      ? `From “${t.folder}”${t.path.indexOf("/") > 0 ? " / " + t.path.slice(0, t.path.lastIndexOf("/")) : ""}` : "Files with links";
    const tags = [];
    if (t.where === "phone") tags.push('<span class="ntag acc">Phone</span>');
    if (t.what === "share") tags.push('<span class="ntag acc">Shared folder</span>');
    const sub = [from, t.dir ? `${t.count} file${t.count === 1 ? "" : "s"} · ${fsize(t.size)}` : fsize(t.size),
      `deleted ${ago(t.deleted)}${t.by === "link" ? " via its link" : ""}`,
      t.purge_at > now ? `gone for good in ${dur(t.purge_at - now)}` : "goes at the next cleanup"].join(" · ");
    return `<div class="dv-row" data-id="${esc(t.id)}"><div class="dv-main">
      <span class="dv-ic ${t.dir ? "fold" : "trash " + fkind(t.name)}">${t.dir ? svg("folder") : `<span class="e">${esc(ext(t.name))}</span>`}</span>
      <div class="dv-txt"><div class="dv-name"><span class="t" dir="auto" title="${esc(t.name)}">${esc(t.name)}</span>${tags.join("")}</div><div class="dv-sub" title="${esc(sub)}">${esc(sub)}</div></div>
      <div class="dv-acts"><button class="b primary sm" data-tr="restore" data-i="${i}" title="Put it back where it was${t.had_link ? ", with the same link" : ""}">${DV_I.restore}Restore</button>
        <button class="b sm danger" data-tr="purge" data-i="${i}">Delete forever</button></div></div></div>`;
  });
  $("tr-list").innerHTML = rows.length ? rows.join("") : `<div class="dv-empty">${svg("trash")}<b>Trash is empty</b>${d.trash_days
    ? `Deleted files, shared folders and things people delete through a link wait here ${d.trash_days} days, then go for good.`
    : "The trash is off: deleting removes at once (PC files go to the Recycle Bin)."}</div>`;
}
$("tr-list").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tr]");
  if (!b || !drv) return;
  const t = (drv.trash || [])[+b.dataset.i];
  if (!t) return;
  const go = () => drvAction("trash-" + b.dataset.tr, { id: t.id }, b);
  if (b.dataset.tr === "purge") armed(b, "Gone for good?", go); else go();
});
$("tr-empty").onclick = (e) => {
  const b = e.currentTarget;
  armed(b, `Delete all ${(drv && drv.trash || []).length} for good?`, () => drvAction("trash-empty", {}, b));
};
$("tr-days").onchange = (e) => drvAction("trash-days", { days: +e.target.value }, e.target);
/* ---------- files with links */
const drvFilter = () => $("dr-filter").value.trim().toLocaleLowerCase();
const drvFileMatches = (f, query) => f.name.toLocaleLowerCase().includes(query);
function renderFiles() {
  const d = drv, ready = drvReady(), now = Date.now() / 1000, query = drvFilter();
  for (const k of [...dvSel]) if (k.indexOf("f:") === 0 && !d.files.some((f) => "f:" + f.key === k)) dvSel.delete(k);
  const rows = d.files.map((f, i) => {
    if (!drvFileMatches(f, query)) return "";
    const onPhone = f.where === "phone", k = fkind(f.name), key = "f:" + f.key, open = dvOpen.has(key), on = dvSel.has(key);
    const live = ready && !f.expired && !f.off, isNew = drvNew[f.key] && Date.now() - drvNew[f.key] < 20000;
    const canSee = !f.dir && k;
    /* pictures (also HEIC) and videos: the share server's small thumbnail (?t=1, made once with ffmpeg, cached) */
    const tb = (k === "img" || k === "vid" || /\.(heic|heif)$/i.test(f.name)) && d.running && !f.expired
      ? `<img loading="lazy" alt="" src="${esc(shareBase() + "/d/" + tokenOf(f) + "?t=1&v=" + f.mtime + authQ(f))}" onerror="this.remove()">${k === "vid" ? `<span class="vb">${DV_I.play}</span>` : ""}` : "";
    const thumb = f.dir ? `<span class="dv-ic fold">${svg("folder")}</span>`
      : `<span class="dv-ic ${k}${canSee ? " click" : ""}" data-dr="view" data-i="${i}">${tb}<span class="e">${esc(ext(f.name))}</span>${onPhone ? `<span class="ph" title="On the phone${f.vol === "card" ? " (memory card)" : ""}">${DV_I.phone}</span>` : ""}</span>`;
    const tags = [];
    if (isNew) tags.push('<span class="ntag acc">New</span>');
    if (onPhone) tags.push(`<span class="ntag acc">Phone${f.vol === "card" ? " · card" : ""}</span>`);
    if (f.from === "phone") tags.push('<span class="ntag acc" title="Sent from your phone (Sanad Pocket)">From phone</span>');
    if (f.off) tags.push('<span class="ntag off" title="Only you see it (here and in Sanad Pocket). Get link makes a link for other people.">Private</span>');
    if (f.moving) tags.push('<span class="ntag part">Moving…</span>');
    if (f.pin && !f.off) tags.push(pinTag(f));
    const st = f.off ? "" : linkState(d, f.expired); if (st) tags.push(st);
    if (f.expires && !f.expired && !f.off) tags.push(`<span class="ntag on" title="${esc(new Date(f.expires * 1000).toLocaleString())}">${dur(f.expires - now)} left</span>`);
    const dl = f.off ? "" : f.downloads ? `${f.downloads} download${f.downloads === 1 ? "" : "s"}${f.last ? ", last " + ago(f.last) : ""}` : "link not used yet";
    const sub = [f.dir ? "folder → .zip" : "", fsize(f.size), "added " + ago(f.mtime), dl].filter(Boolean).join(" · ");
    const mv = f.dir ? "" : onPhone ? `<button class="b sm" data-dr="move" data-to="pc" data-i="${i}" title="Copy it to this PC and remove it from the phone. Same link."${f.moving ? " disabled" : ""}>Move to PC</button>`
      : `<button class="b sm" data-dr="move" data-to="phone" data-i="${i}" title="Move it to the phone to free space here. Same link."${f.moving || !(d.phone || {}).ok ? " disabled" : ""}>Move to phone</button>`;
    /* the "⋯" drawer: everything that isn't one of the four everyday buttons */
    const more = open ? `<div class="dv-more">${f.off ? "" : expSelect("dr", i, f.expires, f.expired, ["Expires in", "Works"]) + pinBox("dr", i, f)}
        ${f.off ? "" : `<button class="b sm" data-dr="relink" data-i="${i}" title="Make a new link; the old one stops working">New link</button>`}${mv}
        ${f.off ? "" : `<button class="b sm" data-dr="private" data-i="${i}" title="The link stops working; you and your phone still see the file">Make private</button>`}
        ${onPhone || f.dir || !f.sid ? "" : `<button class="b sm" data-dr="launch" data-i="${i}" title="Open it on this PC">Open on PC</button>`}
        ${onPhone ? "" : `<button class="b sm" data-dr="show" data-i="${i}">Show in Explorer</button>`}
        ${live ? `<code dir="ltr">${esc(f.url)}</code>` : ""}</div>` : "";
    const linkBtn = f.off ? `<button class="b sm" data-dr="getlink" data-i="${i}" title="Make a link other people can open, and copy it"${ready ? "" : " disabled"}>${DV_I.copy}Get link</button>`
      : `<button class="b primary sm" data-dr="copy" data-i="${i}"${live ? "" : " disabled"}>${DV_I.copy}Copy link</button>`;
    const del = d.trash_days ? "Move to trash" : onPhone ? "Delete" : "Delete (Recycle Bin)";
    return `<div class="dv-row${isNew ? " new" : ""}${on ? " sel" : ""}" data-name="${esc(f.key)}"><div class="dv-main">
      <input type="checkbox" class="dv-sel" data-sel="${esc(key)}"${on ? " checked" : ""} aria-label="Select ${esc(f.name)}">${thumb}
      <div class="dv-txt"><div class="dv-name">${canSee
        ? `<button class="t click dv-preview" dir="auto" data-dr="view" data-i="${i}" title="Preview ${esc(f.name)}">${esc(f.name)}</button>`
        : `<span class="t" dir="auto" title="${esc(f.name)}">${esc(f.name)}</span>`}${tags.join("")}</div><div class="dv-sub">${sub}</div></div>
      <div class="dv-acts">${canSee ? `<button class="b icon sm" data-dr="view" data-i="${i}" title="Preview" aria-label="Preview ${esc(f.name)}">${svg("eye")}</button>` : ""}${f.dir ? "" : `<a class="b icon sm" data-dl="1" href="/api/share/download?key=${encodeURIComponent(f.key)}" download="${esc(f.name)}" aria-label="Download ${esc(f.name)}" title="Download to this device">${svg("download")}</a>`}${linkBtn}
        <button class="b icon sm danger" data-dr="delete" data-i="${i}" title="${del}" aria-label="${del}: ${esc(f.name)}"${f.moving ? " disabled" : ""}>${svg("trash")}</button>
        <button class="b icon sm${open ? " on" : ""}" data-dr="more" data-i="${i}" title="More" aria-label="More options for ${esc(f.name)}" aria-expanded="${open}">${DV_I.more}</button></div></div>${more}</div>`;
  }).filter(Boolean);
  $("dr-find").hidden = !d.files.length && !$("dr-filter").value;
  $("dr-filter-clear").hidden = !$("dr-filter").value;
  const count = query ? `${rows.length} of ${d.files.length} files` : "";
  if ($("dr-filter-count").textContent !== count) $("dr-filter-count").textContent = count;
  $("dr-list").innerHTML = rows.length ? rows.join("") : query
    ? `<div class="dv-empty">${svg("file")}<b>No matching files</b>Try a different name or clear the search.</div>`
    : `<div class="dv-empty">${svg("file")}<b>No files yet</b>Drop a file in the box above. It stays private until you pick Get link.</div>`;
  if (drvScroll) {
    const r = $$("#dr-list .dv-row").find((x) => x.dataset.name === drvScroll);
    drvScroll = "";
    if (r) r.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  dvSelBar();
}
/* ---------- select many + Delete (replaces Clear shelf, 2026-12-07): files go to the trash, notes are removed */
function dvSelBar() {
  const n = dvSel.size;
  $("dr-selbar").hidden = !n;
  if (!n) return;
  const files = [...dvSel].filter((k) => k.indexOf("f:") === 0).length, notes = n - files;
  $("dr-selcount").textContent = [files && `${files} file${files === 1 ? "" : "s"}`, notes && `${notes} note${notes === 1 ? "" : "s"}`].filter(Boolean).join(" and ") + " selected";
}
function dvAllKeys() {
  const query = drvFilter();
  return (drv ? drv.files.filter((f) => drvFileMatches(f, query)).map((f) => "f:" + f.key) : [])
    .concat(shItems.filter((i) => i.kind === "text").map((i) => "n:" + i.id));
}
$("tab-share").addEventListener("change", (e) => {
  const c = e.target.closest("input.dv-sel");
  if (!c) return;
  if (c.checked) dvSel.add(c.dataset.sel); else dvSel.delete(c.dataset.sel);
  const row = c.closest(".dv-row, .sh-item");
  if (row) row.classList.toggle("sel", c.checked);
  dvSelBar();
});
const dvSelRender = () => { if (drv) renderFiles(); shRender(); };
$("dr-selall").onclick = () => { dvAllKeys().forEach((k) => dvSel.add(k)); dvSelRender(); };
$("dr-selnone").onclick = () => { dvSel.clear(); dvSelRender(); };
$("dr-seldel").onclick = (e) => {
  const b = e.currentTarget, n = dvSel.size;
  armed(b, `Delete ${n}?`, async () => {
    const keys = [...dvSel];
    drvPending++;
    b.disabled = true;
    let ok = 0, bad = 0;
    for (const k of keys) {
      try {
        if (k.indexOf("n:") === 0) await api("POST", "/api/share/delete", { id: k.slice(2) });
        else await api("POST", "/api/admin/drive/delete", { name: k.slice(2) });
        dvSel.delete(k); ok++;
      } catch (err) { bad++; }
    }
    b.disabled = false;
    drvPending--;
    toast(bad ? `${ok} deleted, ${bad} couldn't be deleted.` : drv && drv.trash_days ? `${ok} moved to the trash.` : `${ok} deleted.`, bad ? "err" : "ok");
    await loadDrive();
    shRefresh();
    dvSelBar();
  });
};
$("dr-filter").oninput = renderFiles;
$("dr-filter-clear").onclick = () => {
  const input = $("dr-filter");
  input.value = "";
  input.focus();
  renderFiles();
};
/* ---------- shared folders (upload links) */
let rqFresh = "";
function renderReqs() {
  const d = drv, ready = drvReady(), reqs = d.requests || [];
  $("rq-count").textContent = reqs.length ? `${reqs.length} folder${reqs.length === 1 ? "" : "s"}` : "";
  const rows = reqs.map((r, i) => {
    const key = "r:" + r.id, open = dvOpen.has(key);
    const live = r.open && !r.expired, accessible = !r.expired && (r.open || r.manage);
    /* Open = the real link (https:// once HTTPS is on, what people get); the LAN http:// port only when it isn't ready */
    const usable = accessible && ready;
    const openUrl = !accessible || !d.running ? "" : usable && r.url ? r.url + authQ(r, true) : shareBase() + "/u/" + r.token + authQ(r, true);
    const tags = [];
    if (rqFresh === r.id) tags.push('<span class="ntag acc">New</span>');
    if (r.where === "phone") tags.push('<span class="ntag acc">Phone</span>');
    if (!r.manage) tags.push('<span class="ntag off" title="They can only send files; they can\'t see them">Upload only</span>');
    if (r.pin) tags.push(pinTag(r));
    const st = !d.enabled ? '<span class="ntag off">Sharing off</span>' : r.expired ? '<span class="ntag blk">Expired</span>'
      : !r.open ? `<span class="ntag off">${r.manage ? "Browse only" : "Closed"}</span>` : !ready ? '<span class="ntag part">Link not ready</span>' : "";
    if (st) tags.push(st);
    if (r.uploading && live) tags.push('<span class="ntag part">Receiving…</span>');
    if (r.waiting) tags.push(`<span class="ntag part">${r.waiting} copying to the phone</span>`);
    if (r.offline) tags.push('<span class="ntag blk">Phone not connected</span>');
    const lim = r.max_bytes ? `${fsize(r.received)} of ${fsize(r.max_bytes)}` : fsize(r.received);
    const sub = [["Files", `${r.count} · ${lim}`], ["Destination", r.where === "phone" ? "Phone" : "PC"],
      [r.last ? "Last upload" : "Created", r.last || r.created ? ago(r.last || r.created) : "Unknown"]];
    const summary = sub.map(([label, value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join("");
    const GB = 1073741824, curGb = r.max_bytes / GB, full = r.max_bytes && r.received >= r.max_bytes * 0.95;
    const gbs = [1, 5, 10, 20, 50, 100, 200, 500];
    if (curGb && gbs.indexOf(curGb) < 0) gbs.push(curGb);
    gbs.sort((a, b) => a - b);
    const limSel = `<select data-rq="limit" data-i="${i}" title="The most it can hold"${full ? ' class="exp"' : ""}>`
      + gbs.map((g) => `<option value="${g}"${g === curGb ? " selected" : ""}${g * GB < r.received ? " disabled" : ""}>${g === curGb && full ? "Full · " : ""}Up to ${+g.toFixed(2)} GB</option>`).join("")
      + `<option value="0"${!r.max_bytes ? " selected" : ""}>No size limit</option></select>`;
    const more = open ? `<div class="dv-more">${limSel}${pinBox("rq", i, r)}
        <label class="sw" title="Closed: no new files (with browsing on, they can still look and download)"><span class="switch"><input type="checkbox" data-rq="open" data-i="${i}"${r.open ? " checked" : ""}><span></span></span>Taking files</label>
        <label class="sw" title="On: they can browse, preview, download, make folders and delete. Off: they can only send."><span class="switch"><input type="checkbox" data-rq="manage" data-i="${i}"${r.manage ? " checked" : ""}><span></span></span>Browse &amp; organize</label>
        ${r.where === "phone" ? "" : `<button class="b sm" data-rq="show" data-i="${i}">Show in Explorer</button>`}<span class="sp"></span>
        <button class="b sm danger" data-rq="delete" data-i="${i}" title="Deletes the link and every file in it${d.trash_days ? ` (to the trash for ${d.trash_days} days: Restore brings both back)` : r.where === "phone" ? "" : " (to the Recycle Bin)"}">Delete folder</button>
        ${usable ? `<code dir="ltr">${esc(r.url)}</code>` : ""}</div>` : "";
    const icon = svg("folder") + (r.where === "phone" ? `<span class="ph">${DV_I.phone}</span>` : "");
    return `<div class="dv-row${rqFresh === r.id ? " new" : ""}" data-id="${esc(r.id)}"><div class="dv-main">
      ${openUrl ? `<a class="dv-ic fold" href="${esc(openUrl)}" target="_blank" rel="noopener" aria-label="Open ${esc(r.name)}">${icon}</a>` : `<span class="dv-ic fold">${icon}</span>`}
      <div class="dv-txt"><div class="dv-name"><span class="t" dir="auto" title="${esc(r.name)}">${esc(r.name)}</span>${tags.join("")}</div><dl class="rq-summary">${summary}</dl></div>
      <div class="dv-acts"><button class="b primary sm" data-rq="copy" data-i="${i}"${usable ? "" : " disabled"}>${DV_I.copy}Copy link</button>
        ${openUrl ? `<a class="b sm" href="${esc(openUrl)}" target="_blank" rel="noopener">${DV_I.open}Open</a>`
          : `<button class="b sm" disabled>${DV_I.open}Open</button>`}
        <button class="b icon sm${open ? " on" : ""}" data-rq="more" data-i="${i}" title="More" aria-label="More options for ${esc(r.name)}" aria-expanded="${open}">${DV_I.more}</button></div></div>${more}</div>`;
  });
  $("rq-list").innerHTML = rows.length ? rows.join("") : `<div class="dv-empty">${svg("folder")}<b>No shared folders</b>Create a folder to receive files by link. Choose whether visitors can also browse and manage its contents.</div>`;
}
function drvCopy(text, btn, said) {   /* the LAN admin page (http://192.168…) has no navigator.clipboard, so fall back to execCommand */
  const ok = () => {
    toast(said || "Link copied", "ok");
    if (btn && btn.tagName === "BUTTON") {
      if (!btn._copyTimer) btn._copyLabel = btn.innerHTML;
      clearTimeout(btn._copyTimer);
      btn.textContent = "Copied ✓";
      btn._copyTimer = setTimeout(() => { btn.innerHTML = btn._copyLabel; btn._copyTimer = null; }, 1600);
    }
  };
  const legacy = () => {
    const t = document.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.appendChild(t); t.select();
    let done = false; try { done = document.execCommand("copy"); } catch (e) {}
    t.remove();
    if (done) ok(); else toast("Couldn't copy. Open More to select and copy the link.", "err");
  };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(ok, legacy); else legacy();
}
async function drvFirewall() {
  const b = $("dr-fw"), label = b.textContent;
  b.textContent = "Press Yes in Windows…";
  await drvAction("firewall", {}, b);
  b.textContent = label;
}
async function drvHttps(on) {
  const b = $("dr-https"), label = b.textContent;
  b.textContent = on ? "Getting a certificate…" : "Turning off…";
  await drvAction("https", { on }, b);
  b.textContent = label;
}
$("dr-enable").onchange = (e) => drvAction("enable", { on: e.target.checked }, e.target);
$("dr-gear").onclick = (e) => {
  const settings = $("dr-settings"), b = e.currentTarget;
  settings.hidden = !settings.hidden;
  b.classList.toggle("primary", !settings.hidden);
  b.setAttribute("aria-expanded", String(!settings.hidden));
};
$("dr-open").onclick = () => run(api("POST", "/api/admin/drive/open", {}), false);
$("dr-open-in").onclick = () => run(api("POST", "/api/admin/drive/req-show", {}), false);
$("dr-ph-gb").onchange = (e) => {
  const v = e.target.value;
  $("dr-ph-own").hidden = v !== "own";
  if (v === "own") {
    const cur = drv && drv.phone && +drv.phone.gb;
    $("dr-ph-own-gb").value = cur >= 0 ? cur : "";
    $("dr-ph-own-gb").focus();
    return;
  }
  drvAction("phone-gb", { gb: v === "auto" || v === "all" ? v : +v }, e.target);
};
$("dr-ph-own-save").onclick = async () => {
  const gb = +$("dr-ph-own-gb").value, max = (drv && drv.phone && drv.phone.data_gb) || 1024;
  if ($("dr-ph-own-gb").value === "" || !(gb >= 0 && gb <= max)) return toast(`Pick 0 to ${max} GB.`, "err");
  const r = await drvAction("phone-gb", { gb: gb }, $("dr-ph-own-save"));
  if (r) $("dr-ph-own").hidden = true;
};
$("dr-ph-own-gb").onkeydown = (e) => { if (e.key === "Enter") $("dr-ph-own-save").click(); };
$("dr-port").onkeydown = (e) => { if (e.key === "Enter") $("dr-port-save").click(); };
$("dr-port-save").onclick = async () => {
  const p = +$("dr-port").value;
  if (drv && p === drv.port) return toast("That's the current port.", "ok");
  if (!(p >= 1024 && p <= 65535) || p % 1) return toast("Pick a port from 1024 to 65535.", "err");
  const r = await drvAction("port", { port: p }, $("dr-port-save"));
  if (r && r.warn) toast(r.warn, "err");
};
$("dr-test").onclick = async () => {
  const b = $("dr-test"), m = $("dr-test-msg");
  b.disabled = true; m.textContent = "Testing… (a few seconds)"; m.style.color = "";
  try { const r = await api("POST", "/api/admin/drive/test", {}); m.textContent = r.text; m.style.color = r.reachable ? "var(--ok)" : "var(--warn)"; }
  catch (e) { m.textContent = e.message; m.style.color = "var(--bad)"; }
  b.disabled = false;
};
$("dr-list").addEventListener("click", (e) => {
  const b = e.target.closest("[data-dr]");
  if (!b || !drv || !b.dataset.dr) return;
  const f = drv.files[+b.dataset.i], act = b.dataset.dr;
  if (!f) return;
  if (act === "view") return dvView(+b.dataset.i);
  if (act === "copy") return drvCopy(withPin(f.url, f), b, f.pin && "Link and password copied");
  if (act === "more") {
    const key = "f:" + f.key;
    if (dvOpen.has(key)) dvOpen.delete(key); else dvOpen.add(key);
    renderFiles();
    $("dr-list").querySelector(`[data-dr="more"][data-i="${b.dataset.i}"]`).focus();
    return;
  }
  if (act === "show") return run(api("POST", "/api/admin/drive/open", { name: f.key }), false);
  if (act === "launch") return run(api("POST", "/api/share/open", { id: f.sid }), false);
  if (act === "getlink" || act === "private") {
    return (async () => {
      const r = await drvAction("link", { name: f.key, on: act === "getlink" }, b);
      if (r && act === "getlink") {
        const g = (drv.files || []).find((x) => x.key === f.key);
        if (g && !g.off) drvCopy(withPin(g.url, g), null, "Link copied: it works now");
      }
    })();
  }
  const go = async () => {
    const r = await drvAction(act, { name: f.key, to: b.dataset.to || "" }, b);
    if (r && act === "delete") dvOpen.delete("f:" + f.key);
  };
  if (act === "delete" || act === "relink") armed(b, act === "delete" ? "Delete?" : "New link?", go); else go();
});
$("dr-list").addEventListener("change", (e) => {
  const pi = e.target.closest("input[data-dr=pin]");
  if (pi && drv) {
    const f = drv.files[+pi.dataset.i];
    if (!f || pi.value.trim() === (f.pin || "")) return;
    return drvAction("pin", { name: f.key, pin: pi.value.trim() }, pi);
  }
  const s = e.target.closest("select[data-dr=expiry]");
  if (!s || !drv || !s.value || s.value === "keep") return;
  const f = drv.files[+s.dataset.i];
  if (!f) return;
  return drvAction("expiry", { name: f.key, days: +s.value }, s,
    +s.value ? `The link to ${f.name} now works for ${s.value} day${s.value === "1" ? "" : "s"}.` : `The link to ${f.name} never expires now.`);
});
/* shared folders: create */
$("rq-new").onclick = () => { $("rq-form").hidden = false; $("rq-new").hidden = true; if (!(drv && (drv.phone || {}).ok)) $("rq-to").value = "pc"; $("rq-to").options[1].disabled = !(drv && (drv.phone || {}).ok); $("rq-name").focus(); };
$("rq-cancel").onclick = () => { $("rq-form").hidden = true; $("rq-new").hidden = false; };
$("rq-make").onclick = async () => {
  const r = await drvAction("req-new", { name: $("rq-name").value.trim(), max_gb: +$("rq-gb").value, to: $("rq-to").value, manage: $("rq-manage").checked, pin: $("rq-pin").value.trim() },
    $("rq-make"), "Shared folder created.");
  if (!r) return;
  $("rq-name").value = ""; $("rq-pin").value = ""; $("rq-form").hidden = true; $("rq-new").hidden = false;
  rqFresh = r.id; setTimeout(() => { if (rqFresh === r.id) rqFresh = ""; }, 20000);
  renderReqs();
  const row = $$("#rq-list .dv-row").find((x) => x.dataset.id === r.id);
  if (row) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  const q = drv && (drv.requests || []).find((x) => x.id === r.id);
  if (q && q.url && drvReady()) drvCopy(withPin(q.url, q), null, q.pin && "Link and password copied");
  else toast(q ? "The link will be available when sharing is ready." : "Refresh Drive to see the new folder.");
};
$("rq-name").onkeydown = $("rq-pin").onkeydown = (e) => { if (e.key === "Enter") $("rq-make").click(); if (e.key === "Escape") $("rq-cancel").click(); };
$("tab-share").addEventListener("click", (e) => {
  const t = e.target.closest(".ntag.pin");
  if (t) { e.stopPropagation(); drvCopy(t.dataset.pin, null, "Password copied"); }
}, true);
$("rq-list").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-rq]");
  if (!b || !drv) return;
  const r = (drv.requests || [])[+b.dataset.i], act = b.dataset.rq;
  if (!r) return;
  if (act === "copy") return drvCopy(withPin(r.url, r), b, r.pin && "Link and password copied");
  if (act === "more") {
    const key = "r:" + r.id;
    if (dvOpen.has(key)) dvOpen.delete(key); else dvOpen.add(key);
    renderReqs();
    $("rq-list").querySelector(`[data-rq="more"][data-i="${b.dataset.i}"]`).focus();
    return;
  }
  if (act === "show") return run(api("POST", "/api/admin/drive/req-show", { id: r.id }), false);
  if (act === "delete") armed(b, `Delete it and its ${r.count} file${r.count === 1 ? "" : "s"}?`, async () => {
    if (await drvAction("req-delete", { id: r.id }, b)) dvOpen.delete("r:" + r.id);
  });
});
$("rq-list").addEventListener("change", (e) => {
  const el = e.target.closest("[data-rq]");
  if (!el || !drv) return;
  const r = (drv.requests || [])[+el.dataset.i];
  if (!r) return;
  const act = el.dataset.rq, id = r.id;
  if (act === "open" || act === "manage") return drvAction("req-" + act, { id, on: el.checked }, el);
  if (act === "expiry" && el.value && el.value !== "keep")
    return drvAction("req-expiry", { id, days: +el.value }, el,
      +el.value ? `“${r.name}” is open for ${el.value} day${el.value === "1" ? "" : "s"}.` : `“${r.name}” is open with no expiry.`);
  if (act === "limit") return drvAction("req-limit", { id, max_gb: +el.value }, el);
  if (act === "pin" && el.value.trim() !== (r.pin || "")) return drvAction("req-pin", { id, pin: el.value.trim() }, el);
});
/* ---------- preview (files with links) */
let dvKey = null;
function dvList() {
  const query = drvFilter();
  return drv.files.filter((f) => !f.dir && !f.expired && fkind(f.name) && drvFileMatches(f, query));
}
function dvView(i) {
  const f = drv.files[i];
  if (!f) return toast("No preview", "err");
  if (f.dir || !fkind(f.name)) return;
  dvKey = f.key;
  /* /admin's own route: works for private files (sent from the phone, no link yet), expired links and with
     sharing off (2026-12-05: "Preview unavailable" on a screenshot the phone sent) */
  const k = fkind(f.name), view = "/api/admin/drive/view?key=" + encodeURIComponent(f.key), url = view + "&p=1", b = $("dvv-b");
  $("dvv-t").textContent = f.name; $("dvv-s").textContent = fsize(f.size);
  $("dvv-dl").href = view + "&dl=1"; $("dvv-dl").setAttribute("download", f.name);
  const none = `<div class="none">Preview unavailable. Use Download to open the file.</div>`;
  if (k === "img") b.innerHTML = `<img alt="" src="${esc(url)}">`;
  else if (k === "vid") b.innerHTML = `<video controls autoplay playsinline src="${esc(url)}"></video>`;
  else if (k === "aud") b.innerHTML = `<audio controls autoplay src="${esc(url)}"></audio>`;
  else if (k === "pdf") b.innerHTML = `<iframe src="${esc(url + "&inline=1")}"></iframe>`;
  else if (k === "txt") {
    b.innerHTML = f.size ? "<pre>Loading…</pre>" : '<div class="none">This file is empty.</div>';
    const pre = b.querySelector("pre");
    if (pre) fetch(url, { headers: { Range: "bytes=0-262143" } }).then((r) => {
      if (!r.ok) throw new Error("Preview unavailable");
      return r.text();
    }).then((t) => {
      pre.textContent = t + (f.size > 262144 ? "\n…" : "");
    }).catch(() => { if (b.contains(pre)) b.innerHTML = none; });
  } else b.innerHTML = none;
  const m = b.querySelector("img,video,audio");
  if (m) m.onerror = () => { if (b.contains(m)) b.innerHTML = none; };
  const L = dvList(), at = L.indexOf(f);
  $("dvv-p").hidden = at <= 0; $("dvv-n").hidden = at < 0 || at >= L.length - 1;
  $("dvv").hidden = false;
}
function dvClose() { $("dvv").hidden = true; $("dvv-b").innerHTML = ""; dvKey = null; }
function dvStep(dx) {
  const L = dvList(), at = L.findIndex((f) => f.key === dvKey), g = L[at + dx];
  if (at >= 0 && g) dvView(drv.files.indexOf(g));
}
(function () {
  const v = document.createElement("div");
  v.className = "dvv"; v.id = "dvv"; v.hidden = true;
  v.innerHTML = `<div class="h"><span class="t" id="dvv-t" dir="auto"></span><span class="s" id="dvv-s"></span>
    <a class="b icon sm" id="dvv-dl" title="Download" aria-label="Download">${svg("download")}</a><button class="b icon sm" id="dvv-x" type="button" title="Close (Esc)" aria-label="Close preview">${DV_I.x}</button></div>
    <div class="bd" id="dvv-b"></div><button class="nav p" id="dvv-p" type="button" title="Previous" aria-label="Previous file">${DV_I.prev}</button><button class="nav n" id="dvv-n" type="button" title="Next" aria-label="Next file">${DV_I.next}</button>`;
  document.body.appendChild(v);
  $("dvv-x").onclick = dvClose;
  $("dvv-p").onclick = () => dvStep(-1);
  $("dvv-n").onclick = () => dvStep(1);
  $("dvv-b").onclick = (e) => { if (e.target === $("dvv-b")) dvClose(); };
  document.addEventListener("keydown", (e) => {
    if ($("dvv").hidden) return;
    if (e.key === "Escape") dvClose(); else if (e.key === "ArrowLeft") dvStep(-1); else if (e.key === "ArrowRight") dvStep(1);
  });
})();
/* ---------- uploads: one at a time from a queue, so several drops just line up */
let drvJobs = [], drvCur = null, drvRes = { ok: [], bad: 0 };
function drvUpload(files) {
  if (!files.length) return;
  if (!drv) return toast("Wait for Drive to load before uploading.", "err");
  /* where they're kept: the gear's choice; the phone unplugged = this PC (the drop zone never refuses) */
  const to = drvTo === "phone" && (drv.phone || {}).ok ? "phone" : "pc";
  files.forEach((file) => {
    const row = document.createElement("div"); row.className = "u";
    row.innerHTML = `<span dir="auto" title="${esc(file.name)}">${esc(file.name)}<small>${fsize(file.size)} · ${to === "phone" ? "Phone" : "This PC"}</small></span><div class="bar"><b style="width:0%"></b></div><span class="muted pc">Waiting</span><button class="x" type="button" aria-label="Cancel upload of ${esc(file.name)}" title="Cancel">${DV_I.x}</button><span class="dv-up-error" hidden></span>`;
    $("dr-upl").appendChild(row);
    const j = { file, row, to, x: null, loaded: 0, t0: 0, done: false };
    row.querySelector(".x").onclick = () => { if (j.x) j.x.abort(); else drvFinish(j, "cancel"); };
    drvJobs.push(j);
  });
  drvPump();
}
function drvPump() {
  if (drvCur) return drvSum();
  const j = drvJobs.find((x) => !x.done);
  if (!j) return drvEnd();
  if (j.file.size > drv.free) return drvFinish(j, "fail", "Not enough free space on this PC.");
  if (j.to === "phone") {
    if (!(drv.phone || {}).ok) return drvFinish(j, "fail", "Phone disconnected. Reconnect it and try again.");
    if (j.file.size > drv.phone.free) return drvFinish(j, "fail", "Not enough space on the phone.");
  }
  drvCur = j; j.t0 = Date.now();
  const x = j.x = new XMLHttpRequest();
  /* private=1: every upload is private until Get link, and Sanad Pocket sees it (one drop zone, 2026-12-07) */
  x.open("POST", "/api/admin/drive/upload?private=1&name=" + encodeURIComponent(j.file.name) + (j.to === "phone" ? "&to=phone" : ""));
  x.setRequestHeader("Content-Type", "application/octet-stream");
  x.upload.onprogress = (ev) => {
    if (!ev.lengthComputable || !ev.total) return;
    j.loaded = ev.loaded;
    const p = Math.floor(ev.loaded / ev.total * 100);
    j.row.querySelector("b").style.width = p + "%"; j.row.querySelector(".pc").textContent = p < 100 ? p + "%" : "Saving…";
    drvSum();
  };
  x.onload = () => {
    let r = {};
    try { r = JSON.parse(x.responseText) || {}; } catch (e) {}
    if (x.status === 200 && r.ok) {
      j.dup = !!r.dup;
      drvFinish(j, "ok", r.name || j.file.name);
    } else drvFinish(j, "fail", r.text || "Upload failed.");
  };
  x.onerror = () => drvFinish(j, "fail", "Network error (is the hub running?)");
  x.onabort = () => drvFinish(j, "cancel");
  j.row.querySelector(".pc").textContent = "0%";
  x.send(j.file);
  drvSum();
}
function drvFinish(j, st, info) {
  if (j.done) return;
  j.done = true; j.st = st;
  const pc = j.row.querySelector(".pc");
  j.row.querySelector(".x").remove();
  pc.textContent = st === "ok" ? j.to === "phone" ? "Sent" : "Done" : st === "cancel" ? "Cancelled" : "Failed";
  pc.style.color = st === "ok" ? "var(--ok)" : st === "cancel" ? "var(--dim)" : "var(--bad)";
  if (st === "ok") {
    j.row.querySelector("b").style.width = "100%";
    drvRes.ok.push({ from: j.file.name, name: info, dup: !!j.dup, to: j.to });
    if (j.dup) pc.textContent = "Already here";
    if (j.to === "pc") { drvNew[info] = Date.now(); drvScroll = info; }
    loadDrive(true);
  }
  if (st === "fail") {
    drvRes.bad++;
    const error = j.row.querySelector(".dv-up-error");
    error.textContent = info;
    error.hidden = false;
    toast(`${j.file.name}: ${info}`, "err");
  }
  setTimeout(() => j.row.remove(), st === "fail" ? 8000 : 2500);
  if (drvCur === j) drvCur = null;
  drvPump();
}
function drvSum() {
  const left = drvJobs.filter((j) => !j.done), el = $("dr-upsum");
  el.hidden = !left.length;
  if (!left.length) return;
  const live = drvJobs.filter((j) => !j.done || j.st === "ok");
  const total = live.reduce((a, j) => a + j.file.size, 0), sent = live.reduce((a, j) => a + (j.done ? j.file.size : j.loaded), 0);
  const c = drvCur, secs = c ? (Date.now() - c.t0) / 1000 : 0, spd = c && secs > 1 ? c.loaded / secs : 0;
  const n = drvJobs.length, i = drvJobs.indexOf(c) + 1;
  $("dr-upsum-t").textContent = (n > 1 ? `Uploading ${i || 1} of ${n} · ` : "Uploading · ") + `${fsize(sent)} of ${fsize(total)}`
    + (spd ? ` · ${fsize(spd)}/s · about ${dur((total - sent) / spd)} left` : "");
}
function drvEnd() {
  const r = drvRes;
  drvJobs = []; drvRes = { ok: [], bad: 0 }; drvSum();
  if (!r.ok.length) return;
  const phone = r.ok.filter((o) => o.to === "phone").length;
  const dups = r.ok.filter((o) => o.dup).length;
  const saved = r.ok.length - phone - dups;
  if (r.ok.length === 1 && !r.bad) {
    const item = r.ok[0];
    if (phone) return toast(`“${item.name}” is copying to the phone. It shows here when it’s there.`, "ok");
    if (dups) return toast(`Identical file already in Drive as “${item.name}”.`, "ok");
    return toast(item.name === item.from ? `Uploaded “${item.name}”.` : `Saved as “${item.name}” (name already taken).`, "ok");
  }
  const renamed = r.ok.filter((o) => o.to === "pc" && !o.dup && o.name !== o.from).length;
  toast([
    saved && `${saved} saved on this PC${renamed ? ` (${renamed} renamed)` : ""}.`,
    phone && `${phone} queued for the phone.`,
    dups && `${dups} already in Drive.`,
    r.bad && `${r.bad} failed.`,
  ].filter(Boolean).join(" "), r.bad ? "err" : "ok");
}
$("dr-cancel").onclick = () => { drvJobs.filter((j) => !j.done && j !== drvCur).forEach((j) => drvFinish(j, "cancel")); if (drvCur && drvCur.x) drvCur.x.abort(); };
window.addEventListener("beforeunload", (e) => { if (drvJobs.some((j) => !j.done)) { e.preventDefault(); e.returnValue = ""; } });
(function () {
  /* a file dropped anywhere on the Files page goes in (the drop zone lights up while dragging) */
  const z = $("tab-share"), hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].indexOf("Files") >= 0;
  const lit = (on) => { z.classList.toggle("over", on); $("sh-drop").classList.toggle("over", on); };
  let depth = 0;
  window.addEventListener("dragenter", (e) => { if (tab === "share" && hasFiles(e)) { depth++; lit(true); } });
  window.addEventListener("dragleave", () => { if (tab === "share" && --depth <= 0) { depth = 0; lit(false); } });
  window.addEventListener("dragover", (e) => { if (tab === "share") e.preventDefault(); });
  window.addEventListener("drop", (e) => {
    if (tab !== "share") return;
    e.preventDefault(); depth = 0; lit(false);
    if (!hasFiles(e)) return;
    const items = [...(e.dataTransfer.items || [])].map((it) => it.webkitGetAsEntry && it.webkitGetAsEntry());
    const files = [...e.dataTransfer.files].filter((f, i) => !(items[i] && items[i].isDirectory));
    if (items.some((x) => x && x.isDirectory))
      toast("Folders can't be dropped here. Make a shared folder and drop it on its page, or put it in the Drive folder (Settings → Open Drive folder).", "err");
    drvUpload(files);
  });
})();
/* Shared folders and Trash fold away under Files (2026-12-07); each remembers open/closed in this browser */
$$("#tab-share details.fx-fold").forEach((el) => {
  const key = "sanad-files-fold-" + el.dataset.fold;
  try { el.open = localStorage.getItem(key) === "1"; } catch (e) { /* private window: closed */ }
  el.addEventListener("toggle", () => { try { localStorage.setItem(key, el.open ? "1" : "0"); } catch (e) { /* not kept */ } });
});
