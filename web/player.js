// map builder. The player everyone uses (docs/ARCHITECTURE.md, "Front end"): solo play in #deck with a scrub bar,
// and playLine, crossfaded (two audio elements, gain ramps, a supersede token).
// It also owns the AudioContext, so the map's hover voices share the compressor (see audio()).
import { api, audioUrl, drawPeaks, fmtDur, fmtDate, bpmOf, keyOf } from "./lib.js";
import { store, emit, esc, label, select, focusFile, toast } from "./store.js";
import * as map from "./map.js";
import * as search from "./search.js";
import * as library from "./library.js";

const $ = (s) => document.querySelector(s);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
// level match: quiet bounces up, loud ones down, around -20 LUFS-ish
export const levelFix = (f) => clamp(10 ** ((-20 - (f?.loudness ?? -20)) / 40), 0.6, 2.2);
export const clipStart = (f, len) => Math.max(0, Math.min(f?.busiest || 0, (f?.duration || 0) - len));

// ---------- audio graph ----------
let ctx = null, master = null, hoverBus = null, players = [], cur = 0, xfTok = 0;

export function audio() {
  if (!ctx) {
    ctx = new AudioContext();
    const comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -10; comp.ratio.value = 4;
    master = ctx.createGain();
    master.connect(comp).connect(ctx.destination);
    hoverBus = ctx.createGain();
    hoverBus.connect(master);
    players = [0, 1].map(() => {
      const a = new Audio();
      a.preload = "auto";
      const g = ctx.createGain();
      g.gain.value = 0;
      ctx.createMediaElementSource(a).connect(g).connect(master);
      const p = { a, g, id: null, stopT: null };
      a.addEventListener("ended", () => onEnded(p));
      return p;
    });
  }
  return { ctx, hover: hoverBus };
}
export const soundOn = () => ctx?.state === "running";
export function resume() { audio(); if (ctx.state !== "running") ctx.resume().catch(() => {}); }

function ramp(p, v, sec) {
  const t = ctx.currentTime;
  p.g.gain.cancelScheduledValues(t);
  p.g.gain.setValueAtTime(p.g.gain.value, t);
  p.g.gain.linearRampToValueAtTime(v, t + sec);
}
function fadeOut(p, sec) { ramp(p, 0, sec); clearTimeout(p.stopT); p.stopT = setTimeout(() => p.a.pause(), sec * 1000 + 80); }
function load(p, id, start) {
  return new Promise((res, rej) => {
    clearTimeout(p.stopT);
    p.id = id;
    const ok = () => {
      p.a.removeEventListener("error", bad);
      try { p.a.currentTime = Math.max(0, Math.min(start, (p.a.duration || start + 1) - 0.5)); } catch { /* not seekable yet */ }
      res();
    };
    const bad = () => { p.a.removeEventListener("loadedmetadata", ok); rej(new Error(`Couldn't play ${label(store.byId.get(id)) || "that file"}`)); };
    p.a.addEventListener("loadedmetadata", ok, { once: true });
    p.a.addEventListener("error", bad, { once: true });
    p.a.src = audioUrl(id);
  });
}
async function xfadeTo(id, start, sec) {
  audio();
  const tok = ++xfTok; // a newer crossfade replaces this one if it starts while we're still loading
  const nxt = players[cur ^ 1], prev = players[cur];
  await load(nxt, id, start);
  if (tok !== xfTok) throw new Error("superseded");
  cur ^= 1;
  nxt.g.gain.cancelScheduledValues(ctx.currentTime);
  nxt.g.gain.setValueAtTime(0, ctx.currentTime);
  await nxt.a.play();
  ramp(nxt, levelFix(store.byId.get(id)) * 0.9, sec);
  if (prev.id && !prev.a.paused) fadeOut(prev, sec);
  return nxt;
}

// ---------- the deck ----------
const deck = { id: null, f: null, peaks: null, line: null, clip: null };
let lineTok = 0, raf = 0;

export function current() {
  if (!deck.id || !ctx) return null;
  const p = players[cur];
  const dur = isFinite(p.a.duration) && p.a.duration > 0 ? p.a.duration : deck.f?.duration || 0;
  return { id: deck.id, t: p.a.currentTime, dur, playing: p.id === deck.id && !p.a.paused };
}
const tell = () => emit("playing", current());

export async function play(id, at) {
  const f = store.byId.get(id);
  if (!f || library.cantPlay()) return;
  stopLine();
  resume();
  show(f, null);
  try { await xfadeTo(id, at ?? f.busiest ?? 0, 0.12); }
  catch (e) { if (e.message !== "superseded") failed(e); return; }
  if (deck.id === id) { paint(); tell(); }
}

// a file didn't load: if that's because the folder has gone, say that instead
const failed = async (e) => { if (!(await library.recheck()) || !library.cantPlay()) toast(e.message, true); };

export function toggle() {
  if (!deck.id || !ctx) return;
  const p = players[cur];
  resume();
  if (p.a.paused) {
    p.a.play().catch((e) => { if (e.name !== "AbortError") failed(e); });
    if (p.g.gain.value < 0.01) ramp(p, levelFix(deck.f) * 0.9, 0.05);
    if (deck.line) schedule(deck.line);
  } else {
    p.a.pause();
    if (deck.line) clearTimeout(deck.line.timer);
  }
  paint(); tell();
}

export function stop() {
  stopLine();
  xfTok++;
  for (const p of players) { clearTimeout(p.stopT); if (!p.a.paused) fadeOut(p, 0.08); }
  const was = deck.id;
  deck.id = deck.f = deck.peaks = deck.clip = null;
  $("#deck").innerHTML = "";
  cancelAnimationFrame(raf);
  if (was) emit("playing", null);
}

function stopLine() {
  if (!deck.line) return;
  clearTimeout(deck.line.timer);
  deck.line = null;
  lineTok++;
}

// items [{id, at}]: each plays `clip` seconds from `at` (default: its busiest part), crossfaded into the next
export function playLine(items, opts = {}) {
  if (library.cantPlay()) return { stop() {} };
  const clip = opts.clip ?? 15, fade = opts.fade ?? 1.5;
  stopLine();
  resume();
  const line = { items: (items || []).filter((it) => store.byId.has(it.id)), i: -1, clip, fade, timer: null, tok: ++lineTok, until: 0 };
  if (!line.items.length) { toast("Nothing to play in that line", true); return { stop() {} }; }
  deck.line = line;
  advance(line);
  return { stop() { if (deck.line === line) stop(); } };
}

async function advance(line) {
  if (deck.line !== line || line.tok !== lineTok) return;
  line.i++;
  const it = line.items[line.i];
  if (!it) { // the end: let the last clip fade away
    fadeOut(players[cur], line.fade);
    deck.line = null;
    setTimeout(() => { if (!deck.line) { paint(); tell(); } }, line.fade * 1000 + 120);
    paint();
    return;
  }
  const f = store.byId.get(it.id);
  const start = it.at ?? clipStart(f, line.clip);
  show(f, line);
  deck.clip = [start, start + line.clip];
  try { await xfadeTo(it.id, start, line.i ? line.fade : 0.15); }
  catch (e) {
    if (e.message === "superseded" || deck.line !== line) return;
    if (await library.recheck()) { library.cantPlay(); return stop(); }
    return advance(line); // a file that won't load: skip it
  }
  if (deck.line !== line) return;
  const last = line.i === line.items.length - 1;
  line.until = start + line.clip - (last ? line.fade : line.fade * 0.6);
  schedule(line);
  paint(); tell();
}
function schedule(line) {
  clearTimeout(line.timer);
  const p = players[cur];
  line.timer = setTimeout(() => advance(line), Math.max(0.2, line.until - p.a.currentTime) * 1000);
}
function onEnded(p) {
  if (p !== players[cur] || p.id !== deck.id) return;
  if (deck.line) { clearTimeout(deck.line.timer); advance(deck.line); return; }
  paint(); tell();
}

// ---------- deck UI ----------
function show(f, line) {
  deck.id = f.id; deck.f = f; deck.peaks = null;
  if (!line) deck.clip = null;
  const F = store.famById.get(store.famOf.get(f.id));
  const ri = F ? F.rungs.findIndex((r) => r.ids.includes(f.id)) : -1;
  // a stem: which version it belongs to (stems aren't on the map, so this is the way back to its mix)
  const si = f.is_stem && F ? F.rungs.findIndex((r) => (r.stems || []).includes(f.id)) : -1;
  const mix = si >= 0 ? store.byId.get(F.rungs[si].main) : null;
  let famBit = F && (F.n_rungs > 1 || F.n_stems)
    ? `<a id="m-dFam" title="select this song">${esc(F.title)}</a>${ri >= 0 ? ` · version ${ri + 1} of ${F.rungs.length}` : ""}`
    : "";
  if (mix) famBit += ` · <a id="m-dStemOf" title="select the song and that version">stem of ${esc(label(mix))}${F.rungs.length > 1 ? ` (v${si + 1})` : ""}</a>`;
  else if (f.is_stem && F) famBit += F.rungs.length ? " · stem" : ` · one of ${F.n_stems || F.loose_stems?.length || 1} stems, no mix`;
  const lineBit = line ? `<span class="m-lineTag">the line · ${line.i + 1}/${line.items.length}</span>` : "";
  $("#deck").innerHTML = `
    <div class="m-top">
      <button id="m-pp" title="Space">pause</button>
      ${lineBit}
      <div class="m-title" title="${esc(f.name)}">${esc(f.name)}</div>
      <span class="mono dim" id="m-dTime"></span>
      <button id="m-dLike" title="search for bounces that sound like this one">more like this</button>
      <select id="m-dBox" title="drop into a shoebox"${store.boxes.length ? "" : " hidden"}><option value="">drop in box…</option>${store.boxes.map((b) =>
        `<option value="${esc(b.name)}">${esc(b.title)}${f.boxes?.includes(b.name) ? " ✓" : ""}</option>`).join("")}</select>
      <button id="m-dReveal" title="show in Finder">Finder</button>
      <button id="m-dClose" title="Esc">close</button>
    </div>
    <canvas id="m-wave"></canvas>
    <div class="m-meta">${famBit ? `<span class="m-fam">${famBit}</span>` : ""}${esc([fmtDate(f.date), `${bpmOf(f) ?? "–"} bpm`, keyOf(f) ?? "key –",
      fmtDur(f.duration), (f.type_words || []).join(" "), f.is_stem && !famBit ? "stem" : "",
      f.ableton_project ? "Live: " + f.ableton_project.split("/").pop() : "", f.boxes?.length ? "in box: " + f.boxes.join(", ") : ""]
      .filter(Boolean).join("  ·  "))}${line && line.items[line.i + 1] ? `<span class="m-next">next: ${esc(label(store.byId.get(line.items[line.i + 1].id)))}</span>` : ""}</div>`;
  $("#m-pp").onclick = toggle;
  $("#m-dClose").onclick = stop;
  $("#m-dReveal").onclick = () => api.reveal(f.id).catch((e) => toast(e.message, true));
  $("#m-dLike").onclick = () => search.searchLike(f.id);
  $("#m-dBox").onchange = (e) => {
    const b = store.boxes.find((x) => x.name === e.target.value);
    e.target.value = "";
    if (b) map.confirmDrop(b, f);
  };
  const fam = $("#m-dFam");
  if (fam) fam.onclick = () => { select(F.id); focusFile(f.id); };
  const stemOf = $("#m-dStemOf");
  if (stemOf) stemOf.onclick = () => { select(F.id); focusFile(mix.id); };
  const wave = $("#m-wave");
  let scrubbing = false;
  const seek = (e) => {
    const p = players[cur];
    if (p?.id !== deck.id) return;
    const r = wave.getBoundingClientRect(), c = current();
    p.a.currentTime = clamp((e.clientX - r.left) / r.width, 0, 0.999) * (c?.dur || 1);
    if (deck.line) { deck.line.until = Math.max(deck.line.until, p.a.currentTime + 4); if (!p.a.paused) schedule(deck.line); }
  };
  wave.addEventListener("pointerdown", (e) => { scrubbing = true; wave.setPointerCapture(e.pointerId); seek(e); });
  wave.addEventListener("pointermove", (e) => scrubbing && seek(e));
  wave.addEventListener("pointerup", () => { scrubbing = false; tell(); });
  api.peaks(f.id).then((pk) => { if (deck.id === f.id) deck.peaks = pk; }).catch(() => { deck.peaks = []; });
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(loop);
}

function paint() {
  const pp = $("#m-pp");
  if (pp) pp.textContent = current()?.playing ? "pause" : "play";
}

function loop() {
  if (!deck.id) return;
  const wave = $("#m-wave"), c = current();
  if (wave && c) {
    const dur = c.dur || 1;
    drawPeaks(wave, deck.peaks || [], { progress: c.t / dur, color: "#24505e", played: "#5cf2c8" });
    const g = wave.getContext("2d"), w = wave.clientWidth, h = wave.clientHeight;
    if (deck.clip) { // the clip the line plays
      g.fillStyle = "rgba(92,242,200,0.10)";
      g.fillRect((deck.clip[0] / dur) * w, 0, ((deck.clip[1] - deck.clip[0]) / dur) * w, h);
    }
    const s = store.ui.search, hit = s?.results.find((r) => r.id === deck.id);
    const marks = hit ? hit.windows : s?.best_start?.[deck.id] != null ? [[s.best_start[deck.id], 0]] : [];
    marks.forEach(([st], i) => { // where the search heard its best 10 s
      g.fillStyle = i ? "rgba(255,226,140,0.35)" : "rgba(255,226,140,0.85)";
      g.fillRect((st / dur) * w, 0, Math.max(2, (10 / dur) * w), 3);
    });
    g.fillStyle = "rgba(255,180,84,0.9)";
    g.fillRect(((deck.f?.busiest || 0) / dur) * w, h - 3, 2, 3);
    const tm = $("#m-dTime");
    if (tm) tm.textContent = `${fmtDur(c.t)} / ${fmtDur(dur)}`;
    const pp = $("#m-pp");
    if (pp) pp.textContent = c.playing ? "pause" : "play";
  }
  raf = requestAnimationFrame(loop);
}

export function init() {
  // browsers want a gesture before sound: any click or key turns it on
  const unlock = () => { if (ctx && ctx.state !== "running") ctx.resume().catch(() => {}); };
  addEventListener("pointerdown", unlock, true);
  addEventListener("keydown", unlock, true);
  audio();
}

// read-only peek for tests: (await import("/player.js")).debug()
export const debug = () => ({
  ctx: ctx?.state, deck: deck.id, line: deck.line ? { i: deck.line.i, n: deck.line.items.length } : null,
  players: players.map((p) => ({ id: p.id, t: +p.a.currentTime.toFixed(2), paused: p.a.paused, gain: +p.g.gain.value.toFixed(3), src: p.a.src })),
});
