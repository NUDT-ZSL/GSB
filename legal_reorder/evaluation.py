"""人工标注样本评估：位置一致比例与关键衔接关系标签命中。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .errors import ReorderError
from .io_utils import load_annotations
from .pipeline import run_pipeline


def evaluate_samples(
    annotation_path: str | Path,
    term_path: str | Path,
    citation_path: str | Path | None = None,
    *,
    strict_terms: bool = False,
) -> dict:
    samples = load_annotations(annotation_path)
    per_sample = []
    position_ratios: list[float] = []
    label_hits: list[float] = []
    failures = []

    for sample in samples:
        sample_id = sample.get("sample_id", "unknown")
        try:
            result = _evaluate_one(
                sample, term_path, citation_path, strict_terms
            )
        except ReorderError as exc:
            failures.append(
                {
                    "sample_id": sample_id,
                    "exit_code": exc.exit_code,
                    "message": exc.message,
                    "hint": exc.hint,
                }
            )
            continue
        per_sample.append(result)
        position_ratios.append(result["position_agreement"])
        label_hits.append(result["label_hit_rate"])

    summary = {
        "sample_count": len(samples),
        "evaluated_count": len(per_sample),
        "failure_count": len(failures),
        "mean_position_agreement": _mean(position_ratios),
        "mean_label_hit_rate": _mean(label_hits),
    }
    return {
        "per_sample": per_sample,
        "failures": failures,
        "summary": summary,
    }


def _evaluate_one(
    sample: dict,
    term_path: str | Path,
    citation_path: str | Path | None,
    strict_terms: bool,
) -> dict:
    reference_order = [str(item) for item in sample["reference_order"]]
    fragment_payload = {
        "version_id": sample.get("version_id", f"sample-{sample.get('sample_id')}"),
        "fragments": sample["fragments"],
    }
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", encoding="utf-8", delete=False
    ) as handle:
        json.dump(fragment_payload, handle, ensure_ascii=False)
        temp_path = handle.name
    try:
        result = run_pipeline(
            temp_path, term_path, citation_path, strict_terms=strict_terms
        )
    finally:
        Path(temp_path).unlink(missing_ok=True)

    predicted = result["reorder"]["order"]
    if len(predicted) != len(reference_order):
        predicted_set = set(predicted)
        reference_set = set(reference_order)
        raise ReorderError(
            f"样本 {sample.get('sample_id')} 句数与参照序列不一致："
            f"预测 {len(predicted)} 句 / 参照 {len(reference_order)} 句",
            hint="检查片段是否被切句规则拆成多句",
        )
    position_agreement = sum(
        1 for left, right in zip(predicted, reference_order) if left == right
    ) / len(predicted)

    reference_edges = {
        (str(edge["from"]), str(edge["to"])): edge.get("label")
        for edge in sample.get("key_edges", [])
    }
    predicted_pairs = set(zip(predicted, predicted[1:]))
    edge_clue_types = {
        (edge["source"], edge["target"]): {
            *(
                _clue_type(clue_id, result)
                for clue_id in edge["clue_ids"]
            ),
            *(
                ["structural"]
                if any(
                    str(clue_id).startswith("STRUCT")
                    for clue_id in edge["clue_ids"]
                )
                else []
            ),
        }
        for edge in result["edges"]
    }
    label_results = []
    for pair, label in reference_edges.items():
        adjacent = pair in predicted_pairs
        label_matched = (
            adjacent and label in edge_clue_types.get(pair, set())
        )
        label_results.append(
            {
                "from": pair[0],
                "to": pair[1],
                "expected_label": label,
                "adjacent_in_prediction": adjacent,
                "label_matched": label_matched,
            }
        )
    label_hit_rate = (
        sum(1 for item in label_results if item["label_matched"])
        / len(label_results)
        if label_results
        else 1.0
    )
    return {
        "sample_id": sample.get("sample_id"),
        "version_id": result["version_id"],
        "reference_order": reference_order,
        "predicted_order": predicted,
        "position_agreement": round(position_agreement, 6),
        "total_weight": result["reorder"]["total_weight"],
        "coherence_score": result["coherence"]["coherence_score"],
        "label_results": label_results,
        "label_hit_rate": round(label_hit_rate, 6),
    }


def _clue_type(clue_id: str, result: dict) -> str:
    for clue in result["clues"]:
        if clue["clue_id"] == clue_id:
            return clue["clue_type"]
    return ""


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 6) if values else 0.0
