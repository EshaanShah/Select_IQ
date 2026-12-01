import { copyFileSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { demoGallery, demoGalleryRoot } from "./support/demoGallery";

const brief = "Peak action and candid celebration; skip empty frames.";
const realAi = process.env.SELECTIQ_E2E_REAL_AI === "1";
const analysisTimeout = realAi ? 300_000 : 30_000;

type DemoResult = {
  beforeChoices: string[];
  proposed: string[];
  removed: string;
  csvRows: string[][];
};

function proposalGrid(page: Page) {
  return page.getByRole("list", { name: "Proposed photographs" });
}

function selectionCount(page: Page, text: string) {
  return page.getByRole("region", { name: "Your proposal" }).getByText(text);
}

function steps(page: Page) {
  return page.getByRole("list", { name: "Demo steps" });
}

async function uploadGallery(page: Page, files: string[]) {
  await page.goto("/");
  await page.getByLabel("Choose files").setInputFiles(files);
  await page.getByRole("button", { name: "Import selected photographs" }).click();
}

// B-23c (#58): one "Start cull" saves the brief and starts the analysis; when the analysis
// (with the AI reading) finishes, the comparisons open on their own.
async function startCull(page: Page, target: number) {
  await page.getByLabel("Creative brief").fill(brief);
  await page.getByLabel("Target number of photographs").fill(String(target));
  await page.getByRole("button", { name: "Start cull" }).click();
  await expect(page).toHaveURL(/\/analysis$/);
}

async function analysisOpensComparisons(page: Page) {
  await expect(page.getByText("Comparison 1 of 5")).toBeVisible({ timeout: analysisTimeout });
  await expect(page).toHaveURL(/\/compare$/);
  await expect(steps(page).locator("[aria-current=step]")).toContainText("Make 5 A/B choices");
}

// The proposal is made automatically whenever the review opens.
async function proposalOnReview(page: Page, version: number) {
  await expect(page.getByText(`Proposal version ${version}`)).toBeVisible();
  return proposalGrid(page).locator(".filename").allTextContents();
}

async function makeChoices(page: Page) {
  for (let choice = 1; choice <= 5; choice += 1) {
    await expect(page.getByText(`Comparison ${choice} of 5`)).toBeVisible();
    await page.getByRole("button", { name: /^Prefer / }).last().click();
  }
  await expect(page).toHaveURL(/\/review$/);
  await expect(page.getByRole("heading", { name: "Your proposal" })).toBeVisible();
  await expect(steps(page)).toContainText("Done: 5 of 5 choices");
}

async function runDemo(page: Page): Promise<DemoResult> {
  const gallery = demoGallery();
  await uploadGallery(page, gallery.valid);
  await expect(page.getByLabel(`${gallery.valid.length} photos accepted`)).toBeVisible();
  await startCull(page, 5);
  await analysisOpensComparisons(page);

  // Peek at the review before choosing: a proposal from the brief alone (version 1). After
  // the 5 choices, the review remakes it with them (version 2), so the choices must count.
  await page.getByRole("button", { name: /05\s*Review/ }).click();
  const beforeChoices = await proposalOnReview(page, 1);
  await page.getByRole("button", { name: /04\s*Compare/ }).click();
  await makeChoices(page);
  const proposed = await proposalOnReview(page, 2);
  await expect(selectionCount(page, "5 of 5 selected")).toBeVisible();
  await expect(page.getByRole("note")).toContainText("Based on 5 saved choices");

  const removed = proposed[1];
  await proposalGrid(page).getByRole("button", { name: `Remove ${removed}` }).click();
  await expect(selectionCount(page, "4 of 5 selected")).toBeVisible();
  await expect(steps(page).locator("[aria-current=step]")).toContainText("4 of 5 selected");

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Export CSV (4 photos)" }).click(),
  ]);
  const csv = readFileSync((await download.path())!, "utf8");
  const csvRows = csv.trim().split("\n").map((line) => line.split(","));
  return { beforeChoices, proposed, removed, csvRows };
}

test.describe("SelectIQ Alpha guided demo", () => {
  test.skip(realAi, "Offline scenarios run without SELECTIQ_E2E_REAL_AI.");

  test("upload → brief/target → analysis → 5 A/B choices → proposal → remove → export", async ({
    page,
  }) => {
    const gallery = demoGallery();
    const result = await runDemo(page);

    await expect(page.getByRole("note")).toContainText("Test signals, not AI");
    await expect(page.getByRole("note")).not.toContainText("AI-informed proposal");
    expect(result.proposed).not.toEqual(result.beforeChoices);
    await expect(proposalGrid(page).getByRole("listitem")).toHaveCount(5);
    await expect(
      proposalGrid(page).getByRole("listitem", { name: `${result.removed}, removed` }),
    ).toBeVisible();

    const [header, ...rows] = result.csvRows;
    expect(header).toEqual(["photo_id", "original_filename"]);
    expect(rows.map((row) => row[1])).toEqual(result.proposed.filter((name) => name !== result.removed));
    expect(new Set(rows.map((row) => row[0])).size).toBe(4);
    const uploaded = gallery.valid.map((file) => file.split("/").pop());
    for (const [, filename] of rows) expect(uploaded).toContain(filename);

    await page.getByRole("button", { name: /06\s*Export/ }).click();
    await page.getByRole("radio", { name: "5" }).check();
    await page.getByLabel("Optional comments").fill("The proposed collection matched the brief.");
    await page.getByRole("button", { name: "Submit feedback" }).click();
    await expect(page.getByText("Feedback saved.")).toBeVisible();
  });

  test("failure paths explain what went wrong and how to recover", async ({ page }) => {
    const gallery = demoGallery();
    await page.goto("/");
    await page
      .getByLabel("Choose files")
      .setInputFiles([...gallery.valid.slice(0, 10), gallery.corrupt, gallery.unsupported]);
    // Non-JPEG files are skipped in the browser before upload, and named in the notice.
    await expect(page.getByText(/Skipped 1 file that is not JPEG \(notes\.png\)/)).toBeVisible();
    await page.getByRole("button", { name: "Import selected photographs" }).click();
    await expect(page.getByLabel("10 photos accepted")).toBeVisible();
    const attention = page.getByRole("region", { name: "Files that need attention" });
    await expect(attention).toContainText("corrupt.jpg");
    await expect(attention).toContainText("could not be decoded");

    await page.getByLabel("Creative brief").fill(brief);
    await page.getByLabel("Target number of photographs").fill("50");
    await page.getByRole("button", { name: "Start cull" }).click();
    await expect(page.getByRole("alert")).toContainText("cannot exceed the 10 accepted photos");
    await expect(page).toHaveURL(/\/direction$/);

    await startCull(page, 3);
    await analysisOpensComparisons(page);
    await page.route("**/recommendations", (route) => route.abort("connectionrefused"));
    await page.getByRole("button", { name: /05\s*Review/ }).click();
    await expect(page.getByRole("alert")).toContainText("cannot reach its local API");

    await page.unroute("**/recommendations");
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(selectionCount(page, "3 of 3 selected")).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("the seeded demo is reproducible across fresh projects", async ({ browser }) => {
    const runs: DemoResult[] = [];
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const context = await browser.newContext({ acceptDownloads: true });
      runs.push(await runDemo(await context.newPage()));
      await context.close();
    }
    const [first, second] = runs;
    expect(second.beforeChoices).toEqual(first.beforeChoices);
    expect(second.proposed).toEqual(first.proposed);
    expect(second.csvRows.map((row) => row[1])).toEqual(first.csvRows.map((row) => row[1]));
    expect(second.csvRows[1][0]).not.toEqual(first.csvRows[1][0]);
  });

  test("folder upload imports the JPEGs inside, including subfolders", async ({ page }) => {
    await page.goto("/");
    // The demo folder holds 18 JPEGs plus invalid/corrupt.jpg and invalid/notes.png.
    await page.getByLabel("Choose folder").setInputFiles(demoGalleryRoot);
    await expect(page.getByText("19 files selected")).toBeVisible();
    await expect(page.getByText(/Skipped 1 file that is not JPEG \(notes\.png\)/)).toBeVisible();

    await page.getByRole("button", { name: "Import selected photographs" }).click();

    await expect(page.getByLabel("18 photos accepted")).toBeVisible();
    await expect(page.getByRole("region", { name: "Files that need attention" })).toContainText(
      "corrupt.jpg",
    );
  });

  test("Choose files picks files and Choose folder picks folders, even after navigating", async ({
    page,
  }) => {
    const modes = () =>
      page.evaluate(() => ({
        files: (document.querySelector('input[aria-label="Choose files"]') as HTMLInputElement).webkitdirectory,
        folder: (document.querySelector('input[aria-label="Choose folder"]') as HTMLInputElement).webkitdirectory,
      }));
    await page.goto("/");
    expect(await modes()).toEqual({ files: false, folder: true });

    await page.getByLabel("Choose files").setInputFiles(demoGallery().valid.slice(0, 10));
    await page.getByRole("button", { name: "Import selected photographs" }).click();
    await expect(page.getByLabel("10 photos accepted")).toBeVisible();
    await page.getByRole("button", { name: /01\s*Gallery/ }).click();
    expect(await modes()).toEqual({ files: false, folder: true });

    await page.reload();
    await page.getByRole("button", { name: /01\s*Gallery/ }).click();
    expect(await modes()).toEqual({ files: false, folder: true });
  });

  test("an oversized folder is trimmed to 30 before upload", async ({ page }) => {
    const folder = mkdtempSync(join(tmpdir(), "selectiq-e2e-large-"));
    const sources = demoGallery().valid;
    for (let index = 0; index < 40; index += 1) {
      copyFileSync(sources[index % sources.length], join(folder, `shot-${String(index).padStart(2, "0")}.jpg`));
    }
    writeFileSync(join(folder, ".DS_Store"), "");

    await page.goto("/");
    await page.getByLabel("Choose folder").setInputFiles(folder);

    await expect(page.getByText("30 files selected")).toBeVisible();
    await expect(page.getByText(/10 were left out/)).toBeVisible();
    await page.getByRole("button", { name: "Import selected photographs" }).click();
    await expect(page.getByLabel("30 photos accepted")).toBeVisible();
    await expect(page.getByRole("region", { name: "Files that need attention" })).toHaveCount(0);
  });

  test("small galleries and keep-everything targets are explained, and previews close with Escape", async ({
    page,
  }) => {
    const gallery = demoGallery();
    await uploadGallery(page, gallery.valid.slice(0, 9));
    await expect(page.getByLabel("9 photos accepted")).toBeVisible();
    await expect(page.getByText(/Add at least 1 more photograph to continue/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Start cull" })).toBeDisabled();

    const opener = page.getByRole("button", { name: /^Open / }).first();
    await opener.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(opener).toBeFocused();

    await page.getByRole("button", { name: /01\s*Gallery/ }).click();
    await page.getByLabel("Choose files").setInputFiles(gallery.valid.slice(9, 10));
    await page.getByRole("button", { name: "Import selected photographs" }).click();
    await expect(page.getByLabel("10 photos accepted")).toBeVisible();

    await page.getByLabel("Creative brief").fill(brief);
    await page.getByLabel("Target number of photographs").fill("10");
    await page.getByRole("button", { name: "Start cull" }).click();
    await expect(page.getByRole("alert")).toContainText("smaller than the 10 accepted photos");
    await startCull(page, 9);
  });
});

test.describe("SelectIQ Alpha with real OpenCLIP and Groq", () => {
  test.skip(!realAi, "Set SELECTIQ_E2E_REAL_AI=1 and GROQ_API_KEY to run against real models.");
  test.setTimeout(600_000);

  test("produces an AI-informed proposal from real models", async ({ page }) => {
    await runDemo(page);
    await expect(page.getByRole("note")).toContainText("AI-informed proposal");
    await expect(page.getByRole("note")).toContainText("ViT-B-32");
    await expect(page.getByRole("note")).toContainText("groq");
  });
});
