// The audio folder: the first-run screen, the dialog that chooses or changes the folder, its line in the hud, and
// the progress of reading a new one (requirement 28). The page polls GET /api/library while a folder is being read
// and reloads once it's the one in use, so nothing from the old folder stays in memory.
import { api } from "./lib.js";
import { store, esc, toast, folderMissing } from "./store.js";

const $ = (s, el = document) => el.querySelector(s);
const ACTIVE = ["running", "restarting"];
const active = () => ACTIVE.includes(store.library?.job?.state);
const firstRun = () => !!store.library && !store.library.folder;
const audioFiles = (n) => `${Number(n || 0).toLocaleString()} audio file${n === 1 ? "" : "s"}`;
const plain = (e) => e.plain || "Couldn't reach the app's server. Is it still running?";

let box = null;              // the dialog, #l-library
let view = "choose";         // what it shows: "choose" | "found" | "busy" | "locked"
let found = null;            // the last folder that passed the check: {folder, name, files, known, current}
let typed = "", refused = "", said = "";   // the path box, the refusal under it, a quiet line above it
let picking = 0;             // the Mac's folder window is open: which request opened it
let opener = null;           // what had the focus before the dialog opened
let turn = 0;                // a newer check or a closed dialog makes an older answer stale

// ---------- the dialog ----------
const isOpen = () => !!box?.classList.contains("on");

function open() {
  if (!store.library) return;
  if (!isOpen()) opener = document.activeElement;
  view = active() ? "busy" : store.library.locked ? "locked" : "choose";
  refused = said = typed = "";
  found = null;
  show();
}

function show() {
  box.classList.toggle("l-first", firstRun());
  box.classList.add("on");
  for (const el of document.body.children) if (el !== box && el.id !== "toast") el.inert = true;
  render();
}

function close() {
  if (!isOpen() || firstRun()) return;
  turn++;
  if (picking) { picking = 0; api.post("library/cancel", {}).catch(() => {}); }   // closes the folder window too
  box.classList.remove("on");
  for (const el of document.body.children) el.inert = false;
  if (opener?.isConnected) opener.focus(); else $("#l-folder")?.focus();
}

const HEAD = `<div class="l-name">MNEMOSYNE</div>
  <p class="l-what">See your recordings as a map of how they sound, with every version of a song side by side. Hover to
    hear, click to play.</p>`;

function render() {
  const lib = store.library, first = firstRun();
  const title = view === "found" ? (found.current ? "This folder is already in use" : "Ready to start")
    : view === "busy" ? `Reading “${lib.job.name}”` : view === "locked" ? "Your audio folder" : first ? "Where is your audio?" : "Choose your audio folder";
  const body = { choose: chooseHtml, found: foundHtml, busy: busyHtml, locked: lockedHtml }[view]();
  $(".card", box).innerHTML = `${first ? HEAD : ""}<h2 id="l-title">${esc(title)}</h2>${body}`;
  if (view === "busy") paintJob();
  // focus: the go-ahead once there is something to start, else the path box, else the first button
  const at = view === "found" ? "#l-start" : view === "choose" ? "#l-path" : "#l-close";
  const el = $(at, box) || $("button", box);
  el?.focus({ preventScroll: true });
  el?.select?.();   // what's in the path box is replaced by the next paste, not added to
}

function chooseHtml() {
  const lib = store.library, others = (lib.libraries || []).filter((x) => !x.current);
  const now = lib.folder ? `<p class="l-now">In use: <b>${esc(lib.name)}</b> <span class="dim">${esc(lib.folder)}</span></p>${(lib.notes || []).map((n) => `<p class="hint">${esc(n)}</p>`).join("")}` : "";
  const button = lib.can_choose ? `<div class="row"><button id="l-pick" class="on">Choose folder…</button>
      <span class="hint" role="status">${picking ? "The folder window is open. If you can't see it, press the button again." : ""}</span></div>` : "";
  const before = others.length ? `<div class="lbl" id="l-beforeLbl">used before</div><ul class="l-before" aria-labelledby="l-beforeLbl">${others.map((x) =>
    `<li><button data-folder="${esc(x.folder)}" title="${esc(x.folder)}"><b>${esc(x.name)}</b>
      <span class="mono dim">${x.exists ? audioFiles(x.files) : "not connected"}</span><span class="l-dir dim">${esc(x.folder)}</span></button></li>`).join("")}</ul>` : "";
  return `${said ? `<p class="l-said" role="status">${esc(said)}</p>` : ""}${now}${button}
    <form id="l-form" autocomplete="off">
      <label for="l-path">${lib.can_choose ? "Or paste the path of a folder" : "Paste the path of a folder"}</label>
      <div class="l-line"><input id="l-path" value="${esc(typed)}" placeholder="~/Music/Bounces" spellcheck="false" autocapitalize="off"
        aria-describedby="l-err"${refused ? ` aria-invalid="true"` : ""}><button type="submit" id="l-check">Check</button></div>
      <p id="l-err" role="alert">${esc(refused)}</p>
    </form>${before}
    <p class="hint">Your files are only read. Nothing in the folder is changed, moved or added.</p>
    ${firstRun() ? "" : `<div class="btns"><button id="l-close">Close</button></div>`}`;
}

function foundHtml() {
  const f = found;
  const text = f.current ? `“${esc(f.name)}” has ${audioFiles(f.files)}. Look again for new ones?`
    : `Found <b>${audioFiles(f.files)}</b> in “${esc(f.name)}”.`;
  const more = f.current ? "" : f.known ? "You've used this folder before, so its songs, decisions, islands and searches come back with it."
    : `Each one is listened to once, which can take a while for a big folder. You can cancel at any time${firstRun() ? "" : ", and the folder in use stays in use until this one is ready"}.`;
  return `<p class="l-found">${text}</p><p class="dim l-dir">${esc(f.folder)}</p>${more ? `<p class="hint">${more}</p>` : ""}
    <p id="l-err" role="alert">${esc(refused)}</p>
    <div class="btns"><button id="l-back">Back</button><button id="l-start" class="on">${f.current ? "Look for new files" : "Start"}</button></div>`;
}

const busyHtml = () => `<div class="l-job"></div>${firstRun() ? "" : `<p class="hint">You can choose another folder when it's done, or cancel it.</p>
  <div class="btns"><button id="l-close">Close</button></div>`}`;

const lockedHtml = () => `<p class="l-now">In use: <b>${esc(store.library.name)}</b> <span class="dim">${esc(store.library.folder)}</span></p>
  <p>This folder was set when the app was started, so it can't be changed here. To choose a folder in the app, start it
    without <span class="mono">BOUNCE_AUDIO_ROOT</span>.</p><div class="btns"><button id="l-close" class="on">Close</button></div>`;

// ---------- choosing ----------
function refuse(text) { refused = text; view = "choose"; render(); }

async function check(folder, go = false) {
  typed = folder;
  said = "";
  if (!folder.trim()) return refuse("Paste the path of a folder first.");
  const me = ++turn;
  $("#l-err", box).textContent = "";
  for (const b of box.querySelectorAll("button")) b.disabled = true;
  let r;
  try { r = await api.post("library/check", { folder }); } catch (e) { r = { ok: false, error: plain(e) }; }
  if (me !== turn) return;
  if (!r.ok) return refuse(r.error);
  found = r;
  refused = "";
  if (go) return start();
  view = "found";
  render();
}

async function pick() {
  const me = picking = Date.now();
  refused = "";
  render();
  let r;
  try { r = await api.post("library/choose", {}); } catch (e) { r = { error: plain(e) }; }
  if (me !== picking) return;   // pressed again (the server closed this window and opened a new one), or the dialog was closed
  picking = 0;
  if (view !== "choose") return;
  if (r.folder) return check(r.folder);
  if (r.error) return refuse(r.error);
  render();
}

async function start() {
  const me = ++turn;
  picking = 0;
  for (const b of box.querySelectorAll("button")) b.disabled = true;
  let r;
  try { r = await api.post("library/open", { folder: found.folder }); } catch (e) {
    if (me === turn) refuse(plain(e));
    return;
  }
  store.library.job = r.job;
  if (firstRun()) { view = "busy"; render(); } else close();
  watch();
}

// ---------- reading a folder: poll, show, reload ----------
const OPENED = "folder-opened";   // survives the reload, so the page can say how it went
let target = null, pollT = null, downSince = 0, stopping = false;

function watch() {
  target = store.library.job.folder;
  stopping = false;
  downSince = 0;
  paint();
  again();
}
// the server restarts in place at the end: give it a moment before asking again
const again = () => { clearTimeout(pollT); pollT = setTimeout(poll, store.library.job?.state === "restarting" ? 2000 : 1000); };

async function poll() {
  let lib = null;
  try { lib = await api.get("library"); } catch { /* the server is restarting */ }
  if (!lib) { downSince ||= Date.now(); paint(); return again(); }
  downSince = 0;
  if (!lib.job && lib.folder === target) { sessionStorage.setItem(OPENED, "1"); return location.reload(); }
  store.library = lib;
  if (active()) { paint(); return again(); }
  const job = lib.job;
  target = null;
  if (job?.state === "failed") return ended(`Couldn't finish reading “${job.name}”. ${job.error || ""}`.trim());
  ended(job?.state === "cancelled" ? `Stopped reading “${job.name}”. Choose it again to carry on from there.`
    : "The app restarted before it had finished reading the folder. Choose it again to carry on.");
}

// it stopped without becoming the folder in use: say so where the progress was
let after = "";
function ended(text) {
  if (firstRun() || (isOpen() && view === "busy")) { view = "choose"; said = text; paint(); render(); return; }
  after = text;
  paint();
}

async function cancel() {
  stopping = true;
  paint();
  try { await api.post("library/cancel", {}); } catch (e) { stopping = false; toast(plain(e), true); paint(); }
}

const LABELS = { "finding files": "Finding the audio files", listening: "Listening to each file", "matching audio": "Matching files that share audio",
  "placing by sound": "Placing them by how they sound" };

// the progress block: built once, then only its words change, so Cancel keeps the focus
function paintJob() {
  for (const el of document.querySelectorAll(".l-job")) {
    const job = active() ? store.library.job : null;
    if (!job) { el.innerHTML = ""; continue; }
    if (!el.firstChild) el.innerHTML = `<div class="l-step" role="status"></div><div class="l-bar" role="progressbar" aria-label="progress of this step"><i></i></div>
      <div class="row"><span class="l-count mono dim"></span><button class="l-cancel">Cancel</button></div>`;
    const set = (s, text) => { const n = $(s, el); if (n.textContent !== text) n.textContent = text; };
    const known = job.total > 0 && job.done != null, pct = known ? Math.min(100, Math.round((100 * job.done) / job.total)) : 0;
    const gone = downSince && Date.now() - downSince > 12000;
    set(".l-step", gone ? "Can't reach the app's server. If it was stopped, start it again: this page carries on by itself."
      : job.state === "restarting" || downSince ? "Almost done: opening the folder" : stopping ? "Stopping" : LABELS[job.label] || job.label || "Starting");
    set(".l-count", job.state === "restarting" || downSince ? "" : `step ${job.step} of ${job.steps}${known ? ` · ${job.done.toLocaleString()} of ${job.total.toLocaleString()}` : ""}`);
    const bar = $(".l-bar", el);
    bar.hidden = !known || !!downSince || job.state === "restarting";
    bar.firstChild.style.width = `${pct}%`;
    for (const [k, v] of [["min", 0], ["max", job.total], ["now", job.done]]) known ? bar.setAttribute(`aria-value${k}`, v) : bar.removeAttribute(`aria-value${k}`);
    $(".l-cancel", el).disabled = stopping || !!downSince || job.state === "restarting";
  }
}

// ---------- the hud ----------
const missingText = () => `“${store.library.name}” isn't connected, so playing is off.`;

function paint() {
  const lib = store.library, el = $("#l-hud");
  if (!lib?.folder) { el.innerHTML = ""; return paintJob(); }
  const gone = folderMissing(), busy = active(), key = [lib.folder, gone, busy && lib.job.name, after].join("\n");
  if (el.dataset.key !== key) {
    el.dataset.key = key;
    el.innerHTML = `<button id="l-folder" aria-haspopup="dialog" aria-label="Audio folder: ${esc(lib.name)}. Change it" title="${esc(lib.folder)}"><span class="dim">folder</span> ${esc(lib.name)}</button>` +
      (gone ? `<div class="l-gone" role="status"><span>${esc(missingText())} The map, songs and search still work.</span> <button id="l-retry">Try again</button></div>` : "") +
      (busy ? `<div class="l-reading">Reading “${esc(lib.job.name)}”</div><div class="l-job"></div>` : "") +
      (after ? `<div class="l-gone" role="status"><span>${esc(after)}</span> <button id="l-dismiss">OK</button></div>` : "");
  }
  paintJob();
}

// ask the server again whether the folder is there. A different folder in use means another tab switched: start over.
export async function recheck() {
  let lib;
  try { lib = await api.get("library"); } catch { return false; }
  if (store.library?.folder && lib.folder !== store.library.folder) { location.reload(); return false; }
  store.library = lib;
  paint();
  return folderMissing();
}

// for the player: true, with the reason said, when nothing can play because the folder isn't there
export function cantPlay() {
  if (!folderMissing()) return false;
  toast(missingText(), true);
  return true;
}

// ---------- events ----------
function onClick(e) {
  const b = e.target.closest("button");
  if (e.target === box) return close();
  if (!b || b.disabled) return;
  if (b.id === "l-folder") open();
  else if (b.id === "l-close") close();
  else if (b.id === "l-pick") pick();
  else if (b.id === "l-back") { view = "choose"; refused = ""; turn++; render(); }
  else if (b.id === "l-start") start();
  else if (b.id === "l-dismiss") {
    after = "";
    paint();
    $("#l-folder").focus();
    api.post("library/cancel", {}).catch(() => {});   // nothing is running: the server forgets the job too
  }
  else if (b.id === "l-retry") recheck().then((gone) => toast(gone ? "Still not connected" : "The folder is back. Playing is on.", gone));
  else if (b.classList.contains("l-cancel")) cancel();
  else if (b.dataset.folder) check(b.dataset.folder, true);
}

// while the dialog is open its keys stay in it: Esc goes back or closes, and no other module hears anything
function onKey(e) {
  if (!isOpen()) return;
  e.stopImmediatePropagation();
  if (e.key === "Escape") {
    e.preventDefault();
    if (view === "found") { view = "choose"; refused = ""; turn++; render(); } else close();
  } else if (e.key === "Enter" && e.repeat) e.preventDefault();   // a held Enter checks, but doesn't also start
}

export function init() {
  if (!store.library) return;   // a server from before folders could be chosen
  document.body.insertAdjacentHTML("beforeend",
    `<div id="l-library" class="modal" role="dialog" aria-modal="true" aria-labelledby="l-title"><div class="card"></div></div>`);
  box = $("#l-library");
  box.addEventListener("click", onClick);
  box.addEventListener("submit", (e) => { e.preventDefault(); check($("#l-path", box).value); });
  box.addEventListener("input", (e) => { if (e.target.id === "l-path") typed = e.target.value; });
  $("#hud").addEventListener("click", onClick);
  addEventListener("keydown", onKey, true);
  // the hud grows with these lines: the column under it starts where the hud ends
  new ResizeObserver(() => document.documentElement.style.setProperty("--hud-h", `${$("#hud").offsetHeight}px`)).observe($("#hud"));
  if (store.library.job?.state === "failed") after = `Couldn't finish reading “${store.library.job.name}”. ${store.library.job.error || ""}`.trim();
  if (active()) watch(); else paint();
  if (sessionStorage.getItem(OPENED)) {
    sessionStorage.removeItem(OPENED);
    toast([`“${store.library.name}” is ready.`, ...(store.library.notes || [])].join(" "));
  }
  if (firstRun()) { open(); if (after) { said = after; render(); } }
}
