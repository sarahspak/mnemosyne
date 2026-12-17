// Sonar: a listening map of every bounce. Hover hears the nearest 2–3 at once; CLAP text search lights up
// matching files and the 10 s window that matches best.
import { api, audioUrl, drawPeaks, bpmOf, keyOf, fmtDur, fmtDate, onPause } from "/shared/bounce.js";

const P = "02-sonar";
const $ = (s) => document.querySelector(s);
const cv = $("#sea"), g = cv.getContext("2d");
const YEARS = { 2019: "#ffb454", 2020: "#4ff0c8", 2021: "#8ab4ff", 2022: "#ff7a9c" };
const yearCol = (y) => YEARS[y] || "#9fb3ba";
const ISLE_COLS = ["#5ad1ff", "#c79bff", "#ffd36b", "#7dffa1", "#ff9d7a", "#ff6bd6"];
const R = 120;            // listening radius, screen px
const DWELL = 110;        // ms a new file must stay in range before a voice switches to it
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
// the file's own name, minus the leading date: keeps versions apart ("btob idea4 112bpm … v3")
const label = (f) => {
  const s = (f.stem || f.name).replace(/^\d{8}[_ -]*/, "").replace(/[_]+/g, " ").replace(/\s+/g, " ").trim();
  return s.length > 46 ? s.slice(0, 45) + "…" : s || f.name;
};

let W = 0, H = 0, dpr = 1, S = 600, OX = 0, OY = 0, bg = null;
let files = [], byId = new Map(), clapNb = null, manifest = null;
let mode = "librosa", modeFrom = "librosa", modeT = 1, modeStart = 0;
let T = d3.zoomIdentity;
let boxes = [], landmarks = [];
let state = { islands: [], folders: [], mode: "clap" };
let search = null, pins = new Set(), unpins = new Set(), lastQ = "";
let era = null, muted = false, frozen = null;
let mouse = { x: 0, y: 0, inside: false };
let audio = null, soloId = null, soloF = null, peaks = null;
let press = null, drag = null, lasso = null, pendingLasso = null, hoverId = null, hoverLm = null, focusIsle = null;
let modalOpen = false, lastVoiceTick = 0;
const dwell = new Map();

// ---------- layout ----------
function layout() {
  dpr = window.devicePixelRatio || 1;
  W = innerWidth; H = innerHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const left = 296, right = W - 388, top = 16, bottom = H - 16, coast = 130;
  S = Math.max(220, Math.min(right - left - coast - 16, bottom - top));
  OX = left + Math.max(0, (right - left - coast - S) / 2);
  OY = top + (bottom - top - S) / 2;
  bg = g.createRadialGradient(OX + S / 2, OY + S / 2, 10, OX + S / 2, OY + S / 2, Math.max(W, H) * 0.75);
  bg.addColorStop(0, "#08283a"); bg.addColorStop(0.55, "#04151f"); bg.addColorStop(1, "#01070b");
  placeLandmarks();
}

function placeLandmarks() {
  // stacked from the top of the coast, so the play deck at the bottom never covers them
  const step = Math.min(96, (S * 0.72) / Math.max(1, boxes.length));
  landmarks = boxes.map((b, i) => ({ box: b, wx: OX + S + 50, wy: OY + 70 + i * step }));
}

function pos01(f, m) {
  return m === "clap" && f.clap ? f.clap : [f.map_x, f.map_y];
}

function project(now) {
  if (modeT < 1) modeT = clamp((now - modeStart) / 900, 0, 1);
  const k = ease(modeT);
  for (const f of files) {
    const a = pos01(f, modeFrom), b = pos01(f, mode);
    f.wx = OX + (a[0] + (b[0] - a[0]) * k) * S;
    f.wy = OY + (a[1] + (b[1] - a[1]) * k) * S;
    f.sx = T.applyX(f.wx); f.sy = T.applyY(f.wy);
    f.hear = era == null ? 1 : Math.max(0.04, 1 - Math.abs(f.t - era) / 0.85);
    f.vis = f.hear * (search ? 0.16 + 0.84 * (search.norm[f.id] ?? 0) : 1);
  }
  for (const l of landmarks) { l.sx = T.applyX(l.wx); l.sy = T.applyY(l.wy); }
}

function listenPoint() {
  if (frozen) return { x: T.applyX(frozen.wx), y: T.applyY(frozen.wy) };
  return mouse.inside ? mouse : null;
}

// ---------- drawing ----------
function text(s, x, y, col, font = "12.5px 'Avenir Next', sans-serif", alpha = 1) {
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
  for (let i = 1; i <= 5; i++) {
    g.beginPath(); g.arc(cx, cy, S * 0.15 * i * T.k, 0, Math.PI * 2); g.stroke();
  }
  g.beginPath();
  for (let a = 0; a < 12; a++) {
    const t = (a / 12) * Math.PI * 2;
    g.moveTo(cx + Math.cos(t) * S * 0.15 * T.k, cy + Math.sin(t) * S * 0.15 * T.k);
    g.lineTo(cx + Math.cos(t) * S * 0.75 * T.k, cy + Math.sin(t) * S * 0.75 * T.k);
  }
  g.stroke();
}

function drawIslands() {
  state.islands.forEach((isl) => {
    const pts = isl.members.map((id) => byId.get(id)).filter((f) => f && f.hear > 0.2).map((f) => [f.sx, f.sy]);
    if (!pts.length) return;
    const hull = (pts.length >= 3 && d3.polygonHull(pts)) || pts;
    const on = focusIsle === isl.id;
    g.save();
    g.lineJoin = "round"; g.lineCap = "round";
    g.globalAlpha = on ? 0.3 : 0.13;
    g.strokeStyle = g.fillStyle = isl.col;
    g.lineWidth = 30;
    g.beginPath();
    hull.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1])));
    if (hull.length === 1) g.lineTo(hull[0][0] + 0.1, hull[0][1]);
    g.closePath(); g.stroke(); if (hull.length >= 3) g.fill();
    g.restore();
    const top = hull.reduce((a, b) => (b[1] < a[1] ? b : a));
    text(isl.name, top[0] - 10, top[1] - 20, isl.col, "600 13px 'Avenir Next', sans-serif", on ? 1 : 0.85);
  });
}

function drawLandmarks(now) {
  if (!landmarks.length) return;
  const x0 = landmarks[0].sx;
  text("HARBOR", x0 - 22, landmarks[0].sy - 52, "#7c9ba5", "11px ui-monospace, monospace", 0.8);
  for (const l of landmarks) {
    const { sx: x, sy: y } = l;
    const hot = drag && hoverLm === l, lit = drag || hoverLm === l;
    // linked bounces: faint lines out to them
    g.strokeStyle = "rgba(255,226,140,0.22)"; g.lineWidth = 1;
    for (const f of files) if (f.boxes?.includes(l.box.name)) { g.beginPath(); g.moveTo(x, y - 14); g.lineTo(f.sx, f.sy); g.stroke(); }
    // sweeping beam
    const a = (now / 2600 + l.wy * 0.01) % (Math.PI * 2) * 2;
    const grad = g.createRadialGradient(x, y - 14, 2, x, y - 14, lit ? 90 : 60);
    grad.addColorStop(0, `rgba(255,226,140,${lit ? 0.55 : 0.32})`); grad.addColorStop(1, "rgba(255,226,140,0)");
    g.fillStyle = grad;
    g.beginPath(); g.moveTo(x, y - 14); g.arc(x, y - 14, lit ? 90 : 60, a - 0.28, a + 0.28); g.closePath(); g.fill();
    // tower
    g.fillStyle = "#cfe0e4";
    g.beginPath(); g.moveTo(x - 5, y + 6); g.lineTo(x - 3, y - 10); g.lineTo(x + 3, y - 10); g.lineTo(x + 5, y + 6); g.closePath(); g.fill();
    g.fillStyle = "#ffe28c"; g.beginPath(); g.arc(x, y - 14, 3.5, 0, Math.PI * 2); g.fill();
    if (hot) { g.strokeStyle = "#ffe28c"; g.lineWidth = 2; g.beginPath(); g.arc(x, y - 4, 24, 0, Math.PI * 2); g.stroke(); }
    const title = l.box.title.length > 18 ? l.box.title.slice(0, 17) + "…" : l.box.title;
    text(title, x - 30, y + 22, "#ffe9b0", "600 12px 'Avenir Next', sans-serif");
    text(`${l.box.name.slice(0, 4)} · ${l.box.stage || "?"}`, x - 30, y + 36, "#a9927a", "11px ui-monospace, monospace");
  }
}

function dotR(f) {
  let r = (f.is_stem ? 2.4 : 3.5) * (0.85 + 0.3 * Math.log2(1 + T.k));
  if (search) r *= 1 + 1.3 * (search.norm[f.id] ?? 0) ** 2;
  return r;
}

function drawDots(now) {
  const voiced = new Map((audio?.voices || []).filter((v) => v.id).map((v) => [v.id, v.level]));
  for (const f of files) {
    if (f.sx < -20 || f.sy < -20 || f.sx > W + 20 || f.sy > H + 20) continue;
    const r = dotR(f), col = yearCol(f.year);
    g.globalAlpha = f.vis;
    if (voiced.has(f.id) || f.id === soloId) {
      g.fillStyle = col; g.globalAlpha = 0.18 + 0.3 * (voiced.get(f.id) ?? 1);
      g.beginPath(); g.arc(f.sx, f.sy, r + 7 + 3 * Math.sin(now / 160), 0, Math.PI * 2); g.fill();
      g.globalAlpha = 1;
    }
    if (f.is_stem) {
      g.strokeStyle = col; g.lineWidth = 1.4;
      g.beginPath(); g.arc(f.sx, f.sy, r, 0, Math.PI * 2); g.stroke();
    } else {
      g.fillStyle = col;
      g.beginPath(); g.arc(f.sx, f.sy, r, 0, Math.PI * 2); g.fill();
    }
    if (f.boxes?.length) {
      g.strokeStyle = "#ffe28c"; g.lineWidth = 1.2;
      g.beginPath(); g.arc(f.sx, f.sy, r + 3, 0, Math.PI * 2); g.stroke();
    }
  }
  g.globalAlpha = 1;
  // labels: what you're hearing, what you're pointing at, the top search hits, everything when zoomed in
  const labelled = new Set();
  const put = (f, col, font, alpha = 1) => {
    if (!f || labelled.has(f.id)) return;
    labelled.add(f.id);
    text(label(f), f.sx + dotR(f) + 5, f.sy - 5, col, font, alpha);
    text(String(f.year), f.sx + dotR(f) + 5, f.sy + 9, "#7c9ba5", "10.5px ui-monospace, monospace", alpha * 0.9);
  };
  if (soloId) put(byId.get(soloId), "#ffffff", "600 13px 'Avenir Next', sans-serif");
  if (soloId) for (const [id, lv] of voiced) put(byId.get(id), "#e8fbff", "600 12.5px 'Avenir Next', sans-serif", 0.45 + 0.55 * lv);
  else for (const id of voiced.keys()) labelled.add(id);  // listed beside the listening ring instead
  if (hoverId) put(byId.get(hoverId), "#ffffff", "12.5px 'Avenir Next', sans-serif");
  if (search) search.results.filter((r) => byId.get(r.id)?.hear > 0.3).slice(0, 6)
    .forEach((r) => put(byId.get(r.id), "#5cf2c8", "12px 'Avenir Next', sans-serif", 0.9));
  if (T.k > 3.2) for (const f of files) if (f.vis > 0.3 && f.sx > 0 && f.sx < W && f.sy > 0 && f.sy < H)
    put(f, "#9fc0c8", "11.5px 'Avenir Next', sans-serif", 0.75);
}

function drawListening(now) {
  if (!audio || soloId) return;
  const lp = listenPoint();
  if (!lp || drag || lasso) return;
  g.strokeStyle = "rgba(92,242,200,0.35)"; g.lineWidth = 1; g.setLineDash([3, 5]);
  g.beginPath(); g.arc(lp.x, lp.y, R, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
  for (let i = 0; i < 2; i++) {
    const p = ((now / 1700) + i / 2) % 1;
    g.strokeStyle = `rgba(92,242,200,${0.45 * (1 - p)})`;
    g.beginPath(); g.arc(lp.x, lp.y, p * R, 0, Math.PI * 2); g.stroke();
  }
  for (const v of audio.voices) {
    const f = v.id && byId.get(v.id);
    if (!f) continue;
    g.strokeStyle = `rgba(92,242,200,${0.15 + 0.7 * v.level})`; g.lineWidth = 1 + 2 * v.level;
    g.beginPath(); g.moveTo(lp.x, lp.y); g.lineTo(f.sx, f.sy); g.stroke();
  }
  g.fillStyle = frozen ? "#ffb454" : "#5cf2c8";
  g.beginPath(); g.arc(lp.x, lp.y, 3, 0, Math.PI * 2); g.fill();
  // what you're hearing, as a list beside the ring (labels on the dots would pile up)
  const heard = audio.voices.filter((v) => v.id && byId.get(v.id)).sort((a, b) => b.level - a.level);
  const flip = lp.x + R + 260 > W - 380;
  const bx = flip ? lp.x - R - 14 : lp.x + R + 14;
  heard.forEach((v, i) => {
    const f = byId.get(v.id), y = lp.y - 22 + i * 34, a = 0.5 + 0.5 * Math.min(1, v.level * 1.6);
    g.strokeStyle = `rgba(92,242,200,${0.25 * a})`; g.lineWidth = 1;
    g.beginPath(); g.moveTo(f.sx, f.sy); g.lineTo(bx, y - 4); g.stroke();
    g.textAlign = flip ? "right" : "left";
    text(label(f), bx, y, yearCol(f.year), "600 13px 'Avenir Next', sans-serif", a);
    text(`${f.year} · ${bpmOf(f) ?? "–"} bpm · ${keyOf(f) ?? "–"}${f.is_stem ? " · stem" : ""} · ${v.pan < -0.2 ? "L" : v.pan > 0.2 ? "R" : "C"}`,
      bx, y + 14, "#8fb0b8", "11px ui-monospace, monospace", a);
    g.textAlign = "left";
  });
  if (frozen) text("FROZEN · F to release", lp.x + 8, lp.y + R + 16, "#ffb454", "11px ui-monospace, monospace");
  if (muted) text("MUTED · M", lp.x + 8, lp.y - R - 8, "#ffb454", "11px ui-monospace, monospace");
}

function drawGestures() {
  const poly = lasso || pendingLasso;
  if (poly) {
    g.strokeStyle = "#c79bff"; g.fillStyle = "rgba(199,155,255,0.10)"; g.lineWidth = 1.5; g.setLineDash([5, 4]);
    g.beginPath(); poly.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.closePath();
    g.fill(); g.stroke(); g.setLineDash([]);
  }
  if (drag) {
    const f = drag.f;
    g.strokeStyle = "rgba(255,226,140,0.5)"; g.setLineDash([2, 4]);
    g.beginPath(); g.moveTo(f.sx, f.sy); g.lineTo(mouse.x, mouse.y); g.stroke(); g.setLineDash([]);
    g.fillStyle = yearCol(f.year); g.beginPath(); g.arc(mouse.x, mouse.y, 6, 0, Math.PI * 2); g.fill();
    text(`${label(f)} → drop on a lighthouse`, mouse.x + 10, mouse.y - 8, "#ffe9b0");
  }
}

function frame(now) {
  project(now);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.fillStyle = bg; g.fillRect(0, 0, W, H);
  drawChart();
  drawIslands();
  drawLandmarks(now);
  drawDots(now);
  drawListening(now);
  drawGestures();
  if (now - lastVoiceTick > 45) { lastVoiceTick = now; updateVoices(now); }
  drawDeck();
  requestAnimationFrame(frame);
}

// ---------- audio ----------
function startAudio() {
  const ctx = new AudioContext();
  const master = ctx.createGain();
  const comp = ctx.createDynamicsCompressor();
  comp.threshold.value = -10; comp.ratio.value = 4;
  master.connect(comp).connect(ctx.destination);
  const voices = [0, 1, 2].map(() => {
    const el = new Audio();
    el.preload = "auto";
    const src = ctx.createMediaElementSource(el);
    const gain = ctx.createGain(); gain.gain.value = 0;
    const pan = ctx.createStereoPanner();
    src.connect(gain).connect(pan).connect(master);
    const v = { el, gain, pan, id: null, start: 0, level: 0, timer: null };
    el.addEventListener("ended", () => {
      if (soloId && v === audio.voices[0]) { $("#pp").textContent = "play"; return; }
      if (v.id) { el.currentTime = v.start; el.play().catch(() => {}); }
    });
    return v;
  });
  audio = { ctx, master, voices };
}

const startAt = (f) => (search?.best_start?.[f.id] ?? f.busiest ?? 0);
const levelFix = (f) => clamp(10 ** ((-20 - (f.loudness ?? -20)) / 40), 0.6, 2.2);

function vLoad(v, f, at) {
  clearTimeout(v.timer);
  const t = audio.ctx.currentTime;
  v.gain.gain.cancelScheduledValues(t); v.gain.gain.setValueAtTime(0, t);
  v.id = f.id; v.start = at; v.level = 0;
  v.el.src = `${audioUrl(f.id)}#t=${at.toFixed(2)}`;
  v.el.play().catch(() => {});
}
function vSet(v, level, pan) {
  const t = audio.ctx.currentTime;
  v.level = level;
  v.gain.gain.setTargetAtTime(level, t, 0.06);
  v.pan.pan.setTargetAtTime(pan, t, 0.05);
}
function vRelease(v) {
  if (!v.id) return;
  v.id = null; v.level = 0;
  v.gain.gain.setTargetAtTime(0, audio.ctx.currentTime, 0.04);
  clearTimeout(v.timer);
  v.timer = setTimeout(() => { if (!v.id) v.el.pause(); }, 250);
}

function updateVoices(now) {
  if (!audio || soloId) return;
  const lp = listenPoint();
  let cands = [];
  if (lp && !drag && !lasso && !modalOpen) {
    for (const f of files) {
      if (f.hear < 0.3) continue;
      const d = Math.hypot(f.sx - lp.x, f.sy - lp.y);
      if (d < R) cands.push([f, d]);
    }
    cands.sort((a, b) => a[1] - b[1]);
    cands = cands.slice(0, 3);
  }
  const want = new Set(cands.map((c) => c[0].id));
  for (const id of [...dwell.keys()]) if (!want.has(id)) dwell.delete(id);
  for (const v of audio.voices) if (v.id && !want.has(v.id)) vRelease(v);
  for (const [f, d] of cands) {
    let v = audio.voices.find((x) => x.id === f.id);
    if (!v) {
      if (!dwell.has(f.id)) dwell.set(f.id, now);
      if (now - dwell.get(f.id) < DWELL) continue;
      v = audio.voices.find((x) => !x.id);
      if (!v) continue;
      vLoad(v, f, startAt(f));
    }
    const near = 1 - d / R;
    vSet(v, 0.8 * near * near * f.hear * levelFix(f), clamp((f.sx - lp.x) / R, -1, 1));
  }
  const n = audio.voices.filter((v) => v.id).length;
  $("#readout").innerHTML = `hearing ${n} of 3 · radius ${R}px` +
    (muted ? " · <b>muted</b>" : "") + (frozen ? " · <b>frozen</b>" : "");
}

function silenceAll() {
  if (!audio) return;
  for (const v of audio.voices) { vRelease(v); v.el.pause(); }
}

// ---------- solo deck ----------
async function playSolo(f, at) {
  if (!audio) return;
  for (const v of audio.voices) vRelease(v);
  soloId = f.id; soloF = f; peaks = null;
  const v = audio.voices[0];
  vLoad(v, f, at ?? startAt(f));
  v.level = 1;
  v.gain.gain.setTargetAtTime(levelFix(f) * 0.9, audio.ctx.currentTime, 0.03);
  v.pan.pan.setValueAtTime(0, audio.ctx.currentTime);
  $("#pp").textContent = "pause";
  $("#deck").classList.add("on");
  $("#readout").innerHTML = `solo · <b>Esc</b> returns to hover`;
  $("#dTitle").textContent = f.name;
  $("#dMeta").textContent = [fmtDate(f.date), `${bpmOf(f) ?? "–"} bpm`, keyOf(f) ?? "key –", fmtDur(f.duration),
    (f.type_words || []).join(" "), f.ableton_project ? "Live: " + f.ableton_project.split("/").pop() : "no Live set matched",
    f.boxes?.length ? "in box: " + f.boxes.join(", ") : ""].filter(Boolean).join("  ·  ");
  const sel = $("#dBox");
  sel.innerHTML = `<option value="">drop in box…</option>` +
    boxes.map((b) => `<option value="${esc(b.name)}">${esc(b.title)}${f.boxes?.includes(b.name) ? " ✓" : ""}</option>`).join("");
  const nb = (list, el) => {
    el.innerHTML = list.map(([id, sc]) => {
      const o = byId.get(id);
      return o ? `<a data-id="${id}" title="${esc(o.name)}"><span class="y">${o.year} ${sc.toFixed(2)}</span>${esc(label(o))}</a>` : "";
    }).join("");
  };
  nb((clapNb?.[f.id] || []).slice(0, 6), $("#nbClap"));
  if (!clapNb) $("#nbClap").innerHTML = `<span class="dim">no CLAP embeddings yet</span>`;
  $("#nbLib").innerHTML = `<span class="dim">…</span>`;
  try { peaks = await api.peaks(f.id); } catch { peaks = []; }
  try {
    const full = await api.file(f.id);
    if (soloId === f.id) nb(full.neighbors.slice(0, 6).map((n) => [n.id, n.score]), $("#nbLib"));
  } catch { $("#nbLib").innerHTML = ""; }
}

function closeSolo() {
  if (!soloId) return;
  vRelease(audio.voices[0]);
  soloId = soloF = null;
  $("#deck").classList.remove("on");
}

function drawDeck() {
  if (!soloId || !audio) return;
  const el = audio.voices[0].el, f = soloF;
  const dur = isFinite(el.duration) && el.duration > 0 ? el.duration : f.duration || 1;
  const wave = $("#wave");
  drawPeaks(wave, peaks || [], { progress: el.currentTime / dur, color: "#24505e", played: "#5cf2c8" });
  const hit = search?.results.find((r) => r.id === f.id);
  const marks = hit ? hit.windows : search?.best_start?.[f.id] != null ? [[search.best_start[f.id], 0]] : [];
  const c = wave.getContext("2d"), w = wave.clientWidth, h = wave.clientHeight;
  marks.forEach(([s], i) => {
    c.fillStyle = i ? "rgba(255,226,140,0.35)" : "rgba(255,226,140,0.8)";
    c.fillRect((s / dur) * w, 0, Math.max(2, (10 / dur) * w), 3);
  });
  c.fillStyle = "rgba(255,180,84,0.9)"; c.fillRect(((f.busiest || 0) / dur) * w, h - 3, 2, 3);
  $("#dTime").textContent = `${fmtDur(el.currentTime)} / ${fmtDur(dur)}`;
}

function seekFromWave(e) {
  if (!soloId) return;
  const el = audio.voices[0].el, r = e.currentTarget.getBoundingClientRect();
  const dur = isFinite(el.duration) && el.duration > 0 ? el.duration : soloF.duration;
  el.currentTime = clamp((e.clientX - r.left) / r.width, 0, 0.999) * dur;
}
let scrubbing = false;
$("#wave").addEventListener("pointerdown", (e) => { scrubbing = true; e.currentTarget.setPointerCapture(e.pointerId); seekFromWave(e); });
$("#wave").addEventListener("pointermove", (e) => scrubbing && seekFromWave(e));
$("#wave").addEventListener("pointerup", () => (scrubbing = false));
$("#pp").onclick = () => togglePlay();
function togglePlay() {
  if (!soloId) return;
  const el = audio.voices[0].el;
  if (el.paused) { el.play(); $("#pp").textContent = "pause"; } else { el.pause(); $("#pp").textContent = "play"; }
}
$("#dClose").onclick = closeSolo;
$("#dReveal").onclick = () => soloId && api.reveal(soloId);
$("#dLike").onclick = () => { if (soloF) { pins = new Set([soloF.id]); unpins.clear(); $("#q").value = ""; runSearch(""); } };
$("#dBox").onchange = (e) => {
  const b = boxes.find((x) => x.name === e.target.value);
  e.target.value = "";
  if (b && soloF) confirmDrop(b, soloF);
};
for (const id of ["#nbClap", "#nbLib"]) $(id).addEventListener("click", (e) => {
  const a = e.target.closest("a[data-id]");
  if (a) playSolo(byId.get(a.dataset.id));
});

// ---------- shoebox drop ----------
const pyQuote = (p) => p.split("/").map((s) => encodeURIComponent(s).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase())).join("/");
function confirmDrop(box, f) {
  modalOpen = true;
  silenceAll();
  const today = new Date().toLocaleDateString("sv-SE");
  const line = () => `- ${today} · [${f.name}](file://${pyQuote(f.path)}) · ${$("#dmWhy").value.trim() || "bounce from " + f.date}`;
  $("#dmTitle").textContent = `Drop into “${box.title}” (${box.name})`;
  $("#dmWhy").value = "";
  $("#dmWhy").placeholder = `bounce from ${f.date}`;
  const upd = () => ($("#dmLine").textContent = line() + (f.boxes?.includes(box.name) ? "\n\n(already linked in this box: nothing will change)" : ""));
  upd();
  $("#dmWhy").oninput = upd;
  $("#dropModal").classList.add("on");
  setTimeout(() => $("#dmWhy").focus(), 30);
  const close = () => { $("#dropModal").classList.remove("on"); modalOpen = false; };
  $("#dmCancel").onclick = close;
  $("#dmOk").onclick = async () => {
    try {
      const r = await api.drop(box.name, f.id, $("#dmWhy").value.trim());
      toast(r.added ? `Appended to ${box.name}` : `Already in ${box.name}, nothing changed`);
      await refreshBoxes();
    } catch (e) { toast("Drop failed: " + e.message, true); }
    close();
  };
}

async function refreshBoxes() {
  boxes = await api.boxes().catch(() => []);
  const link = new Map();
  for (const b of boxes) for (const p of b.linked_paths || []) link.set(p, [...(link.get(p) || []), b.name]);
  for (const f of files) f.boxes = link.get(f.path) || [];
  placeLandmarks();
  $("#harbor").innerHTML = boxes.map((b, i) =>
    `<div class="item" data-i="${i}"><span class="sw" style="background:#ffe28c"></span><span class="nm">${esc(b.title)}</span>` +
    `<span class="mono dim">${esc(b.stage || "")}</span></div>`).join("") || `<div class="hint">no shoeboxes found</div>`;
}
$("#harbor").addEventListener("click", (e) => {
  const it = e.target.closest(".item");
  if (it) { const l = landmarks[+it.dataset.i]; showBoxCard(l, l.sx - 320, l.sy - 40); }
});

function showBoxCard(l, x, y) {
  const b = l.box, card = $("#boxcard");
  card.innerHTML = `<div class="lbl">${esc(b.name)} · ${esc(b.stage || "")}</div>` +
    `<div class="feel">${esc(b.feeling || "(no feeling line yet)")}</div>` +
    `<div class="row">${b.feeling ? `<button id="bcListen">listen for this feeling</button>` : ""}` +
    `<a href="${esc(b.obsidian)}" style="color:#7c9ba5;font-size:12.5px">open lid in Obsidian</a></div>` +
    `<div class="hint">Drag a dot onto the lighthouse to drop it in.</div>`;
  card.style.left = clamp(x, 8, W - 316) + "px"; card.style.top = clamp(y, 8, H - 200) + "px";
  card.style.display = "block";
  const btn = $("#bcListen");
  if (btn) btn.onclick = () => { card.style.display = "none"; pins.clear(); unpins.clear(); $("#q").value = b.feeling.slice(0, 300); runSearch($("#q").value); };
}
const hideBoxCard = () => ($("#boxcard").style.display = "none");

// ---------- search ----------
function qmsg(s, err = false) { $("#qmsg").textContent = s; $("#qmsg").classList.toggle("err", err); }

async function runSearch(q) {
  q = (q || "").trim();
  if (!q && !pins.size) return clearSearch();
  lastQ = q;
  const like = !q && pins.size ? `sounds like ${[...pins].map((i) => label(byId.get(i))).join(" + ")}` : `“${q}”`;
  let st = null;
  try { st = await api.p(P, "status"); } catch {}
  qmsg(st?.helper === "idle" && q ? `waking the CLAP listener, then listening for ${like}…` : `listening for ${like}…`);
  const r = await fetch(`/api/p/${P}/search`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ q, pins: [...pins], unpins: [...unpins], k: 40 }),
  });
  const res = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok || res.error) return qmsg(res.error || `search failed (${r.status})`, true);
  search = res;
  qmsg(`${like}${pins.size || unpins.size ? `  (+${pins.size} / −${unpins.size} nudges)` : ""} · best ${res.results.length} lit`);
  $("#qtools").style.display = "flex";
  renderResults();
}

function renderResults() {
  if (!search) { $("#results").innerHTML = ""; return; }
  $("#results").innerHTML = search.results.map((r, i) => {
    const f = byId.get(r.id);
    if (!f) return "";
    return `<div class="res" data-id="${r.id}"><span class="rk">${i + 1}</span>` +
      `<span class="t" title="${esc(f.name)}">${esc(label(f))}</span>` +
      `<span class="pins"><button data-pin="1" class="${pins.has(r.id) ? "on" : ""}" title="more like this">+</button>` +
      `<button data-pin="-1" class="${unpins.has(r.id) ? "on" : ""}" title="less like this">−</button></span>` +
      `<span class="m">${f.year} · ${r.score.toFixed(3)} · best @${fmtDur(r.best_start)}${f.is_stem ? " · stem" : ""}` +
      `<div class="bar" style="width:${Math.round(100 * (search.norm[r.id] ?? 0))}%"></div></span></div>`;
  }).join("");
}
$("#results").addEventListener("click", (e) => {
  const row = e.target.closest(".res");
  if (!row) return;
  const id = row.dataset.id, pb = e.target.closest("button[data-pin]");
  if (pb) {
    const set = pb.dataset.pin === "1" ? pins : unpins, other = set === pins ? unpins : pins;
    set.has(id) ? set.delete(id) : set.add(id);
    other.delete(id);
    return runSearch($("#q").value);
  }
  const r = search.results.find((x) => x.id === id);
  playSolo(byId.get(id), r?.best_start);
});
$("#results").addEventListener("mouseover", (e) => { const row = e.target.closest(".res"); hoverId = row ? row.dataset.id : hoverId; });

function clearSearch() {
  search = null; pins.clear(); unpins.clear(); lastQ = "";
  $("#q").value = ""; qmsg(""); $("#qtools").style.display = "none";
  renderResults();
}
$("#q").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { pins.clear(); unpins.clear(); runSearch(e.target.value); }
  if (e.key === "Escape") e.target.blur();
});
$("#clearQ").onclick = clearSearch;
$("#saveFolder").onclick = (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  askName(r.left, r.bottom + 6, "name this sound folder", lastQ.slice(0, 30) || "sound folder", (name) => {
    state.folders.push({ id: Math.random().toString(36).slice(2, 8), name, q: lastQ, pins: [...pins], unpins: [...unpins] });
    save(); renderFolders(); toast(`Saved sound folder “${name}”`);
  });
};
function renderFolders() {
  $("#folderList").innerHTML = state.folders.map((f) =>
    `<div class="item" data-id="${f.id}"><span class="sw" style="background:#5cf2c8"></span>` +
    `<span class="nm">${esc(f.name)} <span class="dim mono">${esc(f.q || "by example")}${f.pins.length ? ` +${f.pins.length}` : ""}</span></span>` +
    `<button class="x" data-del="1">×</button></div>`).join("") ||
    `<div class="hint">Search, nudge with + / −, then save: a folder is a query, re-run every time, so new bounces fall in by themselves.</div>`;
}
$("#folderList").addEventListener("click", (e) => {
  const it = e.target.closest(".item");
  if (!it) return;
  const f = state.folders.find((x) => x.id === it.dataset.id);
  if (e.target.dataset.del) { state.folders = state.folders.filter((x) => x !== f); save(); return renderFolders(); }
  pins = new Set(f.pins); unpins = new Set(f.unpins); $("#q").value = f.q;
  runSearch(f.q);
});

// ---------- islands ----------
function finishLasso(pt) {
  const poly = lasso;
  lasso = null;
  if (poly.length < 6) return;
  const members = files.filter((f) => f.hear > 0.2 && d3.polygonContains(poly, [f.sx, f.sy])).map((f) => f.id);
  if (!members.length) return toast("No dots inside that lasso");
  pendingLasso = poly;
  askName(pt[0] + 10, pt[1] + 10, "name this island", `island ${state.islands.length + 1}`, (name) => {
    state.islands.push({ id: Math.random().toString(36).slice(2, 8), name, members,
      col: ISLE_COLS[state.islands.length % ISLE_COLS.length], created: new Date().toLocaleDateString("sv-SE") });
    save(); renderIslands();
    toast(`Island “${name}”: ${members.length} files`);
  }, () => (pendingLasso = null));
}
function renderIslands() {
  pendingLasso = null;
  $("#islands").innerHTML = state.islands.map((i) =>
    `<div class="item" data-id="${i.id}"><span class="sw" style="background:${i.col}"></span>` +
    `<span class="nm">${esc(i.name)}</span><span class="mono dim">${i.members.length}</span>` +
    `<button class="x" data-del="1">×</button></div>`).join("") ||
    `<div class="hint">Shift-drag around dots to make an island (a concept). Islands can overlap.</div>`;
}
$("#islands").addEventListener("click", (e) => {
  const it = e.target.closest(".item");
  if (!it) return;
  if (e.target.dataset.del) { state.islands = state.islands.filter((x) => x.id !== it.dataset.id); save(); return renderIslands(); }
  focusIsle = focusIsle === it.dataset.id ? null : it.dataset.id;
});

let namerDone = null;
function askName(x, y, title, placeholder, ok, cancel) {
  const n = $("#namer"), inp = $("#namerIn");
  $("#namerTitle").textContent = title;
  n.style.left = clamp(x, 8, W - 260) + "px"; n.style.top = clamp(y, 8, H - 80) + "px"; n.style.display = "block";
  inp.value = ""; inp.placeholder = placeholder;
  inp.focus();
  requestAnimationFrame(() => inp.focus());
  namerDone = (accept) => {
    n.style.display = "none";
    const v = inp.value.trim() || placeholder;
    namerDone = null;
    accept ? ok(v) : cancel?.();
    pendingLasso = null;
  };
}
$("#namerIn").addEventListener("keydown", (e) => {
  if (e.key === "Enter") namerDone?.(true);
  if (e.key === "Escape") namerDone?.(false);
  e.stopPropagation();
});
$("#namerIn").addEventListener("blur", () => setTimeout(() => namerDone?.(false), 150));

// ---------- persistence ----------
let saveT = null;
function save() {
  clearTimeout(saveT);
  saveT = setTimeout(() => api.putState(P, state).catch((e) => toast("Couldn't save: " + e.message, true)), 300);
}

function toast(s, err = false) {
  const t = $("#toast");
  t.textContent = s; t.style.display = "block"; t.style.color = err ? "#ffb454" : "#d4ecf2";
  clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 3200);
}

// ---------- map mode, era ----------
function setMode(m, animate = true) {
  if (m === "clap" && !clapNb) { toast("No CLAP map yet: run prototypes/02-sonar/embed.py", true); m = "librosa"; }
  if (m !== mode) { modeFrom = mode; mode = m; modeT = animate ? 0 : 1; modeStart = performance.now(); }
  $("#mClap").classList.toggle("on", mode === "clap");
  $("#mLib").classList.toggle("on", mode === "librosa");
  if (state.mode !== mode) { state.mode = mode; save(); }
}
$("#mClap").onclick = () => setMode("clap");
$("#mLib").onclick = () => setMode("librosa");

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
$("#era").oninput = (e) => {
  era = +e.target.value;
  const y = Math.floor(era), m = Math.floor((era - y) * 12);
  $("#eraLbl").textContent = `around ${MONTHS[m]} ${y}`;
};
$("#eraAll").onclick = () => { era = null; $("#eraLbl").textContent = "all years"; };

// ---------- pointer + zoom ----------
function dotAt(x, y, rad = 9) {
  let best = null, bd = rad;
  for (const f of files) {
    if (f.vis < 0.1) continue;
    const d = Math.hypot(f.sx - x, f.sy - y);
    if (d < bd) { bd = d; best = f; }
  }
  return best;
}
const lmAt = (x, y) => landmarks.find((l) => Math.hypot(l.sx - x, l.sy - (y + 4)) < 26) || null;

const local = (e) => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
const capture = (e) => { try { cv.setPointerCapture(e.pointerId); } catch {} };
const zoom = d3.zoom().scaleExtent([0.6, 14])
  .filter((ev) => ev.type === "wheel" || (!ev.shiftKey && !ev.button && !dotAt(...local(ev)) && !lmAt(...local(ev))))
  .on("zoom", (ev) => (T = ev.transform));
d3.select(cv).call(zoom).on("dblclick.zoom", null);

cv.addEventListener("pointermove", (e) => {
  const [x, y] = local(e);
  mouse = { x, y, inside: true };
  if (press && !drag && Math.hypot(x - press.x, y - press.y) > 6) drag = { f: press.f };
  if (lasso) lasso.push([x, y]);
  hoverId = dotAt(x, y)?.id || null;
  hoverLm = lmAt(x, y);
  cv.style.cursor = drag ? "grabbing" : hoverId ? "pointer" : hoverLm ? "pointer" : "crosshair";
});
cv.addEventListener("pointerleave", () => { mouse.inside = false; hoverId = null; });
cv.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  hideBoxCard();
  const [x, y] = local(e);
  if (e.shiftKey) { lasso = [[x, y]]; capture(e); return; }
  const f = dotAt(x, y);
  if (f) { press = { f, x, y }; capture(e); return; }
  const l = lmAt(x, y);
  if (l) showBoxCard(l, x - 330, y - 40);
});
cv.addEventListener("pointerup", (e) => {
  const [x, y] = local(e);
  if (lasso) return finishLasso([x, y]);
  if (!press) return;
  const f = press.f;
  press = null;
  if (drag) {
    drag = null;
    const l = lmAt(x, y);
    if (l) confirmDrop(l.box, f);
  } else playSolo(f);
});

addEventListener("keydown", (e) => {
  if (e.target.closest?.("input, select, textarea") || e.altKey || e.metaKey || e.ctrlKey) return;
  const k = e.key.toLowerCase();
  if (k === "m" && audio) { muted = !muted; audio.master.gain.setTargetAtTime(muted ? 0 : 1, audio.ctx.currentTime, 0.03); }
  else if (k === "f") {
    if (frozen) frozen = null;
    else if (mouse.inside) frozen = { wx: T.invertX(mouse.x), wy: T.invertY(mouse.y) };
  }
  else if (k === "c") setMode(mode === "clap" ? "librosa" : "clap");
  else if (k === "0") d3.select(cv).transition().duration(500).call(zoom.transform, d3.zoomIdentity);
  else if (k === "/") { e.preventDefault(); $("#q").focus(); }
  else if (k === " ") { e.preventDefault(); togglePlay(); }
  else if (k === "escape") {
    if (modalOpen) $("#dmCancel").click();
    else if (soloId) closeSolo();
    else if (frozen) frozen = null;
    else if (search) clearSearch();
    hideBoxCard();
  }
});

onPause(() => {
  silenceAll();
  mouse.inside = false;
  if (soloId) $("#pp").textContent = "play";
});
addEventListener("resize", layout);

$("#start").addEventListener("click", () => {
  startAudio();
  $("#start").style.display = "none";
});

// read-only peek for debugging in the console
window.sonar = () => ({
  mode, soloId, muted, frozen: !!frozen, era, search: search?.q ?? null, ctx: audio?.ctx.state,
  voices: audio?.voices.map((v) => ({ id: v.id, name: v.id && byId.get(v.id)?.name, level: +v.level.toFixed(2),
    pan: +v.pan.pan.value.toFixed(2), t: +v.el.currentTime.toFixed(1), paused: v.el.paused, ready: v.el.readyState })),
  islands: state.islands.length, folders: state.folders.length,
});

// ---------- boot ----------
async function boot() {
  layout();
  const [fs, m, st] = await Promise.all([
    api.files(),
    api.p(P, "map").catch(() => ({})),
    api.getState(P).catch(() => null),
  ]);
  files = fs.filter((f) => f.map_x != null);
  byId = new Map(files.map((f) => [f.id, f]));
  for (const f of files) {
    const d = new Date(f.date + "T12:00");
    f.t = f.year + (d - new Date(f.year, 0, 1)) / (366 * 864e5);
    f.clap = m.clap?.[f.id] || null;
  }
  clapNb = m.neighbors || null;
  manifest = m.manifest || null;
  if (st) state = { ...state, ...st };
  await refreshBoxes();
  const counts = {};
  files.forEach((f) => (counts[f.year] = (counts[f.year] || 0) + 1));
  $("#years").innerHTML = Object.entries(counts).map(([y, n]) => `<span><i style="background:${yearCol(+y)}"></i>${y} ${n}</span>`).join("") +
    `<span class="dim">○ stem</span>`;
  $("#start p").textContent = `${files.length} bounces, ${Object.keys(counts)[0]}–${Object.keys(counts).at(-1)}, laid out by how they sound` +
    (manifest ? ` (CLAP: ${manifest.model.split("/")[1]}, ${manifest.windows} windows).` : ".");
  mode = modeFrom = state.mode === "librosa" || !clapNb ? "librosa" : "clap";
  setMode(mode, false);
  renderIslands(); renderFolders();
  requestAnimationFrame(frame);
}
boot().catch((e) => { document.body.insertAdjacentHTML("beforeend", `<pre style="position:absolute;top:40%;left:30%;color:#ffb454">${esc(e.stack || e)}</pre>`); });
