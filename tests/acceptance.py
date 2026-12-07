"""端到端验收脚本：核对任务书 8 项业务要求与验收口径。

用法（仓库根目录）::

    python tests/acceptance.py
    python -m buoy_corr acceptance

脚本会在 ``acceptance_out/`` 下重新生成固定种子数据、多次运行流水线、
构造线性/弱相关情景、做阈值边界与重跑一致性核对，并输出逐项 PASS/FAIL。
退出码 0 表示全部通过，非 0 表示存在失败项。
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from buoy_corr.accumulate import block_reduce_covariance  # noqa: E402
from buoy_corr.codes import Code, Reporter, symbol_of  # noqa: E402
from buoy_corr.config import PipelineConfig  # noqa: E402
from buoy_corr.data_generator import (  # noqa: E402
    SEED,
    build_linear_window,
    build_weak_corr_window,
    generate_dataset,
    generate_scenario_dir,
)
from buoy_corr.diagnostics import assess_condition  # noqa: E402
from buoy_corr.block_cholesky import CholeskyFailure, blocked_cholesky  # noqa: E402
from buoy_corr.pipeline import run_pipeline  # noqa: E402
from buoy_corr.sensitivity import run_sensitivity  # noqa: E402

OUT = REPO / "acceptance_out"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  :: {detail}" if detail else ""), flush=True)
    return bool(ok)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def run_config(**overrides) -> PipelineConfig:
    config = PipelineConfig.load(REPO / "configs" / "buoy_config.json")
    for key, value in overrides.items():
        setattr(config, key, value)
    config.validate()
    return config


def run_into(config: PipelineConfig, target: Path, data_csv: Path | None = None):
    target.mkdir(parents=True, exist_ok=True)
    return run_pipeline(
        config,
        root=REPO,
        reporter=Reporter(echo=False),
        data_csv=data_csv,
        output_dir=target,
    )


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)

    print("=" * 78)
    print("浮标多传感器滑动窗口分块相关算子 — 验收")
    print(f"仓库: {REPO}")
    print(f"Python: {sys.version.split()[0]} | NumPy: {np.__version__}")
    print("=" * 78)

    # ------------------------------------------------------------------ 0
    check("运行环境可导入 NumPy", np.__version__ != "", f"numpy {np.__version__}")

    # ------------------------------------------------------------------ 1
    # 固定种子数据入口：重新生成必须与仓库内随附 CSV 逐字节一致。
    regen_dir = OUT / "regen_data"
    manifest = generate_dataset(regen_dir, seed=SEED)
    shipped_csv = REPO / "data" / "buoy_readings.csv"
    regen_csv = regen_dir / "buoy_readings.csv"
    check(
        "固定种子数据入口可再生且与随附 CSV 逐字节一致",
        shipped_csv.is_file() and sha256_file(shipped_csv) == sha256_file(regen_csv),
        f"rows={manifest['row_count']} seed={SEED}",
    )
    check(
        "数据来源与情景清单随仓库提供",
        (REPO / "data" / "dataset_manifest.json").is_file()
        and any(s["id"] == "LIN_REDUNDANT_COND_B01_W006" for s in manifest["scenarios"]),
    )

    # ------------------------------------------------------------------ 2-6,8
    # 主数据集完整链路（使用仓库样例配置）。
    main_dir = OUT / "main_run"
    main_run = run_into(run_config(), main_dir)
    comp = load_json(main_dir / "reference_comparison.json")
    with (main_dir / "window_registry.csv").open(encoding="utf-8") as handle:
        registry = list(csv.DictReader(handle))

    check("窗口切分总数为 54（B01/B02 各 18，B03 18）", len(registry) == 54, f"n={len(registry)}")
    dispositions = {row["disposition"] for row in registry}
    check(
        "截断尾部窗口有明确标记（保留+过短拒绝两类）",
        {"TAIL_TRUNCATED_KEEP", "TAIL_TOO_SHORT_REJECT"} <= dispositions,
        ", ".join(sorted(dispositions)),
    )
    check(
        "含缺失窗口有插补与超比例拒绝两类处置标记",
        {"MISSING_IMPUTED", "MISSING_EXCEEDED_REJECT"} <= dispositions,
    )
    rejected = [r for r in registry if r["rejected"] == "True"]
    check(
        "被拒窗口均带整数业务码/E_符号/原因且未静默丢弃",
        all(r["status_code"].isdigit() and r["status_symbol"].startswith("E_") and r["reject_reason"] for r in rejected)
        and len(rejected) == 6,
        f"rejected={len(rejected)}",
    )
    check(
        "每个台账行都写入整数码与 E_ 符号且互相对应",
        all(int(r["status_code"]) == int(Code[r["status_symbol"]]) for r in registry if r["status_symbol"]),
    )

    check(
        "独立串行参考逐元素核对：相关系数最大绝对误差 < 1e-9",
        comp["global_max_corr_abs_error"] < 1e-9,
        f"max={comp['global_max_corr_abs_error']:.3e} tol={comp['tolerance_correlation']:g}",
    )
    check(
        "相关系数无超差元素（超差清单为空）",
        comp["windows_with_violations"] == [] and comp["violations"] == [],
        f"violation_windows={comp['windows_with_violations']}",
    )
    check(
        "窗口按误差大小排序且每条记录关联浮标与时间窗",
        [item["correlation_max_abs_error"] for item in comp["window_ranking_by_correlation_error"]]
        == sorted(
            [item["correlation_max_abs_error"] for item in comp["window_ranking_by_correlation_error"]],
            reverse=True,
        )
        and all(item["buoy_id"] and item["start_minute"] is not None for item in comp["window_ranking_by_correlation_error"]),
    )
    check(
        "分块求逆与串行参考逆矩阵全局最大误差 < 1e-6",
        comp["global_max_inverse_abs_error"] < 1e-6,
        f"max_inv={comp['global_max_inverse_abs_error']:.3e}",
    )

    flagged = [item for item in main_run.conditioning if item["ill_conditioned"]]
    check(
        "主数据集仅完全线性近奇异窗口 B01-W006 触发病态标记",
        [item["window_id"] for item in flagged] == ["B01-W006"],
        ", ".join(f"{i['window_id']}(log10κ={i['illness_score_log10']})" for i in flagged),
    )
    w006 = next(item for item in main_run.conditioning if item["window_id"] == "B01-W006")
    check(
        "B01-W006 选择降级路径并记录正的正则化强度（真实调用）",
        w006["path_symbol"] == Code.E_PATH_DEGRADED_REGULARIZED.name
        and w006["path_code"] == int(Code.E_PATH_DEGRADED_REGULARIZED)
        and w006["regularization_abs_lambda"] > 0,
        f"lambda={w006['regularization_abs_lambda']:.3e} reasons={w006['trigger_reasons']}",
    )
    check(
        "B01-W006 关联到具体浮标与时间窗（B01，分钟 60-90，01:00-01:30）",
        w006["buoy_id"] == "B01"
        and w006["start_minute"] == 60 and w006["end_minute"] == 90
        and str(w006["timestamp_start"]).startswith("2026-12-01T01:00"),
    )
    wr = load_json(main_dir / "window_results.json")
    rec006 = next(w for w in wr["windows"] if w["window_id"] == "B01-W006")
    standard_attempt = rec006["kernels"]["decomposition_attempts"][0]
    regularized_attempt = rec006["kernels"]["decomposition_attempts"][1]
    check(
        "B01-W006 常规分块 Cholesky 登记失败（含块/主元上下文与逐块日志）",
        standard_attempt["ok"] is False
        and standard_attempt["failure"]["code"] in (3001, 3002)
        and isinstance(standard_attempt["blocks"], list)
        and standard_attempt["failure"].get("block_id") is not None
        and "pivot_value" in standard_attempt["failure"]
        and all("diagonal_pivot_sqrt" in block for block in standard_attempt["blocks"]),
        f"failure={standard_attempt.get('failure', {}).get('symbol')} "
        f"block={standard_attempt.get('failure', {}).get('block_id')}",
    )
    check(
        "B01-W006 正则化分块分解与求逆真实成功且残差达标",
        regularized_attempt["ok"] is True
        and rec006["kernels"]["inverse_identity_residual"] < 1e-8
        and rec006["comparison"]["inverse_violation_count"] == 0,
        f"resid={rec006['kernels']['inverse_identity_residual']:.3e}",
    )
    check(
        "弱相关浮标 B02 与对照浮标 B03 无病态误报，全部常规路径",
        all(
            item["path_symbol"] == Code.E_PATH_NORMAL.name
            for item in main_run.conditioning
            if item["buoy_id"] in ("B02", "B03")
        ),
    )

    # 归约账目可逐块追溯。
    ledger = load_json(main_dir / "reduction_ledger.json")
    ledger_by_id = {w["window_id"]: w for w in ledger["windows"]}
    processed_ids = {o.record["window_id"] for o in main_run.outcomes}
    sample_block_ok = True
    detail = ""
    for wid in processed_ids:
        entry = ledger_by_id[wid]
        for block in entry["blocks"]:
            required = {"block_id", "input_row_range", "in_block_accumulated_value"}
            if not required <= set(block):
                sample_block_ok = False
                detail = f"{wid} 块字段缺失"
                break
        if not entry.get("covariance_rescale_factor") or not entry.get("diag_scale"):
            sample_block_ok = False
            detail = f"{wid} 缺重缩放因子"
    check(
        "归约账目记录块编号/输入块范围/块内累加值/重缩放因子且覆盖全部入算窗口",
        set(ledger_by_id) == processed_ids and sample_block_ok,
        detail or f"windows={len(ledger_by_id)} blocks_per_window≈{len(ledger['windows'][0]['blocks'])}",
    )
    decomp_ledger = load_json(main_dir / "block_decomposition_ledger.json")
    first_blocks = decomp_ledger["windows"][0]["decomposition_attempts"][0]["blocks"]
    check(
        "分块分解账目逐块记录对角块开方值与更新量",
        all({"diagonal_pivot_sqrt", "schur_update_frobenius_norm", "sensor_range"} <= set(b) for b in first_blocks),
    )

    # 持久化产物齐备且状态码契约完整。
    expected_files = [
        "run_config.json", "window_registry.csv", "window_results.json", "reduction_ledger.json",
        "block_decomposition_ledger.json", "ill_conditioning.json", "reference_comparison.json",
        "batch_schedule.json", "inverse_residuals.csv", "events.jsonl", "run_status.json",
        "status_codes.json", "business_codes.tsv", "artifact_hashes.json",
        "matrices/matrices_B01.npz",
        "matrices/matrices_B02.npz", "matrices/matrices_B03.npz",
    ]
    missing_files = [f for f in expected_files if not (main_dir / f).is_file()]
    check("要求的持久化产物全部存在", not missing_files, f"missing={missing_files}")
    status = load_json(main_dir / "run_status.json")
    check(
        "run_status 以整数 0 与 E_OK 记录成功，且事件码整数/符号一致",
        status["run_code"] == 0 and status["run_symbol"] == "E_OK"
        and all(e["code"] == int(Code[e["symbol"]]) for e in status["events"])
        and all(symbol_of(c) == Code(c).name for c in Code),
    )
    tsv = (main_dir / "business_codes.tsv").read_text(encoding="utf-8")
    check("business_codes.tsv 同时写入整数码与 E_ 符号", "5001\tE_ILL_CONDITIONED" in tsv and "0\tE_OK" in tsv)
    sched = load_json(main_dir / "batch_schedule.json")
    check(
        "批量调度配置与批次账目持久化（batch_size/workers/批次成员）",
        sched["batch_size"] == 12 and sched["batch_count"] >= 1
        and all("window_ids" in b and "batch_id" in b for b in sched["batches"]),
    )

    # ------------------------------------------------------------------ 7a
    # 文件级纯线性情景：非重叠三窗，仅中间窗近奇异。
    lin_data = generate_scenario_dir(OUT / "scenarios", "linear", seed=4242)
    lin_dir = OUT / "scen_linear_run"
    lin_run = run_into(
        run_config(buoys=["SCEN-LIN"], window_minutes=30, step_minutes=30),
        lin_dir,
        data_csv=lin_data / "buoy_readings.csv",
    )
    lin_flagged = [i["window_id"] for i in lin_run.conditioning if i["ill_conditioned"]]
    check(
        "构造的完全线性情景：仅中间窗 SCEN-LIN-W001 被标记病态",
        lin_flagged == ["SCEN-LIN-W001"],
        f"flagged={lin_flagged}",
    )
    lin_w001 = next(w for w in lin_run.conditioning if w["window_id"] == "SCEN-LIN-W001")
    lin_w000 = next(w for w in lin_run.conditioning if w["window_id"] == "SCEN-LIN-W000")
    lin_w002 = next(w for w in lin_run.conditioning if w["window_id"] == "SCEN-LIN-W002")
    check(
        "线性情景中间窗降级路径被真实调用且邻窗走常规路径",
        lin_w001["path_symbol"] == Code.E_PATH_DEGRADED_REGULARIZED.name
        and lin_w001["regularization_abs_lambda"] > 0
        and lin_w000["path_symbol"] == Code.E_PATH_NORMAL.name
        and lin_w002["path_symbol"] == Code.E_PATH_NORMAL.name,
    )
    lin_rec = next(w for w in load_json(lin_dir / "window_results.json")["windows"]
                   if w["window_id"] == "SCEN-LIN-W001")
    pair_rho = lin_rec["matrices"]["correlation"][0][1]
    check("线性情景 A/B 相关系数≈1（完全线性）", abs(pair_rho - 1.0) < 1e-8, f"rho_AB={pair_rho:.12f}")
    check(
        "线性情景参考比对同样零超差",
        load_json(lin_dir / "reference_comparison.json")["windows_with_violations"] == [],
    )

    # ------------------------------------------------------------------ 7b
    # 文件级已知弱相关情景：不得触发病态。
    weak_data = generate_scenario_dir(OUT / "scenarios", "weak", seed=4243)
    weak_dir = OUT / "scen_weak_run"
    weak_run = run_into(
        run_config(buoys=["SCEN-WEAK"], window_minutes=30, step_minutes=30),
        weak_dir,
        data_csv=weak_data / "buoy_readings.csv",
    )
    check(
        "已知弱相关情景所有窗口均不触发病态标记且走常规路径",
        all(not i["ill_conditioned"] for i in weak_run.conditioning)
        and all(i["path_symbol"] == Code.E_PATH_NORMAL.name for i in weak_run.conditioning),
        f"scores={[i['illness_score_log10'] for i in weak_run.conditioning]}",
    )

    # 直接构造的单窗弱相关结构（目标 rho=0.20）与线性结构内核级核对。
    weak_x, weak_truth = build_weak_corr_window(seed=202, n_samples=240, rho=0.20)
    weak_red = block_reduce_covariance(weak_x, PipelineConfig(), "direct-weak")
    rho_hat = float(weak_red.correlation[0, 1])
    weak_diag = assess_condition(weak_red.covariance, PipelineConfig())
    check(
        "构造弱相关窗测得 rho≈0.20 且病态分数低于阈值",
        abs(rho_hat - weak_truth["target_rho"]) < 0.12 and not weak_diag["ill_conditioned"],
        f"rho_hat={rho_hat:.3f} score_log10={weak_diag['illness_score_log10']:.2f}",
    )
    lin_x, lin_truth = build_linear_window(seed=101)
    lin_red = block_reduce_covariance(lin_x, PipelineConfig(), "direct-linear")
    chol_raised = False
    try:
        blocked_cholesky(lin_red.covariance, PipelineConfig(), window_id="direct-linear")
    except CholeskyFailure:
        chol_raised = True
    lin_diag = assess_condition(lin_red.covariance, PipelineConfig(), cholesky_failed=chol_raised,
                                 cholesky_failure_code=3001)
    check(
        "构造完全线性窗在内核层触发 Cholesky 失败并被判病态",
        chol_raised and lin_diag["ill_conditioned"],
        f"pair_rho={float(lin_red.correlation[0,1]):.10f} score={lin_diag['illness_score_log10']:.2f}",
    )

    # 阈值边界：条件数 1e6 不标记，1e9 标记（阈值 log10=8）。
    cfg_thr = PipelineConfig(ill_condition_log10_threshold=8.0)
    good = np.diag([1.0, 1.0, 1e-4, 1e-6])
    bad = np.diag([1.0, 1.0, 1e-7, 1e-9])
    check(
        "病态阈值按 log10 κ=8 精确触发（κ=1e6 否，κ=1e9 是）",
        not assess_condition(good, cfg_thr)["ill_conditioned"]
        and assess_condition(bad, cfg_thr)["ill_conditioned"],
        f"good={assess_condition(good, cfg_thr)['illness_score_log10']:.1f} "
        f"bad={assess_condition(bad, cfg_thr)['illness_score_log10']:.1f}",
    )

    # ------------------------------------------------------------------ 7c
    # 正则化强度敏感性分析。
    sens_dir = OUT / "sensitivity"
    sens = run_sensitivity(run_config(), root=REPO, reporter=Reporter(echo=False), output_dir=sens_dir)
    lin_sens = sens["linear_window"]["grid_rows"]
    default_row = next(r for r in lin_sens if abs(r["relative_strength"] - 1e-6) < 1e-18)
    max_row = lin_sens[-1]
    check(
        "敏感性分析产出表格与 Markdown 结论，默认强度偏移 < 1e-3",
        (sens_dir / "sensitivity.json").is_file() and (sens_dir / "sensitivity_report.md").is_file()
        and default_row["max_offdiag_correlation_shift"] < 1e-3
        and max_row["pair_correlation"] < 0.99,
        f"default_shift={default_row['max_offdiag_correlation_shift']:.2e} "
        f"max_grid_pair_rho={max_row['pair_correlation']:.4f}",
    )
    shifts = [r["max_offdiag_correlation_shift"] for r in lin_sens if r["relative_strength"] > 0]
    check("线性窗相关偏移随正则化强度总体单调增大（向 0 收缩）", shifts[-1] > shifts[len(shifts) // 2] > shifts[0])

    # ------------------------------------------------------------------ 8
    # 相同配置重跑逐项一致（核心 JSON 产物字节一致 + NPZ 数组逐元素一致）。
    repro_a = OUT / "repro_a"
    repro_b = OUT / "repro_b"
    run_into(run_config(), repro_a)
    run_into(run_config(), repro_b)
    canonical_files = [
        "window_results.json", "reduction_ledger.json", "block_decomposition_ledger.json",
        "reference_comparison.json", "ill_conditioning.json", "window_registry.csv", "run_config.json",
    ]
    hash_mismatch = [
        f for f in canonical_files
        if sha256_file(repro_a / f) != sha256_file(repro_b / f)
    ]
    npz_mismatch = []
    for npz_name in ["matrices/matrices_B01.npz", "matrices/matrices_B02.npz", "matrices/matrices_B03.npz"]:
        za = np.load(repro_a / npz_name)
        zb = np.load(repro_b / npz_name)
        for key in za.files:
            if not np.array_equal(za[key], zb[key]):
                npz_mismatch.append(f"{npz_name}:{key}")
    check(
        "相同配置重跑：相关矩阵与账目 JSON 逐项一致、NPZ 数组逐元素一致",
        not hash_mismatch and not npz_mismatch,
        f"json_mismatch={hash_mismatch} npz_mismatch={npz_mismatch}",
    )
    check(
        "重跑产物的 artifact_hashes 清单完整",
        (repro_a / "artifact_hashes.json").is_file()
        and "window_results.json" in load_json(repro_a / "artifact_hashes.json")["files"],
    )

    # ------------------------------------------------------------------ CLI
    # 子进程入口 + stderr 的 E_ 整数码契约。
    cli_out = OUT / "cli_run"
    proc = subprocess.run(
        [sys.executable, "-m", "buoy_corr", "run",
         "--config", str(REPO / "configs" / "buoy_config.json"),
         "--root", str(REPO), "--output", str(cli_out)],
        cwd=str(REPO), capture_output=True, text=True, timeout=180,
    )
    stderr = proc.stderr
    check(
        "CLI `python -m buoy_corr run` 退出码 0",
        proc.returncode == 0,
        (proc.stderr[-500:] if proc.returncode != 0 else "ok"),
    )
    check(
        "stderr 以 `E_SYMBOL(integer)` 写入关键业务码（含病态/降级/分解失败）",
        "E_ILL_CONDITIONED(5001)" in stderr
        and "E_PATH_DEGRADED_REGULARIZED(5002)" in stderr
        and "E_CHOLESKY_NEGATIVE_RESIDUAL(3002)" in stderr
        and "E_RUN_COMPLETE(9000)" in stderr,
    )
    cli_status = load_json(cli_out / "run_status.json") if (cli_out / "run_status.json").is_file() else {}
    check("CLI 运行落盘 run_status 为 E_OK(0)", cli_status.get("run_code") == 0 and cli_status.get("run_symbol") == "E_OK")

    cli_data = OUT / "cli_data"
    proc_gen = subprocess.run(
        [sys.executable, "-m", "buoy_corr", "generate-data",
         "--config", str(REPO / "configs" / "buoy_config.json"),
         "--root", str(REPO), "--out", str(cli_data)],
        cwd=str(REPO), capture_output=True, text=True, timeout=120,
    )
    check(
        "CLI generate-data 子进程成功且再生 CSV 与随附数据一致",
        proc_gen.returncode == 0
        and (cli_data / "buoy_readings.csv").is_file()
        and sha256_file(cli_data / "buoy_readings.csv") == sha256_file(shipped_csv),
        proc_gen.stderr[-300:] if proc_gen.returncode != 0 else "ok",
    )

    # ------------------------------------------------------------------ 汇总
    report = {
        "total": len(CHECKS),
        "passed": sum(1 for _, ok, _ in CHECKS if ok),
        "failed": sum(1 for _, ok, _ in CHECKS if not ok),
        "checks": [{"name": name, "ok": ok, "detail": detail} for name, ok, detail in CHECKS],
    }
    (OUT / "acceptance_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print("\n" + "=" * 78)
    print(f"验收结果: {report['passed']}/{report['total']} 通过，失败 {report['failed']}")
    print(f"详细报告: {OUT / 'acceptance_report.json'}")
    print("=" * 78)
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
