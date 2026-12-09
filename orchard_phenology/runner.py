"""总控编排：连续参考、检查点恢复、全组合审计与性能/复跑测量。"""

from __future__ import annotations

import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import CONFIG
from .dataset import PhenologyDataset, build_dataset, save_dataset
from .engine import (
    Checkpoint,
    build_initial_params,
    make_checkpoint_at,
    run_epoch,
)
from .metrics import (
    AccountingAudit,
    ParamAudit,
    audit_accounting,
    audit_params,
    compare_statistics,
    weighted_statistics,
    weighted_statistics_from_account,
)
from .naive_resume import run_epoch_naive
from .persistence import save_run_artifacts, write_json


@dataclass
class ComboVerdict:
    combo_key: str
    tier: str
    shard: str
    checkpoint: str
    accounting: AccountingAudit
    param_audit: ParamAudit
    stat_max_diff: float
    tail_diff: int
    update_diff: int
    merge_diff: int
    passed: bool
    failures: list[str]


def _merge_signature(result) -> list[tuple]:
    # 核心归并口径：更新号、窗口内归并次序、样本标识与流偏移必须逐字段一致；
    # segment/checkpoint_name 描述“经由哪次恢复”，属于来源溯源字段，单独留存。
    return [
        (rec.update_index, rec.merge_rank, rec.sample_id, rec.weight,
         rec.stream_offset, rec.plot_id, rec.tree_id, rec.week_id)
        for rec in result.merge_records
    ]


def evaluate_combo(
    ds: PhenologyDataset,
    initial_params,
    tier: str,
    shard: str,
    checkpoint: Checkpoint,
) -> tuple[object, object, ComboVerdict, dict]:
    # 独立连续参考：同一初始参数镜像、同一轮次流
    reference = run_epoch(ds, tier, shard, initial_params)
    resumed = run_epoch(ds, tier, shard, initial_params, resume=checkpoint)

    accounting = audit_accounting(ds, tier, resumed)
    param_audit = audit_params(reference.params, resumed.params, ds.cfg)
    ref_stats = weighted_statistics(ds, tier)
    # 恢复路径统计量按“实际落账次数”重算：任何重复/丢失都会在此显形
    got_stats = weighted_statistics_from_account(
        ds, tier, resumed.account_counts
    )
    stat_diffs = compare_statistics(ref_stats, got_stats)

    tail_diff = abs(reference.tail_sample_count - resumed.tail_sample_count)
    update_diff = abs(len(reference.updates) - len(resumed.updates))
    merge_diff = int(_merge_signature(reference) != _merge_signature(resumed))

    failures: list[str] = []
    if accounting.match_ratio < ds.cfg.accounting_min_ratio:
        failures.append("计权一致比例低于 99.9%")
    if accounting.double_counted or accounting.never_counted:
        failures.append("存在重复计入或从未计入样本")
    if param_audit.within_ratio < ds.cfg.param_min_ratio:
        failures.append("参数 1e-5 内比例低于 99.5%")
    if tail_diff != 0 or update_diff != 0:
        failures.append("尾批计数或优化器更新次数与参考不一致")
    if merge_diff != 0:
        failures.append("确定性归并次序/结果与参考不一致")
    if max(stat_diffs.values()) > ds.cfg.weighted_stat_tol:
        failures.append("加权统计量逐项偏差超过 1e-4")
    if tier == "skewed":
        if accounting.high_weight_mismatches:
            failures.append("偏斜档位高权重样本存在计权错配")
        if ds.rare_weight_share(tier) < ds.cfg.skew_min_rare_share:
            failures.append("偏斜档位稀有权重占比未达到 60%")
    # 部分写满窗口场景的专项硬约束
    if checkpoint.partial_window and (tail_diff != 0 or update_diff != 0):
        failures.append("未满窗口恢复出现样本重复或丢失")

    verdict = ComboVerdict(
        combo_key=f"{tier}__{shard}__{checkpoint.checkpoint_name}",
        tier=tier,
        shard=shard,
        checkpoint=checkpoint.checkpoint_name,
        accounting=accounting,
        param_audit=param_audit,
        stat_max_diff=max(stat_diffs.values()),
        tail_diff=tail_diff,
        update_diff=update_diff,
        merge_diff=merge_diff,
        passed=not failures,
        failures=failures,
    )
    return reference, resumed, verdict, stat_diffs


def measure_performance(
    ds: PhenologyDataset,
    initial_params,
    tier: str,
    shard: str,
    checkpoint: Checkpoint,
    repeats: int,
) -> dict:
    """同一轮测量中同时给耗时比与峰值常驻内存比。"""
    continuous_times: list[float] = []
    resume_times: list[float] = []
    tracemalloc.start()
    run_epoch(ds, tier, shard, initial_params)
    _, cont_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    tracemalloc.start()
    run_epoch(ds, tier, shard, initial_params, resume=checkpoint)
    _, resume_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    for _ in range(repeats):
        start = time.perf_counter()
        run_epoch(ds, tier, shard, initial_params)
        continuous_times.append(time.perf_counter() - start)

        start = time.perf_counter()
        run_epoch(ds, tier, shard, initial_params, resume=checkpoint)
        resume_times.append(time.perf_counter() - start)

    cont_time = float(np.median(continuous_times))
    resume_time = float(np.median(resume_times))
    return {
        "repeats": repeats,
        "continuous_seconds_median": cont_time,
        "resume_seconds_median": resume_time,
        "time_ratio": resume_time / cont_time,
        "continuous_peak_bytes": int(cont_peak),
        "resume_peak_bytes": int(resume_peak),
        "memory_ratio": resume_peak / max(1, cont_peak),
        "time_limit": ds.cfg.time_ratio_limit,
        "memory_limit": ds.cfg.mem_ratio_limit,
        "time_pass": resume_time / cont_time <= ds.cfg.time_ratio_limit,
        "memory_pass": resume_peak / max(1, cont_peak) <= ds.cfg.mem_ratio_limit,
    }


def determinism_replay(
    ds: PhenologyDataset,
    initial_params,
    tier: str,
    shard: str,
    checkpoint: Checkpoint,
    repeats: int,
) -> dict:
    """同镜像同权重重复运行，逐字段比对账目、参数偏差表与首个越界标识。"""
    reference = run_epoch(ds, tier, shard, initial_params)
    signatures: list[str] = []
    field_diff_total = 0
    for _ in range(repeats):
        resumed = run_epoch(ds, tier, shard, initial_params, resume=checkpoint)
        accounting = audit_accounting(ds, tier, resumed)
        param_audit = audit_params(reference.params, resumed.params, ds.cfg)
        signature = repr((
            tuple(sorted(resumed.account_counts.items())),
            param_audit.diffs.tobytes(),
            param_audit.first_violation,
            _merge_signature(resumed),
            (accounting.double_counted, accounting.never_counted),
        ))
        signatures.append(signature)
    baseline = signatures[0]
    for sig in signatures[1:]:
        if sig != baseline:
            field_diff_total += 1
    return {
        "repeats": repeats,
        "identical_runs": int(field_diff_total == 0),
        "field_difference_count": field_diff_total,
    }


def run_all(out_dir: str | Path = "artifacts/runs") -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ds = build_dataset()
    save_dataset(ds, out / "dataset")
    initial_params = build_initial_params(ds)

    verdicts: list[ComboVerdict] = []
    naive_findings: list[dict] = []
    perf_block: dict | None = None
    replay_block: dict | None = None

    for tier in CONFIG.tiers:
        for shard in CONFIG.shards:
            for cp_spec in CONFIG.checkpoints:
                checkpoint = make_checkpoint_at(
                    ds, tier.name, shard.name, initial_params,
                    cp_spec.offset, cp_spec.name, out / "checkpoints",
                )
                reference, resumed, verdict, stat_diffs = evaluate_combo(
                    ds, initial_params, tier.name, shard.name, checkpoint
                )
                save_run_artifacts(
                    out, ds, verdict.combo_key, reference, resumed,
                    verdict.accounting, verdict.param_audit, stat_diffs,
                    {"partial_window": cp_spec.partial_window,
                     "rare_weight_share": ds.rare_weight_share(tier.name)},
                )
                verdicts.append(verdict)

                # 故障注入：仅在一个偏斜组合上演示审计能抓到缺陷恢复
                if tier.name == "skewed" and shard.name == "interleave" \
                        and cp_spec.partial_window:
                    for duplicate in (False, True):
                        bad = run_epoch_naive(
                            ds, tier.name, shard.name, checkpoint,
                            duplicate=duplicate,
                        )
                        bad_audit = audit_accounting(ds, tier.name, bad)
                        bad_params = audit_params(
                            reference.params, bad.params, ds.cfg
                        )
                        naive_findings.append({
                            "mode": bad.resume_path,
                            "double_counted": len(bad_audit.double_counted),
                            "never_counted": len(bad_audit.never_counted),
                            "match_ratio": bad_audit.match_ratio,
                            "first_param_violation": bad_params.first_violation,
                            "detected": bool(
                                bad_audit.double_counted
                                or bad_audit.never_counted
                                or bad_params.first_violation
                            ),
                        })

    # 性能与复跑：固定在一个未满窗口恢复组合上测量
    perf_cp = make_checkpoint_at(
        ds, "skewed", "interleave", initial_params,
        300, "perf_cp", out / "checkpoints",
    )
    perf_block = measure_performance(
        ds, initial_params, "skewed", "interleave", perf_cp,
        ds.cfg.perf_repeats,
    )
    replay_block = determinism_replay(
        ds, initial_params, "skewed", "interleave", perf_cp,
        ds.cfg.determinism_repeats,
    )

    all_pass = all(v.passed for v in verdicts)
    perf_pass = perf_block["time_pass"] and perf_block["memory_pass"]
    replay_pass = replay_block["field_difference_count"] == 0
    overall_usable = bool(all_pass and perf_pass and replay_pass)

    report = {
        "data_version": ds.data_version,
        "num_samples": ds.num_samples,
        "weight_totals": {t.name: ds.weight_total(t.name) for t in CONFIG.tiers},
        "rare_weight_share": {
            t.name: ds.rare_weight_share(t.name) for t in CONFIG.tiers
        },
        "num_combos": len(verdicts),
        "all_combos_pass": all_pass,
        "performance": perf_block,
        "performance_pass": perf_pass,
        "determinism": replay_block,
        "determinism_pass": replay_pass,
        "overall_model_usable": overall_usable,
        "decision": (
            "本轮模型可用：全部恢复组合计权、参数、尾批、归并、性能与复跑均达标"
            if overall_usable else
            "本轮模型不可用：必须从对应窗口重跑"
        ),
        "naive_fault_injection": naive_findings,
        "combos": [
            {
                "combo_key": v.combo_key,
                "passed": v.passed,
                "failures": v.failures,
                "accounting_match_ratio": v.accounting.match_ratio,
                "double_counted": len(v.accounting.double_counted),
                "never_counted": len(v.accounting.never_counted),
                "high_weight_mismatch": len(v.accounting.high_weight_mismatches),
                "param_within_ratio": v.param_audit.within_ratio,
                "first_param_violation": v.param_audit.first_violation,
                "max_relative_diff": v.param_audit.max_relative_diff,
                "stat_max_diff": v.stat_max_diff,
                "tail_diff": v.tail_diff,
                "update_diff": v.update_diff,
                "merge_diff": v.merge_diff,
            }
            for v in verdicts
        ],
    }
    write_json(out / "audit_report.json", report)
    return report
