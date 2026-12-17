// map builder. Text search (requirements 3–5): Sonar's CLAP search in #search, results grouped by family with the
// version and the 10 s that matched best, + / − nudges; saved searches (recipes, re-run each time) in #tab-searches,
// and freeze: today's results become an island.
import { api, fmtDur } from "/shared/bounce.js";
import { store, on, setSearch, saveState, select, focusFile, toast, esc, label, inField, modalOpen } from "./store.js";
import * as player from "./player.js";
import * as islands from "./islands.js";
import * as map from "./map.js";

const $ = (s) => document.querySelector(s);
let pins = new Set(), unpins = new Set(), lastQ = "", seq = 0;

const describe = (q, p) => (!q && p.size ? `sounds like ${[...p].map((i) => label(store.byId.get(i))).join(" + ")}` : `“${q}”`);
function msg(s, err = false) { $("#m-qmsg").textContent = s; $("#m-qmsg").classList.toggle("m-err", err); }

export async function runSearch(q) {
  q = (q || "").trim();
  if (!q && !pins.size) return clear();
  lastQ = q;
  const me = ++seq, like = describe(q, pins);
  let st = null;
  try { st = await api.p("02-sonar", "status"); } catch {}
  msg(st?.helper === "idle" && q ? `waking the CLAP listener (a few seconds), then listening for ${like}…` : `listening for ${like}…`);
  let res;
  try {
    res = await api.p("02-sonar", "search", "POST", { q, pins: [...pins], unpins: [...unpins], k: 40 });
  } catch (e) {
    if (me !== seq) return;
    const m = String(e.message).match(/"error":\s*"([^"]+)"/);
    return msg(m ? m[1] : e.message, true);
  }
  if (me !== seq) return null; // a newer search started meanwhile
  setSearch(res);
  msg(`${like}${pins.size || unpins.size ? `  (+${pins.size} / −${unpins.size} nudges)` : ""} · ${groups(res).length} songs lit`);
  return res;
}

export function searchText(q) {
  pins.clear(); unpins.clear();
  $("#m-q").value = q;
  return runSearch(q);
}
export function searchLike(id) {
  pins = new Set([id]); unpins.clear();
  $("#m-q").value = "";
  return runSearch("");
}

function clear() {
  seq++;
  pins.clear(); unpins.clear(); lastQ = "";
  $("#m-q").value = ""; msg("");
  setSearch(null);
}

// results grouped by family: its best version and which 10 s matched
function groups(res) {
  const out = new Map();
  for (const r of res?.results || []) {
    const fam = store.famOf.get(r.id) || r.id;
    if (!out.has(fam)) out.set(fam, { fam, best: r, hits: [] });
    out.get(fam).hits.push(r);
  }
  return [...out.values()];
}

function render() {
  const res = store.ui.search;
  $("#m-qtools").hidden = !res;
  if (!res) { $("#m-results").innerHTML = ""; return; }
  $("#m-results").innerHTML = groups(res).map((gr, i) => {
    const r = gr.best, f = store.byId.get(r.id), F = store.famById.get(gr.fam);
    if (!f) return "";
    const title = F?.title || label(f), many = F && F.rungs.length > 1;
    const ri = F ? F.rungs.findIndex((x) => x.ids.includes(r.id)) : -1;
    const which = many ? (ri >= 0 ? `v${ri + 1}/${F.rungs.length}` : "stem") : f.is_stem ? "stem" : "";
    return `<div class="m-res" data-id="${r.id}" data-fam="${esc(gr.fam)}"><span class="m-rk">${i + 1}</span>` +
      `<span class="m-t" title="${esc(f.name)}">${esc(title)}${many ? ` <span class="dim mono">${F.rungs.length} versions</span>` : ""}</span>` +
      `<span class="m-pins"><button data-pin="1" class="${pins.has(r.id) ? "on" : ""}" title="more like this">+</button>` +
      `<button data-pin="-1" class="${unpins.has(r.id) ? "on" : ""}" title="less like this">−</button></span>` +
      `<span class="m-m" title="score ${r.score.toFixed(3)}"><b>${fmtDur(r.best_start)}–${fmtDur(r.best_start + 10)}</b> · ` +
      `${which ? `${which} ` : ""}${esc(many || f.is_stem ? label(f) + " · " : "")}${f.year}` +
      `${gr.hits.length > 1 ? ` · +${gr.hits.length - 1} more` : ""}` +
      `<div class="m-bar" style="width:${Math.round(100 * (res.norm[r.id] ?? 0))}%"></div></span></div>`;
  }).join("");
}

function renderSaved() {
  const list = store.state.searches || [];
  $("#tab-searches").innerHTML = `<div class="lbl">saved searches · recipes</div>` + (list.map((s) =>
    `<div class="item" data-id="${s.id}"><span class="sw" style="background:#5cf2c8"></span>` +
    `<span class="nm">${esc(s.name)} <span class="dim mono">${esc(s.q || "by example")}${s.pins?.length ? ` +${s.pins.length}` : ""}${s.unpins?.length ? ` −${s.unpins.length}` : ""}</span></span>` +
    `<button class="m-fz" data-freeze="1" title="run it and turn the results into an island">freeze</button>` +
    `<button class="x" data-del="1" title="delete">×</button></div>`).join("") ||
    `<div class="hint">Search, nudge with + / −, then save. A saved search keeps the recipe, not the results: opening it
      re-runs it on the whole archive, so new bounces that fit turn up by themselves.</div>`);
}

function save(e) {
  if (!store.ui.search) return;
  const r = e.currentTarget.getBoundingClientRect();
  islands.askName(r.left - 120, r.bottom + 6, "name this search", lastQ.slice(0, 30) || "sounds like", (name) => {
    (store.state.searches ||= []).push({ id: Math.random().toString(36).slice(2, 8), name, q: lastQ,
      pins: [...pins], unpins: [...unpins], created: new Date().toLocaleDateString("sv-SE") });
    saveState();
    toast(`Saved search “${name}”`);
  });
}

function freeze(name, res = store.ui.search) {
  if (!res?.results?.length) return toast("Nothing to freeze", true);
  islands.addIsland(name, res.results.map((r) => r.id));
  window.showTab?.("islands");
}

function load(s) {
  pins = new Set(s.pins || []); unpins = new Set(s.unpins || []);
  $("#m-q").value = s.q || "";
  return runSearch(s.q || "");
}

export function init() {
  $("#search").innerHTML = `
    <div class="m-head">
      <div class="lbl">listen for · CLAP text search <span class="m-key">/</span></div>
      <input id="m-q" placeholder="dusty dub chords, tape hiss" autocomplete="off" spellcheck="false">
      <div id="m-qmsg" class="mono dim"></div>
      <div class="row" id="m-qtools" hidden>
        <button id="m-save" title="keep this recipe in Searches">save</button>
        <button id="m-freeze" title="turn these results into an island">freeze to island</button>
        <button id="m-clear">clear</button>
      </div>
    </div>
    <div id="m-results"></div>`;
  $("#m-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { pins.clear(); unpins.clear(); runSearch(e.target.value); }
    if (e.key === "Escape") e.target.blur();
  });
  $("#m-clear").onclick = clear;
  $("#m-save").onclick = save;
  $("#m-freeze").onclick = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    islands.askName(r.left - 120, r.bottom + 6, "name this island", lastQ.slice(0, 30) || "sounds like", (name) => freeze(name));
  };
  $("#m-results").addEventListener("click", (e) => {
    const row = e.target.closest(".m-res");
    if (!row) return;
    const id = row.dataset.id, pb = e.target.closest("button[data-pin]");
    if (pb) {
      const set = pb.dataset.pin === "1" ? pins : unpins, other = set === pins ? unpins : pins;
      set.has(id) ? set.delete(id) : set.add(id);
      other.delete(id);
      return runSearch($("#m-q").value);
    }
    const r = store.ui.search?.results.find((x) => x.id === id);
    if (store.famById.has(row.dataset.fam)) select(row.dataset.fam);
    focusFile(id);
    player.play(id, r?.best_start);
  });
  $("#m-results").addEventListener("mouseover", (e) => map.peek(e.target.closest(".m-res")?.dataset.id));
  $("#m-results").addEventListener("mouseleave", () => map.peek(null));
  $("#tab-searches").addEventListener("click", async (e) => {
    const it = e.target.closest(".item");
    if (!it) return;
    const s = (store.state.searches || []).find((x) => x.id === it.dataset.id);
    if (!s) return;
    if (e.target.dataset.del) { store.state.searches = store.state.searches.filter((x) => x !== s); saveState(); return; }
    const res = await load(s);
    if (e.target.dataset.freeze && res) freeze(s.name, res);
  });
  addEventListener("keydown", (e) => {
    if (e.key !== "/" || inField(e) || modalOpen() || e.metaKey || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    $("#m-q").focus();
  });
  render();
  renderSaved();
  on("search", render);
  on("families", render);
  on("state", renderSaved);
}
