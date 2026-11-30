# B-12: Wait out Groq's per-minute rate limit

**Date:** 2026-11-30 · **Issue:** #41 · **Status:** implemented. Real Groq at 100 photos showed a separate request-size limit; see Findings.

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

## Real-Groq validation

`scripts/benchmark_batched_review.py --real-groq --sizes 100` ran with synthetic images, free tier `qwen/qwen3.8-27b`, on 2026-11-30:

| Photos | Requests | Rate-limit waits | Result |
|---|---|---|---|
| 100 | 4 (1 rubric + 3 batches) | 1 wait, 58 s | `partial`: batch 0 succeeded after the wait; batches 1 and 2 failed with **HTTP 413** |

## Findings: a request size limit that waiting can't solve

The HTTP 413 message was "Request too large … ITPM: Limit 7000, Requested 7067". A review request of about 34 photos on three full contact sheets needs about 7,050 input tokens. That's more than the free tier's whole per-minute allowance, so it can never succeed on that tier, whatever the wait. Batches in the 37-photo run held about 18 photos on two sheets, used about 4.5k tokens, and so fitted.

**Implications:**
- **30 photos or fewer (the showcase setting):** one request. It has worked in every real run, but it sits close to the same ceiling, so it should be watched.
- **More than 36 photos on the free tier:** requests need to be smaller, for example at most 24 photos (two sheets) per request, which means more requests. Alternatively, use smaller sheet images, or a paid tier with a higher ITPM limit. This is a follow-up decision, not part of this change.
- **Groq's 413 message includes the organization ID** and is stored as the batch error, so the UI shows it. Consider stripping account details from provider messages before showing them.
