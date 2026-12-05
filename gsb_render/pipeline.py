from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .analytic import analytic_anchor_table, analytic_view_map
from .caustics import run_caustic_verification
from .controlled import run_all_controlled
from .errors import VerificationError
from .image_io import write_rgb_png, write_scalar_png
from .io_utils import array_sha256, dump_json, load_json, sha256_file, write_csv_rows
from .metrics import (
    convergence_summary,
    map_comparison,
    mean_absolute_error,
    normalized_mae,
    region_masks_from_surface_ids,
    region_statistics,
    variance_comparison,
)
from .scene import Scene
from .sampling import STRATEGY_ORDER
from .tracer import PathTracer, luminance
from .geometry import camera_rays, intersect_scene
from .validation import validate_config, validate_scene_references

ROOT = Path(__file__).resolve().parent.parent
WEIGHT_FIELDS = [
    "view_index", "camera_id", "round_index", "sample_index", "pixel_row", "pixel_col",
    "path_id", "selected_strategy", "has_mis_weights",
    "w_bsdf", "w_light", "w_cosine",
    "pdf_bsdf", "pdf_light", "pdf_cosine", "fused_pdf",
    "primary_surface_id", "primary_x", "primary_y", "primary_z",
]


def _mean(values: list[float]) -> float:
    values = [float(v) for v in values if v is not None and np.isfinite(v)]
    return float(np.mean(values)) if values else float("nan")


def _hash_record_files(record_dir: Path) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for path in sorted(record_dir.rglob("*")):
        if not path.is_file() or path.name == "render_record.json":
            continue
        relative = str(path.relative_to(record_dir))
        files[relative] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    return files


def _write_report(path: Path, manifest: dict[str, Any]) -> None:
    cfg = manifest["config"]
    conclusion = manifest["conclusion"]
    agg = manifest["metrics_summary"]["aggregate"]
    conv = manifest["metrics_summary"]["convergence"]
    lines = [
        "# 渲染核验报告",
        "",
        f"- 渲染记录版本: `{manifest['record_version']}`",
        f"- 固定种子: `{cfg['seed']}`",
        f"- 分辨率/总采样: `{cfg['width']}x{cfg['height']}`, {cfg['rounds']} 轮 x {cfg['samples_per_round']} 样本/轮",
        f"- 追踪深度: `{cfg['max_depth']}`",
        f"- 采样占比: `{cfg['strategy_ratios']}`",
        "",
        "## 结论",
        "",
        f"- 业务判定: **{conclusion['decision']}**",
        f"- 可用于展陈: **{conclusion['usable_for_exhibition']}**",
        f"- 推荐版本: `{conclusion['recommended_version']}`",
        "",
        "## 真值与收敛",
        "",
        f"- 主渲染对解析参考亮度 NMAE: `{agg['main_vs_analytic_nmae_lum']:.6f}`",
        f"- 主渲染对独立参考路径追踪 NMAE: `{agg['main_vs_reference_nmae_lum']:.6f}`",
        f"- 独立参考对解析参考 NMAE: `{agg['reference_vs_analytic_nmae_lum']:.6f}`",
        f"- 方差偏差均值: `{agg['variance_absolute_bias_mean']:.6g}`",
        f"- 收敛误差比(末预算/首预算): `{conv['error_ratio_last_over_first']:.4f}`",
        f"- 对数收敛斜率: `{conv['log_log_slope']:.4f}`",
        f"- 收敛判定: `{conv['converges']}`",
        "",
        "## 焦散亮斑",
        "",
    ]
    for family in manifest["metrics_summary"]["caustic_families"]:
        lines.append(
            f"- `{family['family_id']}`: 区域 {family['region_count']} 个, "
            f"默认命中 {family['sampled_hits']}, 高密度参考命中 {family['reference_hits']}, "
            f"平均峰值误差 {family['mean_peak_relative_error']}"
        )
    lines.extend(["", "## 对照场景方差", ""])
    for summary in manifest["metrics_summary"]["controlled_summaries"]:
        lines.append(
            f"- {summary['scene_id']}: 最差单策略 `{summary['worst_single_strategy']}` "
            f"ROI 方差 {summary['worst_single_variance']:.6g}; "
            f"MIS 方差 {summary['mis_variance']:.6g}; "
            f"对最差单策略下降 {summary['reduction_vs_worst_single'] * 100:.2f}%"
        )
    lines.extend([
        "",
        "## 复核入口",
        "",
        "- `python run_render_check.py replay --version " + manifest["record_version"] + "`",
        "- `python run_render_check.py compare --a " + manifest["record_version"] + " --b <other_version>`",
        "- 权重明细: `mis_weight_records.csv`",
        "- 不可信像素: `untrustworthy_pixels.csv`",
        "- 区域误差: `region_metrics.csv`",
        "- 收敛明细: `convergence.csv`",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def execute_verification(
    scene_path: str | Path,
    config_path: str | Path,
    record_dir: str | Path,
    *,
    run_reference: bool = True,
    run_controlled: bool = True,
    controlled_samples: int = 64,
    logger: Callable[[str], None] = print,
) -> dict[str, Any]:
    scene_path = Path(scene_path)
    config_path = Path(config_path)
    record_dir = Path(record_dir)
    record_dir.mkdir(parents=True, exist_ok=True)

    scene_data = load_json(scene_path)
    raw_config = load_json(config_path)
    cfg = validate_config(raw_config)
    validate_scene_references(scene_data)

    scene_input_copy = record_dir / "scene_input.json"
    config_input_copy = record_dir / "sampling_config_input.json"
    shutil.copyfile(scene_path, scene_input_copy)
    shutil.copyfile(config_path, config_input_copy)
    dump_json(record_dir / "sampling_config.json", cfg)

    scene = Scene.from_dict(scene_data)
    manifest_rows = scene.primitive_manifest()
    dump_json(record_dir / "scene_primitives.json", manifest_rows)
    primitive_fields = [
        "order", "id", "kind", "material", "triangle_count", "vertex_count", "grid",
        "bounds", "position", "radius", "normal_rms", "height_min", "height_max", "metadata",
    ]
    write_csv_rows(record_dir / "scene_primitives.csv", primitive_fields, manifest_rows)
    water_normals = scene.water_normal_field()
    if water_normals is not None:
        np.save(record_dir / "water_normal_field.npy", water_normals, allow_pickle=False)

    anchor_rows = analytic_anchor_table(scene, cfg)
    dump_json(record_dir / "analytic_reference_table.json", anchor_rows)
    anchor_fields = sorted({key for row in anchor_rows for key in row})
    write_csv_rows(record_dir / "analytic_reference_table.csv", anchor_fields, anchor_rows)

    tracer = PathTracer(scene)
    view_data: list[dict[str, Any]] = []
    untrustworthy_rows: list[dict[str, Any]] = []
    strategy_weighted = np.zeros(3, dtype=float)
    recorded_radiance_sum = 0.0
    selected_counts = np.zeros(3, dtype=int)
    unit_decomposition_error = 0.0

    weight_handle = (record_dir / "mis_weight_records.csv").open("w", encoding="utf-8", newline="")
    weight_writer = csv.DictWriter(weight_handle, fieldnames=WEIGHT_FIELDS, extrasaction="ignore")
    weight_writer.writeheader()

    try:
        for view_index, camera in enumerate(scene.cameras):
            camera_id = str(camera.get("id", f"cam_{view_index:02d}"))
            width = int(camera.get("width", cfg["width"]))
            height = int(camera.get("height", cfg["height"]))
            cam_origins, cam_directions, _ = camera_rays(camera, width, height)
            primary = intersect_scene(scene, cam_origins, cam_directions)
            surface_ids = np.array(
                [scene.surface_registry[index]["id"] if index >= 0 else "" for index in primary["surface"]],
                dtype=str,
            )

            analytic_result = analytic_view_map(scene, camera, cfg)
            analytic_rgb = analytic_result["rgb"]
            np.save(record_dir / f"analytic_irradiance_view_{view_index}.npy", analytic_rgb, allow_pickle=False)
            write_rgb_png(record_dir / f"analytic_irradiance_view_{view_index}.png", analytic_rgb)

            round_samples: list[np.ndarray] = []
            round_mean_lum: list[np.ndarray] = []
            for round_index in range(int(cfg["rounds"])):
                seed = int(cfg["seed"]) + view_index * 100003 + round_index * 977
                result = tracer.trace_view(
                    camera, cfg, seed,
                    samples=int(cfg["samples_per_round"]),
                    mode="mixed",
                )
                round_samples.append(result["samples_rgb"])
                round_mean_lum.append(luminance(result["mean_rgb"]))

                weights = result["first_weights"]
                selected = result["first_selected"]
                path_lum = result["path_luminance"]
                finite_weights = np.isfinite(weights[..., 0])
                strategy_weighted += np.sum(
                    path_lum[..., None] * np.nan_to_num(weights, nan=0.0), axis=(0, 1, 2)
                )
                recorded_radiance_sum += float(np.sum(path_lum[finite_weights]))
                selected_valid = selected[finite_weights]
                if len(selected_valid):
                    selected_counts += np.bincount(selected_valid, minlength=3)
                if np.any(finite_weights):
                    row_sums = np.sum(weights[finite_weights], axis=1)
                    unit_decomposition_error = max(
                        unit_decomposition_error, float(np.max(np.abs(row_sums - 1.0)))
                    )

                for pixel_y in range(height):
                    for pixel_x in range(width):
                        flat = pixel_y * width + pixel_x
                        sid = str(surface_ids[flat])
                        px = primary["point"][flat]
                        for sample_index in range(result["sample_count"]):
                            ww = weights[pixel_y, pixel_x, sample_index]
                            ss = int(selected[pixel_y, pixel_x, sample_index])
                            has_weights = bool(np.isfinite(ww[0]))
                            row = {
                                "view_index": view_index,
                                "camera_id": camera_id,
                                "round_index": round_index,
                                "sample_index": sample_index,
                                "pixel_row": pixel_y,
                                "pixel_col": pixel_x,
                                "path_id": f"v{view_index}_r{round_index}_y{pixel_y}_x{pixel_x}_s{sample_index}",
                                "selected_strategy": STRATEGY_ORDER[ss] if 0 <= ss < 3 else "terminal",
                                "has_mis_weights": has_weights,
                                "w_bsdf": float(ww[0]) if has_weights else None,
                                "w_light": float(ww[1]) if has_weights else None,
                                "w_cosine": float(ww[2]) if has_weights else None,
                                "pdf_bsdf": float(result["first_pdfs"][pixel_y, pixel_x, sample_index, 0]) if has_weights else None,
                                "pdf_light": float(result["first_pdfs"][pixel_y, pixel_x, sample_index, 1]) if has_weights else None,
                                "pdf_cosine": float(result["first_pdfs"][pixel_y, pixel_x, sample_index, 2]) if has_weights else None,
                                "fused_pdf": float(result["first_fused_pdf"][pixel_y, pixel_x, sample_index]) if has_weights else None,
                                "primary_surface_id": sid,
                                "primary_x": float(px[0]),
                                "primary_y": float(px[1]),
                                "primary_z": float(px[2]),
                            }
                            weight_writer.writerow(row)

                logger(f"  view {view_index + 1}/{len(scene.cameras)} round {round_index + 1}/{cfg['rounds']} done")

            all_samples_rgb = np.concatenate(round_samples, axis=2)
            mean_rgb = all_samples_rgb.mean(axis=2)
            sample_lum = luminance(all_samples_rgb)
            variance_map = np.var(sample_lum, axis=2, ddof=1)
            variance_rgb = np.var(all_samples_rgb, axis=2, ddof=1)
            round_mean_variance = np.var(np.stack(round_mean_lum, axis=0), axis=0, ddof=1)

            np.save(record_dir / f"irradiance_view_{view_index}.npy", mean_rgb, allow_pickle=False)
            np.save(record_dir / f"irradiance_luminance_view_{view_index}.npy", luminance(mean_rgb), allow_pickle=False)
            np.save(record_dir / f"variance_view_{view_index}.npy", variance_map, allow_pickle=False)
            np.save(record_dir / f"variance_rgb_view_{view_index}.npy", variance_rgb, allow_pickle=False)
            np.save(record_dir / f"round_mean_variance_view_{view_index}.npy", round_mean_variance, allow_pickle=False)
            write_rgb_png(record_dir / f"irradiance_view_{view_index}.png", mean_rgb)
            write_scalar_png(record_dir / f"variance_view_{view_index}.png", variance_map, log_scale=True, cmap="inferno")

            order = np.argsort(variance_map.ravel())[::-1]
            for rank, flat in enumerate(order):
                pixel_y, pixel_x = divmod(int(flat), width)
                point = primary["point"][int(flat)]
                untrustworthy_rows.append({
                    "rank": rank + 1,
                    "view_index": view_index,
                    "camera_id": camera_id,
                    "pixel_row": pixel_y,
                    "pixel_col": pixel_x,
                    "world_x": float(point[0]),
                    "world_y": float(point[1]),
                    "world_z": float(point[2]),
                    "primary_surface_id": str(surface_ids[int(flat)]),
                    "mean_luminance": float(luminance(mean_rgb)[pixel_y, pixel_x]),
                    "variance": float(variance_map[pixel_y, pixel_x]),
                    "std": float(np.sqrt(max(variance_map[pixel_y, pixel_x], 0.0))),
                    "round_mean_variance": float(round_mean_variance[pixel_y, pixel_x]),
                })

            masks_flat = region_masks_from_surface_ids(surface_ids)
            masks_2d = {key: value.reshape(height, width) for key, value in masks_flat.items()}
            view_data.append({
                "view_index": view_index,
                "camera_id": camera_id,
                "width": width,
                "height": height,
                "mean_rgb": mean_rgb,
                "variance": variance_map,
                "analytic_rgb": analytic_rgb,
                "masks": masks_2d,
            })
            logger(f"  view {camera_id}: mean luminance {float(luminance(mean_rgb).mean()):.6f}, mean variance {float(variance_map.mean()):.6g}")
    finally:
        weight_handle.close()

    untrustworthy_fields = [
        "rank", "view_index", "camera_id", "pixel_row", "pixel_col", "world_x", "world_y", "world_z",
        "primary_surface_id", "mean_luminance", "variance", "std", "round_mean_variance",
    ]
    write_csv_rows(record_dir / "untrustworthy_pixels.csv", untrustworthy_fields, untrustworthy_rows)
    dump_json(record_dir / "untrustworthy_pixels_top200.json", untrustworthy_rows[:200])

    contribution_share = strategy_weighted / max(recorded_radiance_sum, 1e-12)
    strategy_contributions = {
        "strategy_order": list(STRATEGY_ORDER),
        "sampling_ratios": {key: float(cfg["strategy_ratios"][key]) for key in STRATEGY_ORDER},
        "weighted_radiance_sum": [float(v) for v in strategy_weighted],
        "recorded_path_radiance_sum": float(recorded_radiance_sum),
        "contribution_share": [float(v) for v in contribution_share],
        "selected_first_bounce_counts": {key: int(selected_counts[i]) for i, key in enumerate(STRATEGY_ORDER)},
        "mis_weight_unit_decomposition_max_error": float(unit_decomposition_error),
    }
    dump_json(record_dir / "strategy_contributions.json", strategy_contributions)
    write_csv_rows(
        record_dir / "strategy_contributions.csv",
        ["strategy", "sampling_ratio", "weighted_radiance_sum", "contribution_share", "selected_first_bounce_count"],
        [
            {
                "strategy": key,
                "sampling_ratio": float(cfg["strategy_ratios"][key]),
                "weighted_radiance_sum": float(strategy_weighted[i]),
                "contribution_share": float(contribution_share[i]),
                "selected_first_bounce_count": int(selected_counts[i]),
            }
            for i, key in enumerate(STRATEGY_ORDER)
        ],
    )

    logger("运行焦散分层积分与亮斑识别...")
    caustic_report = run_caustic_verification(scene, cfg, int(cfg["seed"]))
    dump_json(record_dir / "caustic_regions.json", caustic_report["regions"])
    caustic_fields = sorted({key for region in caustic_report["regions"] for key in region})
    write_csv_rows(record_dir / "caustic_regions.csv", caustic_fields, caustic_report["regions"])
    caustic_npz: dict[str, np.ndarray] = {}
    for family_id, maps in caustic_report["maps"].items():
        for map_name, array in maps.items():
            caustic_npz[f"{family_id}_{map_name}"] = np.asarray(array)
    np.savez_compressed(record_dir / "caustic_maps.npz", **caustic_npz)
    for family in caustic_report["families"]:
        family_id = family["family_id"]
        write_scalar_png(
            record_dir / f"caustic_{family_id}_irradiance.png",
            caustic_report["maps"][family_id]["irradiance"],
            percentile=99.5,
        )

    reference_metrics: dict[str, Any] | None = None
    if run_reference:
        logger("调用同目录独立参考路径追踪器...")
        reference_output = record_dir / "reference_maps.npz"
        command = [
            sys.executable, str(ROOT / "reference_tracer.py"),
            "--scene", str(record_dir / "scene_input.json"),
            "--config", str(record_dir / "sampling_config.json"),
            "--output", str(reference_output),
            "--seed", str(int(cfg["seed"]) + 4242),
        ]
        process = subprocess.run(command, capture_output=True, text=True, timeout=1200)
        (record_dir / "reference_tracer.stdout.log").write_text(process.stdout, encoding="utf-8")
        (record_dir / "reference_tracer.stderr.log").write_text(process.stderr, encoding="utf-8")
        if process.returncode != 0:
            raise VerificationError(
                "REFERENCE_TRACER_FAILED",
                "独立参考路径追踪器失败: " + process.stderr[-1200:],
                field="reference_tracer",
                location="reference_tracer.py",
                exit_code=9,
            )
        reference_archive = np.load(reference_output, allow_pickle=False)
        reference_rgb_stack = reference_archive["rgb"]
        reference_variance_stack = reference_archive["variance"]
        view_metrics: list[dict[str, Any]] = []
        region_rows: list[dict[str, Any]] = []
        for view_record in view_data:
            vi = view_record["view_index"]
            comparison = map_comparison(
                view_record["mean_rgb"],
                reference_rgb_stack[vi],
                view_record["analytic_rgb"],
            )
            variance_stats = variance_comparison(view_record["variance"], reference_variance_stack[vi])
            regions = region_statistics(
                view_record["mean_rgb"],
                reference_rgb_stack[vi],
                view_record["analytic_rgb"],
                view_record["variance"],
                view_record["masks"],
            )
            for row in regions:
                row["view_index"] = vi
                row["camera_id"] = view_record["camera_id"]
                region_rows.append(row)
            view_metrics.append({
                "view_index": vi,
                "camera_id": view_record["camera_id"],
                "comparison": comparison,
                "variance": variance_stats,
            })
        aggregate = {
            "main_vs_analytic_mae_lum": _mean([v["comparison"]["main_vs_analytic"]["mae_luminance"] for v in view_metrics]),
            "main_vs_analytic_nmae_lum": _mean([v["comparison"]["main_vs_analytic"]["normalized_mae_luminance"] for v in view_metrics]),
            "main_vs_reference_mae_lum": _mean([v["comparison"]["main_vs_reference"]["mae_luminance"] for v in view_metrics]),
            "main_vs_reference_nmae_lum": _mean([v["comparison"]["main_vs_reference"]["normalized_mae_luminance"] for v in view_metrics]),
            "reference_vs_analytic_mae_lum": _mean([v["comparison"]["reference_vs_analytic"]["mae_luminance"] for v in view_metrics]),
            "reference_vs_analytic_nmae_lum": _mean([v["comparison"]["reference_vs_analytic"]["normalized_mae_luminance"] for v in view_metrics]),
            "variance_absolute_bias_mean": _mean([v["variance"]["variance_absolute_bias"] for v in view_metrics]),
            "variance_relative_bias_mean": _mean([v["variance"]["variance_relative_bias"] for v in view_metrics]),
            "variance_correlation_mean": _mean([v["variance"]["variance_correlation"] for v in view_metrics]),
        }
        reference_metrics = {"views": view_metrics, "aggregate": aggregate}
        dump_json(record_dir / "comparison_metrics.json", reference_metrics)
        region_fields = [
            "view_index", "camera_id", "region", "pixel_count",
            "main_mae_analytic_lum", "main_nmae_analytic_lum",
            "main_mae_reference_lum", "main_nmae_reference_lum",
            "mean_main_luminance", "mean_analytic_luminance", "mean_variance", "max_variance",
        ]
        write_csv_rows(record_dir / "region_metrics.csv", region_fields, region_rows)
    else:
        aggregate = {
            "main_vs_analytic_mae_lum": _mean([]),
            "main_vs_analytic_nmae_lum": float(np.mean([
                mean_absolute_error(luminance(v["mean_rgb"]), luminance(v["analytic_rgb"])) for v in view_data
            ])),
            "main_vs_reference_nmae_lum": float("nan"),
            "reference_vs_analytic_nmae_lum": float("nan"),
            "variance_absolute_bias_mean": float("nan"),
            "variance_relative_bias_mean": float("nan"),
            "variance_correlation_mean": float("nan"),
        }
        dump_json(record_dir / "comparison_metrics.json", {"views": [], "aggregate": aggregate, "skipped_reference": True})

    logger("运行采样数收敛扫描...")
    convergence_detail: list[dict[str, Any]] = []
    budget_aggregate: list[dict[str, Any]] = []
    convergence_maps: list[np.ndarray] = []
    for budget in [int(value) for value in cfg["convergence_budgets"]]:
        budget_view_maps: list[np.ndarray] = []
        budget_mae: list[float] = []
        budget_nmae: list[float] = []
        for view_record in view_data:
            vi = view_record["view_index"]
            camera = scene.cameras[vi]
            seed = int(cfg["seed"]) + 31337 + budget * 101 + vi * 97
            result = tracer.trace_view(camera, cfg, seed, samples=budget, mode="mixed")
            main_lum = luminance(result["mean_rgb"])
            analytic_lum = luminance(view_record["analytic_rgb"])
            mae = mean_absolute_error(main_lum, analytic_lum)
            nmae = normalized_mae(main_lum, analytic_lum)
            row = {
                "samples": budget,
                "view_index": vi,
                "camera_id": view_record["camera_id"],
                "mae_luminance": float(mae),
                "nmae_luminance": float(nmae),
                "rmse_luminance": float(np.sqrt(np.mean((main_lum - analytic_lum) ** 2))),
            }
            convergence_detail.append(row)
            budget_mae.append(mae)
            budget_nmae.append(nmae)
            budget_view_maps.append(result["mean_rgb"])
        budget_aggregate.append({
            "samples": budget,
            "mean_mae_analytic_lum": _mean(budget_mae),
            "mean_nmae_analytic_lum": _mean(budget_nmae),
        })
        convergence_maps.append(np.stack(budget_view_maps, axis=0))
    write_csv_rows(record_dir / "convergence.csv", ["samples", "view_index", "camera_id", "mae_luminance", "nmae_luminance", "rmse_luminance"], convergence_detail)
    conv_summary = convergence_summary(budget_aggregate)
    dump_json(record_dir / "convergence_summary.json", conv_summary)
    np.savez_compressed(
        record_dir / "convergence_maps.npz",
        budgets=np.asarray(cfg["convergence_budgets"], dtype=int),
        maps=np.stack(convergence_maps, axis=0),
    )

    controlled_summary: dict[str, Any] | None = None
    if run_controlled:
        logger("运行三类对照场景与方差对照...")
        controlled_report = run_all_controlled(cfg, samples=int(controlled_samples))
        write_csv_rows(record_dir / "controlled_variance.csv", list(controlled_report["rows"][0].keys()), controlled_report["rows"])
        controlled_summary = {
            "summaries": controlled_report["summaries"],
            "caustic_regions": controlled_report["caustic_regions"],
        }
        dump_json(record_dir / "controlled_summary.json", controlled_summary)
        dump_json(record_dir / "controlled_caustic_regions.json", controlled_report["caustic_regions"])

    thresholds = cfg.get("conclusion_thresholds", {})
    caustic_regions = caustic_report["regions"]
    matched_caustic_errors = [
        float(region["peak_relative_error"]) for region in caustic_regions
        if region.get("peak_relative_error") is not None
    ]
    caustic_ok = (
        len(caustic_regions) >= int(thresholds.get("min_caustic_regions", 2))
        and (not matched_caustic_errors or max(matched_caustic_errors) <= float(thresholds.get("max_caustic_peak_relative_error", 0.12)))
    )
    convergence_ok = bool(
        conv_summary["converges"]
        and conv_summary["error_ratio_last_over_first"] <= float(thresholds.get("convergence_error_ratio_max", 0.75))
    )
    analytic_error = float(aggregate.get("main_vs_analytic_nmae_lum", float("nan")))
    reference_error = float(aggregate.get("main_vs_reference_nmae_lum", float("nan")))
    analytic_ok = bool(np.isfinite(analytic_error) and analytic_error <= float(thresholds.get("max_analytic_reference_nmae", 0.30)))
    reference_ok = bool((not run_reference) or (np.isfinite(reference_error) and reference_error <= float(thresholds.get("max_reference_tracer_normalized_mae", 0.20))))
    controlled_reduction_ok = False
    controlled_caustic_ok = False
    if controlled_summary is not None:
        reductions = [float(item["reduction_vs_worst_single"]) for item in controlled_summary["summaries"]]
        controlled_reduction_ok = sum(value >= float(thresholds.get("controlled_mis_variance_reduction_min", 0.20)) for value in reductions) >= 2
        controlled_caustic_ok = len(controlled_summary["caustic_regions"]) >= 1
    usable = bool(caustic_ok and convergence_ok and analytic_ok and reference_ok and controlled_reduction_ok and controlled_caustic_ok)
    checks = {
        "caustic_recall_and_peak_error": caustic_ok,
        "convergence_with_samples": convergence_ok,
        "analytic_map_agreement": analytic_ok,
        "independent_reference_agreement": reference_ok,
        "controlled_mis_variance_reduction": controlled_reduction_ok,
        "controlled_caustic_recall": controlled_caustic_ok,
    }
    conclusion = {
        "ok": True,
        "decision": "ACCEPT_FOR_EXHIBITION" if usable else "REVIEW_BEFORE_EXHIBITION",
        "usable_for_exhibition": usable,
        "recommended_version": cfg["record_version"] if usable else "需要调整采样占比/深度后重渲",
        "checks": checks,
        "thresholds": thresholds,
        "metrics": {
            "aggregate": aggregate,
            "convergence": conv_summary,
            "caustic_region_count": len(caustic_regions),
            "caustic_max_matched_peak_error": max(matched_caustic_errors) if matched_caustic_errors else None,
            "strategy_contribution_share": strategy_contributions["contribution_share"],
            "mis_unit_decomposition_max_error": strategy_contributions["mis_weight_unit_decomposition_max_error"],
        },
        "diagnosis": (
            "平衡 MIS 融合、深度路径追踪与分层焦散积分在收敛误差、独立参考一致性和焦散召回上均满足展陈核验阈值。"
            if usable else
            "部分核验项未通过：应优先检查采样占比、追踪深度和焦散分层数，并使用版本比较定位噪声/能量截断区域。"
        ),
    }
    dump_json(record_dir / "conclusion.json", conclusion)

    manifest: dict[str, Any] = {
        "record_version": cfg["record_version"],
        "schema_version": "gsb-render-record/1.0",
        "deterministic_replay": True,
        "seed": int(cfg["seed"]),
        "config": cfg,
        "scene_sha256": sha256_file(scene_path),
        "config_sha256": sha256_file(config_path),
        "view_count": len(scene.cameras),
        "primitive_count": len(manifest_rows),
        "key_array_hashes": {
            f"irradiance_view_{i}.npy": array_sha256(np.load(record_dir / f"irradiance_view_{i}.npy"))
            for i in range(len(scene.cameras))
        },
        "metrics_summary": {
            "aggregate": aggregate,
            "convergence": conv_summary,
            "caustic_families": caustic_report["families"],
            "controlled_summaries": controlled_summary["summaries"] if controlled_summary else [],
        },
        "conclusion": conclusion,
        "files": _hash_record_files(record_dir),
    }
    dump_json(record_dir / "render_record.json", manifest)
    _write_report(record_dir / "render_report.md", manifest)
    logger(f"记录已写入: {record_dir}")
    logger(f"结论: {conclusion['decision']} usable={usable}")
    return manifest
