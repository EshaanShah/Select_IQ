# B-25: Screen-sized images for comparisons

**Date:** 2026-11-30 · **Issue:** #65 · **Status:** implemented, measured through the ngrok tunnel

## Problem
In the iPhone test through the public URL, each comparison pair appeared slowly. Comparisons loaded the **full original upload** (`/photos/{id}/content`). A phone photo is 2–5 MB, so each pair cost 4–10 MB through the tunnel. The tunnel's speed is limited by the laptop's upload link, which every visitor shares.

## Decision
**A display copy.** `LocalImageStore.create_display` makes an upright JPEG, at most **1600 px** on the long edge, quality 82. Like the thumbnails, it's made once per photo and reused, and it's never enlarged.
- It decodes large JPEGs at reduced scale (`Image.draft`), so it's fast.
- It's served at `GET /projects/{id}/photos/{photo}/display`, with the same visitor checks and `Cache-Control: private` as thumbnails.
- It's deleted with the project.

**Comparisons use it.** `NextComparisonResponse.imageUrl` now points to `/display`. The original is unchanged and still used for analysis, contact sheets and export.

**Made ahead of time.** When OpenCLIP finishes a gallery, the analysis runner hands it to a separate background thread that makes every display copy. That runs while the visitor waits for Groq, so neither the analysis queue nor Groq is delayed. A failure is logged and never fails the analysis: each copy is then made on its first request instead.

**No preloading in the browser.** The next pair depends on the visitor's choice, so it can't be known in advance. Preloading the whole gallery would push about 7 MB per visitor through the laptop's shared upload link.

## TDD record

**Red:**

| Tests | Failed |
|---|---|
| `tests/contract/test_display_images.py`, display route | 5 of 7 |
| The same file, background preparation | 3 of 3 |
| B-13 isolation matrix (`test_every_project_route_is_covered_by_the_isolation_matrix`) | failed as designed |

For the display route, the 2 that passed are guards for behavior that must not change: the original upload stays byte-identical, and other projects' photos stay unreachable. The isolation matrix fails whenever a project route has no entry. The new route was added to the matrix, which widens what it tests.

**Green:**

| Suite | Result |
|---|---|
| Backend | 442 passed, 4 skipped; ruff clean |
| Frontend | 103 passed (no frontend change: it shows whatever `imageUrl` the API returns) |
| Playwright | 7 passed |

## Measurements

**Locally, on 20 demo photos:**
- originals average 2.66 MB; display copies average 357 KB, 7.5× smaller;
- making a copy takes about 116 ms on average.

**Through `https://huntress-unloader-pointless.ngrok-free.dev`, the same photos:**

| | Original (before) | Display copy (after) |
|---|---|---|
| Size | 2.0–4.4 MB | 190–550 KB |
| Time per image | 0.46–1.10 s | 0.17–0.29 s |

**After a full analysis through the tunnel:**
- all 10 display copies were already on disk when analysis completed;
- the first comparison pair loaded in **0.16–0.19 s per image**.

These timings were taken from the laptop itself. A phone on cellular data gains more, since it downloads about 8× fewer bytes.
