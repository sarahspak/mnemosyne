import { api, audioUrl, drawPeaks, fmtDur, fmtDate, bpmOf, keyOf, onPause } from "/shared/bounce.js";

const P = "05-compost";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const LOOP_KEYS = ["Digit1", "Digit2", "Digit3", "Digit4", "Digit5", "Digit6", "Digit7", "Digit8"];
const HIT_KEYS = ["KeyQ", "KeyW", "KeyE", "KeyR", "KeyT", "KeyY", "KeyU", "KeyI"];
const keyLabel = (code) => code.replace(/^Digit|^Key/, "").toLowerCase();

let files = {}, clock = {}, heapInfo = null, sel = null, harvest = null, kept = new Set(), plan = null;
let sortBy = "deep", kind = "all", onlyHeap = true, query = "", chipsOn = new Set(), group = "parent";
let soilData = null, chosen = new Set();

// ---------- character: type words from the name + what the audio sounds like ----------
let pct = {};
function percentiles(fs) {
  const q = (k, p) => { const v = fs.map((f) => f[k]).filter((x) => x != null).sort((a, b) => a - b); return v[Math.floor(p * (v.length - 1))]; };
  pct = { b25: q("brightness", .25), b75: q("brightness", .75), o25: q("onset_rate", .25), o75: q("onset_rate", .75), fl80: q("flatness", .8), lo75: q("low", .75) };
}
function character(f) {
  const c = new Set((f.type_words || []).filter((w) => !["stems", "idea", "demo", "master"].includes(w)));
  if (f.brightness != null) { if (f.brightness < pct.b25) c.add("dark"); if (f.brightness > pct.b75) c.add("bright"); }
  if (f.onset_rate != null) { if (f.onset_rate > pct.o75) c.add("busy"); if (f.onset_rate < pct.o25) c.add("sparse"); }
  if (f.flatness != null && f.flatness > pct.fl80) c.add("noisy");
  if (f.low != null && f.low > pct.lo75) c.add("bassy");
  if (f.is_stem) c.add("stem");
  return [...c];
}

// ---------- load ----------
async function load() {
  const [fs, h] = await Promise.all([api.files(), api.p(P, "heap")]);
  files = Object.fromEntries(fs.map((f) => [f.id, f]));
  heapInfo = h;
  clock = Object.fromEntries(h.files.map((x) => [x.id, x]));
  percentiles(fs);
  for (const f of fs) f.char = character(f);
  renderStats();
  renderChips();
  renderHeap();
}

function renderStats() {
  const all = Object.values(clock);
  const heap = all.filter((x) => x.in_heap).length;
  const harvested = all.filter((x) => x.harvested).length;
  $("#stats").innerHTML = `<b>${heap}</b> of ${all.length} in the heap (untouched &gt; 6 months) · <b>${all.length - heap}</b> fresh · <b>${harvested}</b> harvested · pantry → ${esc(heapInfo.pantry)}${heapInfo.pantry_exists ? "" : " <i>(made on first export)</i>"}`;
}

function renderChips() {
  const count = {};
  for (const f of Object.values(files)) for (const c of f.char) count[c] = (count[c] || 0) + 1;
  const top = Object.entries(count).sort((a, b) => b[1] - a[1]).slice(0, 26);
  $("#chips").innerHTML = top.map(([c, n]) => `<button class="chip ${chipsOn.has(c) ? "on" : ""}" data-c="${esc(c)}">${esc(c)} <small>${n}</small></button>`).join("");
}

const yrs = (days) => (days == null ? "–" : days > 365 ? `${(days / 365.25).toFixed(1)} y` : `${Math.round(days / 30)} mo`);
function decayColor(days) {
  const t = Math.min(1, (days || 0) / (365.25 * 7));
  const a = [155, 191, 79], b = [92, 58, 28];
  const c = a.map((v, i) => Math.round(v + (b[i] - v) * t));
  return `rgb(${c})`;
}
function depthBg(days) {
  const t = Math.min(1, (days || 0) / (365.25 * 7));
  const a = [46, 36, 22], b = [16, 12, 8];
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t))})`;
}

function visible() {
  let fs = Object.values(files);
  if (onlyHeap) fs = fs.filter((f) => clock[f.id]?.in_heap);
  if (kind !== "all") fs = fs.filter((f) => (kind === "stem" ? f.is_stem : !f.is_stem));
  if (chipsOn.size) fs = fs.filter((f) => [...chipsOn].every((c) => f.char.includes(c)));
  if (query) fs = fs.filter((f) => f.name.toLowerCase().includes(query));
  const age = (f) => clock[f.id]?.age ?? 0;
  const by = { deep: (a, b) => age(b) - age(a), shallow: (a, b) => age(a) - age(b), bpm: (a, b) => (bpmOf(a) ?? 999) - (bpmOf(b) ?? 999), name: (a, b) => a.name.localeCompare(b.name) }[sortBy];
  return fs.sort(by);
}

function renderHeap() {
  const fs = visible();
  $("#heap").innerHTML = fs.map((f) => {
    const c = clock[f.id];
    const w = Math.min(100, ((c?.age || 0) / (365.25 * 7)) * 100);
    const st = c?.harvested ? "✿" : c?.sliced ? "◐" : "";
    return `<div class="hrow ${sel === f.id ? "sel" : ""}" data-id="${f.id}" style="background:${depthBg(c?.age)}">
      <div class="decay"><i style="width:${w}%;background:${decayColor(c?.age)}"></i></div>
      <div class="nm"><span class="st">${st}</span>${esc(f.is_stem ? (f.stem_group || "") + " / " + (f.stem_track || f.name) : f.name)}<small>${esc(f.char.slice(0, 4).join(" "))}</small></div>
      <div class="bp">${bpmOf(f) ? bpmOf(f) + (f.bpm ? "" : "?") : ""}</div>
      <div class="age">${yrs(c?.age)}</div></div>`;
  }).join("") || `<p class="empty" style="padding:14px">nothing matches</p>`;
}

// ---------- the bench ----------
const full = $("#full");
let listened = 0, lastT = null, peaks = [];

async function openBench(id) {
  sel = id; harvest = null; kept = new Set(); plan = null; stopAll();
  full.pause(); full.src = audioUrl(id); listened = 0; lastT = null;
  document.querySelectorAll(".hrow.sel").forEach((r) => r.classList.remove("sel"));
  document.querySelector(`.hrow[data-id="${id}"]`)?.classList.add("sel");
  peaks = await api.peaks(id).catch(() => []);
  const cached = await api.p(P, `slices/${id}`);
  if (cached.slices) harvest = cached; // sliced before: show its pads
  renderBench();
}

function renderBench() {
  const f = files[sel], c = clock[sel];
  if (!f) return;
  const k = keyOf(f);
  $("#bench").innerHTML = `<h2>${esc(f.name)}</h2>
    <div class="meta">${fmtDate(f.date)} · ${fmtDur(f.duration)} · ${bpmOf(f) ?? "?"} bpm${f.bpm ? "" : " (estimated)"}${k ? " · " + esc(k) + (f.key ? "" : "?") : ""} · <b>untouched ${yrs(c?.age)}</b>${f.is_stem ? " · stem" : ""}</div>
    <div class="wave" id="wave"><canvas id="wc"></canvas>${regions()}</div>
    <div class="row"><button id="pf">▶ listen</button><span class="dim" id="lt">${c?.in_heap ? "10 s of listening takes it out of the heap" : "fresh: touched recently"}</span><span class="grow"></span>
      <button id="hv" class="primary">${harvest ? "slice again" : "harvest ⟶"}</button></div>
    <div id="padArea">${harvest ? padsHtml() : ""}</div>`;
  drawWave();
  $("#pf").onclick = () => (full.paused ? full.play() : full.pause());
  $("#hv").onclick = doHarvest;
  $("#wave").onclick = (e) => { const r = e.currentTarget.getBoundingClientRect(); if (full.duration) { full.currentTime = ((e.clientX - r.left) / r.width) * full.duration; full.play(); } };
  if (harvest) bindPads();
}

function regions() {
  if (!harvest || !files[sel]?.duration) return "";
  const D = files[sel].duration;
  return harvest.slices.map((s) => s.kind === "loop"
    ? `<div class="reg" style="left:${(s.start / D) * 100}%;width:${(s.dur / D) * 100}%"><span>${s.name.slice(4)}</span></div>`
    : `<div class="hitm" style="left:${(s.start / D) * 100}%"></div>`).join("");
}

function drawWave() {
  const cv = $("#wc"); if (!cv) return;
  drawPeaks(cv, peaks, { color: "#6b5a40", played: "#e09a3e", progress: full.duration ? full.currentTime / full.duration : 0 });
}

function padsHtml() {
  const loops = harvest.slices.filter((s) => s.kind === "loop"), hits = harvest.slices.filter((s) => s.kind === "hit");
  const pad = (s, code) => `<div class="pad ${s.kind} ${kept.has(s.name) ? "kept" : ""}" data-n="${s.name}" data-code="${code}">
      <div class="keep" data-keep="${s.name}" title="keep (shift + key)">${kept.has(s.name) ? "✓" : ""}</div>
      <span class="k">${keyLabel(code)}</span><span>${esc(s.label)}<br><span style="opacity:.7">@ ${fmtDur(s.start)}</span></span></div>`;
  return `<div class="padsLabel">loops at ${harvest.bpm} bpm (${esc(harvest.bpm_source)}), snapped to beats · keys 1–8 · press again to stop</div>
    <div class="pads">${loops.map((s, i) => pad(s, LOOP_KEYS[i])).join("")}</div>
    <div class="padsLabel">one-shot hits, low to high · keys q–i · shift + key or the ring keeps a pad</div>
    <div class="pads">${hits.map((s, i) => pad(s, HIT_KEYS[i])).join("")}</div>
    <div class="plan" id="plan">${planHtml()}</div>`;
}

function planHtml() {
  if (!kept.size) return `<span class="dim">keep some pads, then export them into the pantry as 24-bit WAVs at ${harvest.sample_rate / 1000} kHz</span>`;
  if (!plan) return `<span class="dim">…</span>`;
  return `<div>${plan.files.length} file${plan.files.length > 1 ? "s" : ""} into <b>${esc(plan.folder)}/</b>${plan.pantry_exists ? "" : " <i class='dim'>(the pantry folder is made now)</i>"}</div>
    ${plan.files.map((p) => `<div class="f">→ <b>${esc(p.file.split("/").pop())}</b></div>`).join("")}
    <div class="f">→ <b>_compost.json</b> (parent path, offsets, bpm)</div>
    <div class="row"><span class="grow"></span><button id="ex" class="primary">export ${plan.files.length} to the pantry</button></div>
    <div id="exDone" class="done"></div>`;
}

let planSeq = 0;
async function refreshPlan() {
  const mine = ++planSeq;
  const p = kept.size ? await api.p(P, "export-plan", "POST", { id: sel, keep: [...kept] }) : null;
  if (mine !== planSeq) return; // a newer keep toggle is already on its way
  plan = p;
  $("#plan").innerHTML = planHtml();
  const ex = $("#ex");
  if (ex) ex.onclick = doExport;
}

function bindPads() {
  document.querySelectorAll(".pad").forEach((p) => {
    p.onclick = (e) => {
      if (e.target.closest("[data-keep]") || e.shiftKey) return toggleKeep(p.dataset.n);
      trigger(p.dataset.n);
    };
  });
  refreshPlan();
}

function toggleKeep(n) {
  kept.has(n) ? kept.delete(n) : kept.add(n);
  const p = document.querySelector(`.pad[data-n="${n}"]`);
  p.classList.toggle("kept", kept.has(n));
  p.querySelector(".keep").textContent = kept.has(n) ? "✓" : "";
  refreshPlan();
}

async function doHarvest() {
  const b = $("#hv"); b.disabled = true; b.textContent = "chopping…";
  try {
    harvest = await api.p(P, "harvest", "POST", { id: sel, again: !!harvest });
    buffers = {};
    clock[sel] = { ...clock[sel], in_heap: false, age: 0, sliced: true };
    kept = new Set();
    renderBench(); renderStats(); renderHeap();
  } catch (err) { b.textContent = "failed: " + err.message; }
}

async function doExport() {
  const b = $("#ex"); b.disabled = true;
  try {
    const r = await api.p(P, "export", "POST", { id: sel, keep: [...kept] });
    $("#exDone").textContent = `✿ wrote ${r.written.length} file${r.written.length > 1 ? "s" : ""} to ${r.folder}`;
    clock[sel] = { ...clock[sel], harvested: true, in_heap: false, age: 0 };
    heapInfo.pantry_exists = true;
    renderStats(); renderHeap();
  } catch (err) { $("#exDone").textContent = "failed: " + err.message; b.disabled = false; }
}

// ---------- Web Audio for the slices ----------
let ctx = null, buffers = {}, loopSrc = null, loopName = null;
const ac = () => (ctx ??= new AudioContext());
async function buffer(url) {
  if (!buffers[url]) buffers[url] = fetch(url).then((r) => r.arrayBuffer()).then((b) => ac().decodeAudioData(b));
  return buffers[url];
}
async function trigger(n) {
  const s = harvest.slices.find((x) => x.name === n);
  const url = `/api/p/${P}/slice/${sel}/${n}.wav`;
  full.pause();
  if (s.kind === "loop") {
    if (loopName === n) return stopLoop();
    stopLoop();
    const buf = await buffer(url);
    loopSrc = ac().createBufferSource(); loopSrc.buffer = buf; loopSrc.loop = true; loopSrc.connect(ac().destination); loopSrc.start();
    loopName = n; flash(n, true);
  } else {
    const buf = await buffer(url);
    const src = ac().createBufferSource(); src.buffer = buf; src.connect(ac().destination); src.start();
    flash(n, true); setTimeout(() => flash(n, false), Math.max(120, buf.duration * 1000));
  }
}
function flash(n, on) { document.querySelector(`.pad[data-n="${n}"]`)?.classList.toggle("playing", on); }
function stopLoop() { if (loopSrc) { loopSrc.stop(); flash(loopName, false); } loopSrc = null; loopName = null; }
function stopAll() { stopLoop(); }
async function playUrl(url) {
  stopAll(); full.pause();
  const buf = await buffer(url);
  const src = ac().createBufferSource(); src.buffer = buf; src.connect(ac().destination); src.start();
}
onPause(stopAll);

// full sketch: the clock resets after 10 s of listening
full.addEventListener("timeupdate", () => {
  if (lastT != null && !full.paused) listened += Math.max(0, Math.min(1, full.currentTime - lastT));
  lastT = full.currentTime;
  drawWave();
  if (listened >= 10 && clock[sel]?.in_heap) {
    clock[sel] = { ...clock[sel], in_heap: false, age: 0 };
    api.p(P, "touch", "POST", { id: sel });
    $("#lt").textContent = "out of the heap: you listened";
    renderStats(); renderHeap();
  }
});
full.addEventListener("play", () => { stopLoop(); $("#pf") && ($("#pf").textContent = "❚❚ pause"); });
full.addEventListener("pause", () => { $("#pf") && ($("#pf").textContent = "▶ listen"); });
full.addEventListener("seeked", () => (lastT = full.currentTime));

// ---------- the soil ----------
async function loadSoil() {
  soilData = await api.p(P, "soil");
  $("#pantryPath").textContent = `pantry: ${soilData.pantry}`;
  renderSoil();
}
function packet(x) {
  const f = files[x.id];
  const loops = x.exported.filter((e) => e.kind === "loop"), hits = x.exported.filter((e) => e.kind === "hit");
  return `<div class="packet ${chosen.has(x.id) ? "chosen" : ""}" data-id="${x.id}">
    <label class="use" title="use in a new piece"><input type="checkbox" data-use="${x.id}" ${chosen.has(x.id) ? "checked" : ""}></label>
    <div class="pn">${esc(f?.name)}</div>
    <div class="pm">${fmtDate(f?.date)} · ${loops.length} loops · ${hits.length} hits · ${esc(f?.char.slice(0, 4).join(" "))}${x.missing ? ` · ${x.missing} missing on disk` : ""}</div>
    ${x.exported.map((e) => `<div class="sl"><button data-play="${esc(e.file)}">▶</button><span class="${e.kind === "loop" ? "lp" : "ht"}">${esc(e.file.split("/").pop().split("__").pop())}</span></div>`).join("")}
  </div>`;
}
function renderSoil() {
  const ps = soilData.parents;
  if (!ps.length) { $("#soil").innerHTML = `<p class="empty">Nothing harvested yet. Go to the heap, pick something old, harvest it, keep a few pads and export them.</p>`; return updateNewPiece(); }
  if (group === "parent") $("#soil").innerHTML = `<div class="packets">${ps.map(packet).join("")}</div>`;
  else {
    const by = {};
    for (const x of ps) for (const c of (files[x.id]?.char.length ? files[x.id].char : ["(no character)"])) (by[c] ??= []).push(x);
    $("#soil").innerHTML = Object.entries(by).sort((a, b) => b[1].length - a[1].length)
      .map(([c, xs]) => `<h3>${esc(c)}</h3><div class="packets">${xs.map(packet).join("")}</div>`).join("");
  }
  updateNewPiece();
}
function updateNewPiece() {
  $("#newPiece").disabled = !chosen.size;
  $("#newPiece").textContent = `new piece from compost${chosen.size ? ` (${chosen.size} parent${chosen.size > 1 ? "s" : ""})` : ""}…`;
}
$("#soil").addEventListener("click", (e) => {
  const pl = e.target.closest("[data-play]");
  if (pl) return playUrl(`/api/p/${P}/pantry?path=${encodeURIComponent(pl.dataset.play)}`);
  const u = e.target.closest("[data-use]");
  if (u) { u.checked ? chosen.add(u.dataset.use) : chosen.delete(u.dataset.use); renderSoil(); }
});

// new piece → shoebox
let preview = null;
async function refreshPiece() {
  preview = await api.p(P, "piece-preview", "POST", { title: $("#pTitle").value, parents: [...chosen] });
  $("#pPreview").textContent = [
    `1. shoebox new "${preview.title}" --date ${preview.date.replace(/-/g, "")}`,
    "   which writes:", ...preview.cli.map((l) => "   " + l),
    preview.exists ? `   (“${preview.box}” exists already: the CLI will make “${preview.box} 2”)` : "",
    "", `2. then append to ${preview.box}.md:`,
    ...preview.lines.map((l) => `   ## ${l.section}  ←  ${l.line}`),
  ].filter((l) => l !== "").join("\n");
}
$("#newPiece").onclick = () => {
  $("#pTitle").value = ""; $("#pResult").textContent = ""; $("#pGo").disabled = false;
  $("#sheet").classList.remove("hidden"); $("#pTitle").focus(); refreshPiece();
};
$("#pTitle").addEventListener("input", refreshPiece);
$("#pCancel").onclick = () => $("#sheet").classList.add("hidden");
$("#pGo").onclick = async () => {
  if (!$("#pTitle").value.trim()) { $("#pResult").textContent = "give it a working title first"; return; }
  $("#pGo").disabled = true;
  try {
    await refreshPiece();
    const box = await api.newBox(preview.title, preview.date, []);
    let n = 0;
    for (const l of preview.lines) { const r = await api.append(box.name, l.section, l.line); if (r.added) n++; }
    $("#pResult").innerHTML = `made <b>${esc(box.name)}</b> and linked ${n} parent${n === 1 ? "" : "s"} under Threads · <a style="color:var(--moss)" href="${esc(box.obsidian)}">open in Obsidian</a>`;
    chosen = new Set(); renderSoil();
  } catch (err) { $("#pResult").textContent = "failed: " + err.message; $("#pGo").disabled = false; }
};

// ---------- controls & keys ----------
document.querySelectorAll("nav button").forEach((b) => (b.onclick = () => {
  document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("on", x === b));
  $("#heapView").classList.toggle("hidden", b.dataset.tab !== "heap");
  $("#soilView").classList.toggle("hidden", b.dataset.tab !== "soil");
  if (b.dataset.tab === "soil") loadSoil();
}));
$("#heap").addEventListener("click", (e) => { const r = e.target.closest(".hrow"); if (r) openBench(r.dataset.id); });
$("#chips").addEventListener("click", (e) => {
  const c = e.target.closest(".chip"); if (!c) return;
  chipsOn.has(c.dataset.c) ? chipsOn.delete(c.dataset.c) : chipsOn.add(c.dataset.c);
  renderChips(); renderHeap();
});
$("#sort").onchange = (e) => { sortBy = e.target.value; renderHeap(); };
$("#kind").onchange = (e) => { kind = e.target.value; renderHeap(); };
$("#onlyHeap").onchange = (e) => { onlyHeap = e.target.checked; renderHeap(); };
$("#q").oninput = (e) => { query = e.target.value.trim().toLowerCase(); renderHeap(); };
$("#group").onchange = (e) => { group = e.target.value; renderSoil(); };

window.addEventListener("keydown", (e) => {
  if (e.target.matches?.("input, select, textarea") || !$("#sheet").classList.contains("hidden")) return;
  if (e.code === "Space") { e.preventDefault(); if (loopSrc) stopAll(); else if (sel) (full.paused ? full.play() : full.pause()); return; }
  if (!harvest) return;
  const li = LOOP_KEYS.indexOf(e.code), hi = HIT_KEYS.indexOf(e.code);
  const list = li >= 0 ? harvest.slices.filter((s) => s.kind === "loop") : hi >= 0 ? harvest.slices.filter((s) => s.kind === "hit") : null;
  const s = list?.[li >= 0 ? li : hi];
  if (!s) return;
  e.preventDefault();
  e.shiftKey ? toggleKeep(s.name) : trigger(s.name);
});

load();
