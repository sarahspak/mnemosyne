// Wiring (lead). Loads everything, starts each builder's module, owns T / G / C / Esc and the tabs.
import { store, on, loadAll, select, setView, setLayout, setMapBy, inField, modalOpen, toast } from "./store.js";
import * as library from "./library.js";
import * as player from "./player.js";
import * as map from "./map.js";
import * as search from "./search.js";
import * as islands from "./islands.js";
import * as list from "./list.js";
import * as panel from "./panel.js";
import * as queue from "./queue.js";
import * as timeline from "./timeline.js";
import * as rules from "./rules.js";

const $ = (s) => document.querySelector(s);

export function showTab(name) {
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("on", b.dataset.tab === name);
  for (const s of document.querySelectorAll("#left .tab")) s.classList.toggle("on", s.id === `tab-${name}`);
}
window.showTab = showTab; // so builders can switch tabs without importing app.js
$("#tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]");
  if (b) showTab(b.dataset.tab);
});

function hud() {
  const { layout, view, mapBy } = store.ui;
  $("#bLayout").textContent = layout === "gathered" ? "gathered" : "by sound";
  $("#bLayout").classList.toggle("on", layout === "gathered");
  $("#bView").textContent = view === "map" ? "timeline" : "map";
  $("#bMapBy").textContent = mapBy === "clap" ? "CLAP" : "librosa";
  $("#bMapBy").disabled = !store.clap;
  $("#timeline").hidden = view !== "timeline";
  const s = store.stats;
  $("#readout").textContent = s ? `${s.files} bounces · ${s.pieces} songs · ${s.families} with versions` : "";
}
const toggleLayout = () => setLayout(store.ui.layout === "gathered" ? "sound" : "gathered");
const toggleView = () => setView(store.ui.view === "map" ? "timeline" : "map");
const toggleMapBy = () => store.clap && setMapBy(store.ui.mapBy === "clap" ? "librosa" : "clap");
$("#bLayout").onclick = toggleLayout;
$("#bView").onclick = toggleView;
$("#bMapBy").onclick = toggleMapBy;
for (const ev of ["layout", "view", "mapBy", "families"]) on(ev, hud);

addEventListener("keydown", (e) => {
  if (inField(e) || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Escape" && !modalOpen()) select(null);
  if (modalOpen()) return;
  const k = e.key.toLowerCase();
  if (k === "t") toggleView();
  else if (k === "g") toggleLayout();
  else if (k === "c") toggleMapBy();
});

async function boot() {
  try {
    await loadAll();
  } catch (e) {
    toast(`Couldn't load: ${e.message}`, true);
    console.error(e);
    return;
  }
  hud();
  addEventListener("other-library", () => {
    setTimeout(() => toast("This page was showing another folder. Opening the one in use.", true));   // after the caller's own message
    setTimeout(() => location.reload(), 1200);
  });
  if (store.library && !store.library.folder) return library.init();   // nothing to show yet: it asks for a folder
  for (const [name, m] of Object.entries({ library, player, map, search, islands, list, panel, queue, timeline, rules })) {
    try { await m.init?.(); } catch (e) { console.error(`init ${name}`, e); toast(`${name} failed to start: ${e.message}`, true); }
  }
}
boot();
