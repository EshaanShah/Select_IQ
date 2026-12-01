# SelectIQ

SelectIQ is a local, AI-assisted photo-culling research prototype. The Alpha learns project-specific preferences from a creative brief and adaptive A/B comparisons, then proposes a target-sized gallery for photographer review.

## Alpha documentation

- [Authoritative Alpha scope](ALPHA_SCOPE.md)
- [Product requirements](SelectIQ_PRD.md)
- [Technical design](SelectIQ_TDD.md)
- [Technical overview with architecture and selection flow](docs/TECHNICAL_OVERVIEW.md)
- [Culling quality and performance benchmarks](docs/benchmarks/README.md)
- [Finalized user stories](SelectIQ_User_Stories.md)
- [Repository structure](ALPHA_REPO_STRUCTURE.md)
- [Guided Alpha demo and test script](docs/demo/ALPHA_DEMO_GUIDE.md)
- [Issue-to-test map](docs/evaluation/ISSUE_TEST_MAP.md): which test covers each A-01 to A-10 acceptance criterion and Beta issue, how to run them, and known gaps. Update it as part of finishing an issue.

## Repository layout

- `frontend/`: React and TypeScript photographer workflow.
- `backend/`: FastAPI entry point, domain modules, intelligence boundaries, and Python tests.
- `tests/`: cross-application end-to-end tests and sports/retirement fixture manifests.
- `scripts/`: local development, test, benchmark, and comparison-simulation commands.
- `var/`: ignored local projects, model cache, exports, and SQLite state.

## Development status

A-01 through A-10 are implemented for the 10–30-photo local Alpha. A-07 combines A-03 CLIP brief relevance, A-04 Groq guidance, and A-06 saved-choice preferences into an exactly-K proposal, and it labels the proposal by which real models produced it (see [the A-07 decision](docs/decisions/2026-11-04-a07-proposal-generation.md)). A-08 lets the photographer review the proposal as a thumbnail grid, remove photos with undo, and export a CSV of the remaining filenames. A-09 guides a participant through the complete flow and is covered by Playwright end-to-end tests (`npx playwright test`, plus the Beta suite `npm run test:e2e:beta`; see [the demo guide](docs/demo/ALPHA_DEMO_GUIDE.md)). A-10 stores a strict 1–5 satisfaction rating and optional comments for the completed project. The 300-photo research workflow remains Beta/later scope.

## Local setup

Backend and frontend dependencies are declared but are not vendored into the repository.

```bash
cp .env.example .env
python3.12 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -e 'backend[dev]'
npm --prefix frontend install
backend/.venv/bin/python -m alembic -c backend/alembic.ini upgrade head
```

Use `scripts/dev.sh` after dependencies are installed. Use `scripts/test.sh` to run the available test layers.

End-to-end suites: `npx playwright test` is the offline Alpha gate, and `npm run test:e2e:beta` runs the Beta scenarios (100 photos, Groq failures and rate limits, rejected briefs, export recovery, phones) against a mocked Groq. Markers, timeouts and prerequisites are in [the demo guide](docs/demo/ALPHA_DEMO_GUIDE.md#5-automated-checks).

## Private culls on a shared server (B-13)

There are no accounts. Each browser gets an anonymous `selectiq_visitor` cookie (HttpOnly,
SameSite=Lax), and every project it creates belongs to it. "Recent culls" lists only that
browser's projects. Another browser that tries any project route (photos, thumbnails, brief,
analysis, comparisons, proposal, export, feedback, delete) gets the same 404 as for a project
that doesn't exist. The server stores only a SHA-256 hash of the cookie.

- Serve the frontend and API from the **same host name** (for example both `localhost`, or one
  tunnel domain). `localhost` and `127.0.0.1` count as different sites, so the cookie wouldn't be
  sent and each request would look like a new visitor.
- List the frontend's exact origin in `SELECTIQ_CORS_ORIGINS`. Credentials are never allowed for `*`.
- Set `SELECTIQ_VISITOR_COOKIE_SECURE=true` whenever the app is served over HTTPS.
- Projects created before this change, or by scripts, have no owner. They stay reachable by ID
  but appear in no visitor's list. Use a fresh database for a public deployment.

Details are in [the B-13 decision](docs/decisions/2026-11-30-b13-visitor-isolation.md).

## Public showcase (B-15)

Visitors open the app on their own phones from a QR code. A team laptop runs it, behind an
HTTPS tunnel with a **fixed hostname**, so the printed QR code keeps working.

The public address is the team's free ngrok static domain,
**https://huntress-unloader-pointless.ngrok-free.dev**. It stays the same across restarts, so
the printed QR code keeps working.

```bash
scripts/serve_public.sh                   # terminal 1: build the frontend, serve page + API on 127.0.0.1:8000
ngrok http --url=huntress-unloader-pointless.ngrok-free.dev 8000   # terminal 2: the public HTTPS address
scripts/clear_showcase.sh                 # after the event: count visitor culls
scripts/clear_showcase.sh --yes           # ...and delete them (stop the server first)
```

- **ngrok's warning page.** On the free plan, a phone's first visit shows "You are about to
  visit…" with a **Visit Site** button. After one tap, ngrok remembers the phone, so tell
  visitors to tap it (poster or booth).
- **One origin.** The API serves the built frontend (`SELECTIQ_FRONTEND_DIST`), so the tunnel
  needs one hostname, the visitor cookie is first-party on iPhone Safari, and no CORS is needed.
  Reloading `/direction`, `/review` and the other pages works.
- **Separate showcase data.** `scripts/showcase_env.sh` points the server and the cleanup at
  `var/showcase/`, so the cleanup never touches your own development culls.
- **Per-visitor limits** (in memory, one worker): `SELECTIQ_VISITOR_PROJECTS_PER_HOUR` (showcase
  default 5) and `SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR` (default 20; saving a brief, analysis,
  and retrying the interpretation). A visitor over a limit gets HTTP 429 with `Retry-After` and
  a plain message. Both are off (`0`) outside the showcase script.
- **Uploads in batches of at most 40 MB**, so 30 phone photos stay under the tunnel's
  request-size limit (Cloudflare's is 100 MB).
- **Privacy notice** on the import screen: photos are stored on the server until the cull is
  deleted, and low-resolution, labeled contact sheets (never originals) are sent to Groq.
- **Groq key** stays in `.env` on the laptop. It never reaches the browser.
- **Groq free tier is the event-day choice.** Five simultaneous public-tunnel culls completed
  successfully in the measured rehearsal. Rate-limit pacing preserves work when the provider
  asks the app to wait, and the visible basic-relevance fallback keeps the cull usable if Groq
  is unavailable. Rerun that load test during the #51 dress rehearsal before the showcase.
- **Works on weak venue Wi-Fi:** the showcase loads OpenCLIP's cached weights without
  contacting Hugging Face (`HF_HUB_OFFLINE=1`). The script stops with instructions if a laptop
  hasn't downloaded them yet. Run it once with internet: `HF_HUB_OFFLINE=0 scripts/serve_public.sh`.
- **Load test:** `backend/.venv/bin/python scripts/showcase_load_test.py --base-url
  https://<tunnel-host> --visitors 5 --photos 20` runs 5 phones' full culls at once and reports
  per-step and wall-clock times. Use the HTTPS address: the showcase cookie is Secure, so a
  plain-http client can't send it back.

Details are in [the B-15 decision](docs/decisions/2026-11-30-b15-public-showcase-deployment.md).

### Public sample galleries (B-16)

Set `SELECTIQ_SAMPLE_GALLERY_ROOT` to a private directory outside version control and outside
the frontend build. After confirming that the photos are approved for public viewing and Groq
contact sheets, put the chosen JPEGs in one subdirectory per gallery. For example, use the
ignored local directory `var/sample-galleries`. Each sample folder must contain exactly its
configured number of non-hidden JPEGs directly inside it.

`manifest.json` is an array of entries like this:

```json
[
  {
    "id": "lethal-shooter",
    "name": "Lethal Shooter",
    "folder": "lethal-shooter",
    "photoCount": 40,
    "brief": "Keep decisive basketball action, clear faces, and bench reactions.",
    "target": 8
  }
]
```

The beta uses `lethal-shooter` (40, target 8), `kams-game` (40, target 8), and `uva-vs-mb`
(200, target 30). The showcase script defaults to a 200-photo cap and gives the production
frontend the same value. The local default remains 30. To preview locally without provider calls,
run from the repository root:

```bash
SELECTIQ_SAMPLE_GALLERY_ROOT="$PWD/var/sample-galleries" SELECTIQ_MAX_GALLERY_SIZE=200 \
  VITE_SELECTIQ_MAX_GALLERY_SIZE=200 SELECTIQ_MODEL_ADAPTER=fake SELECTIQ_REASONER=fake \
  scripts/dev.sh
```

For the public beta, set the same catalog root and start `scripts/serve_public.sh`. Each tap on a
sample creates a visitor-owned copy and opens its saved brief. Visitor cleanup removes those copies
and keeps the catalog. With the default 30-photo Groq batch size, the 40-photo samples each need
3 review requests and the 200-photo sample needs 8 before retries.

Before opening the public picker, use a phone to open and export a cull from each sample. Then
rehearse one 200-photo cull alongside four 40-photo culls and check that all five reach export within
a 25-minute round on the intended provider tier:

```bash
backend/.venv/bin/python scripts/showcase_load_test.py --base-url https://<staging-host> \
  --timeout 1500 --samples uva-vs-mb lethal-shooter kams-game lethal-shooter kams-game
```

Record the phone's tap-to-brief time and the load test's import, analysis, provider wait, and export
results. Keep the catalog off the public deployment until rehearsal passes. For offline mobile
browser verification with synthetic photos, run `SELECTIQ_E2E_SAMPLES=1 npm run test:e2e`.

## AI feature analysis

Gallery analysis uses OpenCLIP `ViT-B-32` with the `laion2b_s34b_b79k` checkpoint. The
model runs on Apple Metal when PyTorch reports MPS support and otherwise falls back to CPU.
Weights are downloaded to the normal machine-level model cache, while normalized image and
prompt embeddings are stored under ignored `var/cache/` paths. Re-running analysis validates
and reuses those artifacts; failed photographs remain visibly failed and can be retried.

Run the deterministic suite with `scripts/test.sh`. The real-model gate generates its own
synthetic JPEG and can download the configured checkpoint:

```bash
SELECTIQ_RUN_REAL_MODEL_TESTS=1 \
  PYTHONPATH=backend/src backend/.venv/bin/python -m pytest \
  backend/tests/integration/test_openclip_smoke.py -m real_model -v
```

For a permissioned local gallery, compare cold and cached performance without committing the
photographs or embeddings:

```bash
PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_gallery.py /path/to/gallery
```

## AI brief interpretation

After analysis, SelectIQ asks a generative vision model to interpret the creative brief. By
default this is Groq's free `qwen/qwen3.8-27b`. The model sees the brief, the target, each
photograph's CLIP brief similarity, and up to three labeled contact sheets (photos are tagged
`P01`, `P02`, ...). It must return strict JSON with a summary, visual descriptors to favor and
avoid, and optional per-photo notes. The backend rejects malformed output and any label that
is not in the gallery, embeds the descriptors with the same CLIP text encoder, and stores an
auditable guided score per photograph:

```
guided = mean(similarity to favor descriptors) - mean(similarity to avoid descriptors) ± 0.05 note
```

If the call fails (missing key, timeout, rate limit, invalid output), the failure is stored with
an error code and the UI shows "AI interpretation unavailable — using basic relevance" with a
retry button. Each project may make at most `SELECTIQ_REASONER_MAX_REQUESTS_PER_PROJECT` model
calls.

### Large galleries (B-01, B-12)

One Groq request holds at most three contact sheets of twelve photos (36 photos), and at most
`SELECTIQ_REASONER_PHOTOS_PER_REQUEST` photos (P, default 30). A gallery of P or fewer photos is
interpreted in that one call, exactly as above. A larger gallery is reviewed in batches:

```
Upload → local embeddings → shared project rubric → similarity grouping → bounded contact-sheet
batches → batch guidance → global local ranking → pairwise refinement → exactly-K proposal
```

One rubric call turns the brief and up to P representative photos into the favor/avoid
descriptors. The gallery is then split into balanced batches of at most P photos, keeping
duplicates and near-duplicates together, and each batch returns only per-photo notes judged
against that same rubric. Scoring stays local and gallery-wide. If a batch fails, the
interpretation is **partial**: the rubric still scores every photo, notes from all batches are
withheld, and **Retry failed batches** re-runs only those batches. Requests needed are
`1 + ceil(N / P)`: with the default P = 30, that's 3 at 37 photos, 5 at 100, and 11 at 300. Each
counts against the per-project limit, which is checked before any call.

`SELECTIQ_MAX_GALLERY_SIZE` defaults to 30 (the kiosk size). It can be raised to 300, the
benchmarked ceiling; set `VITE_SELECTIQ_MAX_GALLERY_SIZE` to match. On Groq's free tier, back-to-back
batch requests hit the 7,000-tokens-per-minute limit. SelectIQ waits as long as Groq asks, up to
`SELECTIQ_REASONER_RATE_LIMIT_MAX_WAIT_SECONDS` (default 120) per request, and the panel shows the
wait (B-12, [decision](docs/decisions/2026-11-30-b12-groq-rate-limit-pacing.md)). Groq refuses
a request whose estimated size exceeds the whole per-minute allowance (HTTP 413); on the free tier
that happened at about 34 photos per request, which is why P defaults to 30. On a paid tier with a
higher limit, set `SELECTIQ_REASONER_PHOTOS_PER_REQUEST=36` for fewer, larger requests. Design, determinism, failure policy, benchmark results, and limits are in
[the B-01 decision](docs/decisions/2026-11-28-b01-batched-gallery-review.md). To run the benchmark:

```bash
PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py --real-clip
```

Before a brief is saved, it must pass local rules (3–300 characters, real letters, not one
repeated character) and a short Groq screening call that rejects gibberish, prompt injection,
code, and harmful text with a reason the photographer can read. Set
`SELECTIQ_BRIEF_SCREENING=false` to skip the screening call. The 300-character limit keeps a
brief within CLIP's 77-token window, so it is encoded in one sharp piece; the rare brief that still
exceeds the window (heavy punctuation or emoji) is encoded in sentence-sized pieces and averaged
rather than silently truncated.
A gallery needs at least `SELECTIQ_MIN_GALLERY_SIZE` (default 10) photos, and the target must be
smaller than the gallery.

Create a free key at console.groq.com and add `GROQ_API_KEY=...` to `.env`. Contact sheets of
your photographs are sent to Groq, so use only galleries you have permission to share. Set
`SELECTIQ_REASONER=fake` to work offline with a deterministic echo of the brief.

Real-model check (calls Groq once with two synthetic images):

```bash
SELECTIQ_RUN_REAL_LLM_TESTS=1 GROQ_API_KEY=... \
  PYTHONPATH=backend/src backend/.venv/bin/python -m pytest \
  backend/tests/integration/test_groq_smoke.py -m real_llm -v
```

Do not commit participant galleries, private photographs, generated embeddings, exports, or credentials.

