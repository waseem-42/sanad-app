"use strict";
/* ================================================================ Brain (2026-12-04)
   Everything Jarvis knows, in categories, drawn as a galaxy after the idea of Mila's brain page (github.com/Faris372/Mila;
   no Mila code copied): each entry is a star, each category a constellation around Jarvis in the middle, lines join related
   ideas (neighbours in a constellation, and an entry that names another one's title). Sanad's own colours.
   The Box (top card): paste text or drop files; Jarvis files them into categories himself (hub/brainbox.py), each
   drop shows what he did with Undo; Tidy up reorganizes the whole Brain.
   Data: GET /api/admin/memory (entries + categories), GET /api/admin/skills (Jarvis's tools, read-only stars),
   GET/POST /api/admin/brain-box…  Edit: PATCH /api/admin/memory {entry} / {forget} / {find_projects} / {category} /
   {remove_category}. The canvas only animates while the tab is open; the Box list polls only while something files. */

const BN_TINT = { me: "#ffffff", rule: "#d9e8ff", project: "#a9cdff", ability: "#8fc0ff", work: "#bcd6ff",
  skill: "#6eadff", person: "#eef1f6", preference: "#c9dbf7", note: "#b4bfd3", tool: "#4c9aff" };
const BN_OWN_TINTS = ["#9ec8ff", "#dce9ff", "#7fb6ff", "#c3d9fb", "#e6efff", "#5fa3ff"];
const BN_HINT = {
  me: ["", "e.g. My name is Sam. I live in Riyadh."],
  rule: ["", "e.g. Always answer in two sentences."],
  project: ["Project name, e.g. Safi", "What it is, what you're doing in it now"],
  ability: ["The skill, e.g. Python", "How good, how long, details, e.g. 5 years, Django and FastAPI"],
  work: ["e.g. Network engineer at STC (2019-2022)", "What you did there"],
  skill: ["Skill name, e.g. Movie night", "The steps, one per line:\n1. Dim the PC screen\n2. Open Netflix"],
  person: ["Name, e.g. Sara", "Who they are, e.g. My sister. Birthday 3 March."],
  preference: ["", "e.g. I like short answers and dark mode."],
  note: ["", "Anything else Jarvis should know"],
};
const BN_KIND_HELP = {
  me: "Who you are. Always in his mind.",
  rule: "How he must behave. Kept in every answer.",
  project: "Your projects: he knows the name and a short line, and reads the rest when it comes up.",
  ability: "What you're good at: languages, tools, software. He keeps the names in mind.",
  work: "Jobs, studies, courses, certificates: your CV.",
  skill: "Steps you teach him. Say the skill's name (“do movie night”) and he reads the steps and does them.",
  person: "People in your life.",
  preference: "What you like and how you do things.",
  note: "Anything else.",
};
const bn = { facts: [], kinds: [], tools: [], stars: [], edges: [], clusters: [], dust: [], sprites: {},
  yaw: .5, pitch: .62, zoom: 1, sel: null, hover: null, show: "", raf: 0, drag: null, editing: null,
  paused: false, last: 0, proj: [], loading: false, catEditing: null };
const bnReduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function bnRng(seed) {           /* the same id always lands in the same place */
  let h = 1779033703 ^ seed.length;
  for (let i = 0; i < seed.length; i++) { h = Math.imul(h ^ seed.charCodeAt(i), 3432918353); h = h << 13 | h >>> 19; }
  return () => { h = Math.imul(h ^ h >>> 16, 2246822507); h = Math.imul(h ^ h >>> 13, 3266489909); h ^= h >>> 16; return (h >>> 0) / 4294967296; };
}
function bnGauss(r) { return Math.sqrt(-2 * Math.log(r() + 1e-9)) * Math.cos(2 * Math.PI * r()); }
function bnCat(kind) { return bn.kinds.find((x) => x.id === kind); }
function bnLabel(kind) {
  if (kind === "tool") return "Jarvis tools";
  const k = bnCat(kind);
  return k ? k.label : kind;
}
function bnTitled(kind) { const k = bnCat(kind); return !!(k && k.titled); }
function bnTint(kind) { return BN_TINT[kind] || BN_OWN_TINTS[Math.floor(bnRng("tint:" + kind)() * BN_OWN_TINTS.length)]; }
function bnName(f) { return f.title || (f.text.length > 60 ? f.text.slice(0, 59) + "…" : f.text); }
function bnAgo(ts) {
  const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : s < 86400 ? Math.round(s / 3600) + " h ago" : new Date(ts * 1000).toLocaleDateString();
}

function bnSprite(tint) {
  if (bn.sprites[tint]) return bn.sprites[tint];
  const c = document.createElement("canvas"); c.width = c.height = 64;
  const g = c.getContext("2d"), r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  const rgb = [1, 3, 5].map((i) => parseInt(tint.slice(i, i + 2), 16)).join(",");
  r.addColorStop(0, "rgba(255,255,255,1)"); r.addColorStop(.08, "rgba(255,255,255,.95)");
  r.addColorStop(.16, `rgba(${rgb},.7)`); r.addColorStop(.34, `rgba(${rgb},.18)`); r.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = r; g.fillRect(0, 0, 64, 64);
  return (bn.sprites[tint] = c);
}

/* ---------------------------------------------------------------- layout: constellations on a ring */
function bnBuild() {
  const items = bn.facts.map((f) => ({ kind: f.kind, star: "m:" + f.id, f }))
    .concat(bn.tools.map((t) => ({ kind: "tool", star: "t:" + t.name, t })));
  const order = bn.kinds.map((k) => k.id).concat("tool").filter((k) => items.some((i) => i.kind === k));
  bn.stars = []; bn.clusters = []; bn.edges = [];
  order.forEach((kind, ci) => {
    const mine = items.filter((i) => i.kind === kind), r = bnRng("cluster:" + kind);
    const ang = 2 * Math.PI * ci / order.length + .35, R = 1.05 + (r() - .5) * .12;
    const c = { kind, x: R * Math.cos(ang), y: (r() - .5) * .14, z: R * Math.sin(ang), count: mine.length, first: bn.stars.length };
    const spread = .13 + .028 * Math.sqrt(mine.length);
    mine.forEach((it, j) => {
      const ir = bnRng(it.star);
      const p = j === 0 && mine.length > 1 ? [0, 0, 0] : [bnGauss(ir) * spread, bnGauss(ir) * spread * .45, bnGauss(ir) * spread];
      bn.stars.push(Object.assign(it, { x: c.x + p[0], y: c.y + p[1], z: c.z + p[2], ci,
        size: (kind === "tool" ? .75 : kind === "me" || kind === "rule" ? 1.35 : 1.15) * (.85 + ir() * .3),
        phase: ir() * 6.28, label: it.f ? bnName(it.f) : it.t.name.replace(/_/g, " ") }));
    });
    bn.clusters.push(c);
  });
  /* lines: two nearest neighbours in a constellation, plus "this entry names that one's title" across them */
  const seen = new Set(), add = (a, b, cross) => {
    const k = a < b ? a + ":" + b : b + ":" + a;
    if (a !== b && !seen.has(k)) { seen.add(k); bn.edges.push([a, b, cross]); }
  };
  bn.clusters.forEach((c) => {
    const idx = []; for (let i = c.first; i < c.first + c.count; i++) idx.push(i);
    idx.forEach((a) => {
      idx.filter((b) => b !== a).map((b) => [b, (bn.stars[a].x - bn.stars[b].x) ** 2 + (bn.stars[a].y - bn.stars[b].y) ** 2 + (bn.stars[a].z - bn.stars[b].z) ** 2])
        .sort((p, q) => p[1] - q[1]).slice(0, 2).forEach((p) => add(a, p[0], false));
    });
  });
  const titled = bn.stars.map((s, i) => [i, s.f && s.f.title ? s.f.title.toLowerCase() : ""]).filter((p) => p[1].length > 2);
  bn.stars.forEach((s, i) => {
    const hay = s.f ? (s.f.title + " " + s.f.text).toLowerCase() : (s.t.description || "").toLowerCase();
    titled.forEach((p) => { if (p[0] !== i && hay.includes(p[1])) add(i, p[0], true); });
  });
  bn.adj = bn.stars.map(() => new Set());
  bn.edges.forEach((e) => { bn.adj[e[0]].add(e[1]); bn.adj[e[1]].add(e[0]); });
  if (!bn.dust.length) {
    const r = bnRng("dust");
    for (let i = 0; i < 900; i++) {
      const rad = .25 + Math.abs(bnGauss(r)) * 1.1, a = r() * 6.283;
      bn.dust.push([rad * Math.cos(a), bnGauss(r) * .08, rad * Math.sin(a), .15 + r() * .6]);
    }
  }
}

/* ---------------------------------------------------------------- drawing */
function bnMatch() {
  const q = $("bn-search").value.trim().toLowerCase();
  return (s) => (!bn.show || bn.show === s.kind) && (!q || (s.label + " " + (s.f ? s.f.text : s.t.description || "")).toLowerCase().includes(q));
}
function bnDraw(now) {
  const cv = $("bn-canvas"), w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  if (cv.width !== Math.round(w * ratio) || cv.height !== Math.round(h * ratio)) { cv.width = Math.round(w * ratio); cv.height = Math.round(h * ratio); }
  const g = cv.getContext("2d"), font = getComputedStyle(document.body).fontFamily;
  g.setTransform(ratio, 0, 0, ratio, 0, 0);
  g.fillStyle = "#000"; g.fillRect(0, 0, w, h);
  const cy = Math.cos(bn.yaw), sy = Math.sin(bn.yaw), cp = Math.cos(bn.pitch), sp = Math.sin(bn.pitch);
  const f = Math.min(w, h) * .36 * bn.zoom, D = 3.4;
  const proj = (x, y, z) => {
    const x1 = x * cy - z * sy, z1 = x * sy + z * cy;
    const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp, s = D / (D - z2);
    return [w / 2 + x1 * f * s, h / 2 + y2 * f * s, s, z2];
  };
  for (const d of bn.dust) {
    const p = proj(d[0], d[1], d[2]);
    g.globalAlpha = d[3] * Math.min(1, Math.max(.2, p[2] - .35)); g.fillStyle = "#cfe0ff";
    g.fillRect(p[0], p[1], 1.2, 1.2);
  }
  /* Jarvis in the middle: a Sanad Blue core */
  const o = proj(0, 0, 0), cr = Math.max(8, 20 * o[2] * bn.zoom);
  g.globalAlpha = 1;
  let rg = g.createRadialGradient(o[0], o[1], 0, o[0], o[1], cr * 5);
  rg.addColorStop(0, "rgba(76,154,255,.55)"); rg.addColorStop(.3, "rgba(76,154,255,.16)"); rg.addColorStop(1, "rgba(76,154,255,0)");
  g.fillStyle = rg; g.beginPath(); g.arc(o[0], o[1], cr * 5, 0, 7); g.fill();
  rg = g.createRadialGradient(o[0], o[1], 0, o[0], o[1], cr);
  rg.addColorStop(0, "#ffffff"); rg.addColorStop(.35, "#a9cdff"); rg.addColorStop(1, "rgba(76,154,255,0)");
  g.fillStyle = rg; g.beginPath(); g.arc(o[0], o[1], cr, 0, 7); g.fill();
  g.font = "600 12px " + font; g.textAlign = "center";
  g.fillStyle = "rgba(255,255,255,.8)"; g.fillText("Jarvis", o[0], o[1] + cr + 16);
  if (!bn.stars.length) {
    g.fillStyle = "rgba(255,255,255,.6)"; g.font = "14px " + font;
    g.fillText(bn.loading ? "Loading…" : "The Brain is still empty. Drop something in the Box.", w / 2, h / 2 + 70);
    bn.proj = []; return;
  }
  const match = bnMatch(), filtered = !!(bn.show || $("bn-search").value.trim());
  const focus = bn.sel != null ? bn.sel : bn.hover;
  const lit = focus != null ? new Set([focus].concat(Array.from(bn.adj[focus] || []))) : null;
  bn.proj = bn.stars.map((s) => proj(s.x, s.y, s.z));
  g.lineWidth = .8;
  for (const [a, b, cross] of bn.edges) {
    const on = lit && (a === focus || b === focus);
    g.globalAlpha = on ? .75 : (cross ? .09 : .14) * (filtered || lit ? .5 : 1);
    g.strokeStyle = on ? "#6eadff" : "#cfe0ff";
    g.beginPath(); g.moveTo(bn.proj[a][0], bn.proj[a][1]); g.lineTo(bn.proj[b][0], bn.proj[b][1]); g.stroke();
  }
  const order = bn.stars.map((s, i) => i).sort((a, b) => bn.proj[a][3] - bn.proj[b][3]);
  for (const i of order) {
    const s = bn.stars[i], p = bn.proj[i], hit = match(s);
    const tw = bnReduce ? 1 : 1 + .16 * Math.sin(now / 600 + s.phase);
    let r = Math.max(6, Math.min(70, s.size * 22 * p[2] * bn.zoom * tw));
    if (i === focus) r *= 1.5;
    let a = Math.min(1, Math.max(.25, p[2] - .2));
    if ((filtered && !hit) || (lit && !lit.has(i))) a *= .22;
    g.globalAlpha = a;
    g.drawImage(bnSprite(bnTint(s.kind)), p[0] - r / 2, p[1] - r / 2, r, r);
  }
  if (bn.sel != null) {
    const p = bn.proj[bn.sel], r = 10 + 2 * Math.sin(now / 330);
    g.globalAlpha = .9; g.strokeStyle = "#4c9aff"; g.lineWidth = 1.3;
    g.beginPath(); g.arc(p[0], p[1], r, 0, 7); g.stroke();
  }
  g.textAlign = "center";
  bn.clusters.forEach((c) => {
    const p = proj(c.x, c.y - .2 - .02 * Math.sqrt(c.count), c.z);
    g.globalAlpha = Math.min(1, Math.max(.3, p[2] - .1)) * (bn.show && bn.show !== c.kind ? .35 : 1);
    g.fillStyle = "#fff"; g.font = "600 13px " + font;
    g.fillText(bnLabel(c.kind), p[0], p[1]);
    g.fillStyle = "rgba(255,255,255,.5)"; g.font = "11px " + font;
    g.fillText(c.count + (c.count === 1 ? " idea" : " ideas"), p[0], p[1] + 15);
  });
  if (bn.hover != null && bn.hover !== bn.sel) {
    const s = bn.stars[bn.hover], p = bn.proj[bn.hover];
    g.globalAlpha = 1; g.font = "600 12px " + font; g.textAlign = "left";
    const txt = s.label.length > 48 ? s.label.slice(0, 47) + "…" : s.label, tw2 = g.measureText(txt).width + 18;
    const x = p[0] + 14 + tw2 > w ? p[0] - 14 - tw2 : p[0] + 14;
    g.fillStyle = "rgba(11,11,13,.92)"; g.strokeStyle = "rgba(255,255,255,.12)";
    g.beginPath(); g.rect(x, p[1] - 13, tw2, 26); g.fill(); g.stroke();
    g.fillStyle = "#e9ebf1"; g.fillText(txt, x + 9, p[1] + 4);
  }
  g.globalAlpha = 1;
}
function bnTick(now) {
  bn.raf = 0;
  const tab = $("tab-brain");
  if (!tab || !tab.classList.contains("on") || document.hidden) return;   /* stops off the page; loadBrain restarts it */
  const dt = Math.min(.05, (now - (bn.last || now)) / 1000); bn.last = now;
  if (!bn.paused && !bnReduce && !bn.drag && bn.sel == null) bn.yaw += .05 * dt;
  bnDraw(now);
  bn.raf = requestAnimationFrame(bnTick);
}
function bnStart() { if (!bn.raf) { bn.last = 0; bn.raf = requestAnimationFrame(bnTick); } }
document.addEventListener("visibilitychange", () => { if (!document.hidden) { bnStart(); bxPoll(); } });

/* ---------------------------------------------------------------- selection, categories, list, editor */
function bnPick(x, y) {
  let best = null, dist = 14;
  const m = bnMatch();
  bn.proj.forEach((p, i) => { const d = Math.hypot(p[0] - x, p[1] - y); if (d < dist && m(bn.stars[i])) { dist = d; best = i; } });
  return best;
}
function bnSelect(i) {
  bn.sel = i;
  const box = $("bn-info");
  if (i == null) { box.hidden = true; box.replaceChildren(); return; }
  const s = bn.stars[i], f = s.f;
  const src = f && f.source ? bx.items.find((x) => x.id === f.source) : null;
  const meta = f ? [f.learned ? "learned from your talks" : "", src ? "from the Box: " + src.name : "", f.path || "",
    f.ts ? "saved " + new Date(f.ts * 1000).toLocaleDateString() : ""].filter(Boolean).join(" · ")
    : (s.t.examples || []).length ? "Say: “" + s.t.examples.slice(0, 3).join("”, “") + "”" : "";
  box.innerHTML = `<div class="bn-info-k">${esc(bnLabel(s.kind))}<button class="b sm icon" type="button" data-x aria-label="Close" title="Close"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`
    + `<b dir="auto">${esc(f ? (f.title || bnLabel(s.kind)) : s.label)}</b>`
    + `<p dir="auto">${esc(f ? f.text : s.t.description || "")}</p>`
    + (meta ? `<small dir="auto">${esc(meta)}</small>` : "")
    + `<small>${bn.adj[i].size} connection${bn.adj[i].size === 1 ? "" : "s"}</small>`
    + (f ? `<div class="row"><button class="b sm" type="button" data-e>Edit</button><button class="b sm danger" type="button" data-f>Forget</button></div>` : "");
  box.hidden = false;
  box.querySelector("[data-x]").onclick = () => bnSelect(null);
  if (f) {
    box.querySelector("[data-e]").onclick = () => bnEdit(f);
    box.querySelector("[data-f]").onclick = () => bnForget(f);
  }
}
function bnShow(kind) { bn.show = kind; bnRenderCats(); bnRenderList(); bnDraw(performance.now()); }
function bnRenderCats() {
  const counts = {};
  bn.facts.forEach((f) => { counts[f.kind] = (counts[f.kind] || 0) + 1; });
  const tile = (id, label, n, help, own) => `<div class="bn-cat${bn.show === id ? " on" : ""}${n ? "" : " bn-zero"}" style="--dot:${id ? bnTint(id) : "#4c9aff"}">`
    + `<button type="button" class="bn-cat-main" data-k="${esc(id)}" aria-pressed="${bn.show === id}"><span class="bn-cat-h"><i class="bn-dot"></i><b dir="auto">${esc(label)}</b><span class="bn-n">${n}</span></span>`
    + `<small dir="auto">${esc(help)}</small></button>`
    + (own ? `<button type="button" class="b sm icon bn-cat-edit" data-c="${esc(id)}" aria-label="Edit ${esc(label)}" title="Rename or delete"><svg class="i" viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16zM14 6l4 4"/></svg></button>` : "")
    + "</div>";
  $("bn-cats").innerHTML = tile("", "Everything", bn.facts.length, "All categories", false)
    + bn.kinds.map((k) => tile(k.id, k.label, counts[k.id] || 0, k.builtin ? (BN_KIND_HELP[k.id] || k.help) : (k.help || "Your own category"), !k.builtin)).join("");
  $$("#bn-cats .bn-cat-main").forEach((b) => b.onclick = () => bnShow(bn.show === b.dataset.k ? "" : b.dataset.k));
  $$("#bn-cats .bn-cat-edit").forEach((b) => b.onclick = () => bnCatEdit(bnCat(b.dataset.c)));
}
function bnRenderList() {
  const q = $("bn-search").value.trim().toLowerCase();
  const rows = bn.facts.filter((f) => (!bn.show || f.kind === bn.show) && (!q || (f.title + " " + f.text).toLowerCase().includes(q)));
  $("bn-list-title").textContent = bn.show ? bnLabel(bn.show) : "Everything he knows";
  $("bn-shown").textContent = rows.length === bn.facts.length ? "" : rows.length + " shown";
  $("bn-list").innerHTML = rows.length ? rows.slice().reverse().map((f) => `<div class="mem-row bn-row${f.learned ? " learned" : ""}"><span dir="auto"><small class="bn-k">${esc(bnLabel(f.kind))}</small>${f.title ? "<b>" + esc(f.title) + "</b> · " : ""}${esc(f.text.length > 220 ? f.text.slice(0, 219) + "…" : f.text)}</span>`
    + `<span class="bn-btns"><button class="b sm" type="button" data-e="${esc(f.id)}">Edit</button><button class="b sm icon" type="button" data-f="${esc(f.id)}" aria-label="Forget: ${esc(bnName(f))}" title="Forget this"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></span></div>`).join("")
    : `<div class="empty">${bn.facts.length ? "Nothing here yet." : "Nothing yet. Drop something in the Box, press Add, or say “Hey Jarvis, remember that …”."}</div>`;
  const byId = (id) => bn.facts.find((f) => f.id === id);
  $$("#bn-list [data-e]").forEach((b) => b.onclick = () => bnEdit(byId(b.dataset.e)));
  $$("#bn-list [data-f]").forEach((b) => b.onclick = () => bnForget(byId(b.dataset.f)));
}
function bnSetKind(kind) {
  $("bn-kind").value = kind;
  const cat = bnCat(kind) || {}, titled = !!cat.titled, hint = BN_HINT[kind] || (titled ? ["Name", cat.help || ""] : ["", cat.help || "What Jarvis should know"]);
  $("bn-title").hidden = !titled; $("bn-title").placeholder = hint[0];
  $("bn-text").placeholder = hint[1];
  $("bn-text").rows = titled ? 5 : 3;
  $("bn-text").maxLength = titled ? 1500 : 240;
  $("bn-path").hidden = kind !== "project";
  $("bn-kind-hint").textContent = BN_KIND_HELP[kind] || cat.help || "";
}
function bnEdit(f) {
  bn.editing = f || null;
  $("bn-kind").innerHTML = bn.kinds.map((k) => `<option value="${esc(k.id)}">${esc(k.label)}</option>`).join("");
  $("bn-kind").onchange = () => bnSetKind($("bn-kind").value);
  $("bn-edit-title").textContent = f ? "Edit" : "Add to the Brain";
  $("bn-title").value = f ? f.title : ""; $("bn-text").value = f ? f.text : ""; $("bn-path").value = f && f.path ? f.path : "";
  $("bn-forget").hidden = !f;
  bnSetKind(f ? f.kind : (bn.show || "note"));
  $("bn-edit").hidden = false;
  $("bn-edit").scrollIntoView({ block: "nearest", behavior: bnReduce ? "auto" : "smooth" });
  ($("bn-title").hidden ? $("bn-text") : $("bn-title")).focus();
}
function bnClose() { $("bn-edit").hidden = true; bn.editing = null; }
async function bnSave() {
  const kind = $("bn-kind").value, title = $("bn-title").hidden ? "" : $("bn-title").value.trim(), text = $("bn-text").value.trim();
  if (bnTitled(kind) && !title) { toast("Give it a name.", "err"); $("bn-title").focus(); return; }
  if (!text && !title) { toast("Write what Jarvis should know.", "err"); $("bn-text").focus(); return; }
  const entry = { kind, title, text, path: kind === "project" ? $("bn-path").value.trim() : "" };
  if (bn.editing) entry.id = bn.editing.id;
  $("bn-save").disabled = true;
  try {
    const r = await api("PATCH", "/api/admin/memory", { entry });
    bn.facts = r.facts || []; bnClose(); bnRebuild(); toast("Saved to the Brain.", "ok");
  } catch (e) { toast(e.message, "err"); } finally { $("bn-save").disabled = false; }
}
async function bnForget(f) {
  if (!f || !await confirmDialog(`Forget “${bnName(f)}”?`, { title: "Forget this?", ok: "Forget", danger: true })) return;
  try {
    const r = await api("PATCH", "/api/admin/memory", { forget: f.id });
    bn.facts = r.facts || []; if (bn.editing && bn.editing.id === f.id) bnClose();
    bnSelect(null); bnRebuild(); toast("Forgotten.", "ok");
  } catch (e) { toast(e.message, "err"); }
}
function bnCatEdit(cat) {
  bn.catEditing = cat || null;
  $("bn-cat-label").value = cat ? cat.label : ""; $("bn-cat-help").value = cat ? cat.help || "" : "";
  $("bn-cat-prompt").value = cat ? cat.prompt : "names";
  $("bn-cat-titled").checked = cat ? cat.titled : true; $("bn-cat-titled").disabled = !!cat;
  $("bn-cat-del").hidden = !cat;
  $("bn-catedit").hidden = false; $("bn-cat-label").focus();
}
async function bnCatSave() {
  const label = $("bn-cat-label").value.trim();
  if (!label) { toast("Give the category a name.", "err"); $("bn-cat-label").focus(); return; }
  const c = { label, help: $("bn-cat-help").value.trim(), prompt: $("bn-cat-prompt").value };
  if (bn.catEditing) c.id = bn.catEditing.id; else c.titled = $("bn-cat-titled").checked;
  try {
    const r = await api("PATCH", "/api/admin/memory", { category: c });
    bn.kinds = r.kinds || bn.kinds; bn.facts = r.facts || bn.facts;
    $("bn-catedit").hidden = true; bnRebuild(); toast((bn.catEditing ? "Saved " : "Made ") + r.category.label + ".", "ok");
  } catch (e) { toast(e.message, "err"); }
}
async function bnCatDelete() {
  const cat = bn.catEditing;
  if (!cat || !await confirmDialog(`Delete the category “${cat.label}”? What's in it moves to Notes.`, { title: "Delete category?", ok: "Delete", danger: true })) return;
  try {
    const r = await api("PATCH", "/api/admin/memory", { remove_category: cat.id });
    bn.kinds = r.kinds || bn.kinds; bn.facts = r.facts || bn.facts;
    if (bn.show === cat.id) bn.show = "";
    $("bn-catedit").hidden = true; bnRebuild(); toast(`Deleted. ${r.moved} moved to Notes.`, "ok");
  } catch (e) { toast(e.message, "err"); }
}
function bnRebuild() {
  if (bn.show && !bnCat(bn.show)) bn.show = "";
  const keep = bn.sel != null && bn.stars[bn.sel] ? bn.stars[bn.sel].star : null;
  bnBuild();
  const i = keep ? bn.stars.findIndex((s) => s.star === keep) : -1;
  bnSelect(i >= 0 ? i : null);
  bnRenderCats(); bnRenderList();
  const used = new Set(bn.facts.map((f) => f.kind)).size;
  $("bn-count").textContent = `${bn.facts.length} thing${bn.facts.length === 1 ? "" : "s"} in ${used} categor${used === 1 ? "y" : "ies"} · ${bn.tools.length} tools · ${bn.edges.length} links`;
  if (typeof memFacts !== "undefined") { memFacts = bn.facts; if (typeof renderMemory === "function") renderMemory(); }
  bnDraw(performance.now());
}
async function loadBrain() {
  bnStart();
  bxLoad();
  cnLoad();
  bkLoad();
  jrLoad();
  if (bn.loading) return;
  bn.loading = true;
  try {
    const [mem, inv] = await Promise.allSettled([api("GET", "/api/admin/memory"), skillInventory ? Promise.resolve(skillInventory) : api("GET", "/api/admin/skills")]);
    if (mem.status !== "fulfilled") throw mem.reason;
    bn.facts = mem.value.facts || []; bn.kinds = mem.value.kinds || [];
    bn.tools = inv.status === "fulfilled" ? (inv.value.tools || []) : [];
    bnRebuild();
  } catch (e) { detailMessage($("bn-count"), "Couldn’t load the Brain.", loadBrain); }
  finally { bn.loading = false; }
}

/* ---------------------------------------------------------------- the Box */
const bx = { items: [], engine: "auto", timer: 0, open: {}, sending: 0 };
const BX_STATUS = { waiting: "Waiting", working: "Filing…", done: "Filed", failed: "Couldn't file", undone: "Undone" };
function bxApply(r) {
  const was = new Set(bx.items.filter((i) => i.status === "working" || i.status === "waiting").map((i) => i.id));
  bx.items = r.items || []; bx.engine = r.engine || bx.engine;
  if (r.facts) { bn.facts = r.facts; if (r.kinds) bn.kinds = r.kinds; bnRebuild(); }
  else if (bx.items.some((i) => was.has(i.id) && i.status !== "working" && i.status !== "waiting")) loadBrainData();
  bxRender(); bxPoll();
}
async function loadBrainData() {
  try { const m = await api("GET", "/api/admin/memory"); bn.facts = m.facts || []; bn.kinds = m.kinds || bn.kinds; bnRebuild(); } catch (e) { /* the next poll tries again */ }
}
async function bxLoad() {
  try { bxApply(await api("GET", "/api/admin/brain-box")); }
  catch (e) { detailMessage($("bx-status"), "Couldn’t load the Box.", bxLoad); }
}
function bxPoll() {
  clearTimeout(bx.timer);
  const tab = $("tab-brain");
  const live = bx.items.some((i) => i.status === "working" || (i.status === "waiting" && Date.now() / 1000 - i.added < 120));
  if (live && tab && tab.classList.contains("on") && !document.hidden) bx.timer = setTimeout(bxLoad, 2000);
}
function bxCounts(c) {
  return Object.keys(c || {}).map((k) => `<span class="bx-chip">${esc(k)} <i>${c[k]}</i></span>`).join("");
}
function bxRender() {
  $$("#bx-engine button").forEach((b) => b.classList.toggle("on", b.dataset.v === bx.engine));
  const working = bx.items.filter((i) => i.status === "working").length;
  $("bx-status").textContent = working ? "Jarvis is filing…" : bx.items.length ? bx.items.length + " in the Box" : "";
  $("bx-tidy").disabled = working > 0;
  $("bx-list").innerHTML = bx.items.map((i) => {
    const res = i.result || {}, can = (res.created || []).length || (res.before || []).length || (res.categories || []).length;
    const btns = [];
    if (i.status === "done" || ((i.status === "failed") && can)) btns.push(`<button class="b sm" type="button" data-d="${i.id}" aria-expanded="${!!bx.open[i.id]}">${bx.open[i.id] ? "Hide" : "What he did"}</button>`);
    if (can && i.status !== "working") btns.push(`<button class="b sm" type="button" data-u="${i.id}">Undo</button>`);
    if ((i.status === "failed" || i.status === "undone" || (i.status === "waiting" && Date.now() / 1000 - i.added > 60)) && i.kind !== "tidy" && i.kind !== "github") btns.push(`<button class="b sm primary" type="button" data-o="${i.id}">${i.status === "undone" ? "File it again" : "Try again"}</button>`);
    if (i.status !== "working") btns.push(`<button class="b sm icon" type="button" data-r="${i.id}" aria-label="Remove ${esc(i.name)} from the Box" title="Remove from the Box (what it filed stays)"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>`);
    const icon = i.kind === "tidy" ? "M4 7h16M7 12h10M10 17h4" : i.kind === "github" ? "M9 18c-4 1.3-4-2-6-2.5M15 21v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.7 4.7 0 0 0-1.3-3.2 4.4 4.4 0 0 0-.1-3.2s-1-.3-3.4 1.3a11.6 11.6 0 0 0-6.2 0C6.6 2.8 5.6 3.1 5.6 3.1a4.4 4.4 0 0 0-.1 3.2A4.7 4.7 0 0 0 4.2 9.5c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21" : i.kind === "file" ? "M7 3h7l5 5v13H7zM14 3v5h5" : "M5 5h14v10H8l-3 3z";
    const body = i.status === "done" ? i.summary : i.note || (i.status === "working" ? "Reading it and sorting every piece into the Brain…" : i.preview);
    return `<div class="bx-item st-${i.status}"><div class="bx-top"><svg class="i bx-ic" viewBox="0 0 24 24"><path d="${icon}"/></svg><b dir="auto">${esc(i.name)}</b>`
      + `<span class="bx-st">${i.status === "working" ? '<span class="bx-spin" aria-hidden="true"></span>' : ""}${BX_STATUS[i.status] || i.status}</span>`
      + `<span class="muted bx-when">${esc(bnAgo(i.done || i.added))}${i.engine ? " · " + esc(i.engine) : ""}</span></div>`
      + (body ? `<p dir="auto">${esc(body)}</p>` : "")
      + (i.status === "done" && i.counts && Object.keys(i.counts).length ? `<div class="bx-counts">${bxCounts(i.counts)}</div>` : "")
      + `<div class="row bx-btns">${btns.join("")}</div><div class="bx-detail" id="bx-d-${i.id}"${bx.open[i.id] ? "" : " hidden"}></div></div>`;
  }).join("") || `<div class="empty bx-empty">Nothing in the Box yet.</div>`;
  $$("#bx-list [data-d]").forEach((b) => b.onclick = () => bxDetail(b.dataset.d));
  $$("#bx-list [data-u]").forEach((b) => b.onclick = () => bxCmd(b.dataset.u, "undo"));
  $$("#bx-list [data-o]").forEach((b) => b.onclick = () => bxCmd(b.dataset.o, "organize"));
  $$("#bx-list [data-r]").forEach((b) => b.onclick = () => bxCmd(b.dataset.r, "remove"));
  Object.keys(bx.open).forEach((id) => { if (bx.open[id] && $("bx-d-" + id)) bxDetail(id, true); });
}
async function bxDetail(id, refresh) {
  if (!refresh) { bx.open[id] = !bx.open[id]; bxRender(); return; }      /* bxRender loads the open ones */
  const el = $("bx-d-" + id);
  if (!el) return;
  try {
    const d = await api("GET", "/api/admin/brain-box/" + id);
    const row = (f) => `<li dir="auto"><small class="bn-k">${esc(f.category)}</small>${f.title ? "<b>" + esc(f.title) + "</b> · " : ""}${esc(f.text)}</li>`;
    el.innerHTML = (d.added.length ? `<h4>Added (${d.added.length})</h4><ul class="bx-rows">${d.added.map(row).join("")}</ul>` : "")
      + (d.changed.length ? `<h4>Changed (${d.changed.length})</h4><ul class="bx-rows">${d.changed.map((c) => c.now
        ? `<li dir="auto"><small class="bn-k">${esc(c.now.category)}</small><b>${esc(c.now.title || "")}</b> ${esc(c.now.text)}<br><span class="muted">Was: ${c.before.category !== c.now.category ? esc(c.before.category) + " · " : ""}${esc(c.before.title ? c.before.title + " · " : "")}${esc(c.before.text)}</span></li>`
        : `<li dir="auto"><span class="muted">Merged away: ${esc(c.before.title || c.before.text)}</span></li>`).join("")}</ul>` : "")
      + (!d.added.length && !d.changed.length ? `<p class="muted">Nothing new: he knew all of it already, or it was undone.</p>` : "")
      + (d.text ? `<details class="bx-src"><summary>What you gave him</summary><pre dir="auto">${esc(d.text)}</pre></details>` : "");
  } catch (e) { detailMessage(el, "Couldn’t load what he did.", () => bxDetail(id, true)); }
}
async function bxCmd(id, cmd) {
  const it = bx.items.find((i) => i.id === id);
  if (cmd === "undo" && !await confirmDialog(`Take back everything “${it ? it.name : "this"}” added or changed in the Brain?`, { title: "Undo this?", ok: "Undo" })) return;
  try {
    const r = await api("POST", `/api/admin/brain-box/${id}/${cmd}`);
    if (cmd !== "organize") delete bx.open[id];
    bxApply(r); toast(r.text, "ok");
  } catch (e) { toast(e.message, "err"); }
}
async function bxSendText() {
  const text = $("bx-text").value.trim();
  if (!text) { toast("Paste or type something first, or add files.", "err"); $("bx-text").focus(); return; }
  $("bx-go").disabled = true;
  try {
    bxApply(await api("POST", "/api/admin/brain-box", { text }));
    $("bx-text").value = ""; toast("Jarvis is filing it.", "ok");
  } catch (e) { toast(e.message, "err"); } finally { $("bx-go").disabled = false; }
}
async function bxSendFiles(files) {
  for (const f of Array.from(files || [])) {
    bx.sending++; $("bx-status").textContent = "Sending " + f.name + "…";
    try {
      const r = await fetch("/api/admin/brain-box/file?name=" + encodeURIComponent(f.name), { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.text || "Couldn't send " + f.name);
      bxApply(j); toast("Jarvis is filing " + f.name + ".", "ok");
    } catch (e) { toast(e.message === "Failed to fetch" ? HUB_DOWN : e.message, "err"); }
    finally { bx.sending--; }
  }
  $("bx-file").value = "";
  bxRender();
}

/* ---------------------------------------------------------------- Connections: GitHub + folders */
const cn = { data: null, busy: "" };
function cnApply(r) {
  if (r.connections) cn.data = r.connections; else if (r.github) cn.data = r;
  if (r.items) bxApply(r);
  cnRender();
}
async function cnLoad() {
  try { cnApply(await api("GET", "/api/admin/brain-connections")); }
  catch (e) { detailMessage($("cn-status"), "Couldn’t load the connections.", cnLoad); }
}
function cnRender() {
  const d = cn.data;
  if (!d) return;
  const g = d.github;
  $("cn-gh-go").textContent = cn.busy === "gh" ? "Reading GitHub…" : g.on ? "Sync now" : "Connect";
  $("cn-gh-go").disabled = !!cn.busy;
  $("cn-gh-off").hidden = !g.on;
  $("cn-gh-private").checked = g.private !== false;
  $("cn-gh-note").textContent = !g.gh ? "Needs the GitHub CLI (gh) on this PC, signed in once with gh auth login."
    : g.on ? `Connected as ${g.login || "…"} · ${g.last ? "synced " + bnAgo(g.last) : "not synced yet"}${g.note ? " · " + g.note : ""} · ${g.known} things from GitHub in the Brain`
    : g.note || "Your repos become Projects, the languages you use My skills.";
  $("cn-github").classList.toggle("on", !!g.on);
  $("cn-folders").innerHTML = d.folders.map((f, i) => `<div class="cn-row on"><svg class="i cn-ic" viewBox="0 0 24 24"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4.2l2 2h8.8A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/></svg>`
    + `<div class="cn-body"><b dir="ltr">${esc(f.path)}</b><span class="muted">${f.last ? "Looked " + esc(bnAgo(f.last)) : "Not read yet"} · ${f.files} file${f.files === 1 ? "" : "s"} read${f.note ? " · " + esc(f.note) : ""}</span></div>`
    + `<div class="row cn-acts"><button class="b sm" type="button" data-fs="${i}"${cn.busy ? " disabled" : ""}>Sync now</button><button class="b sm icon" type="button" data-fr="${i}" aria-label="Disconnect ${esc(f.path)}" title="Disconnect (what Jarvis filed stays)"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div></div>`).join("");
  $$("#cn-folders [data-fs]").forEach((b) => b.onclick = () => cnFolder("sync", d.folders[+b.dataset.fs].path));
  $$("#cn-folders [data-fr]").forEach((b) => b.onclick = () => cnFolder("remove", d.folders[+b.dataset.fr].path));
  const n = (g.on ? 1 : 0) + d.folders.length;
  $("cn-status").textContent = cn.busy ? "Reading…" : n ? `${n} connected` : "";
}
async function cnGithub(action) {
  if (action === "disconnect" && !await confirmDialog("Jarvis stops reading your GitHub. What he learned from it stays in the Brain (Undo on its Box items takes it back).", { title: "Disconnect GitHub?", ok: "Disconnect" })) return;
  cn.busy = "gh"; cnRender();
  try {
    const r = await api("POST", "/api/admin/brain-connections/github", { action, private: $("cn-gh-private").checked });
    cnApply(r); toast(r.text, r.ok ? "ok" : "err");
  } catch (e) { toast(e.message, "err"); } finally { cn.busy = ""; cnRender(); }
}
async function cnFolder(action, path) {
  if (action === "add" && !path) { toast("Type the folder's path first, e.g. D:\\Documents\\CV", "err"); $("cn-path").focus(); return; }
  cn.busy = "folder"; cnRender();
  try {
    const r = await api("POST", "/api/admin/brain-connections/folder", { action, path });
    cnApply(r); toast(r.text, r.ok ? "ok" : "err");
    if (action === "add") $("cn-path").value = "";
  } catch (e) { toast(e.message, "err"); } finally { cn.busy = ""; cnRender(); }
}
/* ---------------------------------------------------------------- recall test, backups, export / import (2026-12-05) */
const bk = { data: null, busy: false };
const BK_WHY = { words: "words", meaning: "meaning", both: "words + meaning" };
const BK_REASON = { daily: "Daily", manual: "By hand", "before-forget-all": "Before forget everything", "before-big-change": "Before a big change",
  "before-restore": "Before a restore", "before-import": "Before an import" };
function bkApply(r) {
  bk.data = r;
  if (r.facts) { bn.facts = r.facts; if (r.kinds) bn.kinds = r.kinds; bnRebuild(); }
  bkRender();
}
async function bkLoad() {
  try { bkApply(await api("GET", "/api/admin/brain/tools")); }
  catch (e) { detailMessage($("bk-sem"), "Couldn’t load the backups.", bkLoad); }
}
function bkSem(s) {
  if (!s) return "";
  if (!s.enabled) return "Meaning search off · words only";
  if (s.state === "on") return "Meaning search on · " + s.why.replace(/^text-embedding-/, "");
  if (s.state === "warming") return "Meaning search loading…";
  if (s.model && s.entries) return "Meaning search ready · " + s.entries + " entries";
  return "Words only · open Bionic for meaning search";
}
function bkRender() {
  const d = bk.data;
  if (!d) return;
  $("bk-sem").textContent = bkSem(d.semantic);
  if (d.semantic) $("bk-semantic").checked = d.semantic.enabled !== false;
  const rows = d.backups || [];
  $("bk-list").innerHTML = rows.length ? rows.map((b, i) => `<div class="cn-row"><div class="cn-body"><b>${esc(new Date(b.ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))}</b>`
    + `<span class="muted">${esc(BK_REASON[b.reason] || b.reason)} · ${b.entries} thing${b.entries === 1 ? "" : "s"}</span></div>`
    + `<div class="row cn-acts"><button class="b sm" type="button" data-bk="${i}"${bk.busy ? " disabled" : ""}>Restore</button></div></div>`).join("")
    : `<div class="empty">No backups yet. One is made every day and before big changes.</div>`;
  $$("#bk-list [data-bk]").forEach((b) => b.onclick = () => bkRestore(rows[+b.dataset.bk]));
}
async function bkRestore(b) {
  const when = new Date(b.ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  if (!await confirmDialog(`The Brain goes back to ${when} (${b.entries} things). What it holds now is backed up first, so you can come back.`, { title: "Restore this backup?", ok: "Restore" })) return;
  bk.busy = true; bkRender();
  try { const r = await api("POST", "/api/admin/brain/backups", { do: "restore", name: b.name }); bkApply(r); toast(r.text, r.ok ? "ok" : "err"); }
  catch (e) { toast(e.message, "err"); } finally { bk.busy = false; bkRender(); }
}
async function bkAsk() {
  const q = $("bk-q").value.trim();
  if (!q) { $("bk-rows").innerHTML = ""; return; }
  $("bk-rows").innerHTML = `<div class="empty">Looking…</div>`;
  try {
    const r = await api("GET", "/api/admin/brain/search?q=" + encodeURIComponent(q));
    bk.data = Object.assign(bk.data || {}, { semantic: r.semantic, backups: r.backups }); bkRender();
    $("bk-rows").innerHTML = (r.rows || []).length
      ? `<p class="hint bk-said">${r.hint ? "Jarvis takes the first ones along with this question." : "These match if he looks them up, but none is strong enough to go along by itself."}</p>`
        + r.rows.map((x) => `<div class="cn-row"><div class="cn-body"><b dir="auto">${esc(x.title || x.text.slice(0, 80))}</b>`
        + `<span class="muted" dir="auto">${esc(x.label)} · ${esc(BK_WHY[x.why] || x.why)}${x.meaning != null ? " · meaning " + x.meaning.toFixed(2) : ""}${x.title ? " · " + esc(x.text.slice(0, 140)) : ""}</span></div></div>`).join("")
      : `<div class="empty">Nothing in the Brain matches that.</div>`;
  } catch (e) { $("bk-rows").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
/* the diary of conversations (hub/journal.py) */
function jrRender(r) {
  $("jr-count").textContent = r.total ? r.total + " kept" : "";
  $("jr-on").checked = r.on !== false;
  $("jr-list").innerHTML = (r.rows || []).length ? r.rows.map((x) => `<div class="cn-row"><div class="cn-body"><b dir="auto">${esc(x.said)}</b>`
    + `<span class="muted" dir="auto">${esc(new Date(x.ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))} · ${esc(x.reply.length > 220 ? x.reply.slice(0, 219) + "…" : x.reply)}</span></div></div>`).join("")
    : `<div class="empty">${$("jr-q").value.trim() ? "Nothing matches that." : "No conversations kept yet."}</div>`;
}
async function jrLoad() {
  try { jrRender(await api("GET", "/api/admin/brain/journal?q=" + encodeURIComponent($("jr-q").value.trim()))); }
  catch (e) { detailMessage($("jr-count"), "Couldn’t load the diary.", jrLoad); }
}
$("jr-go").onclick = jrLoad;
$("jr-q").onkeydown = (e) => { if (e.key === "Enter") jrLoad(); };
$("jr-on").onchange = (e) => { saveSettings({ memory: { journal: e.target.checked } }, true); };
$("jr-clear").onclick = async () => {
  if (!await confirmDialog("Jarvis forgets every past conversation in his diary. Your Brain stays as it is.", { title: "Clear the diary?", ok: "Clear", danger: true })) return;
  try { const r = await api("DELETE", "/api/admin/brain/journal"); jrRender(r); toast(r.text, "ok"); } catch (e) { toast(e.message, "err"); }
};

$("bk-go").onclick = bkAsk;
$("bk-semantic").onchange = (e) => {
  saveSettings({ memory: { semantic: e.target.checked } }, true);
  setTimeout(bkLoad, 500);
};
$("bk-q").onkeydown = (e) => { if (e.key === "Enter") bkAsk(); };
$("bk-now").onclick = async () => {
  try { const r = await api("POST", "/api/admin/brain/backups", { do: "backup" }); bkApply(r); toast(r.text, "ok"); }
  catch (e) { toast(e.message, "err"); }
};
$("bk-file").onchange = async (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (!f) return;
  if (!await confirmDialog(`Add what's in ${f.name} to the Brain? Entries it shares with this Brain are updated; nothing is deleted, and a backup is made first.`, { title: "Import a Brain?", ok: "Import" })) return;
  try {
    const res = await fetch("/api/admin/brain/import", { method: "POST", headers: { "Content-Type": "application/json" }, body: await f.text() });
    const r = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(r.text || "Import failed");
    bkApply(r); toast(r.text, "ok");
  } catch (err) { toast(err.message, "err"); }
};

$("cn-gh-go").onclick = () => cnGithub(cn.data && cn.data.github.on ? "sync" : "connect");
$("cn-gh-off").onclick = () => cnGithub("disconnect");
$("cn-gh-private").onchange = () => { if (cn.data && cn.data.github.on) cnGithub("sync"); };
$("cn-add").onclick = () => cnFolder("add", $("cn-path").value.trim());
$("cn-path").onkeydown = (e) => { if (e.key === "Enter") cnFolder("add", $("cn-path").value.trim()); };

/* ---------------------------------------------------------------- input */
(function () {
  const cv = $("bn-canvas");
  if (!cv) return;
  cv.onpointerdown = (e) => { bn.drag = { x: e.clientX, y: e.clientY, moved: false }; cv.setPointerCapture(e.pointerId); };
  cv.onpointermove = (e) => {
    const b = cv.getBoundingClientRect();
    if (!bn.drag) {
      const h = bnPick(e.clientX - b.left, e.clientY - b.top);
      if (h !== bn.hover) { bn.hover = h; cv.style.cursor = h != null ? "pointer" : ""; if (!bn.raf) bnDraw(performance.now()); }
      return;
    }
    const dx = e.clientX - bn.drag.x, dy = e.clientY - bn.drag.y;
    if (!bn.drag.moved && Math.hypot(dx, dy) < 4) return;
    bn.drag = { x: e.clientX, y: e.clientY, moved: true };
    bn.yaw += dx * .006; bn.pitch = Math.max(-1.3, Math.min(1.3, bn.pitch + dy * .006));
    if (!bn.raf) bnDraw(performance.now());
  };
  cv.onpointercancel = () => { bn.drag = null; };
  cv.onpointerup = (e) => {
    if (bn.drag && !bn.drag.moved) {
      const b = cv.getBoundingClientRect();
      bnSelect(bnPick(e.clientX - b.left, e.clientY - b.top));
    }
    bn.drag = null;
    if (!bn.raf) bnDraw(performance.now());
  };
  cv.onpointerleave = () => { bn.hover = null; };
  cv.addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault(); bn.zoom = Math.max(.5, Math.min(5, bn.zoom * Math.exp(-e.deltaY * .002)));
    if (!bn.raf) bnDraw(performance.now());
  }, { passive: false });
  new ResizeObserver(() => bnDraw(performance.now())).observe(cv);
  $("bn-search").oninput = () => { bnRenderList(); bnDraw(performance.now()); };
  $("bn-search").onkeydown = (e) => {     /* Enter: jump to the next match */
    if (e.key !== "Enter") return;
    const m = bnMatch(), hits = bn.stars.map((s, i) => i).filter((i) => m(bn.stars[i]));
    const cur = bn.sel == null ? -1 : bn.sel, next = hits.find((i) => i > cur);
    if (hits.length) bnSelect(next != null ? next : hits[0]);
  };
  $("bn-add").onclick = () => bnEdit(null);
  $("bn-cancel").onclick = bnClose;
  $("bn-save").onclick = bnSave;
  $("bn-forget").onclick = () => bnForget(bn.editing);
  $("bn-home").onclick = () => { bn.yaw = .5; bn.pitch = .62; bn.zoom = 1; bnSelect(null); bnDraw(performance.now()); };
  $("bn-pause").onclick = () => {
    bn.paused = !bn.paused;
    $("bn-pause").textContent = bn.paused ? "Spin" : "Pause"; $("bn-pause").setAttribute("aria-pressed", bn.paused);
  };
  $("bn-projects").onclick = async () => {
    $("bn-projects").disabled = true;
    try {
      const r = await api("PATCH", "/api/admin/memory", { find_projects: true });
      bn.facts = r.facts || []; bn.show = "project"; bnRebuild();
      toast(r.added && r.added.length ? "Added: " + r.added.join(", ") : "No new project folders.", "ok");
    } catch (e) { toast(e.message, "err"); } finally { $("bn-projects").disabled = false; }
  };
  $("bn-text").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) bnSave(); };
  $("bn-newcat").onclick = () => bnCatEdit(null);
  $("bn-cat-save").onclick = bnCatSave;
  $("bn-cat-cancel").onclick = () => { $("bn-catedit").hidden = true; };
  $("bn-cat-del").onclick = bnCatDelete;
  $("bn-cat-label").onkeydown = (e) => { if (e.key === "Enter") bnCatSave(); };
  /* the Box */
  $("bx-go").onclick = bxSendText;
  $("bx-text").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) bxSendText(); };
  $("bx-file").onchange = () => bxSendFiles($("bx-file").files);
  $("bx-tidy").onclick = async () => {
    if (!await confirmDialog("Jarvis will move misfiled things, merge duplicates and fix names. You can undo it in the Box.", { title: "Tidy up the Brain?", ok: "Tidy up" })) return;
    try { bxApply(await api("POST", "/api/admin/brain-box/tidy")); toast("Jarvis is tidying up the Brain.", "ok"); }
    catch (e) { toast(e.message, "err"); }
  };
  $$("#bx-engine button").forEach((b) => b.onclick = () => { bx.engine = b.dataset.v; bxRender(); saveSettings({ memory: { organizer: b.dataset.v } }, true); });
  const card = $("bx-card");
  let depth = 0;
  card.addEventListener("dragenter", (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) { e.preventDefault(); depth++; card.classList.add("drag"); } });
  card.addEventListener("dragover", (e) => { if (card.classList.contains("drag")) e.preventDefault(); });
  card.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; card.classList.remove("drag"); } });
  card.addEventListener("drop", (e) => {
    if (!card.classList.contains("drag")) return;
    e.preventDefault(); depth = 0; card.classList.remove("drag");
    bxSendFiles(e.dataTransfer.files);
  });
})();
