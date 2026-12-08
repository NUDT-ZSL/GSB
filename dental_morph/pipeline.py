from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw

from dental_morph.common import (
    RESIDUAL_THRESHOLD,
    SCHEMA_VERSION,
    read_json,
    run_length_encode,
    sha256_file,
    sha256_json,
    write_json,
)
from dental_morph.coverage import build_coverage, infer_design_sites
from dental_morph.features import (
    attach_canonical_coverage,
    extract_view_features,
    load_view_data,
)
from dental_morph.matching import match_views
from dental_morph.prediction import predict_and_classify_sites
from dental_morph.storage import readback_snapshot, replace_batch


def _manifest_input_files(batch_dir: Path, manifest: dict[str, Any]) -> list[tuple[str, str, str]]:
    entries: dict[str, str] = {}

    def add(relative_path: str, role: str) -> None:
        if relative_path and relative_path not in entries:
            entries[relative_path] = role

    add("manifest.json", "manifest")
    for view in manifest.get("views", []):
        add(str(view.get("image", "")), "image")
        add(str(view.get("calibration", "")), "calibration")
        add(str(view.get("missing_mask", "")), "missing_mask")
    truth_path = manifest.get("truth")
    if truth_path:
        add(str(truth_path), "reference_truth")
        reference_dir = (batch_dir / str(truth_path)).parent
        for path in sorted(reference_dir.glob("*")):
            if path.is_file():
                add(str(path.relative_to(batch_dir)), "reference_truth")
    output = []
    for relative_path, role in sorted(entries.items()):
        path = batch_dir / relative_path
        if path.is_file():
            output.append((relative_path, sha256_file(path), role))
    return output


def _input_fingerprint(input_files: Sequence[tuple[str, str, str]]) -> str:
    digest_input = [[path, digest, role] for path, digest, role in input_files]
    return sha256_json(digest_input)


def _public_view_payload(
    *,
    view_id: str,
    view_spec: dict[str, Any],
    image_path: str,
    image_sha: str,
    calibration_sha: str,
    image_width: int,
    image_height: int,
    error_code: str | None,
    error_message: str | None,
    features: Sequence[dict[str, Any]],
    teeth: Sequence[dict[str, Any]],
    coverage_runs: Sequence[Sequence[int]],
    coverage_pixel_count: int,
    pose: dict[str, Any],
) -> dict[str, Any]:
    return {
        "view_id": view_id,
        "image_path": image_path,
        "image_sha256": image_sha,
        "calibration_sha256": calibration_sha,
        "image_width": int(image_width),
        "image_height": int(image_height),
        "error_code": error_code,
        "error_message": error_message,
        "feature_count": len(features),
        "features": list(features),
        "teeth": list(teeth),
        "coverage_runs": [list(map(int, run)) for run in coverage_runs],
        "coverage_pixel_count": int(coverage_pixel_count),
        "pose": pose,
        "manifest_view": {
            "image": view_spec.get("image"),
            "calibration": view_spec.get("calibration"),
            "missing_mask": view_spec.get("missing_mask"),
        },
    }


def _write_csv(path: Path, rows: Sequence[dict[str, Any]], fieldnames: Sequence[str]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row.get(field, "") for field in fieldnames})
    path.write_text(buffer.getvalue(), encoding="utf-8", newline="\n")


def _sanitize_for_json(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {
            key: _sanitize_for_json(value)
            for key, value in payload.items()
            if key not in {"union_mask", "zone_mask"}
        }
    if isinstance(payload, list):
        return [_sanitize_for_json(value) for value in payload]
    if isinstance(payload, tuple):
        return [_sanitize_for_json(value) for value in payload]
    if isinstance(payload, np.ndarray):
        return payload.tolist()
    if isinstance(payload, (np.integer,)):
        return int(payload)
    if isinstance(payload, (np.floating,)):
        return float(payload)
    if isinstance(payload, Path):
        return str(payload)
    return payload


def _comparison_sections(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "coverage": {
            "summary": snapshot.get("coverage_summary", []),
            "runs": snapshot.get("coverage_runs", []),
        },
        "matching_residuals": snapshot.get("match_pairs", []),
        "match_overlap_pixels": snapshot.get("match_pair_overlap_runs", []),
        "matches": snapshot.get("matches", []),
        "design_regions": {
            "regions": snapshot.get("design_regions", []),
            "uncovered_runs": snapshot.get("design_region_uncovered_runs", []),
        },
        "predictions": snapshot.get("predictions", []),
        "recommendations": snapshot.get("recommendations", []),
    }


def _compare_snapshots(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    if previous is None:
        return {
            "status": "baseline_no_previous_run",
            "input_changed": False,
            "field_identical": None,
            "sections": {},
        }
    previous_batch = previous.get("batch", {})
    current_batch = current.get("batch", {})
    input_changed = previous_batch.get("input_fingerprint") != current_batch.get("input_fingerprint")
    previous_sections = _comparison_sections(previous)
    current_sections = _comparison_sections(current)
    section_results = {}
    for section_name in sorted(previous_sections):
        previous_value = previous_sections[section_name]
        current_value = current_sections[section_name]
        identical = previous_value == current_value
        section_results[section_name] = {
            "identical": identical,
            "previous_sha256": sha256_json(previous_value),
            "current_sha256": sha256_json(current_value),
        }
    all_identical = all(result["identical"] for result in section_results.values())
    if input_changed:
        if all_identical:
            status = "input_changed_recomputed_no_analysis_difference"
        else:
            status = "input_changed_recomputed_differences_recorded"
    elif all_identical:
        status = "same_input_field_identical"
    else:
        status = "same_input_field_mismatch"
    return {
        "status": status,
        "input_changed": bool(input_changed),
        "field_identical": bool(all_identical),
        "sections": section_results,
    }


def _render_feature_map(
    output_path: Path,
    canonical_width: int,
    canonical_height: int,
    coverage_union: np.ndarray,
    sites: Sequence[dict[str, Any]],
    predictions: Sequence[dict[str, Any]],
    recommendations: Sequence[dict[str, Any]],
) -> None:
    canvas = np.zeros((canonical_height, canonical_width, 3), dtype=np.uint8)
    canvas[..., :] = np.array([22, 24, 30], dtype=np.uint8)
    covered_color = np.array([52, 62, 70], dtype=np.uint8)
    canvas[coverage_union] = covered_color
    image = Image.fromarray(canvas, mode="RGB")
    draw = ImageDraw.Draw(image)
    category_colors = {
        "auto_complete": (53, 196, 126),
        "manual_inpaint": (246, 181, 58),
        "remold_required": (232, 76, 76),
    }
    prediction_map = {prediction["site_id"]: prediction for prediction in predictions}
    recommendation_map = {recommendation["site_id"]: recommendation for recommendation in recommendations}
    for site in sites:
        bbox = site["arch_bbox"]
        recommendation = recommendation_map.get(site["site_id"], {})
        color = category_colors.get(recommendation.get("category"), (190, 190, 190))
        draw.rectangle(
            [
                int(round(bbox["left"])),
                int(round(bbox["top"])),
                int(round(bbox["right"])),
                int(round(bbox["bottom"])),
            ],
            outline=color,
            width=2,
        )
        prediction = prediction_map.get(site["site_id"])
        if prediction:
            for side, points in prediction["predicted_boundaries"].items():
                side_color = (93, 205, 255) if side == "left" else (255, 146, 91)
                integer_points = [(int(round(point[0])), int(round(point[1]))) for point in points]
                if len(integer_points) >= 2:
                    draw.line(integer_points, fill=side_color, width=3)
            for contact in prediction["predicted_contacts"]:
                center_x = int(round(contact["arch_x"]))
                center_y = int(round(contact["arch_y"]))
                draw.ellipse(
                    [center_x - 5, center_y - 5, center_x + 5, center_y + 5],
                    outline=(227, 113, 255),
                    width=2,
                )
        label = f"{site['site_id']} {recommendation.get('category', 'prediction')} {recommendation.get('confidence', 0.0):.3f}"
        draw.text((int(round(bbox["left"])), max(4, int(round(bbox["top"])) - 15)), label, fill=color)
    image.save(output_path)


def _render_markdown_report(analysis: dict[str, Any]) -> str:
    batch_id = analysis["batch_id"]
    lines = [
        f"# 牙冠形态分析报告：{batch_id}",
        "",
        f"- 输入目录：`{analysis['batch_dir']}`",
        f"- 输入指纹：`{analysis['input_fingerprint']}`",
        f"- 视角：{len(analysis['views'])}，有效 {sum(1 for view in analysis['views'] if not view['error_code'])}",
        f"- 待补全区段：{len(analysis['sites'])}",
        f"- 状态：`{analysis['status']}`",
        "",
        "## 视角校验",
        "",
    ]
    if analysis["view_errors"]:
        for error in analysis["view_errors"]:
            lines.append(f"- `{error['view_id']}`：`{error['code']}`，{error['message']}")
    else:
        lines.append("- 全部视角通过尺寸、标定和像素网格校验。")
    lines.extend(
        [
            "",
            "## 缺牙区建议",
            "",
            "| 区域 | 牙位 | 分类 | 置信度 | 覆盖率缺口 | 预测残差 | 源视角与权重 | 源匹配残差 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for recommendation in analysis["recommendations"]:
        weights = ", ".join(
            f"{view_id}={weight:.4f}"
            for view_id, weight in recommendation["source_view_weights"].items()
        )
        residuals = ", ".join(
            f"{view_id}={value:.4f}"
            for view_id, value in recommendation["supporting_match_residuals"].items()
        )
        lines.append(
            f"| `{recommendation['site_id']}` | {recommendation['tooth_id']} | "
            f"{recommendation['category_label']} (`{recommendation['category']}`) | "
            f"{recommendation['confidence']:.4f} | {recommendation['coverage_gap_ratio']:.4f} | "
            f"{recommendation['prediction_residual']:.4f} | {weights or '无'} | {residuals or '无'} |"
        )
    lines.extend(["", "## 分类清单", ""])
    for category, sites in analysis["category_lists"].items():
        lines.append(f"- `{category}`：{', '.join(sites) if sites else '无'}")
    lines.extend(
        [
            "",
            "## 重跑一致性",
            "",
            f"- 状态：`{analysis['rerun_comparison']['status']}`",
            f"- 输入是否变化：`{analysis['rerun_comparison']['input_changed']}`",
            f"- 关键字段是否一致：`{analysis['rerun_comparison']['field_identical']}`",
            "",
            "## 输出",
            "",
            "- `view_features.csv` / `features.json`：逐视角特征点表",
            "- `matching.json` / `cross_view_matches.csv`：跨视角对应点与残差",
            "- `coverage.json` / `coverage_union.png`：像素级覆盖清单与覆盖图",
            "- `design_regions.json`：待补全区段与邻接边界走向",
            "- `predictions.json` / `morphology_map.png`：预测边界、咬合接触与置信度",
            "- `recommendations.json` / `recommendations.csv`：互斥三类建议与源视角依据",
            "- `readback_snapshot.json`：SQLite 回读快照",
            "",
        ]
    )
    return "\n".join(lines)


def run_pipeline(
    batch_dir: str | Path,
    output_dir: str | Path = "output/analysis",
    database_path: str | Path = "output/dental_analysis.sqlite3",
    *,
    residual_threshold: float = RESIDUAL_THRESHOLD,
    verbose: bool = True,
) -> dict[str, Any]:
    batch_dir = Path(batch_dir)
    output_dir = Path(output_dir)
    database_path = Path(database_path)
    manifest_path = batch_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest not found: {manifest_path}")
    manifest = read_json(manifest_path)
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema version: {manifest.get('schema_version')}")
    batch_id = str(manifest["batch_id"])
    batch_output_dir = output_dir / batch_id
    batch_output_dir.mkdir(parents=True, exist_ok=True)
    previous_snapshot_path = batch_output_dir / "readback_snapshot.json"
    previous_snapshot = read_json(previous_snapshot_path) if previous_snapshot_path.is_file() else None

    input_files = _manifest_input_files(batch_dir, manifest)
    input_fingerprint = _input_fingerprint(input_files)
    manifest_sha = sha256_file(manifest_path)
    canonical_width = int(manifest["layout"]["canonical_width"])
    canonical_height = int(manifest["layout"]["canonical_height"])
    view_specs = manifest.get("views", [])
    public_views = []
    view_features: dict[str, dict[str, list[dict[str, Any]]]] = {}
    coverage_by_view: dict[str, np.ndarray] = {}
    view_errors = []
    valid_view_ids = []

    for view_spec in view_specs:
        view_id = str(view_spec.get("view_id", "UNKNOWN"))
        image_relative = str(view_spec.get("image", ""))
        calibration_relative = str(view_spec.get("calibration", ""))
        image_path = batch_dir / image_relative
        calibration_path = batch_dir / calibration_relative
        image_sha = sha256_file(image_path) if image_path.is_file() else ""
        calibration_sha = sha256_file(calibration_path) if calibration_path.is_file() else ""
        view_data, view_error = load_view_data(batch_dir, manifest, view_spec)
        if view_error is not None or view_data is None:
            error_code = view_error["code"] if view_error else "E_VIEW"
            error_message = view_error["message"] if view_error else "unknown view validation error"
            view_errors.append(
                {
                    "view_id": view_id,
                    "code": "E_VIEW",
                    "message": error_message,
                }
            )
            public_views.append(
                _public_view_payload(
                    view_id=view_id,
                    view_spec=view_spec,
                    image_path=image_relative,
                    image_sha=image_sha,
                    calibration_sha=calibration_sha,
                    image_width=int(view_spec.get("image_width", 0)),
                    image_height=int(view_spec.get("image_height", 0)),
                    error_code=error_code,
                    error_message=error_message,
                    features=[],
                    teeth=[],
                    coverage_runs=[],
                    coverage_pixel_count=0,
                    pose={},
                )
            )
            view_features[view_id] = {"outer": [], "proximal": [], "contact": []}
            continue
        valid_view_ids.append(view_id)
        extracted = extract_view_features(batch_dir, manifest, view_data)
        coverage_mask, coverage_stats = attach_canonical_coverage(
            view_data,
            view_data.image,
            canonical_width,
            canonical_height,
        )
        coverage_by_view[view_id] = coverage_mask
        grouped: dict[str, list[dict[str, Any]]] = {"outer": [], "proximal": [], "contact": []}
        for feature in extracted["features"]:
            grouped.setdefault(feature["feature_type"], []).append(feature)
        view_features[view_id] = grouped
        coverage_runs = run_length_encode(coverage_mask)
        public_views.append(
            _public_view_payload(
                view_id=view_id,
                view_spec=view_spec,
                image_path=image_relative,
                image_sha=image_sha,
                calibration_sha=calibration_sha,
                image_width=int(view_data.image.shape[1]),
                image_height=int(view_data.image.shape[0]),
                error_code=None,
                error_message=None,
                features=extracted["features"],
                teeth=extracted["teeth"],
                coverage_runs=coverage_runs,
                coverage_pixel_count=coverage_stats["canonical_coverage_pixel_count"],
                pose=view_data.calibration.get("pose", {}),
            )
        )

    coverage = build_coverage(
        valid_view_ids,
        coverage_by_view,
        canonical_width,
        canonical_height,
    )
    matches, pair_summaries = match_views(
        valid_view_ids,
        view_features,
        coverage_by_view,
        residual_threshold=residual_threshold,
    )
    sites = infer_design_sites(
        manifest["layout"],
        view_features,
        matches,
        coverage_by_view,
        coverage["union_mask"],
    )
    predictions, recommendations = predict_and_classify_sites(
        manifest["layout"],
        sites,
        view_features,
        matches,
    )
    category_lists: dict[str, list[str]] = {
        "auto_complete": [],
        "manual_inpaint": [],
        "remold_required": [],
    }
    for recommendation in recommendations:
        category_lists[recommendation["category"]].append(recommendation["site_id"])
    status = "complete" if not view_errors else "partial_view_errors"
    analysis = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "batch_dir": str(batch_dir.resolve()),
        "manifest_sha256": manifest_sha,
        "input_fingerprint": input_fingerprint,
        "input_files": input_files,
        "manifest": manifest,
        "status": status,
        "views": public_views,
        "view_errors": view_errors,
        "feature_counts_by_view": {
            view_id: {
                feature_type: len(features)
                for feature_type, features in grouped.items()
            }
            for view_id, grouped in view_features.items()
        },
        "coverage": coverage,
        "matches": matches,
        "match_pairs": pair_summaries,
        "sites": sites,
        "predictions": predictions,
        "recommendations": recommendations,
        "category_lists": category_lists,
        "thresholds": {
            "residual_threshold": residual_threshold,
            "recommendation": recommendations[0]["thresholds"] if recommendations else {},
        },
    }

    coverage_for_json = _sanitize_for_json(coverage)
    sites_for_json = _sanitize_for_json(sites)
    predictions_for_json = _sanitize_for_json(predictions)
    recommendations_for_json = _sanitize_for_json(recommendations)
    feature_rows = []
    for view in public_views:
        for feature in view["features"]:
            feature_rows.append(
                {
                    "view_id": view["view_id"],
                    "feature_type": feature["feature_type"],
                    "tooth_id": feature["tooth_id"],
                    "side": feature["side"] or "",
                    "sequence_index": feature["sequence_index"],
                    "image_x": feature["image_x"],
                    "image_y": feature["image_y"],
                    "arch_x": feature["arch_x"],
                    "arch_y": feature["arch_y"],
                    "curvature": feature["curvature"],
                    "texture_mean": feature["texture_mean"],
                    "texture_std": feature["texture_std"],
                    "texture_gradient": feature["texture_gradient"],
                    "confidence": feature["confidence"],
                }
            )
    _write_csv(
        batch_output_dir / "view_features.csv",
        feature_rows,
        (
            "view_id",
            "feature_type",
            "tooth_id",
            "side",
            "sequence_index",
            "image_x",
            "image_y",
            "arch_x",
            "arch_y",
            "curvature",
            "texture_mean",
            "texture_std",
            "texture_gradient",
            "confidence",
        ),
    )
    _write_csv(
        batch_output_dir / "cross_view_matches.csv",
        matches,
        (
            "pair_id",
            "view_a",
            "view_b",
            "tooth_id",
            "side",
            "method",
            "source_index",
            "target_index",
            "residual",
            "descriptor_distance",
            "geometric_distance",
            "high_residual",
            "conflict",
            "status",
        ),
    )
    recommendation_rows = []
    for recommendation in recommendations:
        recommendation_rows.append(
            {
                "site_id": recommendation["site_id"],
                "tooth_id": recommendation["tooth_id"],
                "category": recommendation["category"],
                "category_label": recommendation["category_label"],
                "confidence": recommendation["confidence"],
                "coverage_gap_ratio": recommendation["coverage_gap_ratio"],
                "prediction_residual": recommendation["prediction_residual"],
                "source_view_ids": "|".join(recommendation["supporting_view_ids"]),
                "source_view_weights": json.dumps(
                    recommendation["source_view_weights"],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "supporting_match_residuals": json.dumps(
                    recommendation["supporting_match_residuals"],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "rationale": recommendation["rationale"],
            }
        )
    _write_csv(
        batch_output_dir / "recommendations.csv",
        recommendation_rows,
        (
            "site_id",
            "tooth_id",
            "category",
            "category_label",
            "confidence",
            "coverage_gap_ratio",
            "prediction_residual",
            "source_view_ids",
            "source_view_weights",
            "supporting_match_residuals",
            "rationale",
        ),
    )
    write_json(batch_output_dir / "features.json", {"views": public_views, "view_errors": view_errors})
    write_json(
        batch_output_dir / "matching.json",
        {"pairs": pair_summaries, "matches": matches, "residual_threshold": residual_threshold},
    )
    write_json(batch_output_dir / "coverage.json", coverage_for_json)
    write_json(batch_output_dir / "design_regions.json", sites_for_json)
    write_json(batch_output_dir / "predictions.json", predictions_for_json)
    write_json(batch_output_dir / "recommendations.json", recommendations_for_json)
    union_mask = coverage["union_mask"]
    Image.fromarray((union_mask.astype(np.uint8) * 255), mode="L").save(batch_output_dir / "coverage_union.png")
    _render_feature_map(
        batch_output_dir / "morphology_map.png",
        canonical_width,
        canonical_height,
        union_mask,
        sites,
        predictions,
        recommendations,
    )
    replace_batch(database_path, analysis)
    snapshot = readback_snapshot(database_path, batch_id)
    write_json(batch_output_dir / "readback_snapshot.json", snapshot)
    rerun_comparison = _compare_snapshots(previous_snapshot, snapshot)
    analysis["rerun_comparison"] = rerun_comparison
    write_json(batch_output_dir / "rerun_comparison.json", rerun_comparison)
    report_payload = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "status": status,
        "batch_dir": str(batch_dir.resolve()),
        "output_dir": str(batch_output_dir.resolve()),
        "database_path": str(database_path.resolve()),
        "manifest_sha256": manifest_sha,
        "input_fingerprint": input_fingerprint,
        "view_errors": view_errors,
        "coverage_pixels": coverage["union_coverage_pixels"],
        "view_coverage_pixels": coverage["view_coverage_pixels"],
        "match_pair_summaries": pair_summaries,
        "sites": sites_for_json,
        "predictions": predictions_for_json,
        "recommendations": recommendations_for_json,
        "category_lists": category_lists,
        "rerun_comparison": rerun_comparison,
        "thresholds": analysis["thresholds"],
    }
    write_json(batch_output_dir / "report.json", report_payload)
    (batch_output_dir / "report.md").write_text(
        _render_markdown_report(analysis),
        encoding="utf-8",
        newline="\n",
    )
    if verbose:
        print(f"batch={batch_id} status={status}")
        print(f"valid_views={len(valid_view_ids)}/{len(view_specs)} errors={len(view_errors)}")
        print(
            "categories="
            + json.dumps(category_lists, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        )
        print(f"database={database_path}")
        print(f"outputs={batch_output_dir}")
        print(f"rerun={rerun_comparison['status']}")
    analysis["output_dir"] = str(batch_output_dir)
    analysis["database_path"] = str(database_path)
    return analysis


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Run offline multi-view dental morphology analysis.")
    parser.add_argument(
        "--batch-dir",
        "--input",
        dest="batch_dir",
        default="output/samples/demo",
        help="generated sample batch directory",
    )
    parser.add_argument("--output-dir", default="output/analysis", help="analysis output root")
    parser.add_argument(
        "--db",
        "--database",
        dest="db",
        default="output/dental_analysis.sqlite3",
        help="SQLite database path",
    )
    parser.add_argument("--residual-threshold", type=float, default=RESIDUAL_THRESHOLD)
    parser.add_argument("--verify-rerun", action="store_true", help="run twice and verify field-level readback identity")
    parser.add_argument("--quiet", action="store_true")
    arguments = parser.parse_args(argv)
    try:
        first_analysis = run_pipeline(
            arguments.batch_dir,
            arguments.output_dir,
            arguments.db,
            residual_threshold=arguments.residual_threshold,
            verbose=not arguments.quiet,
        )
    except (FileNotFoundError, ValueError) as error:
        print(f"E_INPUT: {error}", file=sys.stderr)
        return 2
    if arguments.verify_rerun:
        second_analysis = run_pipeline(
            arguments.batch_dir,
            arguments.output_dir,
            arguments.db,
            residual_threshold=arguments.residual_threshold,
            verbose=not arguments.quiet,
        )
        comparison = second_analysis["rerun_comparison"]
        if comparison["status"] != "same_input_field_identical":
            print(
                f"E_RERUN: expected field-level identity, got {comparison['status']}",
                file=sys.stderr,
            )
            return 3
    return 2 if first_analysis["view_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
