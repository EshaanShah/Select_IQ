"""B-01: plan bounded Groq review batches that keep similar photographs together.

A Groq request carries at most three contact sheets of twelve photos, so one request can
review at most 36 photos. Larger galleries are split into batches of at most that size.
Before splitting, photographs are grouped: identical files (same content hash) and
near-duplicates (CLIP image embeddings with cosine similarity at or above a threshold,
which catches burst frames) form one group, and a group is kept inside one batch unless
it is larger than a whole batch. Grouping only improves which photos the model sees side
by side; when embeddings are missing every photo simply forms its own group.

The plan depends only on each photo's stable sort key, content hash, and embedding, never
on upload order or on the order in which batches later finish.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from selectiq.domain.models import PhotoNote

DEFAULT_SIMILARITY_THRESHOLD = 0.95


@dataclass(frozen=True, slots=True, eq=False)
class BatchCandidate:
    photo_id: str
    sort_key: tuple[str, ...]
    content_hash: str
    vector: np.ndarray | None


@dataclass(frozen=True, slots=True)
class ReviewPlan:
    batches: tuple[tuple[str, ...], ...]
    groups: tuple[tuple[str, ...], ...]

    def representatives(self, limit: int) -> tuple[str, ...]:
        """Up to `limit` photos for the rubric request, covering as many groups as possible.

        Every group contributes its first photo before any group contributes a second; with
        more groups than slots, the groups are sampled evenly. With few large groups, the
        remaining slots are filled round-robin so the rubric still sees a full request.
        """
        heads = tuple(group[0] for group in self.groups)
        if len(heads) >= limit:
            step = len(heads) / limit
            return tuple(heads[int(index * step)] for index in range(limit))
        chosen = list(heads)
        depth = 1
        while len(chosen) < limit and any(len(group) > depth for group in self.groups):
            for group in self.groups:
                if len(group) > depth and len(chosen) < limit:
                    chosen.append(group[depth])
            depth += 1
        return tuple(chosen)


def plan_review_batches(
    candidates: Sequence[BatchCandidate],
    capacity: int,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> ReviewPlan:
    if capacity < 1:
        raise ValueError("Batch capacity must be at least one photograph.")
    if len({c.photo_id for c in candidates}) != len(candidates):
        raise ValueError("Cannot plan review batches with duplicate photo IDs.")
    if not candidates:
        return ReviewPlan((), ())
    ordered = sorted(candidates, key=lambda c: (c.sort_key, c.photo_id))
    groups = _group(ordered, similarity_threshold)
    batches = _pack(groups, capacity)
    return ReviewPlan(
        batches=tuple(tuple(ordered[i].photo_id for i in batch) for batch in batches),
        groups=tuple(tuple(ordered[i].photo_id for i in group) for group in groups),
    )


def merge_review_notes(batches: Iterable[tuple[int, Sequence[PhotoNote]]]) -> tuple[PhotoNote, ...]:
    """Combine per-batch notes into one gallery-wide set, independent of completion order."""
    merged: dict[str, PhotoNote] = {}
    for _, notes in sorted(batches, key=lambda item: item[0]):
        for note in notes:
            if note.photo_id in merged:
                raise ValueError(f"Photo {note.photo_id} was noted by more than one batch.")
            merged[note.photo_id] = note
    return tuple(merged[photo_id] for photo_id in sorted(merged))


def _group(ordered: Sequence[BatchCandidate], threshold: float) -> list[list[int]]:
    parent = list(range(len(ordered)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(a: int, b: int) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[max(root_a, root_b)] = min(root_a, root_b)

    first_with_hash: dict[str, int] = {}
    for index, candidate in enumerate(ordered):
        if candidate.content_hash in first_with_hash:
            union(first_with_hash[candidate.content_hash], index)
        else:
            first_with_hash[candidate.content_hash] = index

    with_vectors = [i for i, c in enumerate(ordered) if c.vector is not None and c.vector.size]
    dimensions = {ordered[i].vector.size for i in with_vectors}
    if len(with_vectors) > 1 and len(dimensions) == 1:
        matrix = np.stack([ordered[i].vector.astype(np.float32) for i in with_vectors])
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = matrix / np.where(norms == 0, 1.0, norms)
        similar = np.triu(matrix @ matrix.T >= threshold, k=1)
        for a, b in np.argwhere(similar):
            union(with_vectors[a], with_vectors[b])

    members: dict[int, list[int]] = {}
    for index in range(len(ordered)):
        members.setdefault(find(index), []).append(index)
    return sorted(members.values(), key=lambda group: group[0])


def _pack(groups: list[list[int]], capacity: int) -> list[list[int]]:
    """First-fit-decreasing into the fewest balanced batches, never above capacity."""
    total = sum(len(group) for group in groups)
    count = math.ceil(total / capacity)
    soft_limit = math.ceil(total / count)
    chunks = [group[start : start + capacity] for group in groups for start in range(0, len(group), capacity)]
    placement = sorted(range(len(chunks)), key=lambda c: (-len(chunks[c]), chunks[c][0]))
    bins: list[list[int]] = [[] for _ in range(count)]  # chunk indexes per batch
    sizes = [0] * count

    for chunk in placement:
        size = len(chunks[chunk])
        target = next((b for b in range(len(bins)) if sizes[b] + size <= soft_limit), None)
        if target is None:
            target = next((b for b in range(len(bins)) if sizes[b] + size <= capacity), None)
        if target is None:
            bins.append([])
            sizes.append(0)
            target = len(bins) - 1
        bins[target].append(chunk)
        sizes[target] += size

    batches = [
        [member for chunk in sorted(chunk_ids, key=lambda c: chunks[c][0]) for member in chunks[chunk]]
        for chunk_ids in bins
        if chunk_ids
    ]
    return sorted(batches, key=lambda batch: batch[0])
