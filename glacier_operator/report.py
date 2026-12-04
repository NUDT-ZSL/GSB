"""结果落盘：JSON/CSV 主产物与可按候选标识回看的本地轨迹。"""
from __future__ import annotations

import csv
import json
import os
import re
from typing import Any

from .codes import CaseValidationError
from .engine import FUSION_CONVENTION


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def write_json(path: str, payload: Any) -> str:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    return path


def write_csv(path: str, rows: list[dict[str, Any]], fieldnames: list[str]) -> str:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_error_report(out_root: str, error: CaseValidationError) -> str:
    path = os.path.join(out_root, "error_report.json")
    try:
        write_json(path, error.to_dict())
    except OSError:
        pass
    return path


def _safe_filename(candidate_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", candidate_id).strip("_") or "candidate"


def _trajectory_csv_rows(run: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    case = run["case"]
    metrics = case["metrics"]
    records = run["full"]["records"]
    fieldnames = [
        "rank",
        "candidate_id",
        "case_id",
        "region",
        "time_pair",
        "boundary_feature",
        "fused_score",
        "delta_from_previous",
        "is_selected",
        "in_tie_zone",
        "tie_role",
        "is_boundary",
        "chunk_index_full_path",
    ]
    fieldnames += [f"raw_{metric}" for metric in metrics]
    fieldnames += [f"norm_{metric}" for metric in metrics]
    fieldnames += [f"contrib_{metric}" for metric in metrics]
    fieldnames += [f"weight_{metric}" for metric in metrics]

    chunk_by_id = {record["candidate_id"]: record for record in run["chunked"]["records"]}
    rows: list[dict[str, Any]] = []
    for record in records:
        row: dict[str, Any] = {
            "rank": record["rank"],
            "candidate_id": record["candidate_id"],
            "case_id": record["case_id"],
            "region": record["region"],
            "time_pair": record["time_pair"],
            "boundary_feature": record["boundary_feature"],
            "fused_score": record["fused_score"],
            "delta_from_previous": record["delta_from_previous"],
            "is_selected": record["is_selected"],
            "in_tie_zone": record["in_tie_zone"],
            "tie_role": record["tie_role"],
            "is_boundary": record["is_boundary"],
            "chunk_index_full_path": chunk_by_id[record["candidate_id"]]["chunk_index"],
        }
        for metric in metrics:
            row[f"raw_{metric}"] = record["raw_scores"][metric]
            row[f"norm_{metric}"] = record["normalized"][metric]
            row[f"contrib_{metric}"] = record["contributions"][metric]
            row[f"weight_{metric}"] = record["weights"][metric]
        rows.append(row)
    return rows, fieldnames


def write_case_artifacts(run: dict[str, Any], out_dir: str, traj_dir: str) -> dict[str, str]:
    """写出单个用例的全部产物，返回产物路径字典。"""
    ensure_dir(out_dir)
    ensure_dir(traj_dir)
    case = run["case"]
    full = run["full"]
    chunked = run["chunked"]
    decision = full["decision"]
    metrics = case["metrics"]
    paths: dict[str, str] = {}

    ranking_rows = [
        {
            "rank": record["rank"],
            "candidate_id": record["candidate_id"],
            "fused_score": record["fused_score"],
            "delta_from_previous": record["delta_from_previous"],
            "is_selected": record["is_selected"],
            "in_tie_zone": record["in_tie_zone"],
            "tie_role": record["tie_role"],
            "is_boundary": record["is_boundary"],
            "chunk_index": record["chunk_index"],
        }
        for record in full["records"]
    ]
    paths["ranking_csv"] = write_csv(
        os.path.join(out_dir, "ranking.csv"),
        ranking_rows,
        [
            "rank",
            "candidate_id",
            "fused_score",
            "delta_from_previous",
            "is_selected",
            "in_tie_zone",
            "tie_role",
            "is_boundary",
            "chunk_index",
        ],
    )

    traj_rows, traj_fields = _trajectory_csv_rows(run)
    paths["trajectory_csv"] = write_csv(
        os.path.join(out_dir, "fusion_trajectory.csv"), traj_rows, traj_fields
    )

    normalization_payload = {
        "case_id": case["case_id"],
        "metric_labels": case["metric_labels"],
        "mapping_formula": "norm_m_i = (score_m_i - min_m) / (max_m - min_m); "
        "当 max_m == min_m（极差为零）时 norm_m_i = 0.5 并标记 degenerate=true",
        "fusion_convention": FUSION_CONVENTION,
        "weight_sum": case["weight_sum"],
        "degenerate_metrics": [m for m in metrics if full["stats"][m]["degenerate"]],
        "channel_stats": full["stats"],
    }
    paths["normalization_json"] = write_json(
        os.path.join(out_dir, "normalization.json"), normalization_payload
    )

    paths["selection_json"] = write_json(
        os.path.join(out_dir, "selection.json"),
        {
            "case_id": case["case_id"],
            "input_source": case.get("source"),
            "metric_combo": metrics,
            "weights": case["weights"],
            "weight_sum": case["weight_sum"],
            "fusion_convention": FUSION_CONVENTION,
            "decision": decision,
        },
    )

    paths["chunk_trace_json"] = write_json(
        os.path.join(out_dir, "chunk_trace.json"),
        {"case_id": case["case_id"], **chunked["chunk_trace"]},
    )

    paths["parity_json"] = write_json(
        os.path.join(out_dir, "parity.json"),
        {"case_id": case["case_id"], "full_vs_chunked": run["parity"]},
    )

    paths["case_result_json"] = write_json(
        os.path.join(out_dir, "case_result.json"),
        {
            "case_id": case["case_id"],
            "config": {
                "metrics": metrics,
                "metric_labels": case["metric_labels"],
                "weights": case["weights"],
                "weight_sum": case["weight_sum"],
                "k": case["k"],
                "chunk_size": case["chunk_size"],
                "seed": case.get("seed"),
            },
            "fusion_convention": FUSION_CONVENTION,
            "normalization_stats": full["stats"],
            "decision": decision,
            "trajectory": full["records"],
            "chunk_trace": chunked["chunk_trace"],
            "parity": run["parity"],
        },
    )

    by_id: dict[str, Any] = {}
    index_files: dict[str, str] = {}
    for record in full["records"]:
        cid = record["candidate_id"]
        trace_payload = {
            "case_id": case["case_id"],
            "candidate_id": cid,
            "lookup": "本文件可按 candidate_id 单独回看；汇总见 index.json 与 trajectory_by_id.json",
            "config": {
                "metrics": metrics,
                "weights": case["weights"],
                "weight_sum": case["weight_sum"],
                "k": case["k"],
                "fusion_convention": FUSION_CONVENTION,
            },
            "trace": record,
            "selection_view": {
                "rank": record["rank"],
                "is_selected": record["is_selected"],
                "in_tie_zone": record["in_tie_zone"],
                "tie_role": record["tie_role"],
                "is_boundary": record["is_boundary"],
                "cutoff_rank": decision["cutoff_rank"],
                "cutoff_candidate_id": decision["cutoff_candidate_id"],
                "tie_group_size": decision["tie_group_size"],
            },
        }
        by_id[cid] = trace_payload
        filename = f"{_safe_filename(cid)}.json"
        write_json(os.path.join(traj_dir, filename), trace_payload)
        index_files[cid] = filename

    paths["trajectory_by_id_json"] = write_json(
        os.path.join(traj_dir, "trajectory_by_id.json"),
        {"case_id": case["case_id"], "count": len(by_id), "records_by_id": by_id},
    )
    paths["trajectory_index_json"] = write_json(
        os.path.join(traj_dir, "index.json"),
        {
            "case_id": case["case_id"],
            "candidate_count": len(index_files),
            "lookup_rule": "读取本目录下 <candidate_id 安全文件名>.json，或直接读取 trajectory_by_id.json",
            "candidate_ids": list(index_files.keys()),
            "files": index_files,
        },
    )
    return paths
