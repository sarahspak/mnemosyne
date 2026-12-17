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
//   await b.close();
//
// Audio autoplay is allowed, so pages that play on hover or click don't need a real gesture.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const STEP_MS = 15000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const timeout = (p, ms, what) =>
  Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error(`timeout after ${ms} ms: ${what}`)), ms))]);

export async function launch(url, { width = 1600, height = 1000, port = 9300 + Math.floor(Math.random() * 500) } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "cdp-"));
  const chrome = spawn(CHROME, [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, `--window-size=${width},${height}`,
    "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--no-default-browser-check",
    "--hide-scrollbars", "--mute-audio", "about:blank",
  ], { stdio: "ignore" });
  const kill = () => { try { chrome.kill("SIGKILL"); } catch {} try { rmSync(dir, { recursive: true, force: true }); } catch {} };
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
  const pending = new Map(), errors = [], logs = [];
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? rej(new Error(m.error.message)) : res(m.result);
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
  const send = (method, params = {}, ms = STEP_MS) => {
    const id = ++seq;
    ws.send(JSON.stringify({ id, method, params }));
    return timeout(new Promise((res, rej) => pending.set(id, { res, rej })), ms, method);
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url });
  await sleep(800);

  let mx = 0, my = 0;
  const mods = (o = {}) => (o.alt ? 1 : 0) | (o.ctrl ? 2 : 0) | (o.meta ? 4 : 0) | (o.shift ? 8 : 0);
  const KEYS = { Tab: 9, Enter: 13, Escape: 27, " ": 32, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, Backspace: 8 };
  const b = {
    errors, logs, send,
    wait: sleep,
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
