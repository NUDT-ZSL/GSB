"""Deterministic report and generation-log assembly."""

from __future__ import annotations

from typing import Any

from .conditioning import condition_summary
from .parser import public_shot_summary
from .settings import condition_config_payload


SCHEMA_VERSION = "1.0"


def _shot_results_by_ordinal(shot_rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {row["ordinal"]: row for row in shot_rows}


def build_report(
    task: dict[str, Any],
    parsed: dict[str, Any],
    shot_rows: list[dict[str, Any]],
    config: dict[str, Any],
    consistency: dict[str, Any],
    reference_manifest_sha256: str,
) -> dict[str, Any]:
    rows = _shot_results_by_ordinal(shot_rows)
    completed_rows = [
        row for row in shot_rows if row["status"] == "completed" and row["result_json"]
    ]
    failed_rows = [
        row for row in shot_rows if row["status"] == "failed"
    ]
    degradations: list[dict[str, Any]] = []
    condition_entries: list[dict[str, Any]] = []
    generation_entries: list[dict[str, Any]] = []
    style_entries: list[dict[str, Any]] = []
    reference_entries: list[dict[str, Any]] = []

    for row in completed_rows:
        result = row["result_json"]
        shot_summary = public_shot_summary(result["shot"])
        condition_entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": shot_summary["shot_id"],
                "shot_number": shot_summary["shot_number"],
                **condition_summary(result["condition"]),
            }
        )
        generation_entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": shot_summary["shot_id"],
                "shot_number": shot_summary["shot_number"],
                "status": row["status"],
                "shot_seed": result["generation"]["shot_seed"],
                "latent_sha256": result["generation"]["latent_sha256"],
                "condition_sha256": result["generation"]["condition_sha256"],
                "generation_signature": result["generation"]["generation_signature"],
                "character_bbox": result["generation"]["character_bbox"],
                "raw_artifact": result["artifacts"]["raw"],
                "final_artifact": result["artifacts"]["final"],
                "raw_pixel_sha256": row["raw_sha256"],
                "final_pixel_sha256": row["final_sha256"],
                "decode_failure": None,
            }
        )
        style_entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": shot_summary["shot_id"],
                "shot_number": shot_summary["shot_number"],
                **result["style"],
            }
        )
        reference_entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": shot_summary["shot_id"],
                "shot_number": shot_summary["shot_number"],
                "requested_character": shot_summary["character"],
                "selected_reference": result["reference"]["selected_reference"],
                "reference_kind": result["reference"]["reference_kind"],
                "degraded": result["reference"]["degraded"],
                "degradation": result["reference"]["degradation"],
            }
        )
        if result["reference"]["degradation"]:
            degradations.append(result["reference"]["degradation"])

    for row in failed_rows:
        error = row["error_json"] or {
            "business_code": "GEN000_DECODE_FAILED",
            "code": "DECODE_FAILED",
            "message": "镜头解码失败，错误详情未记录。",
        }
        generation_entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": f"shot_{row['ordinal'] + 1:03d}",
                "shot_number": row["shot_number"],
                "status": "failed",
                "decode_failure": error,
            }
        )

    parse_errors = parsed["errors"]
    style_pass = all(
        entry.get("in_constraints", False) for entry in style_entries
    ) and not failed_rows
    generation_pass = not failed_rows
    parse_pass = not parse_errors
    degradation_count = len(degradations)
    if not generation_pass:
        overall = "fail"
        message = "存在解码失败的镜头；其余镜头已继续生成并保留成功结果。"
    elif (
        not parse_pass
        or not style_pass
        or not consistency["pass"]
        or degradation_count > 0
    ):
        overall = "review"
        message = "管线和关键帧已生成，但存在解析、参考降级、风格或一致性待复核项。"
    else:
        overall = "pass"
        message = "解析、生成、风格投影与跨镜一致性检查全部通过。"

    failed_shots = [
        {
            "ordinal": row["ordinal"],
            "shot_number": row["shot_number"],
            "error": row["error_json"],
        }
        for row in failed_rows
    ]
    conclusion = {
        "overall": overall,
        "message": message,
        "parse_pass": parse_pass,
        "generation_pass": generation_pass,
        "style_pass": style_pass,
        "character_consistency_pass": consistency["character"]["pass"],
        "tone_consistency_pass": consistency["tone"]["pass"],
        "reference_degradation_count": degradation_count,
        "parse_error_count": len(parse_errors),
        "failed_shot_count": len(failed_rows),
        "business_error_codes": sorted(parsed["error_counts"]),
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "task": {
            "task_id": task["id"],
            "fingerprint": task["fingerprint"],
            "seed": task["seed"],
            "config_version": task["config_version"],
            "storyboard_sha256": task["storyboard_sha256"],
            "storyboard_source": task["storyboard_source"],
            "storyboard_text": task["storyboard"],
            "shot_count": task["expected_shot_count"],
            "reference_manifest_sha256": reference_manifest_sha256,
        },
        "input": {
            "resolution": config["resolution"],
            "reference_size": config["reference_size"],
            "weights_raw": config["weights"],
            "condition_dim": config.get("condition_dim", 32),
            "style_constraints": config["style"],
            "consistency_thresholds": config["consistency"],
            "condition_config": condition_config_payload(config),
        },
        "parse": {
            "shots": [
                public_shot_summary(shot) for shot in parsed["shots"]
            ],
            "errors": parse_errors,
            "error_counts": parsed["error_counts"],
            "duplicate_shot_numbers": parsed["duplicate_shot_numbers"],
            "content_row_count": parsed["content_row_count"],
        },
        "references": {
            "style_reference": next(
                (
                    row["result_json"]["style_reference"]
                    for row in completed_rows
                    if row["result_json"].get("style_reference")
                ),
                None,
            ),
            "degradations": degradations,
            "per_shot": reference_entries,
        },
        "conditions": {
            "tensor_shape": [3, int(config.get("condition_dim", 32))],
            "per_shot": condition_entries,
        },
        "generation": {
            "latent_shape": [
                config["latent"]["channels"],
                config["latent"]["height"],
                config["latent"]["width"],
            ],
            "steps_per_shot": int(config["latent"]["steps"]),
            "frames": generation_entries,
            "failed_shots": failed_shots,
        },
        "style": {
            "per_shot": style_entries,
            "all_frames_in_constraints": style_pass,
        },
        "consistency": consistency,
        "conclusion": conclusion,
        "artifacts": {
            "report": "report.json",
            "generation_log": "generation_log.json",
            "contact_sheet": "contact_sheet.png" if completed_rows else None,
            "frames": [
                row["result_json"]["artifacts"]["final"]
                for row in completed_rows
            ],
            "raw_frames": [
                row["result_json"]["artifacts"]["raw"]
                for row in completed_rows
            ],
        },
        "status_snapshot": {
            row["ordinal"]: row["status"] for row in shot_rows
        },
    }


def build_generation_log(
    task: dict[str, Any],
    parsed: dict[str, Any],
    shot_rows: list[dict[str, Any]],
    config: dict[str, Any],
    reference_manifest_sha256: str,
) -> dict[str, Any]:
    completed_rows = [
        row for row in shot_rows if row["status"] == "completed" and row["result_json"]
    ]
    failed_rows = [
        row for row in shot_rows if row["status"] == "failed"
    ]
    entries: list[dict[str, Any]] = []
    degradations: list[dict[str, Any]] = []
    for row in completed_rows:
        result = row["result_json"]
        degradation = result["reference"]["degradation"]
        if degradation:
            degradations.append(degradation)
        entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": result["shot"]["shot_id"],
                "shot_number": row["shot_number"],
                "status": "completed",
                "shot_seed": result["generation"]["shot_seed"],
                "condition_sha256": result["condition"]["tensor_sha256"],
                "condition_vector_sha256": result["condition"]["vector_sha256"],
                "conditions": {
                    "weights_normalized": result["condition"]["weights_normalized"],
                    "block_norms": result["condition"]["block_norms"],
                },
                "reference": result["reference"],
                "latent_shape": result["generation"]["latent_shape"],
                "latent_sha256": result["generation"]["latent_sha256"],
                "steps": result["generation"]["steps"],
                "raw_pixel_sha256": row["raw_sha256"],
                "final_pixel_sha256": row["final_sha256"],
                "raw_artifact": result["artifacts"]["raw"],
                "final_artifact": result["artifacts"]["final"],
                "style_projection": result["style"]["correction"],
            }
        )
    for row in failed_rows:
        entries.append(
            {
                "ordinal": row["ordinal"],
                "shot_id": f"shot_{row['ordinal'] + 1:03d}",
                "shot_number": row["shot_number"],
                "status": "failed",
                "error": row["error_json"],
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": task["id"],
        "fingerprint": task["fingerprint"],
        "seed": task["seed"],
        "config_version": task["config_version"],
        "condition_config": condition_config_payload(config),
        "reference_manifest_sha256": reference_manifest_sha256,
        "storyboard_sha256": task["storyboard_sha256"],
        "storyboard_source": task["storyboard_source"],
        "storyboard_text": task["storyboard"],
        "weights_raw": config["weights"],
        "parse_errors": parsed["errors"],
        "reference_degradations": degradations,
        "shots": entries,
        "failed_shots": [
            {
                "ordinal": row["ordinal"],
                "shot_number": row["shot_number"],
                "error": row["error_json"],
            }
            for row in failed_rows
        ],
    }
