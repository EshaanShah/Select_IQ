# SelectIQ

SelectIQ is a local, AI-assisted photo-culling research prototype. The Alpha learns project-specific preferences from a creative brief and adaptive A/B comparisons, then proposes a target-sized gallery for photographer review.

## Alpha documentation

- [Authoritative Alpha scope](ALPHA_SCOPE.md)
- [Product requirements](SelectIQ_PRD.md)
- [Technical design](SelectIQ_TDD.md)
- [Finalized user stories](SelectIQ_User_Stories.md)
- [Repository structure](ALPHA_REPO_STRUCTURE.md)
- [Guided Alpha demo and test script](docs/demo/ALPHA_DEMO_GUIDE.md)

## Repository layout

- `frontend/`: React and TypeScript photographer workflow.
- `backend/`: FastAPI entry point, domain modules, intelligence boundaries, and Python tests.
- `tests/`: cross-application end-to-end tests and sports/retirement fixture manifests.
- `scripts/`: local development, test, benchmark, and comparison-simulation commands.
- `var/`: ignored local projects, model cache, exports, and SQLite state.

## Development status

A-01 through A-10 are implemented for the 10–30-photo local Alpha. A-07 combines A-03 CLIP brief relevance, A-04 Groq guidance, and A-06 saved-choice preferences into an exactly-K proposal, and it labels the proposal by which real models produced it (see [the A-07 decision](docs/decisions/2026-11-04-a07-proposal-generation.md)). A-08 lets the photographer review the proposal as a thumbnail grid, remove photos with undo, and export a CSV of the remaining filenames. A-09 guides a participant through the complete flow and is covered by Playwright end-to-end tests (`npx playwright test`; see [the demo guide](docs/demo/ALPHA_DEMO_GUIDE.md)). A-10 stores a strict 1–5 satisfaction rating and optional comments for the completed project. The 300-photo research workflow remains Beta/later scope.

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

