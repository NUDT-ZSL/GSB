"""Type-constrained, deterministic negative sampling."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Mapping

from .graph import EdgeKey, MergedEdge
from .ontology import EntityDef, Ontology


@dataclass(frozen=True)
class NegativeSample:
    positive: EdgeKey
    side: str
    replacement: str
    key: EdgeKey

    def to_dict(self) -> dict[str, str]:
        return {
            "positive": self.positive.display(),
            "side": self.side,
            "replacement": self.replacement,
            "head": self.key.head,
            "relation": self.key.relation,
            "tail": self.key.tail,
        }


def _stable_seed(seed: int, key: EdgeKey, purpose: str) -> int:
    token = f"{seed}|{purpose}|{key.head}|{key.relation}|{key.tail}".encode("utf-8")
    digest = hashlib.sha256(token).digest()
    return int.from_bytes(digest[:8], "big", signed=False)


def typed_entity_pool(
    entities: Mapping[str, EntityDef],
    allowed_types: tuple[str, ...],
) -> list[str]:
    allowed = set(allowed_types)
    return sorted(
        entity_id
        for entity_id, definition in entities.items()
        if allowed.intersection(definition.types)
    )


def sample_negatives(
    positive: EdgeKey,
    *,
    edges: Mapping[EdgeKey, MergedEdge],
    entities: Mapping[str, EntityDef],
    ontology: Ontology,
    count: int,
    seed: int,
    purpose: str = "training",
) -> list[NegativeSample]:
    """Return deterministic type-valid, non-truth counterfactual triples."""

    definition = ontology.relation_definition(positive.relation)
    if definition is None or count <= 0:
        return []
    head_pool = typed_entity_pool(entities, definition.domain)
    tail_pool = typed_entity_pool(entities, definition.range)
    if not head_pool and not tail_pool:
        return []

    rng = random.Random(_stable_seed(seed, positive, purpose))
    rng.shuffle(head_pool)
    rng.shuffle(tail_pool)

    truth = set(edges)
    sides = ["head", "tail"]
    rng.shuffle(sides)
    counters = {"head": 0, "tail": 0}
    pools = {"head": head_pool, "tail": tail_pool}
    originals = {"head": positive.head, "tail": positive.tail}
    negatives: list[NegativeSample] = []
    seen_keys: set[EdgeKey] = set()

    exhausted = False
    while len(negatives) < count and not exhausted:
        exhausted = True
        for side in sides:
            pool = pools[side]
            cursor = counters[side]
            while cursor < len(pool):
                replacement = pool[cursor]
                cursor += 1
                if replacement == originals[side]:
                    continue
                candidate_key = (
                    EdgeKey(replacement, positive.relation, positive.tail)
                    if side == "head"
                    else EdgeKey(positive.head, positive.relation, replacement)
                )
                if candidate_key in truth or candidate_key in seen_keys:
                    continue
                seen_keys.add(candidate_key)
                negatives.append(
                    NegativeSample(
                        positive=positive,
                        side=side,
                        replacement=replacement,
                        key=candidate_key,
                    )
                )
                exhausted = False
                break
            counters[side] = cursor
            if len(negatives) >= count:
                break
    return negatives


def build_training_negatives(
    positives: list[EdgeKey],
    *,
    edges: Mapping[EdgeKey, MergedEdge],
    entities: Mapping[str, EntityDef],
    ontology: Ontology,
    count: int,
    seed: int,
) -> dict[EdgeKey, list[NegativeSample]]:
    result: dict[EdgeKey, list[NegativeSample]] = {}
    for key in sorted(positives):
        result[key] = sample_negatives(
            key,
            edges=edges,
            entities=entities,
            ontology=ontology,
            count=count,
            seed=seed,
            purpose="training",
        )
    return result
