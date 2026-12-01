// B-20: record the real app doing a real cull, one frame at a time.
//
// Drives a running SelectIQ server in Chromium and writes JPEG frames plus clips.json (which frame
// shows for how long, where the camera should look, and how much real time passed while waiting).
// Frame-by-frame capture keeps text crisp and motion smooth, whatever the laptop's speed.
//
//   node showcase/video/capture.mjs --base http://localhost:8000 --out <private folder>
//
// --phase 1 stops after the AI has read the gallery, and --phase 2 continues that same cull, so the
// choices and everything after them can be re-recorded without calling Groq again.
//
// The output contains photographs. Keep it outside the repository.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { chromium } from "@playwright/test";

import { brief, choices, gallery, target } from "./script.mjs";

const args = Object.fromEntries(
  process.argv.slice(2).join(" ").split("--").filter(Boolean).map((part) => part.trim().split(/\s+/)),
);
const base = args.base ?? "http://localhost:8000";
const out = args.out;
if (!out) throw new Error("Pass --out <folder outside the repository>.");

const FPS = 30;
const viewport = { width: 1280, height: 640 };
const phase = args.phase ?? "all";
const first = phase !== "2";
const second = phase !== "1";
const earlier = first ? null : JSON.parse(readFileSync(join(out, "clips.json"), "utf8"));
if (first) rmSync(out, { recursive: true, force: true });
else rmSync(join(out, "frames-2"), { recursive: true, force: true });
const frameDir = first ? "frames" : "frames-2";
mkdirSync(join(out, frameDir), { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({ viewport, deviceScaleFactor: 2, acceptDownloads: true,
  ...(first ? {} : { storageState: join(out, "visitor.json") }) });
const page = await context.newPage();
page.setDefaultTimeout(60_000);
await page.addInitScript(() => {
  // Scrolling is animated by the recorder, so the page must never animate it too.
  const scrollTo = window.scrollTo.bind(window);
  window.scrollTo = (x, y) =>
    typeof x === "object" ? scrollTo({ ...x, behavior: "instant" }) : scrollTo({ left: x, top: y, behavior: "instant" });
  document.addEventListener("DOMContentLoaded", () => {
    const style = document.createElement("style");
    style.textContent = `html { scroll-behavior: auto !important; }
      ::-webkit-scrollbar { display: none; }
      #rec-cursor { position: fixed; z-index: 99999; left: 0; top: 0; width: 26px; height: 26px; pointer-events: none;
        filter: drop-shadow(0 2px 4px rgb(0 0 0 / 60%)); }
      #rec-ring { position: fixed; z-index: 99998; left: 0; top: 0; width: 44px; height: 44px; margin: -22px; border-radius: 50%;
        border: 3px solid #c9b5ff; opacity: 0; pointer-events: none; }`;
    document.head.append(style);
    const cursor = document.createElement("div");
    cursor.id = "rec-cursor";
    cursor.innerHTML = `<svg viewBox="0 0 24 24" width="26" height="26"><path d="M4 2l15 11.5-6.6 1.1 3.9 7-3 1.6-3.8-7.1L4 20.5z" fill="#fff" stroke="#070a0f" stroke-width="1.4"/></svg>`;
    const ring = document.createElement("div");
    ring.id = "rec-ring";
    document.body.append(ring, cursor);
  });
});

const secondPhase = new Set(["compare", "proposal", "export"]);
const clips = earlier ? earlier.clips.filter((item) => !secondPhase.has(item.name)) : [];
let clip;
let frameNumber = 0;
let mouse = { x: 900, y: 420 };

async function placeCursor(ring = 0) {
  await page.evaluate(([x, y, r]) => {
    document.getElementById("rec-cursor").style.transform = `translate(${x - 4}px, ${y - 2}px)`;
    const node = document.getElementById("rec-ring");
    node.style.transform = `translate(${x}px, ${y}px) scale(${0.5 + r})`;
    node.style.opacity = r === 0 ? "0" : String(1 - r);
  }, [mouse.x, mouse.y, ring]);
}

/** A named moment that captions and scenes can refer to. */
function mark(name) {
  clip.marks[name] = clip.frames.reduce((n, f) => n + f.repeat, 0) / FPS;
}

async function shoot(repeat = 1, extra = {}) {
  const file = `${frameDir}/${String(frameNumber++).padStart(5, "0")}.jpg`;
  await page.screenshot({ path: join(out, file), type: "jpeg", quality: 90, animations: "allow", caret: "initial" });
  clip.frames.push({ file, repeat, ...extra });
}

const ease = (t) => (t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2);
const hold = (seconds) => shoot(Math.round(seconds * FPS));

async function animate(seconds, step) {
  const count = Math.max(2, Math.round(seconds * FPS));
  for (let i = 1; i <= count; i += 1) {
    await step(ease(i / count));
    await shoot();
  }
}

async function boxOf(locator) {
  const box = await locator.boundingBox();
  if (!box) throw new Error(`Not on screen: ${locator}`);
  return box;
}

async function moveTo(locator, seconds = 0.6) {
  const box = await boxOf(locator);
  const from = { ...mouse };
  const to = { x: box.x + box.width / 2, y: box.y + Math.min(box.height / 2, 300) };
  await animate(seconds, async (t) => {
    mouse = { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t };
    await page.mouse.move(mouse.x, mouse.y);
    await placeCursor();
  });
}

async function click(locator, seconds = 0.6) {
  await moveTo(locator, seconds);
  for (const ring of [0.15, 0.35, 0.55]) { await placeCursor(ring); await shoot(); }
  await locator.click();
  for (const ring of [0.7, 0.85, 0.95]) { await placeCursor(ring); await shoot(); }
  await placeCursor();
}

/** Scroll until the element's top sits `offset` px below the top (under the sticky bar). */
async function scrollTo(locator, seconds = 0.9, offset = 84) {
  const from = await page.evaluate(() => window.scrollY);
  const box = await boxOf(locator);
  const limit = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  const to = Math.max(0, Math.min(limit, from + box.y - offset));
  if (Math.abs(to - from) < 4) return;
  await animate(seconds, (t) => page.evaluate((y) => window.scrollTo(0, y), from + (to - from) * t));
}

async function scrollBy(pixels, seconds) {
  const from = await page.evaluate(() => window.scrollY);
  await animate(seconds, (t) => page.evaluate((y) => window.scrollTo(0, y), from + pixels * t));
}

/** Where the camera looks from here on: an element, or null for the whole window. */
async function look(locator) {
  clip.camera.push({ frame: clip.frames.reduce((n, f) => n + f.repeat, 0), box: locator ? await boxOf(locator) : null });
}

/** Frames while something really takes time; compose.mjs plays them back in `seconds`, labeled
 *  "Sped up". Waits for Groq's rate limit are cut, and the label then says so. */
async function timelapse(seconds, done) {
  const started = Date.now();
  const shots = [];
  let waited = false;
  for (;;) {
    if (await page.getByText(/Waiting for Groq's rate limit/).count()) {
      waited = true;
      if (await done()) break;
      await page.waitForTimeout(1000);
      continue;
    }
    const file = `${frameDir}/${String(frameNumber++).padStart(5, "0")}.jpg`;
    await page.screenshot({ path: join(out, file), type: "jpeg", quality: 90 });
    shots.push({ file, real: (Date.now() - started) / 1000 });
    if (await done()) break;
    await page.waitForTimeout(Math.max(120, (Date.now() - started) / 60));
  }
  // Spread the output over the states that differ, so a long identical wait doesn't dominate.
  const frames = Math.round(seconds * FPS);
  for (let i = 0; i < shots.length; i += 1) {
    const start = Math.round((i / shots.length) * frames);
    const end = Math.round(((i + 1) / shots.length) * frames);
    if (end > start) clip.frames.push({ file: shots[i].file, repeat: end - start, real: shots[i].real, waited });
  }
}

async function record(name, run) {
  clip = { name, frames: [], camera: [], marks: {} };
  clips.push(clip);
  await placeCursor();
  await run();
  const seconds = clip.frames.reduce((n, f) => n + f.repeat, 0) / FPS;
  console.log(`${name}: ${seconds.toFixed(1)} s`);
  writeFileSync(join(out, "clips.json"), JSON.stringify({ fps: FPS, viewport, clips, notes, proposal, export: exported }, null, 1));
}

const button = (name) => page.getByRole("button", { name });
const imagesLoaded = () =>
  page.waitForFunction(() =>
    [...document.images].every((image) => {
      const box = image.getBoundingClientRect();
      return box.bottom < 0 || box.top > innerHeight || (image.complete && image.naturalWidth > 0);
    }),
  );
let exported = null;
let notes = earlier?.notes ?? [];
let proposal = [];

await page.goto(first ? base : `${base}/analysis`);
await page.evaluate(() => document.fonts.ready);

if (first) {
await record("import", async () => {
  await hold(1.6);
  await scrollTo(page.locator(".pickers"), 1.1, 130);
  await hold(0.5);
  await click(button("Try a sample gallery"), 0.7);
  await page.getByRole("button", { name: new RegExp(gallery) }).waitFor();
  await hold(1.4);
  await click(page.getByRole("button", { name: new RegExp(gallery) }), 0.7);
  await page.waitForURL(/direction/);
  mark("imported");
  await page.waitForTimeout(2500);
  await imagesLoaded();
  await hold(0.9);
  await scrollTo(page.locator(".visual-rail"), 1.0);
  await imagesLoaded();
  await hold(0.5);
  await scrollBy(620, 1.8);
  await imagesLoaded();
  await hold(0.6);
});

await record("brief", async () => {
  const field = page.getByLabel("Creative brief");
  await scrollTo(page.locator(".brief-card"), 0.8);
  await imagesLoaded();
  await click(field, 0.5);
  await field.fill("");
  await hold(0.3);
  await look(page.locator(".brief-card"));
  for (let i = 0; i < brief.length; i += 2) {
    await page.keyboard.type(brief.slice(i, i + 2));
    await shoot(i % 6 === 0 ? 2 : 1);
  }
  await hold(0.8);
  mark("target");
  const count = page.getByLabel("Target number of photographs");
  await click(count, 0.5);
  await count.fill("");
  await hold(0.3);
  await page.keyboard.type(String(target));
  await hold(0.9);
  await click(button("Save brief and target"), 0.5);
  await page.getByText("Brief and target saved.").waitFor();
  await hold(1.4);
  await look(null);
  await hold(0.3);
});

await record("analyze", async () => {
  await scrollTo(page.locator(".analysis-card"), 0.8, 200);
  await hold(0.4);
  await click(button("Analyze gallery"), 0.6);
  await page.waitForURL(/analysis/);
  await page.evaluate(() => window.scrollTo(0, 0));
  const panel = page.locator(".analysis-card").first();
  await scrollTo(panel, 0.7, 110);
  await look(panel);
  // Local embeddings, until the Groq panel appears.
  await timelapse(5, async () => (await page.locator(".interpretation-card").count()) > 0);
  await scrollTo(page.locator(".interpretation-card"), 0.6, 110);
  mark("groq");
  await look(page.locator(".interpretation-card"));
  await timelapse(8, async () =>
    (await page.getByText(/^Interpreted by /).count()) > 0 ||
    (await page.locator(".interpretation-card [role=alert]").count()) > 0,
  );
  if (await page.locator(".interpretation-card [role=alert]").count()) {
    throw new Error(`The AI review did not complete: ${await page.locator(".interpretation-card [role=alert]").innerText()}`);
  }
});

await record("reading", async () => {
  await look(null);
  await page.locator("#rec-cursor").evaluate((node) => { node.style.opacity = "0"; });
  await scrollTo(page.locator(".interpretation-card"), 0.6, 84);
  await hold(5.6);
  const list = page.locator(".photo-notes");
  if (await list.count()) {
    notes = await list.locator("li").evaluateAll((items) =>
      items.map((item) => ({
        effect: item.children[0].textContent,
        filename: item.children[1].textContent,
        reason: item.children[2].textContent,
      })),
    );
    mark("notes");
    await scrollTo(list, 1.0, 130);
    await hold(5.0);
  }
  mark("ranking");
  await scrollTo(page.locator(".ranking"), 1.0, 130);
  await hold(5.0);
});

await context.storageState({ path: join(out, "visitor.json") });
writeFileSync(join(out, "project.txt"), await page.evaluate(() => localStorage.getItem("selectiq.projectId")));
}

if (second) {
await record("compare", async () => {
  await page.locator("#rec-cursor").evaluate((node) => { node.style.opacity = "1"; });
  await scrollTo(button("Start comparisons"), 0.8, 420);
  await click(button("Start comparisons"), 0.5);
  await page.getByText("Comparison 1 of 5").waitFor();
  await imagesLoaded();
  await page.evaluate(() => window.scrollTo(0, 0));
  await scrollTo(page.locator(".comparison-grid"), 0.7, 112);
  for (let n = 1; n <= 5; n += 1) {
    await page.getByText(`Comparison ${n} of 5`).waitFor();
    await page.waitForFunction(() => [...document.querySelectorAll(".comparison-grid img")].every((i) => i.complete && i.naturalWidth));
    await scrollTo(page.locator(".comparison-grid"), 0.2, 112);
    if (n === 3) mark("third");
    await hold(n === 1 ? 3.2 : 1.7);
    const names = await button(/^Prefer /).allInnerTexts();
    const pick = names.findIndex((name) => choices.some((choice) => name.endsWith(` ${choice}`)));
    await click(button(/^Prefer /).nth(Math.max(pick, 0)), 0.55);
  }
  await page.waitForURL(/review/);
});

await record("proposal", async () => {
  await page.evaluate(() => window.scrollTo(0, 0));
  await hold(0.8);
  await scrollTo(page.locator(".proposal"), 0.8);
  await click(button("Generate proposal"), 0.6);
  await page.getByText(/Proposal version/).waitFor();
  await page.waitForTimeout(1200);
  await imagesLoaded();
  mark("proposed");
  await scrollTo(page.locator(".provenance"), 0.7, 96);
  await look(page.locator(".provenance"));
  await hold(3.4);
  await look(null);
  await hold(0.6);
  await page.locator(".review-grid img").evaluateAll((images) => images.forEach((image) => { image.loading = "eager"; }));
  await page.waitForTimeout(800);
  proposal = await page.locator(".review-grid .filename").allTextContents();
  mark("grid");
  await scrollTo(page.locator(".review-grid"), 0.9, 84);
  await hold(2.2);
  await scrollBy(330, 1.1);
  await hold(2.6);
});

await record("export", async () => {
  const grid = page.getByRole("list", { name: "Proposed photographs" });
  await scrollTo(page.locator(".review-grid"), 0.6, 120);
  await click(grid.locator(".card-action").nth(3), 0.6);
  await page.getByText(`${target - 1} of ${target} selected`).last().waitFor();
  await hold(1.6);
  await click(grid.locator(".card-action.restore"), 0.5);
  await page.getByText(`${target} of ${target} selected`).last().waitFor();
  await hold(1.2);
  mark("export");
  const save = button(/^Export CSV/);
  await scrollTo(save, 0.8, 420);
  const waiting = page.waitForEvent("download");
  await click(save, 0.5);
  const download = await waiting;
  const { readFileSync } = await import("node:fs");
  exported = { name: download.suggestedFilename(), csv: readFileSync(await download.path(), "utf8") };
  await page.getByText(/^Saved /).waitFor();
  await hold(2.8);
});

}
await browser.close();
console.log(`${frameNumber} frames in ${out}`);
