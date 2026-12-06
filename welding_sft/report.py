"""累积运行与参考运行的逐更新步等价性比对（业务要求 5、7）。"""

import numpy as np

from .common import OUTPUT_DIR, read_json, write_json
from .model import PARAM_NAMES


def compare_runs(accum_dir, reference_dir, schedule, out_path=None):
    accum_dir, reference_dir = accum_dir, reference_dir
    ledger_a = read_json(accum_dir / "ledger.json")
    ledger_r = read_json(reference_dir / "ledger.json")
    traj_a = np.load(accum_dir / "param_trajectory.npz")
    traj_r = np.load(reference_dir / "param_trajectory.npz")

    param_tol = float(schedule["equivalence"]["param_tol"])
    loss_tol = float(schedule["equivalence"]["loss_tol"])

    entries_a = ledger_a["entries"]
    entries_r = ledger_r["entries"]
    steps = []
    equivalent = len(entries_a) == len(entries_r)

    for ea, er in zip(entries_a, entries_r):
        k = ea["update_step"]
        max_param_diff = 0.0
        worst_param = None
        for name in PARAM_NAMES:
            diff = float(np.max(np.abs(
                traj_a[f"step_{k:04d}.{name}"] - traj_r[f"step_{k:04d}.{name}"])))
            if diff > max_param_diff:
                max_param_diff, worst_param = diff, name
        loss_diff = abs(ea["accum_loss"] - er["accum_loss"])
        ok = (max_param_diff <= param_tol and loss_diff <= loss_tol
              and ea["n_samples"] == er["n_samples"]
              and ea["n_valid_tokens"] == er["n_valid_tokens"])
        equivalent = equivalent and ok
        steps.append({
            "update_step": k,
            "max_param_abs_diff": max_param_diff,
            "worst_param": worst_param,
            "loss_diff": loss_diff,
            "accum_loss_accum_run": ea["accum_loss"],
            "accum_loss_reference_run": er["accum_loss"],
            "n_samples_match": ea["n_samples"] == er["n_samples"],
            "n_valid_tokens_match": ea["n_valid_tokens"] == er["n_valid_tokens"],
            "within_tolerance": ok,
        })

    # 账目核对：更新次数、样本消费总量、无丢弃无重复（业务要求 4、7）。
    batch_order = read_json(OUTPUT_DIR / "batch_order.json")
    total_blocks = batch_order["n_blocks"] * batch_order["num_epochs"]
    consumed_a = sum(e["n_samples"] for e in entries_a)
    consumed_r = sum(e["n_samples"] for e in entries_r)
    seen = set()
    duplicated = False
    for epoch in batch_order["epochs"]:
        for bid in epoch["order"]:
            key = (epoch["epoch"], bid)
            if key in seen:
                duplicated = True
            seen.add(key)
    accounting = {
        "expected_updates": batch_order["n_updates"],
        "accum_updates": ledger_a["n_updates"],
        "reference_updates": ledger_r["n_updates"],
        "expected_samples": total_blocks,
        "accum_samples_consumed": consumed_a,
        "reference_samples_consumed": consumed_r,
        "no_sample_dropped": consumed_a == total_blocks == consumed_r,
        "no_sample_duplicated": not duplicated,
        "updates_match": (ledger_a["n_updates"] == ledger_r["n_updates"]
                          == batch_order["n_updates"]),
    }
    equivalent = equivalent and all([
        accounting["no_sample_dropped"], accounting["no_sample_duplicated"],
        accounting["updates_match"],
    ])

    report = {
        "tolerances": {"param_tol": param_tol, "loss_tol": loss_tol},
        "per_update": steps,
        "accounting": accounting,
        "equivalent": equivalent,
        "conclusion": ("等价性结论：累积运行与参考运行逐更新步一致，"
                       "偏差均在容差内。" if equivalent else
                       "等价性结论：存在超出容差的更新步，请检查尾批次或更新边界。"),
    }
    write_json(out_path or (OUTPUT_DIR / "equivalence_report.json"), report)
    return report
