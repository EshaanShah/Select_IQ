// B-18: build the showcase poster (PDF + previews) from content.json, facts.json and a capture.
//
//   node showcase/poster/build.mjs --capture <dir> --assets <dir> --shots <dir> --out <dir>
//
// Writes Arch E (36×48 in) and Arch D (24×36 in) PDFs, PNG previews, a grayscale check, and a
// preview with every photograph blurred (safe to share in a pull request).
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { chromium } from "@playwright/test";

import { brief, gallery, target } from "../video/script.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const args = Object.fromEntries(
  process.argv.slice(2).join(" ").split("--").filter(Boolean).map((part) => part.trim().split(/\s+/)),
);
const json = (path) => JSON.parse(readFileSync(path, "utf8"));
const url = (path) => pathToFileURL(resolve(path)).href;
const c = json(args.content ?? join(here, "content.json"));
const facts = json(join(here, "..", "facts.json"));
const cap = json(join(args.capture, "clips.json"));
const folder = "lethal-shooter";
const catalog = json(join(args.assets, "catalog.json"))[folder];
const kept = new Set(cap.proposal);
if (kept.size !== target) throw new Error(`The capture's proposal has ${kept.size} photos, not ${target}.`);
const esc = (text) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;");

// A hand-drawn loop, different for every kept frame but the same on every build.
function circle(seed) {
  let s = seed * 9301 + 49297;
  const random = () => ((s = (s * 9301 + 49297) % 233280) / 233280) - 0.5;
  const points = [];
  const turns = 1.12;
  const start = -2.2 + random() * 0.5;
  for (let i = 0; i <= 26; i += 1) {
    const angle = start + (i / 26) * Math.PI * 2 * turns;
    const drift = 1 + (i / 26 - 0.5) * 0.05 + random() * 0.018;
    points.push([100 + Math.cos(angle) * 91 * drift, 150 + Math.sin(angle) * 141 * drift]);
  }
  let d = `M${points[0].map((n) => n.toFixed(1))}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const [a, b, e, f] = [points[Math.max(i - 1, 0)], points[i], points[i + 1], points[Math.min(i + 2, points.length - 1)]];
    const c1 = [b[0] + (e[0] - a[0]) / 6, b[1] + (e[1] - a[1]) / 6];
    const c2 = [e[0] - (f[0] - b[0]) / 6, e[1] - (f[1] - b[1]) / 6];
    d += `C${c1.map((n) => n.toFixed(1))} ${c2.map((n) => n.toFixed(1))} ${e.map((n) => n.toFixed(1))}`;
  }
  return `<svg viewBox="0 0 200 300" preserveAspectRatio="none"><path d="${d}" fill="none" stroke="#b899ff" stroke-width="7" stroke-linecap="round" vector-effect="non-scaling-stroke" style="stroke-width:.085in"/></svg>`;
}

const burst = catalog.filter((name) => name >= "DSC02687.JPG" && name <= "DSC02699.JPG");
const frames = catalog.map((name, i) =>
  `<div class="f${kept.has(name) ? " keep" : ""}"><img src="${url(join(args.assets, "print", folder, name))}" alt=""><span>${i + 1}</span>${kept.has(name) ? circle(i + 3) : ""}</div>`);
const note = (big, small) => `<div class="f note"><div><b>${big}</b>${small}</div></div>`;
// 40 frames and 2 notes fill 3 rows of 14.
const sheet = [...frames, note(catalog.length, "photos in"), note(target, "out, circled")].join("");

const t = facts.tests;
const levels = [["Unit", t.unit, "#0b0f16"], ["Contract", t.contract, "#4a3a7c"], ["Integration", t.integration, "#6a35e0"], ["Frontend", t.frontend, "#a888f2"], ["End-to-end", t.e2e, "#0b7d6c"]];
const total = levels.reduce((sum, level) => sum + level[1], 0);

function benchmark() {
  const b = c.benchmark;
  if (b.systems.length === 0) {
    console.error("WARNING: benchmark.systems is empty. The assignment requires results for the app versus the competition (B-17, #46).");
    const i = b.interim;
    return `<h2>Benchmark: speed and scale</h2><table><tr><th>Photos</th><th>Local embedding</th><th>Groq requests</th></tr>${i.rows.map((r) => `<tr>${r.map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</table>
      <p>${esc(i.live)}</p><p>${esc(i.load)}</p><p class="fine">${esc(i.note)}</p>`;
  }
  if (!b.description || !b.note) throw new Error("benchmark.description (how it was run) and benchmark.note (limits) are required with results.");
  const best = Math.max(...b.systems.map((s) => s.precision)) || 1;
  return `<h2>Benchmark vs the competition</h2><p class="desc">${esc(b.description)}</p>
    <div class="hb th"><span></span><span>Match</span><span></span><span>Near-dupes</span><span>Minutes</span></div>
    ${b.systems.map((s) => `<div class="hb${/selectiq/i.test(s.name) ? " us" : ""}"><span>${esc(s.name)}</span><span><i style="width:${(s.precision / best) * 100}%"></i></span><span>${Math.round(s.precision * 100)}%</span><span>${s.duplicates}</span><span>${s.minutes}</span></div>`).join("")}
    <p class="fine">${esc(b.metrics)} ${esc(b.note)}</p>`;
}

const dl = (items) => `<dl>${items.map(([term, text]) => `<dt>${esc(term)}:</dt> <dd>${esc(text)}</dd>`).join("")}</dl>`;

const html = (height, frameHeight, shotHeight) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>SelectIQ poster</title><style>
@font-face{font-family:"Schibsted Grotesk";src:url(${url(join(here, "../../frontend/node_modules/@fontsource-variable/schibsted-grotesk/files/schibsted-grotesk-latin-wght-normal.woff2"))});font-weight:400 900}
@page{size:36in ${height}in;margin:0}:root{--H:${height}in;--fh:${frameHeight}in;--sh:${shotHeight}in}
${readFileSync(join(here, "poster.css"), "utf8")}</style></head><body><main class="poster">
<header class="head"><div>
  <div class="name">SelectIQ</div>
  <h1>${esc(c.title)}</h1>
  <p class="tag">${esc(c.tagline)}</p>
  <div class="team"><h4>Team</h4>${c.team.map((p) => `<span><b>${esc(p.name)}</b>${esc(p.role)}</span>`).join("")}</div></div>
  <div class="try"><b>Try it now</b>${readFileSync(join(args.assets, "qr.svg"), "utf8").replace(/width="(\d+)" height="(\d+)"/, 'viewBox="0 0 $1 $2"')}
    <p>Scan, then tap <strong>Visit Site</strong></p><p class="url">${facts.url.replace("https://", "")}</p>
    <div class="repo">Code on GitHub<strong>${facts.repo}</strong></div></div>
</header>
<section class="sheet"><div class="edge top"><span><b>${gallery}</b> sample gallery, ${catalog.length} frames. ${burst.length} are the same dunk.</span><span>A real cull, made with SelectIQ</span></div>
  <div class="frames">${sheet}</div>
  <div class="edge bottom"><span>The brief: <q>${esc(brief)}</q></span></div></section>
<section><h2>Try these five features</h2><div class="guide">${c.guide.map((g, i) => `<div class="step"><div class="shot"><img src="${url(join(args.shots, `${g.shot}.png`))}" alt=""${g.y ? ` style="--y:${g.y}"` : ""}></div><h3><i>${i + 1}</i>${esc(g.title)}</h3><p>${esc(g.text)}</p></div>`).join("")}</div></section>
<section class="low"><div class="moat"><h2>Competitive moat</h2><ul>${c.moat.map((m) => `<li><h3>${esc(m.title)}</h3><p>${esc(m.text)}</p></li>`).join("")}</ul></div>
  <div class="arch"><h2>Architecture</h2>${readFileSync(join(here, "architecture.svg"), "utf8")}</div></section>
<section class="low3"><div><h2>Test suite scorecard</h2>
    <div class="total"><div><b>${total}</b><span>automated tests, all passing</span></div><div><b>${t.coverage}%</b><span>of lines covered, backend${t.frontendCoverage === t.coverage ? " and frontend" : ` (frontend ${t.frontendCoverage}%)`}</span></div></div>
    <div class="bars">${levels.map((l) => `<i style="flex:${l[1]};background:${l[2]}"></i>`).join("")}</div>
    <div class="legend">${levels.map((l) => `<span><b>${l[1]}</b><i style="background:${l[2]}"></i>${l[0]}</span>`).join("")}</div>
    <h4>Authorship: who wrote them, how we checked</h4><p class="auth">${esc(c.authorship)}</p><ul class="ticks">${c.checks.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
  <div class="bench">${benchmark()}</div>
  <div class="tools"><h2>AI tooling</h2><h4>Models in the product</h4>${dl(c.tools.models)}<h4>Agents that built it</h4>${dl(c.tools.agents)}<h4>Skills they used</h4>${dl(c.tools.skills)}</div></section>
</main></body></html>`;

mkdirSync(args.out, { recursive: true });
const browser = await chromium.launch();
const sizes = [
  { name: "SelectIQ-poster-ArchE-36x48in", height: 48, frame: 2.25, shot: 6.45, print: [36, 48] },
  { name: "SelectIQ-poster-ArchD-24x36in", height: 54, frame: 3.3, shot: 8.8, print: [24, 36] },
];
for (const size of sizes) {
  const source = join(args.out, `${size.name}.html`);
  writeFileSync(source, html(size.height, size.frame, size.shot));
  const page = await browser.newPage({ viewport: { width: 36 * 96, height: size.height * 96 }, deviceScaleFactor: 1 });
  await page.goto(url(source), { waitUntil: "networkidle" });
  await page.evaluate(() => document.fonts.ready);
  const fit = await page.evaluate(() => {
    const poster = document.querySelector(".poster");
    const kids = [...poster.children].map((node) => node.getBoundingClientRect());
    const wide = [...poster.querySelectorAll("h1,h2,h3,p,li,td,th,dt,dd,span,b,strong,.shot,.f,svg")].filter((node) => {
      const box = node.getBoundingClientRect();
      return !node.closest(".sheet") && (box.right > 35 * 96 + 1 || box.left < 96 - 10);
    }).map((node) => node.outerHTML.slice(0, 90));
    return { gaps: kids.slice(1).map((box, i) => ((box.top - kids[i].bottom) / 96).toFixed(2)), bottom: (kids.at(-1).bottom / 96).toFixed(2), overflow: ((poster.scrollHeight - poster.clientHeight) / 96).toFixed(2), wide };
  });
  console.log(size.name, JSON.stringify(fit));
  if (Number(fit.overflow) > 0 || Number(fit.gaps[0]) < 0.35 || fit.wide.length) { console.error("  DOES NOT FIT"); process.exitCode = 1; }
  await page.screenshot({ path: join(args.out, `${size.name}.png`) });
  // Arch D is the same 36-inch design with taller pictures, printed at two thirds. The zoom and the
  // page size go in the CSS: Chromium's own `scale` option shrinks a page with an @page size twice.
  const shrink = await page.addStyleTag({ content: `@page{size:${size.print[0]}in ${size.print[1]}in}.poster{zoom:${size.print[0] / 36}}` });
  await page.pdf({ path: join(args.out, `${size.name}.pdf`), printBackground: true, preferCSSPageSize: true, pageRanges: "1" });
  await shrink.evaluate((node) => node.remove());
  if (size.height === 48) {
    await page.addStyleTag({ content: "html{filter:grayscale(1)}" });
    await page.screenshot({ path: join(args.out, "check-grayscale.png") });
    await page.addStyleTag({ content: "html{filter:none}.f img{filter:grayscale(1) blur(14px) brightness(.6)!important}.f.keep img{filter:blur(14px)!important}.f{overflow:hidden}.f.keep{overflow:visible}.shot img{filter:blur(16px)}" });
    await page.screenshot({ path: join(args.out, "preview-photos-blurred.jpg"), type: "jpeg", quality: 70 });
  }
  await page.close();
}
await browser.close();
