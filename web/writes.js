// Writing to a shoebox, for the Adopt sheet and the drop sheet (requirement 29). The server works out the exact lines
// and gives a token for them; the sheet shows the lines, and can write nothing but that token. The write button is on
// only while the lines on screen belong to what the sheet says now, so no line is ever written unseen.
import { api } from "./lib.js";

const AGAIN_MS = 700;   // after a refused write, new lines are on screen this long before the button comes back on:
                        // a second click that was meant for the old lines can't land on the new ones
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const painted = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
const item = (x) => x.what || `## ${x.section}  ←  ${x.line}`;

// sheet: the .modal; go, cancel, head, pre, note: its button, its way out, the heading, the lines, the sentence under them
// ask(): the preview's body, or a sentence saying what's still missing; text(preview): the lines as shown
// done(result): everything was written; after(): something may have been written, so fetch what changed
export function writer({ sheet, go, cancel, head, pre, note, ask, text, done, after }) {
  const card = sheet.querySelector(".card"), fields = card.querySelectorAll("input"), heading = head?.textContent;
  let turn = 0;          // every edit, preview, write and close takes the next one: an answer to an older turn is ignored
  let token = null;      // the lines on screen, when they may be written
  let timer = 0, writing = false, ended = false, pressed = null;

  const say = (s, bad = false) => { note.textContent = s; note.classList.toggle("w-bad", bad); };
  function off() { token = null; go.disabled = true; pre.classList.add("w-stale"); pre.setAttribute("aria-busy", "true"); }
  function on(lines) { pre.textContent = lines; pre.classList.remove("w-stale"); pre.removeAttribute("aria-busy"); }

  // something the lines depend on changed: the button goes off now, the new lines come after a pause in the typing
  function edit(wait = 0) {
    if (writing || ended) return;
    turn++;
    off();
    say("");
    clearTimeout(timer);
    timer = setTimeout(preview, wait);
  }

  async function preview(why = "") {
    const me = ++turn, body = ask();
    off();
    if (why) say(why);
    if (typeof body === "string") { on(""); return say(body); }
    const slow = setTimeout(() => { if (me === turn && !why) say("Working out the lines…"); }, 500);
    let r = null, failed = "";
    try { r = await api.post("shoeboxes/preview", body); } catch (e) { failed = e.plain || "The app's server didn't answer, so there are no lines to show."; }
    clearTimeout(slow);
    if (me !== turn) return;
    if (!r) { on(""); return say(why ? `${failed} Nothing was written.` : failed, true); }
    on(text(r));
    const something = r.new || r.writes.some((w) => !w.there);
    say(something ? why : "Already in this box, so there's nothing to write.", something && !!why);
    if (!something) return;
    await painted();
    if (why) await sleep(AGAIN_MS);
    if (me !== turn) return;
    token = r.token;
    go.disabled = false;
  }

  async function write() {
    if (!token || writing || ended) return;
    const t = token, focus = document.activeElement;
    turn++;
    token = null;          // a token is spent the moment it's sent: a second press has nothing to send
    go.disabled = writing = card.inert = true;
    say("Writing…");
    let r = null, err = null;
    try { r = await api.post("shoeboxes/write", { token: t }); } catch (e) { err = e; }
    writing = card.inert = false;
    if (sheet.contains(focus)) focus.focus({ preventScroll: true });
    if (r) { say(""); return done(r); }
    if (err.otherLibrary) return say(err.plain, true);                        // app.js says so and reloads the page
    if (err.status < 500) return preview(err.plain || "Nothing was written. These are the lines as they are now.");   // to be pressed again
    const d = err.data;
    if (d?.written) over(d.error, [...list("Written", d.written), ...list("Not written", d.not_written || [])].join("\n"));
    else over(err.status ? `Something went wrong, and it isn't known what was written. Look in the box before trying again. (${err.plain || err.status})`
      : "The app's server didn't answer, so it isn't known whether this was written. Look in the box before trying again.", pre.textContent);
  }
  const list = (title, xs) => [`${title}:`, ...(xs.length ? xs.map((x) => "   " + item(x)) : ["   nothing"]), ""];

  // it stopped partway, or nobody knows: no button to press again, only what is known and the way out
  function over(sentence, lines) {
    on(lines.trim());
    say(sentence, true);
    finish("What happened");
    after();
  }
  // the sheet has done its one write: nothing in it can be changed or pressed any more but Close
  function finish(title) {
    ended = go.hidden = true;
    for (const f of fields) f.disabled = true;
    if (head) head.textContent = title;
    cancel.textContent = "Close";
    cancel.focus();
  }

  // a press counts only if it began on the lines that are on screen now
  sheet.addEventListener("pointerdown", (e) => { pressed = e.target === go ? token : null; }, true);
  go.addEventListener("click", (e) => { if (!e.pointerType || pressed === token) write(); });
  sheet.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.repeat) { e.preventDefault(); e.stopPropagation(); } }, true);

  return {
    edit, write, finish,
    open() {
      ended = go.hidden = false;
      for (const f of fields) f.disabled = false;
      if (head) head.textContent = heading;
      pre.textContent = "…";
      say("");
      preview();
    },
    // false while a write is on its way: its answer has to be shown
    close() { if (writing) return false; turn++; clearTimeout(timer); off(); return true; },
  };
}
