// Shared helpers for every prototype. Import with:  import { api, ... } from "/shared/bounce.js";
// Also: Alt+1..9 inside a prototype switches prototypes, and switching away pauses this page's audio.

const j = async (url, opts) => {
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`${url}: ${r.status} ${await r.text()}`);
  return r.json();
};
const send = (method, url, body) =>
  j(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export const api = {
  files: () => j("/api/files"),
  file: (id) => j(`/api/files/${id}`),
  groups: () => j("/api/groups"),
  peaks: (id) => j(`/api/peaks/${id}`),
  boxes: () => j("/api/shoeboxes"),
  newBox: (title, date, ableton = []) => send("POST", "/api/shoeboxes/new", { title, date, ableton }),
  drop: (box, file_id, why = "") => send("POST", `/api/shoeboxes/${encodeURIComponent(box)}/drop`, { file_id, why }),
  append: (box, section, line) => send("POST", `/api/shoeboxes/${encodeURIComponent(box)}/append`, { section, line }),
  reveal: (id) => send("POST", `/api/reveal/${id}`),
  openAls: (id) => send("POST", `/api/open-als/${id}`),
  getState: (proto) => j(`/api/state/${proto}`),
  putState: (proto, obj) => send("PUT", `/api/state/${proto}`, obj),
  // your prototype's own backend (prototypes/<proto>/api.py)
  p: (proto, path, method = "GET", body) =>
    method === "GET" ? j(`/api/p/${proto}/${path}`) : send(method, `/api/p/${proto}/${path}`, body),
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

// Pause everything when the switcher moves away from this prototype.
const pauseHandlers = [];
export const onPause = (fn) => pauseHandlers.push(fn);
window.addEventListener("message", (e) => {
  if (e.data?.type === "bounce:pause") {
    document.querySelectorAll("audio,video").forEach((a) => a.pause());
    pauseHandlers.forEach((fn) => fn());
  }
});
// Alt+digit switches prototype from inside one.
window.addEventListener("keydown", (e) => {
  if (e.altKey && /^Digit[1-9]$/.test(e.code) && window.parent !== window) {
    e.preventDefault();
    window.parent.postMessage({ type: "bounce:switch", index: +e.code.slice(5) - 1 }, "*");
  }
});
