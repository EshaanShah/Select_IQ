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

/** Fill in the brief and press Start cull, whether or not the brief will be accepted. */
export async function fillBrief(page: Page, brief: string, target: number) {
  await page.getByLabel("Creative brief").fill(brief);
  await page.getByLabel("Target number of photographs").fill(String(target));
  await page.getByRole("button", { name: "Start cull" }).click();
}

/** Start the cull and wait until the comparisons open on their own. */
export async function startCull(page: Page, target: number, brief = betaBrief) {
  await fillBrief(page, brief, target);
  await expect(page.getByText("Choice 1 of 5")).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/compare$/);
}

/** The short AI status shown beside the comparisons. */
export function aiStatus(page: Page) {
  return page.locator(".interpretation-status");
}

export async function aiReadingFinishes(page: Page) {
  await expect(aiStatus(page)).toContainText("AI guidance ready", { timeout: 40_000 });
}

/** Open the full AI reading: summary, notes, failures and retry. */
export async function openReading(page: Page) {
  await page.getByRole("button", { name: /03\s*Analysis/ }).click();
  await expect(page.getByRole("heading", { name: "AI brief interpretation" })).toBeVisible();
}

export async function openReview(page: Page) {
  await page.getByRole("button", { name: /05\s*Review/ }).click();
}

export async function expectProposal(page: Page, target: number) {
  await expect(
    page.getByRole("region", { name: "Your proposal" }).getByText(`${target} of ${target} selected`),
  ).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Proposed photographs" }).getByRole("listitem"),
  ).toHaveCount(target);
}

/** Make the five choices; the review then opens by itself. */
export async function makeChoices(page: Page) {
  for (let choice = 1; choice <= 5; choice += 1) {
    await expect(page.getByText(`Choice ${choice} of 5`)).toBeVisible();
    await page.getByRole("button", { name: "Choose left photo" }).click();
  }
  await expect(page).toHaveURL(/\/review$/);
}
