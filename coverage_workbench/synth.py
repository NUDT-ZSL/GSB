"""Deterministic synthetic conformer suite with embedded layer truth."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .definitions import load_definitions

SCENARIOS = (
    "common_concentration",
    "rare_missing",
    "property_shift",
    "mixed",
)

BACKBONES: list[dict[str, Any]] = [
    {
        "canonical": "benzene",
        "label": "苯环",
        "synonyms": ["苯环", "苯基", "芳香环", "benzene", "phenyl"],
        "text_keywords": ["苯环", "苯基", "benzene", "phenyl"],
        "critical": False,
    },
    {
        "canonical": "linear_chain",
        "label": "直链骨架",
        "synonyms": ["直链", "直链骨架", "脂肪链", "linear_chain", "linear chain"],
        "text_keywords": ["直链", "直链骨架", "脂肪链", "linear chain"],
        "critical": False,
    },
    {
        "canonical": "n_heterocycle",
        "label": "含氮杂环",
        "synonyms": ["含氮杂环", "吡啶", "嘧啶", "哌啶", "n_heterocycle", "pyridine"],
        "text_keywords": ["含氮杂环", "吡啶", "嘧啶", "哌啶", "pyridine", "n-heterocycle"],
        "critical": True,
    },
    {
        "canonical": "bridged_bicyclic",
        "label": "桥环骨架",
        "synonyms": ["桥环", "桥环骨架", "双环桥", "降冰片烷", "bridged_bicyclic", "norbornane"],
        "text_keywords": ["桥环", "桥环骨架", "双环桥", "降冰片烷", "bridged bicyclic", "norbornane"],
        "critical": True,
    },
]

PSA_INTERVALS: list[dict[str, Any]] = [
    {
        "id": "psa_low",
        "label": "0-40",
        "min": 0,
        "max": 40,
        "include_min": True,
        "include_max": False,
        "text_keywords": ["低极性", "低极性表面积", "低PSA", "0-40"],
        "critical": False,
    },
    {
        "id": "psa_mid",
        "label": "40-80",
        "min": 40,
        "max": 80,
        "include_min": True,
        "include_max": False,
        "text_keywords": ["中极性", "中等极性", "40-80"],
        "critical": False,
    },
    {
        "id": "psa_high",
        "label": "80-200",
        "min": 80,
        "max": 200,
        "include_min": True,
        "include_max": True,
        "text_keywords": ["高极性", "高极性表面积", "高PSA", "80-200"],
        "critical": True,
    },
]

MW_INTERVALS: list[dict[str, Any]] = [
    {
        "id": "mw_low",
        "label": "0-200",
        "min": 0,
        "max": 200,
        "include_min": True,
        "include_max": False,
        "text_keywords": ["低分子量", "小分子量", "0-200"],
        "critical": False,
    },
    {
        "id": "mw_mid",
        "label": "200-400",
        "min": 200,
        "max": 400,
        "include_min": True,
        "include_max": False,
        "text_keywords": ["中等分子量", "200-400"],
        "critical": False,
    },
    {
        "id": "mw_high",
        "label": "400-800",
        "min": 400,
        "max": 800,
        "include_min": True,
        "include_max": True,
        "text_keywords": ["高分子量", "大分子量", "400-800"],
        "critical": False,
    },
]

BACKBONE_REFERENCE_WEIGHTS = {
    "benzene": 0.25,
    "linear_chain": 0.27,
    "n_heterocycle": 0.25,
    "bridged_bicyclic": 0.23,
}
PSA_REFERENCE_WEIGHTS = {"psa_low": 0.24, "psa_mid": 0.38, "psa_high": 0.38}
MW_REFERENCE_WEIGHTS = {"mw_low": 0.30, "mw_mid": 0.45, "mw_high": 0.25}


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    seed_offset: int
    backbone_counts: dict[str, int]
    psa_weights: dict[str, float]
    mw_weights: dict[str, float]
    model_weights: dict[str, float]
    unlayerable_unknown: int = 0
    unlayerable_out_of_range: int = 0
    bias_condition_targets: tuple[tuple[str, str, str, int], ...] = ()


SCENARIO_SPECS: dict[str, ScenarioSpec] = {
    "common_concentration": ScenarioSpec(
        name="common_concentration",
        seed_offset=0,
        backbone_counts={
            "benzene": 90,
            "linear_chain": 55,
            "n_heterocycle": 12,
            "bridged_bicyclic": 3,
        },
        psa_weights={"psa_low": 0.32, "psa_mid": 0.45, "psa_high": 0.23},
        mw_weights={"mw_low": 0.38, "mw_mid": 0.43, "mw_high": 0.19},
        model_weights={"model_A": 0.84, "model_B": 0.12, "model_C": 0.04},
    ),
    "rare_missing": ScenarioSpec(
        name="rare_missing",
        seed_offset=101,
        backbone_counts={
            "benzene": 95,
            "linear_chain": 55,
            "n_heterocycle": 10,
            "bridged_bicyclic": 0,
        },
        psa_weights={"psa_low": 0.30, "psa_mid": 0.42, "psa_high": 0.28},
        mw_weights={"mw_low": 0.34, "mw_mid": 0.44, "mw_high": 0.22},
        model_weights={"model_A": 0.86, "model_B": 0.10, "model_C": 0.04},
    ),
    "property_shift": ScenarioSpec(
        name="property_shift",
        seed_offset=202,
        backbone_counts={
            "benzene": 90,
            "linear_chain": 60,
            "n_heterocycle": 10,
            "bridged_bicyclic": 0,
        },
        psa_weights={"psa_low": 0.64, "psa_mid": 0.34, "psa_high": 0.02},
        mw_weights={"mw_low": 0.34, "mw_mid": 0.44, "mw_high": 0.22},
        model_weights={"model_A": 0.93, "model_B": 0.05, "model_C": 0.02},
        bias_condition_targets=(
            ("benzene", "psa_high", "mw_low", 4),
            ("benzene", "psa_high", "mw_mid", 4),
            ("benzene", "psa_high", "mw_high", 4),
            ("linear_chain", "psa_high", "mw_low", 4),
            ("linear_chain", "psa_high", "mw_mid", 4),
            ("linear_chain", "psa_high", "mw_high", 3),
            ("n_heterocycle", "psa_high", "mw_mid", 3),
            ("n_heterocycle", "psa_high", "mw_high", 2),
        ),
    ),
    "mixed": ScenarioSpec(
        name="mixed",
        seed_offset=303,
        backbone_counts={
            "benzene": 100,
            "linear_chain": 65,
            "n_heterocycle": 15,
            "bridged_bicyclic": 0,
        },
        psa_weights={"psa_low": 0.60, "psa_mid": 0.37, "psa_high": 0.03},
        mw_weights={"mw_low": 0.34, "mw_mid": 0.44, "mw_high": 0.22},
        model_weights={"model_A": 0.88, "model_B": 0.09, "model_C": 0.03},
        unlayerable_unknown=1,
        unlayerable_out_of_range=1,
        bias_condition_targets=(
            ("benzene", "psa_high", "mw_low", 3),
            ("benzene", "psa_high", "mw_mid", 3),
            ("linear_chain", "psa_high", "mw_low", 3),
            ("linear_chain", "psa_high", "mw_high", 2),
            ("n_heterocycle", "psa_high", "mw_mid", 2),
        ),
    ),
}


def build_definition_document() -> dict[str, Any]:
    reference: list[dict[str, Any]] = []
    for backbone, backbone_weight in BACKBONE_REFERENCE_WEIGHTS.items():
        for psa, psa_weight in PSA_REFERENCE_WEIGHTS.items():
            for mw, mw_weight in MW_REFERENCE_WEIGHTS.items():
                reference.append(
                    {
                        "backbone": backbone,
                        "psa_interval": psa,
                        "mw_interval": mw,
                        "expected_share": round(
                            backbone_weight * psa_weight * mw_weight,
                            6,
                        ),
                    }
                )
    return {
        "schema_version": "1",
        "title": "合成构象骨架-性质覆盖分层定义",
        "backbones": BACKBONES,
        "psa_intervals": PSA_INTERVALS,
        "mw_intervals": MW_INTERVALS,
        "reference_distribution": reference,
        "coverage": {
            "min_coverage_score": 0.75,
            "smoothing_alpha": 0.5,
            "model_concentration_threshold": 0.60,
            "verdict": {
                "not_usable_aggregate_coverage": 0.80,
                "caution_aggregate_coverage": 0.95,
                "not_usable_sparse_rate": 0.25,
                "caution_sparse_rate": 0.05,
                "not_usable_unlayerable_rate": 0.05,
                "not_usable_critical_gap": True,
            },
        },
        "attribution": {"model_concentration_threshold": 0.60},
    }


def _interval_by_id(intervals: list[dict[str, Any]], interval_id: str) -> dict[str, Any]:
    for interval in intervals:
        if interval["id"] == interval_id:
            return interval
    raise KeyError(interval_id)


def _interval_value(
    rng: np.random.Generator,
    intervals: list[dict[str, Any]],
    interval_id: str,
) -> float:
    interval = _interval_by_id(intervals, interval_id)
    minimum = float(interval["min"])
    maximum = float(interval["max"])
    span = maximum - minimum
    value = float(rng.uniform(minimum + 0.03 * span, maximum - 0.03 * span))
    return round(value, 6)


def _weighted_options(
    rng: np.random.Generator,
    weights: dict[str, float],
    size: int,
) -> list[str]:
    labels = list(weights)
    probabilities = np.asarray([weights[label] for label in labels], dtype=float)
    probabilities = probabilities / probabilities.sum()
    indexes = rng.choice(len(labels), size=size, p=probabilities)
    return [labels[int(index)] for index in indexes]


def _scaffold_rows(spec: ScenarioSpec) -> list[str]:
    rows: list[str] = []
    for backbone, count in spec.backbone_counts.items():
        rows.extend([backbone] * count)
    return rows


def _condition_text(
    backbone_synonym: str,
    psa: dict[str, Any],
    mw: dict[str, Any],
) -> str:
    return (
        f"目标骨架：{backbone_synonym}；"
        f"极性表面积：{psa['text_keywords'][0]}（{psa['label']}）；"
        f"分子量：{mw['text_keywords'][0]}（{mw['label']}）。"
    )


def _assign_bias_targets(
    rows: list[dict[str, Any]],
    targets: tuple[tuple[str, str, str, int], ...],
) -> None:
    for backbone, psa, mw, requested_count in targets:
        candidates = [
            row
            for row in rows
            if row["truth_backbone"] == backbone
            and row["condition_target_backbone"] == backbone
            and (
                row["condition_target_psa_interval"] != "psa_high"
                or row["condition_target_mw_interval"] != mw
            )
        ]
        if not candidates:
            candidates = [
                row for row in rows if row["truth_backbone"] == backbone
            ]
        for row in candidates[:requested_count]:
            row["condition_target_backbone"] = backbone
            row["condition_target_psa_interval"] = psa
            row["condition_target_mw_interval"] = mw


def generate_scenario(
    spec: ScenarioSpec,
    seed: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    rng = np.random.Generator(np.random.PCG64(seed + spec.seed_offset))
    definition = build_definition_document()
    backbone_by_id = {item["canonical"]: item for item in BACKBONES}
    synonyms = {
        canonical: list(item["synonyms"])
        for canonical, item in backbone_by_id.items()
    }
    scaffold_ids = _scaffold_rows(spec)
    psa_ids = _weighted_options(rng, spec.psa_weights, len(scaffold_ids))
    mw_ids = _weighted_options(rng, spec.mw_weights, len(scaffold_ids))

    rows: list[dict[str, Any]] = []
    for index, backbone in enumerate(scaffold_ids):
        psa = psa_ids[index]
        mw = mw_ids[index]
        raw_scaffold = synonyms[backbone][int(index % len(synonyms[backbone]))]
        rows.append(
            {
                "truth_backbone": backbone,
                "truth_psa_interval": psa,
                "truth_mw_interval": mw,
                "scaffold_raw": raw_scaffold,
                "psa": _interval_value(rng, PSA_INTERVALS, psa),
                "mw": _interval_value(rng, MW_INTERVALS, mw),
                "condition_target_backbone": backbone,
                "condition_target_psa_interval": psa,
                "condition_target_mw_interval": mw,
                "truth_layerable": True,
                "kind": "layerable",
            }
        )
    _assign_bias_targets(rows, spec.bias_condition_targets)

    for _ in range(spec.unlayerable_unknown):
        rows.append(
            {
                "truth_backbone": "__unlayerable__",
                "truth_psa_interval": "__none__",
                "truth_mw_interval": "__none__",
                "scaffold_raw": "螺环[4.5]癸烷",
                "psa": 50.0,
                "mw": 300.0,
                "condition_target_backbone": "__unknown__",
                "condition_target_psa_interval": "psa_mid",
                "condition_target_mw_interval": "mw_mid",
                "truth_layerable": False,
                "kind": "unknown_backbone",
            }
        )
    for _ in range(spec.unlayerable_out_of_range):
        rows.append(
            {
                "truth_backbone": "benzene",
                "truth_psa_interval": "__out_of_range__",
                "truth_mw_interval": "mw_mid",
                "scaffold_raw": "苯环",
                "psa": 245.0,
                "mw": 310.0,
                "condition_target_backbone": "benzene",
                "condition_target_psa_interval": "__outside__",
                "condition_target_mw_interval": "mw_mid",
                "truth_layerable": False,
                "kind": "psa_out_of_range",
            }
        )

    models = _weighted_options(rng, spec.model_weights, len(rows))
    for index, row in enumerate(rows):
        target_backbone = row["condition_target_backbone"]
        target_psa = _interval_by_id(PSA_INTERVALS, row["condition_target_psa_interval"]) if row[
            "condition_target_psa_interval"
        ] in {"psa_low", "psa_mid", "psa_high"} else PSA_INTERVALS[1]
        target_mw = _interval_by_id(MW_INTERVALS, row["condition_target_mw_interval"]) if row[
            "condition_target_mw_interval"
        ] in {"mw_low", "mw_mid", "mw_high"} else MW_INTERVALS[1]
        if target_backbone in synonyms:
            target_synonym = synonyms[target_backbone][index % len(synonyms[target_backbone])]
        elif target_backbone == "__unknown__":
            target_synonym = "螺环"
        else:
            target_synonym = str(target_backbone)
        row["condition_text"] = _condition_text(target_synonym, target_psa, target_mw)
        row["source_model"] = models[index]

    permutation = rng.permutation(len(rows))
    ordered = [rows[int(index)] for index in permutation]
    samples: list[dict[str, Any]] = []
    layer_truth_counts: dict[str, int] = {}
    for index, row in enumerate(ordered, start=1):
        sample_id = f"{spec.name.upper()}-{index:06d}"
        if row["truth_layerable"]:
            key = (
                f"{row['truth_backbone']}|{row['truth_psa_interval']}|"
                f"{row['truth_mw_interval']}"
            )
            layer_truth_counts[key] = layer_truth_counts.get(key, 0) + 1
        payload = {
            "sample_id": sample_id,
            "batch_id": f"synth-{spec.name}-s{seed}",
            "condition_text": row["condition_text"],
            "scaffold": row["scaffold_raw"],
            "psa": row["psa"],
            "mw": row["mw"],
            "source_model": row["source_model"],
            "truth_layerable": row["truth_layerable"],
            "truth_backbone": row["truth_backbone"],
            "truth_psa_interval": row["truth_psa_interval"],
            "truth_mw_interval": row["truth_mw_interval"],
            "truth_condition_target_backbone": row["condition_target_backbone"],
            "truth_condition_target_psa_interval": row[
                "condition_target_psa_interval"
            ],
            "truth_condition_target_mw_interval": row[
                "condition_target_mw_interval"
            ],
            "truth_kind": row["kind"],
        }
        samples.append(payload)

    truth = {
        "schema_version": "1",
        "scenario": spec.name,
        "seed": seed,
        "seed_used": seed + spec.seed_offset,
        "batch_id": f"synth-{spec.name}-s{seed}",
        "sample_count": len(samples),
        "layerable_count": sum(1 for row in samples if row["truth_layerable"]),
        "unlayerable_count": sum(1 for row in samples if not row["truth_layerable"]),
        "layer_truth_counts": dict(sorted(layer_truth_counts.items())),
        "sample_order": [row["sample_id"] for row in samples],
        "reference_distribution": definition["reference_distribution"],
        "decisions": {
            "backbone_counts": spec.backbone_counts,
            "psa_weights": spec.psa_weights,
            "mw_weights": spec.mw_weights,
            "model_weights": spec.model_weights,
            "bias_condition_targets": list(spec.bias_condition_targets),
        },
    }
    return samples, truth, definition


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )


def generate_suite(
    out_dir: str | Path,
    seed: int = 20261207,
    scenario: str = "all",
) -> dict[str, Any]:
    """Write deterministic definitions, samples, and truth snapshots."""

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    if scenario == "all":
        selected = list(SCENARIOS)
    elif scenario in SCENARIO_SPECS:
        selected = [scenario]
    else:
        raise ValueError(
            f"unknown scenario {scenario!r}; choose from all, {', '.join(SCENARIOS)}"
        )
    definition = build_definition_document()
    definitions_path = output / "definitions.json"
    _write_json(definitions_path, definition)

    summaries: list[dict[str, Any]] = []
    for name in selected:
        samples, truth, _ = generate_scenario(SCENARIO_SPECS[name], seed)
        samples_path = output / f"samples_{name}.jsonl"
        truth_path = output / f"truth_{name}.json"
        _write_jsonl(samples_path, samples)
        _write_json(truth_path, truth)
        summaries.append(
            {
                "scenario": name,
                "batch_id": truth["batch_id"],
                "samples_path": samples_path.name,
                "truth_path": truth_path.name,
                "sample_count": truth["sample_count"],
                "layerable_count": truth["layerable_count"],
                "unlayerable_count": truth["unlayerable_count"],
            }
        )
    manifest = {
        "schema_version": "1",
        "seed": seed,
        "definitions_path": definitions_path.name,
        "scenarios": summaries,
    }
    _write_json(output / "suite_manifest.json", manifest)
    load_definitions(definitions_path)
    return manifest
