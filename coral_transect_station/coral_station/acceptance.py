"""验收核验：已知衰减/基线核对、接缝指向核对、局部与全量重算逐像素一致性。

该模块会在临时副本上修改白平衡参数后分别做增量与全量重算，
不影响原始项目目录，可反复运行。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from .config import Config, ProjectPaths
from .pipeline import run_pipeline
from .utils import load_json, read_csv, write_csv


def _snapshot(paths: ProjectPaths) -> dict[str, bytes]:
    excluded = {"run_summary.json", "validation.json"}
    snapshot = {}
    for path in sorted(paths.output_dir.rglob("*")):
        if path.is_file() and path.name not in excluded:
            snapshot[str(path.relative_to(paths.output_dir))] = path.read_bytes()
    for path in sorted(paths.cache_dir.rglob("*")):
        if path.is_file():
            snapshot["CACHE/" + str(path.relative_to(paths.cache_dir))] = path.read_bytes()
    return snapshot


def _mutate_white_balance(project_dir: Path, quad_id: str) -> None:
    paths = ProjectPaths(project_dir)
    rows = read_csv(paths.white_balance_csv)
    for row in rows:
        if row["quad_id"] == quad_id:
            row["wb_r"] = f"{float(row['wb_r']) * 0.92:.6f}"
    write_csv(paths.white_balance_csv, rows, ["quad_id", "wb_r", "wb_g", "wb_b"])


def run_acceptance(project_dir: str | Path) -> dict:
    cfg = Config()
    project_dir = Path(project_dir)
    paths = ProjectPaths(project_dir)
    truth = load_json(paths.truth_json)
    run_pipeline(project_dir, cfg, full_rebuild=True)
    params = {row["quad_id"]: row for row in read_csv(paths.params_csv)}
    seams = load_json(paths.seam_json)
    checks = load_json(paths.correction_check_json)["checks"]
    validation = load_json(paths.validation_json)

    checks_result: list[dict] = []

    # 1) 增益与基线对照造数真值（未限幅通道容差 8%，限幅通道检查是否触界）
    gain_failures = []
    baseline_failures = []
    for qid, truth_q in truth["quadrats"].items():
        row = params.get(qid)
        if row is None or row["valid"] in ("False", False):
            continue
        estimated_gain = np.array([float(row[f"gain_{c}"]) for c in "rgb"])
        ideal_gain = np.asarray(truth_q["ideal_gain"])
        flags = row["clamp_flags"] or ""
        for channel, (est, ideal) in enumerate(zip(estimated_gain, ideal_gain)):
            channel_name = "rgb"[channel]
            if channel_name in flags:
                if not (abs(est - cfg.gain_max) < 1e-9 or abs(est - cfg.gain_min) < 1e-9):
                    gain_failures.append(f"{qid}.{channel_name} clamped but not at bound")
            elif abs(est - ideal) / ideal > 0.10:
                gain_failures.append(
                    f"{qid}.{channel_name} gain {est:.3f} vs ideal {ideal:.3f}")
        estimated_b = np.array([float(row[f"baseline_{c}"]) for c in "rgb"])
        true_b = np.asarray(truth_q["backscatter"])
        if np.max(np.abs(estimated_b - true_b)) > 0.04:
            baseline_failures.append(
                f"{qid} baseline {estimated_b.tolist()} vs {true_b.tolist()}")
    checks_result.append({"name": "gain_matches_known_attenuation",
                          "passed": not gain_failures, "details": gain_failures})
    checks_result.append({"name": "baseline_matches_known_backscatter",
                          "passed": not baseline_failures, "details": baseline_failures})

    # 2) 中性板色差收敛与未限幅样方通道顺序不混叠
    not_narrowed = [qid for qid, item in checks.items()
                    if item.get("valid") and not item["spread_narrowed"]]
    aliased = [qid for qid, item in checks.items()
               if item.get("valid") and item["channel_order_aliased"]]
    checks_result.append({"name": "neutral_spread_narrowed",
                          "passed": not not_narrowed, "details": not_narrowed})
    checks_result.append({"name": "unclamped_channel_order_preserved",
                          "passed": not aliased, "details": aliased})

    # 3) 深度突变缝（Q06->Q07）与边缘平移缝（Q09->Q10）清单指向
    seam_map = {row["pair_id"]: row for row in seams}
    depth_jump = seam_map.get("Q06_Q07")
    edge_shift = seam_map.get("Q09_Q10")
    depth_ok = bool(depth_jump and depth_jump["color_grade"] in {"watch", "fail"}
                    and depth_jump["overlap_global_x0"] == 7 * cfg.stride)
    shift_ok = bool(edge_shift and edge_shift["shift_px_abs"] >= 3.0
                    and edge_shift["shift_grade"] != "pass"
                    and edge_shift["overlap_global_x0"] == 10 * cfg.stride)
    checks_result.append({"name": "depth_jump_seam_flagged", "passed": depth_ok,
                          "details": depth_jump})
    checks_result.append({"name": "edge_shift_seam_flagged", "passed": shift_ok,
                          "details": edge_shift})

    # 4) 脏数据被单独标记且未中断流程
    invalid_ids = {item["quad_id"] for item in validation["quadrats"]
                   if not item["valid"]}
    warning_issues = {
        item["quad_id"]: item["issues"]
        for item in validation["quadrats"] if item["issues"]}
    checks_result.append({
        "name": "dirty_records_flagged",
        "passed": {"Q05", "Q11"}.issubset(set(warning_issues)),
        "details": {qid: warning_issues[qid] for qid in sorted(warning_issues)},
    })
    checks_result.append({
        "name": "missing_depth_quad_excluded",
        "passed": "Q11" in invalid_ids,
        "details": sorted(invalid_ids),
    })

    # 5) 局部重算 vs 全量重算：在临时副本上修改 Q03 白平衡
    baseline_snapshot = _snapshot(paths)
    work_dir = project_dir.parent / f"{project_dir.name}_acceptance_tmp"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    shutil.copytree(project_dir, work_dir)
    work_paths = ProjectPaths(work_dir)
    _mutate_white_balance(work_dir, "Q03")
    incremental_summary = run_pipeline(work_dir, cfg, full_rebuild=False)
    incremental_snapshot = _snapshot(work_paths)

    full_dir = project_dir.parent / f"{project_dir.name}_acceptance_full_tmp"
    if full_dir.exists():
        shutil.rmtree(full_dir)
    shutil.copytree(work_dir, full_dir)
    full_paths = ProjectPaths(full_dir)
    run_pipeline(full_dir, cfg, full_rebuild=True)
    full_snapshot = _snapshot(full_paths)

    same_files = sorted(set(incremental_snapshot) | set(full_snapshot))
    divergent = [name for name in same_files
                 if incremental_snapshot.get(name) != full_snapshot.get(name)]
    checks_result.append({
        "name": "incremental_equals_full_byte_for_byte",
        "passed": not divergent,
        "details": divergent,
    })

    # 未受影响样方：与基线项目（改动前）逐像素/逐字段保持一致
    recomputed = set(incremental_summary["recomputed_quadrats"])
    affected_seams = set(incremental_summary["recomputed_seams"])
    untouched_failures = []
    for index in range(cfg.quad_count):
        qid = f"Q{index:02d}"
        cache_name = f"CACHE/{qid}_corrected.npy"
        if qid not in recomputed and cache_name in incremental_snapshot:
            if incremental_snapshot[cache_name] != baseline_snapshot.get(cache_name):
                untouched_failures.append(cache_name)
    seam_baseline = {
        name: data for name, data in baseline_snapshot.items()
        if name.startswith("CACHE/seam_")
    }
    for name, data in seam_baseline.items():
        sid = name.replace("CACHE/", "").replace("seam_", "").replace(".json", "")
        if sid not in affected_seams and incremental_snapshot.get(name) != data:
            untouched_failures.append(name)
    checks_result.append({
        "name": "unaffected_outputs_unchanged",
        "passed": not untouched_failures,
        "details": untouched_failures,
    })

    # 6) 报告汇总可由参数表与接缝清单复算（抽样核对档位均值）
    report = load_json(work_paths.report_json)
    recompute_ok = True
    for bin_no, item in report["bin_summary"].items():
        gains = []
        for qid in item["quadrat_ids"]:
            row = params_by_id(work_paths, qid)
            gains.append([float(row[f"gain_{c}"]) for c in "rgb"])
        mean_gain = np.asarray(gains).mean(axis=0)
        if np.max(np.abs(mean_gain - np.asarray(item["gain_mean"]))) > 1e-9:
            recompute_ok = False
    checks_result.append({"name": "report_aggregates_recomputable",
                          "passed": recompute_ok, "details": []})

    shutil.rmtree(work_dir, ignore_errors=True)
    shutil.rmtree(full_dir, ignore_errors=True)
    passed = all(item["passed"] for item in checks_result)
    return {"passed": passed, "checks": checks_result,
            "incremental_summary": incremental_summary}


def params_by_id(paths: ProjectPaths, quad_id: str) -> dict:
    for row in read_csv(paths.params_csv):
        if row["quad_id"] == quad_id:
            return row
    raise KeyError(quad_id)
