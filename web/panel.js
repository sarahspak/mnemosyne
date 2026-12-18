// panels builder: the selected family's panel in #family (requirements 12–15, 19 split, 21 rename).
// The ladder, A/B with Tab, S star, L play the line, maybe-related, link confirm/reject, the adopt sheet.
import { api, drawPeaks, fmtDur, fmtDate, bpmOf } from "./lib.js";
import { store, on, select, focusFile, reloadFamilies, reloadBoxes, familyFileIds, esc, yearCol, label, inField, modalOpen, toast } from "./store.js";
import * as player from "./player.js";
import * as library from "./library.js";

const $ = (s, el = document) => el.querySelector(s);
let el;               // #family
let F = null;         // the family on screen
let ab = { fam: null, a: null, b: null };   // A/B pair (file ids)
let line = null;      // playLine handle
let lastPlaying = null;
// stem lists: the focused version's opens by itself; others open by hand (manual: list key → open?)
let stemsFam = null, focusRung = null;
const manual = new Map();

// ---------- small shared helpers (queue.js uses these too) ----------
const peaks = new Map();
export const peaksOf = (id) => {
  if (!peaks.has(id)) peaks.set(id, api.peaks(id).catch(() => []));
  return peaks.get(id);
};
export async function paintWave(c, progress = 0) {
  const p = await peaksOf(c.dataset.peaks);
  if (!c.isConnected) return;
  drawPeaks(c, p, { color: "rgba(124,155,165,0.55)", played: c.dataset.col || "#5cf2c8", progress });
}
export async function post(path, body) {
  try {
    return await api.post(path, body);
  } catch (e) {
    toast(`${path}: ${e.message.replace(/^\/api\/[^:]+: /, "")}`, true);
    throw e;
  }
}
export const strength = (c) => `<span class="p-str" title="strength ${(+c).toFixed(2)}"><i style="width:${Math.round(Math.min(1, c) * 100)}%"></i></span><span class="mono">${(+c).toFixed(2)}</span>`;
export const untouchedWords = (days) => {
  if (days == null) return "";
  const y = Math.floor(days / 365.25);
  return y >= 1 ? `untouched ${y} year${y > 1 ? "s" : ""}` : `untouched ${Math.round(days / 30)} months`;
};
const fileOf = (id) => store.byId.get(id);
const yearOf = (id) => fileOf(id)?.year || +String(fileOf(id)?.date || "").slice(0, 4);
const famTitle = (fileId) => store.famById.get(store.famOf.get(fileId))?.title || label(fileOf(fileId));
const rungOf = (id) => F?.rungs.find((r) => r.ids.includes(id) || r.main === id);
const rungOfStem = (id) => F?.rungs.find((r) => r.stems.includes(id));
const isStem = (id) => !!fileOf(id)?.is_stem || (!rungOf(id) && !!F?.loose_stems.includes(id));

export function init() {
  el = $("#family");
  el.addEventListener("click", onClick);
  el.addEventListener("keydown", onTitleKey);
  on("families", schedule);
  on("select", schedule);
  on("focus", paintFocus);
  on("playing", paintPlaying);
  addEventListener("keydown", onKey);
  render();
}

let pending = false;
function schedule() {
  if (pending) return;
  pending = true;
  queueMicrotask(() => { pending = false; render(); });
}

// ---------- rendering ----------
function verLabel(f, i) {
  if (!f) return "?";
  if (f.version) return f.version;
  return i === 0 ? "first" : "";
}

function render() {
  const prev = F?.id;
  F = store.famById.get(store.ui.selected) || null;
  if (!F) { el.innerHTML = ""; return; }
  const keepScroll = prev === F.id ? el.scrollTop : 0;
  const mains = F.rungs.map((r) => r.main);
  const members = new Set(familyFileIds(F));
  // a family opens on its starred version, else its newest; the map hears about it through `focus`
  const focusOk = store.ui.focus && members.has(store.ui.focus);
  const start = focusOk ? null : F.star && mains.includes(F.star) ? F.star : mains[mains.length - 1] || F.loose_stems[0];
  if (stemsFam !== F.id) { stemsFam = F.id; manual.clear(); }
  const fid = focusOk ? store.ui.focus : start;
  focusRung = (rungOf(fid) || rungOfStem(fid))?.main || null;
  if (ab.fam !== F.id || (ab.a && !members.has(ab.a) && !F.maybe.some((L) => L.to === ab.a)) || (ab.b && !members.has(ab.b) && !F.maybe.some((L) => L.to === ab.b))) {
    ab = { fam: F.id, a: mains.length > 1 ? mains[mains.length - 2] : mains[0] || null, b: mains.length > 1 ? mains[mains.length - 1] : null };
  }
  const bk = [F.bpm ? `${F.bpm} bpm` : "", F.key || ""].filter(Boolean).join(" · ");
  const dates = `${fmtDate(F.first)}${F.last && F.last !== F.first ? " – " + fmtDate(F.last) : ""}`;
  const counts = `${F.n_rungs ? `${F.n_rungs} version${F.n_rungs === 1 ? "" : "s"}` : "no mix"}${F.n_stems ? ` · ${F.n_stems} stem${F.n_stems === 1 ? "" : "s"}` : ""}`;
  const boxed = F.boxes?.length ? `<span class="p-boxed">▣ in ${F.boxes.map(esc).join(", ")}</span>`
    : F.adopted ? `<span class="p-boxed">▣ adopted as ${esc(F.adopted.box)}</span>` : "";
  const projects = (F.projects || []).map((p) => `<div class="p-proj mono dim" title="${esc(p)}">Live: ${esc(p.split("/").pop())}</div>`).join("");
  const rungs = F.rungs.map((r, i) => rungHtml(r, i) + (i < F.rungs.length - 1 ? between(r, F.rungs[i + 1]) : "")).join("");
  const nl = F.loose_stems.length;
  const loose = nl ? `<div class="p-loose"><button class="p-stemBtn${stemsOpen("loose") ? " on" : ""}" data-act="stems" data-id="loose"
      title="show or hide these stems">${nl} stem${nl === 1 ? "" : "s"}</button>
      <span class="dim">${F.rungs.length ? "with no mix found" : "no mix bounce found: only stems"}</span></div>${stemList("loose", F.loose_stems, null)}` : "";
  el.innerHTML = `<div class="p-head">
      <h2 class="p-title" data-act="rename" title="click to rename (files are never renamed)">${esc(F.title)}</h2>
      ${F.title !== F.auto_title ? `<div class="hint">from the files: ${esc(F.auto_title)}</div>` : ""}
      <div class="p-meta"><span class="mono">${dates}</span> · ${counts}${bk ? ` · <span class="mono">${esc(bk)}</span>` : ""}</div>
      <div class="p-meta dim">${untouchedWords(F.untouched_days)}${boxed ? " · " + boxed : ""}</div>
      ${projects}
      <div class="row">
        ${F.rungs.length ? `<button data-act="line" title="L: the busiest 15 s of each version, oldest to newest">▶ play the line <kbd>L</kbd></button>` : ""}
        ${boxed || store.library?.has_vault === false ? "" : `<button data-act="adopt" title="make a new shoebox for this song, after a preview">Adopt → shoebox…</button>`}
      </div>
      ${abBar()}
    </div>
    <div class="p-ladder">${rungs}</div>${loose}
    ${linksHtml()}${maybeHtml()}`;
  el.scrollTop = keepScroll;
  paintIn(el);
  if (start) focusFile(start);
  else paintFocus();
}

// paint the waveforms that are on screen (a closed stem list has none: it paints when it opens)
function paintIn(box) {
  box.querySelectorAll("canvas[data-peaks]").forEach((c) => { if (c.clientWidth) paintWave(c, progressFor(c.dataset.peaks)); });
}

function rungHtml(r, i) {
  const f = fileOf(r.main);
  const starred = F.star && r.ids.includes(F.star);
  const twins = r.ids.length > 1 ? `<span class="p-tw dim" title="${esc(r.ids.map((x) => fileOf(x)?.name).join("\n"))}">${r.ids.map((x) => fileOf(x)?.ext).join(" + ")}</span>` : "";
  const bpm = f ? bpmOf(f) : null;
  const ver = verLabel(f, i);
  return `<div class="p-rung${starred ? " starred" : ""}" data-id="${r.main}" style="--yc:${yearCol(yearOf(r.main))}">
    <div class="p-top"><b class="p-i">${i + 1}</b><span class="p-nm" title="${esc(f?.rel || f?.name)}">${esc(label(f))}</span>
      ${r.stems.length ? `<button class="p-stemBtn${stemsOpen(r.main) ? " on" : ""}" data-act="stems" data-id="${r.main}" title="show or hide the stems of this version">${r.stems.length} stem${r.stems.length === 1 ? "" : "s"}</button>` : ""}
      <span class="p-when mono">${fmtDate(r.date)}</span></div>
    <canvas data-peaks="${r.main}" data-col="${yearCol(yearOf(r.main))}" title="click to play from here"></canvas>
    <div class="p-btns">
      <button data-act="play" data-id="${r.main}" title="play">▶</button>
      <button class="p-star${starred ? " on" : ""}" data-act="star" data-id="${r.main}" title="the best version (S)">${starred ? "★" : "☆"}</button>
      <button class="p-slot${ab.a === r.main ? " a" : ""}" data-act="setA" data-id="${r.main}" title="A side of A/B">A</button>
      <button class="p-slot${ab.b === r.main ? " b" : ""}" data-act="setB" data-id="${r.main}" title="B side of A/B">B</button>
      <span class="mono dim">${fmtDur(f?.duration)}${bpm ? ` · ${bpm}` : ""}${ver ? ` · ${esc(ver)}` : ""}</span>${twins}
      ${F.rungs.length > 1 ? `<button class="p-split" data-act="split" data-id="${r.main}" title="this bounce is a different song: take it out of this family">split off</button>` : ""}
    </div>
    ${r.stems.length ? stemList(r.main, r.stems, r.main) : ""}
  </div>`;
}

const stemsOpen = (key) => (manual.has(key) ? manual.get(key) : key === "loose" || key === focusRung);

// A stem's short name: the part after its version's own name ("chorus" for "…_Cmin_VICTON_ chorus.wav").
// The scan's stem_track first (the part after "_ "), then the mix's name as a prefix (with or without the
// leading date), then what the stems in the list share; else the whole name.
const TRIM = /^[\s_\-–·.]+|[\s_\-–·.]+$/g;
const undated = (s) => s.replace(/^\d{8}[_ -]*/, "");
const after = (s, pre) => (pre && s.toLowerCase().startsWith(pre.toLowerCase()) ? s.slice(pre.length).replace(TRIM, "") : "") || null;
function sharedPrefix(names) {
  if (names.length < 2) return "";
  let p = names[0];
  for (const n of names) while (p && !n.toLowerCase().startsWith(p.toLowerCase())) p = p.slice(0, -1);
  return p.slice(0, p.search(/[\s_\-][^\s_\-]*$/) + 1);   // back to the last separator, so "drum fill" stays whole
}
function stemNames(ids, mixId) {
  const mix = fileOf(mixId)?.stem || "";
  const shared = sharedPrefix(ids.map((i) => fileOf(i)?.stem || ""));
  return new Map(ids.map((i) => {
    const f = fileOf(i), s = f?.stem || f?.name || i;
    return [i, f?.stem_track?.trim() || after(s, mix) || after(undated(s), undated(mix)) || after(s, shared) || label(f) || s];
  }));
}

function stemList(key, ids, mixId) {
  const names = stemNames(ids, mixId);
  return `<div class="p-stems${stemsOpen(key) ? " open" : ""}" data-stems="${key}">${ids.map((i) => {
    const f = fileOf(i);
    return `<div class="p-stem" data-act="playStem" data-id="${i}" title="${esc(f?.rel || f?.name)}">
      <button data-act="playStem" data-id="${i}" title="play this stem">▶</button><span class="nm">${esc(names.get(i))}</span>
      <canvas data-peaks="${i}" data-col="${yearCol(yearOf(i))}" title="click to play from here"></canvas><span class="mono dim">${fmtDur(f?.duration)}</span></div>`;
  }).join("")}</div>`;
}

function syncStems() {
  for (const box of el.querySelectorAll(".p-stems[data-stems]")) {
    const key = box.dataset.stems, open = stemsOpen(key);
    el.querySelector(`.p-stemBtn[data-id="${key}"]`)?.classList.toggle("on", open);
    if (open === box.classList.contains("open")) continue;
    box.classList.toggle("open", open);
    if (open) paintIn(box);
  }
}

const evidenceText = (L) => (L.evidence || []).map((e) => `${e.type} ${(+e.conf).toFixed(2)}: ${e.why}`).join("\n");
function verdictBtns(L) {
  const ok = `<button class="p-ok" data-act="confirm" data-a="${L.a}" data-b="${L.b}" title="yes, the same song">✓</button>`;
  const no = `<button class="p-no" data-act="reject" data-a="${L.a}" data-b="${L.b}" title="not linked (may split the family)">✗</button>`;
  if (L.verdict === "confirm") return `<span class="p-yours" title="you confirmed this">✓ yours</span>${no}`;
  if (L.verdict === "reject") return `<span class="p-yours no" title="you rejected this link; other links still hold these in one song">✗ yours</span>${ok}`;
  return ok + no;
}

function between(r1, r2) {
  const L = r1.next_link;
  const abBtn = `<button class="p-abBtn" data-act="ab" data-a="${r1.main}" data-b="${r2.main}" title="A/B these two (Tab switches)">⇅</button>`;
  if (!L) return `<div class="p-link none">${abBtn}<span class="why">no direct link: joined through another version</span></div>`;
  const main = L.evidence?.find((e) => e.type === L.type) || L.evidence?.[0];
  const more = L.evidence?.length > 1 ? ` <span class="dim">(+${L.evidence.length - 1})</span>` : "";
  return `<div class="p-link${L.verdict ? " " + L.verdict : ""}" title="${esc(evidenceText(L))}">${abBtn}
    ${strength(L.conf)}<span class="why"><b>${esc(L.type)}</b> · ${esc(main?.why || "")}${more}</span>${verdictBtns(L)}</div>`;
}

function linksHtml() {
  if (!F.links?.length) return "";
  const nm = (id) => esc(label(fileOf(id)));
  const rows = [...F.links].sort((a, b) => b.conf - a.conf).map((L) => `<div class="p-l${L.verdict ? " " + L.verdict : ""}" title="${esc(evidenceText(L))}">
      ${strength(L.conf)}<span class="nm">${nm(L.a)} ↔ ${nm(L.b)}<i> · ${esc(L.type)} · ${esc(L.evidence?.[0]?.why || "")}</i></span>${verdictBtns(L)}</div>`).join("");
  return `<details class="p-links"><summary class="lbl">all ${F.links.length} connection${F.links.length === 1 ? "" : "s"}</summary>${rows}</details>`;
}

function maybeHtml() {
  if (!F.maybe?.length) return "";
  const rows = F.maybe.map((L) => `<div class="p-m" data-fam="${esc(store.famOf.get(L.to) || "")}" title="${esc(evidenceText(L))}\n\nclick to open that song">
      <button class="p-abBtn" data-act="ab" data-a="${L.from}" data-b="${L.to}" title="A/B with this one">⇅</button>
      <span class="nm"><b>${esc(famTitle(L.to))}</b> · ${esc(label(fileOf(L.to)))}<i> · ${esc(L.type)} · ${esc(L.evidence?.[0]?.why || "")}</i></span>
      ${strength(L.conf)}
      <button class="p-ok" data-act="confirm" data-a="${L.from}" data-b="${L.to}" title="yes, the same song: join them">✓</button>
      <button class="p-no" data-act="reject" data-a="${L.from}" data-b="${L.to}" title="not related">✗</button></div>`).join("");
  return `<div class="p-maybe"><div class="lbl">maybe related</div>${rows}</div>`;
}

function abBar() {
  if (!ab.a) return "";
  const cur = player.current();
  const side = (slot) => {
    const id = ab[slot];
    if (!id) return `<span class="p-abS dim">${slot.toUpperCase()}: pick a version</span>`;
    const on = cur?.id === id && cur.playing ? " on" : "";
    return `<span class="p-abS ${slot}${on}" data-act="abPlay" data-id="${id}" title="${esc(fileOf(id)?.name)}"><b>${slot.toUpperCase()}</b> ${esc(label(fileOf(id)))}</span>`;
  };
  const off = ab.b ? offsetBetween(ab.a, ab.b) : 0;
  return `<div class="p-ab"><div class="lbl">A/B <kbd>Tab</kbd>${off ? ` <span class="dim">· aligned: B = A ${off >= 0 ? "+" : "−"}${Math.abs(off).toFixed(1)} s</span>` : ""}</div>${side("a")}${side("b")}</div>`;
}

// ---------- live bits (no full re-render) ----------
function paintFocus() {
  if (!F) return;
  const id = store.ui.focus;
  const r = id && rungOf(id);
  const fr = (r || (id && rungOfStem(id)))?.main || null;
  if (fr !== focusRung) {
    if (focusRung && manual.get(focusRung) === false) manual.delete(focusRung);
    focusRung = fr;
    if (fr) manual.delete(fr);
    syncStems();
  }
  el.querySelectorAll(".p-rung").forEach((x) => x.classList.toggle("focus", !!r && x.dataset.id === r.main));
  el.querySelectorAll(".p-stem").forEach((x) => x.classList.toggle("focus", x.dataset.id === id));
}

function progressFor(id) {
  const p = lastPlaying;
  return p && p.id === id && p.dur ? p.t / p.dur : 0;
}

function paintPlaying(p) {
  const was = lastPlaying?.id;
  lastPlaying = p || null;
  if (!F || !el.firstChild) return;
  const id = p?.id;
  if (was && was !== id) for (const c of el.querySelectorAll(`canvas[data-peaks="${was}"]`)) paintWave(c, 0);
  if (id) for (const c of el.querySelectorAll(`canvas[data-peaks="${id}"]`)) paintWave(c, p.dur ? p.t / p.dur : 0);
  el.querySelectorAll(".p-rung").forEach((x) => x.classList.toggle("playing", !!p?.playing && rungOf(id)?.main === x.dataset.id));
  el.querySelectorAll(".p-stem").forEach((x) => x.classList.toggle("playing", !!p?.playing && x.dataset.id === id));
  for (const s of el.querySelectorAll(".p-abS[data-id]")) s.classList.toggle("on", !!p?.playing && s.dataset.id === id);
  if (p?.playing && !raf) raf = requestAnimationFrame(tick);
}

// the player only says when playback starts or stops: follow the position ourselves while it plays
let raf = 0;
function tick() {
  raf = 0;
  const c = player.current();
  if (!F || !c) return;
  if (c.id !== lastPlaying?.id || c.playing !== lastPlaying?.playing) return paintPlaying(c);
  lastPlaying = c;
  for (const cv of el.querySelectorAll(`canvas[data-peaks="${c.id}"]`)) paintWave(cv, c.dur ? c.t / c.dur : 0);
  if (c.playing) raf = requestAnimationFrame(tick);
}

function paintAB() {
  const bar = $(".p-ab", el);
  if (bar) bar.outerHTML = abBar();
  el.querySelectorAll(".p-slot").forEach((b) => b.classList.toggle(b.dataset.act === "setA" ? "a" : "b",
    b.dataset.id === (b.dataset.act === "setA" ? ab.a : ab.b)));
}

// ---------- A/B ----------
// seconds to add to a time in `from` to land on the same music in `to` (the fingerprint offsets)
function offsetBetween(from, to) {
  if (!F || !from || !to) return 0;
  const A = new Set(rungOf(from)?.ids || [from]), B = new Set(rungOf(to)?.ids || [to]);
  const L = [...(F.links || []), ...(F.maybe || [])].find((l) => l.offset != null &&
    ((A.has(l.a) && B.has(l.b)) || (A.has(l.b) && B.has(l.a))));
  if (!L) return 0;
  return A.has(L.a) ? L.offset : -L.offset;
}

function abSwitch() {
  if (!F || !ab.a) return;
  const cur = player.current();
  let to = ab.a, at;
  if (cur && ab.b && (cur.id === ab.a || cur.id === ab.b)) {
    to = cur.id === ab.a ? ab.b : ab.a;
    at = (cur.t || 0) + offsetBetween(cur.id, to);
    const d = fileOf(to)?.duration;
    if (d && at > d - 0.25) at = 0;
    at = Math.max(0, at);
  } else if (cur && ab.b && cur.id) {
    // something else is playing: start A where that is, if they share audio
    const off = offsetBetween(cur.id, ab.a);
    if (off) at = Math.max(0, (cur.t || 0) + off);
  }
  line = null;
  player.play(to, at);
  if (rungOf(to)) focusFile(to);
  paintAB();
}

function setSlot(slot, id) {
  const other = slot === "a" ? "b" : "a";
  if (ab[other] === id) ab[other] = ab[slot];
  ab[slot] = id;
  paintAB();
}

// ---------- actions ----------
async function star(id) {
  const r = rungOf(id);
  if (!F || !r) return toast("Focus a version (not a stem) to star it");
  const already = F.star && r.ids.includes(F.star);
  try {
    await post("star", { family: familyFileIds(F), file: already ? null : r.main });
  } catch { return; }
  toast(already ? "Unstarred" : `★ ${label(fileOf(r.main))} is the best version`);
  await reloadFamilies();
}

async function split(id) {
  const r = rungOf(id);
  if (!r) return;
  const ids = [...r.ids, ...r.stems];
  // keep the panel on what's left of this family, not on the version leaving it
  if (ids.includes(store.ui.focus) || !store.ui.focus) focusFile(F.rungs.find((x) => x !== r)?.main);
  try { await post("split", { ids }); } catch { return; }
  toast(`Split off ${label(fileOf(r.main))}`);
  await reloadFamilies();
}

async function decide(a, b, verdict) {
  try { await post("decide", { pairs: [[a, b]], verdict }); } catch { return; }
  toast(verdict === "confirm" ? "Confirmed: same song" : "Rejected: not linked");
  await reloadFamilies();
}

function playLine() {
  if (!F?.rungs.length || library.cantPlay()) return;
  const cur = player.current();
  const ids = F.rungs.map((r) => r.main);
  if (line && cur?.playing && ids.includes(cur.id)) { line.stop(); line = null; return; }
  line = player.playLine(ids.map((id) => ({ id, at: fileOf(id)?.busiest || 0 })), { clip: 15 });
  toast(`Playing the line: ${ids.length} version${ids.length === 1 ? "" : "s"}, 15 s each`);
}

function rename() {
  const h = $(".p-title", el);
  if (!h || $("input", h)) return;
  h.innerHTML = `<input id="p-rename" value="${esc(F.title)}" spellcheck="false" placeholder="${esc(F.auto_title)}">`;
  const inp = $("#p-rename");
  inp.focus();
  inp.select();
  inp.addEventListener("blur", () => { if (inp.isConnected) render(); });
}

async function commitRename(value) {
  const famId = F.id, title = value.trim();
  if (title === F.title) return render();
  try { await post("title", { family: famId, title }); } catch { return render(); }
  toast(title ? `Renamed to “${title}” (files untouched)` : "Back to the title from the files");
  await reloadFamilies();
}

function onTitleKey(e) {
  if (e.target.id !== "p-rename") return;
  if (e.key === "Enter") { e.preventDefault(); const v = e.target.value; e.target.remove(); commitRename(v); }
  else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); e.target.remove(); render(); }
}

function onClick(e) {
  if (!F) return;
  const cv = e.target.closest("canvas[data-peaks]");
  if (cv) {
    const r = cv.getBoundingClientRect(), id = cv.dataset.peaks, d = fileOf(id)?.duration || 0;
    line = null;
    player.play(id, ((e.clientX - r.left) / r.width) * d);
    if (!isStem(id)) focusFile(id);
    return;
  }
  const b = e.target.closest("[data-act]");
  const act = b?.dataset.act;
  if (!b) {
    const m = e.target.closest(".p-m");
    if (m?.dataset.fam) return select(m.dataset.fam);
    const rung = e.target.closest(".p-rung");
    if (rung) return focusFile(rung.dataset.id);
    return;
  }
  const id = b.dataset.id;
  if (act === "rename") return rename();
  if (act === "play") {
    line = null;
    if (rungOf(id) && id !== ab.a && id !== ab.b) setSlot("a", id);
    player.play(id);
    return focusFile(id);
  }
  if (act === "playStem") {   // a stem plays in the deck; the version in focus stays the mix
    line = null;
    const c = player.current();
    return c?.id === id ? player.toggle() : player.play(id);
  }
  if (act === "stems") {
    manual.set(id, !stemsOpen(id));
    return syncStems();
  }
  if (act === "abPlay") { line = null; player.play(id); if (rungOf(id)) focusFile(id); return; }
  if (act === "setA") return setSlot("a", id);
  if (act === "setB") return setSlot("b", id);
  if (act === "ab") {
    ab = { fam: F.id, a: b.dataset.a, b: b.dataset.b };
    paintAB();
    line = null;
    player.play(ab.a);
    if (rungOf(ab.a)) focusFile(ab.a);
    return;
  }
  if (act === "star") return star(id);
  if (act === "split") return split(id);
  if (act === "confirm" || act === "reject") return decide(b.dataset.a, b.dataset.b, act);
  if (act === "line") return playLine();
  if (act === "adopt") return openAdopt();
}

function onKey(e) {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if ($("#p-adopt.on") && e.key === "Escape") return closeAdopt();
  if (inField(e) || modalOpen()) return;
  if (e.key === "Tab" && F) { e.preventDefault(); return abSwitch(); }
  const k = e.key.toLowerCase();
  if (k === "s" && F) return star(store.ui.focus);
  if (k === "l" && F) return playLine();
}

// ---------- adopt → a new shoebox ----------
let adoptFam = null, preview = null, previewT = null;

function sheet() {
  let m = $("#p-adopt");
  if (m) return m;
  m = document.createElement("div");
  m.id = "p-adopt";
  m.className = "modal";
  m.innerHTML = `<div class="card">
    <h2>Adopt into a new shoebox</h2>
    <p class="hint">Nothing is written until you press <b>Write to vault</b>. Audio is linked with file://, never copied.</p>
    <div class="p-form">
      <label>Working title <input id="p-adTitle" spellcheck="false"></label>
      <label>Started <input id="p-adDate" readonly></label>
      <label class="p-chk"><input type="checkbox" id="p-adStems"> link the stems too</label>
    </div>
    <div class="lbl">What will be written</div>
    <pre id="p-adPreview">…</pre>
    <p id="p-adResult" class="hint"></p>
    <div class="btns"><button id="p-adCancel">Cancel</button><button id="p-adGo" class="on">Write to vault</button></div>
  </div>`;
  document.body.append(m);
  m.addEventListener("click", (e) => { if (e.target === m) closeAdopt(); });
  $("#p-adTitle").addEventListener("input", () => { clearTimeout(previewT); previewT = setTimeout(refreshPreview, 200); });
  $("#p-adStems").addEventListener("change", refreshPreview);
  $("#p-adCancel").onclick = closeAdopt;
  $("#p-adGo").onclick = writeAdopt;
  return m;
}

function adoptBody() {
  const A = adoptFam;
  const versions = A.rungs.flatMap((r) => r.ids);
  const stems = $("#p-adStems").checked ? [...A.rungs.flatMap((r) => r.stems), ...A.loose_stems] : [];
  return { title: $("#p-adTitle").value.trim(), date: A.first, projects: (A.projects || []).slice(0, 3), versions, stems, star: A.star };
}

async function refreshPreview() {
  const pre = $("#p-adPreview");
  try {
    preview = await api.post("adopt-preview", adoptBody());
  } catch (e) {
    preview = null;
    pre.textContent = `Couldn't make the preview: ${e.message}`;
    $("#p-adGo").disabled = true;
    return;
  }
  $("#p-adGo").disabled = false;
  pre.textContent = [
    `1. shoebox new "${preview.title}" --date ${preview.date.replace(/-/g, "")}${preview.projects.map((p) => ` --ableton "${p}"`).join("")}`,
    "   which writes:",
    ...preview.cli.map((l) => "   " + l),
    preview.exists ? `   (a box called “${preview.box}” already exists: the CLI will make “${preview.box} 2”)` : "",
    "",
    `2. then append to ${preview.box}.md:`,
    ...preview.lines.map((l) => `   ## ${l.section}  ←  ${l.line}`),
  ].filter((l) => l !== "").join("\n");
}

function openAdopt() {
  if (!F) return;
  adoptFam = F;
  const m = sheet();
  $("#p-adTitle").value = F.title;
  $("#p-adDate").value = F.first || "";
  $("#p-adStems").checked = F.n_stems <= 40;
  $("#p-adResult").textContent = "";
  $("#p-adGo").disabled = true;
  $("#p-adGo").hidden = false;
  $("#p-adCancel").textContent = "Cancel";
  $("#p-adPreview").textContent = "…";
  m.classList.add("on");
  refreshPreview();
}

function closeAdopt() {
  $("#p-adopt")?.classList.remove("on");
}

async function writeAdopt() {
  const go = $("#p-adGo"), res = $("#p-adResult");
  go.disabled = true;
  try {
    const body = adoptBody();
    if (!body.title) throw new Error("give it a title");
    await refreshPreview();
    if (!preview) throw new Error("no preview");
    const box = await api.newBox(body.title, body.date, body.projects);
    let n = 0;
    for (const l of preview.lines) { const r = await api.append(box.name, l.section, l.line); if (r.added) n++; }
    await api.post("adopted", { family: adoptFam.id, box: box.name });
    if (body.title !== adoptFam.title) await api.post("title", { family: adoptFam.id, title: body.title });
    res.innerHTML = `Made <b>${esc(box.name)}</b> and wrote ${n} line${n === 1 ? "" : "s"}. ${box.obsidian ? `<a href="${esc(box.obsidian)}">Open in Obsidian</a>` : ""}`;
    go.hidden = true;
    $("#p-adCancel").textContent = "Close";
    toast(`Made ${box.name}`);
    await Promise.all([reloadFamilies(), reloadBoxes()]);
  } catch (err) {
    res.textContent = "Failed: " + err.message;
    go.disabled = false;
  }
}
