#!/usr/bin/env python3
"""B-17: compare fixed-size culls on a local, permissioned JPEG gallery."""

import argparse
import json
import tempfile
from contextlib import ExitStack
from itertools import combinations
from math import comb, isfinite
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from PIL import Image, ImageOps
from selectiq.application.comparison_service import ComparisonService
from selectiq.application.preference_service import PreferenceService
from selectiq.application.project_service import PhotoUpload, ProjectService
from selectiq.domain.models import PhotoSignals
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.image_store import LocalImageStore
from selectiq.infrastructure.model_adapters import OpenClipVisualEncoder
from selectiq.infrastructure.project_repository import (
    Base,
    SqlProjectRepository,
    create_session_factory,
)
from selectiq.infrastructure.reasoners import GroqBriefReasoner
from selectiq.infrastructure.settings import Settings
from selectiq.intelligence.brief_interpreter import BriefInterpreter
from selectiq.intelligence.curator import evidence_weighted, propose
from selectiq.intelligence.feature_extractor import FeatureExtractor
from selectiq.intelligence.pair_selector import DeterministicPairSelector
from selectiq.intelligence.preference_model import PairwisePreferenceModel
from selectiq.intelligence.review_batches import DEFAULT_SIMILARITY_THRESHOLD


class Usage:
    def __init__(self, reasoner):
        self.reasoner = reasoner
        self.provider = reasoner.provider
        self.model_name = reasoner.model_name
        self.requests = 0
        self.tokens = []

    def interpret(self, request):
        self.requests += 1
        response = self.reasoner.interpret(request)
        self.tokens.append((response.input_tokens, response.output_tokens))
        return response

    def cost(self, rates):
        if rates is None or len(self.tokens) != self.requests:
            return None
        if any(value is None for pair in self.tokens for value in pair):
            return None
        return round(sum(a * rates[0] + b * rates[1] for a, b in self.tokens) / 1e6, 8)


def sharpness(path):
    with Image.open(path) as image:
        preview = ImageOps.exif_transpose(image).convert("L")
        preview.thumbnail((1024, 1024))
        return float(cv2.Laplacian(np.asarray(preview), cv2.CV_64F).var())


def run(args, root):
    paths = sorted(
        p
        for p in args.gallery.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".jpg", ".jpeg"}
        and not p.name.startswith(".")
    )
    names = {path.name for path in paths}
    n, k = len(paths), args.target
    if not 10 <= n <= 300 or not 1 <= k < n:
        raise ValueError(
            "Use 10–300 JPEGs and a positive target smaller than the gallery."
        )
    labels = json.loads(args.labels.read_text()) if args.labels else {}
    if not isinstance(labels, dict) or labels.keys() - {
        "human_keep",
        "pair_winners",
        "external_keep",
    }:
        raise ValueError(
            "Expected a JSON object with human_keep, pair_winners, or external_keep."
        )
    for field, picks in labels.items():
        length = 5 if field == "pair_winners" else k
        if (
            not isinstance(picks, list)
            or len(picks) != length
            or not all(isinstance(pick, str) and pick in names for pick in picks)
            or (field != "pair_winners" and len(set(picks)) != length)
        ):
            raise ValueError(
                f"{field} needs {length} valid filenames (distinct for a cull)."
            )

    setup = perf_counter()
    database = create_session_factory(f"sqlite:///{root / 'bench.sqlite'}")
    Base.metadata.create_all(database.kw["bind"])
    repo = SqlProjectRepository(database)
    store = LocalImageStore(root, 25 * 1024 * 1024, 60_000_000)
    projects = ProjectService(repo, store, max_gallery_size=n)
    project = projects.create_project().id
    with ExitStack() as stack:
        result = projects.import_photos(
            project,
            [PhotoUpload(p.name, stack.enter_context(p.open("rb"))) for p in paths],
        )
    if result.accepted_count != n:
        raise ValueError(
            "Upload rejected some benchmark images. Fix the gallery before comparing."
        )
    projects.set_prompt_and_target(project, args.brief, k)
    photos = sorted(repo.list_photos(project), key=lambda p: p.original_filename)
    by_name = {p.original_filename: p.id for p in photos}
    by_id = {p.id: p.original_filename for p in photos}
    human = {by_name[name] for name in labels.get("human_keep", [])}
    comparisons = ComparisonService(repo, DeterministicPairSelector(), 5)
    preference_started = perf_counter()
    for winner in labels.get("pair_winners", []):
        pair = comparisons.next_pair(project)
        if by_name[winner] not in {pair.photo_a_id, pair.photo_b_id}:
            raise ValueError(
                f"Pair choice {pair.sequence} is outside the displayed pair."
            )
        comparisons.record_choice(
            project, pair.photo_a_id, pair.photo_b_id, by_name[winner]
        )
    preference_input_seconds = perf_counter() - preference_started
    if args.show_pairs:
        while pair := comparisons.next_pair(project):
            print(by_id[pair.photo_a_id], by_id[pair.photo_b_id], sep="\t")
            comparisons.record_choice(
                project, pair.photo_a_id, pair.photo_b_id, pair.photo_a_id
            )
        return None

    setup_seconds = preference_started - setup
    started = perf_counter()
    sharp = [p.id for p in sorted(photos, key=lambda p: -sharpness(p.working_path))[:k]]
    sharp_seconds = perf_counter() - started
    started = perf_counter()
    encoder = OpenClipVisualEncoder("ViT-B-32", "laion2b_s34b_b79k")
    cache = NumpyEmbeddingCache(root / "cache")
    extractor = FeatureExtractor(repo, cache, encoder)
    if len(extractor.analyze(photos).completed) != n:
        raise ValueError("Some photos did not embed.")
    relevance = extractor.score_prompt(project, args.brief)
    if len(relevance) != n:
        raise ValueError("Some photos did not receive a relevance score.")
    clip_seconds = perf_counter() - started
    features = {p.id: repo.get_feature(p.id) for p in photos}
    vectors = {
        pid: cache.load(f.embedding_path, f.embedding_dimension)
        for pid, f in features.items()
    }
    duplicates = {
        frozenset((a.id, b.id))
        for a, b in combinations(photos, 2)
        if a.content_hash == b.content_hash
        or float(vectors[a.id] @ vectors[b.id]) >= DEFAULT_SIMILARITY_THRESHOLD
    }

    selections = {}

    def row(name, picks, seconds=None, usage=None):
        selections[name] = [by_id[pid] for pid in picks]
        return {
            "system": name,
            "precision_at_k": len(set(picks) & human) / k if human else None,
            "duplicate_pairs": sum(
                frozenset(pair) in duplicates for pair in combinations(picks, 2)
            ),
            "seconds": round(seconds, 3) if seconds is not None else None,
            "groq_requests": usage.requests if usage else 0,
            "groq_cost_usd": usage.cost(args.groq_rates) if usage else 0,
        }

    def rank(guidance=None, preference=None):
        guide = guidance or {}
        scores = preference.scores if preference else {}
        # Fixed filenames give independent runs the same exact-tie rule.
        signals = [
            PhotoSignals(by_id[pid], value, guide.get(pid), scores.get(pid))
            for pid, value in relevance.items()
        ]
        weights = evidence_weighted(preference.comparisons_used if preference else 0)
        return [by_name[item.photo_id] for item in propose(signals, k, weights)]

    started = perf_counter()
    clip = rank()
    rows = [
        {
            "system": "Uniform random (expected)",
            "precision_at_k": k / n if human else None,
            "duplicate_pairs": len(duplicates) * comb(k, 2) / comb(n, 2),
            "seconds": None,
            "groq_requests": 0,
            "groq_cost_usd": 0,
        },
        row("Sharpness (Laplacian)", sharp, setup_seconds + sharp_seconds),
        row("CLIP only", clip, setup_seconds + clip_seconds + perf_counter() - started),
    ]
    if "external_keep" in labels:
        rows.append(
            row("External culler", [by_name[name] for name in labels["external_keep"]])
        )

    status = "not_run"
    requests = None
    if args.real_groq:
        settings = Settings()
        if not settings.groq_api_key:
            raise ValueError("--real-groq requires GROQ_API_KEY.")
        requests = Usage(
            GroqBriefReasoner(
                settings.groq_api_key,
                settings.groq_model,
                settings.reasoner_timeout_seconds,
                rate_limit_max_wait_seconds=settings.reasoner_rate_limit_max_wait_seconds,
            )
        )
        interpreter = BriefInterpreter(
            repo, cache, encoder, requests, photos_per_request=30
        )
        started = perf_counter()
        interpretation = interpreter.run(project)
        guided_seconds = setup_seconds + clip_seconds + perf_counter() - started
        status = interpretation.status
        if status == "completed":
            started = perf_counter()
            guide = {
                e.photo_id: e.guided_score for e in interpreter.ranking(project).entries
            }
            guided = rank(guide)
            rows.append(
                row(
                    "CLIP + Groq",
                    guided,
                    guided_seconds + perf_counter() - started,
                    requests,
                )
            )
            if "pair_winners" in labels:
                started = perf_counter()
                prefs = PreferenceService(
                    repo, cache, PairwisePreferenceModel()
                ).scores(project)
                full = rank(guide, prefs)
                rows.append(
                    row(
                        "Full SelectIQ",
                        full,
                        guided_seconds
                        + preference_input_seconds
                        + perf_counter()
                        - started,
                        requests,
                    )
                )
    if args.private_selections:
        with args.private_selections.open("x") as output:
            json.dump(selections, output, indent=2)
    return {
        "photos": n,
        "target": k,
        "device": str(encoder.device),
        "groq_status": status,
        "groq_model": requests.model_name if requests else None,
        "groq_error": interpretation.error_code if requests else None,
        "groq_requests_attempted": requests.requests if requests else 0,
        "systems": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gallery", type=Path)
    parser.add_argument("--brief", required=True)
    parser.add_argument("--target", type=int, required=True)
    parser.add_argument(
        "--labels", type=Path, help="Private reference cull and A/B choices JSON"
    )
    parser.add_argument(
        "--show-pairs", action="store_true", help="Print private A/B filenames only"
    )
    parser.add_argument(
        "--private-selections",
        type=Path,
        help="New local file for building anonymized blind-review sets",
    )
    parser.add_argument(
        "--real-groq",
        action="store_true",
        help="Send reduced contact sheets of an approved gallery to Groq",
    )
    parser.add_argument(
        "--groq-rates",
        nargs=2,
        type=float,
        metavar=("INPUT", "OUTPUT"),
        help="USD per million tokens, or 0 0 for a confirmed free tier",
    )
    args = parser.parse_args()
    if args.show_pairs and (args.labels or args.real_groq or args.private_selections):
        parser.error("--show-pairs is a separate local step.")
    if args.groq_rates is not None and any(
        rate < 0 or not isfinite(rate) for rate in args.groq_rates
    ):
        parser.error("--groq-rates must be finite and nonnegative.")
    try:
        with tempfile.TemporaryDirectory(prefix="selectiq-quality-") as tmp:
            result = run(args, Path(tmp))
        if result is not None:
            print(json.dumps(result, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
