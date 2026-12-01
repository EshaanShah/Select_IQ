import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";

import { betaGalleryRoot, betaGallerySize } from "./support/betaGallery";
import { demoGalleryRoot } from "./support/demoGallery";

export default function globalSetup() {
  const venvPython = "backend/.venv/bin/python";
  const python = existsSync(venvPython) ? venvPython : "python3";
  execFileSync(python, ["scripts/make_demo_gallery.py", "--out", demoGalleryRoot], {
    stdio: "inherit",
  });
  if (process.env.SELECTIQ_E2E_BETA === "1") {
    execFileSync(
      python,
      ["tests/e2e/support/make_beta_gallery.py", betaGalleryRoot, String(betaGallerySize)],
      { stdio: "inherit" },
    );
  }
}
