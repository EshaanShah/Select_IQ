import { readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const betaGalleryRoot = join(tmpdir(), "selectiq-e2e-beta-gallery");
/** More than the suite's 100-photo limit, so trimming and uncached photos can be tested. */
export const betaGallerySize = 120;
export const betaBrief = "Peak action and candid celebration; skip empty frames.";

const groqControl = "http://localhost:8765/__e2e__/groq";

export type GroqMode = "ok" | "down" | "invalid_batch" | "rate_limit" | "slow_encoder";
export type GroqCall = {
  kind: "brief_screening" | "brief_rubric" | "batch_review" | "brief_interpretation";
  photos: number;
  images: number;
  batch: number | null;
};

export function betaPhotos(count: number, skip = 0): string[] {
  return readdirSync(betaGalleryRoot)
    .filter((name) => name.endsWith(".jpg"))
    .sort()
    .slice(skip, skip + count)
    .map((name) => join(betaGalleryRoot, name));
}

/** Choose how the mocked Groq behaves, and forget the calls it has received. */
export async function setGroq(request: APIRequestContext, mode: GroqMode) {
  expect((await request.post(groqControl, { data: { mode } })).ok()).toBe(true);
}

/** Every request SelectIQ has sent to the mocked Groq since the last setGroq. */
export async function groqCalls(request: APIRequestContext): Promise<GroqCall[]> {
  return (await request.get(groqControl)).json();
}

/** The calls that read photographs: everything except brief screening. */
export async function photoCalls(request: APIRequestContext): Promise<GroqCall[]> {
  return (await groqCalls(request)).filter((call) => call.kind !== "brief_screening");
}

export async function importPhotos(page: Page, count: number, skip = 0) {
  await page.goto("/");
  await page.getByLabel("Choose files").setInputFiles(betaPhotos(count, skip));
  await page.getByRole("button", { name: "Import selected photographs" }).click();
  await expect(page.getByLabel(`${count} photos accepted`)).toBeVisible({ timeout: 30_000 });
}

export async function fillBrief(page: Page, brief: string, target: number) {
  await page.getByLabel("Creative brief").fill(brief);
  await page.getByLabel("Target number of photographs").fill(String(target));
  await page.getByRole("button", { name: "Save brief and target" }).click();
}

export async function saveBrief(page: Page, target: number) {
  await fillBrief(page, betaBrief, target);
  await expect(page.getByText("Brief and target saved.")).toBeVisible();
}

export async function analyze(page: Page) {
  await page.getByRole("button", { name: "Analyze gallery" }).click();
  await expect(page).toHaveURL(/\/analysis$/);
}

export async function generate(page: Page, target: number) {
  await page.getByRole("button", { name: "Generate proposal" }).click();
  await expect(
    page.getByRole("region", { name: "Generate a proposal" }).getByText(`${target} of ${target} selected`),
  ).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Proposed photographs" }).getByRole("listitem"),
  ).toHaveCount(target);
}
