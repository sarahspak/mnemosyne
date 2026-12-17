// Timeline view (backend builder): Lineages' timeline in the sea palette. One row per family, oldest first, on
// a strip over the data's years: a dot per version on its date (year colour), a line joining them, ★ on the
// starred one, ticks for stems and their count. Click a row → select; click a dot → play it and focus it.
import { store, on, select, focusFile, esc, label, yearCol } from "./store.js";
import * as player from "./player.js";

const $ = (s, el = document) => el.querySelector(s);
let el, t0, t1, dirty = true, playing = null;   // playing: {id, on} from the player

export function init() {
  el = $("#timeline");
  el.addEventListener("click", onClick);
  on("families", () => { dirty = true; render(); });
  on("view", () => {
    if (!visible()) return;
    render(); mark(); markPlaying(); scrollToSelected(false);
  });
  on("select", () => { mark(); if (visible()) scrollToSelected(true); });
  on("focus", mark);
  on("playing", (p) => {   // fires as playback moves: only touch the DOM when the file or play/pause changes
    const next = p ? { id: p.id, on: p.playing !== false } : null;
    if (next?.id === playing?.id && next?.on === playing?.on) return;
    playing = next;
    markPlaying();
  });
  render();
}

const visible = () => store.ui.view === "timeline";
const xPct = (iso) => (iso ? ((Date.parse(iso) - t0) / (t1 - t0)) * 100 : null);
const yearOf = (iso) => (iso ? +iso.slice(0, 4) : null);
const fmt = (iso) => (iso ? new Date(iso + "T12:00").toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "no date");

function range() {
  const ys = store.families.flatMap((F) => [F.first, F.last]).filter(Boolean).map(yearOf).filter((y) => y > 2000 && y < 2100);
  const lo = ys.length ? Math.min(...ys) : 2019, hi = ys.length ? Math.max(...ys) : 2022;
  t0 = Date.parse(`${lo}-01-01`);
  t1 = Date.parse(`${hi + 1}-01-01`);
  const years = [];
  for (let y = lo; y <= hi; y++) years.push(y);
  return years;
}

function render() {
  if (!el || !visible() || !dirty) return;
  dirty = false;
  const years = range();
  const grid = years.map((y) => `<i class="yr" style="left:${xPct(`${y}-01-01`)}%"></i>`).join("")
    + years.flatMap((y) => [4, 7, 10].map((m) => `<i class="qt" style="left:${xPct(`${y}-${String(m).padStart(2, "0")}-01`)}%"></i>`)).join("");
  const fams = store.families.slice().sort((a, b) => (a.first || "9999").localeCompare(b.first || "9999") || a.title.localeCompare(b.title));
  const head = `<div class="tl-axis"><div class="tl-name lbl">song</div><div class="tl-track">${years
    .map((y) => `<span style="left:${xPct(`${y}-01-01`)}%;color:${yearCol(y)}">${y}</span>`).join("")}</div><div class="tl-n lbl">stems</div></div>`;
  el.innerHTML = head + `<div class="tl-rows">${fams.map((F) => row(F, grid)).join("")}</div>`;
  mark();
  markPlaying();
}

function row(F, grid) {
  const single = F.n_files === 1;
  const seen = {};
  const dots = F.rungs.map((r) => {
    const n = (seen[r.date] = (seen[r.date] || 0) + 1) - 1;   // same-day versions sit side by side
    const f = store.byId.get(r.main);
    const tip = `${label(f) || r.main} · ${fmt(r.date)}${r.ids.length > 1 ? ` · ${r.ids.length} files (${r.ids.map((i) => store.byId.get(i)?.ext).join(" + ")})` : ""}${r.stems.length ? ` · ${r.stems.length} stems` : ""}`;
    return r.date ? `<i class="dot${single ? " single" : ""}" data-id="${r.main}" data-ids="${r.ids.join(" ")}"
      style="left:calc(${xPct(r.date)}% + ${n * 7}px);--c:${yearCol(yearOf(r.date))}" title="${esc(tip)}"></i>` : "";
  });
  const stems = [...F.loose_stems, ...F.rungs.flatMap((r) => r.stems)];
  const stemDates = {};
  for (const i of stems) {
    const d = store.byId.get(i)?.date;
    if (d && !stemDates[d]) stemDates[d] = i;
  }
  const ticks = Object.entries(stemDates).map(([d, i]) =>
    `<i class="tick" data-id="${i}" style="left:${xPct(d)}%" title="${esc(`stems · ${fmt(d)}`)}"></i>`);
  if (!F.rungs.length) {   // a stem set with no mix: one hollow dot on its date
    Object.entries(stemDates).forEach(([d, i]) => dots.push(`<i class="dot single" data-id="${i}" data-ids="${i}"
      style="left:${xPct(d)}%;--c:${yearCol(yearOf(d))}" title="${esc(`${F.title} · stems · ${fmt(d)}`)}"></i>`));
  }
  const dated = F.rungs.filter((r) => r.date);
  const a = dated[0]?.date, b = dated[dated.length - 1]?.date;
  const line = a && b && a !== b ? `<i class="line" style="left:${xPct(a)}%;width:${xPct(b) - xPct(a)}%"></i>` : "";
  const sd = F.star && store.byId.get(F.star)?.date;
  const star = sd ? `<i class="star" style="left:${xPct(sd)}%" title="best version">★</i>` : "";
  const counts = F.n_rungs > 1 ? `${F.n_rungs} v` : "";
  const boxed = F.boxes?.length || F.adopted ? `<span class="boxed" title="${esc(F.boxes?.join(", ") || F.adopted?.box)}">▣</span>` : "";
  return `<div class="tl-row${single ? " solo" : ""}" data-fam="${F.id}">
    <div class="tl-name" title="${esc(F.title)}">${esc(F.title)}${boxed}<small>${counts}</small></div>
    <div class="tl-track">${grid}${line}${ticks.join("")}${dots.join("")}${star}</div>
    <div class="tl-n mono">${F.n_stems || ""}</div></div>`;
}

function onClick(e) {
  const dot = e.target.closest(".dot, .tick");
  const rowEl = e.target.closest(".tl-row");
  if (!rowEl) return;
  const fam = rowEl.dataset.fam;
  if (store.ui.selected !== fam) select(fam);
  if (dot) {
    player.play(dot.dataset.id);
    focusFile(dot.dataset.id);
  }
}

function mark() {
  if (!el || !visible()) return;
  const sel = store.ui.selected, foc = store.ui.focus;
  el.classList.toggle("has-sel", !!sel);
  for (const r of el.querySelectorAll(".tl-row")) r.classList.toggle("sel", r.dataset.fam === sel);
  for (const d of el.querySelectorAll(".dot")) d.classList.toggle("focus", !!foc && d.dataset.ids.split(" ").includes(foc));
}

function markPlaying() {
  if (!el || !visible()) return;
  for (const d of el.querySelectorAll(".playing")) d.classList.remove("playing", "paused");
  if (!playing) return;
  for (const d of el.querySelectorAll(".dot, .tick")) {
    if ((d.dataset.ids || d.dataset.id).split(" ").includes(playing.id)) d.classList.add("playing", ...(playing.on ? [] : ["paused"]));
  }
}

function scrollToSelected(smooth) {
  const r = store.ui.selected && el.querySelector(`.tl-row[data-fam="${CSS.escape(store.ui.selected)}"]`);
  if (!r) return;
  const box = el.getBoundingClientRect(), rr = r.getBoundingClientRect();
  if (rr.top < box.top + 30 || rr.bottom > box.bottom) r.scrollIntoView({ block: "center", behavior: smooth ? "smooth" : "auto" });
}
