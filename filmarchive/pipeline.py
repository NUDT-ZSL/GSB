"""端到端管线编排，保证校验先于写入、数据库整事务原子落盘。"""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import config as C
from . import generator, storage, validation
from .artifacts import locate_artifacts
from .codec import evaluate_all
from .correction import run_correction
from .grading import grade_results
from .metrics import block_psnr, block_psnr_naive, block_ssim, block_ssim_naive


def _write_csv(path, rows, fieldnames):
    tmp_path = Path(str(path) + ".tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    tmp_path.replace(path)


def _json_safe(value):
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, float) and (value == np.inf or value == -np.inf):
        return "inf"
    return value


def run_pipeline(
    repo_root,
    count=generator.DEFAULT_SAMPLE_COUNT,
    base_seed=generator.BASE_SEED,
    candidates=C.DEFAULT_CANDIDATES,
    threshold_config=None,
):
    """执行完整离线管线并返回 run_id 与汇总信息。"""
    repo_root = Path(repo_root)
    samples_dir = repo_root / "samples"
    out_dir = repo_root / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 全部非法输入校验先于任何写入
    validation.validate_candidates(candidates)
    if threshold_config is None:
        threshold_config = C.default_thresholds()
    validation.validate_threshold_config(threshold_config)

    run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_%f")
    created_at = datetime.now(timezone.utc).isoformat()

    manifest = generator.write_samples(samples_dir, count=count, base_seed=base_seed)
    comparison_rows = []
    artifact_rows = []
    verdict_rows = []
    summaries = []

    for entry in manifest:
        truth, negative = generator.load_sample(
            samples_dir / entry["truth_file"], samples_dir / entry["negative_file"]
        )
        validation.validate_truth_shapes(truth)
        scan = 255 - negative
        validation.validate_image_matches(scan, truth)

        sample_name = entry["name"]
        corrected_u8, estimates, correction_summary = run_correction(
            sample_name, truth, scan, out_dir
        )

        # 独立实现一致性检查（朴素 SSIM 与向量化分块 SSIM）
        probe = candidates[0]
        from .codec import encode_decode

        probe_decoded, _ = encode_decode(corrected_u8, probe)
        ssim_vector = block_ssim(corrected_u8, probe_decoded)
        ssim_naive = block_ssim_naive(corrected_u8, probe_decoded)
        if not np.allclose(ssim_vector, ssim_naive, atol=1e-10, rtol=0):
            raise AssertionError("分块 SSIM 独立实现不一致")
        psnr_vector = block_psnr(corrected_u8, probe_decoded)
        psnr_naive = block_psnr_naive(corrected_u8, probe_decoded)
        finite = np.isfinite(psnr_vector)
        if not np.allclose(psnr_vector[finite], psnr_naive[finite], atol=1e-10, rtol=0):
            raise AssertionError("分块 PSNR 独立实现不一致")
        if not np.array_equal(np.isinf(psnr_vector), np.isinf(psnr_naive)):
            raise AssertionError("分块 PSNR inf 判定不一致")

        combo_results = evaluate_all(corrected_u8, truth["mask"], candidates)
        for result in combo_results:
            row = result.to_row(sample_name)
            row["run_id"] = run_id
            row["metrics_json"] = json.dumps(
                _json_safe(
                    {
                        "channel_rmse": result.channel_rmse,
                        "zone_scores": result.zone_scores,
                    }
                ),
                ensure_ascii=False,
                sort_keys=True,
            )
            comparison_rows.append(row)

            records = locate_artifacts(corrected_u8, result.decoded, truth["mask"])
            for record in records:
                artifact_rows.append(
                    {
                        "run_id": run_id,
                        "sample": sample_name,
                        "combo_id": result.candidate.combo_id,
                        "y": record["y"],
                        "x": record["x"],
                        "zone": record["zone"],
                        "zone_name": record["zone_name"],
                        "artifact_type": record["type"],
                        "reason": record["reason"],
                        "strength": record["strength"],
                    }
                )

        graded = grade_results(combo_results, list(candidates), threshold_config)
        for graded_entry in graded:
            for purpose, purpose_result in graded_entry["purposes"].items():
                verdict_rows.append(
                    {
                        "run_id": run_id,
                        "sample": sample_name,
                        "combo_id": graded_entry["combo_id"],
                        "purpose": purpose,
                        "threshold_version": threshold_config.version,
                        "passed": int(purpose_result["passed"]),
                        "rank": purpose_result["rank"],
                        "reject_reason": purpose_result["reject_reason"],
                        "fallback_json": json.dumps(
                            _json_safe(purpose_result["fallback"]),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "triggers_json": json.dumps(
                            _json_safe(purpose_result["triggers"]),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                    }
                )

        _write_artifact_geojson(out_dir, sample_name, run_id, artifact_rows)
        summaries.append(
            {
                "sample": sample_name,
                "correction": correction_summary,
                "estimates": {
                    "estimated_gains": [
                        float(v) for v in estimates["estimated_gains"]
                    ],
                    "estimated_vignette_k": estimates["estimated_vignette_k"],
                },
            }
        )

    comparison_fields = list(comparison_rows[0].keys())
    _write_csv(out_dir / "comparison_table.csv", comparison_rows, comparison_fields)
    artifact_fields = list(artifact_rows[0].keys()) if artifact_rows else [
        "run_id",
        "sample",
        "combo_id",
        "y",
        "x",
        "zone",
        "zone_name",
        "artifact_type",
        "reason",
        "strength",
    ]
    _write_csv(out_dir / "artifacts.csv", artifact_rows, artifact_fields)
    _write_csv(
        out_dir / "verdicts.csv",
        verdict_rows,
        list(verdict_rows[0].keys()),
    )

    db_path = out_dir / "film_archive.db"
    connection = storage.connect(db_path)
    try:
        storage.persist_run(
            connection,
            run_id,
            created_at,
            threshold_config,
            comparison_rows,
            artifact_rows,
            verdict_rows,
        )
    finally:
        connection.close()

    run_summary = {
        "run_id": run_id,
        "created_at": created_at,
        "threshold_version": threshold_config.version,
        "sample_count": len(manifest),
        "candidate_count": len(candidates),
        "comparison_rows": len(comparison_rows),
        "artifact_rows": len(artifact_rows),
        "verdict_rows": len(verdict_rows),
        "db_path": str(db_path),
        "samples": summaries,
    }
    with open(out_dir / "run_summary.json", "w", encoding="utf-8") as handle:
        json.dump(_json_safe(run_summary), handle, ensure_ascii=False, indent=2)
    return run_summary


def _write_artifact_geojson(out_dir, sample_name, run_id, all_rows):
    rows = [row for row in all_rows if row["sample"] == sample_name]
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [row["x"], row["y"]]},
            "properties": {
                "combo_id": row["combo_id"],
                "zone": row["zone_name"],
                "artifact_type": row["artifact_type"],
                "reason": row["reason"],
                "strength": row["strength"],
            },
        }
        for row in rows
    ]
    payload = {"type": "FeatureCollection", "run_id": run_id, "features": features}
    with open(
        out_dir / ("%s_artifacts.json" % sample_name), "w", encoding="utf-8"
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
