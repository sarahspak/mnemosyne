// Shared state and events for the app. See docs/ARCHITECTURE.md, "Front end".
import { api, setLibraryId } from "./lib.js";

// The product's name. Also in index.html's <title> and the hud's <h1>.
export const APP_NAME = "Mnemosyne";

const handlers = {};
export const on = (event, fn) => (handlers[event] ||= []).push(fn);
export function emit(event, data) {
  for (const fn of handlers[event] || []) {
    try { fn(data); } catch (e) { console.error(`[${event}]`, e); }
  }
}

export const store = {
  files: [], byId: new Map(),
  families: [], famById: new Map(), famOf: new Map(), stats: null,
  clap: null, boxes: [],
  library: null,   // the audio folder in use and the ones used before (GET /api/library); null if the server doesn't say
  state: { islands: [], searches: [] },
  ui: { selected: null, focus: null, view: "map", layout: "gathered", mapBy: "clap", search: null, compare: null },
};

function setFamilies(res) {
  store.families = res.families || [];
  store.stats = res.stats || null;
  store.famById = new Map(store.families.map((F) => [F.id, F]));
  store.famOf = new Map();
  if (res.file_family) for (const [fid, fam] of Object.entries(res.file_family)) store.famOf.set(fid, fam);
  else for (const F of store.families) for (const i of F.members || familyFileIds(F)) store.famOf.set(i, F.id);
}

// every file id in a family (also works for the older shape with `rungs` and no `members`)
export function familyFileIds(F) {
  if (F.members) return F.members;
  const ids = [];
  for (const r of F.rungs || []) ids.push(...r.ids, ...(r.stems || []));
  ids.push(...(F.loose_stems || []));
  return ids;
}

export async function loadAll() {
  store.library = await api.get("library").catch(() => null);
  setLibraryId(store.library?.libraries?.find((x) => x.current)?.id);
  const [files, fam, boxes, st, map] = await Promise.all([
    api.files(),
    api.get("families"),
    api.boxes().catch(() => []),
    api.get("state").catch(() => null),
    api.get("map").catch(() => null),
  ]);
  store.files = files;
  store.byId = new Map(files.map((f) => [f.id, f]));
  setYears(files);
  setFamilies(fam);
  store.boxes = boxes || [];
  store.state = { islands: [], searches: [], ...(st || {}) };
  store.clap = map?.clap || null;
  if (!store.clap) store.ui.mapBy = "librosa";
}

export async function reloadFamilies() {
  setFamilies(await api.get("families"));
  if (store.ui.selected && !store.famById.has(store.ui.selected)) {
    // the selected family merged or split: follow the file in focus, else its old id's file
    const fid = store.ui.focus || store.ui.selected;
    store.ui.selected = store.famOf.get(fid) || null;
  }
  emit("families");
  emit("select", store.ui.selected);
}

export async function reloadBoxes() {
  store.boxes = await api.boxes().catch(() => store.boxes);
  emit("boxes");
}

let saveT = null;
export function saveState() {
  clearTimeout(saveT);
  saveT = setTimeout(() => api.put("state", store.state).catch((e) => toast(`Couldn't save: ${e.plain || e.message}`, true)), 250);
  emit("state");
}

export function select(famId) {
  store.ui.selected = famId || null;
  emit("select", store.ui.selected);
}
export function focusFile(id) {
  store.ui.focus = id || null;
  emit("focus", store.ui.focus);
}
export function setSearch(res) {
  store.ui.search = res || null;
  emit("search", store.ui.search);
}
export function compare(a, b) {
  store.ui.compare = a && b ? { a, b } : null;
  emit("compare", store.ui.compare);
}
export function setView(v) { store.ui.view = v; emit("view", v); }
export function setLayout(v) { store.ui.layout = v; emit("layout", v); }
export function setMapBy(v) { store.ui.mapBy = v; emit("mapBy", v); }

// ---------- small helpers everyone uses ----------
// the audio folder isn't there (an unplugged drive): everything works but playing
export const folderMissing = () => !!store.library?.folder && !store.library.exists;
// a colour for each year in the library: these four years always have these four; any other year takes the next of MORE
const FIXED = { 2019: "#ffb454", 2020: "#4ff0c8", 2021: "#8ab4ff", 2022: "#ff7a9c" };
const MORE = ["#c79bff", "#d9e36b", "#6fd3ff", "#ff9ee0", "#9be07a", "#f2d0a4", "#7f8cff", "#e0785a"];
export const YEARS = {};   // year → colour, filled by loadAll()
function setYears(files) {
  const years = [...new Set(files.map((f) => f.year).filter(Boolean))].sort((a, b) => a - b), other = years.filter((y) => !FIXED[y]);
  for (const y of years) YEARS[y] = FIXED[y] || MORE[other.indexOf(y) % MORE.length];
}
export const yearCol = (y) => YEARS[y] || "#9fb3ba";
export const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
// a file's own name minus the leading date, so versions stay apart ("btob idea4 112bpm … v3")
export const label = (f) => {
  if (!f) return "";
  const s = (f.stem || f.name).replace(/^\d{8}[_ -]*/, "").replace(/[_]+/g, " ").replace(/\s+/g, " ").trim();
  return s.length > 46 ? s.slice(0, 45) + "…" : s || f.name;
};
export const inField = (e) => /^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName) || e.target?.isContentEditable;
export const modalOpen = () => !!document.querySelector(".modal.on");

let toastT = null;
export function toast(text, isError = false) {
  const t = document.getElementById("toast");
  t.textContent = text;
  t.classList.toggle("err", !!isError);
  t.classList.add("on");
  clearTimeout(toastT);
  toastT = setTimeout(() => t.classList.remove("on"), isError ? 5000 : 2600);
}
