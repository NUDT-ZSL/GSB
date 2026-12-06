from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .analysis import (
    affected_segment_ids,
    build_condition_vector,
    build_constraints,
    changed_observation_channels,
    parse_observations,
    parse_sketch,
)
from .audit import build_conflicts_and_reviews
from .constants import (
    CHANGE_CODE_NAMES,
    CHANGE_CODES,
    CHANGE_LABELS,
    IMAGE_HEIGHT,
    IMAGE_WIDTH,
    MORPHOLOGY_LABELS,
    OFFSET_TOLERANCE_PX,
)
from .evolution import (
    EvolutionArtifacts,
    classify_offset,
    compare_offsets_to_truth,
    generate_evolution,
    offset_direction,
    truth_not_applicable,
)
from .io_utils import input_hash
from .models import Observations, SketchParseResult


@dataclass
class RoundBundle:
    sample: dict[str, Any]
    parsed: SketchParseResult
    observations: Observations
    artifacts: EvolutionArtifacts
    constraints: list[Any]
    conditions: dict[str, Any]
    sections: dict[str, Any]
    conflicts: list[dict[str, Any]]
    review_list: dict[str, Any]
    quality: dict[str, Any]
    input_hash: str
    seed: int


def _observation_warnings(observations: Observations) -> list[str]:
    warnings: list[str] = []
    tide_min, tide_max = observations.tide_range_m
    if not tide_min <= observations.tide_level_m <= tide_max:
        warnings.append("当日潮位超出登记潮位区间")
    if observations.wave_energy > 1.5:
        warnings.append("波浪能量超出常规范围 0~1.5")
    return warnings


def _observations_equal(first: Observations, second: Observations) -> bool:
    return (
        first.tide_level_m == second.tide_level_m
        and first.tide_range_m == second.tide_range_m
        and first.wave_direction_deg == second.wave_direction_deg
        and first.wave_energy == second.wave_energy
        and first.wave_period_s == second.wave_period_s
    )


def _section_records(
    parsed: SketchParseResult, artifacts: EvolutionArtifacts
) -> tuple[dict[str, Any], dict[str, Any]]:
    evolution_map = {
        item.section_id: item for item in artifacts.section_evolutions
    }
    constraint_index = {
        item.section.id: index
        for index, item in enumerate(artifacts.generated_constraints)
    }
    records: list[dict[str, Any]] = []
    consistency_errors: list[str] = []
    for section in parsed.sections:
        evolution = evolution_map.get(section.id)
        extracted = artifacts.extracted_offsets.get(section.id)
        record: dict[str, Any] = {
            "segment_id": section.id,
            "start_vertex": section.start_vertex_id,
            "end_vertex": section.end_vertex_id,
            "vertex_ids": list(section.vertex_ids),
            "key_vertex_ids": section.key_vertex_ids(),
            "morphology": section.morphology,
            "morphology_label": MORPHOLOGY_LABELS.get(
                section.morphology or "", section.morphology
            ),
            "geometry_valid": section.geometry_valid,
            "morphology_valid": section.morphology_valid,
            "generated": section.generated,
            "invalid_reasons": list(section.invalid_reasons),
            "sparse": section.sparse,
            "length_px": round(section.length_px, 6),
            "response_channels": list(section.response_channels),
            "horizontal_band": list(section.horizontal_band),
            "vertical_band": list(section.vertical_band),
            "offset_px": None,
            "offset_direction": None,
            "offset_magnitude_px": None,
            "class": None,
            "class_label": None,
        }
        if section.generated and evolution is not None:
            measured = extracted
            if measured is None:
                consistency_errors.append(f"{section.id}: offset extraction failed")
                measured = evolution.offset_px
            measured_class = classify_offset(measured)
            if measured_class != evolution.change_class:
                consistency_errors.append(
                    f"{section.id}: measured class {measured_class} != decoded {evolution.change_class}"
                )
            measured_direction = offset_direction(measured)
            record.update(
                {
                    "offset_px": round(float(measured), 6),
                    "offset_direction": measured_direction,
                    "offset_magnitude_px": round(abs(float(measured)), 6),
                    "class": measured_class,
                    "class_label": CHANGE_LABELS[measured_class],
                    "latent_offset_px": round(evolution.offset_px, 6),
                    "allowed_offset_px": [
                        round(evolution.allowed_min_px, 6),
                        round(evolution.allowed_max_px, 6),
                    ],
                }
            )
            index = constraint_index[section.id]
            zone = artifacts.zone_id == index
            codes = np.unique(artifacts.class_raster[zone])
            expected_code = CHANGE_CODES[measured_class]
            if codes.tolist() != [expected_code]:
                consistency_errors.append(
                    f"{section.id}: class raster codes {codes.tolist()} != {expected_code}"
                )
            offset_values = artifacts.offset_raster[zone]
            if offset_values.size and not np.allclose(
                offset_values,
                np.float32(measured),
                rtol=0.0,
                atol=1e-5,
            ):
                consistency_errors.append(f"{section.id}: offset raster mismatch")
        elif section.geometry_valid:
            record["generation_exclusion_reason"] = "morphology_not_usable"
        records.append(record)

    section_payload = {
        "segments": records,
        "sketch_issues": parsed.sketch_issues,
        "data_issues": [
            item
            for item in parsed.sketch_issues
            if item.get("code")
            in {
                "sparse_segment",
                "missing_morphology",
                "unknown_morphology",
                "invalid_geometry",
                "sparse_vertices",
            }
        ],
        "class_legend": {
            code: {
                "name": name,
                "label": CHANGE_LABELS[name],
            }
            for code, name in CHANGE_CODE_NAMES.items()
        },
        "morphology_legend": {
            name: MORPHOLOGY_LABELS[name]
            for name in MORPHOLOGY_LABELS
        },
    }
    consistency = {
        "valid": not consistency_errors,
        "errors": consistency_errors,
        "offset_raster_matches_segments": all(
            "offset raster mismatch" not in error for error in consistency_errors
        ),
        "class_raster_matches_segments": all(
            "class raster codes" not in error for error in consistency_errors
        ),
    }
    return section_payload, consistency


def build_round_bundle(
    sample: dict[str, Any],
    *,
    seed: int,
    base_observations: Observations | None = None,
    observation_overrides: dict[str, Any] | None = None,
) -> RoundBundle:
    parsed = parse_sketch(sample["sketch"])
    observations = parse_observations(sample["observations"])
    sketch_image_size = sample["sketch"].get("image_size", [IMAGE_WIDTH, IMAGE_HEIGHT])
    if (
        not isinstance(sketch_image_size, (list, tuple))
        or len(sketch_image_size) != 2
    ):
        raise ValueError("sketch.image_size 必须为 [宽, 高]")
    width, height = int(sketch_image_size[0]), int(sketch_image_size[1])
    if width <= 0 or height <= 0:
        raise ValueError("sketch.image_size 必须为正整数")

    constraints = build_constraints(parsed, observations)
    artifacts = generate_evolution(
        parsed,
        constraints,
        observations,
        seed,
        image_size=(width, height),
    )
    conflicts, review_items, traceability = build_conflicts_and_reviews(
        parsed, artifacts.generated_constraints, artifacts.section_evolutions, observations
    )
    section_payload, class_consistency = _section_records(parsed, artifacts)
    truth = sample.get("truth")
    if base_observations is None:
        truth_observations = (
            truth.get("observations") if isinstance(truth, dict) else None
        )
        if truth_observations is not None:
            try:
                base_observations = parse_observations(truth_observations)
            except Exception:
                base_observations = observations
        else:
            base_observations = observations

    truth_applicable = True
    truth_reason = ""
    if isinstance(truth, dict):
        truth_seed = truth.get("seed")
        if truth_seed is not None and int(truth_seed) != int(seed):
            truth_applicable = False
            truth_reason = "随机种子与样本真值不一致"
        truth_observations = truth.get("observations")
        if truth_observations is not None:
            try:
                reference_observations = parse_observations(truth_observations)
            except Exception:
                truth_applicable = False
                truth_reason = "样本真值观测字段无效"
            else:
                if not _observations_equal(reference_observations, observations):
                    truth_applicable = False
                    truth_reason = "当日观测与样本真值对应的观测不一致"
        elif not _observations_equal(base_observations, observations):
            truth_applicable = False
            truth_reason = "当日观测相对样本基线已改变"
    if not isinstance(truth, dict):
        truth_comparison = None
    elif truth_applicable:
        truth_comparison = compare_offsets_to_truth(
            parsed,
            artifacts.section_evolutions,
            artifacts.extracted_offsets,
            truth,
        )
    else:
        truth_comparison = truth_not_applicable(truth_reason)

    changed_channels = changed_observation_channels(base_observations, observations)
    impact_segments = affected_segment_ids(parsed, changed_channels)
    condition_vector = build_condition_vector(observations)
    conditions = {
        "observations": {
            "tide_level_m": observations.tide_level_m,
            "tide_range_m": list(observations.tide_range_m),
            "wave_direction_deg": observations.wave_direction_deg,
            "wave_energy": observations.wave_energy,
            "wave_period_s": observations.wave_period_s,
            "observed_at": observations.observed_at,
        },
        "condition_vector": condition_vector.as_list(),
        "condition_vector_schema": [
            "tide_level_m",
            "tide_normalized",
            "tide_range_min_m",
            "tide_range_max_m",
            "wave_direction_deg",
            "wave_direction_sin",
            "wave_direction_cos",
            "wave_energy",
            "wave_period_s",
        ],
        "changed_channels": changed_channels,
        "affected_segment_ids": impact_segments,
        "observation_overrides": observation_overrides or {},
        "channels_to_response_segments": {
            channel: [
                section.id
                for section in parsed.sections
                if section.generated and channel in section.response_channels
            ]
            for channel in ("tide", "wave")
        },
    }

    review_payload = {
        "items": review_items,
        "sorted_by": "affected_length_px_desc",
        "traceability": traceability,
    }
    warnings = _observation_warnings(observations)
    quality = {
        "seed": seed,
        "same_input_pixel_identical_contract": True,
        "truth_comparison": truth_comparison,
        "class_consistency": class_consistency,
        "class_connectivity": artifacts.connectivity,
        "conflict_traceability": traceability,
        "observation_warnings": warnings,
        "image_shape": [int(artifacts.evolution_image.shape[1]), int(artifacts.evolution_image.shape[0])],
        "offset_tolerance_px": OFFSET_TOLERANCE_PX,
        "generated_segment_ids": [
            item.section_id for item in artifacts.section_evolutions
        ],
        "excluded_segment_ids": [
            section.id for section in parsed.sections if not section.generated
        ],
        "all_checks_passed": bool(
            class_consistency["valid"]
            and artifacts.connectivity["continuous_regions"]
            and traceability["valid"]
            and (
                truth_comparison is None
                or truth_comparison["valid"]
            )
        ),
    }
    return RoundBundle(
        sample=sample,
        parsed=parsed,
        observations=observations,
        artifacts=artifacts,
        constraints=constraints,
        conditions=conditions,
        sections=section_payload,
        conflicts=conflicts,
        review_list=review_payload,
        quality=quality,
        input_hash=input_hash(sample),
        seed=seed,
    )
