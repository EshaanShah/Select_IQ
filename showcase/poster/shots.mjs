// B-18: the five phone screenshots in the poster's user guide, taken from the running app.
//
//   node showcase/poster/shots.mjs --base <server with sample galleries> --capture <dir> --out <private dir>
//
// --capture is a folder written by showcase/video/capture.mjs; its finished cull is reopened for
// the review and export screens. Output contains photographs: keep it outside the repository.
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { chromium } from "@playwright/test";

import { gallery } from "../video/script.mjs";

const args = Object.fromEntries(
  process.argv.slice(2).join(" ").split("--").filter(Boolean).map((part) => part.trim().split(/\s+/)),
);
const base = args.base ?? "http://localhost:8000";
mkdirSync(args.out, { recursive: true });
const browser = await chromium.launch();
const phone = { viewport: { width: 390, height: 690 }, deviceScaleFactor: 4, isMobile: true, hasTouch: true };

async function open(options = {}, project) {
  const context = await browser.newContext({ ...phone, ...options });
  const page = await context.newPage();
  if (project) await page.addInitScript((id) => localStorage.setItem("selectiq.projectId", id), project);
  page.setDefaultTimeout(30_000);
  return page;
}
async function frame(page, locator, offset, name) {
  await locator.evaluate((node, gap) => window.scrollTo({ top: node.getBoundingClientRect().top + scrollY - gap, behavior: "instant" }), offset);
  await page.waitForTimeout(700);
  await page.waitForFunction(() => [...document.images].every((i) => { const b = i.getBoundingClientRect(); return b.bottom < 0 || b.top > innerHeight || (i.complete && i.naturalWidth); }));
  await page.screenshot({ path: join(args.out, `${name}.png`) });
}

// 1–3: a fresh visitor.
const visitor = await open();
await visitor.goto(base);
await visitor.getByRole("button", { name: "Try a sample gallery" }).tap();
await visitor.getByRole("button", { name: new RegExp(gallery) }).waitFor();
await frame(visitor, visitor.locator(".pickers"), 84, "1-import");
await visitor.getByRole("button", { name: new RegExp(gallery) }).tap();
await visitor.waitForURL(/direction/);
await frame(visitor, visitor.locator(".brief-card"), 84, "2-brief");

// 4–5: the finished cull from the video.
const project = readFileSync(join(args.capture, "project.txt"), "utf8").trim();
const done = await open({ storageState: join(args.capture, "visitor.json") }, project);
await done.goto(`${base}/analysis`);
await done.getByText(/^Interpreted by /).waitFor();
await frame(done, done.locator(".photo-notes"), 120, "4b-reasons");
await done.goto(`${base}/review`);
await done.locator(".review-grid").waitFor();
await frame(done, done.locator(".provenance"), 84, "4-review");
await done.locator(".export-row").waitFor();
await frame(done, done.locator(".export-row"), 430, "5-export");

// 3: comparisons, from a second cull that has none yet. Needs a server running offline adapters.
const compare = await open();
await compare.goto(args.offline ?? base);
await compare.getByRole("button", { name: "Try a sample gallery" }).tap();
await compare.getByRole("button", { name: new RegExp(gallery) }).tap();
await compare.waitForURL(/direction/);
await compare.getByRole("button", { name: "Analyze gallery" }).tap();
await compare.getByRole("button", { name: "Start comparisons" }).tap({ timeout: 120_000 });
await compare.getByText("Comparison 1 of 5").waitFor();
await frame(compare, compare.locator(".comparison-grid"), 150, "3-compare");
await browser.close();
