"""并行配置对比、故障注入续训可信度分析与推荐配置生成。"""

import json
import os

import torch

from .config import LOSS_TOLERANCE, PARAM_TOLERANCE
from .train import FaultInjected, run_training


def _load_summary(run_dir):
    with open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8") as f:
        return json.load(f)


def compare_runs(run_dirs, out_path):
    """汇总各并行度运行结果，校验快照一致性，生成对比表与推荐配置。"""
    entries = []
    for d in run_dirs:
        summary = _load_summary(d)
        summary["run_dir"] = d
        entries.append(summary)

    snapshot_hashes = {e["snapshot_hash"] for e in entries}
    plan_hashes = {e["plan_hash"] for e in entries}
    comparable = len(snapshot_hashes) == 1 and len(plan_hashes) == 1

    table = []
    for e in sorted(entries, key=lambda x: x["parallelism"]):
        losses = [r["loss"] for r in e["rounds"]]
        throughputs = [r["throughput_sps"] for r in e["rounds"]]
        comm_ms = [r["comm_ms"] for r in e["rounds"]]
        table.append({
            "parallelism": e["parallelism"],
            "round_losses": losses,
            "final_loss": losses[-1] if losses else None,
            "avg_throughput_sps": sum(throughputs) / max(len(throughputs), 1),
            "total_allreduce_ms": sum(comm_ms),
            "group_acc": e["final"]["group_acc"] if e["final"] else None,
            "individual_acc": e["final"]["individual_acc"] if e["final"] else None,
            "params_sha256": e["params_sha256"],
        })

    report = {
        "comparable": comparable,
        "snapshot_hash": sorted(snapshot_hashes),
        "plan_hash": sorted(plan_hashes),
        "table": table,
        "convergence_consistent": None,
        "max_loss_deviation_across_p": None,
        "recommendation": None,
        "note": "",
    }
    if not comparable:
        report["note"] = "初始化参数快照或样本顺序快照不一致，结果不可比，拒绝生成推荐配置。"
    else:
        n_rounds = min(len(t["round_losses"]) for t in table)
        max_dev = 0.0
        for r in range(n_rounds):
            vals = [t["round_losses"][r] for t in table]
            max_dev = max(max_dev, max(vals) - min(vals))
        consistent = max_dev <= LOSS_TOLERANCE
        report["convergence_consistent"] = consistent
        report["max_loss_deviation_across_p"] = max_dev
        candidates = [t for t in table if t["group_acc"] is not None]
        if not consistent:
            report["note"] = "各并行度损失曲线不一致，仅按吞吐排序给出参考，需排查切分正确性。"
        best = max(candidates, key=lambda t: (t["avg_throughput_sps"], -t["parallelism"]))
        report["recommendation"] = {
            "parallelism": best["parallelism"],
            "avg_throughput_sps": best["avg_throughput_sps"],
            "group_acc": best["group_acc"],
            "individual_acc": best["individual_acc"],
            "reason": "收敛一致性满足容差，按吞吐排序取最高（并列取较小并行度以降低通信开销）。"
            if consistent else "收敛不一致，吞吐最高者仅供参考。",
        }
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    return report


def fault_injection_test(parallelism, fault_at_step, workdir, data_dir, snapshot_path,
                         mapping_path, epochs=None, lr=None):
    """注入一次通信中断：跑到断点崩溃→从最近检查点续训→与无故障参考运行对比。"""
    ref_dir = os.path.join(workdir, "reference")
    fault_dir = os.path.join(workdir, "faulted")

    run_training(parallelism, data_dir, snapshot_path, mapping_path, ref_dir,
                 epochs=epochs, lr=lr)
    try:
        run_training(parallelism, data_dir, snapshot_path, mapping_path, fault_dir,
                     epochs=epochs, lr=lr, fault_at_step=fault_at_step)
        raise RuntimeError("故障注入未生效：训练未在指定步数中断")
    except FaultInjected:
        pass
    run_training(parallelism, data_dir, snapshot_path, mapping_path, fault_dir,
                 epochs=epochs, lr=lr, resume=True)

    ref = _load_summary(ref_dir)
    fault = _load_summary(fault_dir)
    ref_losses = [r["loss"] for r in ref["rounds"]]
    fault_losses = [r["loss"] for r in fault["rounds"]]
    loss_dev = [abs(a - b) for a, b in zip(ref_losses, fault_losses)]

    ref_state = torch.load(os.path.join(ref_dir, "final_state.pt"), weights_only=False)
    fault_state = torch.load(os.path.join(fault_dir, "final_state.pt"), weights_only=False)
    param_max_diff = max((ref_state[k] - fault_state[k]).abs().max().item() for k in ref_state)

    with open(os.path.join(fault_dir, "steps.json"), encoding="utf-8") as f:
        step_records = json.load(f)

    trusted = (max(loss_dev, default=0.0) <= LOSS_TOLERANCE
               and param_max_diff <= PARAM_TOLERANCE)
    report = {
        "parallelism": parallelism,
        "fault_at_step": fault_at_step,
        "resumed_from": fault.get("resumed_from"),
        "reference_losses": ref_losses,
        "resumed_losses": fault_losses,
        "loss_deviation_per_round": loss_dev,
        "max_loss_deviation": max(loss_dev, default=0.0),
        "param_max_abs_diff": param_max_diff,
        "loss_tolerance": LOSS_TOLERANCE,
        "param_tolerance": PARAM_TOLERANCE,
        "reduction_status": step_records,
        "verdict": "可信" if trusted else "不可信",
        "explanation": (
            "续训逐轮损失与参数均在容差内，未引入多余或遗漏的梯度更新。"
            if trusted else
            "续训后损失或参数偏差超容差，存在多余/遗漏梯度更新风险，建议从更早检查点重跑。"
        ),
    }
    out_path = os.path.join(workdir, "fault_report.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    return report
