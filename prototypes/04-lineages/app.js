import { api, audioUrl, drawPeaks, fmtDur, fmtDate, bpmOf, keyOf, onPause } from "/shared/bounce.js";

const P = "04-lineages";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const MOVE_GLYPH = { rework: "rw", "re-amp": "amp", "play live": "live", "send to Simen": "simen", freeze: "frz" };

let files = {}, data = null, sel = null, focus = null;
let view = "families", sortBy = "first", query = "";
let t0, t1;
const peaksCache = {};

// ---------- loading ----------
async function load(keepSel = true) {
  const [fs, d] = await Promise.all([api.files(), api.p(P, "families")]);
  files = Object.fromEntries(fs.map((f) => [f.id, f]));
  data = d;
  const years = d.families.flatMap((F) => [F.first, F.last]).filter(Boolean).map((s) => +s.slice(0, 4)).filter((y) => y > 2000 && y < 2100);
  t0 = Date.parse(`${Math.min(...years)}-01-01`);
  t1 = Date.parse(`${Math.max(...years) + 1}-01-01`);
  const s = d.stats;
  $("#stats").innerHTML = `${s.files} bounces turn out to be <b>${s.pieces} pieces</b>: ${s.families} families with more than one file and ${s.singles} single sketches · ${s.links} links (${s.confirmed} confirmed, ${s.rejected} rejected by you)`;
  if (keepSel && sel) sel = d.families.find((F) => F.id === sel.id || F.rungs.some((r) => r.ids.includes(focus))) || null;
  renderAxis();
  renderRows();
  if (sel) renderLadder();
}

const xPct = (iso) => (iso ? ((Date.parse(iso) - t0) / (t1 - t0)) * 100 : null);
const yearsBetween = () => { const out = []; for (let y = new Date(t0).getUTCFullYear(); y < new Date(t1).getUTCFullYear(); y++) out.push(y); return out; };
const untouched = (days) => {
  if (days == null) return "–";
  const y = days / 365.25;
  return y >= 1 ? `${Math.floor(y)} y ${Math.floor((y % 1) * 12)} m` : `${Math.round(days / 30)} m`;
};
const untouchedWords = (days) => {
  if (days == null) return "";
  const y = Math.floor(days / 365.25);
  return y >= 1 ? `untouched ${y} year${y > 1 ? "s" : ""}` : `untouched ${Math.round(days / 30)} months`;
};

function renderAxis() {
  $("#axis").innerHTML = `<div style="padding-left:14px;padding-top:5px">piece</div><div class="yrs">${yearsBetween()
    .map((y) => `<i style="left:${xPct(`${y}-01-01`)}%"></i><span style="left:${xPct(`${y}-01-01`)}%">${y}</span>`).join("")}</div><div style="text-align:right;padding:5px 14px 0 0">since</div>`;
}

function visible() {
  let fs = data.families.filter((F) => (view === "all" ? true : F.n_files > 1));
  if (query) {
    const q = query.toLowerCase();
    fs = fs.filter((F) => F.title.toLowerCase().includes(q) || F.rungs.some((r) => r.ids.some((i) => files[i]?.name.toLowerCase().includes(q))) ||
      F.loose_stems.some((i) => files[i]?.name.toLowerCase().includes(q)));
  }
  const by = {
    first: (a, b) => (a.first || "").localeCompare(b.first || ""),
    untouched: (a, b) => (b.untouched_days ?? 0) - (a.untouched_days ?? 0),
    rungs: (a, b) => b.n_rungs - a.n_rungs,
    files: (a, b) => b.n_files - a.n_files,
  }[sortBy];
  return fs.sort(by);
}

function renderRows() {
  const yrs = yearsBetween().map((y) => `<i class="yr" style="left:${xPct(`${y}-01-01`)}%"></i>`).join("");
  const rows = visible().map((F) => {
    const dots = [];
    const seen = {};
    F.rungs.forEach((r) => {
      const d = files[r.main]?.date; const n = (seen[d] = (seen[d] || 0) + 1) - 1;
      dots.push(`<i class="dot ${F.n_files === 1 ? "single" : ""}" style="left:calc(${xPct(d)}% + ${n * 6}px)" title="${esc(files[r.main]?.name)}"></i>`);
    });
    const stems = [...F.loose_stems, ...F.rungs.flatMap((r) => r.stems)];
    const stemDates = [...new Set(stems.map((i) => files[i]?.date))];
    stemDates.forEach((d) => dots.push(`<i class="tick" style="left:${xPct(d)}%"></i>`));
    if (!F.rungs.length) stemDates.forEach((d) => dots.push(`<i class="dot single" style="left:${xPct(d)}%"></i>`));
    const line = F.first !== F.last ? `<i class="line" style="left:${xPct(F.first)}%;width:${xPct(F.last) - xPct(F.first)}%"></i>` : "";
    const star = F.star ? `<i class="star" style="left:${xPct(files[F.star]?.date)}%">★</i>` : "";
    const mk = Object.keys(F.marks || {});
    const marks = mk.length ? `<span class="marks" style="left:calc(${xPct(F.last)}% + ${12 + (F.rungs.length - 1) * 6}px)">${mk.map((m) => MOVE_GLYPH[m]).join(" · ")}</span>` : "";
    const counts = [F.n_rungs > 1 ? `${F.n_rungs} v` : "", F.n_stems ? `${F.n_stems} st` : ""].filter(Boolean).join(" · ");
    const boxed = F.boxes.length || F.adopted ? `<span class="boxed" title="${esc(F.boxes.join(", ") || F.adopted?.box)}">▣</span>` : "";
    return `<div class="row ${sel?.id === F.id ? "sel" : ""}" data-id="${F.id}">
      <div class="name">${esc(F.title)}${boxed}<small>${counts}</small></div>
      <div class="track">${yrs}${line}${dots.join("")}${star}${marks}</div>
      <div class="age">${untouched(F.untouched_days)}</div></div>`;
  });
  $("#rows").innerHTML = rows.join("");
}

// ---------- the ladder ----------
function verLabel(f, i) {
  if (!f) return "?";
  if (f.version) return f.version.replace(/^v(?=\d)/i, "v");
  return i === 0 ? "first" : "·";
}

function renderLadder() {
  const F = sel;
  if (!F) return;
  const rungIds = F.rungs.map((r) => r.main);
  if (!focus || ![...rungIds, ...F.loose_stems].includes(focus)) focus = F.star && rungIds.includes(F.star) ? F.star : rungIds[rungIds.length - 1] || F.loose_stems[0];
  const ff = files[focus];
  const types = F.types.map((t) => `<span class="chip">${esc(t)}</span>`).join("");
  const bk = [F.bpm ? `${F.bpm} bpm` : "", F.key || ""].filter(Boolean).join(" · ");
  const rungs = F.rungs.map((r, i) => {
    const f = files[r.main];
    const twins = r.ids.length > 1 ? `<span class="tw">${r.ids.length} files, same audio (${r.ids.map((x) => files[x]?.ext).join(" + ")})</span>` : "";
    const stems = r.stems.length ? stemList(r.stems, `${r.stems.length} stems of this version`) : "";
    const link = i < F.rungs.length - 1 ? between(r, F.rungs[i + 1]) : "";
    return `<div class="rung ${focus === r.main ? "focus" : ""} ${F.star && r.ids.includes(F.star) ? "starred" : ""}" data-id="${r.main}">
      <div class="top"><span class="ver">${esc(verLabel(f, i))}</span><span class="rname" title="${esc(f?.rel)}">${esc(f?.name)}</span>
      <span class="when">${fmtDate(f?.date)} · ${fmtDur(f?.duration)}${bpmOf(f) ? " · " + bpmOf(f) : ""}${f?.loudness != null ? ` · ${f.loudness.toFixed(0)} dB` : ""}</span></div>
      <canvas data-peaks="${r.main}"></canvas>
      <div class="btns"><button data-act="play" data-id="${r.main}">▶ play</button>
        <button class="starBtn" data-act="star" data-id="${r.main}" title="best version (s)">${F.star && r.ids.includes(F.star) ? "★" : "☆"}</button>
        ${F.rungs.length > 1 ? `<button data-act="detach" data-id="${r.main}" title="this bounce isn't part of this piece">not this piece</button>` : ""}
        ${twins}</div>${stems}</div>${link}`;
  }).join("");
  const loose = F.loose_stems.length ? stemList(F.loose_stems, `${F.loose_stems.length} stems${F.rungs.length ? " with no mix found" : " (no mix bounce found)"}`, true) : "";
  const moves = data.moves.map((m) => {
    const on = ff && (F.marks?.[m]) ? "on" : "";
    return `<button class="${on}" data-act="mark" data-move="${esc(m)}">${esc(m)}</button>`;
  }).join("");
  const boxed = F.boxes.length ? `<span class="boxed">▣ in ${F.boxes.map(esc).join(", ")}</span>` : F.adopted ? `<span class="boxed">▣ adopted as ${esc(F.adopted.box)}</span>` : "";
  const maybe = F.maybe.length ? `<div class="maybe"><h3>maybe related</h3>${F.maybe.map((L) =>
    `<div class="m"><button data-act="playmaybe" data-id="${L.to}" data-from="${L.from}">⇅</button><span>${esc(files[L.to]?.name)} <i>· ${esc(L.type)} ${L.conf.toFixed(2)} · ${esc(L.evidence[0]?.why)}</i></span>
     <button data-act="join" data-a="${L.from}" data-b="${L.to}">join</button><button data-act="nojoin" data-a="${L.from}" data-b="${L.to}">no</button></div>`).join("")}</div>` : "";
  $("#ladder").innerHTML = `<div class="lhead"><h2>${esc(F.title)}</h2>
    <div class="meta">${fmtDate(F.first)}${F.last !== F.first ? " – " + fmtDate(F.last) : ""} · ${F.n_rungs} version${F.n_rungs === 1 ? "" : "s"}${F.n_stems ? ` · ${F.n_stems} stems` : ""}${bk ? " · " + esc(bk) : ""} · <span class="untouched">${untouchedWords(F.untouched_days)}</span>${F.visited ? ` · <i>visited here ${fmtDate(F.visited)}</i>` : ""}</div>
    ${F.projects.map((p) => `<div class="proj">Live: ${esc(p.split("/").pop())}</div>`).join("")}
    <div class="chips">${types}</div></div>
    <div class="ladder">${rungs || ""}</div>${loose}
    <div class="moves"><h3>next move</h3><div class="for">for <b>${esc(ff?.name || "–")}</b>${F.star === focus ? " (★ best)" : ""}</div>
      <div class="grid"><button data-act="als" ${ff?.ableton_als ? "" : "disabled title='no Ableton set matched'"}>open in Live</button><button data-act="reveal">reveal in Finder</button></div>
      <div class="grid" style="margin-top:6px">${moves}</div>
      <div class="adopt">${boxed || `<button class="primary" data-act="adopt">Adopt → shoebox…</button>`}</div></div>${maybe}`;
  $("#ladder").querySelectorAll("canvas[data-peaks]").forEach(paintPeaks);
}

function stemList(ids, label, open = false) {
  return `<details class="stems" ${open && ids.length < 12 ? "open" : ""}><summary>${esc(label)}</summary>${ids.map((i) =>
    `<div class="st"><button data-act="play" data-id="${i}">▶</button>${esc(files[i]?.stem_track || files[i]?.name)}<small style="color:var(--ink2)">${fmtDur(files[i]?.duration)}</small></div>`).join("")}</details>`;
}

function between(r1, r2) {
  const L = r1.next_link;
  const ab = `<button class="ab" data-act="ab" data-a="${r1.main}" data-b="${r2.main}" title="A/B these two at matched loudness">⇅</button>`;
  if (!L) return `<div class="between none">${ab}<span class="why">no direct link: joined through another version</span></div>`;
  const ev = L.evidence.map((e) => `${e.type} ${e.conf.toFixed(2)}: ${e.why}`).join("\n");
  const main = L.evidence.find((e) => e.type === L.type) || L.evidence[0];
  const more = L.evidence.length > 1 ? ` (+${L.evidence.length - 1} more)` : "";
  return `<div class="between ${L.verdict === "confirm" ? "confirmed" : ""}" title="${esc(ev)}">${ab}<span class="why">${esc(L.type)} ${L.conf.toFixed(2)} · ${esc(main?.why)}${more}</span>
    ${L.verdict === "confirm" ? "" : `<button class="ok" data-act="confirm" data-a="${L.a}" data-b="${L.b}" title="yes, same piece">✓</button>`}
    <button class="no" data-act="reject" data-a="${L.a}" data-b="${L.b}" title="not linked">✗</button></div>`;
}

async function paintPeaks(c) {
  const id = c.dataset.peaks;
  peaksCache[id] ??= await api.peaks(id).catch(() => []);
  drawPeaks(c, peaksCache[id], { color: "#5b5246", played: "#8f2d1f", progress: deck[deck.active]?.id === id ? deckProgress() : 0 });
}

// ---------- A/B deck ----------
const deck = { A: null, B: null, active: "A", off: 0 };
const aud = { A: $("#audA"), B: $("#audB") };

function gainFor(slot) {
  const a = deck.A && files[deck.A.id], b = deck.B && files[deck.B.id];
  const me = deck[slot] && files[deck[slot].id];
  if (!me || me.loudness == null) return 1;
  const ref = Math.min(...[a, b].filter((x) => x && x.loudness != null).map((x) => x.loudness));
  return Math.min(1, Math.pow(10, (ref - me.loudness) / 20));
}

function offsetBetween(a, b) {
  // seconds to add to a time in A to land on the same music in B (from the fingerprint)
  if (!sel) return 0;
  const all = [...sel.links, ...sel.maybe];
  const L = all.find((l) => (l.a === a && l.b === b) || (l.a === b && l.b === a));
  if (!L || L.offset == null) return 0;
  return L.a === a ? L.offset : -L.offset;
}

function loadDeck(aId, bId, play = true) {
  for (const a of Object.values(aud)) a.pause();
  deck.A = { id: aId }; deck.B = bId ? { id: bId } : null; deck.active = "A";
  aud.A.src = audioUrl(aId); aud.B.src = bId ? audioUrl(bId) : "";
  deck.off = bId ? offsetBetween(aId, bId) : 0;
  aud.A.volume = gainFor("A"); if (bId) aud.B.volume = gainFor("B");
  if (play) aud.A.play();
  renderDeck();
}

function switchSlot(to) {
  if (!deck[to] || deck.active === to) return;
  const from = deck.active, a = aud[from], b = aud[to];
  const playing = !a.paused;
  let t = a.currentTime + (from === "A" ? deck.off : -deck.off);
  if (b.duration && t > b.duration) t = 0;
  b.currentTime = Math.max(0, t);
  a.pause();
  deck.active = to;
  if (playing) b.play();
  renderDeck();
}

function deckProgress() {
  const a = aud[deck.active];
  return a.duration ? a.currentTime / a.duration : 0;
}

function renderDeck() {
  $("#slotA").classList.toggle("on", deck.active === "A");
  $("#slotB").classList.toggle("on", deck.active === "B");
  $("#slotB").disabled = !deck.B;
  $("#play").textContent = aud[deck.active].paused ? "▶" : "❚❚";
  const line = (slot) => {
    const d = deck[slot]; if (!d) return "";
    const f = files[d.id]; const g = 20 * Math.log10(gainFor(slot));
    return `<div>${slot}: <b>${esc(f.version || f.stem_track || "")}</b> ${esc(f.name)} <i>${f.loudness?.toFixed(1)} dB${g < -0.05 ? `, turned down ${(-g).toFixed(1)} dB` : ""}</i></div>`;
  };
  $("#deckInfo").innerHTML = deck.A ? line("A") + line("B") + (deck.off ? `<div><i>aligned by fingerprint: B = A ${deck.off >= 0 ? "+" : "−"}${Math.abs(deck.off).toFixed(1)} s</i></div>` : "") : "A/B: press ▶ on a rung, or the ⇅ between two rungs";
  drawDeck();
}

async function drawDeck() {
  const c = $("#deckWave");
  const d = deck[deck.active];
  if (!d) return drawPeaks(c, []);
  peaksCache[d.id] ??= await api.peaks(d.id).catch(() => []);
  drawPeaks(c, peaksCache[d.id], { color: "#9a8f7c", played: deck.active === "A" ? "#221d17" : "#8f2d1f", progress: deckProgress() });
}

for (const s of ["A", "B"]) {
  aud[s].addEventListener("timeupdate", () => { if (deck.active === s) drawDeck(); });
  aud[s].addEventListener("play", renderDeck);
  aud[s].addEventListener("pause", renderDeck);
}
$("#play").onclick = () => { const a = aud[deck.active]; if (!deck.A) return; a.paused ? a.play() : a.pause(); };
$("#slotA").onclick = () => switchSlot("A");
$("#slotB").onclick = () => switchSlot("B");
$("#deckWave").onclick = (e) => {
  const a = aud[deck.active]; if (!a.duration) return;
  const r = e.currentTarget.getBoundingClientRect();
  a.currentTime = ((e.clientX - r.left) / r.width) * a.duration;
};
onPause(renderDeck);

// ---------- actions ----------
function neighbourOf(id) {
  const ids = sel.rungs.map((r) => r.main);
  const i = ids.indexOf(id);
  if (i < 0) return null;
  return ids[i + 1] ?? ids[i - 1] ?? null;
}

$("#rows").addEventListener("click", (e) => {
  const row = e.target.closest(".row"); if (!row) return;
  selectFamily(row.dataset.id);
});

function selectFamily(id) {
  sel = data.families.find((F) => F.id === id); focus = null;
  document.querySelectorAll(".row.sel").forEach((r) => r.classList.remove("sel"));
  document.querySelector(`.row[data-id="${id}"]`)?.classList.add("sel");
  renderLadder();
  $("#ladder").scrollTop = 0;
}

$("#ladder").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  const rung = e.target.closest(".rung");
  if (rung && !b) { focus = rung.dataset.id; return renderLadder(); }
  if (!b) return;
  const act = b.dataset.act, id = b.dataset.id;
  if (act === "play") { if (rung) focus = rung.dataset.id; loadDeck(id, sel.rungs.some((r) => r.main === id) ? neighbourOf(id) : null); return renderLadder(); }
  if (act === "ab") return loadDeck(b.dataset.a, b.dataset.b);
  if (act === "playmaybe") return loadDeck(b.dataset.from, id);
  if (act === "star") {
    const already = sel.star && sel.rungs.find((r) => r.main === id)?.ids.includes(sel.star);
    const famIds = [...sel.rungs.flatMap((r) => r.ids), ...sel.loose_stems];
    await api.p(P, "star", "POST", { file: already ? null : id, family: famIds });
    focus = id; return load();
  }
  if (act === "confirm" || act === "reject") { await api.p(P, "decide", "POST", { pairs: [[b.dataset.a, b.dataset.b]], verdict: act }); return load(); }
  if (act === "join" || act === "nojoin") { await api.p(P, "decide", "POST", { pairs: [[b.dataset.a, b.dataset.b]], verdict: act === "join" ? "confirm" : "reject" }); return load(); }
  if (act === "detach") {
    const r = sel.rungs.find((x) => x.main === id);
    const mine = new Set([...r.ids, ...r.stems]);
    const pairs = sel.links.filter((L) => mine.has(L.a) !== mine.has(L.b)).map((L) => [L.a, L.b]);
    if (!pairs.length) return;
    await api.p(P, "decide", "POST", { pairs, verdict: "reject" });
    return load();
  }
  if (act === "mark") {
    const on = !sel.marks?.[b.dataset.move];
    // a move belongs to the family; it is stored on the bounce you had in focus
    const holders = [...sel.rungs.flatMap((r) => r.ids), ...sel.loose_stems];
    if (!on) for (const h of holders) await api.p(P, "mark", "POST", { file: h, move: b.dataset.move, on: false });
    else await api.p(P, "mark", "POST", { file: focus, move: b.dataset.move, on: true });
    return load();
  }
  if (act === "als") return api.openAls(focus).catch((err) => alert(err.message));
  if (act === "reveal") return api.reveal(focus);
  if (act === "adopt") return openAdopt();
});

// ---------- adopt → shoebox ----------
let preview = null;
function adoptBody() {
  const F = sel;
  const versions = F.rungs.flatMap((r) => r.ids);
  const stems = $("#adStems").checked ? [...F.rungs.flatMap((r) => r.stems), ...F.loose_stems] : [];
  return { title: $("#adTitle").value, date: F.first, projects: F.projects.slice(0, 3), versions, stems, star: F.star };
}
async function refreshPreview() {
  preview = await api.p(P, "adopt-preview", "POST", adoptBody());
  const lines = [
    `1. shoebox new "${preview.title}" --date ${preview.date.replace(/-/g, "")}${preview.projects.map((p) => ` --ableton "${p}"`).join("")}`,
    "   which writes:",
    ...preview.cli.map((l) => "   " + l),
    preview.exists ? `   (a box called “${preview.box}” already exists: the CLI will make “${preview.box} 2”)` : "",
    "",
    `2. then append to ${preview.box}.md:`,
    ...preview.lines.map((l) => `   ## ${l.section}  ←  ${l.line}`),
  ].filter((l) => l !== "");
  $("#adPreview").textContent = lines.join("\n");
}
function openAdopt() {
  $("#adTitle").value = sel.title;
  $("#adDate").value = sel.first;
  $("#adStems").checked = sel.n_stems <= 40;
  $("#adResult").textContent = "";
  $("#adGo").disabled = false;
  $("#sheet").classList.remove("hidden");
  refreshPreview();
}
$("#adTitle").addEventListener("input", () => refreshPreview());
$("#adStems").addEventListener("change", () => refreshPreview());
$("#adCancel").onclick = () => $("#sheet").classList.add("hidden");
$("#adGo").onclick = async () => {
  $("#adGo").disabled = true;
  try {
    await refreshPreview();
    const body = adoptBody();
    const box = await api.newBox(body.title, body.date, body.projects);
    let n = 0;
    for (const l of preview.lines) { const r = await api.append(box.name, l.section, l.line); if (r.added) n++; }
    await api.p(P, "adopted", "POST", { family: sel.id, box: box.name });
    if (body.title !== sel.title) await api.p(P, "title", "POST", { family: sel.id, title: body.title });
    $("#adResult").innerHTML = `Made <b>${esc(box.name)}</b> and wrote ${n} line${n === 1 ? "" : "s"}. <a href="${esc(box.obsidian)}">Open in Obsidian</a>`;
    await load();
  } catch (err) {
    $("#adResult").textContent = "Failed: " + err.message;
    $("#adGo").disabled = false;
  }
};

// ---------- controls & keys ----------
document.querySelectorAll("#viewSeg button").forEach((b) => (b.onclick = () => {
  view = b.dataset.v;
  document.querySelectorAll("#viewSeg button").forEach((x) => x.classList.toggle("on", x === b));
  renderRows();
}));
$("#sort").onchange = (e) => { sortBy = e.target.value; renderRows(); };
$("#q").oninput = (e) => { query = e.target.value.trim(); renderRows(); };

window.addEventListener("keydown", (e) => {
  if (e.target.matches?.("input, select, textarea") || !$("#sheet").classList.contains("hidden")) return;
  if (e.code === "Space") { e.preventDefault(); $("#play").click(); }
  else if (e.code === "Tab") { e.preventDefault(); switchSlot(deck.active === "A" ? "B" : "A"); }
  else if (e.key === "j" || e.key === "ArrowDown" || e.key === "k" || e.key === "ArrowUp") {
    e.preventDefault();
    const ids = visible().map((F) => F.id);
    const i = sel ? ids.indexOf(sel.id) : -1;
    const n = ids[Math.max(0, Math.min(ids.length - 1, i + (e.key === "j" || e.key === "ArrowDown" ? 1 : -1)))];
    if (n) { selectFamily(n); document.querySelector(`.row[data-id="${n}"]`)?.scrollIntoView({ block: "nearest" }); }
  } else if (e.key === "s" && sel && focus) {
    document.querySelector(`.rung[data-id="${focus}"] [data-act=star]`)?.click();
  }
});

load().then(() => {
  // open on the deepest ladder, so the first look shows what this is for
  const start = [...data.families].filter((F) => F.n_files > 1).sort((a, b) => b.n_rungs - a.n_rungs)[0];
  if (start) selectFamily(start.id);
});
