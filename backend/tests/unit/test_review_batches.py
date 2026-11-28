"""B-01: plan bounded, similarity-aware Groq review batches for any gallery size."""

import math
import random

import numpy as np
import pytest

from selectiq.domain.models import PhotoNote
from selectiq.intelligence.review_batches import (
    BatchCandidate,
    merge_review_notes,
    plan_review_batches,
)

CAPACITY = 36


def one_hot(index: int, dimension: int = 512) -> np.ndarray:
    vector = np.zeros(dimension, dtype=np.float32)
    vector[index] = 1.0
    return vector


def singletons(count: int) -> list[BatchCandidate]:
    return [
        BatchCandidate(
            photo_id=f"id-{index:03d}",
            sort_key=(f"photo-{index:03d}.jpg",),
            content_hash=f"hash-{index:03d}",
            vector=one_hot(index),
        )
        for index in range(count)
    ]


def flatten(batches) -> list[str]:
    return [photo_id for batch in batches for photo_id in batch]


def batch_of(plan, photo_id: str) -> int:
    return next(index for index, batch in enumerate(plan.batches) if photo_id in batch)


@pytest.mark.parametrize(("count", "expected_batches"), [(1, 1), (36, 1), (37, 2), (100, 3), (300, 9)])
def test_every_photo_is_planned_exactly_once_within_capacity(count, expected_batches) -> None:
    candidates = singletons(count)

    plan = plan_review_batches(candidates, capacity=CAPACITY)

    planned = flatten(plan.batches)
    assert sorted(planned) == sorted(c.photo_id for c in candidates)
    assert len(planned) == len(set(planned))
    assert len(plan.batches) == expected_batches == math.ceil(count / CAPACITY)
    assert all(1 <= len(batch) <= CAPACITY for batch in plan.batches)


def test_thirty_seven_photos_are_split_into_balanced_batches() -> None:
    sizes = sorted(len(batch) for batch in plan_review_batches(singletons(37), CAPACITY).batches)

    assert sizes == [18, 19]


def test_final_partial_batch_is_allowed() -> None:
    plan = plan_review_batches(singletons(300), CAPACITY)

    sizes = [len(batch) for batch in plan.batches]
    assert sum(sizes) == 300
    assert min(sizes) < CAPACITY
    assert max(sizes) <= CAPACITY


def test_exact_duplicates_share_a_batch_even_when_their_names_are_far_apart() -> None:
    candidates = singletons(80)
    twin = candidates[79]
    candidates[79] = BatchCandidate(twin.photo_id, ("zzz-last.jpg",), candidates[0].content_hash, None)

    plan = plan_review_batches(candidates, CAPACITY)

    assert batch_of(plan, "id-000") == batch_of(plan, "id-079")
    assert any({"id-000", "id-079"} <= set(group) for group in plan.groups)


def test_near_duplicate_embeddings_are_grouped_into_one_batch() -> None:
    candidates = singletons(80)
    burst = one_hot(0) * 0.99 + one_hot(1) * 0.1
    for index in (5, 41, 77):  # spread across what would otherwise be different batches
        old = candidates[index]
        candidates[index] = BatchCandidate(
            old.photo_id, old.sort_key, old.content_hash, burst / np.linalg.norm(burst)
        )

    plan = plan_review_batches(candidates, CAPACITY)

    assert len({batch_of(plan, f"id-{index:03d}") for index in (5, 41, 77)}) == 1


def test_dissimilar_photos_are_not_grouped() -> None:
    plan = plan_review_batches(singletons(50), CAPACITY)

    assert all(len(group) == 1 for group in plan.groups)


def test_a_group_larger_than_a_batch_is_split_without_losing_photos() -> None:
    same = one_hot(0)
    candidates = [
        BatchCandidate(f"id-{index:03d}", (f"burst-{index:03d}.jpg",), f"h{index}", same)
        for index in range(80)
    ]

    plan = plan_review_batches(candidates, CAPACITY)

    assert sorted(flatten(plan.batches)) == sorted(c.photo_id for c in candidates)
    assert all(len(batch) <= CAPACITY for batch in plan.batches)


def test_grouping_is_optional_when_embeddings_are_missing() -> None:
    candidates = [
        BatchCandidate(c.photo_id, c.sort_key, c.content_hash, None) for c in singletons(40)
    ]

    plan = plan_review_batches(candidates, CAPACITY)

    assert sorted(flatten(plan.batches)) == sorted(c.photo_id for c in candidates)
    assert len(plan.batches) == 2


def test_input_order_does_not_change_the_plan() -> None:
    candidates = singletons(120)
    shuffled = candidates[:]
    random.Random(7).shuffle(shuffled)

    assert plan_review_batches(shuffled, CAPACITY) == plan_review_batches(candidates, CAPACITY)


def test_representatives_are_bounded_unique_and_deterministic() -> None:
    plan = plan_review_batches(singletons(300), CAPACITY)

    representatives = plan.representatives(CAPACITY)

    assert len(representatives) == CAPACITY
    assert len(set(representatives)) == CAPACITY
    assert representatives == plan_review_batches(singletons(300), CAPACITY).representatives(36)


def test_capacity_must_be_positive() -> None:
    with pytest.raises(ValueError):
        plan_review_batches(singletons(3), capacity=0)


def test_duplicate_photo_ids_are_rejected() -> None:
    candidates = singletons(3)
    with pytest.raises(ValueError, match="duplicate"):
        plan_review_batches([*candidates, candidates[0]], CAPACITY)


def test_merging_notes_ignores_batch_completion_order() -> None:
    first = (PhotoNote("id-002", "boost", "Sharp."), PhotoNote("id-001", "penalize", "Blurred."))
    second = (PhotoNote("id-040", "boost", "Peak action."),)

    forward = merge_review_notes([(0, first), (1, second)])
    backward = merge_review_notes([(1, second), (0, first)])

    assert forward == backward
    assert [note.photo_id for note in forward] == ["id-001", "id-002", "id-040"]


def test_merging_rejects_a_photo_noted_by_two_batches() -> None:
    with pytest.raises(ValueError, match="more than one batch"):
        merge_review_notes(
            [(0, (PhotoNote("id-1", "boost", "A."),)), (1, (PhotoNote("id-1", "boost", "B."),))]
        )


def test_representatives_fill_the_rubric_request_when_groups_are_few_and_large() -> None:
    candidates = []
    for group in range(3):  # three bursts of 40 near-identical frames each
        for frame in range(40):
            candidates.append(
                BatchCandidate(
                    f"id-{group}-{frame:02d}", (f"g{group}-{frame:02d}.jpg",), f"h{group}-{frame}",
                    one_hot(group),
                )
            )

    plan = plan_review_batches(candidates, CAPACITY)
    representatives = plan.representatives(CAPACITY)

    assert len(plan.groups) == 3
    assert len(representatives) == CAPACITY == len(set(representatives))
    assert {pid.split("-")[1] for pid in representatives} == {"0", "1", "2"}
    assert representatives[:3] == tuple(group[0] for group in plan.groups)
