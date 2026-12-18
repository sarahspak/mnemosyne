// Takes the README's screenshots of Mnemosyne running on the demo library (tools/demo_library.py).
//
//   node tools/screenshots.mjs [url] [folder] [names of shots…]
//   node tools/screenshots.mjs http://localhost:8461/ docs/images map timeline
//
// With no folder chosen yet it takes one picture, "folder": the screen that asks for one.
// Without arguments it takes every shot from http://localhost:8461/ into docs/images. Start the app on the demo
// library first, with its own BOUNCE_DATA and on a port that isn't 8417. The script stops if it finds a file that
// isn't in the demo library, so real titles can't end up in a picture. It changes no decisions: the star and the
// islands in the pictures exist only in this browser. PNGs are reduced to 256 colours with ffmpeg.
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "./cdp.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const url = process.argv[2] || "http://localhost:8461/";
const out = resolve(process.argv[3] || join(here, "../docs/images"));
const only = process.argv.slice(4);                       // names of the shots to take (default: all)

const J = JSON.stringify;

// ---------- only ever the demo library ----------
if (new URL(url).port === "8417") {
  console.error("8417 is the everyday server's port. Start the demo library on another one.");
  process.exit(1);
}
const files = await (await fetch(new URL("/api/files", url))).json();
const firstRun = (await (await fetch(new URL("/api/library", url))).json()).folder === null;
const demo = readFileSync(join(here, "demo_library.py"), "utf8");
const strangers = files.filter((f) => !demo.includes(`"${f.rel}"`));
if (!firstRun && (!files.length || strangers.length)) {
  console.error(`${url} isn't serving the demo library: ${strangers.length} of its ${files.length} files are not in it. ` +
    "Nothing was photographed.");
  process.exit(1);
}
const id = (part) => {
  const f = files.find((x) => x.rel.includes(part) && !x.is_stem);
  if (!f) throw new Error(`no demo file named like “${part}”`);
  return f.id;
};
mkdirSync(out, { recursive: true });

// ---------- each picture starts from a freshly loaded page ----------
async function shoot(name, pose) {
  if (only.length && !only.includes(name)) return;
  const b = await launch(url, { width: 1600, height: 1000 });
  try {
    await b.wait(1500);
    const at = (part) => b.eval(`(await import('/map.js')).where(${J(id(part))})`);
    await pose(b, {
      at,
      // scroll to zoom by `factor` around a point (d3: 2 ** (-deltaY / 500))
      zoom: async (x, y, factor) => { await b.wheel(x, y, -500 * Math.log2(factor)); await b.wait(300); },
      clickDot: async (part) => { const p = await at(part); await b.click(p.x, p.y); },
    });
    const raw = join(out, `${name}.raw.png`), png = join(out, `${name}.png`);
    await b.shot(raw);
    const palette = "split[a][b];[a]palettegen=max_colors=256:stats_mode=full[p];[b][p]paletteuse=dither=sierra2_4a";
    execFileSync("ffmpeg", ["-v", "error", "-y", "-i", raw, "-vf", palette, "-compression_level", "9", png]);
    rmSync(raw);
    console.log(`${name}.png  ${Math.round(statSync(png).size / 1000)} KB`);
    if (b.errors.length) console.log(`  console errors: ${b.errors.join(" | ")}`);
  } finally {
    await b.close();
  }
}

if (firstRun) {
  await shoot("folder", async (b) => { await b.wait(600); });
  process.exit(0);
}

// The map, with one song open: its six versions, the stems of the fourth, and the fourth playing.
await shoot("map", async (b, { clickDot }) => {
  const v4 = id("Amin_v4.wav");
  const fam = await b.eval(`const { store, emit } = await import('/store.js');
    const F = store.famById.get(store.famOf.get(${J(v4)})); F.star = ${J(v4)}; emit("families"); F.id`);
  await b.wait(900);
  const row = await b.eval(`(() => { const r = document.querySelector('.p-row[data-id="${fam}"]').getBoundingClientRect();
    return { x: r.x + 60, y: r.y + r.height / 2 }; })()`);
  await b.click(row.x, row.y);   // picked in the list: the map zooms in on it
  await b.wait(1200);
  await clickDot("Amin_v4.wav");
  await b.wait(4000);
  await b.move(760, 860);
});

// Search by describing a sound.
await shoot("search", async (b, { zoom }) => {
  await zoom(754, 450, 1.15);
  await b.key("/");
  await b.type("slow, dreamy choir");
  await b.key("Enter");
  await b.waitForRequest((r) => r.path === "/api/search", { timeout: 90000 });
  await b.wait(1200);
});

// The timeline, with a song open.
await shoot("timeline", async (b) => {
  await b.key("t");
  await b.eval(`(await import('/store.js')).select(${J(id("Gmaj_v1.mp3"))})`);
  await b.wait(1200);
});

// "Same song?": a pair whose titles match, side by side in the list and bridged on the map, A playing.
await shoot("same-song", async (b) => {
  await b.key("q");
  await b.wait(1800);
  await b.key("Tab");
  await b.wait(5000);
});

// Islands: groups picked by hand, here an idea for a quiet record and two others.
const ISLANDS = [
  ["quiet side", "#c79bff", ["glasshouse weather", "paper submarine", "kettle choir", "attic wind", "pebble beach radio"]],
  ["kitchen percussion", "#ffd36b", ["kelp telegraph", "thumbtack kalimba", "parade of small clocks", "brass doorknob"]],
  ["loud ones", "#5ad1ff", ["moth arithmetic", "marrow break", "velvet turbine", "staircase drums"]],
];
await shoot("islands", async (b, { zoom }) => {
  const list = ISLANDS.map(([name, col, parts], i) => ({ id: `demo${i}`, name, col, created: "2022-06-01",
    members: files.filter((f) => !f.is_stem && parts.some((p) => f.rel.includes(p))).map((f) => f.id) }));
  await b.eval(`const { store, emit } = await import('/store.js');
    store.state.islands = ${J(list)}; emit("state"); showTab("islands")`);
  await zoom(754, 450, 1.2);
  await b.wait(600);
});

// Every version at its own sound position, and the pointer between three that sound alike: it plays them.
await shoot("by-sound", async (b, { at, zoom }) => {
  await b.key("g");
  await b.wait(1200);
  await zoom(754, 450, 1.2);
  const near = [await at("cloud receipts_150bpm_Cmaj_v1"), await at("cloud receipts_150bpm_Cmaj_v2"),
    await at("modem lullaby")];
  const mid = (k) => near.reduce((s, p) => s + p[k], 0) / 3;
  await b.click(340, 940);   // empty sky: turns the sound on
  await b.move(mid("x"), mid("y"));
  await b.wait(2500);
});
