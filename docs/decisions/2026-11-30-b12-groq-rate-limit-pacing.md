# B-12: Wait out Groq's per-minute rate limit

**Date:** 2026-11-30 · **Issue:** #41 · **Status:** implemented and validated with real Groq at 100 photos (free tier)

## Problem

On the free tier, Groq allows 7,000 input tokens per minute (ITPM), and a contact-sheet request uses about 4.5–7k. Requests sent back to back are answered with HTTP 429 and a `retry-after`. The client retried a 429 only twice, waiting at most 10 s each time. Groq usually asks for 20–60 s, so the retries were refused too, and the batch failed. The real 37-photo run therefore ended `partial` and needed a manual Retry. At the showcase, every visitor shares one key, which makes this more likely.

## Decision

**Analysis calls wait for as long as Groq asks.** The rubric, review and single-gallery calls use the following policy for a 429:
- Wait the `retry-after` time. If that header is missing, use Groq's `x-ratelimit-reset-tokens` (for example `1m2.5s`). If neither is present, back off at 5 s, 10 s, 20 s and so on.
- Every wait lasts at least 1 s, so the budget always ends repeated `retry-after: 0` responses.
- Rate-limit waits don't use up the transient retries, which stay at two, for timeouts and 5xx errors.

**Per-request wait budget.** `SELECTIQ_REASONER_RATE_LIMIT_MAX_WAIT_SECONDS` (default 120) caps the total waiting for one request. If Groq asks for more than that, the request fails at once with `rate_limited` and Groq's message, plus how long SelectIQ already waited. A batch then becomes `partial`, as before, and "Retry failed batches" still works.

**The brief screener keeps its short retries.** It answers a live HTTP request, so it never waits a long time.

**Request budget unchanged.** Rate-limit waits retry the same logical request, so they don't count against `SELECTIQ_REASONER_MAX_REQUESTS_PER_PROJECT`.

**Visible waiting.**
- The reasoner reports each wait through `ReasonerRequest.on_rate_limit_wait`.
- The interpreter records when each project's wait ends.
- The interpretation API returns `rateLimitWaitSeconds` while running.
- The panel shows "Waiting for Groq's rate limit (about N s) before photo batch i of n…", keeping the batch progress bar, or "Waiting for Groq's rate limit (about N s)…" for a gallery that fits one request.

## TDD record

**Red:**

| Test file | Result |
|---|---|
| `tests/unit/test_groq_rate_limit_pacing.py` | Failed at import (`rate_limit_delay`) |
| `tests/integration/test_rate_limit_pacing_flow.py` | 6 of 6 failed: no wait budget |
| `InterpretationPanel.rateLimit.test.tsx` | 2 of 3 failed; the third, normal progress when there's no wait, is a regression guard |

**A more realistic mock exposed the real failure.** The first mock accepted any retry, so the old 10 s retries "passed". The mock now models Groq's token budget on a simulated clock, refusing every request until the asked-for time has passed. Against it, the old code reproduced the real failure: `partial`, batch 1 `rate_limited`, after waits of 10 s, 10 s and 10 s.

**Added in the same step as its fix:** the test for repeated zero-second hints. It was shown to fail without the 1 s floor, because the client retried until the mock ran out of responses.

**Unchanged:** the existing Groq retry tests (a busy service, a persistent rate limit) and the existing panel tests.

**Green:**

| Suite | Result |
|---|---|
| Backend | 391 passed, 4 skipped (opt-in real models and absent private fixtures); 93% coverage; ruff clean |
| Frontend | 94 passed; tsc and build clean |

## Photos per request (follow-up, same issue)

`SELECTIQ_REASONER_PHOTOS_PER_REQUEST` (P, 1–36, default **30**) caps how many photos one Groq request carries:
- A gallery of P or fewer photos keeps the single combined call.
- Larger galleries use a rubric over P representatives plus balanced batches of at most P photos.
- Requests needed: `1 + ceil(N / P)`.

**Why 30:**
- It's the measured free-tier-safe size.
- It keeps the 30-photo showcase gallery in one fast request.
- A paid tier with a higher per-minute limit can use 36, with no code change.

**Other changes in this follow-up:**
- An HTTP 413 now fails as `request_too_large`, with a message naming the setting.
- Provider messages shown to photographers no longer include Groq's organization ID or upgrade pitch.

Tests are in `tests/integration/test_photos_per_request.py`. Red: 10 of 13 failed. The 3 that passed are configurations the old code already handled, kept as regression guards.

## Real-Groq validation

`scripts/benchmark_batched_review.py --real-groq --sizes N [--photos-per-request P]` ran with synthetic images, free tier `qwen/qwen3.8-27b`, on 2026-11-30:

| Photos | Photos per request | Requests | Largest request (input tokens) | Rate-limit waits | Result |
|---|---|---|---|---|---|
| 30 | 30 (single call) | 1 | 4,095 | none | `completed` |
| 100 | 36 (before the follow-up) | 4 | not recorded | 1, 58 s | `partial`: batch 0 succeeded after the wait; batches 1 and 2 failed with **HTTP 413** |
| 100 | **30** | 5 | 4,575 | 4, 217 s total | **`completed`**: all 100 photos scored, exactly K, about 3.9 minutes |

## Findings: a request size limit that waiting can't solve

The HTTP 413 message was "Request too large … ITPM: Limit 7000, Requested 7067". Groq estimated a review request of about 34 photos on three full contact sheets at about 7,050 input tokens. That's more than the free tier's whole per-minute allowance, so it is refused on that tier, whatever the wait. Batches in the 37-photo run held about 18 photos on two sheets and fitted.

**Implications:**
- **30 photos or fewer (the showcase setting):** one request. It has worked in every real run, but it sits close to the same ceiling, so it should be watched.
- **Resolved by the photos-per-request setting above:** at 30 photos per request, the 100-photo gallery completed on the free tier.
- **Groq's estimate is not its billing.** It refused requests of about 34 photos as 7,067 tokens, then billed at most 4,575 at 30 photos. The safe size was therefore measured rather than calculated. Keep `SELECTIQ_REASONER_PHOTOS_PER_REQUEST` at 30 or lower on the free tier.
- **Large galleries are slow on the free tier.** Each request after the first waits about 50–60 s, so 100 photos took about 4 minutes and 300 would take about 10. A paid tier removes most of that wait.
