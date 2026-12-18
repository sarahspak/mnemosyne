#!/usr/bin/env node
// FE verifier for the architecture diagram (docs/architecture/CONTRACT.md).
//
//   node tools/arch/verify_frontend.mjs [--work DIR] [--keep] [--shots DIR] [--static]
//   (--work: the sandbox folder, default a new one under $TMPDIR; --keep: leave it after `down`; --shots: one
//   screenshot per flow there, to look at; they show the user's titles, so keep them local and delete them after)
//
// Checks docs/architecture/model/frontend.json against the code and against a running sandbox:
//   static   parses web/: the ES import graph, index.html's tags, which module calls which endpoint (through
//            lib.js's helpers), the store's events (who emits, who listens), localStorage keys, the Web Audio
//            graph's constants; then checks the model in both directions (every module, import, endpoint and
//            event is in the model, and everything in the model is in the code), and against BE's api: nodes.
//   runtime  brings up tools/arch/sandbox.py, drives headless Chrome (tools/cdp.mjs) through the flows, records
//            every request (method, path, status, initiating module), checks each flow step against the traffic
//            and its effect on the sandbox's files, and requires zero console errors. Then `sandbox down`, which
//            must report t7_unchanged. The folder-choosing flow runs on a second sandbox with no data (up --fresh).
// Writes docs/architecture/results/frontend.json (checks fe:*, measurements m:fe.*, the recorded traffic with
// ids only). Exits 1 if any check fails. --static skips the runtime part (its checks then fail as not run).
// Privacy: nothing written here holds a song title, a bounce's file name, a box name or vault text; the
// verifier scans its own output for every such string from the sandbox before writing it.
import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../cdp.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const MODEL = join(ROOT, "docs/architecture/model/frontend.json");
const BE_MODEL = join(ROOT, "docs/architecture/model/backend.json");
const OUT = join(ROOT, "docs/architecture/results/frontend.json");
const USER_PORT = 8417;
const T_START = Date.now();

const argv = process.argv.slice(2);
const opt = (name) => { const i = argv.indexOf(name); return i >= 0 ? argv[i + 1] : undefined; };
const ARGS = { work: opt("--work"), keep: argv.includes("--keep"), shots: opt("--shots"), staticOnly: argv.includes("--static") };
const SHOTS = ARGS.shots ? resolve(ARGS.shots) : null;   // screenshots show the user's titles: only taken when asked for

// ---------------------------------------------------------------- results
const checks = [], measurements = {};
const sortJ = (v) => JSON.stringify(v, (k, x) => (x instanceof Set ? [...x].sort() : x && typeof x === "object" && !Array.isArray(x) ? Object.fromEntries(Object.entries(x).sort()) : x));
const same = (a, b) => sortJ(a) === sortJ(b);
function check(id, method, how, expected, observed, ok) {
  ok = ok === undefined ? same(expected, observed) : !!ok;
  const i = checks.findIndex((c) => c.id === id);
  const c = { id, ok, method, how, expected, observed };
  if (i >= 0) checks[i] = c; else checks.push(c);
  if (!ok) console.error(`FAIL ${id}: expected ${JSON.stringify(expected)?.slice(0, 300)} observed ${JSON.stringify(observed)?.slice(0, 300)}`);
  return ok;
}
const measure = (id, value, unit, how) => { measurements[id] = { value, unit, how }; return value; };

// ---------------------------------------------------------------- small helpers
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");
const sha = (buf) => createHash("sha256").update(buf).digest("hex");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const stemOf = (f) => f.replace(/^.*\//, "").replace(/\.js$/, "");
const jsId = (stem) => `js:${stem}`;
const lineOf = (src, idx) => src.slice(src.lastIndexOf("\n", idx) + 1, (src.indexOf("\n", idx) + 1 || src.length + 1) - 1).trim();
const count = (hay, needle) => hay.split(needle).length - 1;
const sorted = (xs) => [...new Set(xs)].sort();
function localIso(d = new Date()) {
  const off = -d.getTimezoneOffset(), s = off >= 0 ? "+" : "-", p = (n) => String(Math.floor(Math.abs(n))).padStart(2, "0");
  return new Date(d.getTime() + off * 60000).toISOString().slice(0, 19) + `${s}${p(off / 60)}:${p(off % 60)}`;
}
function git(args) { try { return execFileSync("git", args, { cwd: ROOT, encoding: "utf8" }).trim(); } catch { return null; } }
// every file under a folder → sha256 (to prove a folder is byte-identical)
function hashTree(dir) {
  const out = {};
  if (!existsSync(dir)) return out;
  const walk = (d) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) { out[relative(dir, p) + "/"] = "dir"; walk(p); }
      else if (e.isFile()) out[relative(dir, p)] = sha(readFileSync(p));
    }
  };
  walk(dir);
  return out;
}
const treeDiff = (a, b) => sorted([...Object.keys(a), ...Object.keys(b)].filter((k) => a[k] !== b[k]));
const readJson = (p) => (existsSync(p) ? JSON.parse(readFileSync(p, "utf8")) : null);

// ================================================================= static analysis of web/
const WEB_FILES = readdirSync(join(ROOT, "web")).sort();
const MODULES = WEB_FILES.filter((f) => f.endsWith(".js")).map(stemOf);
const CSS = WEB_FILES.filter((f) => f.endsWith(".css"));
const SRC = Object.fromEntries(MODULES.map((m) => [m, read(`web/${m}.js`)]));
const HTML = read("web/index.html");
const codeLines = (src) => src.split("\n").filter((l) => !/^\s*\/\//.test(l));

// --- imports
const IMPORTS = [];   // {from, to, names, line}
for (const m of MODULES) {
  for (const mm of SRC[m].matchAll(/^import\s+([\s\S]*?)\s+from\s+"\.\/([\w-]+)\.js";?[ \t]*$/gm)) {
    const spec = mm[1].trim();
    const names = spec.startsWith("* as") ? ["*"] : spec.replace(/[{}]/g, "").split(",").map((s) => s.trim().split(/\s+as\s+/)[0]).filter(Boolean);
    IMPORTS.push({ from: m, to: mm[2], names, line: mm[0].trim() });
  }
  for (const mm of SRC[m].matchAll(/^import\s+"\.\/([\w-]+)\.js";?\s*$/gm)) IMPORTS.push({ from: m, to: mm[1], names: [], line: mm[0].trim() });
}
const DYNAMIC_IMPORTS = MODULES.flatMap((m) => codeLines(SRC[m]).filter((l) => /\bimport\s*\(/.test(l)).map(() => m));
const importsOf = (m) => IMPORTS.filter((i) => i.from === m);
const importedNames = (m, from) => IMPORTS.filter((i) => i.from === m && i.to === from).flatMap((i) => i.names);
const importers = (to) => sorted(IMPORTS.filter((i) => i.to === to).map((i) => i.from));

// import cycles (Tarjan's strongly connected components)
function sccs() {
  let idx = 0; const st = [], on = new Set(), ix = {}, low = {}, out = [];
  const go = (v) => {
    ix[v] = low[v] = idx++; st.push(v); on.add(v);
    for (const { to: w } of importsOf(v)) {
      if (ix[w] === undefined) { go(w); low[v] = Math.min(low[v], low[w]); }
      else if (on.has(w)) low[v] = Math.min(low[v], ix[w]);
    }
    if (low[v] === ix[v]) { const c = []; let w; do { w = st.pop(); on.delete(w); c.push(w); } while (w !== v); if (c.length > 1) out.push(c.sort()); }
  };
  for (const m of MODULES) if (ix[m] === undefined) go(m);
  return out;
}
const CYCLES = sccs();

// --- index.html
const HTML_CSS = [...HTML.matchAll(/<link rel="stylesheet" href="([^"]+)">/g)].map((m) => m[1]);
const HTML_CLASSIC = [...HTML.matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const HTML_MODULES = [...HTML.matchAll(/<script type="module" src="([^"]+)"><\/script>/g)].map((m) => m[1]);

// --- endpoints: lib.js's helpers, then every call site
function normPath(tpl) {
  let p = tpl.replace(/^\/api\//, "").split("?")[0];
  p = p.replace(/\$\{([^}]*)\}/g, (_, e) => (/box/.test(e) ? "<box>" : "<id>"));
  return `/api/${p}`;
}
const apiId = (method, tpl) => `api:${method} ${normPath(tpl)}`;
const LIB = SRC.lib;
const HELPERS = {};   // name → {method, tpl} (fixed path) or {method, generic: true}
{
  const body = LIB.slice(LIB.indexOf("export const api = {"), LIB.indexOf("};", LIB.indexOf("export const api = {")));
  for (const m of body.matchAll(/^\s+(\w+):\s*\(([^)]*)\)\s*=>\s*(get|post)\((["`])(.*?)\4/gm)) HELPERS[m[1]] = { method: m[3].toUpperCase(), tpl: m[5] };
  for (const m of body.matchAll(/^\s+(\w+):\s*\(path, body\)\s*=>\s*send\("(\w+)", path, body\)/gm)) HELPERS[m[1]] = { method: m[2], generic: true };
  for (const m of body.matchAll(/^\s+((?:\w+,\s*)+)$/gm)) for (const n of m[1].split(",").map((s) => s.trim()).filter(Boolean)) HELPERS[n] = { method: n.toUpperCase(), generic: true };
}
const URL_HELPERS = {};   // audioUrl, vaultFileUrl: GET urls used as <audio src> or links
for (const m of LIB.matchAll(/export const (\w+) = \(([^)]*)\) =>\s*`(\/api\/[^`]*)`/g)) URL_HELPERS[m[1]] = { method: "GET", tpl: m[3] };
// a module's own wrapper around api.<method>(path, …) (panel.js's post(), which queue.js imports too)
const WRAPPERS = [];
for (const m of MODULES) for (const w of SRC[m].matchAll(/export async function (\w+)\((\w+)[^)]*\)\s*\{[\s\S]*?api\.(get|post|put)\(\2\b/g)) WRAPPERS.push({ module: m, name: w[1], method: w[3].toUpperCase() });

const CALLS = [];   // {module, api, via, line}
for (const m of MODULES) {
  if (m === "lib") continue;
  const s = SRC[m];
  const add = (api, via, i) => CALLS.push({ module: m, api, via, line: lineOf(s, i) });
  for (const c of s.matchAll(/\bapi\.(\w+)\(\s*(?:(["`])(.*?)\2)?/g)) {
    const h = HELPERS[c[1]];
    if (!h) continue;
    if (h.generic) { if (c[3] !== undefined) add(apiId(h.method, c[3]), `api.${c[1]}`, c.index); }
    else add(apiId(h.method, h.tpl), `api.${c[1]}`, c.index);
  }
  for (const [name, h] of Object.entries(URL_HELPERS)) {
    if (!importedNames(m, "lib").includes(name)) continue;
    for (const c of s.matchAll(new RegExp(`(?<![\\w.$])${name}\\(`, "g"))) add(apiId(h.method, h.tpl), name, c.index);
  }
  for (const w of WRAPPERS) {
    if (w.module !== m && !importedNames(m, w.module).includes(w.name)) continue;
    for (const c of s.matchAll(new RegExp(`(?<![\\w.$])${w.name}\\(\\s*(["\`])(.*?)\\1`, "g"))) add(apiId(w.method, c[2]), `${w.module}.${w.name}`, c.index);
  }
}
const ENDPOINTS_BY_MODULE = {};
for (const c of CALLS) (ENDPOINTS_BY_MODULE[c.module] ||= new Set()).add(c.api);
const FE_ENDPOINTS = sorted(CALLS.map((c) => c.api));
const DEFINED_UNUSED = [   // helpers lib.js defines that no module calls
  ...Object.entries(HELPERS).filter(([n, h]) => !h.generic && !CALLS.some((c) => c.via === `api.${n}`)).map(([n, h]) => ({ helper: `api.${n}`, api: apiId(h.method, h.tpl) })),
  ...Object.entries(URL_HELPERS).filter(([n]) => !CALLS.some((c) => c.via === n)).map(([n, h]) => ({ helper: n, api: apiId(h.method, h.tpl) })),
];

// --- the event bus (store.js): wrappers that emit, direct emits, listeners
function fnBodies(src) {   // export [async] function NAME(…) { … } → {NAME: body}
  const out = {};
  for (const m of src.matchAll(/export (?:async )?function (\w+)\([^)]*\)\s*\{/g)) {
    let i = m.index + m[0].length, depth = 1;
    while (depth && i < src.length) { if (src[i] === "{") depth++; else if (src[i] === "}") depth--; i++; }
    out[m[1]] = src.slice(m.index + m[0].length, i - 1);
  }
  return out;
}
const EMIT_WRAPPERS = {};   // store.js function → events it emits
for (const [name, body] of Object.entries(fnBodies(SRC.store))) {
  const evs = [...body.matchAll(/(?<![\w.$])emit\(\s*"(\w+)"/g)].map((m) => m[1]);
  if (evs.length && name !== "emit") EMIT_WRAPPERS[name] = sorted(evs);
}
const EVENTS = {};   // event → {emitters: {module: [via…]}, listeners: Set}
const ev = (e) => (EVENTS[e] ||= { emitters: {}, listeners: new Set() });
for (const m of MODULES) {
  const s = codeLines(SRC[m]).join("\n");
  if (m !== "store") for (const c of s.matchAll(/(?<![\w.$])emit\(\s*"(\w+)"/g)) (ev(c[1]).emitters[m] ||= new Set()).add("emit()");
  for (const name of importedNames(m, "store")) {
    if (!EMIT_WRAPPERS[name]) continue;
    if (new RegExp(`(?<![\\w.$])${name}\\(`).test(s.replace(/^import .*$/gm, ""))) for (const e of EMIT_WRAPPERS[name]) (ev(e).emitters[m] ||= new Set()).add(`${name}()`);
  }
  for (const c of s.matchAll(/(?<![\w.$])on\(\s*"(\w+)"/g)) ev(c[1]).listeners.add(m);
  for (const c of s.matchAll(/for \(const (\w+) of \[([^\]]*)\]\) on\(\1\b/g)) for (const e of c[2].matchAll(/"(\w+)"/g)) ev(e[1]).listeners.add(m);
}
const EVENT_TABLE = Object.fromEntries(Object.entries(EVENTS).sort().map(([e, v]) => [e, {
  emitted_by: sorted(Object.keys(v.emitters).map(jsId)), heard_by: sorted([...v.listeners].map(jsId)),
  via: sorted(Object.values(v.emitters).flatMap((s) => [...s])),
}]));

// --- localStorage, globals, d3
const STORAGE = [];   // {module, op, key}
for (const m of MODULES) {
  const s = SRC[m];
  for (const c of s.matchAll(/(?:localStorage|sessionStorage)\.(getItem|setItem|removeItem)\(\s*(?:"([^"]+)"|(\w+))/g)) {
    const key = c[2] ?? s.match(new RegExp(`const ${c[3]} = "([^"]+)"`))?.[1];
    STORAGE.push({ module: m, op: c[1], key });
  }
}
const OTHER_STORAGE = MODULES.filter((m) => /indexedDB|document\.cookie|caches\.open/.test(SRC[m]));
const PAGE_EVENTS = MODULES.flatMap((m) => [...SRC[m].matchAll(/dispatchEvent\(new Event\("([\w-]+)"\)\)/g)].flatMap((c) =>
  MODULES.filter((o) => SRC[o].includes(`addEventListener("${c[1]}"`)).map((o) => ({ from: m, to: o, name: c[1] }))));
const POLL_MS = +(SRC.library.match(/setTimeout\(poll, [^;]*\? \d+ : (\d+)\);/)?.[1] ?? 0);
const WINDOW_GLOBALS = MODULES.flatMap((m) => [...SRC[m].matchAll(/window\.(\w+) = /g)].map((c) => ({ module: m, name: c[1] })));
const GLOBAL_USES = MODULES.flatMap((m) => WINDOW_GLOBALS.filter((g) => g.module !== m && new RegExp(`window\\.${g.name}\\?\\.\\(`).test(SRC[m])).map((g) => ({ module: m, name: g.name, owner: g.module })));
const D3_USERS = MODULES.filter((m) => /(?<![\w.$])d3\./.test(SRC[m]));
const D3_FILE = WEB_FILES.length && readdirSync(join(ROOT, "web/vendor")).find((f) => /^d3-.*\.js$/.test(f));
const D3_VERSION = D3_FILE && readFileSync(join(ROOT, "web/vendor", D3_FILE), "utf8").slice(0, 200).match(/d3js\.org v([\d.]+)/)?.[1];

// --- Web Audio constants (the player's crossfade and the map's hover voices)
const num = (s, re) => { const m = s.match(re); return m ? +m[1] : null; };
const AUDIO = {
  contexts: MODULES.filter((m) => /new AudioContext\(/.test(SRC[m])),
  deck_elements: (SRC.player.match(/players = \[([\d,\s]+)\]\.map/)?.[1].split(",").length) ?? null,
  hover_voices: (SRC.map.match(/voices = \[([\d,\s]+)\]\.map/)?.[1].split(",").length) ?? null,
  play_fade_s: num(SRC.player, /xfadeTo\(id, at \?\? f\.busiest \?\? 0, ([\d.]+)\)/),
  line_clip_s: num(SRC.player, /const clip = opts\.clip \?\? ([\d.]+)/),
  line_fade_s: num(SRC.player, /fade = opts\.fade \?\? ([\d.]+)/),
  listen_radius_px: num(SRC.map, /const R = (\d+);/),
  compressor: /createDynamicsCompressor\(\)/.test(SRC.player),
  ramps: /linearRampToValueAtTime/.test(SRC.player),
  panner: /createStereoPanner\(\)/.test(SRC.map),
  hover_bus_from_player: /player\.audio\(\)/.test(SRC.map) && /hover: hoverBus/.test(SRC.player),
  media_sources: Object.fromEntries(MODULES.map((m) => [m, count(SRC[m], "createMediaElementSource(")]).filter(([, n]) => n)),
  // how each module's <audio> asks for a file: the map's hover voices add #t=<start>, the deck doesn't
  src_fragment: { map: /\.src = `\$\{audioUrl\(f\.id\)\}#t=/.test(SRC.map), player: /\.src = audioUrl\(id\);/.test(SRC.player) ? false : null },
};
const SAVE_DEBOUNCE_MS = num(SRC.store, /saveT = setTimeout\([\s\S]*?\), (\d+)\);/);

const PREVIEW_DEBOUNCE_MS = num(SRC.panel, /adoptWriter\.edit\((\d+)\)/);

export const STATIC = { MODULES, CSS, IMPORTS, CYCLES, HTML_CSS, HTML_CLASSIC, HTML_MODULES, HELPERS, URL_HELPERS, WRAPPERS, CALLS,
  ENDPOINTS_BY_MODULE, FE_ENDPOINTS, DEFINED_UNUSED, EMIT_WRAPPERS, EVENT_TABLE, STORAGE, OTHER_STORAGE, WINDOW_GLOBALS, GLOBAL_USES,
  D3_USERS, D3_FILE, D3_VERSION, AUDIO, SAVE_DEBOUNCE_MS, DYNAMIC_IMPORTS };

if (argv.includes("--dump-static")) {
  console.log(JSON.stringify(STATIC, (k, v) => (v instanceof Set ? [...v].sort() : v), 1));
  process.exit(0);
}


// ================================================================= the model, checked against the code
const model = readJson(MODEL) || { owner: "frontend", nodes: [], edges: [], flows: [], omitted: [] };
const be = readJson(BE_MODEL);
const NODES = new Map(model.nodes.map((n) => [n.id, n]));
const FINDINGS = [...(model.findings || []), ...(model.invariants || [])];   // findings and guarantees: checked the same way
const BE_IDS = new Set([...(be?.nodes || []), ...(be?.edges || []), ...(be?.flows || []), ...(be?.invariants || []), ...(be?.findings || [])].map((x) => x.id));
const BE_API = sorted((be?.nodes || []).filter((n) => n.id.startsWith("api:")).map((n) => n.id));
const globRe = (g) => new RegExp("^" + g.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*?") + "$");
const omittedCovers = (id) => (model.omitted || []).find((o) => globRe(o.what).test(id));
const edgesWhere = (f) => (model.edges || []).filter(f);
const words = (t) => new Set(String(t || "").toLowerCase().match(/[\w.]+/g) || []);

function staticChecks() {
  check("fe:model.loaded", "static", "parse docs/architecture/model/frontend.json", "frontend", model.owner);
  // ids: unique, not clashing with BE's, and every reference known
  const mine = [...model.nodes, ...model.edges, ...model.flows, ...FINDINGS].map((x) => x.id);
  const dup = mine.filter((x, i) => mine.indexOf(x) !== i);
  check("fe:model.ids-unique", "static", "every id in frontend.json once, none also defined in backend.json",
    [], sorted([...dup, ...mine.filter((x) => BE_IDS.has(x))]));
  const known = (id) => NODES.has(id) || BE_IDS.has(id);
  const refs = [
    ...model.nodes.filter((n) => n.group).map((n) => n.group),
    ...model.edges.flatMap((e) => [e.from, e.to]),
    ...model.flows.flatMap((f) => [...f.lanes, ...f.steps.flatMap((st) => [st.from, st.to, ...(st._requests || []).filter((r) => !r.endsWith(":*"))])]),
  ];
  check("fe:model.ids-known", "static", "every id the model refers to (groups, edge ends, lanes, steps, requests) is a node in frontend.json or backend.json",
    [], sorted(refs.filter((r) => !known(r))));
  // edge ids follow the contract: edge:<from>-><to>[#n]
  check("fe:model.edge-ids", "static", "every edge id is edge:<from>-><to> (plus #n for a second edge on the same pair)",
    [], model.edges.filter((e) => !new RegExp(`^edge:${e.from.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}->${e.to.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(#\\d+)?$`).test(e.id)).map((e) => e.id));

  // modules
  check("fe:model.js-nodes", "static", "ls web/*.js vs the js: nodes in the model (both directions)",
    MODULES.map(jsId), sorted(model.nodes.filter((n) => n.id.startsWith("js:")).map((n) => n.id)));
  const header = (m) => { const ls = []; for (const l of SRC[m].split("\n")) { if (!l.startsWith("//")) break; ls.push(l.replace(/^\/\/\s?/, "")); } return ls.join(" ").replace(/\s+/g, " "); };
  check("fe:modules.roles", "static", "each js: node's detail is quoted from its module's own header comment",
    [], MODULES.filter((m) => { const d = NODES.get(jsId(m))?.detail; return !d || !header(m).includes(d.replace(/\s+/g, " ")); }).map(jsId));
  check("fe:app.boot", "static", "app.js boot(): loadAll(), then init() of exactly the modules it imports with `import * as`, in this order",
    IMPORTS.filter((i) => i.from === "app" && i.names[0] === "*").map((i) => i.to),
    (SRC.app.match(/Object\.entries\(\{ ([\w, ]+) \}\)/)?.[1] || "").split(",").map((x) => x.trim()).filter(Boolean));

  // index.html
  check("fe:html.tags", "static", "index.html: <link> stylesheets vs web/*.css, the classic <script> (vendored d3), the one module script, and their edges in the model",
    { css: CSS, classic: [`/vendor/${D3_FILE}`], module: ["app.js"], edges: ["web:index.html->js:app", "web:index.html->web:css", "web:index.html->web:vendor/d3"] },
    { css: sorted(HTML_CSS), classic: HTML_CLASSIC, module: HTML_MODULES,
      edges: sorted(edgesWhere((e) => e.from === "web:index.html").map((e) => `${e.from}->${e.to}`)) });
  measure("m:fe.html.stylesheets", HTML_CSS.length, "stylesheets", "<link rel=stylesheet> tags in web/index.html");
  measure("m:fe.d3.version", D3_VERSION, "version", `banner of web/vendor/${D3_FILE}`);

  // imports, both directions
  const real = IMPORTS.map((i) => `edge:${jsId(i.from)}->${jsId(i.to)}`);
  const drawn = edgesWhere((e) => e.kind === "import" && e.from.startsWith("js:")).map((e) => e.id.replace(/#\d+$/, ""));
  check("fe:imports.static", "static", "every `import … from \"./x.js\"` in web/*.js is an import edge or covered by an omitted entry; every import edge is a real import",
    { uncovered: [], not_real: [] },
    { uncovered: sorted(real.filter((r) => !drawn.includes(r) && !omittedCovers(r))), not_real: sorted(drawn.filter((d) => !real.includes(d))) });
  check("fe:imports.no-dynamic", "static", "no import() outside comments in web/*.js", [], DYNAMIC_IMPORTS);
  const hub = (id, to) => { const n = NODES.get(id); return { importers: sorted(n?._importers || []), named: (n?._importers || []).every((m) => words(n.detail).has(m.slice(3))) }; };
  check("fe:imports.hubs", "static", "the hub notes list exactly the modules that import store.js / lib.js, and name each one",
    { store: { importers: importers("store").map(jsId), named: true }, lib: { importers: importers("lib").map(jsId), named: true } },
    { store: hub("note:frontend.store-hub"), lib: hub("note:frontend.lib-hub") });
  check("fe:imports.cycles", "static", "strongly connected components of the import graph (Tarjan) vs the cycle note",
    CYCLES.map((c) => c.map(jsId)), [sorted(NODES.get("note:frontend.import-cycle")?._members || [])]);
  measure("m:fe.modules", MODULES.length, "modules", "web/*.js");
  measure("m:fe.imports.static", IMPORTS.length, "imports", "static import statements in web/*.js");
  measure("m:fe.imports.drawn", drawn.length, "edges", "import edges drawn between js: modules (the rest are the two hubs)");
  measure("m:fe.imports.cycle_modules", CYCLES[0]?.length ?? 0, "modules", "size of the import cycle (strongly connected component)");
  measure("m:fe.imports.store_importers", importers("store").length, "modules", "modules that import store.js");
  measure("m:fe.imports.lib_importers", importers("lib").length, "modules", "modules that import lib.js");

  // endpoints
  const callPairs = sorted(CALLS.map((c) => `edge:${jsId(c.module)}->${c.api}`));
  const httpEdges = edgesWhere((e) => e.kind === "http" && e.from.startsWith("js:"));
  check("fe:endpoints.static", "static", "module → endpoint pairs found in web/*.js (api.get/post/put, lib.js's named helpers, audioUrl(), panel.js's post()) vs the model's http edges, both directions",
    callPairs, sorted(httpEdges.map((e) => e.id.replace(/#\d+$/, ""))));
  check("fe:endpoints.labels", "static", "each http edge's label names the helpers the module calls it through",
    Object.fromEntries(Object.entries(Object.groupBy(CALLS, (c) => `${jsId(c.module)}->${c.api}`)).map(([k, cs]) => [k, sorted(cs.map((c) => c.via)).join(" · ")])),
    Object.fromEntries(httpEdges.map((e) => [`${e.from}->${e.to}`, e.label])));
  check("fe:endpoints.backend", "static", "every endpoint the front end calls is an api: node in backend.json",
    { backend_model: true, missing: [] }, { backend_model: !!be, missing: FE_ENDPOINTS.filter((a) => !BE_API.includes(a)) });
  check("fe:endpoints.coverage", "static", "every api: node in backend.json is called by some js: module or listed in omitted",
    { backend_model: true, uncovered: [] }, { backend_model: !!be, uncovered: BE_API.filter((a) => !FE_ENDPOINTS.includes(a) && !omittedCovers(a)) });
  check("fe:endpoints.unused", "static", "helpers lib.js defines that no module calls, vs the omitted api: entries that say so",
    sorted(DEFINED_UNUSED.map((d) => d.api)), sorted((model.omitted || []).filter((o) => o.what.startsWith("api:") && /no module calls/.test(o.reason)).map((o) => o.what)));
  check("fe:lib.helpers", "static", "fetch() only in lib.js; every helper path goes through j(`/api/${path}`)",
    { fetch_in: ["lib"], prefix: true }, { fetch_in: MODULES.filter((m) => /(?<![\w.])fetch\(/.test(SRC[m])), prefix: /const get = \(path\) => j\(`\/api\/\$\{path\}`\)/.test(LIB) && /j\(`\/api\/\$\{path\}`, \{ method/.test(LIB) });
  measure("m:fe.endpoints.called", FE_ENDPOINTS.length, "endpoints", "distinct method+path the front end calls (static)");
  measure("m:fe.endpoints.unused", DEFINED_UNUSED.length, "helpers", "lib.js helpers no module calls");
  measure("m:fe.endpoints.http_edges", callPairs.length, "edges", "module → endpoint pairs");

  // events
  const evNodes = model.nodes.filter((n) => n.id.startsWith("note:frontend.event-"));
  check("fe:events.complete", "static", "events emitted or listened to in web/*.js vs the event notes in the bus group",
    Object.keys(EVENT_TABLE).sort(), sorted(evNodes.map((n) => n.id.slice("note:frontend.event-".length))));
  for (const [e, t] of Object.entries(EVENT_TABLE)) {
    const n = NODES.get(`note:frontend.event-${e}`);
    const named = n && [...t.emitted_by, ...t.heard_by].every((m) => words(n.detail).has(m.slice(3)));
    check(`fe:events.${e}`, "static", `who emits "${e}" (emit() or a store.js wrapper that emits it, called from the module) and who calls on("${e}"), vs the note`,
      { emitted_by: t.emitted_by, heard_by: t.heard_by, via: t.via, named: true },
      { emitted_by: sorted(n?._emitted_by || []), heard_by: sorted(n?._heard_by || []), via: sorted(n?._via || []), named: !!named });
  }
  measure("m:fe.events", Object.keys(EVENT_TABLE).length, "events", "distinct event names on the store bus");

  // storage, globals, d3, Web Audio
  const ls = NODES.get("ext:local-storage");
  check("fe:storage.local", "static", "localStorage and sessionStorage keys and the modules using them vs the browser storage node and its edges; no other browser storage",
    { keys: sorted(STORAGE.map((x) => x.key)), modules: sorted(STORAGE.map((x) => jsId(x.module))), other: [] },
    { keys: sorted(ls?._keys || []), modules: sorted(edgesWhere((e) => e.to === "ext:local-storage").map((e) => e.from)), other: OTHER_STORAGE });
  check("fe:globals.window", "static", "window.<name> = set in one module and called elsewhere, vs the call edges labelled with it",
    sorted(GLOBAL_USES.map((g) => `${jsId(g.module)}->${jsId(g.owner)}:window.${g.name}()`)),
    sorted(edgesWhere((e) => /window\.\w+\(\)/.test(e.label || "")).map((e) => `${e.from}->${e.to}:${e.label.match(/window\.\w+\(\)/)[0]}`)));
  check("fe:events.page", "static", "events a module dispatches on window and the module that listens, vs the call edges labelled with them (outside the store's bus)",
    sorted(PAGE_EVENTS.map((e) => `${jsId(e.from)}->${jsId(e.to)}:${e.name}`)), sorted(edgesWhere((e) => /^the [\w-]+ event$/.test(e.label || "")).map((e) => `${e.from}->${e.to}:${e.label.slice(4, -6)}`)));
  measure("m:fe.library.poll_ms", POLL_MS, "ms", "how often library.js asks GET /api/library while a folder is being read, web/library.js");
  check("fe:globals.d3", "static", "modules that use the global d3 (from the classic <script>) vs edges to web:vendor/d3",
    D3_USERS.map(jsId), sorted(edgesWhere((e) => e.to === "web:vendor/d3" && e.from.startsWith("js:")).map((e) => e.from)));
  const wa = edgesWhere((e) => e.to === "ext:web-audio").map((e) => e.from);
  check("fe:audio.static", "static", "Web Audio in web/*.js: one AudioContext (player.js), compressor, gain ramps, a media source per element in player.js and map.js, stereo panner on the hover voices, hover bus shared through player.audio(); edges from those modules",
    { contexts: ["player"], compressor: true, ramps: true, panner: true, hover_bus_from_player: true, media_sources: ["map", "player"], src_fragment: { map: true, player: false }, edges: ["js:map", "js:player"] },
    { contexts: AUDIO.contexts, compressor: AUDIO.compressor, ramps: AUDIO.ramps, panner: AUDIO.panner, hover_bus_from_player: AUDIO.hover_bus_from_player,
      media_sources: Object.keys(AUDIO.media_sources).sort(), src_fragment: AUDIO.src_fragment, edges: sorted(wa) });
  for (const k of ["deck_elements", "hover_voices", "play_fade_s", "line_clip_s", "line_fade_s", "listen_radius_px"]) {
    measure(`m:fe.audio.${k}`, AUDIO[k], k.endsWith("_s") ? "s" : k.endsWith("_px") ? "px" : "count", `constant read from web/${k.startsWith("hover") || k.startsWith("listen") ? "map" : "player"}.js`);
  }
  check("fe:store.save-debounce", "static", "saveState() in store.js: PUT /api/state from a timer, debounced", true, SAVE_DEBOUNCE_MS > 0);
  measure("m:fe.state.save_debounce_ms", SAVE_DEBOUNCE_MS, "ms", "setTimeout delay in saveState(), web/store.js");

  measure("m:fe.adopt.preview_debounce_ms", PREVIEW_DEBOUNCE_MS, "ms", "pause after a title edit before the adopt sheet asks for its new lines, web/panel.js");

  check("fe:guard.one-builder", "static", "no module in web/ builds a line for a note (a file:// link in Markdown): only writes.js asks for a preview, the one write it can send is {token}, and none of the old routes is left",
    { builds_links: [], preview_from: ["writes"], write_from: ["writes"], write_sends: ["{ token: t }"], old_routes: [] },
    { builds_links: MODULES.filter((m) => /\]\(file:|file:\/\/\$\{/.test(SRC[m])), preview_from: sorted(CALLS.filter((c) => c.api === "api:POST /api/shoeboxes/preview").map((c) => c.module)),
      write_from: sorted(CALLS.filter((c) => c.api === "api:POST /api/shoeboxes/write").map((c) => c.module)), write_sends: MODULES.flatMap((m) => [...SRC[m].matchAll(/"shoeboxes\/write", (\{[^}]*\})/g)].map((x) => x[1])),
      old_routes: MODULES.filter((m) => /adopt-preview|shoeboxes\/new|\/(drop|append)`|"adopted",/.test(SRC[m])) });

  // evidence anchors: the file exists and the anchor occurs exactly once
  const ev = [...model.nodes, ...model.edges, ...FINDINGS, ...(model.flows || []).flatMap((f) => f.steps)].flatMap((x) => (x.evidence || []).map((e) => ({ ...e, of: x.id || `${x.from}->${x.to}` })));
  check("fe:evidence.anchors", "static", "every evidence anchor in frontend.json occurs exactly once in its file",
    [], ev.filter((e) => { try { return count(read(e.file), e.anchor) !== 1; } catch { return true; } }).map((e) => `${e.of}: ${e.file}: ${e.anchor} (${(() => { try { return count(read(e.file), e.anchor); } catch { return "no file"; } })()})`));
  const noEv = [...model.nodes.filter((n) => !["group", "note"].includes(n.kind)), ...model.edges, ...FINDINGS].filter((x) => !(x.evidence || []).length).map((x) => x.id);
  check("fe:evidence.present", "static", "every node (except groups and notes), edge and finding has evidence", [], noEv);
  check("fe:model.findings-schema", "static", "every finding is finding:<name>, on the findings page only, with an area the contract names",
    [], (model.findings || []).filter((f) => !/^finding:[a-z0-9-]+$/.test(f.id) || !same(f.pages, ["findings"]) || !["backend", "frontend", "data", "vault"].includes(f.area) || !f.label).map((f) => f.id));
}

// ================================================================= runtime
const isMedia = (r) => r.type === "Media";
const ID_RE = /^[0-9a-f]{10}$/;
const API_IDS = () => sorted([...BE_API, ...FE_ENDPOINTS]);
function apiOf(method, path) {
  const ids = API_IDS().filter((a) => a.startsWith(`api:${method} `));
  const exact = ids.find((a) => a.slice(a.indexOf(" ") + 1) === path);
  if (exact) return exact;
  return ids.find((a) => new RegExp("^" + a.slice(a.indexOf(" ") + 1).replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/<(id|box)>/g, "[^/]+") + "$").test(path)) || null;
}
function targetOf(r) {
  let u; try { u = new URL(r.url); } catch { return null; }
  const p = u.pathname;
  if (r.type === "Document" && p === "/") return "web:index.html";
  if (p.startsWith("/api/")) return apiOf(r.method, decodeURIComponent(p));
  if (p.startsWith("/vendor/")) return "web:vendor/d3";
  if (p.endsWith(".css")) return "web:css";
  if (/^\/[\w-]+\.js$/.test(p)) return jsId(p.slice(1, -3));
  return null;
}
const stackIds = (r) => r.stack.map((s) => jsId(stemOf(s)));
// a request body's shape, ids kept, every other string replaced (no titles, names or lines leave the run)
const ENUMS = new Set(["confirm", "reject", "clear", "Production", "In the box"]);
function shape(v) {
  if (Array.isArray(v)) return v.length <= 4 && v.every((x) => Array.isArray(x) || (typeof x === "string" && ID_RE.test(x))) ? v.map(shape) : `[${v.length}]`;
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, shape(x)]));
  if (typeof v === "string") return ID_RE.test(v) || ENUMS.has(v) ? v : "<str>";
  return v;
}
const parseBody = (r) => { try { return JSON.parse(r.body); } catch { return undefined; } };
function redact(r) {
  const t = targetOf(r);
  const id = new URL(r.url).pathname.match(/\/([0-9a-f]{10})(?:\/|$)/)?.[1];
  return { target: t, method: r.method, ...(id ? { id } : {}), status: r.status, type: r.type, mime: r.mime, t: r.t, ms: r.ms, ttfb: r.ttfb,
    kb: r.bytes != null ? +(r.bytes / 1024).toFixed(1) : null, initiator: r.initiator ? jsId(stemOf(r.initiator)) : r.initiatorType,
    stack: stackIds(r), ...(r.initiatorUrl && !r.stack.length ? { from: r.initiatorUrl === "/" ? "web:index.html" : jsId(stemOf(r.initiatorUrl)) } : {}),
    ...(r.fragment ? { fragment: r.fragment } : {}), ...(r.range ? { range: r.range } : {}), ...(r.contentRange ? { contentRange: r.contentRange } : {}),
    ...(r.body !== undefined ? { body: shape(parseBody(r)) } : {}), ...(r.failed ? { failed: r.canceled ? "canceled" : r.error } : {}) };
}

function run(cmd, args, { timeout = 120000, input } = {}) {
  return new Promise((res, rej) => {
    const p = spawn(cmd, args, { cwd: ROOT, stdio: ["pipe", "pipe", "pipe"] });
    let out = "", err = "";
    p.stdout.on("data", (d) => (out += d)); p.stderr.on("data", (d) => (err += d));
    const t = setTimeout(() => { p.kill("SIGKILL"); rej(new Error(`${cmd} ${args.join(" ")}: timeout after ${timeout} ms`)); }, timeout);
    p.on("close", (code) => { clearTimeout(t); code ? rej(new Error(`${cmd} ${args.join(" ")} exited ${code}: ${err.slice(-1500)}`)) : res(out); });
    if (input) p.stdin.end(input); else p.stdin.end();
  });
}
const lastJson = (out) => JSON.parse(out.trim().split("\n").filter((l) => l.startsWith("{")).at(-1));

async function api(sb, path) { const r = await fetch(sb.url + path.replace(/^\//, "")); return r.json(); }
const childrenOf = (pid) => execFileSync("ps", ["-A", "-o", "pid=,ppid=,command="], { encoding: "utf8" }).split("\n")
  .map((l) => l.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/)).filter(Boolean).filter((m) => +m[2] === pid).map((m) => m[3]);

async function until(fn, ms = 15000, every = 100, what = "condition") {
  const end = Date.now() + ms;
  for (;;) {
    const v = await fn();
    if (v) return v;
    if (Date.now() > end) throw new Error(`timeout after ${ms} ms: ${what}`);
    await sleep(every);
  }
}

// match a flow's steps against the segments it recorded; returns the requests each step explains
function matchSteps(flow, rec) {
  const used = new Map(), problems = [];
  let prevT = -Infinity;
  for (const st of flow.steps.filter((x) => x._requests)) {
    const seg = rec[st._segment] || [];
    const who = st._initiator || st.from;
    const hits = st._requests.map((want) => seg.filter((r) => {
      const t = targetOf(r);
      const okT = want.endsWith(":*") ? t?.startsWith(want.slice(0, -1)) && t !== "js:app" : t === want;
      if (!okT) return false;
      if (st._media) return isMedia(r) && !r.stack.length && (st._media === "hover" ? !!r.fragment : !r.fragment);
      if (!t.startsWith("api:")) return true;
      return stackIds(r).includes(who);
    }));
    hits.forEach((h, i) => { if (!h.length && !st._optional) problems.push(`${st._segment}: no ${st._requests[i]} from ${st._media ? `the ${st._media} <audio>` : who}`); });
    const all = hits.flat();
    for (const r of all) used.set(r, st);
    const t0 = Math.min(...all.map((r) => r.t));
    if (all.length && !st._parallel && t0 < prevT) problems.push(`${st._segment}: ${st._requests.join(", ")} was sent before the step drawn above it`);
    if (all.length) prevT = Math.max(prevT, t0);
  }
  const segs = sorted(flow.steps.map((x) => x._segment).filter(Boolean));
  const extra = segs.flatMap((sg) => (rec[sg] || []).filter((r) => !used.has(r)).map((r) => `${sg}: ${r.method} ${targetOf(r) || "?"} (${stackIds(r).join(">") || r.initiatorType})`));
  return { problems, extra };
}

// does the model explain a recorded request? (static files through index.html / import edges, API calls through an
// http edge from a module on the request's stack, <audio> requests through an http edge from a module with a media element)
function explained(r) {
  const t = targetOf(r);
  if (!t) return `unknown target ${r.method} ${new URL(r.url).pathname.replace(/[0-9a-f]{10}/g, "<id>")}`;
  if (!NODES.has(t) && !BE_IDS.has(t)) return `${t} is not a node`;
  if (t === "web:index.html") return null;
  if (t === "web:css" || t === "web:vendor/d3" || t === "js:app") return edgesWhere((e) => e.from === "web:index.html" && e.to === t).length ? null : `no edge index.html → ${t}`;
  if (t.startsWith("js:")) {
    const from = jsId(stemOf(r.initiatorUrl || ""));
    return edgesWhere((e) => e.kind === "import" && e.from === from && e.to === t).length || omittedCovers(`edge:${from}->${t}`) ? null : `no import ${from} → ${t}`;
  }
  const froms = edgesWhere((e) => e.kind === "http" && e.to === t).map((e) => e.from);
  if (isMedia(r) && !r.stack.length) { const who = r.fragment ? "js:map" : "js:player"; return froms.includes(who) ? null : `no http edge to ${t} from ${who} (<audio>${r.fragment ? " with #t=" : ""})`; }
  return froms.some((f) => stackIds(r).includes(f)) ? null : `no http edge to ${t} from ${stackIds(r).join(" or ")}`;
}

async function runtime(rec) {
  let sb = null, b = null;
  const shot = async (name) => { if (!SHOTS) return; mkdirSync(SHOTS, { recursive: true }); await b.shot(join(SHOTS, `${name}.png`)); };
  const errorsAt = {}, others = [];   // others: requests of the browsers the choose-folder flow opens
  const seg = (name) => { b.mark(name); rec[name] = null; };
  const done = (name) => { rec[name] = b.segment(name); };
  const ev = (expr) => b.eval(expr);
  const store = (expr) => ev(`(async () => { const { store } = await import('/store.js'); return ${expr}; })()`);
  const rect = async (sel) => {
    const r = await ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return null; e.scrollIntoView({ block: "center" }); const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width }; })()`);
    if (!r || !r.w) throw new Error(`not on the page: ${sel}`);
    return r;
  };
  const clickSel = async (sel) => { const r = await rect(sel); await b.click(r.x, r.y); };
  // a passive probe in the page: trusted pointerdown/keydown events, and any sheet, <dialog> or name popover opening
  const watchInputs = () => ev(`(() => { const P = window.__feProbe = { inputs: 0, sheets: 0 };
    for (const t of ["pointerdown", "keydown"]) addEventListener(t, (e) => { if (e.isTrusted) P.inputs++; }, true);
    const open = () => document.querySelector(".modal.on, dialog[open]") || document.querySelector("#m-namer")?.style.display === "block";
    new MutationObserver(() => { if (open()) P.sheets++; }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["class", "style", "open"] }); })()`);
  // do one input in its own segment, wait for the write it should cause, and say what came between
  const oneInput = async (name, want, act) => {
    await ev("void Object.assign(window.__feProbe, { inputs: 0, sheets: 0 })");
    const d0 = b.dialogs.length;
    seg(name);
    await act();
    await b.waitForRequest((r) => r.seg === name && targetOf(r) === want, { timeout: 15000 });
    const p = await ev("({ inputs: window.__feProbe.inputs, sheets: window.__feProbe.sheets })");
    await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
    done(name);
    const w = rec[name].filter((r) => r.method !== "GET");
    return { inputs: p.inputs, sheets: p.sheets, dialogs: b.dialogs.length - d0, writes: sorted(w.map(targetOf)), ok: w.every((r) => r.status === 200) };
  };
  const flowStep = async (name, fn) => {
    const before = b ? b.errors.length : 0;
    try { await fn(); }
    catch (e) { check(`fe:flow.${name}.ran`, "runtime", `drive the ${name} flow end to end`, "no error", String(e.message || e).slice(0, 400)); }
    if (b) { errorsAt[name] = b.errors.slice(before); try { await shot(name); } catch {} }
  };

  try {
    const out = await run("uv", ["run", "python", "tools/arch/sandbox.py", "up", ...(ARGS.work ? ["--work", ARGS.work] : [])], { timeout: 300000 });
    sb = lastJson(out);
    SB.add(sb.work);
    const realData = resolve(ROOT, "data");
    check("fe:sandbox.up", "runtime", "tools/arch/sandbox.py up: a loopback server on its own port, on copies of data/ and a fixture vault inside its work folder",
      { host: "127.0.0.1", not_user_port: true, data_in_work: true, vault_in_work: true, not_real_data: true },
      { host: new URL(sb.url).hostname, not_user_port: sb.port !== USER_PORT, data_in_work: sb.data.startsWith(sb.work + "/"),
        vault_in_work: sb.vault.startsWith(sb.work + "/"), not_real_data: resolve(sb.data) !== realData });
    measure("m:fe.sandbox.shoebox_cli", sb.shoebox_cli, "mode", "tools/arch/sandbox.py up: the real `shoebox` CLI if it writes only under the fixture vault and SHOEBOX_STATE, else a stub");

    // private strings (titles, names, boxes) so the output can be scanned for them; and the file rows
    const files = await api(sb, "/api/files"), fams = await api(sb, "/api/families"), boxes0 = await api(sb, "/api/shoeboxes");
    rec.private = new Set([
      ...files.flatMap((f) => [f.name, f.stem, f.title, f.idea_key, f.ableton_project?.split("/").pop(), ...(f.rel || "").split("/").slice(0, -1)]),
      ...fams.families.flatMap((F) => [F.title, F.auto_title, ...(F.projects || []).map((p) => p.split("/").pop())]),
    ].filter((x) => typeof x === "string" && x.length >= 5).map((x) => x.toLowerCase()));
    const byId = new Map(files.map((f) => [f.id, f]));
    const DEC = join(sb.data, "decisions.json"), STATE = join(sb.data, "state.json");
    const fileHash = (p) => (existsSync(p) ? sha(readFileSync(p)) : null);

    // ---------------------------------------------------------- 1. page load
    const dec0 = fileHash(DEC), st0 = fileHash(STATE);
    b = await launch(sb.url, { width: 1600, height: 1000, mark: "load" });
    rec.load = null;
    await flowStep("load", async () => {
      await b.idle({ quiet: 800, timeout: 30000, ignore: isMedia });
      await until(() => ev("!!document.querySelector('#readout').textContent && !!document.querySelector('#tab-rules #b-rules')"), 15000, 100, "app booted");
      await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
      done("load");
      await watchInputs();
      const L = rec.load, api = L.filter((r) => targetOf(r)?.startsWith("api:")), mods = L.filter((r) => targetOf(r)?.startsWith("js:"));
      const doc = L[0];
      check("fe:flow.load.document", "runtime", "first request of the load: GET / → index.html", { target: "web:index.html", status: 200, mime: "text/html" },
        { target: targetOf(doc), status: doc?.status, mime: doc?.mime });
      const parser = L.filter((r) => r.initiatorType === "parser");
      check("fe:flow.load.static", "runtime", "requests the HTML parser makes: the stylesheets, vendored d3 and app.js, all 200",
        { targets: sorted(["web:css", "web:vendor/d3", "js:app"]), css: sorted(HTML_CSS), ok: true },
        { targets: sorted(parser.map(targetOf)), css: sorted(parser.filter((r) => targetOf(r) === "web:css").map((r) => new URL(r.url).pathname.slice(1))), ok: parser.every((r) => r.status === 200) });
      const badImporter = mods.filter((r) => targetOf(r) !== "js:app" && !IMPORTS.some((i) => i.from === stemOf(r.initiatorUrl || "") && i.to === targetOf(r).slice(3)));
      check("fe:flow.load.modules", "runtime", "every web/*.js fetched exactly once (200), each by a module that statically imports it",
        { modules: MODULES.map(jsId), once: true, ok: true, wrong_importer: [] },
        { modules: sorted(mods.map(targetOf)), once: mods.length === new Set(mods.map(targetOf)).size, ok: mods.every((r) => r.status === 200), wrong_importer: badImporter.map(targetOf) });
      const modDone = Math.max(...mods.map((r) => r.t + (r.ms ?? 0))), apiStart = Math.min(...api.map((r) => r.t));
      check("fe:flow.load.order", "runtime", "the whole module graph is loaded before the first API call is sent", true, modDone <= apiStart);
      const fromStore = api.filter((r) => stackIds(r).includes("js:store")).map(targetOf);
      check("fe:flow.load.api", "runtime", "API calls of the load and the module that made each (initiator stack): loadAll() in store.js, then queue.js's and rules.js's init()",
        { store: ["api:GET /api/families", "api:GET /api/files", "api:GET /api/library", "api:GET /api/map", "api:GET /api/shoeboxes", "api:GET /api/state"],
          queue: ["api:GET /api/queue"], rules: ["api:GET /api/rules"], all_200: true },
        { store: sorted(fromStore), queue: sorted(api.filter((r) => stackIds(r)[1] === "js:queue").map(targetOf)),
          rules: sorted(api.filter((r) => stackIds(r)[1] === "js:rules").map(targetOf)), all_200: api.every((r) => r.status === 200) });
      check("fe:flow.load.no-writes", "runtime", "the load sends no POST/PUT and leaves decisions.json and state.json byte-identical",
        { writes: 0, decisions: dec0, state: st0 }, { writes: L.filter((r) => r.method !== "GET").length, decisions: fileHash(DEC), state: fileHash(STATE) });
      const last = Math.max(...api.map((r) => r.t + (r.ms ?? 0)));
      measure("m:fe.load.requests", L.length, "requests", "everything the browser fetched during the load (CDP Network)");
      measure("m:fe.load.modules", mods.length, "modules", "module scripts fetched during the load");
      measure("m:fe.load.api_calls", api.length, "requests", "API calls during the load");
      measure("m:fe.load.total_ms", last - doc.t, "ms", "GET / sent → last load API call finished, as the browser saw it");
      measure("m:fe.load.api_ms", last - apiStart, "ms", "first load API call sent → last finished");
      measure("m:fe.load.families_ms", L.find((r) => targetOf(r) === "api:GET /api/families")?.ms, "ms", "GET /api/families during the load, sent → finished (browser)");
      measure("m:fe.load.files_ms", L.find((r) => targetOf(r) === "api:GET /api/files")?.ms, "ms", "GET /api/files during the load, sent → finished (browser)");
      measure("m:fe.load.kb", Math.round(L.reduce((a, r) => a + (r.bytes || 0), 0) / 1024), "KiB", "bytes on the wire for the whole load");
    });

    // ---------------------------------------------------------- 2. click a dot to play
    let played = null;
    await flowStep("play", async () => {
      const pick = await ev(`(async () => {
        const m = await import('/map.js'); const { store } = await import('/store.js');
        const st = m.debug().stage;
        const ds = m.dots().filter((d) => d.kind === 'rung' && d.fam).map((d) => ({ ...d, ...m.where(d.id) }));
        const ok = ds.filter((d) => d.x > st.x0 + 40 && d.x < st.x1 - 170 && d.y > st.y0 + 60 && d.y < st.y1 - 40 &&
          ds.every((o) => o.id === d.id || Math.hypot(o.x - d.x, o.y - d.y) > 5) &&
          store.byId.get(d.id)?.ext === 'wav' && store.byId.get(d.id)?.busiest > 10 && (store.famById.get(d.fam)?.n_rungs || 0) >= 2);
        ok.sort((a, b) => (store.famById.get(a.fam).n_stems - store.famById.get(b.fam).n_stems) || a.id.localeCompare(b.id));
        const d = ok[0];
        return d && { id: d.id, fam: d.fam, x: d.x, y: d.y, mains: store.famById.get(d.fam).rungs.map((r) => r.main) };
      })()`);
      if (!pick) throw new Error("no clickable dot");
      played = pick;
      seg("play.click");
      await b.click(pick.x, pick.y);
      await b.waitForRequest((r) => r.seg === "play.click" && isMedia(r) && !r.fragment && r.status === 206 && r.range && !/^bytes=0-$/.test(r.range), { timeout: 15000, done: false });
      await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
      await sleep(800);
      const c1 = await ev(`(async () => (await import('/player.js')).current())()`);
      await sleep(600);
      const c2 = await ev(`(async () => (await import('/player.js')).current())()`);
      const dbg = await ev(`(async () => (await import('/player.js')).debug())()`);
      const ui = await store(`({ selected: store.ui.selected, focus: store.ui.focus })`);
      done("play.click");
      const P = rec["play.click"], audio = P.filter((r) => targetOf(r) === "api:GET /api/audio/<id>" && !r.fragment), peaks = P.filter((r) => targetOf(r) === "api:GET /api/peaks/<id>");
      check("fe:flow.play.click", "runtime", "a click on a dot selects its family and focuses the file (store.ui)", { selected: pick.fam, focus: pick.id }, ui);
      const pp = peaks.filter((r) => stackIds(r).includes("js:player")), panelPk = peaks.filter((r) => stackIds(r)[1] === "js:panel");
      const pid = (r) => new URL(r.url).pathname.split("/").pop();
      check("fe:flow.play.peaks", "runtime", "GET /api/peaks/<id> for the clicked file from player.js (map.js → player.play → show), and the panel's own peaks for the family's versions from panel.js",
        { player: [pick.id], panel_subset_of_family: true, panel_has_clicked: true, all_200: true },
        { player: pp.map(pid), panel_subset_of_family: panelPk.every((r) => fams.families.find((F) => F.id === pick.fam)?.members.includes(pid(r))),
          panel_has_clicked: panelPk.some((r) => pid(r) === pick.id), all_200: peaks.every((r) => r.status === 200) });
      const total = (r) => +r.contentRange?.split("/")[1];
      const f = byId.get(pick.id);
      check("fe:flow.play.audio-range", "runtime", "the <audio> element's requests for /api/audio/<id>: ranged (Range header), answered 206 with Content-Range; the first from byte 0, then a seek to the busiest point",
        { media: true, all_206: true, content_range: true, first_from_0: true, then_seek: true, file: pick.id },
        { media: audio.length > 0 && audio.every((r) => isMedia(r) && !r.stack.length), all_206: audio.every((r) => r.status === 206), content_range: audio.every((r) => !!r.contentRange),
          first_from_0: audio[0]?.range === "bytes=0-", then_seek: audio.slice(1).some((r) => +r.range?.match(/bytes=(\d+)-/)?.[1] > 0),
          file: [...new Set(audio.map(pid))].join() });
      check("fe:flow.play.t7-file", "runtime", "the 206's Content-Range total equals the size of the bounce on the T7 (stat only): the server streams the original",
        statSync(f.path).size, total(audio[0]));
      check("fe:flow.play.playing", "runtime", "player.current() after the click: this file, playing, position advancing",
        { id: pick.id, playing: true, advancing: true }, { id: c2?.id, playing: c2?.playing, advancing: c2?.t > c1?.t });
      const cur = dbg.players.find((p) => p.id === pick.id);
      check("fe:flow.play.webaudio", "runtime", "player.debug(): AudioContext running, the deck's audio elements, the playing one's src is /api/audio/<id> and its gain is up",
        { ctx: "running", elements: AUDIO.deck_elements, src: true, gain_up: true },
        { ctx: dbg.ctx, elements: dbg.players.length, src: !!cur?.src.endsWith(`/api/audio/${pick.id}`), gain_up: cur?.gain > 0 });
      measure("m:fe.play.audio_status", audio[0]?.status, "HTTP status", "status of the <audio> element's requests");
      measure("m:fe.play.audio_requests", audio.length, "requests", "ranged audio requests after one click (start, then seek)");
      measure("m:fe.play.panel_peaks", panelPk.length, "requests", "peaks requests panel.js makes when the click selects the family");
      measure("m:fe.play.first_byte_ms", audio[0] ? audio[0].t + (audio[0].ttfb ?? 0) - Math.min(...P.map((r) => r.t)) : null, "ms", "first request after the click sent → first audio response headers");
      measure("m:fe.play.peaks_ms", pp[0]?.ms, "ms", "GET /api/peaks/<id> from player.js, sent → finished");
      const twice = peaks.filter((r) => pid(r) === pick.id);
      check("fe:finding.peaks-twice", "runtime", "recorded traffic of one click on a dot: every GET /api/peaks/<id> for the clicked bounce, and the module that sent each",
        { from: ["js:panel", "js:player"], requests: 2 }, { from: sorted(twice.map((r) => stackIds(r)[1])), requests: twice.length });
      measure("m:fe.finding.peaks_per_click", twice.length, "requests", "GET /api/peaks/<id> for the clicked bounce after one click");

      // a second version from the panel's ▶: the deck crossfades between its two audio elements
      const other = pick.mains.find((x) => x !== pick.id);
      if (!other) throw new Error("family has one version");
      const btn = await rect(`#family [data-act="play"][data-id="${other}"]`);
      seg("play.xfade");
      await b.click(btn.x, btn.y);
      const samples = [];
      const end = Date.now() + 1500;
      while (Date.now() < end) {
        const d = await ev(`(async () => (await import('/player.js')).debug())()`);
        samples.push(d.players.map((p) => ({ id: p.id, paused: p.paused, gain: p.gain })));
        await sleep(15);
      }
      await b.idle({ quiet: 400, timeout: 15000, ignore: isMedia });
      done("play.xfade");
      const overlap = samples.some((s) => s.some((p) => p.id === pick.id && !p.paused) && s.some((p) => p.id === other && !p.paused));
      const fin = samples.at(-1);
      const fading = samples.some((s) => { const o = s.find((p) => p.id === pick.id); return o && !o.paused && o.gain > 0 && o.gain < (cur?.gain ?? 1) - 0.01; });
      check("fe:flow.play.crossfade", "runtime", "player.debug() sampled every ~15 ms after ▶ on another version: both audio elements play at once while the old gain ramps down, then the old one pauses",
        { overlap: true, old_ramped: true, end: { old: { paused: true, gain0: true }, new: { playing: true, gain_up: true } } },
        { overlap, old_ramped: fading, end: { old: { paused: !!fin.find((p) => p.id === pick.id)?.paused, gain0: (fin.find((p) => p.id === pick.id)?.gain ?? 1) < 0.01 },
          new: { playing: fin.some((p) => p.id === other && !p.paused), gain_up: (fin.find((p) => p.id === other)?.gain ?? 0) > 0 } } });
      measure("m:fe.play.xfade_polls", samples.length, "polls", "player.debug() readings taken during the crossfade");
      await b.key("Escape");
      await sleep(300);
    });

    // ---------------------------------------------------------- 3. search (cold, warm, cached)
    await flowStep("search", async () => {
      const cacheFile = () => readdirSync(join(sb.data, "clap")).filter((f) => /^text_cache\..*\.json$/.test(f)).map((f) => join(sb.data, "clap", f))[0];
      const cacheKeys = () => { const p = cacheFile(); return p ? Object.keys(JSON.parse(readFileSync(p, "utf8"))) : []; };
      const nonce = Date.now().toString(36);
      const Q1 = `warm tape hiss and soft piano ${nonce}`, Q2 = `bright synth arpeggio over drums ${nonce}`;
      const keys0 = cacheKeys();
      if (keys0.includes(Q1) || keys0.includes(Q2)) throw new Error("query already cached");
      const st0 = await api(sb, "/api/search/status");
      const helpers0 = childrenOf(sb.pid).filter((c) => c.includes("clap_helper")).length;
      const msgs = new Set();
      const go = async (name, q, first) => {
        if (first) await b.key("/"); else await ev(`document.querySelector('#m-q').focus(), document.querySelector('#m-q').select()`);
        await b.type(q);
        seg(name);
        await b.key("Enter");
        const r = await (async () => {
          const end = Date.now() + 240000;
          for (;;) {
            const hit = b.requests.find((x) => x.seg === name && targetOf(x) === "api:POST /api/search" && x.done);
            if (hit) return hit;
            msgs.add(await ev(`document.querySelector('#m-qmsg').textContent`));
            if (Date.now() > end) throw new Error(`no answer to POST /api/search (${name})`);
            await sleep(150);
          }
        })();
        await b.idle({ quiet: 400, timeout: 15000, ignore: isMedia });
        done(name);
        return r;
      };
      const cold = await go("search.cold", Q1, true);
      const st1 = await api(sb, "/api/search/status");
      const helpers1 = childrenOf(sb.pid).filter((c) => c.includes("clap_helper")).length;
      const warm = await go("search.warm", Q2, false);
      const cached = await go("search.cached", Q1, false);
      const ui = await store(`({ n: store.ui.search?.results.length, rows: document.querySelectorAll('#m-results .m-res').length, lit: document.querySelector('#p-count').textContent.includes('lit') })`);
      const segs = ["search.cold", "search.warm", "search.cached"];
      check("fe:flow.search.status", "runtime", "each search: one GET /api/search/status from search.js, sent before the POST",
        segs.map(() => ({ status_calls: 1, from_search: true, before_post: true })),
        segs.map((s) => { const R = rec[s], st = R.filter((r) => targetOf(r) === "api:GET /api/search/status"), po = R.find((r) => targetOf(r) === "api:POST /api/search");
          return { status_calls: st.length, from_search: st.every((r) => stackIds(r).includes("js:search")), before_post: st.every((r) => r.t <= po.t) }; }));
      check("fe:flow.search.no-polling", "runtime", "while a search runs the page does not poll: no request in the segment besides status, the search and its results' follow-ups",
        [], segs.flatMap((s) => rec[s].filter((r) => !["api:GET /api/search/status", "api:POST /api/search"].includes(targetOf(r))).map((r) => `${s}: ${r.method} ${targetOf(r)}`)));
      const body = parseBody(cold);
      check("fe:flow.search.post", "runtime", "POST /api/search from search.js: body {q, pins, unpins, k}, q as typed, k fixed; answered 200",
        { keys: ["k", "pins", "q", "unpins"], q: true, k: 40, from_search: true, status: [200, 200, 200] },
        { keys: Object.keys(body || {}).sort(), q: body?.q === Q1, k: body?.k, from_search: stackIds(cold).includes("js:search"), status: [cold, warm, cached].map((r) => r.status) });
      check("fe:flow.search.cold", "runtime", "before the first new words the CLAP helper is idle with no process; after it, ready, one clap_helper.py child of the server; the page said it was waking it",
        { before: "idle", after: "ready", processes: [0, 1], waking_message: true },
        { before: st0.helper, after: st1.helper, processes: [helpers0, helpers1], waking_message: [...msgs].some((m) => /waking the CLAP listener/.test(m)) });
      check("fe:flow.search.warm", "runtime", "browser-seen latency: cold (helper starts) > warm (helper up, new words) and > cached (words already embedded)",
        { cold_slowest: true }, { cold_slowest: cold.ms > warm.ms && cold.ms > cached.ms });
      const keys1 = cacheKeys();
      check("fe:flow.search.text-cache", "runtime", "data/clap/text_cache.<model>.json in the sandbox gains exactly the two new queries' keys",
        { added: 2, has_q1: true, has_q2: true }, { added: keys1.length - keys0.length, has_q1: keys1.includes(Q1), has_q2: keys1.includes(Q2) });
      check("fe:flow.search.render", "runtime", "setSearch(): store.ui.search holds k results, #m-results lists them grouped, the song list shows a lit count",
        { n: 40, rows: true, lit: true }, { n: ui.n, rows: ui.rows > 0, lit: ui.lit });
      measure("m:fe.search.k", body?.k, "results", "k in the POST /api/search body");
      measure("m:fe.search.cold_ms", cold.ms, "ms", "POST /api/search with new words and the helper idle, sent → finished (browser)");
      measure("m:fe.search.warm_ms", warm.ms, "ms", "POST /api/search with new words, helper running (browser)");
      measure("m:fe.search.cached_ms", cached.ms, "ms", "POST /api/search with words already in the text cache (browser)");
      measure("m:fe.search.status_ms", rec["search.cold"].find((r) => targetOf(r) === "api:GET /api/search/status")?.ms, "ms", "GET /api/search/status before the cold search (browser)");
      await b.key("Escape");
    });

    // ---------------------------------------------------------- 4. same-song decision
    await flowStep("decide", async () => {
      seg("decide.open");
      await b.key("q");
      await b.waitForRequest((r) => r.seg === "decide.open" && targetOf(r) === "api:GET /api/queue", { timeout: 15000 });
      await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
      done("decide.open");
      const key = await until(() => ev(`document.querySelector('#tab-queue .q-it.cur')?.dataset.key`), 5000, 100, "a queue item");
      const [a, bb] = key.split("|");
      const before = await store(`({ fa: store.famOf.get(${JSON.stringify(a)}), fb: store.famOf.get(${JSON.stringify(bb)}), pieces: store.stats.pieces })`);
      const d0 = readJson(DEC);
      seg("decide.y");
      await b.key("y");
      const post = await b.waitForRequest((r) => r.seg === "decide.y" && targetOf(r) === "api:POST /api/decide", { timeout: 15000 });
      await b.waitForRequest((r) => r.seg === "decide.y" && targetOf(r) === "api:GET /api/rules", { timeout: 15000 });
      await b.idle({ quiet: 600, timeout: 15000, ignore: isMedia });
      done("decide.y");
      const after = await store(`({ fa: store.famOf.get(${JSON.stringify(a)}), fb: store.famOf.get(${JSON.stringify(bb)}), pieces: store.stats.pieces, keys: [...document.querySelectorAll('#tab-queue .q-it')].map((e) => e.dataset.key) })`);
      const d1 = readJson(DEC);
      const Y = rec["decide.y"], fin = post.t + post.ms;
      const q0 = rec["decide.open"].filter((r) => targetOf(r) === "api:GET /api/queue");
      check("fe:flow.decide.queue", "runtime", "Q opens the tab: GET /api/queue from queue.js (its tab observer), 200", { from_queue: true, status: 200 },
        { from_queue: q0.length > 0 && q0.every((r) => stackIds(r).includes("js:queue")), status: q0[0]?.status });
      const pb = parseBody(post);
      check("fe:flow.decide.post", "runtime", "Y: POST /api/decide from queue.js through panel.js's post(), body {pairs: [[a, b]], verdict: confirm} with the pair's file ids, 200",
        { pairs: [[a, bb]], verdict: "confirm", stack: ["js:panel", "js:queue"], status: 200 },
        { pairs: pb?.pairs, verdict: pb?.verdict, stack: stackIds(post).filter((m) => m !== "js:lib").slice(0, 2), status: post.status });
      const k = [a, bb].sort().join("|");
      const changed = Object.keys({ ...d0, ...d1 }).filter((s) => s !== "links" && !same(d0[s], d1[s]));
      const linkDiff = Object.keys({ ...d0.links, ...d1.links }).filter((x) => d0.links[x] !== d1.links[x]);
      check("fe:flow.decide.file", "runtime", "decisions.json in the sandbox: exactly one change, links[a|b] = confirm (pair sorted)",
        { links_changed: [k], value: "confirm", was: null, other_sections_changed: [] },
        { links_changed: linkDiff, value: d1.links[k], was: d0.links[k] ?? null, other_sections_changed: changed });
      const refetch = (t) => Y.filter((r) => targetOf(r) === t);
      check("fe:flow.decide.refetch", "runtime", "after the POST answers: reloadFamilies() in store.js GETs /api/families; its families event makes queue.js GET /api/queue and rules.js GET /api/rules",
        { families: { from: "js:store", after_post: true }, queue: { from: "js:queue", after_post: true }, rules: { from: "js:rules", after_post: true } },
        Object.fromEntries([["families", "api:GET /api/families"], ["queue", "api:GET /api/queue"], ["rules", "api:GET /api/rules"]].map(([n, t]) =>
          [n, { from: sorted(refetch(t).map((r) => stackIds(r)[1])).join() || null, after_post: refetch(t).length > 0 && refetch(t).every((r) => r.t >= fin) }])));
      check("fe:flow.decide.merged", "runtime", "families recomputed: the two files' families were different and are now one; songs (stats.pieces) down by one; the pair left the queue",
        { before_same: false, after_same: true, pieces: before.pieces - 1, still_queued: false },
        { before_same: before.fa === before.fb, after_same: after.fa === after.fb, pieces: after.pieces, still_queued: after.keys.includes(key) });
      measure("m:fe.decide.post_ms", post.ms, "ms", "POST /api/decide, sent → finished (browser)");
      measure("m:fe.decide.families_ms", refetch("api:GET /api/families")[0]?.ms, "ms", "GET /api/families after the decision (browser)");
      measure("m:fe.decide.roundtrip_ms", Math.max(...Y.map((r) => r.t + (r.ms ?? 0))) - post.t, "ms", "POST /api/decide sent → last refetch finished");
      measure("m:fe.decide.pieces_before", before.pieces, "songs", "store.stats.pieces before Y");
      measure("m:fe.decide.pieces_after", after.pieces, "songs", "store.stats.pieces after the refetch");
      await b.key("q");
      await sleep(300);
    });

    // ---------------------------------------------------------- 5. islands and saved searches → PUT /api/state
    await flowStep("state", async () => {
      await b.key("Escape");
      await sleep(200);
      const putOf = (name) => b.waitForRequest((r) => r.seg === name && targetOf(r) === "api:PUT /api/state", { timeout: 15000 });
      const s0 = readJson(STATE) || { islands: [], searches: [] };
      // save the search on screen
      const sv = await rect("#m-save");
      await b.click(sv.x, sv.y);
      await sleep(200);
      await b.type("fe verify search");
      seg("state.search");
      await b.key("Enter");
      const p1 = await putOf("state.search");
      await sleep(400);
      done("state.search");
      const s1 = readJson(STATE);
      // shift-drag a loop around a cluster
      const box = await ev(`(async () => {
        const m = await import('/map.js'); const { store } = await import('/store.js');
        const st = m.debug().stage;
        const c = store.families.filter((F) => F.n_rungs >= 3).map((F) => ({ id: F.id, ...m.famBox(F.id) }))
          .filter((b) => b.cx - b.r - 40 > st.x0 && b.cx + b.r + 40 < st.x1 - 170 && b.cy - b.r - 40 > st.y0 + 40 && b.cy + b.r + 40 < st.y1);
        c.sort((a, b) => b.n - a.n || a.id.localeCompare(b.id));
        return c[0] || null;
      })()`);
      if (!box) throw new Error("no cluster to loop");
      const R = box.r + 22, pts = Array.from({ length: 25 }, (_, i) => [box.cx + R * Math.cos((i / 24) * 2 * Math.PI), box.cy + R * Math.sin((i / 24) * 2 * Math.PI)]);
      await b.dragPath(pts, { shift: true });
      await b.move(150, 60, {}, 1);
      await sleep(250);
      await b.type("fe verify island");
      seg("state.island");
      await b.key("Enter");
      const p2 = await putOf("state.island");
      await sleep(400);
      done("state.island");
      const s2 = readJson(STATE);
      const isl = s2.islands.at(-1);
      // delete it from the Islands tab (×)
      await clickSel(`#tabs button[data-tab="islands"]`);
      await sleep(200);
      const x = await rect(`#tab-islands .item[data-id="${isl.id}"] button[data-del]`);
      const del1 = await oneInput("state.delete", "api:PUT /api/state", () => b.click(x.x, x.y));
      const p3 = rec["state.delete"].find((r) => targetOf(r) === "api:PUT /api/state");
      const s3 = readJson(STATE);
      const puts = (n) => rec[n].filter((r) => targetOf(r) === "api:PUT /api/state");
      const okPut = (r) => ({ from_store: stackIds(r)[1] === "js:store", status: r.status, keys: Object.keys(parseBody(r) || {}).sort() });
      check("fe:flow.state.put", "runtime", "each change (save a search, make an island, delete it) sends exactly one PUT /api/state from store.js's saveState() timer, body the whole {islands, searches}, 200",
        [1, 1, 1].map(() => ({ puts: 1, from_store: true, status: 200, keys: ["islands", "searches"] })),
        ["state.search", "state.island", "state.delete"].map((n) => ({ puts: puts(n).length, ...okPut(puts(n)[0] || { stack: [] }) })));
      check("fe:flow.state.file", "runtime", "state.json in the sandbox equals each PUT's body (the server replaces the file whole): searches +1, islands +1 with the looped dots, then islands back",
        { search_added: 1, island_added: 1, island_members: true, island_removed: true, equals_body: [true, true, true] },
        { search_added: s1.searches.length - (s0.searches || []).length, island_added: s2.islands.length - (s0.islands || []).length, island_members: isl.members.length > 0 && isl.name === "fe verify island",
          island_removed: s3.islands.length === (s0.islands || []).length, equals_body: [[p1, s1], [p2, s2], [p3, s3]].map(([p, s]) => same(parseBody(p), s)) });
      // the same for a saved search (the one saved above)
      await clickSel(`#tabs button[data-tab="searches"]`);
      const del2 = await oneInput("finding.search-delete", "api:PUT /api/state", () => clickSel("#tab-searches .item:last-of-type button[data-del]"));
      const s4 = readJson(STATE), direct = { inputs: 1, sheets: 0, dialogs: 0, writes: ["api:PUT /api/state"], ok: true };
      check("fe:finding.state-delete", "runtime", "one click on × for an island, then for a saved search, with a probe counting inputs, sheets and dialogs: PUT /api/state follows with nothing in between, and state.json has one fewer of each",
        { island: direct, search: direct, islands: -1, searches: -1 }, { island: del1, search: del2, islands: s3.islands.length - s2.islands.length, searches: s4.searches.length - s3.searches.length });
      measure("m:fe.state.put_ms", p2.ms, "ms", "PUT /api/state, sent → finished (browser)");
      measure("m:fe.state.island_members", isl.members.length, "bounces", "files in the island made by the loop");
      await clickSel(`#tabs button[data-tab="families"]`);
    });

    // ---------------------------------------------------------- 6. adopt into a shoebox, and drop one bounce into a box
    await flowStep("adopt", async () => {
      await b.key("Escape");
      const famId = await store(`(() => {
        const ok = store.families.filter((F) => F.n_rungs >= 2 && !F.boxes?.length && !F.adopted && F.n_stems <= 6 && !(F.projects || []).length);
        ok.sort((a, b) => a.n_files - b.n_files || a.id.localeCompare(b.id));
        return ok[0]?.id || null;
      })()`);
      if (!famId) throw new Error("no family to adopt");
      const fam = (await api(sb, "/api/families")).families.find((F) => F.id === famId);
      seg("adopt.select");
      await clickSel(`#p-rows .p-row[data-id="${famId}"]`);
      await until(() => ev(`!!document.querySelector('#family [data-act="adopt"]')`), 5000, 100, "panel with Adopt");
      await b.idle({ quiet: 400, timeout: 15000, ignore: isMedia });
      done("adopt.select");
      const selPk = rec["adopt.select"];
      check("fe:flow.adopt.select", "runtime", "picking the song in the list: only GET /api/peaks/<id> from panel.js, each for a file of that family",
        { all_peaks_from_panel: true, in_family: true, some: true },
        { all_peaks_from_panel: selPk.every((r) => targetOf(r) === "api:GET /api/peaks/<id>" && stackIds(r)[1] === "js:panel"),
          in_family: selPk.every((r) => fam.members.includes(new URL(r.url).pathname.split("/").pop())), some: selPk.length > 0 });
      const vault0 = hashTree(sb.vault), sbs0 = hashTree(sb.shoebox_state), dec0 = fileHash(DEC);
      seg("adopt.open");
      await clickSel(`#family [data-act="adopt"]`);
      await b.waitForRequest((r) => r.seg === "adopt.open" && targetOf(r) === "api:POST /api/shoeboxes/preview", { timeout: 15000 });
      await b.idle({ quiet: 400, timeout: 15000, ignore: isMedia });
      done("adopt.open");
      await clickSel("#p-adTitle");
      await ev(`document.querySelector('#p-adTitle').select()`);
      seg("adopt.title");
      await b.type("fe verify box");
      await b.waitForRequest((r) => r.seg === "adopt.title" && targetOf(r) === "api:POST /api/shoeboxes/preview", { timeout: 15000 });
      await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
      done("adopt.title");
      const shown = await ev(`document.querySelector('#p-adPreview').textContent`);
      const lines = shown.split("\n").filter((l) => /^ {3}## .+ {2}← {2}/.test(l)).map((l) => l.replace(/^ {3}## .+? {2}← {2}/, ""));
      const vault1 = hashTree(sb.vault), sbs1 = hashTree(sb.shoebox_state), dec1 = fileHash(DEC);
      check("fe:flow.adopt.preview-no-write", "runtime", "after the sheet opened and the title was edited (two previews): fixture vault, shoebox CLI state and decisions.json byte-identical (sha256 of every file)",
        { vault: [], shoebox_state: [], decisions: true }, { vault: treeDiff(vault0, vault1), shoebox_state: treeDiff(sbs0, sbs1), decisions: dec0 === dec1 });
      const prevs = [...rec["adopt.open"], ...rec["adopt.title"]].filter((r) => targetOf(r) === "api:POST /api/shoeboxes/preview");
      const pb = parseBody(prevs[0]);
      check("fe:flow.adopt.preview", "runtime", "POST /api/shoeboxes/preview from writes.js when the sheet opens and again after a title edit; body {do, family, title, date, projects, versions, stems, star} with the family's file ids; 200",
        { n: 2, from_writes: true, keys: ["date", "do", "family", "projects", "star", "stems", "title", "versions"], versions_in_family: true, status: true },
        { n: prevs.length, from_writes: prevs.every((r) => stackIds(r)[1] === "js:writes"), keys: Object.keys(pb || {}).sort(),
          versions_in_family: (pb?.versions || []).every((v) => fam.members.includes(v)), status: prevs.every((r) => r.status === 200) });
      seg("adopt.write");
      await clickSel("#p-adGo");
      await b.waitForRequest((r) => r.seg === "adopt.write" && targetOf(r) === "api:GET /api/shoeboxes", { timeout: 30000 });
      await b.idle({ quiet: 800, timeout: 20000, ignore: isMedia });
      done("adopt.write");
      const W = rec["adopt.write"];
      const writes = (t) => W.filter((r) => targetOf(r) === t);
      check("fe:flow.adopt.confirm-step", "runtime", "nothing that writes is sent before Write to vault is pressed",
        [], [...rec["adopt.select"], ...rec["adopt.open"], ...rec["adopt.title"]].filter((r) => r.method !== "GET" && targetOf(r) !== "api:POST /api/shoeboxes/preview").map((r) => targetOf(r)));
      const vault2 = hashTree(sb.vault), sbs2 = hashTree(sb.shoebox_state);
      const vd = treeDiff(vault1, vault2);
      const newDirs = vd.filter((k) => /^Shoeboxes\/[^/]+\/$/.test(k));
      const boxName = newDirs[0]?.slice("Shoeboxes/".length, -1);
      const lid = boxName ? readFileSync(join(sb.vault, "Shoeboxes", boxName, `${boxName}.md`), "utf8") : "";
      const sent = W.filter((r) => r.method !== "GET");
      check("fe:flow.adopt.write", "runtime", "Write to vault sends one request that writes, from writes.js: POST /api/shoeboxes/write with nothing but the token; no new preview; 200",
        { sent: ["api:POST /api/shoeboxes/write"], keys: ["token"], from_writes: true, all_200: true },
        { sent: sent.map(targetOf), keys: Object.keys(parseBody(sent[0] || {}) || {}), from_writes: sent.every((r) => stackIds(r)[1] === "js:writes"), all_200: W.every((r) => r.status === 200) });
      const around = lid.split("\n").filter((l) => l.trim() && !shown.includes(l.trim()));   // the command's empty note, summed up on the sheet as "new note"
      check("fe:flow.adopt.vault", "runtime", "the vault after Write: one new box, LOG.md appended by the shoebox CLI, every line the sheet showed in the note, no line linking a file or naming one of the song's files that it did not show, the fixture box untouched",
        { new_boxes: 1, changed: ["LOG.md", "Shoeboxes/<new box>/", "Shoeboxes/<new box>/<new box>.md"], lines_in_lid: true, unshown_about_song: 0, fixture_untouched: true },
        { new_boxes: newDirs.length, changed: sorted(vd.map((k) => (boxName ? k.split(boxName).join("<new box>") : k))), lines_in_lid: lines.length > 0 && lines.every((l) => lid.includes(l)),
          unshown_about_song: around.filter((l) => /file:\/\//.test(l) || fam.members.some((id) => l.includes(byId.get(id).name))).length,
          fixture_untouched: Object.keys(vault1).filter((k) => !k.startsWith(`Shoeboxes/${boxName}`) && k !== "LOG.md").every((k) => vault1[k] === vault2[k]) });
      const dd = readJson(DEC);
      check("fe:flow.adopt.decisions", "runtime", "decisions.json after Write: adopted[family] names the new box, titles[family] the typed title",
        { adopted: true, title: "fe verify box" }, { adopted: dd.adopted?.[famId]?.box === boxName, title: dd.titles?.[famId] });
      check("fe:flow.adopt.reload", "runtime", "then store.js reloads: GET /api/families (reloadFamilies) and GET /api/shoeboxes (reloadBoxes), after the write was sent",
        { families: true, shoeboxes: true }, Object.fromEntries([["families", "api:GET /api/families"], ["shoeboxes", "api:GET /api/shoeboxes"]].map(([n, t]) =>
          [n, writes(t).some((r) => stackIds(r).includes("js:store") && r.t >= (writes("api:POST /api/shoeboxes/write")[0]?.t ?? Infinity))])));
      measure("m:fe.adopt.previews", prevs.length, "requests", "POST /api/shoeboxes/preview before Write (open + one title edit)");
      measure("m:fe.adopt.write_ms", Math.max(...W.map((r) => r.t + (r.ms ?? 0))) - Math.min(...W.map((r) => r.t)), "ms", "Write to vault: first request sent → last finished");
      measure("m:fe.adopt.post_ms", writes("api:POST /api/shoeboxes/write")[0]?.ms, "ms", "POST /api/shoeboxes/write for an adopt (runs the shoebox CLI), browser-seen");
      measure("m:fe.adopt.cli_state_files", treeDiff(sbs1, sbs2).length, "files", "files the shoebox CLI changed in SHOEBOX_STATE");

      // drop: drag a dot onto the fixture box's lighthouse → a sheet shows the line → append line
      await clickSel("#p-adCancel");
      await b.key("Escape");
      await clickSel("#m-clear");   // the search dims most dots; clear it
      await b.move(150, 60, {}, 1);
      await b.key("0");             // and zoom back out (map.js resetView)
      await sleep(800);
      const fixture = boxes0[0]?.name;
      const plan = await ev(`(async () => {
        const m = await import('/map.js'); const { store } = await import('/store.js');
        const st = m.debug().stage, lh = m.lighthouses().find((l) => l.name === ${JSON.stringify(fixture)});
        const ds = m.dots().filter((d) => d.kind === 'rung').map((d) => ({ ...d, ...m.where(d.id) }));
        const ok = ds.filter((d) => d.x > st.x0 + 40 && d.x < st.x1 - 200 && d.y > st.y0 + 60 && d.y < st.y1 - 40 &&
          ds.every((o) => o.id === d.id || Math.hypot(o.x - d.x, o.y - d.y) > 6) && !(store.byId.get(d.id).boxes || []).length && d.a > 0.5);
        ok.sort((a, b) => a.id.localeCompare(b.id));
        return lh && ok[0] && { id: ok[0].id, x: ok[0].x, y: ok[0].y, lx: lh.x, ly: lh.y };
      })()`);
      if (!plan) throw new Error("no dot or lighthouse for the drop");
      seg("adopt.sheet");
      await b.drag(plan.x, plan.y, plan.lx, plan.ly - 4);
      await until(() => ev(`document.querySelector('#m-drop').classList.contains('on')`), 5000, 100, "drop sheet");
      await sleep(400);
      done("adopt.sheet");
      const line = (await ev(`document.querySelector('#m-dmLine').textContent`)).split("\n")[0];
      const vault3 = hashTree(sb.vault);
      const lidPath = join(sb.vault, "Shoeboxes", fixture, `${fixture}.md`);
      const lid0 = readFileSync(lidPath, "utf8");
      seg("adopt.drop");
      await clickSel("#m-dmOk");
      await b.move(150, 60, {}, 1);
      await b.waitForRequest((r) => r.seg === "adopt.drop" && targetOf(r) === "api:GET /api/shoeboxes", { timeout: 15000 });
      await b.idle({ quiet: 500, timeout: 15000, ignore: isMedia });
      done("adopt.drop");
      const lid1 = readFileSync(lidPath, "utf8"), vault4 = hashTree(sb.vault);
      const added = lid1.split("\n").filter((l) => !lid0.split("\n").includes(l) && !l.startsWith("updated:"));
      const section = lid1.split("\n").slice(0, lid1.split("\n").indexOf(added[0])).filter((l) => l.startsWith("## ")).at(-1);
      for (const bx of await api(sb, "/api/shoeboxes")) rec.private.add(bx.name.toLowerCase());   // box names never go in the output either
      const D = rec["adopt.drop"], dp = D.find((r) => targetOf(r) === "api:POST /api/shoeboxes/write"), ds = rec["adopt.sheet"].filter((r) => targetOf(r) === "api:POST /api/shoeboxes/preview");
      check("fe:flow.drop", "runtime", "drag a dot onto a lighthouse: one POST /api/shoeboxes/preview {do, box, file_id, why} and the sheet shows its line (vault untouched while it is open); append line → POST /api/shoeboxes/write with only the token; the note gains exactly that line under In the box; then GET /api/shoeboxes",
        { untouched_while_open: true, previews: 1, preview_keys: ["box", "do", "file_id", "why"], file: plan.id, from_writes: true, write_keys: ["token"], status: 200, lines_added: 1, section: "## In the box", same_as_shown: true, changed: ["Shoeboxes/<fixture box>/<fixture box>.md"], reload: true },
        { untouched_while_open: same(vault2, vault3), previews: ds.length, preview_keys: Object.keys(parseBody(ds[0] || {}) || {}).sort(), file: parseBody(ds[0] || {})?.file_id, from_writes: [...ds, dp].every((r) => r && stackIds(r)[1] === "js:writes"), write_keys: Object.keys(parseBody(dp || {}) || {}), status: dp?.status, lines_added: added.length,
          section, same_as_shown: added[0] === line, changed: treeDiff(vault3, vault4).map((k) => k.split(fixture).join("<fixture box>")), reload: D.some((r) => targetOf(r) === "api:GET /api/shoeboxes" && stackIds(r).includes("js:store")) });
    });

    // ---------------------------------------------------------- findings: writes on one input, the rules double GET, unseen lines
    await flowStep("findings", async () => {
      await b.key("Escape");
      const pickFam = (cond, skip = []) => store(`(() => {
        const skip = ${JSON.stringify(skip)};
        const ok = store.families.filter((F) => !skip.includes(F.id) && (${cond}));
        ok.sort((a, b) => a.n_files - b.n_files || a.id.localeCompare(b.id));
        return ok[0]?.id || null; })()`);
      const open = async (id) => {
        if (!id) throw new Error("no family fits the probe");
        await clickSel(`#p-rows .p-row[data-id="${id}"]`);
        await until(() => store(`store.ui.selected === ${JSON.stringify(id)} && !!document.querySelector("#family .p-title")`), 5000, 100, "panel");
        await b.idle({ quiet: 300, timeout: 15000, ignore: isMedia });
      };
      const acts = {}, saved = {};
      const write = async (key, want, act) => {
        const h = fileHash(DEC);
        acts[key] = await oneInput(`finding.${key}`, want, act);
        saved[key] = fileHash(DEC) !== h;
      };
      // the panel: S, ✓, ✗, then split off on another song
      seg("finding.select");
      const f1 = await pickFam("F.n_rungs >= 2 && F.rungs.some((r) => r.next_link && !r.next_link.verdict)");
      await open(f1);
      await write("star", "api:POST /api/star", () => b.key("s"));
      const link = "#family .p-ladder .p-link:not(.confirm):not(.reject):not(.none)";
      await write("confirm", "api:POST /api/decide", () => clickSel(`${link} [data-act="confirm"]`));
      await write("reject", "api:POST /api/decide", () => clickSel(`#family .p-ladder .p-link.confirm [data-act="reject"]`));
      seg("finding.select");
      const f2 = await pickFam("F.n_rungs >= 3", [f1]);
      await open(f2);
      await write("split", "api:POST /api/split", () => clickSel(`#family [data-act="split"]`));

      // the control: the same split by dragging a dot out of its cluster does ask first
      await b.key("Escape");
      await b.key("0");
      await sleep(800);
      const out = await ev(`(async () => {
        const m = await import('/map.js'), st = m.debug().stage;
        const ds = m.dots().map((d) => ({ ...d, ...m.where(d.id) })), lh = m.lighthouses();
        const n = {}; for (const d of ds) n[d.fam] = (n[d.fam] || 0) + 1;
        const d = ds.find((d) => d.kind === 'rung' && n[d.fam] >= 2 && d.x > st.x0 + 40 && d.x < st.x1 - 200 && d.y > st.y0 + 60 && d.y < st.y1 - 40 && ds.every((o) => o.id === d.id || Math.hypot(o.x - d.x, o.y - d.y) > 6));
        for (let y = st.y1 - 60; d && y > st.y0 + 60; y -= 20) for (let x = st.x0 + 40; x < st.x1 - 200; x += 20)
          if (ds.every((o) => Math.hypot(o.x - x, o.y - y) > 90) && lh.every((l) => Math.hypot(l.x - x, l.y - y) > 90)) return { x: d.x, y: d.y, tx: x, ty: y };
        return null; })()`);
      if (!out) throw new Error("nowhere to drag a version out to");
      await ev("void Object.assign(window.__feProbe, { inputs: 0, sheets: 0 })");
      seg("finding.drag-split");
      await b.drag(out.x, out.y, out.tx, out.ty);
      await sleep(600);
      const ctl = await ev(`({ sheets: window.__feProbe.sheets, on: document.querySelector('#m-confirm').classList.contains('on') })`);
      done("finding.drag-split");
      await clickSel("#m-cfCancel");
      await b.move(150, 60, {}, 1);

      // the queue: Y, N, R
      seg("finding.queue-open");
      await b.key("q");
      await until(() => ev(`!!document.querySelector('#tab-queue .q-it.cur [data-act="r"]:not([disabled])')`), 8000, 100, "a pair with a rule");
      await b.idle({ quiet: 400, timeout: 15000, ignore: isMedia });
      done("finding.queue-open");
      await write("queue-y", "api:POST /api/decide", () => b.key("y"));
      await write("queue-n", "api:POST /api/decide", () => b.key("n"));
      await write("queue-r", "api:POST /api/rules", () => b.key("r"));
      await b.key("q");
      await sleep(300);

      // the rules tab: add one (counting the GETs), then × on it
      await clickSel(`#tabs button[data-tab="rules"]`);
      await ev(`document.querySelector('#b-from').focus()`);
      await b.type("zzfeone");
      await ev(`document.querySelector('#b-to').focus()`);
      await b.type("zzfeother");
      seg("finding.rule-add");
      await b.key("Enter");
      await b.waitForRequest((r) => r.seg === "finding.rule-add" && targetOf(r) === "api:GET /api/rules", { timeout: 15000 });
      await b.idle({ quiet: 800, timeout: 15000, ignore: isMedia });
      done("finding.rule-add");
      const A = rec["finding.rule-add"], gets = A.filter((r) => targetOf(r) === "api:GET /api/rules");
      check("fe:finding.rule-add-double-get", "runtime", "recorded traffic of adding one title rule: one POST /api/rules, then GET /api/rules once from the families event (store.js on the stack) and once more from add() itself",
        { posts: 1, gets: 2, through_event: 1, direct: 1 },
        { posts: A.filter((r) => targetOf(r) === "api:POST /api/rules").length, gets: gets.length, through_event: gets.filter((r) => stackIds(r).includes("js:store")).length, direct: gets.filter((r) => !stackIds(r).includes("js:store")).length });
      measure("m:fe.finding.rule_add_gets", gets.length, "requests", "GET /api/rules after adding one rule");
      await write("rule-delete", "api:POST /api/rules/delete", () => clickSel("#b-rules button[data-del]"));
      await clickSel(`#tabs button[data-tab="families"]`);

      const one = (...writes) => ({ inputs: 1, sheets: 0, dialogs: 0, writes, ok: true });
      const want = { star: one("api:POST /api/star"), confirm: one("api:POST /api/decide"), reject: one("api:POST /api/decide"), split: one("api:POST /api/split"),
        "queue-y": one("api:POST /api/decide"), "queue-n": one("api:POST /api/decide"), "queue-r": one("api:POST /api/decide", "api:POST /api/rules"), "rule-delete": one("api:POST /api/rules/delete") };
      check("fe:finding.one-click-writes", "runtime", "each done once with a probe counting trusted inputs, sheets and browser dialogs: one click or key, the POST, nothing in between, and decisions.json changed. Control: dragging a version out of its cluster (the same split) opens a sheet and sends nothing until it is answered",
        { writes: want, saved: Object.fromEntries(Object.keys(want).map((k) => [k, true])), drag_split: { asks: true, writes: 0 } },
        { writes: acts, saved, drag_split: { asks: ctl.on && ctl.sheets > 0, writes: rec["finding.drag-split"].filter((r) => r.method !== "GET").length } });
      measure("m:fe.finding.one_click_writes", Object.values(acts).filter((a) => a.inputs === 1 && !a.sheets && !a.dialogs).length, "actions", "ways to write decisions.json with one click or key and no confirm, each tried in the run");

    });

    // ---------------------------------------------------------- guards: try to get an unseen or a second write out of the sheets
    await flowStep("guards", async () => {
      const g = await launch(sb.url, { width: 1600, height: 1000 });
      try {
        await until(() => g.eval("!!document.querySelector('#b-rules')").catch(() => 0), 15000, 100, "app booted");
        const V = join(sb.vault, "Shoeboxes"), boxes = () => readdirSync(V), fixture = boxes0[0].name, lidPath = join(V, fixture, `${fixture}.md`);
        const A = { sheet: "#p-adopt", field: "#p-adTitle", go: "#p-adGo", pre: "#p-adPreview", cancel: "#p-adCancel", note: "#p-adNote" };
        const M = { sheet: "#m-drop", field: "#m-dmWhy", go: "#m-dmOk", pre: "#m-dmLine", cancel: "#m-dmCancel", note: "#m-dmNote" };
        const q = (e) => g.eval(e), text = (x) => q(`document.querySelector('${x}').textContent`), off = (x) => q(`document.querySelector('${x}').disabled`);
        const shows = (x) => q(`!!document.querySelector('${x}.on')`), hidden = (x) => q(`document.querySelector('${x}').hidden`);
        const middle = (x) => q(`(() => { const r = document.querySelector('${x}').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
        const on = (S) => until(async () => !(await off(S.go)), 8000, 30, "write button on");
        const mouse = (type, r, n = 1) => g.send("Input.dispatchMouseEvent", { type, x: r.x, y: r.y, button: "left", buttons: type === "mousePressed" ? 1 : 0, clickCount: n });
        const enter = (autoRepeat) => g.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", windowsVirtualKeyCode: 13, autoRepeat });
        const enterUp = () => g.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
        const focus = (S) => q(`(() => { const i = document.querySelector('${S.field}'); i.focus({ preventScroll: true }); i.select(); })()`);
        const type = async (S, t) => { await focus(S); for (const c of t) await g.send("Input.insertText", { text: c }); };
        // the text on screen when a press begins, read before any handler of the page
        await q(`(() => { window.__at = ""; addEventListener("pointerdown", () => { window.__at = document.querySelector("${A.pre}")?.textContent || ""; }, true); })()`);
        let delay = () => 0, onWrite = null, asked = 0, sent = 0;
        await g.intercept("*/api/shoeboxes/*", async (r) => { if (r.url.endsWith("/preview")) await sleep(delay(asked++)); else { sent++; return onWrite?.(); } });
        const openAdopt = async () => {
          const id = await q(`(async () => { const { store } = await import('/store.js'); return store.families.filter((F) => F.n_rungs && !F.boxes?.length && !F.adopted && !F.n_stems && !(F.projects || []).length).sort((a, b) => a.n_files - b.n_files || a.id.localeCompare(b.id))[0].id; })()`);
          await q(`document.querySelector('#p-rows .p-row[data-id="${id}"]').click()`);
          await until(() => q(`!!document.querySelector('#family [data-act="adopt"]')`), 5000, 50, "Adopt");
          await q(`document.querySelector('#family [data-act="adopt"]').click()`);
        };
        const openDrop = () => q(`(async () => { const { store } = await import('/store.js'); (await import('/map.js')).confirmDrop(store.boxes.find((b) => b.name === ${JSON.stringify(fixture)}), store.files.find((f) => !f.boxes?.length && !f.is_stem)); })()`);
        const shut = async (S) => { if (await shows(S.sheet)) { const r = await middle(S.cancel); await g.click(r.x, r.y); } await g.move(150, 60, {}, 1); };

        // 1. press Write at every moment after a title edit, with quick and slow answers; then two edits whose answers cross
        const bad = [];
        let presses = 0, wrote = 0, n = 0;
        const attack = async (name, title, press) => {
          const before = boxes(), seen = await press(), made = boxes().filter((x) => !before.includes(x));
          if (made.length > 1) bad.push(`${name}: ${made.length} boxes`);
          for (const m of made) { wrote++; if (!m.endsWith(` ${title}`) || !seen.includes(m)) bad.push(`${name}: wrote lines that weren't on screen`); }
        };
        for (const slow of [0, 500]) for (const gap of [0, 60, 150, 205, 320]) {
          delay = () => 0;
          await openAdopt();
          await on(A);
          delay = () => slow;
          const go = await middle(A.go), title = `fe guard ${++n}`;
          await type(A, title);
          if (!(await off(A.go))) bad.push(`${slow}/${gap}: button on after an edit`);
          await sleep(gap);
          await attack(`${slow}/${gap}`, title, async () => { presses++; await g.click(go.x, go.y); const at = await q("window.__at"); await sleep(slow + 450); return at; });
          await shut(A);
        }
        for (const [first, second] of [[700, 20], [320, 300]]) {
          delay = () => 0;
          await openAdopt();
          await on(A);
          asked = 0;
          delay = (k) => (k ? second : first);
          const go = await middle(A.go), title = `fe guard ${++n}`;
          await type(A, `${title} old`);
          await sleep(260);
          await type(A, title);
          await attack(`crossing ${first}/${second}`, title, async () => {
            let at = "";   // what was on screen at the press that wrote, if one did
            for (let t = 0; t < 14 && (await shows(A.sheet)) && !(await hidden(A.go)); t++) { const s = sent; presses++; await g.click(go.x, go.y); if (sent > s) { at = await q("window.__at"); break; } }
            await sleep(700);
            return at;
          });
          await shut(A);
        }
        check("fe:guard.unseen", "runtime", "the adopt sheet on the sandbox's server, a title typed and Write to vault pressed after pauses of 0 to 320 ms with previews answered at once and 500 ms late, then pressed all the while two edits' answers arrive in either order: every box made has the last title, and was on screen when the press began; the button is off after every edit",
          { bad: [], some_written: true }, { bad, some_written: wrote > 0 });
        measure("m:fe.guard.presses", presses, "presses", "presses of Write to vault in the attack on the adopt sheet");

        // 2. one press, one write
        delay = () => 0;
        const counts = {}, linesNow = () => readFileSync(lidPath, "utf8").split("\n").length;
        const one = async (k, press) => { await openDrop(); await on(M); const s0 = sent, l0 = linesNow(); await press(); await sleep(350); counts[k] = { sent: sent - s0, lines: linesNow() - l0 }; await shut(M); };
        await one("double click", async () => { const r = await middle(M.go); for (const c of [1, 2]) { await mouse("mousePressed", r, c); await mouse("mouseReleased", r, c); await sleep(60); } });
        await one("Enter held", async () => { await focus(M); await enter(false); for (let i = 0; i < 10; i++) { await enter(true); await sleep(30); } await enterUp(); });
        await one("pressed before the lines, released after", async () => { const r = await middle(M.go); await type(M, "x"); await g.move(r.x, r.y, {}, 1); await mouse("mousePressed", r); await on(M); await sleep(60); await mouse("mouseReleased", r); });
        check("fe:guard.one-press", "runtime", "the drop sheet: a double click and a held Enter each send one write and add one line to the note; a press that began before the new lines were showing sends none",
          { "double click": { sent: 1, lines: 1 }, "Enter held": { sent: 1, lines: 1 }, "pressed before the lines, released after": { sent: 0, lines: 0 } }, counts);

        // 3. refused: a box of that name appears between the preview and the press, and the clicking goes on while the new lines come
        await openAdopt();
        await on(A);
        await type(A, "fe guard twin");
        await on(A);
        const name = (await text(A.pre)).match(/“(.+?)”/)[1], s3 = sent;
        mkdirSync(join(V, name));
        writeFileSync(join(V, name, `${name}.md`), "# fixture\n");
        for (let since = 0, t0 = Date.now(); Date.now() - t0 < 6000 && !(since && Date.now() - since > 300);) {   // until they have been up for 300 ms
          const r = await middle(A.go);   // the card grows with the sentence, so the button moves
          await mouse("mousePressed", r);
          await mouse("mouseReleased", r);
          await sleep(50);
          if (!since && (await text(A.pre)).includes(`${name} 2`)) since = Date.now();
        }
        const asks = { sent: sent - s3, made: boxes().includes(`${name} 2`), why: (await text(A.note)).length > 20, new_name_shown: (await text(A.pre)).includes(`${name} 2`) };
        if (!asks.made) {   // if it was made already, that's the failure to report
          await on(A);
          const r4 = await middle(A.go);
          await g.click(r4.x, r4.y);
          await sleep(700);
        }
        check("fe:guard.refused", "runtime", "a box of the same name appears after the preview, and Write is clicked over and over until the new lines have been up for 300 ms: one write is sent and refused, the sheet says why and shows the new lines, and only a press after that makes the box",
          { sent: 1, made: false, why: true, new_name_shown: true, then_made: true }, { ...asks, then_made: boxes().includes(`${name} 2`) });
        await shut(A);

        // 4. partway, and no answer: the page says what is known and can't write again
        writeFileSync(join(sb.work, "shoebox-fail"), "half");
        await openAdopt();
        await on(A);
        await type(A, "fe guard half");
        await on(A);
        const r5 = await middle(A.go);
        await g.click(r5.x, r5.y);
        await until(() => hidden(A.go), 8000, 50, "stopped partway");
        rmSync(join(sb.work, "shoebox-fail"));
        const [w, nw] = (await text(A.pre)).split("Not written:"), half = boxes().find((x) => x.endsWith("fe guard half"));
        const part = { box_there: !!half, says_box_written: !!half && w.includes(half), says_lines_not: /## Production/.test(nw || ""), lines_there: !!half && /file:\/\//.test(readFileSync(join(V, half, `${half}.md`), "utf8")) };
        await shut(A);
        onWrite = () => ({ fail: true });
        await openDrop();
        await on(M);
        await focus(M);
        await g.key("Enter");
        await sleep(300);
        onWrite = null;
        const s5 = sent;
        await type(M, "again");
        await sleep(400);
        await g.key("Enter");
        await sleep(200);
        check("fe:guard.outcome", "runtime", "the shoebox command made to fail halfway: the sheet lists the box as written and the lines as not, as the vault has them. A write whose answer never comes: the sheet says it isn't known, and typing and Enter send nothing more",
          { partway: { box_there: true, says_box_written: true, says_lines_not: true, lines_there: false }, no_answer: { says_unknown: true, sent_again: 0 } },
          { partway: part, no_answer: { says_unknown: /isn't known/.test(await text(M.note)), sent_again: sent - s5 } });
        await shut(M);
        for (const bx of boxes()) rec.private.add(bx.toLowerCase());
        check("fe:guard.console-clean", "runtime", "console errors in the guards' browser, leaving out the browser's own lines for the answers made to fail (409, 500, a broken connection)",
          [], g.errors.filter((e) => !/status of (409|500)|ERR_CONNECTION_RESET/.test(e)).map((e) => e.slice(0, 160)));
      } finally { others.push(...g.requests); await g.close(); }
    });

    // ---------------------------------------------------------- findings: the globals, in a browser of their own
    await flowStep("globals", async () => {
      const g = await launch("about:blank", { width: 1600, height: 1000 });
      try {
        await g.send("Network.setBlockedURLs", { urls: ["*/vendor/d3-*"] });
        await g.send("Page.navigate", { url: sb.url });
        await sleep(2500);
        const state = () => g.eval(`({ readout: document.querySelector('#readout')?.textContent || "", tab: [...document.querySelectorAll('#left .tab.on')].map((e) => e.id).join() })`);
        const off = await state(), offApi = g.requests.filter((r) => r.path.startsWith("/api/")).length, offErr = g.errors.some((e) => /ReferenceError: d3 is not defined/.test(e));
        await g.send("Network.setBlockedURLs", { urls: [] });
        g.clearRequests(); g.errors.length = 0;
        await g.send("Page.navigate", { url: sb.url });
        await until(async () => (await state()).readout, 15000, 100, "app booted with d3");
        check("fe:finding.d3-global", "runtime", "load the page in a separate browser with only the d3 script blocked, then again with it: map.js throws ReferenceError and nothing starts (no API call at all), then the same page starts (its expected errors are not counted in fe:runtime.console-clean)",
          { blocked: { reference_error: true, api_calls: 0, started: false }, with_d3: { started: true }, imported_by: [] },
          { blocked: { reference_error: offErr, api_calls: offApi, started: !!off.readout }, with_d3: { started: !!(await state()).readout }, imported_by: MODULES.filter((m) => /^import .*\bd3\b/m.test(SRC[m])) });
        // window.showTab: Q goes through it; without it Q does nothing, silently
        await until(async () => g.eval(`!!document.querySelector('#tab-queue .q-it')`), 15000, 100, "queue ready");
        await g.eval(`(() => { const f = window.showTab; window.__calls = 0; window.showTab = (n) => { window.__calls++; return f(n); }; })()`);
        await g.key("q");
        const on = await state(), calls = await g.eval("window.__calls");
        await g.key("q");
        g.errors.length = 0;
        await g.eval("void (window.showTab = undefined)");
        await g.key("q");
        await sleep(300);
        const gone = await state();
        check("fe:finding.showtab-global", "runtime", "in the same separate browser: Q (queue.js) switches tabs by calling window.showTab, which app.js sets; with that global removed, Q does nothing and reports nothing",
          { calls: 1, tab: "tab-queue", without: { tab: "tab-families", errors: 0 } }, { calls, tab: on.tab, without: { tab: gone.tab, errors: g.errors.length } });
      } finally { await g.close(); }
    });

    // ---------------------------------------------------------- 7. choose a folder: a first run on a sandbox with no data
    await flowStep("choose-folder", async () => {
      const fb = lastJson(await run("uv", ["run", "python", "tools/arch/sandbox.py", "up", "--fresh", ...(ARGS.work ? ["--work", `${ARGS.work}-fresh`] : [])], { timeout: 300000 }));
      SB.add(fb.work);
      let g = null, t2 = null;
      try {
        const audio = join(fb.audio, "three"), audio0 = hashTree(fb.audio), N = readdirSync(audio).length, SET = join(fb.data, "settings.json");
        const starts = () => count(readFileSync(join(fb.work, "server.log"), "utf8"), "Mnemosyne on http");
        const at = (sel, w = g) => w.eval(`(() => { const r = document.querySelector(${JSON.stringify(sel)})?.getBoundingClientRect(); return r && r.width ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null; })()`);
        const press = async (sel, w = g) => { const r = await until(() => at(sel, w), 8000, 100, sel); await w.click(r.x, r.y); };
        const hud = (w = g) => w.eval(`document.querySelector('#l-hud')?.innerText || ""`).catch(() => "");
        const inUse = (name, w = g) => until(async () => (await w.eval(`!!document.querySelector('#b-rules') && !document.querySelector('.l-job') && document.querySelector('#l-folder')?.title`).catch(() => "")) === join(fb.audio, name), 120000, 150, `${name} in use`);
        const openPath = async (name) => {   // the dialog: paste a path, Enter checks, Enter starts
          await press("#l-folder");
          await until(() => at("#l-path"), 5000, 100, "dialog");
          await g.type(join(fb.audio, name));
          await g.key("Enter");
          await until(() => at("#l-start"), 10000, 100, "folder checked");
          await g.key("Enter");
        };
        g = await launch(fb.url, { width: 1600, height: 1000, mark: "folder.first" });
        await until(() => at("#l-path"), 10000, 100, "first-run screen");
        await g.key("Escape");
        await g.idle({ quiet: 500 });
        const first = await g.eval(`({ asks: document.querySelector('#l-library').classList.contains('l-first') && document.querySelector('#l-library').classList.contains('on'), behind: [...document.body.children].filter((e) => !e.inert).map((e) => e.id).sort() })`);
        rec["folder.first"] = g.segment("folder.first");
        check("fe:flow.choose-folder.first-run", "runtime", "open the page on a server with no data and press Esc: the first-run screen is still there, everything else is inert, nothing was written and nothing failed",
          { asks: true, behind: ["l-library", "toast"], all_200: true, writes: 0, errors: [] },
          { ...first, all_200: rec["folder.first"].every((r) => r.status === 200), writes: rec["folder.first"].filter((r) => r.method !== "GET").length, errors: g.errors });
        writeFileSync(join(fb.work, "choose.txt"), audio + "\n");
        g.mark("folder.choose");
        await press("#l-pick");
        await until(() => at("#l-start"), 10000, 100, "folder picked and checked");
        const found = await g.eval(`document.querySelector('.l-found').textContent`);
        rec["folder.choose"] = g.segment("folder.choose");
        const C = rec["folder.choose"];
        check("fe:flow.choose-folder.check", "runtime", "Choose folder… (the sandbox answers for the folder window): POST library/choose, then POST library/check with the folder it gave, both from library.js; the page says how many audio files there are and asks to start",
          { posts: ["api:POST /api/library/choose", "api:POST /api/library/check"], from: ["js:library"], folder: true, says: `${N} audio files` },
          { posts: C.map(targetOf), from: sorted(C.map((r) => stackIds(r)[1])), folder: parseBody(C[1])?.folder === audio, says: found.match(/\d+ audio files?/)?.[0] });
        const starts0 = starts(), labels = new Set(), t0 = Date.now();
        g.mark("folder.open");
        await g.key("Enter");
        const look = setInterval(() => g.eval(`document.querySelector('.l-step')?.textContent || ""`).then((x) => x && labels.add(x), () => {}), 200);
        try { await inUse("three"); } finally { clearInterval(look); }
        const took = Date.now() - t0;
        await g.idle({ quiet: 600 });
        const O = g.segment("folder.open"), cut = O.findIndex((r) => r.type === "Document");
        rec["folder.open"] = O.slice(0, cut);
        rec["folder.reload"] = O.slice(cut);
        const opened = rec["folder.open"], polls = opened.filter((r) => targetOf(r) === "api:GET /api/library"), gaps = polls.slice(1).map((r, i) => r.t - polls[i].t);
        check("fe:flow.choose-folder.open", "runtime", "Start: one POST library/open (202) from library.js, then GET library from library.js about once a second and nothing else, with the step named on screen",
          { open: 1, status: 202, others: [], from: ["js:library"], polled: true, spaced: true, named: true },
          { open: opened.filter((r) => targetOf(r) === "api:POST /api/library/open").length, status: opened[0]?.status, others: sorted(opened.slice(1).map(targetOf).filter((x) => x !== "api:GET /api/library")),
            from: sorted(opened.map((r) => stackIds(r)[1])), polled: polls.length >= 2, spaced: gaps.every((x) => x >= POLL_MS * 0.9), named: labels.size >= 2 });
        const set = readJson(SET), dots = await g.eval(`(async () => (await import('/map.js')).dots().length)()`);
        check("fe:flow.choose-folder.in-use", "runtime", "then settings.json names the folder as the one in use, the server has started once more (its log) under the same process id, and the chosen folder is byte-identical",
          { current: "three", starts: 1, same_pid: true, audio_changed: [] },
          { current: relative(fb.audio, set?.libraries?.[set.current]?.folder || "/"), starts: starts() - starts0, same_pid: (() => { try { process.kill(fb.pid, 0); return true; } catch { return false; } })(), audio_changed: treeDiff(audio0, hashTree(fb.audio)) });
        check("fe:flow.choose-folder.reload", "runtime", "the page loads itself again (GET / first) and draws the new folder's map",
          { first: "web:index.html", dots: N, dialog: false }, { first: targetOf(rec["folder.reload"][0]), dots, dialog: await g.eval(`document.querySelector('#l-library').classList.contains('on')`) });
        measure("m:fe.library.files", N, "files", "audio files in the folder chosen in the run (synthetic)");
        measure("m:fe.library.open_status", opened[0]?.status, "HTTP status", "POST /api/library/open");
        measure("m:fe.library.polls", polls.length, "requests", "GET /api/library between Start and the reload");
        measure("m:fe.library.open_s", Math.round(took / 100) / 10, "s", "Start pressed → the new folder's map is on screen, for the folder chosen in the run");

        // cancel: the folder in use stays
        const set0 = readJson(SET);
        g.mark("folder.cancel");
        await openPath("five");
        await press(".l-cancel");
        await until(async () => /Stopped reading/.test(await hud()), 20000, 100, "cancelled");
        check("fe:library.cancel", "runtime", "start another folder and press Cancel: POST library/cancel from library.js; settings.json still names the first folder as the one in use, with its entry unchanged, and so does the page",
          { from: ["js:library"], same_current: true, in_use: "three" },
          { from: sorted(g.segment("folder.cancel").filter((r) => targetOf(r) === "api:POST /api/library/cancel").map((r) => stackIds(r)[1])), same_current: ((s) => s.current === set0.current && same(s.libraries[s.current], set0.libraries[set0.current]))(readJson(SET)), in_use: relative(fb.audio, await g.eval(`document.querySelector('#l-folder').title`)) });
        await press("#l-dismiss");

        // a page left open on the old folder can't save into the new one
        t2 = await launch(fb.url, { width: 1600, height: 1000, mark: "folder.tab" });
        await inUse("three", t2);
        await openPath("two");
        await inUse("two");
        const s = readJson(SET), dir = join(fb.data, s.libraries[s.current].dir), h0 = hashTree(dir);
        await t2.eval(`(async () => { (await import('/islands.js')).addIsland('fe stale', ['0000000000']); })()`);
        const put = await t2.waitForRequest((r) => targetOf(r) === "api:PUT /api/state", { timeout: 8000 });
        await inUse("two", t2);
        check("fe:library.other-tab", "runtime", "switch folders in one tab, then make an island in a tab still showing the old folder: its PUT /api/state is refused (409), no file of the new folder's data changes, and the old tab reloads itself onto the folder in use",
          { status: 409, changed: [] }, { status: put.status, changed: treeDiff(h0, hashTree(dir)).filter((k) => /\.json$/.test(k)) });

        // the folder goes away
        renameSync(join(fb.audio, "two"), join(fb.audio, "two-away"));
        await g.reload();
        await inUse("two");
        await g.idle({ quiet: 400 });
        g.mark("folder.missing");
        const errs = g.errors.length;
        const dot = await until(() => g.eval(`(async () => { const m = await import('/map.js'), d = m.dots()[0], w = m.where(d.id); return w.x > 0 && { x: w.x, y: w.y, n: m.dots().length }; })()`), 5000, 50, "a dot on the map");
        await g.click(dot.x, dot.y);
        await sleep(500);
        const said = await g.eval(`document.querySelector('#toast').textContent`), line = await hud();
        renameSync(join(fb.audio, "two-away"), join(fb.audio, "two"));
        await press("#l-retry");
        await until(async () => !/isn't connected/.test(await hud()), 5000, 100, "folder back");
        check("fe:library.missing", "runtime", "rename the chosen folder away and load the page: the map is there, the hud and a click on a dot both say it isn't connected, no audio is requested, no console error; put it back and Try again clears it",
          { dots: true, hud: true, click: true, audio_requests: 0, errors: 0 },
          { dots: dot.n > 0, hud: /isn't connected/.test(line), click: /isn't connected/.test(said), audio_requests: g.segment("folder.missing").filter(isMedia).length, errors: g.errors.length - errs });
        check("fe:library.console-clean", "runtime", "console errors in the first-run browser over all of this; a poll refused while the server restarts is the browser's own log line and is allowed",
          [], g.errors.filter((e) => !/ERR_CONNECTION_REFUSED|ERR_EMPTY_RESPONSE|ERR_CONNECTION_RESET/.test(e) || !e.includes("/api/library")));
      } finally {
        for (const w of [g, t2]) if (w) { others.push(...w.requests); await w.close(); }
        const d = lastJson(await run("uv", ["run", "python", "tools/arch/sandbox.py", "down", "--work", fb.work], { timeout: 300000 }));
        SB.delete(fb.work);
        check("fe:library.sandbox-down", "runtime", "down for the first-run sandbox: the T7 unchanged, no process left", { t7_unchanged: true, orphans: [] }, { t7_unchanged: d.t7_unchanged, orphans: d.orphans });
      }
    });

    // ---------------------------------------------------------- whole run
    for (const k of Object.keys(rec)) if (rec[k] === null) done(k);
    const all = [...b.requests, ...others];   // everything the page asked for, also between segments and in the first-run browsers
    check("fe:runtime.console-clean", "runtime", "console errors and uncaught exceptions in the page during every flow (cdp b.errors)",
      {}, Object.fromEntries(Object.entries(errorsAt).filter(([, e]) => e.length).map(([k, e]) => [k, e.length])));
    measure("m:fe.console_errors", b.errors.length, "errors", "console errors + exceptions over the whole run");
    check("fe:runtime.explained", "runtime", "every request the page made in the whole run (flows, finding probes and in between) maps to a model node and is explained by an edge (index.html, an import, or an http edge from a module on its initiator stack / with an <audio> element)",
      [], sorted(all.map(explained).filter(Boolean)));
    const unused = DEFINED_UNUSED.map((d) => d.api);
    check("fe:finding.endpoints-unused", "runtime", "endpoints lib.js has a helper for but no module calls (static), looked for in every request recorded in this run (all flows and probes): none was requested",
      { static: ["api:GET /api/files/<id>", "api:GET /api/vault-file", "api:POST /api/open-als/<id>"], requested: [] },
      { static: sorted(unused), requested: sorted(all.map(targetOf).filter((t) => unused.includes(t))) });
    for (const f of model.flows) {
      const { problems, extra } = matchSteps(f, rec);
      check(`fe:${f.id.replace(/^flow:/, "flow.")}.sequence`, "runtime", `the ${f.id} steps' requests vs the recorded segments: each step's requests seen from its module, in the drawn order, and nothing recorded that no step explains`,
        { problems: [], unexplained: [] }, { problems, unexplained: extra });
    }
    measure("m:fe.requests", all.length, "requests", "every request the page made over the whole run (flows and finding probes)");
    rec.errors = b.errors;
  } catch (e) {
    check("fe:runtime.completed", "runtime", "bring up the sandbox and drive every flow", "completed", String(e.stack || e).slice(0, 600));
  } finally {
    if (b) await b.close();
    if (sb) {
      try {
        const out = await run("uv", ["run", "python", "tools/arch/sandbox.py", "down", "--work", sb.work, ...(ARGS.keep ? ["--keep"] : [])], { timeout: 300000 });
        const d = lastJson(out);
        SB.delete(sb.work);
        check("fe:sandbox.t7-unchanged", "runtime", "tools/arch/sandbox.py down: every file under /Volumes/T7/01_bounced_audio has the same size and mtime as before the run",
          { t7_unchanged: true, changed: [] }, { t7_unchanged: d.t7_unchanged, changed: d.changed });
        check("fe:sandbox.down", "runtime", "sandbox down stopped the server and the CLAP helper (no orphans) and removed its folder unless --keep",
          { orphans: [], removed: !ARGS.keep }, { orphans: d.orphans, removed: !!d.removed });
        measure("m:fe.t7.files_checked", d.files_checked, "files", "files compared by sandbox down");
      } catch (e) {
        check("fe:sandbox.t7-unchanged", "runtime", "tools/arch/sandbox.py down", "ran", String(e.message).slice(0, 400));
      }
    }
  }
  return rec;
}

// ================================================================= main
// if the run is killed or hangs, still stop the sandbox (and so prove nothing is left running)
const SB = new Set();   // work folders of the sandboxes that are up
function emergencyDown(code, why) {
  console.error(`${why}: bringing the sandbox down`);
  for (const work of SB) {
    try { execFileSync("uv", ["run", "python", "tools/arch/sandbox.py", "down", "--work", work], { cwd: ROOT, timeout: 120000, stdio: "inherit" }); }
    catch (e) { console.error("sandbox down failed:", e.message); }
  }
  process.exit(code);
}
process.on("SIGINT", () => emergencyDown(130, "interrupted"));
process.on("SIGTERM", () => emergencyDown(143, "terminated"));
const rec = {};
staticChecks();
const watchdog = setTimeout(() => emergencyDown(2, "watchdog: 20 minutes"), 20 * 60 * 1000);
if (!ARGS.staticOnly) await runtime(rec);
else check("fe:runtime.completed", "runtime", "runtime checks", "run", "skipped (--static)");
clearTimeout(watchdog);

// every check the model names is one this run produced, or a backend check (be:*) in the latest backend results
const named = sorted([...model.nodes, ...model.edges, ...FINDINGS, ...(model.omitted || []), ...model.flows.flatMap((f) => [f, ...f.steps])].flatMap((x) => x.checks || []));
const beFile = resolve(ROOT, "docs/architecture/results/backend.json");
const beChecks = existsSync(beFile) ? JSON.parse(readFileSync(beFile, "utf8")).checks : [];
const known = [...checks, ...beChecks];
check("fe:model.checks-known", "static", "every check id named in frontend.json is one this verifier produced, or a be: check in results/backend.json (and it passed)",
  { unknown: [], failing: [] }, { unknown: named.filter((c) => !known.some((k) => k.id === c)), failing: named.filter((c) => known.some((k) => k.id === c && !k.ok)) });
const needsCheck = [...model.nodes.filter((n) => !["group", "note"].includes(n.kind)), ...model.edges, ...FINDINGS, ...model.flows.flatMap((f) => f.steps)].filter((x) => !(x.checks || []).length);
check("fe:model.every-claim-checked", "static", "every node (groups and notes aside), edge, finding and flow step lists at least one check", [], needsCheck.map((x) => x.id || `${x.from}->${x.to}`));
// the digit rule as tools/arch/build.py applies it: after the {m:…} placeholders are taken out, a token (letters,
// digits, _ . / - < >) with a digit and no letter is a typed number; one with a digit and a letter must occur as a
// whole token in the element's own evidence (anchors, files) or a placeholder id; number words are typed numbers too
const NUMBER_WORDS = /\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?)\b/gi;
function digitProblems(text, evidence) {
  if (!text) return [];
  const phs = [...text.matchAll(/\{m:([^{}|\s]+)(?:\|[^{}]*)?\}/g)].map((m) => m[1]);
  const sources = [...evidence.map((e) => e.anchor), ...evidence.map((e) => e.file), ...phs];
  const stripped = text.replace(/\{m:([^{}|\s]+)(?:\|[^{}]*)?\}/g, " ");
  const out = [];
  for (let tok of stripped.match(/[\w./<>\-]+/g) || []) {
    tok = tok.replace(/^[.\-/]+|[.\-/]+$/g, "");
    if (!/\d/.test(tok)) continue;
    if (!/[A-Za-z]/.test(tok)) out.push(`typed number ${tok}`);
    else if (!sources.some((src) => new RegExp(`(?<![0-9A-Za-z])${tok.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![0-9A-Za-z])`).test(src))) out.push(`${tok} not in its evidence`);
  }
  for (const w of stripped.match(NUMBER_WORDS) || []) out.push(`number word ${w}`);
  return out;
}
const textEls = [
  ...[...model.nodes, ...model.edges, ...FINDINGS].flatMap((x) => [["label", x.label], ["detail", x.detail]].map(([k, t]) => [x.id, k, t, x.evidence || []])),
  ...model.flows.flatMap((f) => { const all = f.steps.flatMap((s) => s.evidence || []);
    return [[f.id, "title", f.title, all], [f.id, "trigger", f.trigger, all], ...f.steps.map((s, i) => [`${f.id}#${i + 1}`, "label", s.label, s.evidence || []])]; }),
  ...(model.omitted || []).map((o) => [o.what, "reason", o.reason, []]),
];
const placeholders = sorted(textEls.flatMap(([, , t]) => [...String(t || "").matchAll(/\{(m:[\w.]+)\}/g)].map((m) => m[1])));
check("fe:model.no-typed-numbers", "static", "the digit rule of tools/arch/build.py on every label, detail, title, trigger and reason; every placeholder is a measurement this run made",
  { typed: [], unknown: [] }, { typed: textEls.flatMap(([id, k, t, ev]) => digitProblems(t, ev).map((p) => `${id} ${k}: ${p}`)), unknown: placeholders.filter((p) => !measurements[p]) });

// what validate.py writes itself doesn't make the checked code "uncommitted"
const GENERATED = [":!docs/architecture/results", ":!docs/architecture/mnemosyne.drawio", ":!docs/architecture/VALIDATION.md"];
const commit = git(["rev-parse", "--short", "HEAD"]), dirty = !!git(["status", "--porcelain", "--", ".", ...GENERATED]);
measure("m:fe.run_s", Math.round((Date.now() - T_START) / 100) / 10, "s", "wall time of this verifier run");
const trafficOut = Object.fromEntries(Object.entries(rec).filter(([, v]) => Array.isArray(v) && v.length && v[0]?.url).map(([k, v]) => [k, v.map(redact)]));
const result = { owner: "frontend", tool: "tools/arch/verify_frontend.mjs", commit, dirty, ran_at: localIso(),
  checks, measurements, _traffic: trafficOut };

// privacy: no title, file name, folder or project name from the sandbox in what we write (or in the model)
let text = JSON.stringify(result) + readFileSync(MODEL, "utf8");
const leaks = [...(rec.private || [])].filter((p) => new RegExp(`(^|[^a-z0-9])${p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}([^a-z0-9]|$)`).test(text.toLowerCase()));
if (leaks.length && argv.includes("--debug-privacy")) console.error("privacy leaks:", leaks);
check("fe:privacy.output", "runtime", "the results and the model contain none of the sandbox's song titles, file names, folders, project names or box names (word match, ≥ 5 characters)",
  { leaks: 0, scanned: true }, { leaks: leaks.length, scanned: (rec.private?.size || 0) > 0 });
measure("m:fe.privacy.strings", rec.private?.size || 0, "strings", "private strings the output was scanned for");
result.checks = checks;
mkdirSync(dirname(OUT), { recursive: true });
writeFileSync(OUT, JSON.stringify(result, null, 1) + "\n");
const failed = checks.filter((c) => !c.ok);
console.log(`${checks.length - failed.length}/${checks.length} checks passed, ${Object.keys(measurements).length} measurements, ${(model.findings || []).length} findings → ${relative(ROOT, OUT)} (${measurements["m:fe.run_s"].value} s)`);
for (const c of failed) console.log(`  FAIL ${c.id}`);
process.exit(failed.length ? 1 : 0);
