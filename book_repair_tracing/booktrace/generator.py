from __future__ import annotations

import csv
import hashlib
import json
import random
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    ANCHOR_SAMPLE_ID,
    DATA_DIR,
    LABEL_CN,
    NEW_FIBER_SOURCE_ID,
    OLD_TEXTURE_REVIEW_SOURCE_ID,
    SEED,
    TARGET_PAGE_ID,
    WATER_CLASS,
    NORMAL_CLASS,
)
from .features import write_json, write_jsonl

GENERATOR_VERSION = "1.0.0"


def _r3(value: float) -> float:
    return round(float(value), 3)


def _feature_set(
    texture: float,
    fiber: float,
    edge: float,
    color: float,
) -> dict[str, float]:
    return {
        "texture_roughness": _r3(texture),
        "fiber_direction_deg": _r3(fiber),
        "edge_damage_score": _r3(edge),
        "color_delta_e": _r3(color),
    }


def _record(
    page_id: str,
    label: str,
    source_id: str,
    source_name: str,
    features: dict[str, float],
    *,
    in_v1: bool = True,
    in_v2: bool = True,
    roles: dict[str, Any] | None = None,
    truth: dict[str, Any] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    return {
        "page_id": page_id,
        "record_type": "ancient_book_page_feature_sample",
        "generator_version": GENERATOR_VERSION,
        "label": label,
        "label_cn": LABEL_CN[label],
        "source_id": source_id,
        "source_name": source_name,
        "features": features,
        "in_v1": bool(in_v1),
        "in_v2": bool(in_v2),
        "roles": roles or {},
        "embedded_truth": truth or {},
        "notes": notes,
    }


def _normal_features(rng: np.random.Generator, high_texture: bool = False) -> dict[str, float]:
    if high_texture:
        return _feature_set(
            rng.uniform(80.0, 95.0),
            rng.uniform(72.0, 108.0),
            rng.uniform(16.0, 36.0),
            rng.uniform(2.0, 8.0),
        )
    return _feature_set(
        rng.normal(39.0, 9.0),
        rng.uniform(0.0, 180.0),
        rng.normal(18.0, 7.0),
        rng.normal(4.2, 1.8),
    )


def _water_features(rng: np.random.Generator, niche_fiber: bool = False) -> dict[str, float]:
    return _feature_set(
        rng.uniform(70.0, 94.0),
        rng.uniform(72.0, 108.0) if niche_fiber else rng.uniform(0.0, 180.0),
        rng.uniform(45.0, 68.0),
        rng.uniform(15.0, 25.0),
    )


def _damage_features(rng: np.random.Generator) -> dict[str, float]:
    return _feature_set(
        rng.normal(50.0, 10.0),
        rng.uniform(20.0, 160.0),
        rng.uniform(72.0, 97.0),
        rng.uniform(6.0, 13.0),
    )


def _color_features(rng: np.random.Generator) -> dict[str, float]:
    return _feature_set(
        rng.normal(43.0, 9.0),
        rng.uniform(0.0, 180.0),
        rng.uniform(18.0, 36.0),
        rng.uniform(20.0, 29.0),
    )


def _fiber_loss_features(rng: np.random.Generator) -> dict[str, float]:
    return _feature_set(
        rng.normal(57.0, 9.0),
        rng.uniform(128.0, 176.0),
        rng.uniform(40.0, 62.0),
        rng.uniform(8.0, 16.0),
    )


def _oracle_truth(
    v1_delta: float | None = None,
    v2_delta: float | None = None,
    *,
    v1_rank: int | None = None,
    v2_rank: int | None = None,
    role: str = "ordinary",
    note: str = "",
) -> dict[str, Any]:
    return {
        "oracle_v1_water_delta": None if v1_delta is None else round(float(v1_delta), 4),
        "oracle_v2_water_delta": None if v2_delta is None else round(float(v2_delta), 4),
        "expected_v1_abs_rank": v1_rank,
        "expected_v2_abs_rank": v2_rank,
        "attribution_role": role,
        "truth_note": note,
    }


def build_records(seed: int = SEED) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    py_rng = random.Random(seed ^ 0x51A7E)
    records: list[dict[str, Any]] = []

    target_features = _feature_set(86.2, 84.1, 13.5, 4.8)
    records.append(
        _record(
            TARGET_PAGE_ID,
            WATER_CLASS,
            "SRC-EVAL-TARGET",
            "诊断书页来源·水渍翻转页",
            target_features,
            in_v1=False,
            in_v2=False,
            roles={
                "diagnostic_target": True,
                "evaluation_only": True,
                "known_true_defect": WATER_CLASS,
            },
            truth={
                "target_true_label": WATER_CLASS,
                "expected_v1_label": WATER_CLASS,
                "expected_v2_label": NORMAL_CLASS,
                "flip_expected": True,
                "same_bin_signature_as_anchor": {
                    "texture_bin": 4,
                    "fiber_bin": 2,
                },
            },
            notes="高置信水渍页在新版训练后转为否定的指定诊断页",
        )
    )

    anchor_features = _feature_set(87.0, 83.5, 12.8, 4.2)
    records.append(
        _record(
            ANCHOR_SAMPLE_ID,
            WATER_CLASS,
            "SRC-TR-TEX-WATER-OLD",
            "旧纸张纹理批次·关键原型",
            anchor_features,
            in_v1=True,
            in_v2=False,
            roles={
                "constructed_single_removal_flip": True,
                "removed_in_v2": True,
                "dominant_old_texture_prototype": True,
            },
            truth=_oracle_truth(
                0.42,
                None,
                v1_rank=1,
                role="removed_dominant_texture_anchor",
                note="与目标页同属纹理b4×纤维b2；v1移除该样本应使目标水渍判定翻转",
            ),
            notes="人工构造的单样本移除必翻转案例，且在v2样本增删中被移除",
        )
    )

    old_anchor_group = [
        ("TR-WATER-OLD-002", _feature_set(82.4, 28.1, 55.0, 19.2), 0.10),
        ("TR-WATER-OLD-003", _feature_set(84.1, 132.6, 61.2, 22.4), 0.09),
        ("TR-WATER-OLD-004", _feature_set(74.8, 88.3, 50.1, 17.6), 0.08),
        ("TR-WATER-OLD-005", _feature_set(91.2, 154.7, 63.8, 24.0), 0.07),
        ("TR-WATER-OLD-006", _feature_set(79.6, 80.9, 48.7, 16.8), 0.06),
    ]
    for idx, (page_id, features, oracle) in enumerate(old_anchor_group, start=2):
        records.append(
            _record(
                page_id,
                WATER_CLASS,
                "SRC-TR-TEX-WATER-OLD",
                "旧纸张纹理批次·水渍样本",
                features,
                truth=_oracle_truth(
                    oracle + float(py_rng.uniform(-0.01, 0.01)),
                    oracle * 0.55,
                    v1_rank=idx + 1,
                    role="retained_old_water_texture",
                    note="旧纹理来源的正向水渍证据",
                ),
            )
        )

    review_fibers = [22.4, 48.7, 128.3, 156.1, 64.2]
    for idx, fiber in enumerate(review_fibers, start=1):
        features = _feature_set(
            float(rng.uniform(81.0, 96.0)),
            fiber,
            float(rng.uniform(48.0, 66.0)),
            float(rng.uniform(17.0, 25.0)),
        )
        oracle = 0.16 - idx * 0.018
        records.append(
            _record(
                f"TR-TEX-REVIEW-{idx:03d}",
                WATER_CLASS,
                OLD_TEXTURE_REVIEW_SOURCE_ID,
                "旧纹理复核批次·v2整批删除",
                features,
                in_v1=True,
                in_v2=False,
                roles={"removed_in_v2": True, "old_texture_review_cluster": True},
                truth=_oracle_truth(
                    oracle,
                    None,
                    v1_rank=6 + idx,
                    role="removed_old_texture_review",
                    note="v2删除的少数强纹理水渍样本，构成旧结论的主要来源簇",
                ),
            )
        )

    boundary_features = [
        _feature_set(83.2, 76.4, 10.4, 3.2),
        _feature_set(86.7, 82.9, 14.7, 5.8),
        _feature_set(81.5, 90.2, 9.2, 2.7),
        _feature_set(92.1, 99.7, 17.5, 5.4),
    ]
    boundary_oracles = [-0.42, -0.36, -0.32, -0.28]
    for idx, (features, oracle) in enumerate(zip(boundary_features, boundary_oracles), start=1):
        records.append(
            _record(
                f"TR-FIB-NEW-BOUND-{idx:03d}",
                NORMAL_CLASS,
                NEW_FIBER_SOURCE_ID,
                "新增纤维走向调查·同区间正常纸张",
                features,
                in_v1=False,
                in_v2=True,
                roles={"added_in_v2": True, "new_fiber_boundary_rewrite": True},
                truth=_oracle_truth(
                    None,
                    oracle,
                    v2_rank=idx,
                    role="added_new_fiber_normal_boundary",
                    note="与目标同纹理×纤维区间但标签为正常，重写v2判别边界",
                ),
            )
        )

    survey_specs = [
        ("TR-FIB-SURVEY-001", NORMAL_CLASS, _feature_set(52.0, 162.0, 22.0, 5.0), -0.05),
        ("TR-FIB-SURVEY-002", NORMAL_CLASS, _feature_set(44.0, 148.0, 19.0, 4.0), -0.04),
        ("TR-FIB-SURVEY-003", NORMAL_CLASS, _feature_set(61.0, 121.0, 27.0, 6.0), -0.03),
        ("TR-FIB-SURVEY-004", "fiber_loss", _feature_set(58.0, 155.0, 48.0, 11.0), 0.02),
        ("TR-FIB-SURVEY-005", "fiber_loss", _feature_set(63.0, 139.0, 52.0, 13.0), 0.02),
        ("TR-FIB-SURVEY-006", NORMAL_CLASS, _feature_set(57.0, 118.0, 24.0, 5.5), -0.035),
        ("TR-FIB-SURVEY-007", "fiber_loss", _feature_set(66.0, 168.0, 55.0, 14.0), 0.018),
        ("TR-FIB-SURVEY-008", NORMAL_CLASS, _feature_set(49.0, 132.0, 21.0, 4.8), -0.03),
    ]
    for page_id, label, features, oracle in survey_specs:
        records.append(
            _record(
                page_id,
                label,
                "SRC-TR-FIB-NEW-SURVEY",
                "新增纤维走向普查批次",
                features,
                in_v1=False,
                in_v2=True,
                roles={"added_in_v2": True, "new_fiber_survey": True},
                truth=_oracle_truth(
                    None,
                    oracle,
                    v2_rank=12 if label == NORMAL_CLASS else None,
                    role="added_new_fiber_survey",
                ),
            )
        )

    for idx in range(1, 7):
        records.append(
            _record(
                f"TR-EDGE-OLD-{idx:03d}",
                "edge_break",
                "SRC-TR-EDGE-OLD",
                "旧破损边缘批次",
                _damage_features(rng),
                truth=_oracle_truth(0.004 * (idx % 3), 0.003 * (idx % 2), role="retained_edge_break"),
            )
        )

    for idx in range(1, 7):
        records.append(
            _record(
                f"TR-COLOR-OLD-{idx:03d}",
                "color_fade",
                "SRC-TR-COLOR-OLD",
                "旧色差批次",
                _color_features(rng),
                truth=_oracle_truth(0.003 * (idx % 3), 0.002 * (idx % 2), role="retained_color_fade"),
            )
        )

    for idx in range(1, 7):
        records.append(
            _record(
                f"TR-FIB-LOSS-OLD-{idx:03d}",
                "fiber_loss",
                "SRC-TR-FIB-LOSS-OLD",
                "旧纤维缺损批次",
                _fiber_loss_features(rng),
                truth=_oracle_truth(0.002 * (idx % 3), 0.002 * (idx % 2), role="retained_fiber_loss"),
            )
        )

    general_a_labels = [NORMAL_CLASS, WATER_CLASS, "edge_break", "color_fade", "fiber_loss", NORMAL_CLASS]
    for idx, label in enumerate(general_a_labels, start=1):
        if label == WATER_CLASS:
            features = _water_features(rng)
        elif label == NORMAL_CLASS:
            features = _normal_features(rng)
        elif label == "edge_break":
            features = _damage_features(rng)
        elif label == "color_fade":
            features = _color_features(rng)
        else:
            features = _fiber_loss_features(rng)
        records.append(
            _record(
                f"TR-GEN-A-{idx:03d}",
                label,
                "SRC-TR-GENERAL-A",
                "综合书页来源A",
                features,
                truth=_oracle_truth(0.01 * py_rng.random(), 0.008 * py_rng.random(), role="retained_general"),
            )
        )

    general_b_labels = [WATER_CLASS, NORMAL_CLASS, "fiber_loss", "edge_break", "color_fade", WATER_CLASS]
    for idx, label in enumerate(general_b_labels, start=1):
        if label == WATER_CLASS:
            features = _water_features(rng)
        elif label == NORMAL_CLASS:
            features = _normal_features(rng)
        elif label == "edge_break":
            features = _damage_features(rng)
        elif label == "color_fade":
            features = _color_features(rng)
        else:
            features = _fiber_loss_features(rng)
        records.append(
            _record(
                f"TR-GEN-B-{idx:03d}",
                label,
                "SRC-TR-GENERAL-B",
                "综合书页来源B",
                features,
                truth=_oracle_truth(0.012 * py_rng.random(), 0.009 * py_rng.random(), role="retained_general"),
            )
        )

    for idx in range(1, 8):
        records.append(
            _record(
                f"TR-NORMAL-OLD-{idx:03d}",
                NORMAL_CLASS,
                "SRC-TR-NORMAL-OLD",
                "旧正常纸张批次",
                _normal_features(rng),
                truth=_oracle_truth(-0.012 * py_rng.random(), -0.01 * py_rng.random(), role="retained_normal"),
            )
        )

    texture_background = [
        (1, 82.6, 18.4, 11.2, 3.1),
        (2, 85.1, 45.7, 15.6, 5.4),
        (3, 88.9, 126.3, 9.8, 2.8),
        (4, 91.4, 158.2, 17.1, 6.2),
        (5, 84.7, 61.8, 13.4, 4.1),
        (6, 93.2, 142.6, 18.2, 5.7),
    ]
    for idx, texture, fiber, edge, color in texture_background:
        records.append(
            _record(
                f"TR-TEXTURE-BG-{idx:03d}",
                NORMAL_CLASS,
                "SRC-TR-TEXTURE-NORMAL-BG",
                "旧高纹理正常纸张背景批次",
                _feature_set(texture, fiber, edge, color),
                roles={"training_background": True, "high_texture_but_other_fiber": True},
                truth=_oracle_truth(
                    -0.025 * (1 + idx / 6),
                    -0.02 * (1 + idx / 6),
                    role="retained_high_texture_normal_background",
                ),
                notes="高纸张纹理但纤维走向不在目标交叉区间，用于防止单看纹理分箱误判",
            )
        )

    evaluation_groups = [
        ("SRC-EVAL-A", "独立留出来源A", [NORMAL_CLASS, WATER_CLASS, "edge_break", "fiber_loss", "color_fade", WATER_CLASS]),
        ("SRC-EVAL-B", "独立留出来源B", [WATER_CLASS, NORMAL_CLASS, "edge_break", "color_fade", "fiber_loss", NORMAL_CLASS]),
        ("SRC-EVAL-C", "独立留出来源C", ["edge_break", "fiber_loss", "color_fade", NORMAL_CLASS, WATER_CLASS, "edge_break"]),
    ]
    for source_id, source_name, labels in evaluation_groups:
        group_code = source_id.split("-")[-1]
        for idx, label in enumerate(labels, start=1):
            if label == WATER_CLASS:
                features = _water_features(rng)
            elif label == NORMAL_CLASS:
                features = _normal_features(rng)
            elif label == "edge_break":
                features = _damage_features(rng)
            elif label == "color_fade":
                features = _color_features(rng)
            else:
                features = _fiber_loss_features(rng)
            records.append(
                _record(
                    f"PAGE-EVAL-{group_code}-{idx:03d}",
                    label,
                    source_id,
                    source_name,
                    features,
                    in_v1=False,
                    in_v2=False,
                    roles={"evaluation_only": True},
                    truth={"evaluation_label": label},
                )
            )

    records.sort(key=lambda item: item["page_id"])
    return records


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    fields = [
        "page_id",
        "label",
        "label_cn",
        "source_id",
        "source_name",
        "in_v1",
        "in_v2",
        "roles",
        "texture_roughness",
        "fiber_direction_deg",
        "edge_damage_score",
        "color_delta_e",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in records:
            row = {key: record.get(key, "") for key in fields}
            row["roles"] = json.dumps(record.get("roles", {}), ensure_ascii=False, sort_keys=True)
            row.update(record["features"])
            writer.writerow(row)


def generate_dataset(seed: int = SEED, output_dir: Path = DATA_DIR) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    records = build_records(seed)

    jsonl_path = output_dir / "book_pages.jsonl"
    csv_path = output_dir / "book_pages.csv"
    truth_csv_path = output_dir / "sample_influence_truth.csv"
    truth_json_path = output_dir / "ground_truth.json"
    manifest_path = output_dir / "manifest.json"

    write_jsonl(jsonl_path, records)
    _write_csv(csv_path, records)

    truth_rows = []
    for record in records:
        truth = record.get("embedded_truth", {})
        truth_rows.append(
            {
                "page_id": record["page_id"],
                "label": record["label"],
                "source_id": record["source_id"],
                "in_v1": record["in_v1"],
                "in_v2": record["in_v2"],
                "constructed_single_removal_flip": record["roles"].get(
                    "constructed_single_removal_flip", False
                ),
                "oracle_v1_water_delta": truth.get("oracle_v1_water_delta"),
                "oracle_v2_water_delta": truth.get("oracle_v2_water_delta"),
                "expected_v1_abs_rank": truth.get("expected_v1_abs_rank"),
                "expected_v2_abs_rank": truth.get("expected_v2_abs_rank"),
                "attribution_role": truth.get("attribution_role", ""),
                "truth_note": truth.get("truth_note", ""),
            }
        )
    with truth_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(truth_rows[0].keys()),
        )
        writer.writeheader()
        writer.writerows(truth_rows)

    v1_ids = [r["page_id"] for r in records if r["in_v1"]]
    v2_ids = [r["page_id"] for r in records if r["in_v2"]]
    ground_truth = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "target_page_id": TARGET_PAGE_ID,
        "constructed_anchor_id": ANCHOR_SAMPLE_ID,
        "new_fiber_source_id": NEW_FIBER_SOURCE_ID,
        "old_texture_review_source_id": OLD_TEXTURE_REVIEW_SOURCE_ID,
        "dataset_counts": {
            "all_pages": len(records),
            "v1_training_declared": len(v1_ids),
            "v2_training_declared": len(v2_ids),
            "removed_in_v2": sorted(set(v1_ids) - set(v2_ids)),
            "added_in_v2": sorted(set(v2_ids) - set(v1_ids)),
        },
        "acceptance_expectations": {
            "target_true_label": WATER_CLASS,
            "v1_expected_predicted_label": WATER_CLASS,
            "v2_expected_predicted_label": NORMAL_CLASS,
            "target_flip_expected": True,
            "anchor_v1_removal_expected_label": NORMAL_CLASS,
            "anchor_v1_abs_rank_expected": 1,
            "v1_top_abs_expected_ids": [
                ANCHOR_SAMPLE_ID,
                "TR-NORMAL-OLD-003",
                "TR-TEXTURE-BG-004",
                "TR-TEXTURE-BG-001",
                "TR-NORMAL-OLD-005",
            ],
                "v2_top_abs_expected_ids": [
                    "TR-FIB-NEW-BOUND-001",
                    "TR-FIB-NEW-BOUND-002",
                    "TR-FIB-NEW-BOUND-003",
                    "TR-FIB-NEW-BOUND-004",
                ],
            "removed_top_sources": [
                "SRC-TR-TEX-WATER-OLD",
                OLD_TEXTURE_REVIEW_SOURCE_ID,
            ],
            "added_top_sources": [NEW_FIBER_SOURCE_ID],
        },
        "embedded_truth_records": truth_rows,
        "file_sha256": {
            jsonl_path.name: _sha256_file(jsonl_path),
            csv_path.name: _sha256_file(csv_path),
            truth_csv_path.name: _sha256_file(truth_csv_path),
        },
    }
    write_json(truth_json_path, ground_truth)

    manifest = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "generated_at_note": "Deterministic artifacts; no wall-clock value is embedded.",
        "files": {
            path.name: {"path": str(path), "sha256": _sha256_file(path)}
            for path in [jsonl_path, csv_path, truth_csv_path, truth_json_path]
        },
    }
    write_json(manifest_path, manifest)
    return {
        "records": records,
        "paths": {
            "jsonl": jsonl_path,
            "csv": csv_path,
            "truth_csv": truth_csv_path,
            "ground_truth": truth_json_path,
            "manifest": manifest_path,
        },
        "ground_truth": ground_truth,
    }


def load_generated_records(output_dir: Path = DATA_DIR) -> list[dict[str, Any]]:
    from .features import read_jsonl

    return read_jsonl(output_dir / "book_pages.jsonl")
