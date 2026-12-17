// panels builder: the "same song?" queue in #tab-queue (requirement 18).
// Y yes · R yes and remember the title rule · N no; then the next pair. Q opens the tab.
import { api } from "/shared/bounce.js";
import { P, store, on, select, compare, reloadFamilies, esc, yearCol, label, inField, modalOpen, toast } from "./store.js";
import * as player from "./player.js";
import { post, strength } from "./panel.js";

const $ = (s, el = document) => el.querySelector(s);
let root;
let items = [], cur = null;          // queue items, the current item's key
let state = "loading";               // "loading" | "ok" | "missing"
let lastRefresh = Promise.resolve(), gen = 0;
let advance = null;                  // {oldKeys, idx} after a decision: go to the pair after it
let busy = false, prevSel = null, wasOpen = false;

const isOpen = () => root?.classList.contains("on");
const item = () => items.find((i) => i.key === cur) || null;
const famFor = (side) => store.famById.get(side.family) || store.famById.get(store.famOf.get(side.file)) || null;
const KIND = { exact: "same title", contains: "one title holds the other", near: "titles a letter or two apart", initials: "initials" };

export function init() {
  root = $("#tab-queue");
  root.addEventListener("click", onClick);
  on("families", refresh);
  on("select", (id) => { if (id && store.ui.compare && isOpen()) compare(null, null); });
  on("playing", paintPlaying);
  new MutationObserver(onTabChange).observe(root, { attributes: true, attributeFilter: ["class"] });
  addEventListener("keydown", onKey);
  refresh();
}

export function refresh() {
  const my = ++gen;
  lastRefresh = api.p(P, "queue").then((res) => {
    if (my !== gen) return;
    state = "ok";
    applyItems(res.items || []);
  }, (e) => {
    if (my !== gen) return;
    if (state !== "missing") console.warn("queue:", e.message);
    state = "missing";
    items = [];
    cur = null;
  }).then(() => {
    if (my !== gen) return;
    const qn = $("#qn");
    if (qn) qn.textContent = items.length ? String(items.length) : "";
    render();
    if (isOpen() && store.ui.compare) show();   // keep the map on the pair, with fresh family ids
  });
  return lastRefresh;
}

function applyItems(next) {
  items = next;
  const keys = new Set(items.map((i) => i.key));
  if (advance) {
    const { oldKeys, idx } = advance;
    advance = null;
    cur = oldKeys.slice(idx + 1).find((k) => keys.has(k)) ?? items[Math.min(idx, items.length - 1)]?.key ?? null;
  } else if (!keys.has(cur)) cur = items[0]?.key ?? null;
}

// the map highlights both families of the current pair; a selection would fight it, so park it
function show() {
  const it = item();
  if (!it) return compare(null, null);
  const a = famFor(it.a), b = famFor(it.b);
  if (store.ui.selected) { prevSel ??= store.ui.selected; select(null); }
  compare(a?.id || it.a.family, b?.id || it.b.family);
}

function onTabChange() {
  const open = isOpen();
  if (open === wasOpen) return;
  wasOpen = open;
  if (open) {
    if (store.ui.selected) prevSel = store.ui.selected;
    refresh().then(() => isOpen() && show());
  } else {
    compare(null, null);
    if (!store.ui.selected && prevSel && store.famById.has(prevSel)) select(prevSel);
    prevSel = null;
  }
}

// ---------- rendering ----------
function miniLadder(side, slot) {
  const F = famFor(side);
  if (!F) return `<div class="q-fam"><div class="q-ft">${esc(side.title)}</div><p class="hint">not found</p></div>`;
  const rungs = F.rungs.length ? F.rungs.map((r) => ({ id: r.main, date: r.date, stems: r.stems.length }))
    : F.loose_stems.map((id) => ({ id, date: store.byId.get(id)?.date, stems: 0 }));
  const MAX = 6;
  const rows = rungs.slice(0, MAX).map((r) => {
    const f = store.byId.get(r.id);
    return `<div class="q-r${r.id === side.file ? " rep" : ""}" data-id="${r.id}" style="--yc:${yearCol(f?.year)}">
      <button data-act="play" data-id="${r.id}" title="play">▶</button><span class="mono dim">${esc(r.date || "")}</span>
      <span class="nm" title="${esc(f?.name)}">${esc(label(f))}</span>${r.stems ? `<span class="mono dim">${r.stems}s</span>` : ""}</div>`;
  }).join("");
  const more = rungs.length > MAX ? `<div class="hint">+${rungs.length - MAX} more</div>` : "";
  return `<div class="q-fam ${slot}"><div class="q-ft" data-act="open" data-fam="${F.id}" title="open this song's panel">
      <b>${slot.toUpperCase()}</b> ${esc(F.title)} <span class="dim mono">${F.n_rungs}v${F.n_stems ? ` ${F.n_stems}s` : ""}</span></div>${rows}${more}</div>`;
}

function render() {
  if (!root) return;
  if (state === "missing") {
    root.innerHTML = `<p class="hint">The “same song?” queue isn't being served yet.</p>`;
    return;
  }
  if (state === "loading") { root.innerHTML = `<p class="hint">Reading the queue…</p>`; return; }
  if (!items.length) {
    root.innerHTML = `<p class="hint">Nothing left to ask: every pair with a similar title has been decided.</p>`;
    return;
  }
  const list = items.map((it) => {
    const on = it.key === cur;
    const rule = it.rule?.from && it.rule?.to ? `“${esc(it.rule.from)}” = “${esc(it.rule.to)}”` : "";
    const detail = on ? `<div class="q-detail">
        ${miniLadder(it.a, "a")}${miniLadder(it.b, "b")}
        <div class="q-btns">
          <button class="p-ok" data-act="y" title="Y: they're one song">yes <kbd>Y</kbd></button>
          <button class="p-ok" data-act="r" ${rule ? "" : "disabled"} title="R: one song, and join these titles from now on${rule ? ": " + rule : ""}">yes + rule <kbd>R</kbd></button>
          <button class="p-no" data-act="n" title="N: different songs (never asked again)">no <kbd>N</kbd></button>
        </div>
        ${rule ? `<div class="hint">R remembers ${rule}</div>` : ""}
        <div class="hint"><kbd>Tab</kbd> switches between A and B as they play</div>
      </div>` : "";
    return `<div class="q-it${on ? " cur" : ""}" data-key="${esc(it.key)}">
      <div class="q-pair"><span class="nm">${esc(it.a.title)}</span><span class="q-and">↔</span><span class="nm">${esc(it.b.title)}</span></div>
      <div class="q-why"><span class="q-kind" title="${esc(KIND[it.kind] || it.kind)}">${esc(it.kind)}</span><span class="nm dim">${esc(it.why || "")}</span>${it.conf != null ? strength(it.conf) : ""}</div>
      ${detail}</div>`;
  }).join("");
  root.innerHTML = `<div class="hint q-help"><kbd>Y</kbd> yes · <kbd>R</kbd> yes + rule · <kbd>N</kbd> no · <kbd>j</kbd>/<kbd>k</kbd> move</div><div class="q-list">${list}</div>`;
  root.querySelector(".q-it.cur")?.scrollIntoView({ block: "nearest" });
  paintPlaying(player.current());
}

function paintPlaying(p) {
  if (!root) return;
  for (const r of root.querySelectorAll(".q-r")) r.classList.toggle("playing", !!p?.playing && r.dataset.id === p.id);
}

// ---------- actions ----------
function move(d) {
  if (!items.length) return;
  const i = items.findIndex((x) => x.key === cur);
  const n = items[Math.max(0, Math.min(items.length - 1, (i < 0 ? 0 : i + d)))];
  if (!n || n.key === cur) return;
  cur = n.key;
  render();
  show();
}

async function decide(kind) {
  const it = item();
  if (!it || busy) return;
  const rule = kind === "r" && it.rule?.from && it.rule?.to ? { from: it.rule.from, to: it.rule.to } : null;
  if (kind === "r" && !rule) return toast("No title rule for this pair: use Y");
  busy = true;
  root.querySelector(".q-it.cur")?.classList.add("busy");
  try {
    await post("decide", { pairs: [[it.a.file, it.b.file]], verdict: kind === "n" ? "reject" : "confirm" });
    const r = rule ? await post("rules", rule) : null;
    if (r && r.ok === false) toast(`Joined, but no rule: ${r.error}`, true);
    else toast(kind === "n" ? `Not the same: ${it.a.title} / ${it.b.title}` : rule ? `Joined, and remembered “${rule.from}” = “${rule.to}”` : `Joined: ${it.a.title} + ${it.b.title}`);
    advance = { oldKeys: items.map((x) => x.key), idx: items.findIndex((x) => x.key === it.key) };
    await reloadFamilies();   // emits `families`, which refetches the queue
    await lastRefresh;
    if (isOpen()) show();
  } catch (e) {
    console.warn("queue decide:", e.message);
  } finally {
    busy = false;
    root.querySelector(".q-it.busy")?.classList.remove("busy");
  }
}

// Tab in the queue: switch between the pair's two representative bounces, keeping the position
function abSwitch() {
  const it = item();
  if (!it) return;
  const c = player.current();
  let to = it.a.file, at;
  if (c && (c.id === it.a.file || c.id === it.b.file)) {
    to = c.id === it.a.file ? it.b.file : it.a.file;
    const d = store.byId.get(to)?.duration;
    at = d && c.t > d - 0.25 ? 0 : c.t;
  }
  player.play(to, at);
}

function onClick(e) {
  const b = e.target.closest("[data-act]");
  if (b) {
    const act = b.dataset.act;
    if (act === "play") return player.play(b.dataset.id);
    if (act === "open") return select(b.dataset.fam);
    if (act === "y" || act === "r" || act === "n") return decide(act);
    return;
  }
  const it = e.target.closest(".q-it");
  if (it && it.dataset.key !== cur) { cur = it.dataset.key; render(); show(); }
  else if (it && !store.ui.compare) show();
}

function onKey(e) {
  if (e.metaKey || e.ctrlKey || e.altKey || inField(e) || modalOpen()) return;
  const k = e.key.toLowerCase();
  if (k === "q") return window.showTab?.(isOpen() ? "families" : "queue");
  if (!isOpen()) return;
  if (k === "y" || k === "r" || k === "n") { e.preventDefault(); return decide(k); }
  if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); return move(1); }
  if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); return move(-1); }
  if (e.key === "Tab" && !store.ui.selected) { e.preventDefault(); return abSwitch(); }
}
