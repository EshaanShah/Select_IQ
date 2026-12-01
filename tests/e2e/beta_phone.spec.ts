// B-11: the whole cull on phone-sized screens (Pixel 7 in Chromium, iPhone 13 in WebKit).
import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { analyze, generate, importPhotos, saveBrief, setGroq } from "./support/betaGallery";

async function expectFitsTheScreen(page: Page) {
  // Compare with the device's width: a phone's own layout width can grow to fit wide content.
  const content = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(content, `${page.url()} scrolls sideways`).toBeLessThanOrEqual(page.viewportSize()!.width);
}

async function expectTappable(page: Page, name: string | RegExp) {
  const box = await page.getByRole("button", { name }).first().boundingBox();
  expect(box, `${name} is not on screen`).not.toBeNull();
  expect(box!.height, `${name} is too small to tap`).toBeGreaterThanOrEqual(44);
}

test.describe("Beta on a phone @beta", () => {
  test.beforeEach(async ({ request }) => setGroq(request, "ok"));

  test("a full cull works by touch, without sideways scrolling or tiny buttons", async ({
    page,
  }) => {
    await page.goto("/");
    await expectFitsTheScreen(page);
    await expectTappable(page, "Import selected photographs");
    await importPhotos(page, 12);
    await expectFitsTheScreen(page);
    await expectTappable(page, "Save brief and target");
    await saveBrief(page, 4);
    await expectTappable(page, "Analyze gallery");
    await analyze(page);
    await expect(page.getByText(/^Interpreted by /)).toBeVisible({ timeout: 40_000 });
    await expectFitsTheScreen(page);

    await page.getByRole("button", { name: "Start comparisons" }).tap();
    for (let choice = 1; choice <= 5; choice += 1) {
      await expect(page.getByText(`Comparison ${choice} of 5`)).toBeVisible();
      await expectFitsTheScreen(page);
      await expectTappable(page, /^Prefer /);
      await page.getByRole("button", { name: /^Prefer / }).first().tap();
    }
    await expect(page).toHaveURL(/\/review$/);
    await generate(page, 4);
    await expectFitsTheScreen(page);
    await expectTappable(page, /^Export CSV/);

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Export CSV (4 photos)" }).tap(),
    ]);
    const rows = readFileSync((await download.path())!, "utf8").trim().split("\n");
    expect(rows).toHaveLength(5);

    await page.getByRole("button", { name: /06\s*Export/ }).tap();
    await expectFitsTheScreen(page);
  });
});
