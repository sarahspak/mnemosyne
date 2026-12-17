// map builder. Islands (requirement 6): hand-picked groups drawn by shift-dragging a loop on the map (map.js does
// the loop and draws the hulls). Listed in #tab-islands; click focuses the map on one, × deletes. Also the small
// name popover the map and the searches use.
import { store, on, saveState, esc, toast } from "./store.js";
import * as map from "./map.js";

const $ = (s) => document.querySelector(s);
export const ISLE_COLS = ["#5ad1ff", "#c79bff", "#ffd36b", "#7dffa1", "#ff9d7a", "#ff6bd6"];
let focusId = null;

export const focused = () => (focusId && (store.state.islands || []).find((i) => i.id === focusId)) || null;

export function addIsland(name, members) {
  const list = (store.state.islands ||= []);
  const isl = { id: Math.random().toString(36).slice(2, 8), name, members: [...new Set(members)],
    col: ISLE_COLS[list.length % ISLE_COLS.length], created: new Date().toLocaleDateString("sv-SE") };
  list.push(isl);
  saveState();
  toast(`Island “${name}”: ${isl.members.length} bounces`);
  return isl;
}

export function focusIsland(id) {
  focusId = focusId === id ? null : id;
  const isl = focused();
  if (isl) map.fitIds(isl.members, 5);
  render();
}

function render() {
  const list = store.state.islands || [];
  if (focusId && !list.some((i) => i.id === focusId)) focusId = null;
  $("#tab-islands").innerHTML = `<div class="lbl">islands · album ideas</div>` + (list.map((i) =>
    `<div class="item${i.id === focusId ? " m-on" : ""}" data-id="${i.id}"><span class="sw" style="background:${i.col}"></span>` +
    `<span class="nm">${esc(i.name)}</span><span class="mono dim">${i.members.length}</span>` +
    `<button class="x" data-del="1" title="delete this island">×</button></div>`).join("") ||
    `<div class="hint">Shift-drag a loop around dots on the map to make an island: a group you pick by hand, like an album idea.
      Islands can overlap. A search can be frozen into one, too.</div>`) +
    (list.length ? `<div class="hint">Click one to focus the map on it, again to let go.</div>` : "");
}

// a one-line name prompt next to the pointer: Enter keeps it, Esc or clicking away cancels
let namerDone = null;
export function askName(x, y, title, placeholder, ok, cancel) {
  namerDone?.(false);
  const n = $("#m-namer"), inp = $("#m-namerIn");
  $("#m-namerTitle").textContent = title;
  n.style.left = Math.max(8, Math.min(x, innerWidth - 260)) + "px";
  n.style.top = Math.max(8, Math.min(y, innerHeight - 80)) + "px";
  n.style.display = "block";
  inp.value = ""; inp.placeholder = placeholder;
  requestAnimationFrame(() => inp.focus());
  namerDone = (accept) => {
    n.style.display = "none";
    const v = inp.value.trim() || placeholder;
    namerDone = null;
    accept ? ok(v) : cancel?.();
  };
}

export function init() {
  document.body.insertAdjacentHTML("beforeend",
    `<div id="m-namer" class="panel"><div class="lbl" id="m-namerTitle"></div><input id="m-namerIn" autocomplete="off" spellcheck="false"></div>`);
  $("#m-namerIn").addEventListener("keydown", (e) => {
    if (e.key === "Enter") namerDone?.(true);
    if (e.key === "Escape") namerDone?.(false);
    e.stopPropagation();
  });
  $("#m-namerIn").addEventListener("blur", () => setTimeout(() => namerDone?.(false), 150));
  $("#tab-islands").addEventListener("click", (e) => {
    const it = e.target.closest(".item");
    if (!it) return;
    if (e.target.dataset.del) {
      store.state.islands = (store.state.islands || []).filter((x) => x.id !== it.dataset.id);
      saveState();
      return;
    }
    focusIsland(it.dataset.id);
  });
  render();
  on("state", render);
}
