import { api, audioUrl, drawPeaks, fmtDur, fmtDate, bpmOf, keyOf, onPause } from "/shared/bounce.js";

const P = "03-station";
const CLIP = 25, XF = 1.6, MIX = 4;
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

let files = [], byId = {}, st = { history: {}, buried: [], kept: [], pairs: [], staged: [], shows: [] };
let mode = "radio", TARGET = -18;
const peaksCache = new Map();

// ---------- data ----------
async function refreshState() { st = await api.p(P, "state"); renderFoot(); }
function react(kind, id, extra = {}) {
  const body = { kind, id, ...extra };
  // keep the local copy in step so the UI doesn't wait for the server
  if (kind === "listen") { const h = (st.history[id] ||= { n: 0 }); h.n++; h.last = localISO(); }
  if (kind === "keep" && !st.kept.includes(id)) st.kept.push(id);
  if (kind === "bury" && !st.buried.includes(id)) st.buried.push(id);
  if (kind === "pair") st.pairs.push({ a: extra.other, b: id });
  if (kind === "stage" && !st.staged.some((x) => x.id === id)) st.staged.push({ id, at: localISO(), from: extra.from || "radio" });
  if (kind === "unstage") st.staged = st.staged.filter((x) => x.id !== id);
  renderFoot();
  return api.p(P, "react", "POST", body);
}
const eligible = (f) => !f.twin_of && (f.duration || 0) > 8 && ($("#stems").checked || !f.is_stem);
const nameOf = (f) => (f.is_stem ? `${f.folder} / ${f.stem_track || f.stem}` : f.stem);
const ageYears = (f) => Math.max(0, (Date.now() - Date.parse(f.date)) / 3.156e10);
const clipStart = (f, len = CLIP) => Math.max(0, Math.min(f.busiest || 0, (f.duration || 0) - len));
const levelOf = (f) => Math.pow(10, Math.max(-9, Math.min(6, TARGET - (f?.loudness ?? TARGET))) / 20) * 0.85;
async function peaksOf(id) {
  if (!peaksCache.has(id)) peaksCache.set(id, await api.peaks(id).catch(() => []));
  return peaksCache.get(id);
}
const fileUrl = (p) => "file://" + p.split("/").map((s) =>
  encodeURIComponent(s).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase())).join("/");

// keys: "C# minor" → {pc, minor}
const PC = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };
function parseKey(k) {
  const m = k && k.match(/^([A-G](?:#|b)?)\s+(.*)$/);
  return m && m[1] in PC ? { pc: PC[m[1]], minor: /minor/.test(m[2]) } : null;
}
function keyCompat(a, b) {
  const x = parseKey(a), y = parseKey(b);
  if (!x || !y) return null;
  if (x.pc === y.pc && x.minor === y.minor) return "same key";
  const rel = x.minor ? (x.pc + 3) % 12 : (x.pc + 9) % 12;
  if (x.minor !== y.minor && y.pc === rel) return "relative key";
  if (x.minor === y.minor && [5, 7].includes((y.pc - x.pc + 12) % 12)) return "a fifth away";
  if (x.pc === y.pc) return "parallel key";
  return null;
}

// ---------- audio: two players, crossfaded, level-matched ----------
let actx = null, players = [], cur = 0;
function ensureAudio() {
  if (actx) { if (actx.state === "suspended") actx.resume(); return; }
  actx = new AudioContext();
  players = [0, 1].map(() => {
    const a = new Audio();
    a.preload = "auto";
    const g = actx.createGain();
    g.gain.value = 0;
    actx.createMediaElementSource(a).connect(g).connect(actx.destination);
    return { a, g, id: null, stopT: null };
  });
}
function ramp(p, v, sec) {
  const t = actx.currentTime;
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
      try { p.a.currentTime = Math.max(0, Math.min(start, (p.a.duration || start + 1) - 0.5)); } catch (e) { /* not seekable yet */ }
      res();
    };
    const bad = () => { p.a.removeEventListener("loadedmetadata", ok); rej(new Error(`couldn't load ${id}`)); };
    p.a.addEventListener("loadedmetadata", ok, { once: true });
    p.a.addEventListener("error", bad, { once: true });
    p.a.src = audioUrl(id);
  });
}
let xfTok = 0;
async function xfadeTo(id, start, sec = XF) {
  ensureAudio();
  const tok = ++xfTok; // a newer crossfade replaces this one if it starts while we're still loading
  const nxt = players[cur ^ 1], prev = players[cur];
  await load(nxt, id, start);
  if (tok !== xfTok) throw new Error("superseded");
  cur ^= 1;
  nxt.g.gain.cancelScheduledValues(actx.currentTime);
  nxt.g.gain.setValueAtTime(0, actx.currentTime);
  await nxt.a.play();
  ramp(nxt, levelOf(byId[id]), sec);
  if (prev.id && !prev.a.paused) fadeOut(prev, sec);
  return nxt;
}
function stopAll() {
  players.forEach((p) => { clearTimeout(p.stopT); p.a.pause(); p.g.gain.cancelScheduledValues(0); p.g.gain.value = 0; });
  clearTimeout(radio.timer); clearTimeout(air.timer);
  radio.on = false; air.show = null; dk.cue = false;
  setLamp(false);
}
const setLamp = (on) => $("#lamp").classList.toggle("on", on);

// ---------- radio ----------
const radio = { on: false, paused: false, cur: null, prev: null, queue: [], recent: [], timer: null, tok: 0, ticker: [] };

function pickRadio() {
  const recent = new Set(radio.recent.slice(-60));
  const pool = files.filter((f) => eligible(f) && !st.buried.includes(f.id) && !recent.has(f.id));
  if (!pool.length) return null;
  const w = pool.map((f) => {
    const h = st.history[f.id];
    let x = (1 + ageYears(f)) * (h ? 0.3 / h.n : 1.6);
    if (st.kept.includes(f.id)) x *= 0.6;
    return x;
  });
  let r = Math.random() * w.reduce((a, b) => a + b, 0);
  const f = pool[w.findIndex((x) => (r -= x) <= 0)] || pool[0];
  const h = st.history[f.id];
  return { id: f.id, start: clipStart(f), dur: CLIP, full: false,
    why: `${h ? `heard ${h.n}× on air` : "never on air"} · ${Math.floor(ageYears(f))} years old` };
}

async function radioPlay(item) {
  const tok = ++radio.tok;
  clearTimeout(radio.timer);
  radio.on = true; radio.paused = false;
  let p;
  try { p = await xfadeTo(item.id, item.start); } catch (e) { if (tok === radio.tok) radioNext(); return; }
  if (tok !== radio.tok) return;
  radio.prev = radio.cur;
  const len = item.full ? (p.a.duration - item.start) : Math.min(item.dur, (p.a.duration || item.start + item.dur) - item.start);
  radio.cur = { ...item, end: item.start + len };
  radio.recent.push(item.id);
  react("listen", item.id);
  setLamp(true);
  mediaMeta(byId[item.id]);
  renderNow();
  scheduleRadio(len);
}
function scheduleRadio(remaining) {
  clearTimeout(radio.timer);
  radio.timer = setTimeout(() => { if (radio.on && !radio.paused) radioNext(); }, Math.max(3, remaining - XF) * 1000);
}
function radioNext() { const item = radio.queue.shift() || pickRadio(); if (item) radioPlay(item); }
function tuneIn() { ensureAudio(); air.show = null; clearTimeout(air.timer); radioNext(); }
function radioPause() {
  if (!radio.cur) return;
  const p = players[cur];
  if (radio.paused) { radio.paused = false; p.a.play(); setLamp(true); scheduleRadio(radio.cur.end - p.a.currentTime); }
  else { radio.paused = true; p.a.pause(); clearTimeout(radio.timer); setLamp(false); }
  renderNow();
}
function tick(kind, label, f, extra = "") {
  radio.ticker.unshift({ kind, label, name: nameOf(f), extra, at: new Date() });
  $("#ticker").innerHTML = radio.ticker.slice(0, 80).map((t) =>
    `<li class="${t.kind}"><i>${t.label}</i>${esc(t.name)} ${t.extra ? `<small>${esc(t.extra)}</small>` : ""}</li>`).join("");
}
const radioActions = {
  skip() { if (!radio.on) return tuneIn(); radioNext(); },
  keep() {
    const c = radio.cur; if (!c) return;
    const f = byId[c.id];
    react("keep", c.id);
    if (!c.full) radio.queue.unshift({ id: c.id, start: 0, dur: Infinity, full: true, why: "kept: the whole track" });
    tick("keep", "KEEP", f, c.full ? "" : "whole track next");
  },
  bury() { const c = radio.cur; if (!c) return; react("bury", c.id); tick("bury", "BURY", byId[c.id]); radioNext(); },
  pair() {
    const c = radio.cur, p = radio.prev; if (!c || !p || p.id === c.id) return;
    react("pair", c.id, { other: p.id });
    tick("pair", "GOES WITH", byId[c.id], `← ${nameOf(byId[p.id])}`);
  },
  stage() { const c = radio.cur; if (!c) return; react("stage", c.id, { from: "radio" }); tick("stage", "BOX?", byId[c.id], "staged for a shoebox"); },
};

async function renderNow() {
  const c = radio.cur;
  if (!c) return;
  const f = byId[c.id];
  const d = f.duration || 1;
  $("#radioMain").innerHTML = `<div class="now">
    <div class="kicker">${radio.paused ? "PAUSED" : "ON AIR"} · ${esc(c.why)}</div>
    <h1>${esc(nameOf(f))}</h1>
    <div class="meta num"><span><b>${fmtDate(f.date)}</b></span>${bpmOf(f) ? `<span><b>${Math.round(bpmOf(f))}</b> bpm${f.bpm ? "" : "?"}</span>` : ""}
      ${keyOf(f) ? `<span>${esc(keyOf(f))}${f.key ? "" : "?"}</span>` : ""}<span>${fmtDur(f.duration)}</span>
      ${f.type_words?.length ? `<span>${esc(f.type_words.join(" · "))}</span>` : ""}
      ${f.boxes?.length ? `<span>in box: <b>${esc(f.boxes.join(", "))}</b></span>` : ""}</div>
    <div class="wave"><canvas id="nowWave"></canvas>
      ${c.full ? "" : `<div class="clip" style="left:${(c.start / d) * 100}%;width:${((c.end - c.start) / d) * 100}%"></div>`}</div>
    <div class="time num"><span id="nowPos"></span><span>${c.full ? "whole track" : `clip ${fmtDur(c.start)}–${fmtDur(c.end)}`}</span></div>
    <div class="keys">
      <button data-a="skip"><kbd>␣</kbd>skip</button>
      <button data-a="keep"><kbd>K</kbd>keep <span>· whole track next</span></button>
      <button data-a="bury"><kbd>X</kbd>bury <span>· never again</span></button>
      <button data-a="pair"><kbd>L</kbd>goes with the last one</button>
      <button data-a="stage"><kbd>B</kbd>stage a box</button>
      <button data-a="pause"><kbd>P</kbd>${radio.paused ? "resume" : "pause"}</button>
    </div></div>`;
  $("#radioMain").querySelectorAll("[data-a]").forEach((b) =>
    (b.onclick = () => (b.dataset.a === "pause" ? radioPause() : radioActions[b.dataset.a]())));
  nowPeaks = await peaksOf(c.id);
}
let nowPeaks = null;

// ---------- decks ----------
const dk = { a: null, cands: [], sel: 0, cue: false, cueId: null, tape: [], showId: null, aPeaks: null };

async function deckStart(id) {
  radio.on = false; clearTimeout(radio.timer); air.show = null; clearTimeout(air.timer);
  const f = byId[id];
  try { await xfadeTo(id, clipStart(f, 60), 1.2); } catch (e) { return; }
  dk.a = id; dk.cue = false;
  if (dk.tape.at(-1)?.id !== id) dk.tape.push({ id, note: dk.tape.length ? "hard cut" : "" });
  react("listen", id);
  setLamp(true);
  mediaMeta(f);
  await computeCands();
}

async function computeCands() {
  const a = byId[dk.a];
  const info = await api.file(dk.a);
  const nb = new Map(info.neighbors.map((n, i) => [n.id, i]));
  const inTape = new Set(dk.tape.map((t) => t.id));
  const ideasInTape = new Set(dk.tape.map((t) => byId[t.id]?.idea_key).filter(Boolean));
  const scored = files.filter((f) => eligible(f) && f.id !== a.id && !inTape.has(f.id) && !st.buried.includes(f.id)
      && !(f.idea_key && ideasInTape.has(f.idea_key)))
    .map((f) => {
      let s = 0; const why = [];
      if (nb.has(f.id)) { s += 3 - nb.get(f.id) * 0.18; why.push("sounds near"); }
      const b1 = bpmOf(a), b2 = bpmOf(f);
      if (b1 && b2) {
        const r = b2 / b1, m = [1, 2, 0.5].find((x) => Math.abs(r / x - 1) < 0.04);
        if (m) { s += 1.4; why.push(`${Math.round(b2)} bpm${m === 1 ? "" : m === 2 ? " (double time)" : " (half time)"}`); }
      }
      const kc = keyCompat(keyOf(a), keyOf(f));
      if (kc) { s += 1.1; why.push(`${kc}: ${keyOf(f)}`); }
      if (s > 0 && f.year !== a.year) s += 0.25;
      if (s > 0 && !st.history[f.id]) s += 0.2;
      return { f, s, why };
    }).filter((x) => x.s > 0).sort((x, y) => y.s - x.s)
    .filter((x, i, arr) => !x.f.idea_key || arr.findIndex((y) => y.f.idea_key === x.f.idea_key) === i); // best version of each idea only
  let top = scored.slice(0, 5);
  if (!top.some((x) => x.f.year !== a.year)) {
    const other = scored.find((x) => x.f.year !== a.year);
    if (other) top = [...top.slice(0, 4), other];
  }
  top.forEach((x) => { if (x.f.year !== a.year) x.why.push(`${a.year} → ${x.f.year}`); });
  dk.cands = top; dk.sel = 0; dk.cueId = null;
  dk.aPeaks = await peaksOf(dk.a);
  renderDecks();
}

async function cue(on) {
  const sel = dk.cands[dk.sel]; if (!sel || !dk.a) return;
  const A = players[cur], B = players[cur ^ 1];
  if (on) {
    if (dk.cueId !== sel.f.id) { await load(B, sel.f.id, clipStart(sel.f, 60)); dk.cueId = sel.f.id; }
    B.g.gain.setValueAtTime(0, actx.currentTime);
    await B.a.play();
    ramp(B, levelOf(sel.f), 0.6); ramp(A, levelOf(byId[dk.a]) * 0.12, 0.6);
  } else {
    fadeOut(B, 0.6); ramp(A, levelOf(byId[dk.a]), 0.6); dk.cueId = null;
  }
  dk.cue = on;
  renderDecks();
}

async function commit() {
  const sel = dk.cands[dk.sel]; if (!sel) return;
  const A = players[cur], B = players[cur ^ 1];
  if (dk.cue && dk.cueId === sel.f.id) {
    ramp(B, levelOf(sel.f), MIX); fadeOut(A, MIX); cur ^= 1;
  } else {
    try { await xfadeTo(sel.f.id, clipStart(sel.f, 60), MIX); } catch (e) { return; }
  }
  dk.tape.push({ id: sel.f.id, note: "", why: sel.why.join(" · ") });
  dk.a = sel.f.id; dk.cue = false;
  react("listen", sel.f.id);
  mediaMeta(sel.f);
  await computeCands();
}

function renderDecks() {
  const a = byId[dk.a];
  if (a) {
    $("#deckA").innerHTML = `<div class="lbl"><span>DECK A</span><b>${dk.cue ? "DUCKED" : "LIVE"}</b></div>
      <h2>${esc(nameOf(a))}</h2>
      <div class="meta num">${fmtDate(a.date)} · ${bpmOf(a) ? Math.round(bpmOf(a)) + " bpm" : "?"} · ${esc(keyOf(a) || "key ?")} · ${fmtDur(a.duration)}</div>
      <div class="wave" style="height:70px"><canvas id="deckWave"></canvas></div><div class="time num"><span id="deckPos"></span><span></span></div>`;
  }
  $("#cueLbl").textContent = dk.cue ? "CUEING · Space to go back" : "←/→ pick · Space cue · Enter mix";
  $("#cands").innerHTML = dk.cands.length ? dk.cands.map((c, i) => `<li data-i="${i}" class="${i === dk.sel ? "sel" : ""}">
      <span class="n">${i + 1}</span><b>${esc(nameOf(c.f))}</b><span class="yr num">${c.f.year}</span>
      <span class="why">${esc(c.why.join(" · "))}</span></li>`).join("")
    : `<li><span></span><span class="why">${dk.a ? "Nothing close enough. Try another start." : ""}</span></li>`;
  $("#cands").querySelectorAll("li[data-i]").forEach((li) => (li.onclick = () => { dk.sel = +li.dataset.i; if (dk.cue) cue(true); renderDecks(); }));
  renderTape();
}

function renderTape() {
  const total = dk.tape.reduce((s, t) => s + (byId[t.id]?.duration || 0), 0);
  $("#tapeInfo").textContent = dk.tape.length ? `${dk.tape.length} tracks · ${fmtDur(total)} if played whole${dk.showId ? " · saved" : ""}` : "the tape is empty";
  $("#reel").innerHTML = dk.tape.map((t, i) => {
    const f = byId[t.id];
    const x = i ? `<div class="x" title="${esc(t.why || "")}">→${t.note ? `<em>${esc(t.note)}</em>` : ""}</div>` : "";
    return `${x}<div class="t"><b>${esc(nameOf(f))}</b><small class="num">${f.year} · ${bpmOf(f) ? Math.round(bpmOf(f)) : "?"} · ${esc(keyOf(f) || "")}</small></div>`;
  }).join("");
}

function openNote() {
  if (dk.tape.length < 2) return;
  $("#noteIn").classList.add("on");
  $("#noteText").value = dk.tape.at(-1).note || "";
  $("#noteText").focus();
}
$("#noteText").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { dk.tape.at(-1).note = e.target.value.trim(); $("#noteIn").classList.remove("on"); e.target.blur(); renderTape(); }
  if (e.key === "Escape") { $("#noteIn").classList.remove("on"); e.target.blur(); }
  e.stopPropagation();
});

async function saveTape() {
  if (!dk.tape.length) return;
  const old = st.shows.find((s) => s.id === dk.showId);
  const show = { id: dk.showId, name: $("#tapeName").value.trim() || `tape ${today()}`,
    tracks: dk.tape, airings: old?.airings || 0, created: old?.created };
  const saved = await api.p(P, "shows", "PUT", show);
  dk.showId = saved.id;
  $("#tapeName").value = saved.name;
  await refreshState();
  renderTape(); renderShows();
}

// seed search
$("#seedQ").addEventListener("input", (e) => {
  const q = e.target.value.trim().toLowerCase();
  const box = $("#seedResults");
  if (!q) { box.hidden = true; return; }
  const hits = files.filter((f) => eligible(f) && f.name.toLowerCase().includes(q)).slice(0, 30);
  box.innerHTML = hits.map((f) => `<div data-id="${f.id}">${esc(nameOf(f))} <span style="color:var(--dim)">${f.year}</span></div>`).join("") || "<div>no match</div>";
  box.hidden = false;
  box.querySelectorAll("[data-id]").forEach((d) => (d.onclick = () => { box.hidden = true; e.target.value = ""; deckStart(d.dataset.id); }));
});
$("#seedQ").addEventListener("keydown", (e) => e.stopPropagation());
$("#seedRandom").onclick = () => {
  const old = files.filter((f) => eligible(f) && ageYears(f) > 4 && !st.buried.includes(f.id));
  deckStart(old[Math.floor(Math.random() * old.length)].id);
};
$("#seedRadio").onclick = () => radio.cur ? deckStart(radio.cur.id) : null;
$("#saveTape").onclick = saveTape;
$("#clearTape").onclick = () => { dk.tape = dk.a ? [{ id: dk.a, note: "" }] : []; dk.showId = null; $("#tapeName").value = ""; renderTape(); };

// ---------- shows / air ----------
const air = { show: null, i: 0, len: 60, timer: null, tok: 0 };

function renderShows() {
  const list = [...st.shows].sort((a, b) => (b.updated || "").localeCompare(a.updated || ""));
  $("#showList").innerHTML = list.length ? list.map((s) => {
    const total = s.tracks.reduce((n, t) => n + (byId[t.id]?.duration || 0), 0);
    const years = [...new Set(s.tracks.map((t) => byId[t.id]?.year))].sort().join(", ");
    return `<div class="show" data-id="${s.id}">
      <h2>${esc(s.name)}</h2>
      <div class="meta num">${s.tracks.length} tracks · ${fmtDur(total)} · ${years} · aired ${s.airings || 0}×${s.last_aired ? ` (last ${s.last_aired.slice(0, 10)})` : ""}</div>
      <ol>${s.tracks.slice(0, 14).map((t) => `<li><b>${esc(nameOf(byId[t.id] || { stem: t.id }))}</b>${t.note ? ` → ${esc(t.note)}` : ""}</li>`).join("")}</ol>
      <div class="acts">
        <button class="btn hot" data-a="air60">air it (60 s each)</button>
        <button class="btn" data-a="airfull">air whole tracks</button>
        <button class="btn" data-a="edit">open on the decks</button>
        <a class="btn" href="/api/p/${P}/m3u/${s.id}" download="${esc(s.name)}.m3u">.m3u</a>
      </div></div>`;
  }).join("") : `<p class="empty">No shows yet. Build a tape on the decks (2) and save it. A show you keep re-airing, without wanting to change the order, is probably a record.</p>`;
  $("#showList").querySelectorAll(".show").forEach((el) => el.querySelectorAll("[data-a]").forEach((b) => (b.onclick = () => {
    const s = st.shows.find((x) => x.id === el.dataset.id);
    if (b.dataset.a === "air60") airShow(s, 60);
    if (b.dataset.a === "airfull") airShow(s, Infinity);
    if (b.dataset.a === "edit") { dk.tape = s.tracks.map((t) => ({ ...t })); dk.showId = s.id; $("#tapeName").value = s.name; setMode("decks"); deckStart(s.tracks.at(-1).id); }
  })));
}

async function airShow(show, len) {
  ensureAudio();
  radio.on = false; clearTimeout(radio.timer);
  Object.assign(air, { show, i: 0, len });
  await api.p(P, `shows/${show.id}/aired`, "POST");
  await refreshState();
  renderShows();
  airPlay();
}
async function airPlay() {
  const tok = ++air.tok;
  clearTimeout(air.timer);
  const t = air.show?.tracks[air.i];
  if (!t) { fadeOut(players[cur], 3); setLamp(false); renderAiring(true); air.show = null; return; }
  const f = byId[t.id];
  const start = air.len === Infinity ? 0 : clipStart(f, air.len);
  let p;
  try { p = await xfadeTo(t.id, start, 3); } catch (e) { if (e.message === "superseded") return; air.i++; return airPlay(); }
  if (tok !== air.tok) return;
  react("listen", t.id);
  setLamp(true);
  mediaMeta(f);
  renderAiring();
  const dur = Math.min(air.len, (p.a.duration || 60) - start);
  air.timer = setTimeout(() => { air.i++; airPlay(); }, Math.max(4, dur - 3) * 1000);
}
function renderAiring(done = false) {
  const el = $("#airing");
  if (!air.show) { el.classList.remove("on"); return; }
  el.classList.add("on");
  const t = air.show.tracks[air.i], f = t && byId[t.id];
  el.innerHTML = done ? `<b>${esc(air.show.name)}</b> is over. Anything to change in the order?` :
    `<div style="color:var(--red);font-weight:800;letter-spacing:.14em;font-size:12px">ON AIR · ${esc(air.show.name)} · ${air.i + 1}/${air.show.tracks.length}</div>
     <h2 style="font-size:34px;margin:8px 0 4px;letter-spacing:-.03em">${esc(nameOf(f))}</h2>
     <div style="color:var(--dim)">${t.note ? `→ ${esc(t.note)}` : t.why ? esc(t.why) : ""}</div>
     <div style="margin-top:12px;display:flex;gap:8px"><button class="btn" id="airSkip">next track</button><button class="btn" id="airStop">stop</button></div>`;
  if (!done) {
    $("#airSkip").onclick = () => { air.i++; airPlay(); };
    $("#airStop").onclick = () => { stopAll(); renderAiring(); };
  }
}

// ---------- wrap up: the only place that writes to the vault ----------
const niceTitle = (f) => (f.is_stem ? f.folder : f.title || f.stem).replace(/[_]+/g, " ").trim();
const localISO = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19); };
const today = () => localISO().slice(0, 10);

function wrapItems() {
  const items = [];
  st.staged.forEach((s) => {
    const f = byId[s.id]; if (!f) return;
    items.push({ kind: "new", id: f.id, title: niceTitle(f), date: f.date, ableton: f.ableton_project, useAbleton: !!f.ableton_project,
      why: `staged on Station ${s.from} ${s.at.slice(0, 10)}`, checked: true });
  });
  st.shows.filter((sh) => sh.airings > 0).forEach((sh) => sh.tracks.forEach((t, i) => {
    const f = byId[t.id]; if (!f?.boxes?.length) return;
    const prev = i > 0 && byId[sh.tracks[i - 1].id], next = byId[sh.tracks[i + 1]?.id];
    const why = `aired on Station show "${sh.name}" between ${prev ? nameOf(prev) : "the top"} and ${next ? nameOf(next) : "the end"}`;
    f.boxes.forEach((box) => items.push({ kind: "line", id: f.id, box, why, checked: false }));
  }));
  return items;
}
function preview(it) {
  const f = byId[it.id];
  const line = `- ${today()} · [${f.name}](${fileUrl(f.path)}) · ${it.why}`;
  if (it.kind === "line") return `Shoeboxes/${it.box}/ → In the box:\n${line}`;
  const date = it.date.replace(/-/g, "");
  return `shoebox new "${it.title}" --date ${date}${it.useAbleton ? ` --ableton "${it.ableton}"` : ""}\n` +
    `→ makes Shoeboxes/${date} ${it.title}/ (stage: seed) and a LOG.md entry\n→ In the box:\n${line}`;
}
function openWrap() {
  const items = wrapItems();
  const dlg = $("#wrap");
  const draw = () => {
    dlg.innerHTML = `<h2>Wrap up the session</h2>
      <p>Nothing has been written to the vault yet. Tick what should go into shoeboxes; each box below shows exactly what will be written. Audio is linked, never copied.</p>
      ${items.length ? items.map((it, i) => `<div class="item"><input type="checkbox" data-i="${i}" ${it.checked ? "checked" : ""}>
        <div>${it.kind === "new" ? `<b>New box</b> for ${esc(nameOf(byId[it.id]))} <input type="text" data-t="${i}" value="${esc(it.title)}">
          ${it.ableton ? `<label style="color:var(--dim);font-size:12px"><input type="checkbox" data-ab="${i}" ${it.useAbleton ? "checked" : ""}> link the matched Ableton project (${esc(it.ableton.split("/").pop())})</label>` : ""}
          <button class="btn" data-un="${i}" style="padding:2px 8px;font-size:12px;margin-left:6px">unstage</button>`
          : `<b>Line</b> in ${esc(it.box)}`}
          <pre>${esc(preview(it))}</pre><div data-r="${i}"></div></div></div>`).join("")
        : `<p class="empty">Nothing staged. Press B on the radio to stage a sketch for a box; aired shows offer lines for tracks that already have one.</p>`}
      <div class="acts"><button class="btn" id="wrapCancel">close</button><button class="btn hot" id="wrapGo" ${items.some((x) => x.checked) ? "" : "disabled"}>write ticked items</button></div>`;
    dlg.querySelectorAll("[data-i]").forEach((c) => (c.onchange = () => { items[c.dataset.i].checked = c.checked; draw(); }));
    dlg.querySelectorAll("[data-t]").forEach((c) => (c.onchange = () => { items[c.dataset.t].title = c.value.trim() || items[c.dataset.t].title; draw(); }));
    dlg.querySelectorAll("[data-ab]").forEach((c) => (c.onchange = () => { items[c.dataset.ab].useAbleton = c.checked; draw(); }));
    dlg.querySelectorAll("[data-un]").forEach((b) => (b.onclick = async () => { await react("unstage", items[b.dataset.un].id); items.splice(+b.dataset.un, 1); draw(); }));
    $("#wrapCancel").onclick = () => dlg.close();
    $("#wrapGo").onclick = async () => {
      $("#wrapGo").disabled = true;
      for (const [i, it] of items.entries()) {
        if (!it.checked) continue;
        const out = dlg.querySelector(`[data-r="${i}"]`);
        try {
          if (it.kind === "new") {
            const box = await api.newBox(it.title, it.date, it.useAbleton ? [it.ableton] : []);
            await api.drop(box.name, it.id, it.why);
            await react("unstage", it.id);
            out.innerHTML = `<span class="result">made ${esc(box.name)}</span>`;
          } else {
            const r = await api.drop(it.box, it.id, it.why);
            out.innerHTML = `<span class="result">${r.added ? "added" : "already there"}</span>`;
          }
          it.checked = false; it.done = true;
        } catch (e) { out.innerHTML = `<span class="err">${esc(e.message)}</span>`; }
      }
      files = await api.files(); byId = Object.fromEntries(files.map((f) => [f.id, f]));
    };
  };
  draw();
  dlg.showModal();
}
$("#wrapBtn").onclick = openWrap;

// ---------- chrome ----------
function setMode(m) {
  mode = m;
  document.querySelectorAll("nav.modes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
  document.querySelectorAll("section.view").forEach((s) => s.classList.toggle("on", s.id === m));
  if (m === "shows") renderShows();
}
document.querySelectorAll("nav.modes button").forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
$("#tuneIn").onclick = tuneIn;

function renderFoot() {
  const heard = Object.keys(st.history).length;
  $("#foot").innerHTML = `<span><b>${heard}</b> of ${files.filter(eligible).length} heard on air</span><span><b>${st.kept.length}</b> kept</span>
    <span><b>${st.buried.length}</b> buried</span><span><b>${st.pairs.length}</b> pairs</span><span><b>${st.shows.length}</b> shows</span>`;
  $("#wrapBtn").textContent = st.staged.length ? `wrap up · ${st.staged.length} staged` : "wrap up";
  $("#wrapBtn").classList.toggle("hot", st.staged.length > 0);
}

function mediaMeta(f) {
  if (!("mediaSession" in navigator) || !f) return;
  navigator.mediaSession.metadata = new MediaMetadata({ title: nameOf(f), artist: "Station", album: String(f.year) });
}
if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("nexttrack", () => (mode === "decks" ? commit() : radioActions.skip()));
  navigator.mediaSession.setActionHandler("pause", () => radioPause());
  navigator.mediaSession.setActionHandler("play", () => radioPause());
}

addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea") || $("#wrap").open || e.altKey || e.metaKey || e.ctrlKey) return;
  if (["1", "2", "3"].includes(e.key)) return setMode(["radio", "decks", "shows"][+e.key - 1]);
  if (mode === "radio") {
    const a = { Space: "skip", KeyK: "keep", KeyX: "bury", KeyL: "pair", KeyB: "stage" }[e.code];
    if (a) { e.preventDefault(); radioActions[a](); }
    if (e.code === "KeyP") radioPause();
  } else if (mode === "decks" && dk.a) {
    if (e.code === "ArrowRight" || e.code === "ArrowDown") { e.preventDefault(); dk.sel = (dk.sel + 1) % Math.max(1, dk.cands.length); if (dk.cue) cue(true); renderDecks(); }
    if (e.code === "ArrowLeft" || e.code === "ArrowUp") { e.preventDefault(); dk.sel = (dk.sel - 1 + dk.cands.length) % Math.max(1, dk.cands.length); if (dk.cue) cue(true); renderDecks(); }
    if (e.code === "Space") { e.preventDefault(); cue(!dk.cue); }
    if (e.code === "Enter") { e.preventDefault(); commit(); }
    if (e.code === "Tab") { e.preventDefault(); openNote(); }
    if (e.code === "Backspace" && dk.tape.length > 1) { e.preventDefault(); dk.tape.pop(); renderTape(); }
  }
});
$("#stems").onchange = () => { renderFoot(); if (dk.a) computeCands(); };

onPause(() => { stopAll(); renderAiring(); if (radio.cur) renderNow(); });

// progress loop
function frame() {
  const p = players[cur];
  if (p && mode === "radio" && radio.cur && nowPeaks) {
    const c = $("#nowWave");
    if (c && p.id === radio.cur.id) {
      drawPeaks(c, nowPeaks, { progress: p.a.currentTime / (p.a.duration || 1), color: "#5b3f36", played: "#ffb547" });
      $("#nowPos").textContent = `${fmtDur(p.a.currentTime)} / ${fmtDur(p.a.duration)}`;
    }
  }
  if (p && mode === "decks" && dk.a && dk.aPeaks) {
    const A = players.find((x) => x.id === dk.a) || p;
    const c = $("#deckWave");
    if (c) {
      drawPeaks(c, dk.aPeaks, { progress: A.a.currentTime / (A.a.duration || 1), color: "#5b3f36", played: "#ff3b2f" });
      $("#deckPos").textContent = `${fmtDur(A.a.currentTime)} / ${fmtDur(A.a.duration)}`;
    }
  }
  requestAnimationFrame(frame);
}

// ---------- boot ----------
files = await api.files();
byId = Object.fromEntries(files.map((f) => [f.id, f]));
const louds = files.map((f) => f.loudness).filter((x) => x != null).sort((a, b) => a - b);
TARGET = louds[Math.floor(louds.length / 2)] ?? -18;
await refreshState();
renderShows();
requestAnimationFrame(frame);
