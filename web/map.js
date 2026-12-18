// map builder. The sky: every rung a dot placed by how it sounds (the CLAP or librosa map), its family's versions
// pulled together into tight clusters joined by a line oldest → newest. Hover hears the nearest 2–3, click plays,
// drag drops into a shoebox / joins two songs / splits a version off, shift-drag draws an island.
import { api, audioUrl, bpmOf, keyOf } from "./lib.js";
import { store, on, select, focusFile, reloadFamilies, reloadBoxes, YEARS, yearCol, esc, label, toast, inField, modalOpen, compare, folderMissing } from "./store.js";
import * as player from "./player.js";
import * as islands from "./islands.js";
import * as search from "./search.js";
import { writer } from "./writes.js";

const $ = (s) => document.querySelector(s);
const cv = $("#sky"), g = cv.getContext("2d");
const R = 120;            // listening radius, screen px
const DWELL = 110;        // ms a new file must stay in range before a voice switches to it
const ANIM = 700;         // ms for G / C moves
const SPLIT_PX = 60;      // how far out of its cluster a dragged version must land to split off
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);
const FONT = "'Avenir Next', 'Avenir', sans-serif", MONO = "ui-monospace, Menlo, monospace";

let W = 0, H = 0, dpr = 1, S = 600, OX = 0, OY = 0, bg = null;
let stage = { x0: 0, x1: 0, y0: 0, y1: 0 };
let T = d3.zoomIdentity, zoom = null;
let nodes = [], fams = [], famOf = new Map(), dotOf = new Map(), famNorm = new Map();
const gCache = {};        // gathered positions per mapBy
let anim = { t0: 0, dur: 0 };
let landmarks = [];
let mouse = { x: 0, y: 0, inside: false };
let press = null, drag = null, lasso = null, pendingLasso = null, emptyPress = null;
let hover = null, hoverLm = null, peekId = null;
let muted = false, frozen = null, voices = null, lastVoiceTick = 0;
const dwell = new Map();

// ---------- geometry ----------
function layoutStage() {
  dpr = window.devicePixelRatio || 1;
  W = innerWidth; H = innerHeight;
  cv.width = isleCv.width = W * dpr; cv.height = isleCv.height = H * dpr;
  const cs = getComputedStyle(document.documentElement);
  const px = (n, d) => parseFloat(cs.getPropertyValue(n)) || d;
  const gap = px("--gap", 14);
  stage = { x0: px("--left-w", 292) + 2 * gap, x1: W - px("--right-w", 384) - 2 * gap, y0: gap, y1: H - 112 };
  const coast = 120; // room for the lighthouses on the right edge
  S = Math.max(220, Math.min(stage.x1 - stage.x0 - coast - 20, stage.y1 - stage.y0 - 20));
  OX = stage.x0 + 10 + Math.max(0, (stage.x1 - stage.x0 - coast - 20 - S) / 2);
  OY = stage.y0 + 10 + Math.max(0, (stage.y1 - stage.y0 - 20 - S) / 2);
  bg = g.createRadialGradient(OX + S / 2, OY + S / 2, 10, OX + S / 2, OY + S / 2, Math.max(W, H) * 0.75);
  bg.addColorStop(0, "#08283a"); bg.addColorStop(0.55, "#04151f"); bg.addColorStop(1, "#01070b");
  placeLandmarks();
}

// lighthouses stay put on the stage's right edge (not zoomed), so a drop target is always in reach
function placeLandmarks() {
  const step = Math.min(96, (stage.y1 - stage.y0 - 140) / Math.max(1, store.boxes.length));
  landmarks = store.boxes.map((b, i) => ({ box: b, sx: stage.x1 - 64, sy: stage.y0 + 96 + i * step }));
}

const soundPos = (f, by) => (by === "clap" && store.clap?.[f.id]) || [f.map_x ?? 0.5, f.map_y ?? 0.5];

const centroid = (fs, by) => [d3.mean(fs, (f) => soundPos(f, by)[0]), d3.mean(fs, (f) => soundPos(f, by)[1])];
// a dot's own sound position: its file's, or for a stems-only song the centroid of its stems
const nodePos = (n, by) => (n.kind === "set" ? centroid(n.set, by) : soundPos(n.f, by));

// ---------- dots and families ----------
// One dot per rung (its main file; mp3/wav twins share it). Stems are never drawn (the user, 2026-12-17): a version
// with stems gets small ticks around its dot, and a song that is only stems (no mix) is one hollow dot at its
// stems' centroid that plays the stem nearest that centroid. dotOf still maps every stem to the dot it lives
// on, so search lighting, islands and the playing highlight find them.
function build() {
  const old = new Map(nodes.map((n) => [n.id, n]));
  nodes = []; fams = []; famOf = new Map(); dotOf = new Map();
  const seen = new Set(), by0 = store.clap ? "clap" : "librosa";
  const mk = (f, fam, kind, extra = {}) => {
    const o = old.get(f.id);
    const n = { id: f.id, f, fam, kind, ids: [f.id], stems: [], x: o?.x, y: o?.y, from: null, to: null, local: [0, 0], a: 1, ...extra };
    nodes.push(n);
    for (const id of [...n.ids, ...n.stems]) { dotOf.set(id, n); seen.add(id); }
    fam?.all.push(n);
    return n;
  };
  for (const F of store.families) {
    const fam = { id: F.id, F, rungs: [], all: [], r: 0.01, cx: 0, cy: 0, sr: 0 };
    famOf.set(F.id, fam);
    fams.push(fam);
    const rungs = [...(F.rungs || [])].sort((a, b) => (a.date || "").localeCompare(b.date || ""));
    rungs.forEach((r, i) => {
      const f = store.byId.get(r.main);
      if (!f) return;
      fam.rungs.push(mk(f, fam, "rung", { rung: r, idx: i, ids: [r.main, ...r.ids.filter((x) => x !== r.main)],
        stems: (r.stems || []).filter((id) => store.byId.has(id)) }));
    });
    const loose = (F.loose_stems || []).filter((id) => store.byId.has(id));
    if (loose.length && !fam.rungs.length) {
      const fs = loose.map((id) => store.byId.get(id)), c = centroid(fs, by0);
      const rep = d3.least(fs, (f) => Math.hypot(soundPos(f, by0)[0] - c[0], soundPos(f, by0)[1] - c[1]));
      mk(rep, fam, "set", { set: fs, stems: loose.filter((id) => id !== rep.id) });
    } else if (loose.length) { // stems with no version of their own in a song that has versions: found at the newest
      const last = fam.rungs.at(-1);
      for (const id of loose) { dotOf.set(id, last); seen.add(id); }
    }
    // the cluster: versions on a short, tight spiral in date order
    const B = 0.0048;
    let s = 0.008;
    const pts = fam.all.map((n, i) => {
      if (i) s += 0.021;
      const th = Math.sqrt((2 * s) / B);
      return [Math.cos(th) * B * th, Math.sin(th) * B * th];
    });
    if (pts.length === 1) pts[0] = [0, 0];
    const mx = d3.mean(pts, (p) => p[0]) || 0, my = d3.mean(pts, (p) => p[1]) || 0;
    fam.all.forEach((n, i) => (n.local = [pts[i][0] - mx, pts[i][1] - my]));
    fam.r = (d3.max(fam.all, (n) => Math.hypot(n.local[0], n.local[1])) || 0) + 0.008;
  }
  // anything the families don't cover still gets a dot (never a stem)
  for (const f of store.files) if (!seen.has(f.id) && !f.twin_of && !f.is_stem) mk(f, null, "rung");
  for (const n of nodes) n.nStems = n.kind === "set" ? n.set.length : n.stems.length;
  for (const k of Object.keys(gCache)) delete gCache[k];
  calcNorm();
}

function gathered(by) {
  if (gCache[by]) return gCache[by];
  const out = new Map();
  const sim = fams.filter((fm) => fm.all.length).map((fm) => {
    const c = [d3.mean(fm.all, (n) => nodePos(n, by)[0]), d3.mean(fm.all, (n) => nodePos(n, by)[1])];
    return { fm, x: c[0], y: c[1], tx: c[0], ty: c[1] };
  });
  const s = d3.forceSimulation(sim)
    .force("x", d3.forceX((d) => d.tx).strength(0.09))
    .force("y", d3.forceY((d) => d.ty).strength(0.09))
    .force("c", d3.forceCollide((d) => d.fm.r + 0.005).strength(0.85).iterations(3))
    .stop();
  for (let i = 0; i < 320; i++) s.tick();
  for (const d of sim) for (const n of d.fm.all) out.set(n.id, [d.x + n.local[0], d.y + n.local[1]]);
  for (const n of nodes) if (!n.fam) out.set(n.id, nodePos(n, by));
  return (gCache[by] = out);
}

function spread(by) {
  return new Map(nodes.map((n) => [n.id, nodePos(n, by)]));
}

function retarget(animate = true) {
  const tg = store.ui.layout === "gathered" ? gathered(store.ui.mapBy) : spread(store.ui.mapBy);
  for (const n of nodes) {
    const to = tg.get(n.id) || [0.5, 0.5];
    n.from = animate && n.x != null ? [n.x, n.y] : to;
    n.to = to;
  }
  anim = { t0: performance.now(), dur: animate ? ANIM : 0 };
}

function calcNorm() {
  famNorm = new Map();
  const s = store.ui.search;
  if (!s) return;
  for (const [id, v] of Object.entries(s.norm || {})) {
    const fid = dotOf.get(id)?.fam?.id ?? id;
    if (v > (famNorm.get(fid) ?? 0)) famNorm.set(fid, v);
  }
}

// ---------- per frame ----------
function project(now) {
  const k = anim.dur ? ease(clamp((now - anim.t0) / anim.dur, 0, 1)) : 1;
  const sel = store.ui.selected, cmp = store.ui.compare;
  const active = new Set([sel, cmp?.a, cmp?.b].filter(Boolean));
  const s = store.ui.search;
  const isle = islands.focused();
  const inIsle = isle ? new Set(isle.members.map((id) => dotOf.get(id)).filter(Boolean)) : null;
  for (const n of nodes) {
    n.x = n.from[0] + (n.to[0] - n.from[0]) * k;
    n.y = n.from[1] + (n.to[1] - n.from[1]) * k;
    n.sx = T.applyX(OX + n.x * S); n.sy = T.applyY(OY + n.y * S);
    const fid = n.fam?.id ?? n.id;
    n.norm = s ? famNorm.get(fid) ?? 0 : 0;
    let a = 1;
    if (s) a *= 0.2 + 0.8 * n.norm;
    if (active.size && !active.has(fid)) a *= s ? 0.45 : 0.14; // a search stays readable under a selection
    if (inIsle && !inIsle.has(n)) a *= 0.3;
    n.a = Math.max(0.05, a);
  }
  for (const fm of fams) {
    if (!fm.all.length) continue;
    fm.cx = d3.mean(fm.all, (n) => n.sx); fm.cy = d3.mean(fm.all, (n) => n.sy);
    fm.sr = d3.max(fm.all, (n) => Math.hypot(n.sx - fm.cx, n.sy - fm.cy)) + 6;
  }
}

function listenPoint() {
  if (frozen) return { x: T.applyX(frozen.wx), y: T.applyY(frozen.wy) };
  return mouse.inside ? mouse : null;
}

function text(s, x, y, col, font = `12.5px ${FONT}`, alpha = 1) {
  g.globalAlpha = alpha;
  g.font = font;
  g.lineWidth = 3.5; g.strokeStyle = "rgba(2,11,17,0.9)"; g.lineJoin = "round";
  g.strokeText(s, x, y);
  g.fillStyle = col; g.fillText(s, x, y);
  g.globalAlpha = 1;
}

function drawChart() {
  const cx = T.applyX(OX + S / 2), cy = T.applyY(OY + S / 2);
  g.strokeStyle = "rgba(120,210,230,0.07)"; g.lineWidth = 1;
  for (let i = 1; i <= 5; i++) { g.beginPath(); g.arc(cx, cy, S * 0.15 * i * T.k, 0, Math.PI * 2); g.stroke(); }
  g.beginPath();
  for (let a = 0; a < 12; a++) {
    const t = (a / 12) * Math.PI * 2;
    g.moveTo(cx + Math.cos(t) * S * 0.15 * T.k, cy + Math.sin(t) * S * 0.15 * T.k);
    g.lineTo(cx + Math.cos(t) * S * 0.75 * T.k, cy + Math.sin(t) * S * 0.75 * T.k);
  }
  g.stroke();
}

// islands: a soft padded outline around their dots, the union of a disc per dot (drawn off-screen so overlaps
// don't stack), so a hand-drawn group reads as one blob and a frozen search as a scatter of small ones
const isleCv = document.createElement("canvas"), ig = isleCv.getContext("2d");
function blobs(pts, r) {
  ig.beginPath();
  for (const [x, y] of pts) { ig.moveTo(x + r, y); ig.arc(x, y, r, 0, Math.PI * 2); }
  ig.fill();
}
function drawIslands() {
  const foc = islands.focused(), r = 13 + 5 * Math.log2(1 + T.k);
  for (const isl of store.state.islands || []) {
    const pts = [...new Set(isl.members.map((id) => dotOf.get(id)).filter(Boolean))].map((n) => [n.sx, n.sy]);
    if (!pts.length) continue;
    const on = foc?.id === isl.id;
    ig.setTransform(dpr, 0, 0, dpr, 0, 0);
    ig.clearRect(0, 0, W, H);
    ig.fillStyle = isl.col;
    ig.globalCompositeOperation = "source-over"; blobs(pts, r);
    ig.globalCompositeOperation = "destination-out"; blobs(pts, r - 1.6);   // leaves the rim
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalAlpha = on ? 0.9 : foc ? 0.15 : 0.5; g.drawImage(isleCv, 0, 0);
    ig.globalCompositeOperation = "source-over"; ig.clearRect(0, 0, W, H); blobs(pts, r);
    g.globalAlpha = on ? 0.2 : foc ? 0.04 : 0.09; g.drawImage(isleCv, 0, 0);
    g.restore();
    const top = pts.reduce((a, b) => (b[1] < a[1] ? b : a));
    text(isl.name, top[0] - 10, top[1] - r - 6, isl.col, `600 13px ${FONT}`, on ? 1 : foc ? 0.35 : 0.85);
  }
}

// each family as a thin line through its versions, oldest → newest
function drawLines() {
  const sel = store.ui.selected, cmp = store.ui.compare;
  for (const fm of fams) {
    if (fm.rungs.length < 2) continue;
    const hot = fm.id === sel || fm.id === cmp?.a || fm.id === cmp?.b;
    const a = fm.rungs[0].a;
    g.globalAlpha = hot ? 0.9 : Math.min(0.5, a * 0.42);
    g.strokeStyle = hot ? "#5cf2c8" : "#8fd3e2";
    g.lineWidth = hot ? 1.8 : 1;
    g.beginPath();
    fm.rungs.forEach((n, i) => (i ? g.lineTo(n.sx, n.sy) : g.moveTo(n.sx, n.sy)));
    g.stroke();
    if (hot) { // small arrowheads so the direction reads
      for (let i = 1; i < fm.rungs.length; i++) {
        const p = fm.rungs[i - 1], q = fm.rungs[i];
        const d = Math.hypot(q.sx - p.sx, q.sy - p.sy);
        if (d < 14) continue;
        const t = Math.atan2(q.sy - p.sy, q.sx - p.sx), mx = (p.sx + q.sx) / 2, my = (p.sy + q.sy) / 2;
        g.fillStyle = "#5cf2c8";
        g.beginPath();
        g.moveTo(mx + Math.cos(t) * 4, my + Math.sin(t) * 4);
        g.lineTo(mx + Math.cos(t + 2.5) * 4, my + Math.sin(t + 2.5) * 4);
        g.lineTo(mx + Math.cos(t - 2.5) * 4, my + Math.sin(t - 2.5) * 4);
        g.closePath(); g.fill();
      }
    }
  }
  g.globalAlpha = 1;
}

// weaker possible connections (0.15–0.5) from the selected family, dashed
function drawMaybe() {
  const F = store.famById.get(store.ui.selected);
  if (!F?.maybe?.length) return;
  g.setLineDash([4, 5]);
  for (const m of F.maybe) {
    const a = dotOf.get(m.from), b = dotOf.get(m.to);
    if (!a || !b || a === b) continue;
    g.strokeStyle = `rgba(255,180,84,${0.35 + 0.6 * m.conf})`; g.lineWidth = 1.2;
    g.beginPath(); g.moveTo(a.sx, a.sy); g.lineTo(b.sx, b.sy); g.stroke();
    g.setLineDash([]);
    g.strokeStyle = "#ffb454"; g.lineWidth = 1.2;
    g.beginPath(); g.arc(b.sx, b.sy, dotR(b) + 4, 0, Math.PI * 2); g.stroke();
    g.setLineDash([4, 5]);
    const bt = b.fam?.F.title || label(b.f);
    text(`${bt.length > 26 ? bt.slice(0, 25) + "…" : bt} · ${m.conf.toFixed(2)}`, b.sx + dotR(b) + 7, b.sy + 4, "#ffcf8f", `11.5px ${FONT}`, 0.9);
  }
  g.setLineDash([]);
}

// a pair from the "same song?" queue: both lit, a dashed bridge between them
function drawCompare() {
  const c = store.ui.compare;
  if (!c) return;
  const A = famOf.get(c.a), B = famOf.get(c.b);
  if (!A?.all.length || !B?.all.length) return;
  g.setLineDash([6, 6]); g.strokeStyle = "rgba(92,242,200,0.75)"; g.lineWidth = 1.5;
  g.beginPath(); g.moveTo(A.cx, A.cy); g.lineTo(B.cx, B.cy); g.stroke(); g.setLineDash([]);
  for (const fm of [A, B]) {
    g.strokeStyle = "rgba(92,242,200,0.5)"; g.lineWidth = 1;
    g.beginPath(); g.arc(fm.cx, fm.cy, fm.sr + 8, 0, Math.PI * 2); g.stroke();
  }
  text("same song?", (A.cx + B.cx) / 2 + 6, (A.cy + B.cy) / 2 - 6, "#a8f7e0", `11px ${MONO}`, 0.9);
}

function drawLandmarks(now) {
  if (!landmarks.length) return;
  text("SHOEBOXES", landmarks[0].sx - 30, landmarks[0].sy - 56, "#7c9ba5", `11px ${MONO}`, 0.8);
  for (const l of landmarks) {
    const { sx: x, sy: y } = l;
    const hot = drag && hoverLm === l, lit = drag || hoverLm === l;
    g.strokeStyle = "rgba(255,226,140,0.22)"; g.lineWidth = 1;
    for (const n of nodes) if (n.f.boxes?.includes(l.box.name)) { g.beginPath(); g.moveTo(x, y - 14); g.lineTo(n.sx, n.sy); g.stroke(); }
    const a = ((now / 2600 + y * 0.01) % (Math.PI * 2)) * 2;
    const grad = g.createRadialGradient(x, y - 14, 2, x, y - 14, lit ? 90 : 60);
    grad.addColorStop(0, `rgba(255,226,140,${lit ? 0.55 : 0.32})`); grad.addColorStop(1, "rgba(255,226,140,0)");
    g.fillStyle = grad;
    g.beginPath(); g.moveTo(x, y - 14); g.arc(x, y - 14, lit ? 90 : 60, a - 0.28, a + 0.28); g.closePath(); g.fill();
    g.fillStyle = "#cfe0e4";
    g.beginPath(); g.moveTo(x - 5, y + 6); g.lineTo(x - 3, y - 10); g.lineTo(x + 3, y - 10); g.lineTo(x + 5, y + 6); g.closePath(); g.fill();
    g.fillStyle = "#ffe28c"; g.beginPath(); g.arc(x, y - 14, 3.5, 0, Math.PI * 2); g.fill();
    if (hot) { g.strokeStyle = "#ffe28c"; g.lineWidth = 2; g.beginPath(); g.arc(x, y - 4, 24, 0, Math.PI * 2); g.stroke(); }
    const title = l.box.title.length > 16 ? l.box.title.slice(0, 15) + "…" : l.box.title;
    text(title, x - 30, y + 22, "#ffe9b0", `600 12px ${FONT}`);
    text(`${l.box.name.slice(0, 4)} · ${l.box.stage || "?"}`, x - 30, y + 36, "#a9927a", `11px ${MONO}`);
  }
}

function dotR(n) {
  let r = (n.kind === "set" ? 3.9 : 3.6) * (0.85 + 0.3 * Math.log2(1 + T.k));
  if (n.norm) r *= 1 + 0.9 * n.norm ** 2;
  return r;
}

function drawDots(now) {
  const voiced = new Map((voices || []).filter((v) => v.id).map((v) => [v.id, v.level]));
  const pc = player.current(), playing = pc?.id ? dotOf.get(pc.id) : null;
  const sel = store.ui.selected, focus = store.ui.focus && dotOf.get(store.ui.focus);
  const vis = (n) => n.sx > -30 && n.sy > -30 && n.sx < W + 30 && n.sy < H + 30;
  // search glow: lit families shine by their norm score
  if (store.ui.search) for (const n of nodes) {
    if (n.norm < 0.25 || !vis(n)) continue;
    const r = 8 + 18 * n.norm, grd = g.createRadialGradient(n.sx, n.sy, 0, n.sx, n.sy, r);
    grd.addColorStop(0, `rgba(92,242,200,${0.42 * n.norm ** 2 * n.a})`); grd.addColorStop(1, "rgba(92,242,200,0)");
    g.fillStyle = grd; g.beginPath(); g.arc(n.sx, n.sy, r, 0, Math.PI * 2); g.fill();
  }
  for (const n of nodes) {
    if (!vis(n)) continue;
    const r = dotR(n), col = yearCol(n.f.year);
    if (voiced.has(n.id) || n === playing) {
      g.fillStyle = col; g.globalAlpha = 0.18 + 0.3 * (voiced.get(n.id) ?? 1);
      g.beginPath(); g.arc(n.sx, n.sy, r + 7 + 3 * Math.sin(now / 160), 0, Math.PI * 2); g.fill();
    }
    g.globalAlpha = n.a;
    if (n.kind === "set") { // a song that is only stems: hollow
      g.fillStyle = col; g.globalAlpha = n.a * 0.16; g.beginPath(); g.arc(n.sx, n.sy, r, 0, Math.PI * 2); g.fill();
      g.globalAlpha = n.a; g.strokeStyle = col; g.lineWidth = 1.6; g.stroke();
    } else {
      g.fillStyle = col; g.beginPath(); g.arc(n.sx, n.sy, r, 0, Math.PI * 2); g.fill();
    }
    const boxed = n.f.boxes?.length;
    if (boxed) {
      g.strokeStyle = "#ffe28c"; g.lineWidth = 1.2;
      g.beginPath(); g.arc(n.sx, n.sy, r + 3, 0, Math.PI * 2); g.stroke();
    }
    if (n.nStems) stemTicks(n.sx, n.sy, r + (boxed ? 4.8 : 1.9), n.nStems, col, n.a);
  }
  g.globalAlpha = 1;
  if (focus) { // outside the stem ticks, so they still show
    const out = focus.nStems ? (focus.f.boxes?.length ? 10 : 7.5) : 5;
    g.strokeStyle = "#ffffff"; g.lineWidth = 1.6; g.beginPath(); g.arc(focus.sx, focus.sy, dotR(focus) + out, 0, Math.PI * 2); g.stroke();
  }
  if (sel && famOf.get(sel)) { // the selected family's versions, numbered oldest → newest
    famOf.get(sel).rungs.forEach((n, i) => text(String(i + 1), n.sx + dotR(n) + 3, n.sy - 4, "#a8f7e0", `10.5px ${MONO}`, 0.95));
  }
  drawLabels(voiced, playing, pc);
}

// "this has stems": a few short ticks around the dot (3 to 8, more for more stems)
function stemTicks(x, y, r0, count, col, a) {
  const k = clamp(count, 3, 8), len = 2.6;
  g.globalAlpha = 0.85 * a; g.strokeStyle = col; g.lineWidth = 1.1;
  g.beginPath();
  for (let j = 0; j < k; j++) {
    const t = -Math.PI / 2 + (j / k) * Math.PI * 2;
    g.moveTo(x + Math.cos(t) * r0, y + Math.sin(t) * r0);
    g.lineTo(x + Math.cos(t) * (r0 + len), y + Math.sin(t) * (r0 + len));
  }
  g.stroke();
  g.globalAlpha = 1;
}

function famTitle(n) { return n.fam ? n.fam.F.title : label(n.f); }
// what a dot is called: a stems-only song by its title, anything else by its file
const dotName = (n) => (n.kind === "set" ? famTitle(n) : label(n.f));

function drawLabels(voiced, playing, pc) {
  const labelled = new Set();
  // f: the file to name, when it isn't the dot's own (a stem playing is shown on the dot it lives on)
  const put = (n, col, font, alpha = 1, f = n.f) => {
    if (!n || labelled.has(n.id)) return;
    labelled.add(n.id);
    const x = n.sx + dotR(n) + 6, fm = n.fam;
    let main = dotName(n), sub;
    if (f !== n.f) {
      main = label(f);
      sub = n.kind === "set" ? `one of ${n.nStems} stems of ${famTitle(n)}` : `stem of ${label(n.f)}`;
    } else if (n.kind === "set") {
      sub = `${n.nStems} stems, no mix · plays ${label(n.f)}`;
    } else {
      const ri = fm && fm.rungs.length > 1 ? ` · v${n.idx + 1}/${fm.rungs.length} of ${fm.F.title}` : "";
      sub = `${n.f.date}${ri}${n.nStems ? ` · ${n.nStems} stem${n.nStems === 1 ? "" : "s"}` : ""}`;
    }
    text(main, x, n.sy - 5, col, font, alpha);
    text(sub, x, n.sy + 9, "#7c9ba5", `10.5px ${MONO}`, alpha * 0.9);
  };
  if (playing) put(playing, "#ffffff", `600 13px ${FONT}`, 1, store.byId.get(pc.id) || playing.f);
  if (!playing) for (const id of voiced.keys()) labelled.add(id); // listed beside the listening ring instead
  const peek = peekId && dotOf.get(peekId);
  if (peek) put(peek, "#5cf2c8", `600 12.5px ${FONT}`);
  if (hover) put(hover, "#ffffff", `12.5px ${FONT}`);
  const focus = store.ui.focus && dotOf.get(store.ui.focus);
  if (focus && (!playing || Math.hypot(playing.sx - focus.sx, playing.sy - focus.sy) > 60)) put(focus, "#e8fbff", `12.5px ${FONT}`, 0.9);
  const sel = store.ui.selected, cmp = store.ui.compare, gatheredNow = store.ui.layout === "gathered";
  // family names beside their clusters: the big ones always, the rest as you zoom in
  const active = new Set([sel, cmp?.a, cmp?.b].filter(Boolean));
  for (const fm of fams) {
    if (!fm.all.length || fm.cx < stage.x0 - 40 || fm.cx > W || (fm.all.length === 1 && labelled.has(fm.all[0].id))) continue;
    const big = fm.rungs.length >= 4 || fm.all.length >= 8 || fm.all[0]?.kind === "set";
    const show = active.has(fm.id) || (!active.size && (big || (fm.rungs.length >= 2 && T.k > 1.7) || T.k > 3.2));
    if (!show) continue;
    const top = gatheredNow ? [fm.cx, fm.cy - fm.sr - 6] : [fm.rungs.at(-1)?.sx ?? fm.cx, (fm.rungs.at(-1)?.sy ?? fm.cy) - 12];
    const t = fm.F.title.length > 28 ? fm.F.title.slice(0, 27) + "…" : fm.F.title;
    g.textAlign = "center";
    text(t, top[0], top[1], active.has(fm.id) ? "#e8fbff" : "#9fc0c8", active.has(fm.id) ? `600 12.5px ${FONT}` : `11.5px ${FONT}`,
      active.has(fm.id) ? 1 : store.ui.search ? 0.25 + 0.6 * (famNorm.get(fm.id) ?? 0) : 0.6);
    g.textAlign = "left";
  }
}

function drawListening(now) {
  if (!voices || player.current()?.playing || folderMissing() || store.ui.view !== "map") return;
  const lp = listenPoint();
  if (!lp || drag || lasso) return;
  g.strokeStyle = "rgba(92,242,200,0.35)"; g.lineWidth = 1; g.setLineDash([3, 5]);
  g.beginPath(); g.arc(lp.x, lp.y, R, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
  for (let i = 0; i < 2; i++) {
    const p = (now / 1700 + i / 2) % 1;
    g.strokeStyle = `rgba(92,242,200,${0.45 * (1 - p)})`;
    g.beginPath(); g.arc(lp.x, lp.y, p * R, 0, Math.PI * 2); g.stroke();
  }
  for (const v of voices) {
    const n = v.id && dotOf.get(v.id);
    if (!n) continue;
    g.strokeStyle = `rgba(92,242,200,${0.15 + 0.7 * v.level})`; g.lineWidth = 1 + 2 * v.level;
    g.beginPath(); g.moveTo(lp.x, lp.y); g.lineTo(n.sx, n.sy); g.stroke();
  }
  g.fillStyle = frozen ? "#ffb454" : "#5cf2c8";
  g.beginPath(); g.arc(lp.x, lp.y, 3, 0, Math.PI * 2); g.fill();
  // what you're hearing, listed beside the ring (labels on the dots would pile up)
  const heard = voices.filter((v) => v.id && dotOf.get(v.id)).sort((a, b) => b.level - a.level);
  const flip = lp.x + R + 250 > stage.x1;
  const bx = flip ? lp.x - R - 14 : lp.x + R + 14;
  heard.forEach((v, i) => {
    const n = dotOf.get(v.id), f = n.f, y = lp.y - 22 + i * 34, a = 0.5 + 0.5 * Math.min(1, v.level * 1.6);
    g.strokeStyle = `rgba(92,242,200,${0.25 * a})`; g.lineWidth = 1;
    g.beginPath(); g.moveTo(n.sx, n.sy); g.lineTo(bx, y - 4); g.stroke();
    g.textAlign = flip ? "right" : "left";
    text(dotName(n), bx, y, yearCol(f.year), `600 13px ${FONT}`, a);
    const fam = n.fam && n.fam.all.length > 1 ? ` · ${n.fam.F.title.slice(0, 22)}` : "";
    text(`${f.year} · ${bpmOf(f) ?? "–"} bpm · ${keyOf(f) ?? "–"}${n.kind === "set" ? ` · ${n.nStems} stems` : n.nStems ? " · has stems" : ""}${fam} · ${v.pan < -0.2 ? "L" : v.pan > 0.2 ? "R" : "C"}`,
      bx, y + 14, "#8fb0b8", `11px ${MONO}`, a);
    g.textAlign = "left";
  });
  if (frozen) text("FROZEN · F to release", lp.x + 8, lp.y + R + 16, "#ffb454", `11px ${MONO}`);
  if (muted) text("HOVER MUTED · M", lp.x + 8, lp.y - R - 8, "#ffb454", `11px ${MONO}`);
}

function drawGestures() {
  const poly = lasso || pendingLasso;
  if (poly) {
    g.strokeStyle = "#c79bff"; g.fillStyle = "rgba(199,155,255,0.10)"; g.lineWidth = 1.5; g.setLineDash([5, 4]);
    g.beginPath(); poly.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.closePath();
    g.fill(); g.stroke(); g.setLineDash([]);
  }
  if (drag) {
    const n = drag.n, t = drag.target;
    g.strokeStyle = "rgba(255,226,140,0.5)"; g.setLineDash([2, 4]); g.lineWidth = 1;
    g.beginPath(); g.moveTo(n.sx, n.sy); g.lineTo(mouse.x, mouse.y); g.stroke(); g.setLineDash([]);
    if (t?.kind === "join") {
      g.strokeStyle = "#5cf2c8"; g.lineWidth = 2;
      g.beginPath(); g.arc(t.o.sx, t.o.sy, dotR(t.o) + 7, 0, Math.PI * 2); g.stroke();
    }
    if (t?.kind === "split" && n.fam) {
      g.strokeStyle = "rgba(255,122,156,0.6)"; g.setLineDash([3, 4]); g.lineWidth = 1;
      g.beginPath(); g.arc(n.fam.cx, n.fam.cy, n.fam.sr + 4, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
    }
    g.fillStyle = yearCol(n.f.year); g.beginPath(); g.arc(mouse.x, mouse.y, 6, 0, Math.PI * 2); g.fill();
    const what = t?.kind === "box" ? [`drop into “${t.l.box.title}”`, "#ffe9b0"]
      : t?.kind === "join" ? [`same song as “${famTitle(t.o)}”?`, "#5cf2c8"]
      : t?.kind === "split" ? [`split off from “${famTitle(n)}”`, "#ff9db5"]
      : [`${dotName(n)}: onto a shoebox, another song, or out of its cluster`, "#9fc0c8"];
    text(what[0], mouse.x + 12, mouse.y - 10, what[1], `12.5px ${FONT}`);
  }
}

// the year colours, and what the hands can do (the deck covers the second line while it's open)
function drawLegend() {
  let x = stage.x0 + 10, y = stage.y0 + 14;
  g.font = `11px ${MONO}`;
  for (const [yr, col] of Object.entries(YEARS)) {
    if (x + 52 > stage.x1) { x = stage.x0 + 10; y += 17; }   // many years: carry on in the next line
    g.fillStyle = col; g.globalAlpha = 0.9;
    g.beginPath(); g.arc(x + 4, y - 4, 3.5, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#7c9ba5"; g.fillText(yr, x + 11, y);
    x += 52;
  }
  g.fillStyle = "#7c9ba5"; g.beginPath(); g.arc(x + 6, y - 4, 3.2, 0, Math.PI * 2); g.fill();
  stemTicks(x + 6, y - 4, 5, 5, "#7c9ba5", 0.9);
  g.fillStyle = "#7c9ba5"; g.globalAlpha = 0.9; g.fillText("has stems", x + 16, y);
  x += 86;
  g.strokeStyle = "#7c9ba5"; g.lineWidth = 1.4;
  g.beginPath(); g.arc(x + 4, y - 4, 3.4, 0, Math.PI * 2); g.stroke();
  g.fillText("only stems", x + 12, y);
  g.globalAlpha = 0.75;
  const long = "hover: hear · click: play · drag a dot onto a shoebox, onto another song, or out of its cluster · shift-drag: island";
  const fits = g.measureText(long).width < stage.x1 - stage.x0 - 20;
  g.fillText(fits ? long : "drag a dot: shoebox / same song / split · shift-drag: island", stage.x0 + 10, H - 20);
  g.globalAlpha = 1;
}

function drawHint() {
  if (player.soundOn()) return;
  const msg = "click anywhere to turn on sound";
  g.font = `12px ${MONO}`;
  const w = g.measureText(msg).width + 24, x = (stage.x0 + stage.x1) / 2 - w / 2, y = stage.y0 + 6;
  g.fillStyle = "rgba(4,20,28,0.9)"; g.strokeStyle = "rgba(92,242,200,0.5)"; g.lineWidth = 1;
  g.beginPath(); g.roundRect(x, y, w, 26, 13); g.fill(); g.stroke();
  g.fillStyle = "#5cf2c8"; g.fillText(msg, x + 12, y + 17);
}

function frame(now) {
  project(now);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  if (store.ui.view === "map") {
    drawChart();
    drawIslands();
    drawLines();
    drawMaybe();
    drawCompare();
    drawLandmarks(now);
    drawDots(now);
    drawListening(now);
    drawGestures();
    drawLegend();
    drawHint();
  }
  if (now - lastVoiceTick > 45) { lastVoiceTick = now; updateVoices(now); }
  requestAnimationFrame(frame);
}

// ---------- hover voices ----------
function startVoices() {
  const { ctx, hover: bus } = player.audio();
  voices = [0, 1, 2].map(() => {
    const el = new Audio();
    el.preload = "auto";
    const src = ctx.createMediaElementSource(el);
    const gain = ctx.createGain(); gain.gain.value = 0;
    const pan = ctx.createStereoPanner();
    src.connect(gain).connect(pan).connect(bus);
    const v = { el, gain, pan, id: null, start: 0, level: 0, timer: null };
    el.addEventListener("ended", () => { if (v.id) { el.currentTime = v.start; el.play().catch(() => {}); } });
    return v;
  });
}
const ctxNow = () => player.audio().ctx.currentTime;
const startAt = (f) => store.ui.search?.best_start?.[f.id] ?? f.busiest ?? 0;

function vLoad(v, f, at) {
  clearTimeout(v.timer);
  const t = ctxNow();
  v.gain.gain.cancelScheduledValues(t); v.gain.gain.setValueAtTime(0, t);
  v.id = f.id; v.start = at; v.level = 0;
  v.el.src = `${audioUrl(f.id)}#t=${at.toFixed(2)}`;
  v.el.play().catch(() => {});
}
function vSet(v, level, pan) {
  const t = ctxNow();
  v.level = level;
  v.gain.gain.setTargetAtTime(level, t, 0.06);
  v.pan.pan.setTargetAtTime(pan, t, 0.05);
}
function vRelease(v) {
  if (!v.id) return;
  v.id = null; v.level = 0;
  v.gain.gain.setTargetAtTime(0, ctxNow(), 0.04);
  clearTimeout(v.timer);
  v.timer = setTimeout(() => { if (!v.id) v.el.pause(); }, 250);
}
function silenceAll() { for (const v of voices || []) { vRelease(v); v.el.pause(); } dwell.clear(); }

function updateVoices(now) {
  if (!voices) return;
  const lp = listenPoint();
  let cands = [];
  const quiet = player.current()?.playing || store.ui.view !== "map" || drag || lasso || modalOpen() || folderMissing() || !player.soundOn();
  if (lp && !quiet) {
    for (const n of nodes) {
      if (n.a < 0.1) continue;
      const d = Math.hypot(n.sx - lp.x, n.sy - lp.y);
      if (d < R) cands.push([n, d]);
    }
    cands.sort((a, b) => a[1] - b[1]);
    cands = cands.slice(0, 3);
  }
  const want = new Set(cands.map((c) => c[0].id));
  for (const id of [...dwell.keys()]) if (!want.has(id)) dwell.delete(id);
  for (const v of voices) if (v.id && !want.has(v.id)) vRelease(v);
  for (const [n, d] of cands) {
    let v = voices.find((x) => x.id === n.id);
    if (!v) {
      if (!dwell.has(n.id)) dwell.set(n.id, now);
      if (now - dwell.get(n.id) < DWELL) continue;
      v = voices.find((x) => !x.id);
      if (!v) continue;
      vLoad(v, n.f, startAt(n.f));
    }
    const near = 1 - d / R;
    vSet(v, 0.8 * near * near * Math.max(0.35, n.a) * player.levelFix(n.f), clamp((n.sx - lp.x) / R, -1, 1));
  }
}

// ---------- the shoebox drop sheet ----------
let dropping = null, dropWriter = null;   // {box, f} on the sheet; its preview and write (writes.js)
export function confirmDrop(box, f) {
  silenceAll();
  dropping = { box, f };
  $("#m-dmTitle").textContent = `Drop into “${box.title}” (${box.name})`;
  $("#m-dmWhy").value = "";
  $("#m-dmWhy").placeholder = `bounce from ${f.date}`;
  $("#m-dmCancel").textContent = "cancel";
  $("#m-drop").classList.add("on");
  setTimeout(() => $("#m-dmWhy").focus(), 30);
  dropWriter.open();
}
function closeDrop() { if (dropWriter.close()) $("#m-drop").classList.remove("on"); }

function wireDrop() {
  dropWriter = writer({
    sheet: $("#m-drop"), go: $("#m-dmOk"), cancel: $("#m-dmCancel"), pre: $("#m-dmLine"), note: $("#m-dmNote"),
    ask: () => ({ do: "drop", box: dropping.box.name, file_id: dropping.f.id, why: $("#m-dmWhy").value.trim() }),
    text: (r) => { $("#m-dmSection").textContent = r.writes[0].section; return r.writes.map((w) => w.line).join("\n"); },
    done(r) {
      closeDrop();
      toast(r.written.length ? `Appended to ${r.box}` : `Already in ${r.box}, nothing changed`);
      reloadBoxes();
    },
    after: reloadBoxes,
  });
  $("#m-dmCancel").onclick = closeDrop;
  $("#m-dmWhy").addEventListener("input", () => dropWriter.edit(200));
  $("#m-dmWhy").addEventListener("keydown", (e) => {
    if (e.key === "Enter") dropWriter.write();   // does nothing until the lines for this note are showing
    if (e.key === "Escape") closeDrop();
    e.stopPropagation();
  });
}

// a small yes/no sheet for join and split
function confirmSheet(title, body, okText, ok) {
  silenceAll();
  $("#m-cfTitle").textContent = title;
  $("#m-cfBody").innerHTML = body;
  $("#m-cfOk").textContent = okText;
  $("#m-confirm").classList.add("on");
  setTimeout(() => $("#m-cfOk").focus(), 30);
  const close = () => $("#m-confirm").classList.remove("on");
  $("#m-cfCancel").onclick = close;
  $("#m-cfOk").onclick = async () => { close(); await ok(); };
}

function errText(e) {
  const m = String(e?.message || e).match(/"error":\s*"([^"]+)"/);
  return m ? m[1] : String(e?.message || e);
}

const files = (k = 1) => `${k} file${k === 1 ? "" : "s"}`;
function confirmJoin(n, o) {
  const A = n.fam?.F, B = o.fam?.F;
  confirmSheet(`Same song? ${A?.title || label(n.f)} + ${B?.title || label(o.f)}`,
    `<p>Join <b>${esc(dotName(n))}</b> (${esc(A?.title || "")}, ${files(A?.n_files)}) and <b>${esc(dotName(o))}</b>
      (${esc(B?.title || "")}, ${files(B?.n_files)}) into one song, with a confirmed link between these two bounces.</p>
     <p class="dim">Only the decision is saved, in data/decisions.json. No file is renamed or moved.</p>`,
    "same song", async () => {
      try {
        await api.post("join", { a: n.id, b: o.id });
        await reloadFamilies();
        toast(`Joined: ${A?.title || label(n.f)} + ${B?.title || label(o.f)}`);
      } catch (e) { toast(`Couldn't join: ${errText(e)}`, true); }
    });
}

// a version splits off with its mp3/wav copies and its stems
const splitIds = (n) => [...n.ids, ...n.stems];
function confirmSplit(n) {
  const F = n.fam.F, ids = splitIds(n);
  confirmSheet(`Split ${dotName(n)} off from ${F.title}?`,
    `<p><b>${esc(dotName(n))}</b>${ids.length > 1 ? ` (with its ${ids.length - 1} copies and stems)` : ""} becomes its own song.
      Every link between ${ids.length > 1 ? "these files" : "it"} and the rest of <b>${esc(F.title)}</b> is rejected.</p>
     <p class="dim">Only the decision is saved, in data/decisions.json. No file is renamed or moved.</p>`,
    "split off", async () => {
      try {
        await api.post("split", { ids });
        await reloadFamilies();
        toast(`Split ${dotName(n)} off from ${F.title}`);
      } catch (e) { toast(`Couldn't split: ${errText(e)}`, true); }
    });
}

// ---------- shoebox card ----------
function showBoxCard(l, x, y) {
  const b = l.box, card = $("#m-boxcard");
  card.innerHTML = `<div class="lbl">${esc(b.name)} · ${esc(b.stage || "")}</div>` +
    `<div class="m-feel">${esc(b.feeling || "(no feeling line yet)")}</div>` +
    `<div class="row">${b.feeling ? `<button id="m-bcListen">listen for this feeling</button>` : ""}` +
    `<a href="${esc(b.obsidian)}">open lid in Obsidian</a></div>` +
    `<div class="hint">Drag a dot onto the lighthouse to drop it in.</div>`;
  card.style.left = clamp(x, 8, W - 316) + "px"; card.style.top = clamp(y, 8, H - 200) + "px";
  card.style.display = "block";
  const btn = $("#m-bcListen");
  if (btn) btn.onclick = () => { card.style.display = "none"; search.searchText(b.feeling.slice(0, 300)); };
}
const hideBoxCard = () => ($("#m-boxcard").style.display = "none");

// ---------- camera ----------
// fit world points (0..1 map coordinates) into the stage
function fitMap(pts, maxK = 6) {
  if (!pts.length) return;
  const xs = pts.map((p) => OX + p[0] * S), ys = pts.map((p) => OY + p[1] * S);
  const x0 = d3.min(xs), x1 = d3.max(xs), y0 = d3.min(ys), y1 = d3.max(ys);
  const pad = 70, sw = stage.x1 - stage.x0 - 120 - 2 * pad, sh = stage.y1 - stage.y0 - 2 * pad;
  const k = clamp(Math.min(sw / Math.max(1, x1 - x0), sh / Math.max(1, y1 - y0)), 0.6, maxK);
  const cx = stage.x0 + (stage.x1 - stage.x0 - 120) / 2, cy = (stage.y0 + stage.y1) / 2;
  const t = d3.zoomIdentity.translate(cx - k * (x0 + x1) / 2, cy - k * (y0 + y1) / 2).scale(k);
  d3.select(cv).transition().duration(650).call(zoom.transform, t);
}
const targetsOf = (ns) => ns.map((n) => n.to || [n.x, n.y]);
export function fitIds(ids, maxK) {
  const ns = [...new Set(ids.map((id) => dotOf.get(id)).filter(Boolean))];
  fitMap(targetsOf(ns), maxK);
}
// a family picked elsewhere (list, timeline, keys) whose cluster is too small to read: zoom in on it.
// Picked on the map itself: only pan, so the map doesn't jump under the cursor.
let fromMap = false;
function ensureReadable(ns) {
  if (fromMap || ns.length < 2) return ensureVisible(ns);
  const pts = targetsOf(ns).map((p) => [OX + p[0] * S, OY + p[1] * S]);
  const ext = Math.max(d3.max(pts, (p) => p[0]) - d3.min(pts, (p) => p[0]), d3.max(pts, (p) => p[1]) - d3.min(pts, (p) => p[1]), 1);
  if (ext * T.k >= 90) return ensureVisible(ns);
  const k = clamp(220 / ext, T.k, 8);
  const mx = d3.mean(pts, (p) => p[0]), my = d3.mean(pts, (p) => p[1]);
  const cx = stage.x0 + (stage.x1 - stage.x0 - 120) / 2, cy = (stage.y0 + stage.y1) / 2;
  d3.select(cv).transition().duration(600).call(zoom.transform, d3.zoomIdentity.translate(cx - k * mx, cy - k * my).scale(k));
}
// pan (not zoom) so a family or a dot is on screen
function ensureVisible(ns) {
  if (!ns.length) return;
  const pts = targetsOf(ns).map((p) => [T.applyX(OX + p[0] * S), T.applyY(OY + p[1] * S)]);
  const inside = pts.every(([x, y]) => x > stage.x0 + 20 && x < stage.x1 - 120 && y > stage.y0 + 20 && y < stage.y1 - 20);
  if (inside) return;
  const mx = d3.mean(pts, (p) => p[0]), my = d3.mean(pts, (p) => p[1]);
  const cx = stage.x0 + (stage.x1 - stage.x0 - 120) / 2, cy = (stage.y0 + stage.y1) / 2;
  d3.select(cv).transition().duration(500).call(zoom.translateBy, (cx - mx) / T.k, (cy - my) / T.k);
}
export function resetView() { d3.select(cv).transition().duration(500).call(zoom.transform, d3.zoomIdentity); }
export function peek(id) { peekId = id || null; }

// ---------- pointer ----------
function dotAt(x, y, rad = 9, ok = null) {
  let best = null, bd = rad;
  for (const n of nodes) {
    if (n.a < 0.05 || (ok && !ok(n))) continue;
    const d = Math.hypot(n.sx - x, n.sy - y);
    if (d < bd) { bd = d; best = n; }
  }
  return best;
}
const lmAt = (x, y) => landmarks.find((l) => Math.hypot(l.sx - x, l.sy - (y + 4)) < 26) || null;

function canSplit(n) {
  if (!n.fam) return false;
  const mine = new Set(splitIds(n));
  return n.fam.all.some((m) => !mine.has(m.id));
}
function dropTarget(x, y, n) {
  const l = lmAt(x, y);
  if (l) return { kind: "box", l };
  const o = dotAt(x, y, 12, (m) => m.fam !== n.fam);
  if (o && o.fam) return { kind: "join", o };
  if (canSplit(n)) {
    const mine = new Set(splitIds(n));
    let near = Infinity;
    for (const m of n.fam.all) if (!mine.has(m.id)) near = Math.min(near, Math.hypot(m.sx - x, m.sy - y));
    if (near >= SPLIT_PX && !dotAt(x, y, 12)) return { kind: "split" };
  }
  return null;
}

function finishLasso(pt) {
  const poly = lasso;
  lasso = null;
  if (poly.length < 6) return;
  const members = nodes.filter((n) => n.a > 0.1 && d3.polygonContains(poly, [n.sx, n.sy])).map((n) => n.id);
  if (!members.length) return toast("No dots inside that loop");
  pendingLasso = poly;
  islands.askName(pt[0] + 10, pt[1] + 10, "name this island", `island ${(store.state.islands || []).length + 1}`,
    (name) => { pendingLasso = null; islands.addIsland(name, members); },
    () => (pendingLasso = null));
}

const local = (e) => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
const capture = (e) => { try { cv.setPointerCapture(e.pointerId); } catch {} };

function wirePointer() {
  zoom = d3.zoom().scaleExtent([0.5, 16])
    .filter((ev) => store.ui.view === "map" && (ev.type === "wheel" || (!ev.shiftKey && !ev.button && !dotAt(...local(ev)) && !lmAt(...local(ev)))))
    .on("zoom", (ev) => (T = ev.transform));
  d3.select(cv).call(zoom).on("dblclick.zoom", null);

  cv.addEventListener("pointermove", (e) => {
    if (store.ui.view !== "map") return;
    const [x, y] = local(e);
    mouse = { x, y, inside: true };
    if (press && !drag && Math.hypot(x - press.x, y - press.y) > 6) drag = { n: press.n, target: null };
    if (emptyPress && Math.hypot(x - emptyPress.x, y - emptyPress.y) > 4) emptyPress = null;
    if (lasso) lasso.push([x, y]);
    hover = drag ? null : dotAt(x, y);
    hoverLm = lmAt(x, y);
    if (drag) drag.target = dropTarget(x, y, drag.n);
    cv.style.cursor = drag ? "grabbing" : hover || hoverLm ? "pointer" : lasso ? "crosshair" : "crosshair";
  });
  cv.addEventListener("pointerleave", () => { mouse.inside = false; hover = null; });
  cv.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || store.ui.view !== "map") return;
    hideBoxCard();
    if (document.activeElement?.blur && document.activeElement !== document.body) document.activeElement.blur();
    const [x, y] = local(e);
    if (e.shiftKey) { lasso = [[x, y]]; capture(e); return; }
    const n = dotAt(x, y);
    if (n) { press = { n, x, y }; capture(e); return; }
    const l = lmAt(x, y);
    if (l) { showBoxCard(l, x - 330, y - 40); return; }
    emptyPress = { x, y };
  });
  cv.addEventListener("pointerup", (e) => {
    if (store.ui.view !== "map") { press = drag = lasso = emptyPress = null; return; }
    const [x, y] = local(e);
    if (lasso) return finishLasso([x, y]);
    if (emptyPress) { // a click on empty sky lets go of the selection
      emptyPress = null;
      if (store.ui.selected) select(null);
      return;
    }
    if (!press) return;
    const n = press.n;
    press = null;
    if (drag) {
      const t = dropTarget(x, y, n);
      drag = null;
      if (t?.kind === "box") confirmDrop(t.l.box, n.f);
      else if (t?.kind === "join") confirmJoin(n, t.o);
      else if (t?.kind === "split") confirmSplit(n);
      return;
    }
    if (n.fam) { fromMap = true; select(n.fam.id); fromMap = false; }
    focusFile(n.id);
    player.play(n.id, store.ui.search?.best_start?.[n.id]);
  });
}

function wireKeys() {
  addEventListener("keydown", (e) => {
    if (inField(e) || e.metaKey || e.ctrlKey || e.altKey || modalOpen()) return;
    const k = e.key.toLowerCase();
    if (k === " ") {
      e.preventDefault();
      if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
      player.toggle();
    } else if (k === "m") {
      muted = !muted;
      const { ctx, hover: bus } = player.audio();
      bus.gain.setTargetAtTime(muted ? 0 : 1, ctx.currentTime, 0.03);
      toast(muted ? "Hover muted (M)" : "Hover on");
    } else if (k === "f") {
      if (frozen) frozen = null;
      else if (mouse.inside) frozen = { wx: T.invertX(mouse.x), wy: T.invertY(mouse.y) };
    } else if (k === "0") resetView();
    else if (e.key === "Escape") {
      if (player.current()) player.stop();
      else if (frozen) frozen = null;
      if (store.ui.compare) compare(null);
      hideBoxCard();
    }
  });
}

function sheets() {
  document.body.insertAdjacentHTML("beforeend", `
    <div id="m-drop" class="modal"><div class="card">
      <h2 id="m-dmTitle"></h2>
      <div class="dim">This line will be appended under <b id="m-dmSection">In the box</b> in the lid note. Nothing else in the box changes;
        the audio stays where it is and is only linked.</div>
      <pre id="m-dmLine"></pre>
      <p id="m-dmNote" class="w-note" role="status"></p>
      <div class="lbl" style="margin-bottom:4px">why it's here (optional)</div>
      <input id="m-dmWhy" class="m-wide" placeholder="">
      <div class="btns"><button id="m-dmCancel">cancel</button><button id="m-dmOk" class="on">append line</button></div>
    </div></div>
    <div id="m-confirm" class="modal"><div class="card">
      <h2 id="m-cfTitle"></h2><div id="m-cfBody"></div>
      <div class="btns"><button id="m-cfCancel">cancel</button><button id="m-cfOk" class="on">ok</button></div>
    </div></div>
    <div id="m-boxcard" class="panel"></div>`);
  wireDrop();
  addEventListener("keydown", (e) => {
    if (e.key !== "Escape" && e.key !== "Enter") return;
    if ($("#m-confirm").classList.contains("on")) { e.preventDefault(); $(e.key === "Enter" ? "#m-cfOk" : "#m-cfCancel").click(); }
    else if ($("#m-drop").classList.contains("on") && e.key === "Escape") $("#m-dmCancel").click();
  });
}

function linkBoxes() {
  const link = new Map();
  for (const b of store.boxes) for (const p of b.linked_paths || []) link.set(p, [...(link.get(p) || []), b.name]);
  for (const f of store.files) f.boxes = link.get(f.path) || [];
  placeLandmarks();
}

export function init() {
  layoutStage();
  sheets();
  build();
  retarget(false);
  wirePointer();
  wireKeys();
  startVoices();
  linkBoxes();
  on("families", () => { build(); retarget(true); });
  on("layout", () => retarget(true));
  on("mapBy", () => retarget(true));
  on("search", calcNorm);
  on("boxes", linkBoxes);
  on("view", (v) => { if (v !== "map") { silenceAll(); hover = null; } });
  on("select", (id) => { const fm = famOf.get(id); if (fm) ensureReadable(fm.all); });
  on("focus", (id) => { const n = id && dotOf.get(id); if (n) ensureVisible([n]); });
  on("compare", (c) => {
    if (!c) return;
    const ns = [...(famOf.get(c.a)?.all || []), ...(famOf.get(c.b)?.all || [])];
    fitMap(targetsOf(ns), 4);
  });
  addEventListener("resize", layoutStage);
  requestAnimationFrame(frame);
}

// read-only peek for tests: (await import("/map.js")).debug()
export const debug = () => ({
  nodes: nodes.length, fams: fams.length, k: +T.k.toFixed(2), muted, frozen: !!frozen, stage, S, OX, OY,
  voices: voices?.map((v) => ({ id: v.id, level: +v.level.toFixed(3), gain: +v.gain.gain.value.toFixed(3), pan: +v.pan.pan.value.toFixed(2),
    src: v.el.src, paused: v.el.paused, t: +v.el.currentTime.toFixed(1) })),
});
// screen position of a file's dot, for tests
export const where = (id) => { const n = dotOf.get(id); return n && { x: n.sx, y: n.sy, fam: n.fam?.id, kind: n.kind, a: n.a, norm: n.norm, dot: n.id }; };
export const famBox = (id) => { const fm = famOf.get(id); return fm && { cx: fm.cx, cy: fm.cy, r: fm.sr, n: fm.all.length }; };
export const lighthouses = () => landmarks.map((l) => ({ name: l.box.name, x: l.sx, y: l.sy }));
// every drawn dot, for tests: no stem is ever drawn, except a stems-only song's representative (kind "set")
export const dots = () => nodes.map((n) => ({ id: n.id, kind: n.kind, stem: !!n.f.is_stem, nStems: n.nStems, fam: n.fam?.id }));
