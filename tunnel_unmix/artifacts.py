"""把校正图像、掩码与统计表格写入输出目录。"""

from __future__ import annotations

import csv
import json
import os

import numpy as np

from .imaging import write_pgm16, write_pgm8


def _ensure_dirs(out_dir: str) -> dict[str, str]:
    dirs = {
        "images": os.path.join(out_dir, "images"),
        "tables": os.path.join(out_dir, "tables"),
    }
    for path in dirs.values():
        os.makedirs(path, exist_ok=True)
    return dirs


def _write_csv(path: str, rows: list[dict], fieldnames: list[str]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames,
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def materialize_artifacts(result, out_dir: str) -> dict[str, str]:
    """写入全部图像/表格/有效配置，返回相对 out_dir 的产物路径映射。"""
    dirs = _ensure_dirs(out_dir)
    images_dir = dirs["images"]
    tables_dir = dirs["tables"]
    manifest = result.manifest
    ids = manifest["channel_ids"]
    max_value = int(manifest["bit_depth_max"])
    artifact_files: dict[str, str] = {}

    # 有效配置快照（可追溯）
    config_path = os.path.join(out_dir, "effective_config.json")
    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(result.cfg, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    artifact_files["effective_config"] = "effective_config.json"

    # 各通道：原始扫描 / 校正图像 / 干净真值（PGM + NPY）
    for c, cid in enumerate(ids):
        tag = f"ch{c}_{cid}"
        obs_pgm = os.path.join(images_dir, f"observed_{tag}.pgm")
        cor_pgm = os.path.join(images_dir, f"corrected_{tag}.pgm")
        clean_pgm = os.path.join(images_dir, f"clean_truth_{tag}.pgm")
        write_pgm16(obs_pgm, result.sample.scan[c], max_value=max_value)
        write_pgm16(cor_pgm, result.unmix.corrected_u16[c], max_value=max_value)
        write_pgm16(clean_pgm, result.sample.truth["clean"][c], max_value=max_value)
        np.save(os.path.join(images_dir, f"corrected_{tag}.npy"),
                result.unmix.corrected_u16[c])
        artifact_files[f"corrected_image_{cid}"] = f"images/corrected_{tag}.pgm"

    # 掩码可视化
    for key, filename in (("crack_mask", "mask_crack.pgm"),
                          ("edge_band_mask", "mask_edge_band.pgm"),
                          ("water_mask", "mask_water.pgm"),
                          ("flat_mask", "mask_flat.pgm")):
        path = os.path.join(images_dir, filename)
        write_pgm8(path, result.sample.truth[key])
        artifact_files[f"image_{filename[:-4]}"] = f"images/{filename}"

    # 矩阵 CSV
    _write_matrix_csv(os.path.join(tables_dir, "matrix_true.csv"),
                      manifest["matrix_true"], ids, "true")
    _write_matrix_csv(os.path.join(tables_dir, "matrix_estimated.csv"),
                      result.est.matrix.tolist(), ids, "estimated")
    _write_csv(
        os.path.join(tables_dir, "gains.csv"),
        [{"channel": cid, "index": c,
          "gain_true": manifest["gains_true"][c],
          "gain_estimated": float(result.est.gains[c])}
         for c, cid in enumerate(ids)],
        ["channel", "index", "gain_true", "gain_estimated"])
    _write_csv(
        os.path.join(tables_dir, "matrix_element_errors.csv"),
        result.element_rows,
        ["row_channel", "col_source", "row_index", "col_index", "true",
         "estimated", "abs_error", "rel_error", "is_diagonal"])

    # 相关性长表（区域 × 通道对）
    corr_rows = []
    for rid, stat in result.region_stats["regions"].items():
        for pair in stat["correlation_pairs"]:
            row = {"region_id": rid, "region_kind": stat["kind"],
                   "bbox": json.dumps(stat["bbox"])}
            row.update(pair)
            corr_rows.append(row)
    _write_csv(
        os.path.join(tables_dir, "correlation_pairs.csv"), corr_rows,
        ["region_id", "region_kind", "bbox", "pair", "channel_i", "channel_j",
         "index_i", "index_j", "r_before", "r_after", "r_clean",
         "r_change_after_before", "abs_r_before", "abs_r_after",
         "abs_reduction", "distance_to_clean"])

    # 噪声统计表
    noise_rows = []
    for rid, stat in result.region_stats["regions"].items():
        for nrow in stat["noise"]:
            row = {"region_id": rid, "region_kind": stat["kind"],
                   "bbox": json.dumps(stat["bbox"])}
            row.update(nrow)
            noise_rows.append(row)
    _write_csv(
        os.path.join(tables_dir, "noise_stats.csv"), noise_rows,
        ["region_id", "region_kind", "bbox", "channel_index", "std_before",
         "std_after", "noise_amplification", "std_clean", "amp_vs_clean"])

    # 边缘片段表
    _write_csv(
        os.path.join(tables_dir, "edge_segments.csv"), result.edge["segments"],
        ["segment_id", "segment_index", "bbox", "channel", "channel_index",
         "gradient_before", "gradient_after", "gradient_rel_change",
         "contrast_before", "contrast_after", "contrast_drop_ratio"])

    # 分级清单
    _write_csv(
        os.path.join(tables_dir, "grading_list.csv"),
        [{k: (json.dumps(v, ensure_ascii=False) if k == "triggers" else v)
          for k, v in entry.items()} for entry in result.grading["entries"]],
        ["grade", "grade_level", "channel", "channel_index", "region_id",
         "region_kind", "bbox", "residual_leak", "noise_amplification",
         "edge_contrast_drop", "reasons", "triggers"])
    artifact_files["grading_list_csv"] = "tables/grading_list.csv"
    artifact_files["correlation_csv"] = "tables/correlation_pairs.csv"
    artifact_files["noise_csv"] = "tables/noise_stats.csv"
    artifact_files["edge_csv"] = "tables/edge_segments.csv"
    artifact_files["matrix_errors_csv"] = "tables/matrix_element_errors.csv"
    artifact_files["matrix_estimated_csv"] = "tables/matrix_estimated.csv"
    artifact_files["matrix_true_csv"] = "tables/matrix_true.csv"
    artifact_files["tradeoff_csv"] = "tables/regularization_tradeoff.csv"

    _write_csv(
        os.path.join(tables_dir, "regularization_tradeoff.csv"),
        result.unmix.tradeoff,
        ["strength", "lambda", "removal_rate", "noise_gain_rms",
         "residual_leak_mass", "solve_ok"])

    # 样本包清单副本指针（样本包本身在 sample/ 子目录）
    artifact_files["sample_manifest"] = os.path.join("sample", "manifest.json")
    artifact_files["sample_npz"] = os.path.join("sample", "sample.npz")
    return artifact_files


def _write_matrix_csv(path: str, matrix: list | np.ndarray, ids: list[str],
                      kind: str) -> None:
    matrix = np.asarray(matrix, dtype=float)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([f"matrix_{kind}_row_channel\\col_source"] + ids)
        for c, cid in enumerate(ids):
            writer.writerow([cid] + [f"{v:.10f}" for v in matrix[c]])
