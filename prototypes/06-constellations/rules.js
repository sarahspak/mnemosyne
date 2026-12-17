// Title rules (backend builder): "htd = hands tied down". Files whose core title matches either side are one
// song, including bounces that don't exist yet. Listed with how many files each catches; × deletes.
import { api } from "/shared/bounce.js";
import { P, on, esc, toast, reloadFamilies } from "./store.js";

const $ = (s, el = document) => el.querySelector(s);
let rules = [];

export async function init() {
  const el = $("#tab-rules");
  el.innerHTML = `
    <form id="b-ruleform" class="b-ruleform" autocomplete="off">
      <input id="b-from" placeholder="htd" aria-label="this title">
      <span class="b-eq">=</span>
      <input id="b-to" placeholder="hands tied down" aria-label="is the same song as">
      <button type="submit" title="add the rule">add</button>
    </form>
    <p class="hint">Files whose core title (version marks, dates, bpm and key taken out) matches either side
      are one song, including future bounces.</p>
    <div id="b-rules"></div>`;
  $("#b-ruleform").addEventListener("submit", (e) => { e.preventDefault(); add(); });
  $("#b-rules").addEventListener("click", (e) => {
    const x = e.target.closest("button[data-del]");
    if (x) del(x.dataset.del);
  });
  on("families", refresh);   // a queue R or a new bounce changes what the rules catch
  await refresh();
}

async function refresh() {
  try {
    rules = (await api.p(P, "rules")).rules || [];
  } catch (e) {
    $("#b-rules").innerHTML = `<p class="hint">Couldn't load the rules: ${esc(e.message)}</p>`;
    return;
  }
  render();
}

function render() {
  const el = $("#b-rules");
  if (!rules.length) {
    el.innerHTML = `<p class="hint">No rules yet. Add one here, or press R on a pair in the “Same song?” queue.</p>`;
    return;
  }
  el.innerHTML = `<div class="lbl b-rulecount">${rules.length} rule${rules.length > 1 ? "s" : ""}</div>` + rules
    .slice()
    .reverse()
    .map((R) => `<div class="item b-rule" title="core titles: ${esc(R.keys?.join(" = "))} · added ${esc(R.created?.slice(0, 10))}">
      <span class="nm">${esc(R.from)} <span class="b-eq">=</span> ${esc(R.to)}</span>
      <span class="mono dim b-n">${R.n_files} file${R.n_files === 1 ? "" : "s"}</span>
      <button class="x" data-del="${esc(R.id)}" title="delete this rule">×</button></div>`)
    .join("");
}

async function add() {
  const from = $("#b-from").value.trim(), to = $("#b-to").value.trim();
  if (!from || !to) return toast("A rule needs both sides: htd = hands tied down", true);
  let res;
  try {
    res = await api.p(P, "rules", "POST", { from, to });
  } catch (e) {
    return toast(`Couldn't add the rule: ${errText(e)}`, true);
  }
  if (res.ok === false) return toast(res.error, true);
  $("#b-from").value = $("#b-to").value = "";
  await reloadFamilies();
  await refresh();
  const R = rules.find((r) => r.id === res.rule?.id);
  toast(res.existed ? `Already a rule: ${res.rule.from} = ${res.rule.to}`
    : `${from} = ${to}: ${R ? `${R.n_files} file${R.n_files === 1 ? "" : "s"}` : "no files yet"}`);
}

async function del(id) {
  const R = rules.find((r) => r.id === id);
  try {
    await api.p(P, "rules/delete", "POST", { id });
  } catch (e) {
    return toast(`Couldn't delete the rule: ${errText(e)}`, true);
  }
  await reloadFamilies();
  if (R) toast(`Deleted ${R.from} = ${R.to}`);
}

// "/api/p/…: 400 {"error": "…"}" → just the message
function errText(e) {
  const m = /\{.*\}/.exec(e.message);
  try { return m ? JSON.parse(m[0]).error : e.message; } catch { return e.message; }
}
