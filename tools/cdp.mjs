// Drive a headless Chrome page for testing, with a timeout on every step (nothing can hang).
//
//   import { launch } from "../tools/cdp.mjs";      // from a test script anywhere
//   const b = await launch("http://localhost:8431/p/06-constellations/", { width: 1600, height: 1000 });
//   await b.wait(1500);
//   console.log(await b.eval("document.title"));      // any expression; promises are awaited
//   await b.key("g"); await b.key("Tab"); await b.key("k", { shift: true });
//   await b.move(600, 400); await b.click(600, 400); await b.drag(500, 300, 700, 500, { shift: true });
//   await b.shot("/abs/path/shot.png");                // then look at it with the Read tool
//   console.log(b.errors);                            // console errors + uncaught exceptions so far
//   console.log(b.dialogs);                           // alert / confirm / prompt boxes the page opened (each is dismissed)
//   await b.close();
//
// Audio autoplay is allowed, so pages that play on hover or click don't need a real gesture.
//
// Network capture (on by default; launch(url, { network: false }) turns it off). Every request the page makes
// lands in b.requests, in the order it was sent:
//   { id, seg, method, url, fragment, path, type, status, mime, body, range, contentRange, initiator, stack,
//     initiatorType, initiatorUrl, t, ms, ttfb, bytes, done, failed, error, canceled }
//   - body: the request body of a POST/PUT (string), else undefined; fragment: the URL's #… (never sent, so not in url)
//   - initiator: the first page script frame in the initiator's stack (its path, e.g. "/store.js"; vendored
//     scripts under /vendor/ are skipped); stack: every such script, innermost first, async parents included;
//     initiatorType: parser | script | other | …; initiatorUrl: the path of the document or module that asked
//     (e.g. a static import: the importing module)
//   - t: ms since the first request of this browser; ms: sent → finished; ttfb: sent → response headers
//   b.mark("search")             start a segment: requests sent from now on get seg = "search"
//   b.segment("search")          the requests of one segment
//   b.clearRequests()            forget everything recorded so far
//   await b.idle({ quiet: 400, timeout: 15000, ignore: (r) => r.type === "Media" })   no request in flight for `quiet` ms
//   await b.waitForRequest((r) => r.path === "/api/search", { timeout: 60000 })        the first matching one, finished
//   await b.intercept("*/api/search", async (r) => …)   hold every matching request until the function answers with
//       nothing (let it through; wait in the function to make it slow), { status, body } (answer it here, body as JSON)
//       or { fail: true } (the connection breaks). r: { url, method, body }. b.intercept(null) stops.
//   await b.dragPath([[x, y], ...], { shift: true })   press at the first point, move through the rest, release
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const STEP_MS = 15000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const timeout = (p, ms, what) =>
  Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error(`timeout after ${ms} ms: ${what}`)), ms))]);

export async function launch(url, { width = 1600, height = 1000, port = 9300 + Math.floor(Math.random() * 500),
  network = true, asyncStacks = false, mark = null } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "cdp-"));
  const chrome = spawn(CHROME, [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, `--window-size=${width},${height}`,
    "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--no-default-browser-check",
    "--hide-scrollbars", "--mute-audio", "about:blank",
  ], { stdio: "ignore" });
  const kill = () => { try { chrome.kill("SIGKILL"); } catch {} try { rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }); } catch {} };   // retries: Chrome may still be writing as it dies
  process.on("exit", kill);

  let target = null;
  for (let i = 0; i < 50 && !target; i++) {
    await sleep(200);
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      target = list.find((t) => t.type === "page");
    } catch {}
  }
  if (!target) { kill(); throw new Error("Chrome did not start"); }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await timeout(new Promise((r, j) => { ws.onopen = r; ws.onerror = j; }), STEP_MS, "connect");
  let seq = 0;
  const pending = new Map(), errors = [], logs = [], dialogs = [];
  const requests = [], byReq = new Map(), extra = new Map();
  let seg = mark, t0 = null;   // launch(url, { mark: "load" }) names the segment of the first page load
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method?.startsWith("Network.")) return onNetwork(m.method, m.params);
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? rej(new Error(m.error.message)) : res(m.result);
    } else if (m.method === "Fetch.requestPaused") {
      onPaused(m.params);
    } else if (m.method === "Page.javascriptDialogOpening") {   // would block the page for good: note it and dismiss it
      dialogs.push({ type: m.params.type, message: m.params.message });
      send("Page.handleJavaScriptDialog", { accept: false }).catch(() => {});
    } else if (m.method === "Runtime.exceptionThrown") {
      const d = m.params.exceptionDetails;
      errors.push(`exception: ${d.exception?.description || d.text} (${d.url || ""}:${d.lineNumber})`);
    } else if (m.method === "Runtime.consoleAPICalled") {
      const text = m.params.args.map((a) => a.value ?? a.description ?? "").join(" ");
      if (m.params.type === "error") errors.push(`console.error: ${text}`);
      else logs.push(`${m.params.type}: ${text}`);
    } else if (m.method === "Log.entryAdded" && m.params.entry.level === "error") {
      errors.push(`log: ${m.params.entry.text} ${m.params.entry.url || ""}`);
    }
  };
  // ---------- interception ----------
  let catcher = null;
  async function onPaused({ requestId, request }) {
    const a = await catcher?.({ url: request.url, method: request.method, body: request.postData });
    const call = !a ? ["Fetch.continueRequest", { requestId }] : a.fail ? ["Fetch.failRequest", { requestId, errorReason: "ConnectionReset" }]
      : ["Fetch.fulfillRequest", { requestId, responseCode: a.status ?? 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(a.body ?? {})).toString("base64") }];
    await send(...call).catch(() => {});   // the page may have gone meanwhile
  }
  // ---------- network capture ----------
  const scriptOf = (u) => {
    try {
      const x = new URL(u);
      return /^https?:$/.test(x.protocol) && x.pathname.endsWith(".js") && !x.pathname.includes("/vendor/") ? x.pathname : null;
    } catch { return null; }
  };
  const stackScripts = (st) => {
    const out = [];
    for (let s = st; s; s = s.parent) for (const f of s.callFrames || []) {
      const p = scriptOf(f.url);
      if (p && out.at(-1) !== p) out.push(p);
    }
    return out;
  };
  const pathOf = (u) => { try { const x = new URL(u); return /^https?:$/.test(x.protocol) ? x.pathname : undefined; } catch { return undefined; } };
  const hdr = (h, name) => { for (const k in h || {}) if (k.toLowerCase() === name) return h[k]; return undefined; };
  function onNetwork(method, p) {
    if (method === "Network.requestWillBeSent") {
      const prev = byReq.get(p.requestId);
      if (prev && p.redirectResponse) { prev.status = p.redirectResponse.status; prev.done = true; }
      t0 ??= p.timestamp;
      const u = new URL(p.request.url);
      const stack = stackScripts(p.initiator?.stack);
      const r = {
        id: p.requestId, seg, method: p.request.method, url: p.request.url, fragment: p.request.urlFragment,
        path: /^https?:$/.test(u.protocol) ? u.pathname + u.search : p.request.url.slice(0, 40),
        type: p.type, status: null, mime: null,
        body: p.request.method === "POST" || p.request.method === "PUT" ? p.request.postData : undefined,
        range: hdr(p.request.headers, "range"), contentRange: undefined,
        initiator: stack[0] || null, stack, initiatorType: p.initiator?.type, initiatorUrl: pathOf(p.initiator?.url),
        t: Math.round((p.timestamp - t0) * 1000), ms: null, ttfb: null, bytes: null,
        done: false, failed: false, error: undefined, canceled: false, _ts: p.timestamp,
      };
      const x = extra.get(p.requestId);
      if (x) { r.range ??= hdr(x, "range"); extra.delete(p.requestId); }
      requests.push(r);
      byReq.set(p.requestId, r);
      if (r.body === undefined && p.request.hasPostData && (r.method === "POST" || r.method === "PUT")) {
        send("Network.getRequestPostData", { requestId: p.requestId }).then((d) => { r.body = d.postData; }, () => {});
      }
      return;
    }
    const r = byReq.get(p.requestId);
    if (method === "Network.requestWillBeSentExtraInfo") {
      if (r) r.range ??= hdr(p.headers, "range");
      else extra.set(p.requestId, p.headers);
      return;
    }
    if (!r) return;
    if (method === "Network.responseReceived") {
      r.status = p.response.status;
      r.mime = p.response.mimeType;
      r.contentRange = hdr(p.response.headers, "content-range");
      r.range ??= hdr(p.response.requestHeaders, "range");
      r.ttfb = Math.round((p.timestamp - r._ts) * 1000);
    } else if (method === "Network.loadingFinished") {
      r.done = true;
      r.bytes = p.encodedDataLength;
      r.ms = Math.round((p.timestamp - r._ts) * 1000);
    } else if (method === "Network.loadingFailed") {
      r.done = r.failed = true;
      r.error = p.errorText;
      r.canceled = !!p.canceled;
      r.ms = Math.round((p.timestamp - r._ts) * 1000);
    }
  }
  const send = (method, params = {}, ms = STEP_MS) => {
    const id = ++seq;
    ws.send(JSON.stringify({ id, method, params }));
    return timeout(new Promise((res, rej) => pending.set(id, { res, rej })), ms, method);
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  if (network) await send("Network.enable", { maxPostDataSize: 1 << 16 });
  if (asyncStacks) { await send("Debugger.enable"); await send("Debugger.setAsyncCallStackDepth", { maxDepth: 16 }); }
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url });
  await sleep(800);

  let mx = 0, my = 0;
  const mods = (o = {}) => (o.alt ? 1 : 0) | (o.ctrl ? 2 : 0) | (o.meta ? 4 : 0) | (o.shift ? 8 : 0);
  const KEYS = { Tab: 9, Enter: 13, Escape: 27, " ": 32, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, Backspace: 8 };
  const inFlight = (ignore) => requests.filter((r) => !r.done && !ignore?.(r)).length;
  const b = {
    errors, logs, dialogs, send, requests,
    wait: sleep,
    mark(name) { seg = name; return requests.length; },
    segment(name) { return requests.filter((r) => r.seg === name); },
    async intercept(urlPattern, fn) {
      catcher = fn;
      await (urlPattern ? send("Fetch.enable", { patterns: [{ urlPattern }] }) : send("Fetch.disable"));
    },
    clearRequests() { requests.length = 0; byReq.clear(); },
    async idle({ quiet = 400, timeout: ms = STEP_MS, ignore = null } = {}) {
      const end = Date.now() + ms;
      let calm = 0;
      while (Date.now() < end) {
        await sleep(50);
        calm = inFlight(ignore) ? 0 : calm + 50;
        if (calm >= quiet) return true;
      }
      throw new Error(`timeout after ${ms} ms: network idle (${inFlight(ignore)} in flight)`);
    },
    async waitForRequest(pred, { timeout: ms = STEP_MS, done = true } = {}) {
      const end = Date.now() + ms;
      while (Date.now() < end) {
        const r = requests.find((x) => pred(x) && (!done || x.done));
        if (r) return r;
        await sleep(25);
      }
      throw new Error(`timeout after ${ms} ms: waiting for a request`);
    },
    async eval(expr) {
      // replMode allows top-level await: b.eval("(await import('/p/x/store.js')).store.ui")
      // (replMode doesn't await a returned promise, e.g. from an async IIFE, so await it explicitly)
      let r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: false, replMode: true });
      if (!r.exceptionDetails && r.result.subtype === "promise")
        r = await send("Runtime.awaitPromise", { promiseObjectId: r.result.objectId, returnByValue: false });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      if (!r.result.objectId) return r.result.value;
      const v = await send("Runtime.callFunctionOn", { objectId: r.result.objectId, functionDeclaration: "function () { return this; }", returnByValue: true });
      return v.result.value;
    },
    async key(key, o = {}) {
      const code = KEYS[key] ?? key.toUpperCase().charCodeAt(0);
      const text = key.length === 1 ? (o.shift ? key.toUpperCase() : key) : key === "Enter" ? "\r" : undefined;
      const base = { key: key.length === 1 && o.shift ? key.toUpperCase() : key, windowsVirtualKeyCode: code, modifiers: mods(o),
        code: key.length === 1 ? (/[a-z]/i.test(key) ? `Key${key.toUpperCase()}` : /\d/.test(key) ? `Digit${key}` : key === " " ? "Space" : "") : key };
      await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", text, ...base });
      await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
      await sleep(60);
    },
    async type(s) { await send("Input.insertText", { text: s }); await sleep(60); },
    async move(x, y, o = {}, steps = 8) {
      for (let i = 1; i <= steps; i++) {
        const cx = mx + ((x - mx) * i) / steps, cy = my + ((y - my) * i) / steps;
        await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: cx, y: cy, modifiers: mods(o), buttons: o.buttons || 0, button: o.buttons ? "left" : "none" });
        await sleep(16);
      }
      mx = x; my = y;
    },
    async click(x, y, o = {}) {
      await b.move(x, y, o, 2);
      await send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1, modifiers: mods(o) });
      await send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1, modifiers: mods(o) });
      await sleep(80);
    },
    async drag(x1, y1, x2, y2, o = {}) {
      await b.move(x1, y1, o, 2);
      await send("Input.dispatchMouseEvent", { type: "mousePressed", x: x1, y: y1, button: "left", buttons: 1, clickCount: 1, modifiers: mods(o) });
      await b.move(x2, y2, { ...o, buttons: 1 }, 14);
      await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x2, y: y2, button: "left", buttons: 0, clickCount: 1, modifiers: mods(o) });
      await sleep(80);
    },
    async dragPath(pts, o = {}) {
      const [[x0, y0], ...rest] = pts;
      await b.move(x0, y0, o, 2);
      await send("Input.dispatchMouseEvent", { type: "mousePressed", x: x0, y: y0, button: "left", buttons: 1, clickCount: 1, modifiers: mods(o) });
      for (const [x, y] of rest) await b.move(x, y, { ...o, buttons: 1 }, 2);
      const [xe, ye] = pts.at(-1);
      await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: xe, y: ye, button: "left", buttons: 0, clickCount: 1, modifiers: mods(o) });
      await sleep(80);
    },
    async wheel(x, y, dy) { await send("Input.dispatchMouseEvent", { type: "mouseWheel", x, y, deltaX: 0, deltaY: dy }); await sleep(80); },
    async shot(path) {
      const r = await send("Page.captureScreenshot", { format: "png" }, 30000);
      writeFileSync(path, Buffer.from(r.data, "base64"));
      return path;
    },
    async reload() { await send("Page.reload"); await sleep(800); },
    async close() { try { ws.close(); } catch {} kill(); },
  };
  return b;
}
