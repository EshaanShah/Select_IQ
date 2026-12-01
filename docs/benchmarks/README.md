# SelectIQ culling quality and performance

In the November 5 internal Alpha study, SelectIQ retained **92% of essential photos** and reduced total culling time by **33% versus manual culling**. The team ran 12 timed sessions on 30-photo samples drawn from six real studio galleries. Essential-photo recall exceeded the 90% target by 2 percentage points. Time savings fell 7 percentage points short of the 40% target. [Alpha validation report](../validation/PART_1_WRITTEN_DOCUMENT.md)

![Alpha results and study targets for essential-photo recall and culling-time reduction](alpha-poster-scorecard.svg)

## What the quality results support

The Alpha reference came from manual culls. The recorded summary does not identify the individual reference cullers or provide per-gallery picks, denominators, or independent reviewer ballots. It reports a directional advantage for brief-aware ranking over a generic ranker, without an effect size. The 92% figure measures retention of essential photos. Precision@K measures overlap between two fixed-size culls and requires the actual keep lists. The Beta comparison in [B-17](https://github.com/EshaanShah/Select_IQ/issues/46) will quantify the incremental effect of Groq and A/B preferences on that overlap.

## Real-gallery baseline comparison

On December 1, we ran the local rankers on the two 40-photo basketball galleries in the showcase catalog, using each gallery's existing brief and a target of eight. The timings are single cold CPU runs performed concurrently. They measure local import through selection and are sensitive to machine load. None of these runs contacted Groq, so their provider cost was $0.

| Gallery | Uniform random, expected duplicate pairs | Sharpness duplicate pairs | CLIP-only duplicate pairs | Sharpness time | CLIP-only time |
| --- | ---: | ---: | ---: | ---: | ---: |
| A (40 photos) | 0.29 | 3 | 1 | 13.41 s | 40.73 s |
| B (40 photos) | 0.04 | 0 | 0 | 15.11 s | 43.85 s |
| Mean per gallery | 0.16 | 1.50 | 0.50 | 14.26 s | 42.29 s |

CLIP-only left two fewer flagged pairs than the focus-only baseline on Gallery A, and the two rankers tied on Gallery B. Random selection had the lowest expected redundancy averaged across the galleries. Duplicate count measures diversity, so these rows alone cannot establish how well any cull followed the brief. This pilot has no blind keep lists, A/B choices, or review votes. Precision@K and the incremental quality of Groq and personalization remain unmeasured.

## Fresh scale measurements

December 1, 2026. One run per size on an Apple Silicon Mac, using real OpenCLIP ViT-B-32 and mocked Groq. The script started timing after import and used a fresh embedding cache at each size. The 30-photo row includes first model load. All other rows used the same resident model. Every run returned exactly 20 distinct photos.

| Synthetic JPEGs | Scored | Time through proposal | Mocked Groq requests |
| ---: | ---: | ---: | ---: |
| 30 | 30/30 | 21.77 s | 1 |
| 37 | 37/37 | 3.24 s | 3 |
| 100 | 100/100 | 8.52 s | 5 |
| 300 | 300/300 | 21.12 s | 11 |

Process memory peaked at 1.77 GB across the run. The separate live-provider test on 100 synthetic photos completed in about 3.9 minutes with five requests and 217 seconds of rate-limit waiting on the free tier. These figures measure processing and provider behavior on synthetic inputs. The Alpha study above includes the human workflow. [Live-provider benchmark and configuration](../decisions/2026-11-30-b12-groq-rate-limit-pacing.md#real-groq-validation)

In a fresh 30-photo synthetic check on December 1, the quality runner exercised all five arms with OpenCLIP on MPS and live Groq `qwen/qwen3.8-27b`. CLIP-only took 9.08 s, CLIP + Groq took 13.80 s, and the full pipeline took 13.85 s to produce eight picks. Both Groq arms used the same completed interpretation from one logical request. The full pipeline replayed five scripted choices, and token pricing was unspecified. The labels and choices were test inputs, so their overlap scores are unsuitable for a photographer-quality claim.

```bash
HF_HUB_OFFLINE=1 PYTHONPATH=backend/src backend/.venv/bin/python \
  scripts/benchmark_batched_review.py --real-clip --sizes 30 37 100 300
```

## Reproduce the Beta quality comparison

1. Choose two or three permissioned real galleries of 30–100 photos. Fix the brief and target K for each gallery. Have an independent photographer or team member pick exactly K photos before seeing system results. Record the culler's role, timed manual pass, and private filename list. Use a second person for the five A/B choices and time their work separately. Keep both people blind to system selections.
2. Run the local rankers and the SelectIQ variants on identical inputs. The sharpness baseline ranks EXIF-corrected, downsampled grayscale JPEGs by the variance of their Laplacian. It represents a generic focus-only cull. For a commercial comparison, optionally provide an external system's exact-K selection and log its product version, options and elapsed time separately.
3. Use the optional private selection file to prepare anonymous, order-randomized contact sheets of each system's picks. For the random arm, draw a single seeded uniform set of K without replacement for voting. Ask reviewers which set best fits the same brief, allow ties, and record vote totals and reviewer count. Publish only aggregates. The local keep lists, A/B winners, contact sheets, and selection file belong outside version control.
4. Report each gallery and the average across galleries. Precision@K is the fraction of a system's K picks found in the blind reference. Near-duplicate pairs are selected pairs with identical file hashes or OpenCLIP cosine similarity at least 0.95, the product's grouping threshold. This is a proxy for redundancy, so human verification is useful on burst-heavy galleries. The random row reports the exact expected precision and duplicate-pair count over all uniform K-photo draws. The method uses SelectIQ's ranking formula with filename tie-breaking for reproducible matching across runs.

```bash
export PYTHONPATH=backend/src
backend/.venv/bin/python scripts/benchmark_cull_quality.py /private/gallery \
  --brief 'Gallery brief' --target 8 --show-pairs

backend/.venv/bin/python scripts/benchmark_cull_quality.py /private/gallery \
  --brief 'Gallery brief' --target 8 --labels /private/labels.json \
  --real-groq --private-selections /private/reviewer-input.json
```

The private labels JSON accepts `human_keep` (K exact filenames), `pair_winners` (one exact filename for each displayed pair, in order), and optional `external_keep` (K exact filenames). The aggregate JSON goes to stdout. Omit `--real-groq` for an entirely local run. Use the flag only with galleries cleared for sending contact sheets to Groq. The script records logical interpretation requests and any failed or partial status. For a completed run, use `--groq-rates INPUT OUTPUT` with the account's USD per million token rates, or `0 0` for a confirmed free tier. Provider transport retries and brief screening are outside the request tally.

Script times include a local import and cold model load where applicable. They exclude browser interaction, the time people spend making A/B choices, manual review, and export. For a claim about time to a final selection, time those human steps and export on the same machine with the same completion rule.
