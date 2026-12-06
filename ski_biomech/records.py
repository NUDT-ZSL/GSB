from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SamplePrediction:
    batch_id: str
    fold: int
    config_id: str
    family: str
    sample_id: str
    row_index: int
    true_action: str
    true_grade: str
    pred_action: str
    pred_grade: str
    neighbor_ids: list[str]
    neighbor_sims: list[float]
    neighbor_actions: list[str]
    neighbor_grades: list[str]
    grade_votes: dict[str, int] = field(default_factory=dict)
    action_votes: dict[str, int] = field(default_factory=dict)
    grade_weighted: dict[str, float] = field(default_factory=dict)
    action_weighted: dict[str, float] = field(default_factory=dict)

    @property
    def grade_correct(self) -> bool:
        return self.pred_grade == self.true_grade

    @property
    def action_correct(self) -> bool:
        return self.pred_action == self.true_action

    def vote_margin(self, label_kind: str = "grade") -> int:
        votes = self.grade_votes if label_kind == "grade" else self.action_votes
        if not votes:
            return 0
        counts = sorted(votes.values(), reverse=True)
        return counts[0] - (counts[1] if len(counts) > 1 else 0)


def distribution(labels: list[str]) -> dict[str, int]:
    dist: dict[str, int] = {}
    for label in labels:
        dist[str(label)] = dist.get(str(label), 0) + 1
    return dict(sorted(dist.items()))


def dist_share(dist: dict[str, int], key: str) -> float:
    total = sum(dist.values())
    return dist.get(key, 0) / total if total else 0.0


def consensus_map(champ_predictions: dict[str, list[SamplePrediction]]) -> dict[str, dict[str, SamplePrediction]]:
    return {
        config_id: {pred.sample_id: pred for pred in preds}
        for config_id, preds in champ_predictions.items()
    }


def serialize_prediction_rows(batch_id: str, preds: list[SamplePrediction]) -> list[dict[str, Any]]:
    rows = []
    for p in preds:
        rows.append(
            {
                "batch_id": batch_id,
                "fold": p.fold,
                "config_id": p.config_id,
                "family": p.family,
                "sample_id": p.sample_id,
                "row_index": p.row_index,
                "true_action": p.true_action,
                "true_grade": p.true_grade,
                "pred_action": p.pred_action,
                "pred_grade": p.pred_grade,
                "action_correct": p.action_correct,
                "grade_correct": p.grade_correct,
                "neighbor_ids": p.neighbor_ids,
                "neighbor_sims": p.neighbor_sims,
                "neighbor_actions": p.neighbor_actions,
                "neighbor_grades": p.neighbor_grades,
                "grade_votes": p.grade_votes,
                "action_votes": p.action_votes,
                "grade_weighted": p.grade_weighted,
                "action_weighted": p.action_weighted,
            }
        )
    return rows


def build_evidence_rows(batch_id: str, preds: list[SamplePrediction]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in preds:
        for rank, (nid, sim, nact, ngrade) in enumerate(
            zip(p.neighbor_ids, p.neighbor_sims, p.neighbor_actions, p.neighbor_grades)
        ):
            rows.append(
                {
                    "batch_id": batch_id,
                    "fold": p.fold,
                    "config_id": p.config_id,
                    "family": p.family,
                    "query_sample_id": p.sample_id,
                    "query_action": p.true_action,
                    "query_grade": p.true_grade,
                    "rank": rank + 1,
                    "neighbor_sample_id": nid,
                    "similarity": sim,
                    "neighbor_action": nact,
                    "neighbor_grade": ngrade,
                }
            )
    return rows
