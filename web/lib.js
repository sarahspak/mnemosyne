// Small helpers for the whole app. Import with:  import { api, ... } from "./lib.js";

const j = async (url, opts) => {
  const r = await fetch(url, opts);
  if (!r.ok) {
    const text = await r.text(), err = new Error(`${url}: ${r.status} ${text}`);
    try { Object.assign(err, { plain: JSON.parse(text).error, otherLibrary: !!JSON.parse(text).other_library }); } catch { /* not JSON */ }
    if (err.otherLibrary) dispatchEvent(new Event("other-library"));   // another tab switched folders: app.js starts over
    throw err;
  }
  return r.json();
};
// which folder this page shows goes with every write, so a page left open can't save into another folder's data
let libraryId = null;
export const setLibraryId = (id) => { libraryId = id || null; };
const send = (method, path, body) =>
  j(`/api/${path}`, { method, headers: { "Content-Type": "application/json", ...(libraryId && { "X-Mnemosyne-Library": libraryId }) }, body: JSON.stringify(body ?? {}) });
const get = (path) => j(`/api/${path}`);
const post = (path, body) => send("POST", path, body);

// Paths are under /api/: api.get("families"), api.post("join", { a, b }), api.put("state", obj).
export const api = {
  get, post,
  put: (path, body) => send("PUT", path, body),
  files: () => get("files"),
  file: (id) => get(`files/${id}`),
  peaks: (id) => get(`peaks/${id}`),
  boxes: () => get("shoeboxes"),
  newBox: (title, date, ableton = []) => post("shoeboxes/new", { title, date, ableton }),
  drop: (box, file_id, why = "") => post(`shoeboxes/${encodeURIComponent(box)}/drop`, { file_id, why }),
  append: (box, section, line) => post(`shoeboxes/${encodeURIComponent(box)}/append`, { section, line }),
  reveal: (id) => post(`reveal/${id}`),
  openAls: (id) => post(`open-als/${id}`),
};

export const audioUrl = (id) => `/api/audio/${id}`;
export const vaultFileUrl = (box, file) =>
  `/api/vault-file?box=${encodeURIComponent(box)}&file=${encodeURIComponent(file)}`;

export const fmtDur = (s) => {
  if (s == null) return "–";
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
export const fmtDate = (iso) =>
  iso ? new Date(iso + "T12:00").toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "–";

// The best guess at bpm/key: the file name if it says, else the audio estimate.
export const bpmOf = (f) => f.bpm ?? (f.tempo ? Math.round(f.tempo) : null);
export const keyOf = (f) => f.key ?? f.est_key ?? null;

// Draw 0–255 peaks into a canvas. progress 0..1 colours the played part.
export function drawPeaks(canvas, peaks, { progress = 0, color = "#888", played = "#fff", bg = null } = {}) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== w * dpr) { canvas.width = w * dpr; canvas.height = h * dpr; }
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  if (bg) { g.fillStyle = bg; g.fillRect(0, 0, w, h); }
  if (!peaks?.length) return;
  for (let x = 0; x < w; x++) {
    const i = Math.floor((x / w) * peaks.length);
    const v = (peaks[i] / 255) * (h / 2);
    g.fillStyle = x / w < progress ? played : color;
    g.fillRect(x, h / 2 - v, 1, Math.max(1, v * 2));
  }
}
