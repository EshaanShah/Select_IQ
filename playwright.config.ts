import { defineConfig, devices } from "@playwright/test";

const apiPort = 8765;
const webPort = 5174;
// The default run is the offline Alpha suite, the merge gate. One variable selects another suite:
// SELECTIQ_E2E_BETA=1 (mocked Groq, up to 100 photos, phones) or SELECTIQ_E2E_SAMPLES=1.
const samples = process.env.SELECTIQ_E2E_SAMPLES === "1";
const beta = process.env.SELECTIQ_E2E_BETA === "1";
if (samples && beta) throw new Error("Set only one of SELECTIQ_E2E_SAMPLES and SELECTIQ_E2E_BETA.");

const phones = [
  { name: "mobile-chromium", use: { ...devices["Pixel 7"] } },
  { name: "mobile-webkit", use: { ...devices["iPhone 13"] } },
];
const desktop = { name: "chromium", use: { ...devices["Desktop Chrome"] } };
const suite = samples
  ? { testMatch: "**/sample_galleries.spec.ts", projects: phones }
  : beta
    ? {
        testMatch: "**/beta_*.spec.ts",
        projects: [
          { ...desktop, testMatch: "**/beta_workflow.spec.ts" },
          ...phones.map((phone) => ({ ...phone, testMatch: "**/beta_phone.spec.ts" })),
        ],
      }
    : { testIgnore: ["**/sample_galleries.spec.ts", "**/beta_*.spec.ts"], projects: [desktop] };
const galleryLimit = samples ? "200" : beta ? "100" : "30";

export default defineConfig({
  testDir: "./tests/e2e",
  globalSetup: "./tests/e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://localhost:${webPort}`,
    acceptDownloads: true,
    trace: "retain-on-failure",
  },
  ...suite,
  webServer: [
    {
      command: "scripts/e2e_api.sh",
      url: `http://127.0.0.1:${apiPort}/health`,
      env: { SELECTIQ_E2E_API_PORT: String(apiPort), SELECTIQ_E2E_WEB_PORT: String(webPort) },
      reuseExistingServer: false,
      timeout: 300_000,
    },
    {
      command: `npm --prefix frontend run dev -- --port ${webPort} --strictPort`,
      url: `http://localhost:${webPort}`,
      env: {
        VITE_SELECTIQ_API_URL: `http://localhost:${apiPort}`,
        VITE_SELECTIQ_MAX_GALLERY_SIZE: galleryLimit,
      },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
