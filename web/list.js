// panels builder: the song list in #tab-families (requirement 11).
// Title search, sort, a "2+ versions" filter; ↑/↓ or j/k walk the selection through the list's order.
import { store, on, select, familyFileIds, esc, yearCol, inField, modalOpen } from "./store.js";

const $ = (s, el = document) => el.querySelector(s);
const PREFS = "list";
const prefs = { q: "", sort: "first", multi: false };
try { Object.assign(prefs, JSON.parse(localStorage.getItem(PREFS) || "{}")); } catch {}
const savePrefs = () => localStorage.setItem(PREFS, JSON.stringify(prefs));

let rowsEl, countEl;
let order = []; // family ids in the list's current order (what ↑/↓ walk through)

const SORTS = {
  first: (a, b) => (a.first || "9999").localeCompare(b.first || "9999") || a.title.localeCompare(b.title),
  last: (a, b) => (b.last || "").localeCompare(a.last || "") || a.title.localeCompare(b.title),
  size: (a, b) => b.n_rungs - a.n_rungs || b.n_files - a.n_files || a.title.localeCompare(b.title),
};

export const queueOpen = () => !!document.querySelector("#tab-queue.on");

export function init() {
  const root = $("#tab-families");
  root.innerHTML = `<div class="p-lhead">
      <input id="p-q" type="search" placeholder="find a title…" autocomplete="off" spellcheck="false">
      <div class="row">
        <select id="p-sort" title="order">
          <option value="first">first bounce</option>
          <option value="last">last touched</option>
          <option value="size">size (versions)</option>
        </select>
        <label class="p-chk" title="only songs with more than one version"><input type="checkbox" id="p-multi"> 2+ versions</label>
        <span id="p-count" class="mono dim"></span>
      </div>
    </div>
    <div id="p-rows"></div>`;
  rowsEl = $("#p-rows");
  countEl = $("#p-count");
  const q = $("#p-q"), sort = $("#p-sort"), multi = $("#p-multi");
  q.value = prefs.q;
  sort.value = prefs.sort;
  multi.checked = prefs.multi;
  q.addEventListener("input", () => { prefs.q = q.value.trim(); savePrefs(); render(); });
  sort.addEventListener("change", () => { prefs.sort = sort.value; savePrefs(); render(); sort.blur(); });
  multi.addEventListener("change", () => { prefs.multi = multi.checked; savePrefs(); render(); multi.blur(); });
  rowsEl.addEventListener("click", (e) => {
    const row = e.target.closest(".p-row");
    if (row) select(row.dataset.id);
  });
  on("families", render);
  on("search", render);
  on("select", markSelected);
  addEventListener("keydown", onKey);
  render();
}

function visible() {
  let fs = store.families;
  if (prefs.multi) fs = fs.filter((F) => F.n_rungs > 1);
  if (prefs.q) {
    const q = prefs.q.toLowerCase();
    fs = fs.filter((F) => F.title.toLowerCase().includes(q) || (F.auto_title || "").toLowerCase().includes(q) ||
      familyFileIds(F).some((i) => store.byId.get(i)?.name.toLowerCase().includes(q)));
  }
  return [...fs].sort(SORTS[prefs.sort] || SORTS.first);
}

// how strongly the search on screen lights each family: its best member's norm (0..1), for families that
// have a top result or a member at norm ≥ 0.75
function litFamilies() {
  const s = store.ui.search;
  if (!s?.norm) return null;
  const top = new Set((s.results || []).map((r) => r.id));
  const lit = new Map();
  for (const F of store.families) {
    let best = 0, hit = false;
    for (const id of familyFileIds(F)) {
      best = Math.max(best, s.norm[id] ?? 0);
      if (top.has(id)) hit = true;
    }
    if (hit || best >= 0.75) lit.set(F.id, best);
  }
  return lit;
}

const years = (F) => {
  const a = F.first?.slice(0, 4), b = F.last?.slice(0, 4);
  return !a ? "–" : a === b ? a : `${a}–${b.slice(2)}`;
};

function render() {
  if (!rowsEl) return;
  const fs = visible();
  order = fs.map((F) => F.id);
  const lit = litFamilies();
  const sel = store.ui.selected;
  rowsEl.innerHTML = fs.map((F) => {
    const counts = [F.n_rungs ? `${F.n_rungs}v` : "", F.n_stems ? `<span class="p-ns">${F.n_stems} st</span>` : ""].filter(Boolean).join(" ");
    const l = lit?.get(F.id);
    const boxed = F.boxes?.length || F.adopted ? `<span class="p-boxed" title="${esc(F.boxes?.join(", ") || F.adopted?.box)}">▣</span>` : "";
    const star = F.star ? `<span class="p-st">★</span>` : "";
    return `<div class="p-row${F.id === sel ? " sel" : ""}${l != null ? " lit" : ""}" data-id="${F.id}" ${l != null ? `style="--lit:${(0.35 + 0.65 * l).toFixed(2)}"` : ""}>
      <i class="sw" style="background:${yearCol(+F.first?.slice(0, 4))}"></i>
      <span class="nm" title="${esc(F.title)}">${esc(F.title)}</span>${star}${boxed}
      <span class="p-n mono" title="${F.n_rungs} version${F.n_rungs === 1 ? "" : "s"}, ${F.n_stems} stems">${counts}</span>
      <span class="p-yr mono">${years(F)}</span></div>`;
  }).join("") || `<p class="hint">No song matches.</p>`;
  const nLit = lit ? fs.filter((F) => lit.has(F.id)).length : 0;
  countEl.textContent = `${fs.length}${nLit ? ` · ${nLit} lit` : ""}`;
}

function markSelected(id) {
  if (!rowsEl) return;
  rowsEl.querySelector(".p-row.sel")?.classList.remove("sel");
  const row = id && rowsEl.querySelector(`.p-row[data-id="${id}"]`);
  if (row) { row.classList.add("sel"); row.scrollIntoView({ block: "nearest" }); }
}

// ↑/↓ or j/k: previous/next family in the list's order, wherever focus is (the queue tab has its own)
function onKey(e) {
  if (e.metaKey || e.ctrlKey || e.altKey || modalOpen() || queueOpen()) return;
  const inBox = e.target?.id === "p-q";
  if (inField(e) && !(inBox && /^(ArrowUp|ArrowDown|Enter)$/.test(e.key))) return;
  let d = 0;
  if (e.key === "ArrowDown" || e.key === "j") d = 1;
  else if (e.key === "ArrowUp" || e.key === "k") d = -1;
  else if (inBox && e.key === "Enter") { if (order[0]) select(order[0]); e.target.blur(); return; }
  if (!d || !order.length) return;
  e.preventDefault();
  const i = order.indexOf(store.ui.selected);
  const n = i < 0 ? order[d > 0 ? 0 : order.length - 1] : order[Math.max(0, Math.min(order.length - 1, i + d))];
  if (n && n !== store.ui.selected) select(n);
}
