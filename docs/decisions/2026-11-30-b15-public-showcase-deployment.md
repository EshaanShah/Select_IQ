# B-15: A public showcase reachable by QR code

**Date:** 2026-11-30 · **Issue:** #44 · **Status:** complete

## Problem

At the Beta Showcase, visitors scan a QR code on the poster and run a cull on their own phones. That needs:
- a public HTTPS link that doesn't change, since the QR code is printed;
- one shared Groq key that one visitor can't use up;
- privacy that's honest about where photos go;
- a way to delete everything afterwards.

## Decisions

**A team laptop and a tunnel, not a cloud host.** `scripts/serve_public.sh` builds the frontend and runs a single process on `127.0.0.1:8000`. An HTTPS tunnel with a fixed hostname points at it. This avoids new infrastructure. OpenCLIP needs about 1.5 GB of RAM, which a free cloud tier doesn't reliably have.

**One origin.** The API serves the production build (`SELECTIQ_FRONTEND_DIST`):
- Every API route is registered first and always wins.
- A file inside the build is served as that file.
- `/` and single-segment paths without a dot (`/direction`, `/review/`) return `index.html`, so reloading a page works.
- Anything else is a JSON 404, so a mistyped API path never returns the page.
- Path traversal can't leave the build directory.

Benefits:
- The tunnel needs one hostname.
- The B-13 visitor cookie is first-party, which iPhone Safari requires.
- No CORS is involved.

The public build sets an empty `VITE_SELECTIQ_API_URL`, so the page calls its own origin.

**Separate showcase data.** `scripts/showcase_env.sh` holds the event settings. It points both the server and the cleanup at `var/showcase/`. Since B-13, culls made in a developer's own browser are visitor culls too, so a cleanup run against the development database would delete them.

**Per-visitor limits**, keyed by the B-13 visitor cookie and kept in memory, so the server runs as one worker:

| Setting | Showcase | Default | Counts |
|---|---|---|---|
| `SELECTIQ_VISITOR_PROJECTS_PER_HOUR` | 5 | 0 (off) | Manual and sample project creation |
| `SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR` | 20 | 0 (off) | saving a brief (screening), analysis, retrying the interpretation |

- A visitor over a limit gets HTTP 429 with `Retry-After` and a plain message. CORS exposes `Retry-After`.
- Reads are never limited.
- Clearing cookies starts a new allowance. That's acceptable at a supervised event: the limit stops runaway clients and retry loops, not a determined attacker.

**Uploads in batches of at most 40 MB.** Thirty phone photos can exceed a tunnel's request limit (Cloudflare's is 100 MB). Small galleries still go in one request.

**B-16 sample galleries.** The showcase defaults to a 200-photo cap for the 40-, 40-, and
200-photo samples. Sample photos are copied directly from the server catalog. Follow the
[sample-gallery runbook](../../README.md#public-sample-galleries-b-16) to configure the catalog and
verify large-gallery pacing before exposing it.

**Honest privacy copy.**
- The import screen says photos are stored on the server until the cull is deleted, and that low-resolution, labeled contact sheets (never originals) are sent to Groq.
- On the public build, the header badge reads "Private to this browser" instead of "Private local workspace".

**Cleanup.** `scripts/clear_showcase.sh` counts visitor culls; with `--yes` it deletes them, including rows, photos and exports. Galleries the operator created outside the web app are kept. Only the system can run it; a request acting for a visitor gets `PermissionError`.

## TDD record

**Red:**

| Test file | Result |
|---|---|
| `tests/integration/test_public_deployment.py` | 17 of 25 failed |
| `tests/integration/test_showcase_load.py` | 3 of 3 failed (no script) |
| `client.public.test.ts` | 4 of 5 failed |
| `PrivacyNotice.test.tsx` | 2 of 3 failed |

In `test_public_deployment.py`, the 8 that passed are guards: unknown files and API paths, path traversal, no build. In `client.public.test.ts`, the empty-API-URL case already worked and stays as a guard. `PrivacyNotice.test.tsx` counts the notice test and the badge test added afterwards.

**One fixture fix:** the first deployment-test run migrated the default database before the test's database path was set. The fix was test setup only, with no assertion changed.

**Existing tests unchanged.** The first upload design also capped each batch at 8 files. That broke an existing test that imports 15 photos in one request. The tunnel limit is about bytes, not file count, so the cap was dropped instead of editing that test.

**Green:**

| Suite | Result |
|---|---|
| Backend | 432 passed, 4 skipped; ruff clean |
| Frontend | 103 passed; tsc and build clean |
| Playwright | 7 passed |

## Load test (real OpenCLIP, Groq free tier, synthetic photos)

`scripts/showcase_load_test.py` ran against `scripts/serve_public.sh` on the laptop. The tunnel wasn't in front of it yet.

Five visitors each ran a 20-photo cull, all starting at the same moment:

| Visitor | Total | Analysis (OpenCLIP, queued) | AI interpretation (Groq) | Result |
|---|---|---|---|---|
| 1 | 8 s | 2 s | 6 s | completed, exactly 6 selected |
| 2 | 43 s | 8 s | 34 s | completed |
| 4 | 101 s | 42 s | 59 s | completed |
| 5 | 148 s | 101 s | 47 s | completed |
| 3 | 192 s | 147 s | 45 s | completed |

The whole run took 192 s of wall-clock time. Imports took at most 0.3 s each. Brief screening took 0.0 s because all visitors used the same brief, so its screening was cached.

**Findings:**
- **Everyone finished, with no failures and no Retry needed.** B-12 pacing absorbed the free tier's 7,000 tokens-per-minute limit.
- **The wait grows with the queue.** Analysis runs one gallery at a time, so the fifth visitor in a burst waits about 3 minutes. About 45–60 s of each later visitor's time is waiting out Groq's per-minute limit. The rest is the OpenCLIP queue on the laptop CPU.
- **A paid Groq tier would remove most of the Groq wait,** bringing a burst of 5 to roughly 1.5–2 minutes for the last visitor. It wouldn't change the OpenCLIP queue.
- **An earlier attempt is not counted.** Its step times matched this run, but its wall-clock time was 25 minutes, most likely because the laptop slept: `time.monotonic()` stops during sleep on macOS. The script now prints wall-clock time too. **At the event, keep the laptop awake** (`caffeinate -dims`).

## Manual end-to-end check (same day)

`scripts/serve_public.sh` was run with the exact showcase defaults: Secure cookie, limits on, separate database.

**Server checks:**
- the cookie is `HttpOnly; SameSite=lax; Secure`;
- requests carrying tunnel headers (`Host`, `X-Forwarded-Proto: https`) are served;
- unknown and traversal paths return 404, and `.env` is never served;
- the built page contains no Groq key;
- the 6th new cull in an hour returns 429 with `Retry-After` and the plain message.

**Browser at phone size, on `localhost`, with 20 real photos (53 MB):**
- the upload went in 2 requests;
- real OpenCLIP and Groq completed;
- 5 comparisons, then the proposal selected exactly 6;
- reloading `/review` directly kept the cull;
- the CSV export downloaded with 6 rows.

**Restart mid-event:** the earlier cull was still there after the restart, and a new 10-photo cull analyzed and was interpreted.

**Fixed during the check:**
- **Wi-Fi dependency.** Every server start contacted Hugging Face before loading the cached OpenCLIP weights, a failure point on venue Wi-Fi. The showcase now sets `HF_HUB_OFFLINE=1`, and `serve_public.sh` refuses to start, with instructions, if the weights aren't cached. After the restart, the log showed no Hugging Face request.
- **Load test over plain http.** Against the Secure-cookie server over plain http, the load-test client (httpx) never sent the cookie back. Every request looked like a new visitor, and the import failed with "Project … was not found." Browsers exempt `localhost`, so the app was fine. The script now requires the HTTPS address, or `--allow-http` against a server started with `SELECTIQ_VISITOR_COOKIE_SECURE=false`.

**Known and harmless:**
- The browser's automatic `/favicon.ico` request gets a 404 (there's no icon).
- `GET …/recommendations` returns 404 until a proposal exists. This is existing behavior, also in development.

**Not yet tested:** a real iPhone (#43).

## Through the real tunnel (ngrok static domain)

The tunnel is the team's free ngrok static domain, `https://huntress-unloader-pointless.ngrok-free.dev`. Restarting the tunnel returned the same domain, so the printed QR code stays valid.

**What a visitor sees:**
- Phone browsers get ngrok's free-plan warning page (`ERR_NGROK_6024`) on the first visit. After **Visit Site**, ngrok sets an `abuse_interstitial` cookie: reloads and all of the app's own requests go straight through.
- The warning page shows "Website IP": the public IP address of the network the laptop is on. Only a paid plan removes the page.
- SelectIQ's visitor cookie arrives through the tunnel as `HttpOnly; SameSite=lax; Secure`.

**Browser at phone size, 20 real photos (53 MB):**
- import took 23.5 s, 20 accepted, in 2 upload batches;
- analysis plus Groq interpretation took 8.9 s.

**Load test through the HTTPS address, 5 visitors × 20 synthetic photos at once:**

| Measure | Result |
|---|---|
| Completed | 5 of 5, each exactly 6 selected |
| Fastest visitor | 48 s |
| Slowest visitor | 238 s |
| Wall-clock for the whole run | 239 s |
| Imports | 2.2–2.5 s each |
| Slowest brief | 21 s |

Briefs took up to 21 s because brief screening calls Groq, which the burst had already rate-limited, and the screener keeps its short retries.

**Findings:**
- Over the internet, **upload time** becomes visible for real phone photos: about 1 s per 2 MB on this connection. Visitors' cellular uploads may be slower.
- Free-plan ngrok monthly traffic caps apply. Check the dashboard after the dress rehearsal (#51).

## Event-day service decisions

- **Tunnel:** use the team's free ngrok static domain (see above).
- **Groq tier:** stay on the free tier for the showcase. The public-tunnel load test completed
  5 of 5 simultaneous 20-photo culls without a failed request, and B-12 pacing already waits
  through provider rate limits instead of losing work. Paying would shorten some Groq waits,
  but it would not remove the laptop's serial OpenCLIP queue, which is the other major source
  of delay. The team therefore avoids a new event-day dependency and cost that the measured
  workload does not require.

At the #51 dress rehearsal, rerun the same five-visitor load test and check the Groq and ngrok
dashboards. Reconsider the tier only if the free service no longer completes all five culls or
the provider wait materially exceeds the measured 238-second slowest visitor. The visible
OpenCLIP-only fallback remains the event-day recovery path if Groq is unavailable.
