# How SelectIQ Works Underneath

SelectIQ is a local-first photo-culling system: a React browser workflow calls a FastAPI backend, which stores project state in SQLite, keeps uploaded JPEGs on the local filesystem, and combines pretrained vision embeddings, bounded multimodal reasoning, and the photographer's own A/B choices into an auditable, exactly sized proposal. The browser never ranks photographs and never receives provider credentials; the backend owns validation, model execution, persistence, and selection.

![SelectIQ system architecture](assets/technical-architecture.svg)

## Architecture and runtime

The frontend is React 19 + TypeScript + Vite. `App.tsx` coordinates the upload → direction → analysis → comparison → review flow, while `shared/api/client.ts` is the single HTTP boundary. In local development Vite and FastAPI run separately; for the public showcase, FastAPI serves the compiled frontend so the anonymous visitor cookie remains first-party. The UI polls project status while analysis runs and requests screen-sized renditions for comparisons rather than transferring full originals.

FastAPI routes are deliberately thin. They validate HTTP contracts and delegate to application services for projects, analysis, comparisons, recommendations, and feedback. Those services operate on provider-independent domain objects. Replaceable details—SQLite/SQLAlchemy repositories, the local image store, OpenCLIP, Groq, and environment settings—live behind infrastructure boundaries. Dependencies are assembled once through cached factories in `api/dependencies.py`.

Every browser receives a random HttpOnly, SameSite=Lax visitor cookie. The server stores only its SHA-256 hash and adds owner filtering to project queries. Consequently, another visitor sees the same `404` for a foreign project as for a nonexistent one. Data is split by responsibility: SQLite stores metadata, model results, comparisons, proposal versions, removals, and feedback; `var/projects/` stores validated source copies and derived JPEGs; `var/cache/` stores normalized NumPy embeddings; and `var/exports/` stores generated CSVs. Deleting a project removes both its database rows and filesystem artifacts.

Uploads are streamed in 1 MB chunks, capped by file size and decoded-pixel limits, checked as real JPEG/MPO content with Pillow, hashed with SHA-256, and atomically moved from a staging file. EXIF-corrected 512 px thumbnails and 1600 px comparison images are generated once and reused. The public client further splits uploads into request bodies of at most 40 MB.

## From photographs to a proposal

![SelectIQ analysis and selection flow](assets/selection-pipeline.svg)

Analysis runs in a single background worker so concurrent requests cannot load competing model jobs. OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`) produces one normalized vector per image, using Apple Metal (MPS) when available and CPU otherwise. The same encoder embeds the creative brief. Their cosine similarity becomes the first signal, **prompt relevance**. Embeddings are versioned and cached, so unchanged images and prompts avoid repeated inference. A separate worker prepares display renditions while provider interpretation is running.

The brief first passes local length/content checks and, when enabled, a short injection/gibberish/harm screen. Groq then receives the brief, target, relevance values, and low-resolution labeled contact sheets—not original files. For up to the configured per-request capacity (30 by default), one response returns a summary, descriptors to favor/avoid, and optional photo notes. Larger galleries first get one shared rubric, then deterministic batches. Exact duplicates and images with CLIP cosine similarity ≥ 0.95 stay together so burst frames are judged side by side. Each batch is bounded, retryable, and subject to an overall per-project call limit.

Provider output is accepted only after strict schema and photo-label validation. Favor/avoid descriptors are embedded locally, giving each photo an auditable guidance score:

`guidance = mean(similarity to favor descriptors) − mean(similarity to avoid descriptors) ± 0.05 note adjustment`

If Groq is unavailable or returns invalid data, CLIP analysis remains valid and SelectIQ falls back to basic relevance. If one large-gallery batch fails, the rubric still scores the whole gallery, per-photo notes are withheld to keep treatment consistent, and only failed batches need retrying.

The comparison stage chooses unused pairs deterministically while minimizing total and maximum prior exposure, spreading the limited comparison budget across the gallery. Each saved winner/loser choice becomes a training vector `winner embedding − loser embedding`. A regularized, no-intercept logistic regression is trained on those differences and their negations; projecting every image embedding onto the learned weight vector yields the third signal, **personal preference**. With no choices, this signal is neutral.

Finally, the curator min-max normalizes prompt relevance, AI guidance, and preference across eligible photos. Missing or constant signals contribute zero. Relevance and guidance each have weight 1.0; preference gains trust with evidence:

`preference weight = 2 × comparisons / (comparisons + 5)`

Thus five choices give preference weight 1.0, and the value approaches—but never exceeds—2.0. Weighted contributions are summed, sorted by descending score, and tied by stable photo ID; the top **K** becomes the exact target-sized proposal. Losing a comparison lowers a score but never hard-excludes a photograph. The proposal persists its model provenance, weights, per-photo contributions, ranks, and version, making the result reproducible and explainable. Review removals are reversible flags on that version, and export writes only the currently selected photo IDs and original filenames.

## Reliability and verification

The system is designed to degrade visibly: failed image analysis excludes only affected photos; failed interpretation removes only the guidance signal; rate-limit waits and partial batches are surfaced to the UI; atomic writes avoid half-created files; and deterministic fake encoders/reasoners support offline tests. Unit tests cover the algorithms, integration tests exercise SQLite + filesystem + services, contract tests lock API behavior, and Playwright drives the complete browser workflow. Runtime limits—gallery size, model choices, batch size, request budgets, CORS origins, cookie security, and visitor rate limits—are environment-configurable in `infrastructure/settings.py`.

The key design choice is that no single model makes the final aesthetic decision. SelectIQ uses foundation models to create evidence, learns project-specific intent from the photographer, and applies a small deterministic curator to produce a traceable result.
