"""A small relation-aware shallow graph embedding model."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .graph import EdgeKey
from .negatives import NegativeSample


@dataclass(frozen=True)
class TrainingConfig:
    dimension: int
    epochs: int
    learning_rate: float
    margin: float
    regularization: float
    seed: int
    negatives_per_positive: int


@dataclass
class TrainingStats:
    positive_count: int
    negative_count: int
    epochs: int
    initial_loss: float
    final_loss: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "epochs": self.epochs,
            "initial_loss": round(self.initial_loss, 10),
            "final_loss": round(self.final_loss, 10),
        }


class EmbeddingModel:
    def __init__(
        self,
        *,
        entity_ids: list[str],
        relation_ids: list[str],
        entity_vectors: np.ndarray,
        relation_vectors: np.ndarray,
        hyperparameters: dict[str, Any],
        training_stats: dict[str, Any] | None = None,
    ) -> None:
        self.entity_ids = list(entity_ids)
        self.relation_ids = list(relation_ids)
        self.entity_index = {entity: idx for idx, entity in enumerate(self.entity_ids)}
        self.relation_index = {relation: idx for idx, relation in enumerate(self.relation_ids)}
        self.entity_vectors = np.asarray(entity_vectors, dtype=np.float64)
        self.relation_vectors = np.asarray(relation_vectors, dtype=np.float64)
        self.hyperparameters = dict(hyperparameters)
        self.training_stats = dict(training_stats or {})
        self._validate_shapes()

    def _validate_shapes(self) -> None:
        if self.entity_vectors.ndim != 2 or self.relation_vectors.ndim != 2:
            raise ValueError("实体和关系向量必须是二维矩阵")
        if self.entity_vectors.shape[0] != len(self.entity_ids):
            raise ValueError("实体向量行数与实体标识数量不一致")
        if self.relation_vectors.shape[0] != len(self.relation_ids):
            raise ValueError("关系向量行数与关系标识数量不一致")
        if self.entity_vectors.shape[1] != self.relation_vectors.shape[1]:
            raise ValueError("实体和关系向量维度不一致")

    @property
    def dimension(self) -> int:
        return int(self.entity_vectors.shape[1])

    def score(self, head: str, relation: str, tail: str) -> float:
        try:
            head_vector = self.entity_vectors[self.entity_index[head]]
            relation_vector = self.relation_vectors[self.relation_index[relation]]
            tail_vector = self.entity_vectors[self.entity_index[tail]]
        except KeyError as exc:
            raise KeyError(f"嵌入快照缺少标识: {exc.args[0]}") from exc
        residual = head_vector + relation_vector - tail_vector
        return float(-np.dot(residual, residual))

    def score_key(self, key: EdgeKey) -> float:
        return self.score(key.head, key.relation, key.tail)

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        metadata = dict(self.hyperparameters)
        metadata["training_stats"] = self.training_stats
        np.savez_compressed(
            target,
            entity_ids=np.asarray(self.entity_ids, dtype=np.str_),
            relation_ids=np.asarray(self.relation_ids, dtype=np.str_),
            entity_vectors=self.entity_vectors,
            relation_vectors=self.relation_vectors,
            hyperparameters=np.asarray(
                json.dumps(metadata, ensure_ascii=False, sort_keys=True)
            ),
        )

    @classmethod
    def load(cls, path: str | Path) -> "EmbeddingModel":
        with np.load(Path(path), allow_pickle=False) as snapshot:
            entity_ids = [str(item) for item in snapshot["entity_ids"].tolist()]
            relation_ids = [str(item) for item in snapshot["relation_ids"].tolist()]
            entity_vectors = np.asarray(snapshot["entity_vectors"], dtype=np.float64)
            relation_vectors = np.asarray(snapshot["relation_vectors"], dtype=np.float64)
            metadata = json.loads(str(snapshot["hyperparameters"].item()))
        stats = metadata.pop("training_stats", {})
        return cls(
            entity_ids=entity_ids,
            relation_ids=relation_ids,
            entity_vectors=entity_vectors,
            relation_vectors=relation_vectors,
            hyperparameters=metadata,
            training_stats=stats,
        )

    def snapshot_summary(self) -> dict[str, Any]:
        return {
            "entity_count": len(self.entity_ids),
            "relation_count": len(self.relation_ids),
            "dimension": self.dimension,
            "hyperparameters": self.hyperparameters,
            "training_stats": self.training_stats,
        }


def _initialize_vectors(
    entity_ids: list[str],
    relation_ids: list[str],
    dimension: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    scale = 0.1
    entity_vectors = rng.normal(0.0, scale, size=(len(entity_ids), dimension))
    relation_vectors = rng.normal(0.0, scale, size=(len(relation_ids), dimension))
    return entity_vectors, relation_vectors


def train_model(
    positives: Iterable[EdgeKey],
    negatives: dict[EdgeKey, list[NegativeSample]],
    *,
    entity_ids: Iterable[str],
    relation_ids: Iterable[str],
    config: TrainingConfig,
) -> EmbeddingModel:
    sorted_entities = sorted(set(entity_ids))
    sorted_relations = sorted(set(relation_ids))
    entity_index = {entity: idx for idx, entity in enumerate(sorted_entities)}
    relation_index = {relation: idx for idx, relation in enumerate(sorted_relations)}
    entity_vectors, relation_vectors = _initialize_vectors(
        sorted_entities, sorted_relations, config.dimension, config.seed
    )

    ordered_positives = sorted(set(positives))
    all_negative_count = sum(len(negatives.get(key, [])) for key in ordered_positives)
    epoch_losses: list[float] = []

    for epoch in range(config.epochs):
        # A mild deterministic decay keeps the tiny sample stable.
        learning_rate = config.learning_rate / (1.0 + 0.05 * epoch)
        total_loss = 0.0
        active_pairs = 0
        for positive in ordered_positives:
            if positive.head not in entity_index or positive.tail not in entity_index:
                continue
            if positive.relation not in relation_index:
                continue
            head_index = entity_index[positive.head]
            relation_index_value = relation_index[positive.relation]
            tail_index = entity_index[positive.tail]
            positive_residual = (
                entity_vectors[head_index]
                + relation_vectors[relation_index_value]
                - entity_vectors[tail_index]
            )
            positive_score = -float(np.dot(positive_residual, positive_residual))

            for sample in negatives.get(positive, []):
                negative = sample.key
                if (
                    negative.head not in entity_index
                    or negative.tail not in entity_index
                    or negative.relation not in relation_index
                ):
                    continue
                negative_head = entity_index[negative.head]
                negative_relation = relation_index[negative.relation]
                negative_tail = entity_index[negative.tail]
                negative_residual = (
                    entity_vectors[negative_head]
                    + relation_vectors[negative_relation]
                    - entity_vectors[negative_tail]
                )
                negative_score = -float(
                    np.dot(negative_residual, negative_residual)
                )
                hinge = config.margin + negative_score - positive_score
                total_loss += max(0.0, hinge)
                active_pairs += 1
                if hinge <= 0.0:
                    continue

                pos_gradient = 2.0 * positive_residual
                neg_gradient = 2.0 * negative_residual
                entity_vectors[head_index] -= learning_rate * pos_gradient
                relation_vectors[relation_index_value] -= learning_rate * pos_gradient
                entity_vectors[tail_index] += learning_rate * pos_gradient
                entity_vectors[negative_head] += learning_rate * neg_gradient
                relation_vectors[negative_relation] += learning_rate * neg_gradient
                entity_vectors[negative_tail] -= learning_rate * neg_gradient

                positive_residual = (
                    entity_vectors[head_index]
                    + relation_vectors[relation_index_value]
                    - entity_vectors[tail_index]
                )
                positive_score = -float(
                    np.dot(positive_residual, positive_residual)
                )

        if config.regularization > 0.0:
            shrink = 1.0 - learning_rate * config.regularization
            entity_vectors *= shrink
            relation_vectors *= shrink
        epoch_losses.append(total_loss / active_pairs if active_pairs else 0.0)

    stats = TrainingStats(
        positive_count=len(ordered_positives),
        negative_count=all_negative_count,
        epochs=config.epochs,
        initial_loss=epoch_losses[0] if epoch_losses else 0.0,
        final_loss=epoch_losses[-1] if epoch_losses else 0.0,
    )
    hyperparameters = {
        "snapshot_version": 1,
        "dimension": config.dimension,
        "epochs": config.epochs,
        "learning_rate": config.learning_rate,
        "margin": config.margin,
        "regularization": config.regularization,
        "seed": config.seed,
        "negatives_per_positive": config.negatives_per_positive,
        "scoring": "negative_squared_l2_of_head_plus_relation_minus_tail",
    }
    return EmbeddingModel(
        entity_ids=sorted_entities,
        relation_ids=sorted_relations,
        entity_vectors=entity_vectors,
        relation_vectors=relation_vectors,
        hyperparameters=hyperparameters,
        training_stats=stats.to_dict(),
    )
