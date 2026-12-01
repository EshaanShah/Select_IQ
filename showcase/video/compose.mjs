// B-20: build the looping demo video from a capture (capture.mjs) and photo assets (prepare_assets.py).
//
//   node showcase/video/compose.mjs --capture <dir> --assets <dir> --out demo.mp4 [--stills 4,20,60]
import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { chromium } from "@playwright/test";

import * as script from "./script.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const args = Object.fromEntries(
  process.argv.slice(2).join(" ").split("--").filter(Boolean).map((part) => part.trim().split(/\s+/)),
);
const FPS = 30;
const capture = resolve(args.capture);
const assets = resolve(args.assets);
const cap = JSON.parse(readFileSync(join(capture, "clips.json"), "utf8"));
const facts = JSON.parse(readFileSync(join(here, "..", "facts.json"), "utf8"));
const font = pathToFileURL(
  join(here, "../../frontend/node_modules/@fontsource-variable/schibsted-grotesk/files/schibsted-grotesk-latin-wght-normal.woff2"),
).href;

// Two photos the model favored and one it marked down, the burst frame first if it has a note.
const inBurst = (note) => note.filename >= script.burst.from && note.filename <= script.burst.to;
const boosts = cap.notes.filter((note) => note.effect === "boost").sort((a, b) => inBurst(b) - inBurst(a));
const bench = boosts.slice(1).find((note) => /bench|reaction/i.test(note.reason)) ?? boosts[1];
const penalized = cap.notes.filter((note) => note.effect === "penalize");
// The photographer can overrule the AI: prefer a marked-down photo they go on to choose.
const down = penalized.find((note) => script.choices.includes(note.filename)) ?? penalized[0];
const notes = [boosts[0], bench, down].filter(Boolean);
const scenes = notes.length === 3 ? script.scenes : script.scenes.filter((scene) => scene.id !== "why");

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
page.on("pageerror", (error) => { throw error; });
await page.goto(pathToFileURL(join(here, "compose.html")).href);
await page.addStyleTag({
  content: `@font-face{font-family:"Schibsted Grotesk Variable";src:url(${font});font-weight:400 900}`,
});
const seconds = await page.evaluate((data) => window.setup(data), {
  ...script, scenes, notes, cap, facts,
  catalog: JSON.parse(readFileSync(join(assets, "catalog.json"), "utf8")),
  qr: readFileSync(join(assets, "qr.svg"), "utf8"),
  assets: pathToFileURL(assets).href,
  capDir: pathToFileURL(capture).href,
});
const info = await page.evaluate(() => window.info());
console.log(info.map((s) => `${s.start.toFixed(1).padStart(6)}  ${s.len.toFixed(1).padStart(5)}s  ${s.id}`).join("\n"));
console.log(`Total ${seconds.toFixed(1)} s`);
if (seconds < 120 || seconds > 180) console.error("WARNING: the ticket asks for 2–3 minutes.");
for (const scene of info) {
  scene.caps.forEach((caption, i) => {
    const shown = (scene.caps[i + 1]?.at ?? scene.len) - caption.at;
    const needed = caption.text.split(/\s+/).length * 0.3 + 0.4;
    if (shown < needed) console.error(`WARNING: "${caption.text}" shows ${shown.toFixed(1)} s, needs ${needed.toFixed(1)} s`);
  });
}

if (args.stills) {
  mkdirSync(args.out, { recursive: true });
  for (const t of args.stills.split(",").map(Number)) {
    await page.evaluate((at) => window.seek(at), t);
    await page.screenshot({ path: join(args.out, `still-${String(t).padStart(5, "0")}.jpg`), type: "jpeg", quality: 85 });
  }
  await browser.close();
  process.exit(0);
}

const ffmpeg = spawn("ffmpeg", [
  "-y", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", String(FPS), "-i", "-",
  // Plain H.264 with a fast start: plays on any laptop, tablet or TV, and loops cleanly.
  "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-profile:v", "high",
  "-vf", "scale=in_range=pc:out_range=tv", "-color_range", "tv", "-movflags", "+faststart", "-g", "60", args.out,
], { stdio: ["pipe", "inherit", "inherit"] });
let last = null;
let key = null;
const total = Math.round(seconds * FPS);
for (let i = 0; i < total; i += 1) {
  const next = await page.evaluate((at) => window.seek(at), i / FPS);
  if (next !== key || !last) {
    last = await page.screenshot({ type: "jpeg", quality: 96 });
    key = next;
  }
  if (!ffmpeg.stdin.write(last)) await new Promise((done) => ffmpeg.stdin.once("drain", done));
  if (i % 300 === 0) console.log(`${i}/${total}`);
}
ffmpeg.stdin.end();
await new Promise((done, fail) => ffmpeg.on("close", (code) => (code ? fail(new Error(`ffmpeg ${code}`)) : done())));
writeFileSync(`${args.out}.captions.json`, JSON.stringify(info, null, 1));
await browser.close();
console.log(args.out);
