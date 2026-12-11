"use strict";
/* ================================================================ Brain (2026-12-08 rebuild)
   The user as a galaxy, after Mila's brain page (github.com/Faris372/Mila, mila_ui/pages/brain.py, CC BY-NC 4.0,
   FatihMakes; the design and behaviour were followed, no code copied: Mila is PyQt, this is a 2D canvas).
   Each idea is a star; stars of one kind gather into a named constellation around a black hole in the middle; lines
   join related ideas (neighbours in a group, and cross links: a project and its AI skills, a talk that names a
   project). Constellations: Me (hub/jarvis/me.py's Folder structure.md), Projects, AI skills, Conversations, Plans
   (reminders, tasks).
   Mouse: drag turns, right-drag (or Shift+drag) moves, wheel zooms toward the cursor, click a star to focus it,
   double-click empty space or "Home" to go back. Touch: one finger turns, two fingers zoom. Keys on the canvas:
   + - Home Space arrows Esc. The canvas only animates while this page is open and the window is visible.
   Data: GET /api/admin/me. Edits: POST /api/admin/me/entry, DELETE /api/admin/me/entry/<id>, /me/scan, /me/restore,
   /me/file, /me/open. Colours: Sanad's own (Sanad Blue); Mila's gold black hole is blue-white here. */

const MB_CL = [   /* key, title, colour (a theme token, else the fallback), base star size */
  ["me", "Me", "--sanad-white", "#ffffff", 1.7], ["projects", "Projects", "--sanad-sky", "#a9cdff", 1.9],
  ["skills", "AI skills", "--s-accent-hi", "#6eadff", 1.25], ["chats", "Conversations", "", "#dce9ff", 1.0],
  ["plans", "Plans", "", "#8fc0ff", 1.6]];
const MB_D = 2200;                      /* camera distance */
const MB_OPEN = { projects: "Open folder", skills: "Open folder" };
const mb = {
  data: null, all: [], g: null, off: new Set(), yaw: 0.4, pitch: 1.0, zoom: 1, target: [0, 0, 0], goal: null,
  vyaw: 0, vpitch: 0, paused: false, hover: -1, sel: -1, matches: new Set(), drag: null, ptrs: new Map(), pinch: 0,
  proj: null, sky: null, skyKey: "", sprites: {}, meteors: [], nextMeteor: 0, raf: 0, last: 0, t0: performance.now(),
  homeRect: null, learnMode: "ask", targets: null, busy: false, W: 0, H: 0, fs: 1, fitAt: 0,
  still: window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
};
/* a canvas font that follows the page's A- / A+ text size (mb.fs = root font size / 16) */
const mbFont = (weight, px) => `${weight} ${(px * mb.fs).toFixed(1)}px 'Reddit Sans', sans-serif`;
/* the sky fills the window below the page title. The title's height changes with A- / A+ and the window width, so a
   fixed "100vh - 9rem" left the control bar under the window's edge (2026-12-09). brain.css reads --mb-top. */
function mbFit() {
  const sky = $("mb-sky"), top = Math.max(0, Math.round(sky.getBoundingClientRect().top + window.scrollY)) + "px";
  if (!document.fullscreenElement && sky.style.getPropertyValue("--mb-top") !== top) sky.style.setProperty("--mb-top", top);
  mb.fs = (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16) / 16;
}
window.addEventListener("resize", () => { if (tab === "brain") mbFit(); });
let learnedItems = [];                   /* facts Jarvis learned by himself, waiting for Keep / Skip (hub learn.py) */

function mbCss(name, fallback) {
  const v = name ? getComputedStyle(document.documentElement).getPropertyValue(name).trim() : "";
  return v || fallback;
}
function mbRgb(hex) {
  const h = String(hex).replace("#", ""), x = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
  return [parseInt(x.slice(0, 2), 16) || 0, parseInt(x.slice(2, 4), 16) || 0, parseInt(x.slice(4, 6), 16) || 0];
}
const mbA = (rgb, a) => `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${a})`;
function mbTint(key) { const c = MB_CL.find((x) => x[0] === key) || MB_CL[0]; return mbCss(c[2], c[3]); }

/* a seeded random from text, so the galaxy is the same every time (FNV-1a + mulberry32) */
function mbRng() {
  const s = Array.prototype.join.call(arguments, "|");
  let h = 2166136261 >>> 0;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
  let a = h || 1;
  const next = () => {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  return { u: (lo, hi) => lo + (hi - lo) * next(),
    g: () => { let u = 0; while (!u) u = next(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * next()); } };
}
const mbD2 = (a, b) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2;

/* ---------------------------------------------------------------- the world: positions, links, dust */
function mbBuild() {
  const live = MB_CL.filter((c) => !mb.off.has(c[0]) && mb.all.some((s) => s.c === c[0]));
  const items = [], pos = [], size = [], cl = [], clusters = [], n = Math.max(1, live.length);
  live.forEach((c, ci) => {
    const key = c[0], rows = mb.all.filter((s) => s.c === key), r = mbRng("cluster", key);
    const ang = 2 * Math.PI * ci / n + 0.35, R = 560 + r.u(-60, 60);
    const centre = [R * Math.cos(ang), r.u(-70, 70), R * Math.sin(ang)];
    const spread = 70 + 9 * Math.sqrt(rows.length), groups = new Map();
    rows.forEach((s) => { if (!groups.has(s.g)) groups.set(s.g, []); groups.get(s.g).push(items.length); items.push(s); cl.push(ci); });
    groups.forEach((idxs, gname) => {
      const gr = mbRng("group", key, gname), k = spread * 0.75;
      const gc = [centre[0] + gr.g() * k, centre[1] + gr.g() * 0.45 * k, centre[2] + gr.g() * k];
      const gs = spread * (0.18 + 0.05 * Math.sqrt(idxs.length));
      idxs.forEach((i, j) => {
        const ir = mbRng("item", items[i].id);
        pos[i] = j === 0 ? gc.slice() : [gc[0] + ir.g() * gs, gc[1] + ir.g() * 0.5 * gs, gc[2] + ir.g() * gs];
        size[i] = c[4] * (j === 0 && idxs.length > 1 ? 1.9 : 1) * ir.u(0.8, 1.2);
      });
    });
    clusters.push({ key, title: c[1], tint: mbTint(key), centre, count: rows.length, groups });
  });
  const keys = new Set(), cross = new Set(), adj = items.map(() => new Set());
  const link = (a, b, isCross) => {
    if (a === b || a < 0 || b < 0) return;
    const k = a < b ? a + "," + b : b + "," + a;
    keys.add(k); if (isCross) cross.add(k);
    adj[a].add(b); adj[b].add(a);
  };
  clusters.forEach((c) => {
    const hubs = [];
    c.groups.forEach((idxs) => {
      hubs.push(idxs[0]);
      if (idxs.length < 2) return;
      const k = Math.min(2, idxs.length - 1);
      idxs.forEach((a) => idxs.filter((b) => b !== a).map((b) => [mbD2(pos[a], pos[b]), b])
        .sort((x, y) => x[0] - y[0]).slice(0, k).forEach((x) => link(a, x[1])));
    });
    hubs.forEach((a) => {           /* each group's hub joins the nearest other hub */
      let best = -1, bd = Infinity;
      hubs.forEach((b) => { if (b !== a) { const d = mbD2(pos[a], pos[b]); if (d < bd) { bd = d; best = b; } } });
      link(a, best);
    });
  });
  const byKey = new Map();          /* cross links: ideas that share a key (a project, a skill) */
  items.forEach((s, i) => (s.keys || []).forEach((k) => { if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(i); }));
  byKey.forEach((idxs) => {
    if (idxs.length > 40) return;
    for (let x = 0; x < idxs.length; x++) for (let y = x + 1; y < idxs.length; y++)
      if (cl[idxs[x]] !== cl[idxs[y]]) link(idxs[x], idxs[y], true);
  });
  const E = [], X = [];
  keys.forEach((k) => { const p = k.split(","); E.push(+p[0], +p[1]); X.push(cross.has(k)); });
  /* dust: tiny stars that are only scenery; a swirl around the black hole */
  const r = mbRng("dust"), dust = [];
  clusters.forEach((c) => {
    const s = (90 + 12 * Math.sqrt(c.count)) * 1.6;
    for (let i = 0; i < 220 + 1.2 * c.count; i++) dust.push(c.centre[0] + r.g() * s, c.centre[1] + r.g() * 0.4 * s, c.centre[2] + r.g() * s);
  });
  for (let i = 0; i < 1500; i++) {
    const rad = 140 + Math.abs(r.g()) * 650, a = r.u(0, 6.283);
    dust.push(rad * Math.cos(a), r.g() * 50, rad * Math.sin(a));
  }
  for (let i = 0; i < 500; i++) {
    const v = [r.g(), r.g(), r.g()], l = Math.hypot(v[0], v[1], v[2]) || 1, d = r.u(700, 1300);
    dust.push(v[0] / l * d, v[1] / l * d, v[2] / l * d);
  }
  const nd = dust.length / 3, dustB = new Float32Array(nd);
  for (let i = 0; i < nd; i++) dustB[i] = r.u(0.15, 0.75);
  const swR = new Float32Array(420), swA = new Float32Array(420), swY = new Float32Array(420);
  for (let i = 0; i < 420; i++) { swR[i] = 60 + Math.abs(r.g()) * 110; swA[i] = r.u(0, 6.283); swY[i] = r.g() * 6; }
  const flat = new Float32Array(items.length * 3);
  pos.forEach((p, i) => { flat[i * 3] = p[0]; flat[i * 3 + 1] = p[1]; flat[i * 3 + 2] = p[2]; });
  mb.g = { items, pos: flat, size, cl, clusters, edges: Int32Array.from(E), cross: X, adj,
    phase: items.map((s) => mbRng("tw", s.id).u(0, 6.28)), dust: Float32Array.from(dust), dustB, swR, swA, swY,
    tints: items.map((s) => mbTint(s.c)) };
  mb.hover = -1;
  mbSprites();
}

/* a glowing star (white core, its constellation's tint around it), drawn once per colour */
function mbSprites() {
  MB_CL.forEach((c) => {
    const t = mbTint(c[0]);
    if (mb.sprites[t]) return;
    const cv = document.createElement("canvas"), px = 64;
    cv.width = cv.height = px;
    const q = cv.getContext("2d"), rgb = mbRgb(t), g = q.createRadialGradient(px / 2, px / 2, 0, px / 2, px / 2, px / 2);
    /* a bigger white core than the dust, so an idea reads as a star at the first look (the core was 1 px) */
    g.addColorStop(0, "rgba(255,255,255,1)"); g.addColorStop(0.1, "rgba(255,255,255,0.98)");
    g.addColorStop(0.18, mbA(rgb, 0.75)); g.addColorStop(0.34, mbA(rgb, 0.22));
    g.addColorStop(0.6, mbA(rgb, 0.05)); g.addColorStop(1, mbA(rgb, 0));
    q.fillStyle = g; q.fillRect(0, 0, px, px);
    mb.sprites[t] = cv;
  });
}

/* black sky with faint smoke and far-away stars (made once per size) */
function mbSky(w, h) {
  const cv = document.createElement("canvas");
  cv.width = w; cv.height = h;
  const q = cv.getContext("2d"), r = mbRng("sky");
  q.fillStyle = "#000"; q.fillRect(0, 0, w, h);
  for (let i = 0; i < 26; i++) {
    const cx = r.u(0, w), cy = r.u(0, h), rad = r.u(0.15, 0.45) * Math.max(w, h), v = Math.round(r.u(40, 70));
    const g = q.createRadialGradient(cx, cy, 0, cx, cy, rad);
    g.addColorStop(0, `rgba(${v},${v},${v + 6},${r.u(0.025, 0.055)})`); g.addColorStop(1, `rgba(${v},${v},${v},0)`);
    q.fillStyle = g; q.fillRect(0, 0, w, h);
  }
  const sizes = [0.6, 0.8, 0.8, 1.1, 1.4];
  for (let i = 0; i < w * h / 2600; i++) {
    q.fillStyle = `rgba(255,255,255,${r.u(0.08, 0.5)})`;
    q.beginPath(); q.arc(r.u(0, w), r.u(0, h), sizes[Math.floor(r.u(0, 5))], 0, 6.283); q.fill();
  }
  return cv;
}

/* ---------------------------------------------------------------- the camera */
const mbBaseF = () => Math.min(mb.W, mb.H) * 0.43 * MB_D / 640;
function mbRot() {
  const cy = Math.cos(mb.yaw), sy = Math.sin(mb.yaw), cp = Math.cos(mb.pitch), sp = Math.sin(mb.pitch);
  return [cy, 0, -sy, -sp * sy, cp, -sp * cy, cp * sy, sp, cp * cy];
}
/* world points (flat x,y,z) -> screen x, y, scale, depth */
function mbProject(pts, n, R) {
  const sx = new Float32Array(n), sy = new Float32Array(n), s = new Float32Array(n), dep = new Float32Array(n);
  const f = mbBaseF() * mb.zoom, t = mb.target, cx = mb.W / 2, cy = mb.H / 2;
  for (let i = 0; i < n; i++) {
    const dx = pts[i * 3] - t[0], dy = pts[i * 3 + 1] - t[1], dz = pts[i * 3 + 2] - t[2];
    const vx = R[0] * dx + R[1] * dy + R[2] * dz, vy = R[3] * dx + R[4] * dy + R[5] * dz, vz = R[6] * dx + R[7] * dy + R[8] * dz;
    const d = MB_D + vz, k = f / Math.max(d, 1);
    sx[i] = cx + vx * k; sy[i] = cy + vy * k; s[i] = k; dep[i] = d;
  }
  return { sx, sy, s, dep };
}
function mbFly(target, zoom, yaw, pitch, ms) {
  mb.goal = { t0: performance.now(), ms: ms || 900, from: [mb.target.slice(), mb.zoom, mb.yaw, mb.pitch],
    to: [target ? target.slice() : [0, 0, 0], zoom == null ? mb.zoom : zoom, yaw == null ? mb.yaw : yaw, pitch == null ? mb.pitch : pitch] };
}
function mbHome() {
  mb.yaw = mb.yaw % (2 * Math.PI);
  mbSelect(-1);
  mbFly([0, 0, 0], 1, mb.yaw, 1.0);
}
function mbFocus(i) {
  if (!mb.g || i < 0) return;
  const p = mb.g.pos;
  mbSelect(i);
  mbFly([p[i * 3], p[i * 3 + 1], p[i * 3 + 2]], Math.max(mb.zoom, 2.2));
}
function mbZoomBy(k) {
  const z = Math.max(0.35, Math.min(8, (mb.goal ? mb.goal.to[1] : mb.zoom) * k));
  mbFly(mb.goal ? mb.goal.to[0] : mb.target, z, null, null, 280);
}
function mbPan(dx, dy) {
  const R = mbRot(), s = mbBaseF() * mb.zoom / MB_D, a = -dx / s, b = -dy / s;
  mb.target = [mb.target[0] + R[0] * a + R[3] * b, mb.target[1] + R[1] * a + R[4] * b, mb.target[2] + R[2] * a + R[5] * b];
}

/* ---------------------------------------------------------------- animation */
function mbStart() {
  if (mb.raf || tab !== "brain" || document.hidden) return;
  mb.last = performance.now();
  mb.raf = requestAnimationFrame(mbFrame);
}
function mbFrame(now) {
  mb.raf = 0;
  if (tab !== "brain" || document.hidden) return;     /* stops by itself when the page is left */
  if (now - mb.fitAt > 500) { mb.fitAt = now; mbFit(); }
  mbStep(now);
  mbDraw(now);
  mb.raf = requestAnimationFrame(mbFrame);
}
document.addEventListener("visibilitychange", mbStart);
function mbStep(now) {
  const dt = Math.min(0.05, (now - mb.last) / 1000);
  mb.last = now;
  if (mb.goal) {
    const g = mb.goal, t = Math.min(1, (now - g.t0) / g.ms), e = 1 - (1 - t) ** 3;
    const f = g.from, to = g.to;
    mb.target = [0, 1, 2].map((k) => f[0][k] + (to[0][k] - f[0][k]) * e);
    mb.zoom = f[1] * (to[1] / f[1]) ** e;
    mb.yaw = f[2] + (to[2] - f[2]) * e;
    mb.pitch = f[3] + (to[3] - f[3]) * e;
    if (t >= 1) mb.goal = null;
  }
  if (!mb.drag) {
    mb.yaw += mb.vyaw;
    mb.pitch = Math.max(-1.45, Math.min(1.45, mb.pitch + mb.vpitch));
    mb.vyaw *= 0.93; mb.vpitch *= 0.93;
    if (!mb.paused && !mb.goal && !mb.still) mb.yaw += 0.045 * dt;
  }
  if (mb.g) for (let i = 0; i < 420; i++) mb.g.swA[i] += dt * (38 / mb.g.swR[i]);
}

function mbDraw(now) {
  const c = $("mb-canvas"), dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
  if (!W || !H) return;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  mb.W = W; mb.H = H;
  const p = c.getContext("2d"), t = (now - mb.t0) / 1000, accent = mbRgb(mbCss("--sanad-blue", "#4c9aff"));
  const sky = mbRgb(mbCss("--sanad-sky", "#a9cdff"));
  p.setTransform(dpr, 0, 0, dpr, 0, 0);
  const key = (W + 120) + "x" + (H + 120);
  if (mb.skyKey !== key) { mb.sky = mbSky(W + 120, H + 120); mb.skyKey = key; }
  p.globalAlpha = 1;
  p.drawImage(mb.sky, -60 + Math.sin(mb.yaw) * 30, -60 + Math.sin(mb.pitch) * 20);
  if (!mb.still) mbMeteors(p, t, W, H);
  const g = mb.g, R = mbRot();
  if (!g || !g.items.length) {
    mbHole(p, W / 2, H / 2, Math.min(W, H) * 0.05, t, accent);
    p.fillStyle = "rgba(255,255,255,0.55)"; p.font = mbFont(400, 14); p.textAlign = "center";
    p.fillText(mb.data ? "Your Brain is still empty. Talk to Jarvis, or press Scan again below." : "Loading…", W / 2, H / 2 + Math.min(W, H) * 0.05 * 3 + 24);
    mb.proj = null;
    return;
  }
  /* dust */
  const nd = g.dustB.length, d = mbProject(g.dust, nd, R);
  for (const [lo, hi, a] of [[0, 0.25, 0.2], [0.25, 0.5, 0.38], [0.5, 2, 0.62]]) {   /* dimmer than the stars */
    p.fillStyle = `rgba(255,255,255,${a})`;
    const sz = 1 + 0.6 * a;
    for (let i = 0; i < nd; i++) {
      if (d.dep[i] <= 60) continue;
      const x = d.sx[i], y = d.sy[i];
      if (x < -20 || x > W + 20 || y < -20 || y > H + 20) continue;
      const b = g.dustB[i] * Math.max(0.15, Math.min(1, 1.25 - d.dep[i] / (MB_D * 1.6)));
      if (b >= lo && b < hi) p.fillRect(x - sz / 2, y - sz / 2, sz, sz);
    }
  }
  /* the black hole and its swirl */
  const o = mbProject(new Float32Array([0, 0, 0]), 1, R), sw = new Float32Array(420 * 3);
  for (let i = 0; i < 420; i++) { sw[i * 3] = g.swR[i] * Math.cos(g.swA[i]); sw[i * 3 + 1] = g.swY[i]; sw[i * 3 + 2] = g.swR[i] * Math.sin(g.swA[i]); }
  const w = mbProject(sw, 420, R);
  for (const [lo, hi, a] of [[0, 110, 0.6], [110, 170, 0.35], [170, 9999, 0.15]]) {
    p.fillStyle = mbA(sky, a);
    for (let i = 0; i < 420; i++) if (g.swR[i] >= lo && g.swR[i] < hi && w.dep[i] > 60) p.fillRect(w.sx[i] - 0.7, w.sy[i] - 0.7, 1.4, 1.4);
  }
  const bhR = Math.max(10, 34 * o.s[0] * MB_D / mbBaseF() * Math.min(W, H) / 900);
  if (o.dep[0] > 60) mbHole(p, o.sx[0], o.sy[0], bhR, t, accent);
  /* stars */
  const n = g.items.length, s = mbProject(g.pos, n, R), vis = new Uint8Array(n), fade = new Float32Array(n), rad = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    vis[i] = s.dep[i] > 60 && s.sx[i] > -60 && s.sx[i] < W + 60 && s.sy[i] > -60 && s.sy[i] < H + 60 ? 1 : 0;
    fade[i] = Math.max(0.2, Math.min(1, 1.35 - s.dep[i] / (MB_D * 1.4)));
    rad[i] = Math.max(9, Math.min(90, g.size[i] * s.s[i] * 24 * (1 + 0.18 * Math.sin(t * 1.7 + g.phase[i]))));
  }
  mb.proj = { sx: s.sx, sy: s.sy, rad, vis };
  const focus = mb.sel >= 0 ? mb.sel : mb.hover, lit = new Set(focus >= 0 ? [focus].concat(Array.from(g.adj[focus])) : []);
  const dim = mb.matches.size > 0 || mb.sel >= 0;
  /* links */
  const E = g.edges;
  p.lineWidth = 0.7;
  for (const [lo, hi, alpha, isCross] of [[0, 0.5, 0.07, false], [0.5, 0.8, 0.12, false], [0.8, 2, 0.2, false], [0, 2, 0.06, true]]) {
    p.strokeStyle = `rgba(255,255,255,${alpha * (dim ? 0.45 : 1)})`;
    p.beginPath();
    for (let k = 0; k < E.length; k += 2) {
      const a = E[k], b = E[k + 1];
      if (g.cross[k / 2] !== isCross || !(vis[a] || vis[b])) continue;
      const ea = (fade[a] + fade[b]) / 2;
      if (ea < lo || ea >= hi) continue;
      p.moveTo(s.sx[a], s.sy[a]); p.lineTo(s.sx[b], s.sy[b]);
    }
    p.stroke();
  }
  if (focus >= 0) {
    p.strokeStyle = mbA(mbRgb(g.tints[focus]), 0.85); p.lineWidth = 1.3; p.beginPath();
    g.adj[focus].forEach((j) => { p.moveTo(s.sx[focus], s.sy[focus]); p.lineTo(s.sx[j], s.sy[j]); });
    p.stroke();
  }
  const order = Array.from({ length: n }, (_, i) => i).sort((a, b) => s.dep[b] - s.dep[a]);
  for (const i of order) {
    if (!vis[i]) continue;
    let a = fade[i], r = rad[i];
    if (dim && !lit.has(i) && !mb.matches.has(i)) a *= 0.28;
    if (lit.has(i) || mb.matches.has(i)) a = 1;
    if (i === focus || mb.matches.has(i)) r *= 1.6;
    p.globalAlpha = a;
    p.drawImage(mb.sprites[g.tints[i]], s.sx[i] - r / 2, s.sy[i] - r / 2, r, r);
  }
  p.globalAlpha = 1;
  if (mb.sel >= 0 && vis[mb.sel]) {
    const i = mb.sel;
    p.strokeStyle = mbA(mbRgb(g.tints[i]), 0.8); p.lineWidth = 1.2;
    p.beginPath(); p.arc(s.sx[i], s.sy[i], rad[i] * 0.55 + 6 + 2 * Math.sin(t * 3), 0, 6.283); p.stroke();
  }
  /* constellation names */
  const cc = new Float32Array(g.clusters.length * 3);
  g.clusters.forEach((c, k) => { cc[k * 3] = c.centre[0]; cc[k * 3 + 1] = c.centre[1]; cc[k * 3 + 2] = c.centre[2]; });
  const cp = mbProject(cc, g.clusters.length, R);
  p.textAlign = "center";
  g.clusters.forEach((c, k) => {
    if (cp.dep[k] < 60) return;
    p.globalAlpha = Math.max(0.25, Math.min(1, 1.4 - cp.dep[k] / (MB_D * 1.3)));
    p.font = mbFont(600, 13.5); p.fillStyle = "rgba(255,255,255,0.92)";
    p.fillText(c.title, cp.sx[k], cp.sy[k] - 24 * mb.fs);
    p.font = mbFont(400, 11.5); p.fillStyle = "rgba(255,255,255,0.45)";
    p.fillText(c.count + (c.count === 1 ? " idea" : " ideas"), cp.sx[k], cp.sy[k] - 8 * mb.fs);
  });
  p.globalAlpha = 1;
  /* "Home" under the black hole */
  mb.homeRect = null;
  if (o.dep[0] > 60) {
    p.font = mbFont(500, 12);
    const ph = 26 * mb.fs, bw = p.measureText("Home").width + 28 * mb.fs, x = o.sx[0] - bw / 2, y = o.sy[0] + bhR * 1.9 + 1;
    mbRound(p, x, y, bw, ph, ph / 2); p.fillStyle = "rgba(26,26,29,0.85)"; p.fill();
    p.strokeStyle = "rgba(255,255,255,0.16)"; p.lineWidth = 1; p.stroke();
    p.fillStyle = "rgba(255,255,255,0.86)"; p.fillText("Home", o.sx[0], y + ph * 0.65);
    mb.homeRect = [x, y, bw, ph];
  }
  if (mb.hover >= 0 && mb.hover !== mb.sel && vis[mb.hover]) mbTooltip(p, mb.hover, s.sx[mb.hover], s.sy[mb.hover]);
}
function mbRound(p, x, y, w, h, r) {
  p.beginPath(); p.moveTo(x + r, y); p.arcTo(x + w, y, x + w, y + h, r); p.arcTo(x + w, y + h, x, y + h, r);
  p.arcTo(x, y + h, x, y, r); p.arcTo(x, y, x + w, y, r); p.closePath();
}
/* the black hole: a soft glow, the far side of the disk, light bent around it, the hole, its photon ring, the near
   side of the disk crossing in front, and a breathing flare. Mila's is gold; Sanad's is blue-white. */
function mbHole(p, x, y, r, t, rgb) {
  p.save();
  let g = p.createRadialGradient(x, y, 0, x, y, r * 6);
  g.addColorStop(0, mbA(rgb, 0.3)); g.addColorStop(0.35, mbA(rgb, 0.09)); g.addColorStop(1, mbA(rgb, 0));
  p.fillStyle = g; p.beginPath(); p.arc(x, y, r * 6, 0, 6.283); p.fill();
  mbDisk(p, x, y, r * 5.2, r * 0.34, 0.55, rgb);
  for (const [rr, wd, a] of [[1.6, 0.6, 0.12], [1.3, 0.2, 0.45], [1.1, 0.07, 0.9]]) {
    const out = r * (rr + wd), ring = p.createRadialGradient(x, y - r * 0.05, 0, x, y - r * 0.05, out);
    ring.addColorStop(Math.max(0, (rr - wd) / (rr + wd)), mbA(rgb, 0));
    ring.addColorStop(rr / (rr + wd), `rgba(225,238,255,${a})`);
    ring.addColorStop(1, mbA(rgb, 0));
    p.fillStyle = ring; p.beginPath(); p.arc(x, y - r * 0.05, out, 0, 6.283); p.fill();
  }
  p.fillStyle = "#000"; p.beginPath(); p.arc(x, y, r, 0, 6.283); p.fill();
  p.strokeStyle = "rgba(235,244,255,0.82)"; p.lineWidth = Math.max(1, r * 0.045);
  p.beginPath(); p.arc(x, y, r * 1.02, 0, 6.283); p.stroke();
  mbDisk(p, x, y + r * 0.04, r * 3.6, r * 0.13, 1, rgb);
  const k = 0.85 + 0.15 * Math.sin(t * 1.3);
  g = p.createRadialGradient(x - r * 0.55, y, 0, x - r * 0.55, y, r * 0.9);
  g.addColorStop(0, `rgba(245,250,255,${0.78 * k})`); g.addColorStop(1, mbA(rgb, 0));
  p.fillStyle = g; p.beginPath(); p.ellipse(x - r * 0.55, y, r * 0.9, r * 0.32, 0, 0, 6.283); p.fill();
  p.restore();
}
function mbDisk(p, x, y, rx, ry, a, rgb) {
  const lg = p.createLinearGradient(x - rx, y, x + rx, y);
  lg.addColorStop(0, mbA(rgb, 0)); lg.addColorStop(0.22, mbA(rgb, 0.35 * a));
  lg.addColorStop(0.42, `rgba(210,230,255,${0.92 * a})`); lg.addColorStop(0.5, `rgba(250,252,255,${a})`);
  lg.addColorStop(0.62, `rgba(190,218,255,${0.7 * a})`); lg.addColorStop(0.85, mbA(rgb, 0.24 * a)); lg.addColorStop(1, mbA(rgb, 0));
  p.fillStyle = lg; p.beginPath(); p.moveTo(x - rx, y);
  p.bezierCurveTo(x - rx * 0.4, y - ry, x + rx * 0.4, y - ry, x + rx, y);
  p.bezierCurveTo(x + rx * 0.4, y + ry, x - rx * 0.4, y + ry, x - rx, y);
  p.fill();
}
function mbMeteors(p, t, W, H) {
  if (t > mb.nextMeteor) {
    mb.nextMeteor = t + 1.2 + Math.random() * 2.3;
    mb.meteors.push({ t0: t, life: 1.1 + Math.random() * 0.9, R: (0.48 + Math.random() * 0.24) * Math.hypot(W, H),
      a0: Math.random() * 6.283, da: (Math.random() < 0.5 ? -1 : 1) * (0.25 + Math.random() * 0.2), len: 0.07 + Math.random() * 0.07 });
  }
  const cx = W / 2, cy = H / 2;
  mb.meteors = mb.meteors.filter((m) => {
    const k = (t - m.t0) / m.life;
    if (k >= 1) return false;
    const head = m.a0 + m.da * k, env = Math.sin(Math.PI * k);
    let prev = null;
    for (let j = 0; j <= 14; j++) {
      const ang = head - Math.sign(m.da) * m.len * j / 14, pt = [cx + m.R * Math.cos(ang), cy + m.R * Math.sin(ang)];
      if (prev) {
        p.strokeStyle = `rgba(255,255,255,${0.86 * env * (1 - j / 14) ** 1.6})`; p.lineWidth = 1.6 * (1 - j / 14) + 0.3;
        p.beginPath(); p.moveTo(prev[0], prev[1]); p.lineTo(pt[0], pt[1]); p.stroke();
      }
      prev = pt;
    }
    p.fillStyle = `rgba(255,255,255,${env})`;
    p.beginPath(); p.arc(cx + m.R * Math.cos(head), cy + m.R * Math.sin(head), 1.8, 0, 6.283); p.fill();
    return true;
  });
}
/* text cut to maxLines lines of width px; the last line ends in "…" when anything was left out */
function mbWrap(p, text, width, maxLines, cut) {
  const words = String(text).split(/\s+/), lines = [];
  let line = "", k = 0;
  for (; k < words.length; k++) {
    const tryLine = line ? line + " " + words[k] : words[k];
    if (p.measureText(tryLine).width > width && line) { lines.push(line); line = words[k]; if (lines.length === maxLines) break; }
    else line = tryLine;
  }
  if (lines.length < maxLines && line) lines.push(line);
  if ((k < words.length || cut) && lines.length) {
    let last = lines[lines.length - 1];
    while (last.length > 1 && p.measureText(last + "…").width > width) last = last.slice(0, -1);
    lines[lines.length - 1] = last.replace(/[\s.,;:]+$/, "") + "…";
  }
  return lines;
}
function mbTooltip(p, i, x, y) {
  const g = mb.g, s = g.items[i], cl = g.clusters[g.cl[i]].title, f = mb.fs, maxW = 300 * f, lh = 16 * f, pad = 12 * f;
  p.font = mbFont(600, 12.5);
  let title = s.title;
  while (title.length > 4 && p.measureText(title).width > maxW) title = title.slice(0, -2);
  if (title !== s.title) title += "…";
  p.font = mbFont(400, 12);
  const text = s.text && s.text !== s.title ? s.text.replace(/\s+/g, " ") : "";
  const body = text ? mbWrap(p, text.slice(0, 220), maxW, 4, text.length > 220) : [];
  const widths = [p.measureText(title).width].concat(body.map((l) => p.measureText(l).width));
  const w = Math.max(120 * f, Math.min(maxW + 2 * pad, Math.max.apply(null, widths) + 2 * pad)), h = 46 * f + body.length * lh + 18 * f;
  const bx = x + 16 + w < mb.W - 8 ? x + 16 : x - 16 - w, by = Math.min(Math.max(8, y - h / 2), mb.H - h - 8);
  mbRound(p, bx, by, w, h, 12); p.fillStyle = "rgba(11,11,13,0.92)"; p.fill();
  p.strokeStyle = "rgba(255,255,255,0.12)"; p.lineWidth = 1; p.stroke();
  p.textAlign = "left";
  p.font = mbFont(600, 10.5); p.fillStyle = mbA(mbRgb(g.tints[i]), 0.85); p.fillText(cl.toUpperCase(), bx + pad, by + 19 * f);
  p.font = mbFont(600, 12.5); p.fillStyle = "#e9ebf1"; p.fillText(title, bx + pad, by + 38 * f);
  p.font = mbFont(400, 12); p.fillStyle = "rgba(233,235,241,0.75)";
  body.forEach((l, k) => p.fillText(l, bx + pad, by + 56 * f + k * lh));
  p.font = mbFont(400, 11); p.fillStyle = "rgba(233,235,241,0.45)"; p.fillText(s.meta || "", bx + pad, by + h - 9 * f);
}

/* ---------------------------------------------------------------- input */
function mbPick(x, y) {
  const q = mb.proj;
  if (!q) return -1;
  let best = -1, bd = Infinity;
  for (let i = 0; i < q.sx.length; i++) {
    if (!q.vis[i]) continue;
    const d = (q.sx[i] - x) ** 2 + (q.sy[i] - y) ** 2;
    if (d < bd) { bd = d; best = i; }
  }
  return best >= 0 && bd <= Math.max(9, q.rad[best] * 0.5) ** 2 ? best : -1;
}
const mbOnHome = (x, y) => { const r = mb.homeRect; return !!r && x >= r[0] && x <= r[0] + r[2] && y >= r[1] && y <= r[1] + r[3]; };
(function mbInput() {
  const c = $("mb-canvas");
  c.addEventListener("contextmenu", (e) => e.preventDefault());
  c.addEventListener("pointerdown", (e) => {
    c.setPointerCapture(e.pointerId);
    mb.ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
    if (mb.ptrs.size === 2) { const v = Array.from(mb.ptrs.values()); mb.pinch = Math.hypot(v[0][0] - v[1][0], v[0][1] - v[1][1]); }
    mb.drag = { x: e.offsetX, y: e.offsetY, pan: e.button === 1 || e.button === 2 || e.shiftKey, moved: 0, btn: e.button };
    mb.vyaw = mb.vpitch = 0; mb.goal = null;
    c.focus({ preventScroll: true });
  });
  c.addEventListener("pointermove", (e) => {
    const x = e.offsetX, y = e.offsetY;
    if (mb.ptrs.has(e.pointerId)) mb.ptrs.set(e.pointerId, [x, y]);
    if (mb.ptrs.size === 2 && mb.pinch) {            /* two fingers: zoom */
      const v = Array.from(mb.ptrs.values()), dist = Math.hypot(v[0][0] - v[1][0], v[0][1] - v[1][1]);
      mb.zoom = Math.max(0.35, Math.min(8, mb.zoom * dist / mb.pinch)); mb.pinch = dist;
      if (mb.drag) mb.drag.moved = 99;
      return;
    }
    if (mb.drag) {
      const dx = x - mb.drag.x, dy = y - mb.drag.y;
      mb.drag.moved += Math.abs(dx) + Math.abs(dy);
      if (mb.drag.moved > 3) {
        if (mb.drag.pan) mbPan(dx, dy);
        else { mb.vyaw = dx * 0.0055; mb.vpitch = dy * 0.0055; mb.yaw += mb.vyaw; mb.pitch = Math.max(-1.45, Math.min(1.45, mb.pitch + mb.vpitch)); }
        c.classList.add("drag");
      }
      mb.drag.x = x; mb.drag.y = y;
      return;
    }
    const h = mbPick(x, y);
    mb.hover = h;
    c.classList.toggle("point", h >= 0 || mbOnHome(x, y));
  });
  const up = (e) => {
    mb.ptrs.delete(e.pointerId);
    if (mb.ptrs.size < 2) mb.pinch = 0;
    const d = mb.drag;
    if (d && mb.ptrs.size === 1) {       /* a pinch ended with one finger still down: turn from where that finger is */
      const rest = Array.from(mb.ptrs.values())[0];
      d.x = rest[0]; d.y = rest[1]; d.moved = 99;
    }
    if (!d || mb.ptrs.size) return;
    mb.drag = null;
    c.classList.remove("drag");
    if (d.moved > 3 || d.btn !== 0 || e.type === "pointercancel") return;
    mb.vyaw = mb.vpitch = 0;
    if (mbOnHome(e.offsetX, e.offsetY)) { mbHome(); return; }
    const i = mbPick(e.offsetX, e.offsetY);
    if (i >= 0) mbFocus(i); else if (mb.sel >= 0) mbSelect(-1);
  };
  c.addEventListener("pointerup", up);
  c.addEventListener("pointercancel", up);
  c.addEventListener("pointerleave", () => { if (!mb.drag) mb.hover = -1; });
  c.addEventListener("dblclick", (e) => { if (mbPick(e.offsetX, e.offsetY) < 0) mbHome(); });
  c.addEventListener("wheel", (e) => {
    e.preventDefault();
    const z = Math.max(0.35, Math.min(8, mb.zoom * (1 - 0.0012 * Math.max(-300, Math.min(300, e.deltaY)))));
    if (!mb.goal) {                                    /* toward the cursor */
      const frac = 1 - mb.zoom / z;
      mbPan(-(e.offsetX - mb.W / 2) * frac, -(e.offsetY - mb.H / 2) * frac);
    }
    mb.zoom = z; mb.goal = null;
  }, { passive: false });
  c.addEventListener("keydown", (e) => {
    const k = e.key;
    if (k === "+" || k === "=") mbZoomBy(1.3);
    else if (k === "-") mbZoomBy(1 / 1.3);
    else if (k === "Home" || k === "0") mbHome();
    else if (k === " ") mbPause();
    else if (k === "ArrowLeft") mb.vyaw -= 0.03;
    else if (k === "ArrowRight") mb.vyaw += 0.03;
    else if (k === "ArrowUp") mb.vpitch -= 0.03;
    else if (k === "ArrowDown") mb.vpitch += 0.03;
    else if (k === "Escape" && mb.sel >= 0) mbSelect(-1);
    else return;
    e.preventDefault();
  });
  if (window.ResizeObserver) new ResizeObserver(() => { mb.skyKey = ""; }).observe(c);
  $("mb-out").onclick = () => mbZoomBy(1 / 1.35);
  $("mb-in").onclick = () => mbZoomBy(1.35);
  $("mb-home").onclick = mbHome;
  $("mb-pause").onclick = mbPause;
  $("mb-full").onclick = () => {
    const sky = $("mb-sky");
    if (document.fullscreenElement) document.exitFullscreen();
    else if (sky.requestFullscreen) sky.requestFullscreen().catch(() => toast("Full screen isn't allowed here.", "err"));
  };
  $("mb-search").addEventListener("input", mbSearch);
  $("mb-search").addEventListener("keydown", (e) => {
    if (e.key === "Escape" && e.target.value) { e.preventDefault(); e.stopPropagation(); e.target.value = ""; mbSearch(); return; }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const m = Array.from(mb.matches).sort((a, b) => a - b);
    if (m.length) mbFocus(m.find((i) => i > mb.sel) == null ? m[0] : m.find((i) => i > mb.sel));
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && tab === "brain" && mb.sel >= 0 && !document.querySelector("dialog[open]")) mbSelect(-1); });
})();
function mbPause() {
  mb.paused = !mb.paused;
  const b = $("mb-pause");
  b.setAttribute("aria-pressed", String(mb.paused));
  b.title = mb.paused ? "Resume the spin (Space)" : "Pause the spin (Space)";
  b.querySelector("svg").innerHTML = mb.paused ? '<path d="M7 5l12 7-12 7z"/>' : '<path d="M9 5v14M15 5v14"/>';
}
function mbSearch() {
  const q = $("mb-search").value.trim().toLowerCase(), g = mb.g;
  mb.matches = new Set();
  if (q && g) g.items.forEach((s, i) => { if ((s.title + " " + s.text + " " + (s.meta || "")).toLowerCase().indexOf(q) >= 0) mb.matches.add(i); });
  $("mb-found").textContent = !q ? "" : mb.matches.size ? `${mb.matches.size} found · Enter to jump` : "Nothing found";
}

/* ---------------------------------------------------------------- the info card (bottom-left) */
function mbSelect(i) {
  mb.sel = i;
  const box = $("mb-info");
  if (i < 0 || !mb.g) { box.hidden = true; box.innerHTML = ""; return; }
  const g = mb.g, s = g.items[i], cl = g.clusters[g.cl[i]], links = g.adj[i].size, isMe = s.c === "me";
  box.style.setProperty("--c", g.tints[i]);
  box.innerHTML = `<div class="mb-kind"><span>${esc(cl.title.toUpperCase())}${isMe ? " · " + esc(s.meta) : ""}</span>`
    + `<button class="mb-x" type="button" data-a="close" aria-label="Close"><svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`
    + (isMe ? `<input id="mb-e-title" dir="auto" maxlength="80" value="${esc(s.title === s.text.slice(0, 60) ? "" : s.title)}" placeholder="Name (optional)" aria-label="Name">`
        + `<textarea id="mb-e-text" dir="auto" maxlength="1500" aria-label="What Jarvis knows">${esc(s.text)}</textarea>`
      : `<h3>${esc(s.title)}</h3><p class="mb-body" dir="auto">${esc(s.text || "—")}</p>`)
    + `<p class="mb-meta">${isMe ? "" : esc(s.meta || "")}${isMe ? "" : " · "}${links} connection${links === 1 ? "" : "s"}${s.path ? " · " + esc(s.path) : ""}</p>`
    + `<pre class="mb-file" id="mb-file" hidden></pre>`
    + `<div class="mb-acts">`
    + (isMe ? `<button class="b sm primary" type="button" data-a="save">Save</button><button class="b sm danger" type="button" data-a="forget">Forget</button>` : "")
    + (s.file ? `<button class="b sm primary" type="button" data-a="read">Read it</button>` : "")
    + `<button class="b sm" type="button" data-a="copy">Copy for an agent</button>`
    + (s.path ? `<button class="b sm" type="button" data-a="folder">${MB_OPEN[s.c] || "Open folder"}</button><button class="b sm" type="button" data-a="code">VS Code</button>` : "")
    + (s.c === "skills" && s.file ? `<button class="b sm" type="button" data-a="full" title="The whole SKILL.md, to paste into a chat AI">Copy the whole skill</button>` : "")
    + (s.c === "skills" ? (s.lib ? `<button class="b sm danger" type="button" data-a="unlib">Remove from library</button>`
        : `<button class="b sm primary" type="button" data-a="lib" title="Put it in your skills library: every AI that uses the library gets it">Add to library</button>`) : "")
    + `</div>`
    + (s.c === "skills" ? `<div class="mb-give"><select id="mb-give" aria-label="Give a copy of this skill to"><option value="">Give a copy to…</option></select><button class="b sm" type="button" data-a="give">Copy</button></div>` : "");
  box.setAttribute("aria-label", cl.title + ": " + s.title);
  box.hidden = false;
  if (s.c === "skills") mbTargets();
}
$("mb-info").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-a]");
  if (!b || mb.sel < 0 || !mb.g) return;
  const s = mb.g.items[mb.sel], a = b.dataset.a;
  if (a === "close") { mbSelect(-1); $("mb-canvas").focus({ preventScroll: true }); return; }
  if (a === "copy") { mbCopy(mbAgentText(s)); return; }
  if (a === "folder" || a === "code") { mbOpen(s.path, a); return; }
  if (a === "read") {
    const pre = $("mb-file");
    if (!pre.hidden) { pre.hidden = true; b.textContent = "Read it"; return; }
    b.disabled = true;
    try { const r = await api("GET", "/api/admin/me/file?path=" + encodeURIComponent(s.file)); pre.textContent = r.text; pre.hidden = false; b.textContent = "Hide"; }
    catch (err) { toast(err.message, "err"); } finally { b.disabled = false; }
    return;
  }
  if (a === "full") {
    try {
      const r = await api("GET", "/api/admin/me/file?path=" + encodeURIComponent(s.file));
      logCopy(`Use this skill ("${s.title}") when it fits what I ask:\n\n` + r.text)
        .then(() => toast("Copied the whole skill: paste it into any AI", "ok"), () => toast("Couldn't copy here. Use Read it and select the text.", "err"));
    } catch (err) { toast(err.message, "err"); }
    return;
  }
  if (a === "lib" || a === "unlib") {
    const go = async () => {
      b.disabled = true;
      try {
        const sid = encodeURIComponent(s.id.slice(2));
        const r = a === "lib" ? await api("POST", "/api/admin/aiskills/" + sid + "/install", { target: "library" })
          : await api("DELETE", "/api/admin/aiskills/" + sid + "/library");
        toast(r.text || "Done", r.ok ? "ok" : "err");
        if (r.ok) { await loadBrain(); const i = mb.g ? mb.g.items.findIndex((x) => x.id === s.id) : -1; mbSelect(i); }
      } catch (err) { toast(err.message, "err"); } finally { b.disabled = false; }
    };
    if (a === "unlib") armed(b, "Sure?", go); else go();
    return;
  }
  if (a === "give") {
    const target = $("mb-give").value;
    if (!target) { toast("Pick where to copy it first."); return; }
    b.disabled = true;
    try {
      const r = await api("POST", "/api/admin/aiskills/" + encodeURIComponent(s.id.slice(2)) + "/install", { target });
      toast(r.text || (r.ok ? "Copied" : "Not copied"), r.ok ? "ok" : "err");
      if (r.ok) loadBrain();
    } catch (err) { toast(err.message, "err"); } finally { b.disabled = false; }
    return;
  }
  if (a === "save") {
    const text = $("mb-e-text").value.trim(), title = $("mb-e-title").value.trim();
    if (!text) { toast("Write something first, or press Forget.", "err"); return; }
    await mbSend(api("POST", "/api/admin/me/entry", { id: s.eid, text, title }), "Saved", (r) => "m:" + r.entry.id);
    return;
  }
  if (a === "forget") {
    armed(b, "Sure?", () => mbSend(api("DELETE", "/api/admin/me/entry/" + encodeURIComponent(s.eid)), "Forgotten", () => ""));
  }
});
async function mbTargets() {
  try {
    if (!mb.targets) mb.targets = (await api("GET", "/api/admin/aiskills")).targets || [];
    const sel = $("mb-give");
    if (sel && sel.options.length < 2) sel.insertAdjacentHTML("beforeend", mb.targets.map((t) => `<option value="${esc(t.id)}">${esc(t.label)}</option>`).join(""));
  } catch (e) { /* the card still works without the copy list */ }
}
function mbAgentText(s) {
  const folder = (mb.data || {}).folder || "sanad\\data\\me";
  if (s.c === "projects") return `My project "${s.title}" is in ${s.path}. `
    + (s.g === "map" ? `Read "${s.path}\\Folder structure.md" first.` : "It has no Folder structure.md yet: read its README first.")
    + ` About me: "${folder}\\Folder structure.md".`;
  if (s.c === "skills") return `/${s.title}` + (s.file ? ` (its instructions: ${s.file})` : "");
  return s.text;
}
function mbCopy(text) {
  logCopy(text).then(() => toast("Copied for an agent", "ok"), () => toast("Couldn't copy here. Select the text instead.", "err"));
}
function mbOpen(path, how) {
  api("POST", "/api/admin/me/open", { path, how: how === "code" ? "code" : "folder" })
    .then((r) => toast(r.text || "Opened", "ok"), (e) => toast(e.message, "err"));
}
async function mbSend(promise, done, keep) {
  if (mb.busy) return;
  mb.busy = true;
  try {
    const r = await promise;
    toast(done, "ok");
    const id = keep(r);
    mbApply(r);
    const i = id && mb.g ? mb.g.items.findIndex((x) => x.id === id) : -1;
    mbSelect(i);
  } catch (e) { toast(e.message, "err"); }
  finally { mb.busy = false; }
}

/* ---------------------------------------------------------------- data + the cards under the sky */
async function loadBrain() {
  mbStart();
  mbGitHubLoad();
  mbLibLoad();
  try { mbApply(await api("GET", "/api/admin/me")); }
  catch (e) { $("mb-counts").textContent = "Couldn't load the Brain: " + e.message; }
}
/* the Skills library card (hub/aitools/aiskills.py, 2026-12-10): one folder for every skill, a switch per AI that gets a copy */
async function mbLibLoad() {
  try { mbLib(await api("GET", "/api/admin/skill-library")); }
  catch (e) { $("mb-lib-ais").innerHTML = `<span class="muted">Couldn't load the library: ${esc(e.message)}</span>`; }
}
function mbLib(d) {
  mb.lib = d;
  $("mb-lib-path").textContent = d.folder;
  $("mb-lib-path").title = d.folder;
  $("mb-lib-count").textContent = "· " + d.count + (d.count === 1 ? " skill" : " skills");
  const on = d.ais.filter((a) => a.on).length;
  $("mb-lib-on").textContent = d.ais.length ? `(${on} of ${d.ais.length} on)` : "";
  $("mb-lib-ais").innerHTML = d.ais.length ? d.ais.map((a) => `<div class="row"><label class="switch"><input type="checkbox" data-ai="${esc(a.id)}"${a.on ? " checked" : ""} aria-label="Use the library in ${esc(a.label)}"><span></span></label>`
      + `<span class="mb-lib-ai"><b>${esc(a.label)}</b><span class="mb-lib-where" title="${esc(a.path)}">${esc(a.path)}</span></span></div>`).join("")
    : '<span class="muted">No AI with a skills folder was found on this PC (Claude Code, Codex, Agents or Antigravity).</span>';
  mbSkills(d);
}
/* Your skills (2026-12-10): every skill on the PC by category, the best of each first (aiskills.by_category), in the
   same card as the library. A tile: its name (a button: opens its star in the galaxy = Read it, Copy the whole skill,
   Give a copy to), Best on the first, a 2-line description, In library / Not in library / Project only, Add / Remove.
   A re-render (after Add / Remove / New) keeps the list's scroll and puts focus back on the same skill. */
function mbSkills(d) {
  const groups = d.groups || [], total = d.total || 0, box = $("mb-sk-list"), top = box.scrollTop;
  const where = (s) => s.lib ? '<span class="mb-sk-in">In library</span>' : s.project ? "Project only" : "Not in library";
  box.innerHTML = groups.length ? groups.map((g) => `<section class="mb-sk-cat" data-cat="${esc(g.id)}"><h3 class="mb-sk-h">${esc(g.label)} <span class="muted">${g.skills.length}</span></h3><ul class="mb-lib-list">`
      + g.skills.map((s) => `<li data-id="${esc(s.id)}" data-lib="${s.lib ? 1 : 0}" data-fav="${s.fav ? 1 : 0}" data-find="${esc((s.name + " " + (s.description || "") + " " + g.label).toLowerCase())}"><div class="mb-lib-skill">`
        + `<span class="mb-sk-top"><button class="mb-sk-name" type="button" data-star="${esc(s.id)}" title="Open it: read it, copy it or give it to an AI">${esc(s.name)}</button>`
        + (s.best ? `<span class="mb-best" title="The best ${esc(g.label)} skill${(d.sorted_by || {}).ai ? ", by your local AI" : ": the head of its family, or the one the most AIs have"}">Best</span>` : "")
        + `<button class="mb-fav${s.fav ? " on" : ""}" type="button" data-fav="${esc(s.id)}" aria-pressed="${!!s.fav}" aria-label="Favorite: ${esc(s.name)}" title="${s.fav ? "A favorite: click to unstar" : "Make it a favorite: it comes first"}"><svg class="i" viewBox="0 0 24 24"><path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg></button></span>`
        + `<span class="mb-lib-desc" title="${esc(s.description || "")}">${esc(s.description || "No description")}</span></div>`
        + `<div class="mb-sk-foot"><span class="mb-sk-where" title="${s.places > 1 ? `In ${s.places} skills folders on this PC` : "In one skills folder on this PC"}">${where(s)}</span>`
        + (s.lib ? `<button class="b sm mb-rm" type="button" data-rm="${esc(s.id)}" aria-label="Remove ${esc(s.name)} from the library">Remove</button>`
          : `<button class="b sm" type="button" data-add="${esc(s.id)}" aria-label="Add ${esc(s.name)} to the library">Add to library</button>`) + "</div></li>").join("")
      + "</ul></section>").join("") + '<p class="muted mb-lib-none" hidden></p>'
    : '<p class="muted">No AI skills on this PC yet: press New skill to write your first one.</p>';
  const inLib = groups.reduce((n, g) => n + g.skills.filter((s) => s.lib).length, 0);
  const favs = groups.reduce((n, g) => n + g.skills.filter((s) => s.fav).length, 0);
  $("mb-sk-show").innerHTML = [["all", "All", total], ["in", "In library", inLib], ["out", "Not in library", total - inLib], ["fav", "★ Favorites", favs]]
    .map((o) => `<button type="button" data-v="${o[0]}" class="${(mb.skShow || "all") === o[0] ? "on" : ""}" aria-pressed="${(mb.skShow || "all") === o[0]}">${o[1]} <span class="muted">${o[2]}</span></button>`).join("");
  $("mb-sk-show").hidden = !total;
  const by = d.sorted_by || {};
  $("mb-sk-sorted").textContent = by.ai ? `Sorted by your local AI${by.model ? " (" + by.model + ")" : ""}` : "";
  $("mb-sk-unsort").hidden = !by.ai;
  $("mb-sk-ai").textContent = by.ai ? "Sort again" : "Sort with my local AI";
  $("mb-lib-find").hidden = total < 6;
  mbLibFind();
  box.scrollTop = top;
  if (mb.skFocus) {
    const li = box.querySelector(`li[data-id="${mb.skFocus}"]`);
    mb.skFocus = "";
    if (li && !li.hidden) {
      li.classList.add("mb-sk-new");
      li.scrollIntoView({ block: "nearest" });
      (li.querySelector(mb.skFocusSel || "button[data-add],button[data-rm]") || li.querySelector("button")).focus({ preventScroll: true });
      mb.skFocusSel = "";
      setTimeout(() => li.classList.remove("mb-sk-new"), 1600);
    }
  }
}
/* show: All / In library / Not in library, then the Find box (name, description or category); empty categories hide */
function mbLibFind() {
  const q = $("mb-lib-find").hidden ? "" : $("mb-lib-find").value.trim().toLowerCase(), show = mb.skShow || "all";
  const rows = Array.from($("mb-sk-list").querySelectorAll("li[data-find]"));
  let shown = 0;
  rows.forEach((li) => {
    li.hidden = (!!q && li.dataset.find.indexOf(q) < 0) || (show === "in" && li.dataset.lib !== "1") || (show === "out" && li.dataset.lib === "1")
      || (show === "fav" && li.dataset.fav !== "1");
    if (!li.hidden) shown++;
  });
  Array.from($("mb-sk-list").querySelectorAll(".mb-sk-cat")).forEach((c) => { c.hidden = !c.querySelector("li[data-find]:not([hidden])"); });
  const none = $("mb-sk-list").querySelector(".mb-lib-none");
  if (none) {
    none.hidden = shown > 0;
    none.textContent = q ? "No skill matches." : show === "in" ? "Your library is empty: press Add all to library, or Add to library on a skill."
      : show === "fav" ? "No favorites yet: press the ☆ on a skill." : "Every skill is in your library.";
  }
  const d = mb.lib || {};
  $("mb-sk-count").textContent = (q || show !== "all") && rows.length ? `${shown} of ${rows.length} shown` : (d.total ? `${d.total} on this PC · ${d.count} in your library` : "");
}
/* a tile's name: its star in the galaxy, which holds Read it, Copy the whole skill and Give a copy to */
function mbSkillStar(id) {
  const i = mb.g ? mb.g.items.findIndex((x) => x.id === "s:" + id) : -1;
  if (i < 0) { toast("Press Scan again (Your Me folder) to see this skill in the galaxy.", "err"); return; }
  $("mb-sky").scrollIntoView({ behavior: mb.still ? "auto" : "smooth", block: "start" });
  mbFocus(i);
}
function mbLibForm(open) {
  $("mb-lib-new").hidden = !open;
  $("mb-lib-new-btn").setAttribute("aria-expanded", String(open));
  if (open) $("mb-lib-name").focus(); else $("mb-lib-new-btn").focus();
}
async function mbLibDo(body, btn) {
  if (btn) btn.disabled = true;
  try {
    const r = await api("POST", "/api/admin/skill-library", body);
    toast(r.text, "ok");
    mbLib(r.library);
    loadBrain();
    return r;
  } catch (e) { toast(e.message, "err"); mbLibLoad(); return null; }
  finally { if (btn) btn.disabled = false; }
}
(function mbLibCard() {
  $("mb-lib-all").onclick = () => mbLibDo({ do: "collect" }, $("mb-lib-all"));
  $("mb-lib-sync").onclick = () => mbLibDo({ do: "sync" }, $("mb-lib-sync"));
  $("mb-lib-open").onclick = () => mb.lib && mbOpen(mb.lib.folder, "folder");
  $("mb-lib-ais").addEventListener("change", async (e) => {
    const box = e.target.closest("input[data-ai]");
    if (!box) return;
    const ai = (mb.lib.ais || []).find((x) => x.id === box.dataset.ai) || { label: box.dataset.ai };
    if (!box.checked && !await confirmDialog(`${ai.label} stops using your library. The copies Sanad put in its skills folder are removed (ones you changed there stay). Your library keeps every skill.`, { title: "Stop using the library here?", ok: "Stop" })) {
      box.checked = true;
      return;
    }
    box.disabled = true;
    await mbLibDo({ do: box.checked ? "connect" : "disconnect", target: box.dataset.ai });
  });
  $("mb-lib-new-btn").onclick = () => mbLibForm($("mb-lib-new").hidden);
  $("mb-lib-cancel").onclick = () => mbLibForm(false);
  $("mb-lib-new").addEventListener("keydown", (e) => { if (e.key === "Escape") mbLibForm(false); });
  $("mb-lib-find").addEventListener("input", mbLibFind);
  /* the local AI's sort (Bionic only; ~10-30 s): the button says it's working, the list re-renders in its order */
  $("mb-sk-ai").onclick = async () => {
    const b = $("mb-sk-ai"), was = b.textContent;
    b.disabled = true;
    b.textContent = "Sorting…";
    try {
      const r = await api("POST", "/api/admin/skill-library", { do: "sort" });
      toast(r.text, "ok");
      mbLib(r.library);
    } catch (err) { toast(err.message, "err"); b.textContent = was; }
    finally { b.disabled = false; }
  };
  $("mb-sk-unsort").onclick = async () => {
    try { const r = await api("POST", "/api/admin/skill-library", { do: "unsort" }); toast(r.text, "ok"); mbLib(r.library); }
    catch (err) { toast(err.message, "err"); }
  };
  $("mb-lib-find").addEventListener("keydown", (e) => { if (e.key === "Escape" && e.target.value) { e.target.value = ""; mbLibFind(); } });
  $("mb-sk-show").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b) return;
    mb.skShow = b.dataset.v;
    Array.from($("mb-sk-show").children).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
    mbLibFind();
  });
  $("mb-sk-list").addEventListener("click", async (e) => {
    const star = e.target.closest("button[data-star]");
    if (star) { mbSkillStar(star.dataset.star); return; }
    const fav = e.target.closest("button[data-fav]");
    if (fav) {
      fav.disabled = true;
      try {
        const on = fav.getAttribute("aria-pressed") !== "true";
        const r = await api("POST", "/api/admin/skill-library", { do: "favorite", name: fav.dataset.fav, on });
        toast(r.text, "ok");
        mb.skFocus = fav.dataset.fav;
        mb.skFocusSel = "button[data-fav]";
        mbLib(r.library);
      } catch (err) { toast(err.message, "err"); fav.disabled = false; }
      return;
    }
    const add = e.target.closest("button[data-add]");
    if (add) {
      add.disabled = true;
      try {
        const r = await api("POST", "/api/admin/aiskills/" + encodeURIComponent(add.dataset.add) + "/install", { target: "library" });
        toast(r.text || "Added", r.ok ? "ok" : "err");
        if (r.ok) { mb.skFocus = add.dataset.add; loadBrain(); } else add.disabled = false;
      } catch (err) { toast(err.message, "err"); add.disabled = false; }
      return;
    }
    const b = e.target.closest("button[data-rm]");
    if (!b) return;
    const s = (mb.lib.skills || []).find((x) => x.id === b.dataset.rm) || { id: b.dataset.rm, name: b.dataset.rm };
    if (!await confirmDialog(`${s.name} leaves your library and the AIs that use it. A copy goes to Brain backups.`, { title: "Remove this skill?", ok: "Remove" })) return;
    b.disabled = true;
    try {
      const r = await api("DELETE", "/api/admin/aiskills/" + encodeURIComponent(s.id) + "/library");
      toast(r.text, "ok");
      mb.skFocus = s.id;
      loadBrain();
    } catch (err) { toast(err.message, "err"); b.disabled = false; }
  });
  $("mb-lib-add").onclick = async () => {
    const name = $("mb-lib-name").value.trim(), desc = $("mb-lib-desc").value.trim(), text = $("mb-lib-text").value.trim();
    if (!name || !desc || !text) { toast("Give it a name, when to use it and its instructions first.", "err"); (!name ? $("mb-lib-name") : !desc ? $("mb-lib-desc") : $("mb-lib-text")).focus(); return; }
    const r = await mbLibDo({ do: "create", name, description: desc, text }, $("mb-lib-add"));
    if (r) {
      mb.skFocus = ((r.library.skills || []).find((x) => x.name.toLowerCase() === name.toLowerCase().replace(/[^\w-]+/g, "-").replace(/^-+|-+$/g, "")) || {}).id || "";   // the reload under way lands on it
      $("mb-lib-name").value = ""; $("mb-lib-desc").value = ""; $("mb-lib-text").value = ""; mbLibForm(false);
    }
  };
})();
/* the GitHub card (hub/jarvis/github_account.py): status, connect with a token, disconnect. The token is never shown again. */
async function mbGitHubLoad() {
  try { mbGitHub(await api("GET", "/api/admin/github-account")); }
  catch (e) { mbGitHub(null, "Couldn't ask the hub: " + e.message); }
}
function mbGitHub(s, err) {
  const pill = $("mb-gh-pill"), who = $("mb-gh-who"), box = $("mb-gh-err");
  const on = !!(s && s.connected), ok = on && s.ok;
  pill.className = "pill " + (ok ? "ok" : on ? "bad" : "");
  pill.innerHTML = "<i></i>" + (ok ? "Connected" : on ? "Not working" : s ? "Not connected" : "Unknown");
  if (ok) {
    who.innerHTML = `Signed in as <b>${esc(s.login)}</b>${s.name ? " (" + esc(s.name) + ")" : ""}` +
      (s.repos != null ? ` · ${s.repos} repos in <b>github.md</b>` : "") +
      (s.expires ? ` · token expires ${esc(s.expires)}` : "") +
      (s.source === "env" ? ` · from the <code>${esc(s.env)}</code> environment variable` : "") +
      (s.checked ? ` · checked ${ago(s.checked)}` : "");
    $("mb-gh-open").href = s.url;
  } else if (on) {
    who.textContent = "A GitHub token is saved but it isn't working. Check again, or paste a new token.";
  }
  const msg = err || (s && s.error) || "";
  box.textContent = msg; box.hidden = !msg;
  $("mb-gh-connect").hidden = ok;
  $("mb-gh-acts").hidden = !on;
  $("mb-gh-open").hidden = !ok;
  $("mb-gh-off").hidden = s && s.source === "env";
}
function mbApply(d) {
  if (!d || !d.stars) return;
  const selId = mb.sel >= 0 && mb.g ? mb.g.items[mb.sel].id : "";
  mb.data = d; mb.all = d.stars;
  mbBuild();
  const g = mb.g;
  mb.sel = -1;
  if (selId) { const i = g.items.findIndex((s) => s.id === selId); if (i >= 0) mbSelect(i); else mbSelect(-1); }
  $("mb-counts").textContent = `${g.items.length} ideas · ${g.edges.length / 2} links · ${g.clusters.length} constellations`;
  /* "Me" is the galaxy's point: while it's empty, say so and show the way to fill it */
  const noMe = !mb.all.some((x) => x.c === "me");
  $("mb-tell").textContent = noMe ? "Me is empty: tell Jarvis about you" : "Tell Jarvis something new";
  $("mb-tell").classList.toggle("empty", noMe);
  mbSearch();
  /* the constellation chips */
  $("mb-legend").innerHTML = MB_CL.map((c) => {
    const n = mb.all.filter((s) => s.c === c[0]).length;
    return n ? `<button type="button" data-c="${c[0]}" aria-pressed="${!mb.off.has(c[0])}" style="--c:${mbTint(c[0])}"><i></i>${esc(c[1])} <span>${n}</span></button>` : "";
  }).join("");
  /* the Me folder card */
  const ct = d.counts || {};
  $("mb-path").textContent = d.folder || "sanad\\data\\me";
  $("mb-scanned").textContent = d.scanned ? `${ct.projects || 0} projects (${ct.mapped || 0} with a map) · ${ct.skills || 0} AI skills · scanned ${ago(d.scanned)}` : "Not scanned yet";
  const kinds = d.categories || [], kind = $("mb-kind"), cur = kind.value;
  kind.innerHTML = kinds.map((c) => `<option value="${esc(c.id)}">${esc(c.label)}</option>`).join("");
  if (cur && kinds.some((c) => c.id === cur)) kind.value = cur;
  mbKindHint();
  /* learning, copies, diary */
  mb.learnMode = (d.learn || {}).mode || "ask";
  learnedItems = (d.learn || {}).items || [];
  renderLearned();
  $("mb-backups").innerHTML = (d.backups || []).length
    ? d.backups.map((b) => `<option value="${esc(b.name)}">${esc(new Date(b.ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))} · ${b.entries} things · before ${esc(b.reason.replace(/-/g, " "))}</option>`).join("")
    : '<option value="">No copies yet</option>';
  $("mb-restore").disabled = !(d.backups || []).length;
  $("mb-journal").checked = d.journal !== false;
}
function mbKindHint() {
  const c = ((mb.data || {}).categories || []).find((x) => x.id === $("mb-kind").value) || {};
  $("mb-title").placeholder = c.id === "skill" ? "Skill name, e.g. Movie night" : c.titled ? "Name, e.g. Sara" : "Name (optional)";
  $("mb-text").placeholder = c.id === "skill" ? "The steps, one per line:\n1. Dim the PC screen\n2. Open Netflix"
    : c.id === "rule" ? "e.g. Always answer in two sentences." : c.id === "person" ? "e.g. My sister, a graphic designer."
    : c.id === "work" ? "e.g. Network engineer at STC, 2019-2022." : "e.g. My name is Sam. I live in Riyadh.";
}
function renderLearned() {
  seg("mb-learn", mb.learnMode, (v) => { mb.learnMode = v; saveSettings({ memory: { learn: v } }, true); });
  const el = $("mb-learned");
  el.innerHTML = learnedItems.length ? `<div class="row mb-acts"><span class="muted">Jarvis learned ${learnedItems.length} new thing${learnedItems.length === 1 ? "" : "s"}</span>`
      + (learnedItems.length > 1 ? '<button class="b sm" type="button" data-lall="skip">Skip all</button><button class="b sm primary" type="button" data-lall="keep">Keep all</button>' : "") + "</div>"
    + learnedItems.map((f) => `<div class="mem-row learned"><span dir="auto">${esc(f.text)}</span><span class="row mb-acts">`
      + `<button class="b sm" type="button" data-lid="${esc(f.id)}" data-d="skip">Skip</button><button class="b sm primary" type="button" data-lid="${esc(f.id)}" data-d="keep">Keep</button></span></div>`).join("") : "";
}
$("mb-learned").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-lid], [data-lall]");
  if (!b) return;
  const id = b.dataset.lid || "all", d = b.dataset.d || b.dataset.lall;
  b.disabled = true;
  try {
    const r = await api("POST", `/api/learned/${encodeURIComponent(id)}/${d}`);
    toast(!r.count ? "Already reviewed" : (d === "keep" ? "Kept " : "Skipped ") + r.count + (r.count === 1 ? " fact" : " facts"), "ok");
  } catch (err) { toast("Couldn't save: " + err.message, "err"); }
  loadBrain();
});
(function mbCards() {
  $("mb-legend").addEventListener("click", (e) => {
    const b = e.target.closest("[data-c]");
    if (!b) return;
    const k = b.dataset.c;
    if (mb.off.has(k)) mb.off.delete(k);
    else if (MB_CL.filter((c) => !mb.off.has(c[0]) && mb.all.some((s) => s.c === c[0])).length > 1) mb.off.add(k);
    else { toast("At least one constellation stays on."); return; }
    mbSelect(-1);
    if (mb.data) mbApply(mb.data);
  });
  $("mb-tell").onclick = () => {
    $("mb-text").scrollIntoView({ behavior: mb.still ? "auto" : "smooth", block: "center" });
    $("mb-text").focus({ preventScroll: true });
  };
  $("mb-kind").onchange = mbKindHint;
  $("mb-add").onclick = async () => {
    const text = $("mb-text").value.trim();
    if (!text) { toast("Write what Jarvis should know first.", "err"); $("mb-text").focus(); return; }
    const btn = $("mb-add");
    btn.disabled = true;
    try {
      const r = await api("POST", "/api/admin/me/entry", { kind: $("mb-kind").value, title: $("mb-title").value.trim(), text });
      $("mb-text").value = ""; $("mb-title").value = "";
      toast("Jarvis knows it now", "ok");
      mbApply(r);
      const i = mb.g.items.findIndex((s) => s.id === "m:" + r.entry.id);
      if (i >= 0) mbFocus(i);
    } catch (e) { toast(e.message, "err"); } finally { btn.disabled = false; }
  };
  $("mb-text").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("mb-add").click(); });
  $("mb-scan").onclick = async () => {
    const b = $("mb-scan");
    b.disabled = true; b.textContent = "Scanning…";
    try { mbApply(await api("POST", "/api/admin/me/scan")); toast("Scanned your projects and AI skills", "ok"); }
    catch (e) { toast(e.message, "err"); } finally { b.disabled = false; b.textContent = "Scan again"; }
  };
  $("mb-open").onclick = () => mbOpen((mb.data || {}).folder, "folder");
  $("mb-code").onclick = () => mbOpen((mb.data || {}).folder, "code");
  $("mb-copy").onclick = () => {
    const f = (mb.data || {}).folder || "sanad\\data\\me";
    mbCopy(`Before you start, read "${f}\\Folder structure.md": it says who I am, my rules for AIs, and where my projects (projects.md) and AI skills (skills.md) are.`);
  };
  $("mb-restore").onclick = async () => {
    const name = $("mb-backups").value;
    if (!name || !await confirmDialog("What Jarvis knows about you goes back to this copy. The current one is kept as a copy too.", { title: "Restore this copy?", ok: "Restore" })) return;
    try { const r = await api("POST", "/api/admin/me/restore", { name }); toast(r.text, r.ok ? "ok" : "err"); mbApply(r); }
    catch (e) { toast(e.message, "err"); }
  };
  $("mb-journal").onchange = (e) => saveSettings({ memory: { journal: e.target.checked } }, true);
  $("mb-gh-go").onclick = async () => {
    const b = $("mb-gh-go"), input = $("mb-gh-token"), token = input.value.trim();
    if (!token) { mbGitHub(null, "Paste a token first."); input.focus(); return; }
    b.disabled = true; b.textContent = "Checking with GitHub…";
    try {
      const r = await api("POST", "/api/admin/github-account", { token });
      input.value = "";
      mbGitHub(r); toast(r.text, "ok"); loadBrain();
    } catch (e) { $("mb-gh-err").textContent = e.message; $("mb-gh-err").hidden = false; }
    finally { b.disabled = false; b.textContent = "Connect GitHub"; }
  };
  $("mb-gh-token").addEventListener("keydown", (e) => { if (e.key === "Enter") $("mb-gh-go").click(); });
  $("mb-gh-check").onclick = async () => {
    const b = $("mb-gh-check");
    b.disabled = true;
    try { mbGitHub(await api("POST", "/api/admin/github-account", { check: true })); }
    catch (e) { mbGitHub(null, e.message); } finally { b.disabled = false; }
  };
  $("mb-gh-off").onclick = async () => {
    if (!await confirmDialog("Sanad forgets your GitHub token and the repo list. You can connect again any time.", { title: "Disconnect GitHub?", ok: "Disconnect", danger: true })) return;
    try { const r = await api("DELETE", "/api/admin/github-account"); mbGitHub(r); toast(r.text, "ok"); loadBrain(); }
    catch (e) { toast(e.message, "err"); }
  };
  $("mb-journal-clear").onclick = async () => {
    if (!await confirmDialog("Every past conversation in Jarvis's diary is deleted. This can't be undone.", { title: "Clear the diary?", ok: "Clear", danger: true })) return;
    try { const r = await api("DELETE", "/api/admin/brain/journal"); toast(r.text, "ok"); loadBrain(); }
    catch (e) { toast(e.message, "err"); }
  };
})();
