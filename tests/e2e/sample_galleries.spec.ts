import { expect, test } from "@playwright/test";

test("two taps open an editable, saved sample brief and wait for Start cull", async ({ page }) => {
  let analyses = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/analyze")) analyses += 1;
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Try a sample gallery" }).tap();
  await expect(page.getByRole("button", { name: /Lethal Shooter.*40 photos/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /UVA vs mb flicks.*200 photos/ })).toBeVisible();
  await page.getByRole("button", { name: /Kams Game.*40 photos/ }).tap();
  await expect(page).toHaveURL(/\/direction$/);
  await expect(page.getByLabel("40 photos accepted")).toBeVisible();
  await expect(page.getByLabel("Creative brief")).toHaveValue(
    "Keep the decisive action and candid reactions.",
  );
  await expect(page.getByLabel("Target number of photographs")).toHaveValue("8");
  await expect(page.getByLabel("Creative brief")).toBeEditable();
  await expect(page.getByLabel("Target number of photographs")).toBeEditable();
  expect(analyses).toBe(0);

  await page.reload();
  await expect(page.getByLabel("40 photos accepted")).toBeVisible();
  await expect(page.getByLabel("Target number of photographs")).toHaveValue("8");
  expect(analyses).toBe(0);
  await page.getByRole("button", { name: "Start cull" }).tap();
  await expect(page).toHaveURL(/\/(analysis|compare)$/);
  expect(analyses).toBe(1);
});
