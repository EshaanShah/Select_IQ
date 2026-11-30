# B-01: Batched gallery review beyond 36 photos

**Date:** 2026-11-28 · **Issue:** #27 · **Status:** implemented (contract and local performance validated; real Groq validated at 37 photos only)

## The previous limitation

A Groq request may carry at most three images, and each contact sheet holds twelve photos. The Alpha sent the whole gallery in one request, so `build_contact_sheets` refused anything above 36 photos. A 37-photo gallery failed with `contact_sheet_failed`, and the proposal silently fell back to CLIP brief relevance.

## Flow

```
Upload → local OpenCLIP embeddings + brief relevance (every photo)
       → shared project rubric (1 Groq call, up to 36 representative photos)
       → similarity grouping → bounded contact-sheet batches (≤ 36 photos, ≤ 3 sheets each)
       → batch guidance: notes only, judged against the rubric (1 Groq call per batch)
       → global local ranking → pairwise refinement → exactly-K proposal
```

Galleries of 36 or fewer photos still use the single combined Alpha call: same request, same labels, same scoring. Small-gallery results are unchanged.

## Design

**One shared rubric.** For galleries over 36 photos, the first Groq call sees the brief, the target, and up to 36 representative photos. It returns only the summary and the favor/avoid descriptors. Every batch then receives the same stored rubric and returns only per-photo notes (`boost` or `penalize` with a reason). Batches never rank, and they never write descriptors of their own, so they can't apply different standards.

**Why the rubric makes batches comparable.** The rubric's descriptors are embedded once with CLIP and scored locally against every photo's image embedding. The descriptor part of each photo's guided score therefore uses one gallery-wide standard and doesn't depend on which batch the photo was in. Groq's only per-batch contribution is a fixed ±0.05 note adjustment, the same bounded rule as in the Alpha. The curator then min-max normalizes the guided scores across the whole gallery and combines them with brief relevance and pairwise preference.

**Similarity grouping** (`intelligence/review_batches.py`):
- **Exact duplicates:** photos with the same content hash form one group.
- **Near-duplicates:** photos whose CLIP image embeddings have cosine similarity ≥ 0.95 join that group, which catches burst frames.
- **Keeping groups together:** a group stays inside one batch unless it is larger than a batch, in which case it is split into consecutive chunks.
- **Grouping is optional:** photos without an embedding are simply their own group, so analysis never depends on grouping.

**Batch packing:**
- Batches are packed first-fit-decreasing into `ceil(N / 36)` balanced batches. For example, 37 photos become batches of 19 and 18, and 300 become eight batches of 34 plus one of 28.
- An extra batch is opened only when large groups don't fit.
- No batch ever exceeds 36 photos or three sheets.
- `GroqBriefReasoner` independently rejects any request with more than three images.

**Rubric representatives:**
- Every similarity group contributes one photo before any group contributes a second.
- If there are more groups than 36 slots, the groups are sampled evenly.
- If there are few, large groups, the remaining slots are filled round-robin so the rubric still sees 36 photos.

## Determinism

- The plan depends only on each photo's `(original filename, content hash)` sort key, its content hash, and its embedding. It never depends on upload order.
- Batches run sequentially. Their notes are merged by batch index and sorted by photo ID, so completion order can't change the result.
- A photo is in exactly one batch, and the merge rejects a photo noted by two batches.
- The final ranking reuses the Alpha's stable sort (score, then photo ID). The same stored evidence, target, and choices always give the same proposal.

## Failures and retries

| Failure | Result |
|---|---|
| Groq unreachable, or the rubric call fails or returns invalid output | `failed`. This is the existing visible fallback: "AI interpretation unavailable — using basic relevance". |
| A review batch fails after the client's built-in transient retries (timeout, 429, 5xx) or returns malformed JSON, an unknown label, a repeated label, or an invalid effect | That batch is stored as `failed` with its error. The interpretation is `partial`. |

**What `partial` means:**
- The rubric still scores every photo.
- Notes from **all** batches are withheld, so a photo in a failed batch is never disadvantaged against a boosted photo in a successful batch. Batch boundaries never decide the winners.
- The proposal is labeled "Partially AI-informed … Groq set the rubric but reviewed only X of Y photo batches".
- **Retry failed batches** re-runs only the failed batches against the stored rubric. When they all succeed, the interpretation becomes `completed` and all notes apply.
- If the gallery or brief changed since the partial run, the retry plans from scratch.

## Request budget and gallery size

- **Requests needed:** 1 for ≤ 36 photos; otherwise `1 + ceil(N / 36)`. That's 1 request at 30 photos, 3 at 37, 4 at 100, and 10 at 300. *(Since B-12, the batch size is `SELECTIQ_REASONER_PHOTOS_PER_REQUEST`, default 30: `1 + ceil(N / 30)`, which is 5 requests at 100 photos and 11 at 300.)*
- **Budget:** every request counts against `SELECTIQ_REASONER_MAX_REQUESTS_PER_PROJECT` (default 20), including each batch and each retried batch.
- **Checked before any call:** if the full plan doesn't fit the remaining budget, the interpretation fails at once with `request_limit_reached` and a message naming the setting to raise.
- **Gallery size:** `SELECTIQ_MAX_GALLERY_SIZE` still defaults to **30**, the Alpha kiosk size. It's a deliberate UI default, not the old sheet limit. It can be raised to **300** (`MAX_SUPPORTED_GALLERY_SIZE`, the largest size benchmarked), and larger values are rejected at startup. The browser uses the server's configured limit once a project exists. Set `VITE_SELECTIQ_MAX_GALLERY_SIZE` to the same value so a brand-new project's first selection is trimmed correctly.

## Benchmark

```bash
PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py            # mocked Groq, test encoder
PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py --real-clip
PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py --real-clip --real-groq --sizes 37 --retry-wait 65
```

Synthetic 1600×1200 JPEGs, about 1 in 10 a burst near-duplicate, target 20. Measured on an Apple Silicon Mac with real OpenCLIP ViT-B-32 and **mocked** Groq:

| Photos | Batches | Groq requests | Contact sheets | Max sheets / photos per request | Embed + relevance | Sheet rendering + review | Photos scored | Exactly K distinct |
|---|---|---|---|---|---|---|---|---|
| 30 | 0 (single call) | 1 | 3 | 3 / 30 | 13.4 s (includes model load) | 0.3 s | 30/30 | yes |
| 37 | 2 | 3 | 7 | 3 / 36 | 0.9 s | 0.6 s | 37/37 | yes |
| 100 | 3 | 4 | 12 | 3 / 36 | 2.3 s | 1.2 s | 100/100 | yes |
| 300 | 9 | 10 | 28 | 3 / 36 | 6.6 s | 2.8 s | 300/300 | yes |

Process peak RSS was about 1.2 GB, almost all of it the OpenCLIP model. The Python heap outside the model stayed under 5 MB. Contact-sheet payload sent per gallery: 0.3 MB at 30 photos, 2.8 MB at 300.

**Three kinds of evidence:**
- **Contract correctness (mocked Groq):** the automated tests cover 37, 80, 100, and 300 photos.
- **Local processing:** the table above.
- **Real Groq** (`qwen/qwen3.8-27b`, free tier), at 37 photos only:
  - Groq accepted both new request formats.
  - The second back-to-back request hit the free tier's 7,000 input-tokens-per-minute limit, because each three-sheet request uses about 4,400–4,800 tokens. The run was labeled `partial` with Groq's message.
  - Retrying after the rate window re-ran only the failed batch and completed: 4 requests total, exactly K returned.

## Known limitations

- **Update 2026-11-30 (B-12, #41):** rate-limit waits are now honored automatically, but a real 100-photo run showed that full three-sheet review batches (about 7,050 tokens) exceed the free tier's entire 7,000 ITPM limit (HTTP 413). See `2026-11-30-b12-groq-rate-limit-pacing.md`.
- **Free-tier rate limits:** each request uses about 4.5k of the 7k input tokens allowed per minute, so batches sent back-to-back usually exceed the limit. Galleries over 36 photos will often end `partial` and need one or more retries, and 300 photos (10 requests) isn't realistic on the free tier without request pacing or a paid tier. Pacing batches to Groq's `retry-after` is the natural next step.
- **Not validated with real Groq beyond 37 photos.** Model attention, label accuracy, and note quality at 100 and 300 photos remain unmeasured.
- **The 0.95 near-duplicate threshold is a heuristic.** On homogeneous galleries CLIP can place many photos in one group. That only reduces how useful grouping is, never correctness, because large groups are split.
- **Interrupted batches are lost.** Progress is held in memory while a batch review runs, and batches are saved when the review finishes. A crash mid-review loses the completed batches of that attempt; Groq calls already made still count against the budget.
- **The browser isn't optimized for 300 tiles yet.** Raising `SELECTIQ_MAX_GALLERY_SIZE` above 30 has no virtualized grid (red-team finding 29).
- **Exact score ties fall back to photo ID**, which is random per project. Two separate uploads of the same files can order exactly tied photos differently. Stored evidence is always reproducible.
