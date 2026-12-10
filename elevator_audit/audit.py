"""对齐审计编排：输出/梯度偏差、边界可信判定、快照凭据与规模复核。"""

from __future__ import annotations

from dataclasses import asdict

import torch

from .config import AuditConfig
from .data import TelemetryBatch
from .metrics import (
    evaluate_gradients,
    evaluate_outputs,
    tensor_relative_error,
)
from .model import build_model, fingerprint_model
from .reference import load_reference
from .runners import (
    irregular_window_schedule,
    prefix_carry_reference,
    reference_forward,
    resume_from_snapshot,
    window_schedule,
    windowed_forward,
    windowed_gradients,
)
from .snapshot import (
    load_snapshot,
    save_snapshot,
    snapshots_elementwise_stable,
    take_snapshot,
    tensor_fingerprint,
)
from .threads import configure_threads


def _row_groups(total: int, batch_size: int) -> list[slice]:
    return [slice(i, min(i + batch_size, total)) for i in range(0, total, batch_size)]


def _sub_batch(batch: TelemetryBatch, group: slice) -> TelemetryBatch:
    return TelemetryBatch(
        values=batch.values[group],
        valid=batch.valid[group],
        missing=batch.missing[group],
        lengths=batch.lengths[group],
        seq_ids=batch.seq_ids[group],
    )


def _schedules(cfg: AuditConfig, max_steps: int, seed: int) -> dict[str, list[int]]:
    schedules = {
        f"fixed_w{window}": window_schedule(max_steps, window)
        for window in cfg.window_sizes
    }
    schedules["irregular"] = irregular_window_schedule(max_steps, seed + 7)
    return schedules


def run_output_matrix(model, batch: TelemetryBatch, ref_preds: torch.Tensor,
                      cfg: AuditConfig, *, corrupt: bool = False) -> list[dict]:
    """批大小 x 窗口切分矩阵上的逐序列输出审计。"""
    records = []
    schedules = _schedules(cfg, batch.max_steps, cfg.seed)
    for batch_size in cfg.batch_sizes:
        for schedule_name, cuts in schedules.items():
            candidate = torch.zeros_like(ref_preds)
            for group in _row_groups(batch.batch_size, batch_size):
                sub = _sub_batch(batch, group)
                run = windowed_forward(model, sub, cuts, snapshots=False,
                                       corrupt_carry=corrupt)
                candidate[group] = run.preds
            verdicts, violations = evaluate_outputs(
                candidate, ref_preds, batch, cuts, cfg)
            records.append({
                "batch_size": batch_size,
                "schedule": schedule_name,
                "boundaries": cuts,
                "verdicts": [v.as_dict() for v in verdicts],
                "violations": [v.as_dict() for v in violations],
                "trusted": not violations,
            })
    return records


def run_gradient_matrix(model, batch: TelemetryBatch, ref_grads: dict,
                        cfg: AuditConfig) -> list[dict]:
    """批大小 x 微批次 x 窗口切分矩阵上的梯度 r2 审计。"""
    records = []
    schedules = _schedules(cfg, batch.max_steps, cfg.seed)
    for batch_size in cfg.batch_sizes:
        for micro in cfg.microbatches:
            for schedule_name, cuts in schedules.items():
                micro_rows = min(micro, batch_size)
                merged = {name: torch.zeros_like(grad)
                          for name, grad in ref_grads.items()}
                total_valid = max(batch.valid_step_count(), 1)
                for group in _row_groups(batch.batch_size, batch_size):
                    sub = _sub_batch(batch, group)
                    sub_grads = windowed_gradients(model, sub, cuts, micro_rows)
                    weight = sub.valid_step_count() / total_valid
                    for name in merged:
                        merged[name] += sub_grads[name] * weight
                violations = evaluate_gradients(merged, ref_grads, batch, cuts, cfg)
                rel_max = max(
                    tensor_relative_error(merged[name], ref_grads[name])
                    for name in ref_grads
                )
                records.append({
                    "batch_size": batch_size,
                    "microbatch_rows": micro_rows,
                    "schedule": schedule_name,
                    "boundaries": cuts,
                    "max_relative_error": rel_max,
                    "violations": [v.as_dict() for v in violations],
                    "trusted": not violations,
                })
    return records


def check_order_invariance(model, batch: TelemetryBatch, ref_preds: torch.Tensor,
                           cfg: AuditConfig) -> dict:
    """同一序列在批内次序改变后，自身偏差结论必须一致（业务要求 2）。"""
    perm = torch.randperm(batch.batch_size,
                          generator=torch.Generator().manual_seed(cfg.seed + 1)).tolist()
    shuffled = batch.permute(perm)
    shuffled_ref = ref_preds.index_select(0, torch.as_tensor(perm))
    cuts = window_schedule(batch.max_steps, cfg.window_sizes[1])
    run_a = windowed_forward(model, batch, cuts, snapshots=False)
    run_b = windowed_forward(model, shuffled, cuts, snapshots=False)
    verdicts_a, _ = evaluate_outputs(run_a.preds, ref_preds, batch, cuts, cfg)
    verdicts_b, _ = evaluate_outputs(run_b.preds, shuffled_ref, shuffled, cuts, cfg)
    map_b = {v.seq_id: v for v in verdicts_b}
    mismatches = []
    for verdict in verdicts_a:
        other = map_b[verdict.seq_id]
        if verdict.trusted != other.trusted:
            mismatches.append(verdict.seq_id)
    # 数值层面：映射回原次序后逐位置输出应完全一致
    inverse = [0] * len(perm)
    for new_pos, old_pos in enumerate(perm):
        inverse[old_pos] = new_pos
    remapped = run_b.preds.index_select(0, torch.as_tensor(inverse))
    # CPU 矩阵乘归约顺序随批次布局变化，允许浮点舍入级差异，但须远小于 r1
    order_diff = (remapped - run_a.preds).abs().where(
        batch.valid, torch.zeros_like(run_a.preds))
    max_order_diff = float(order_diff.max().item())
    equivalent = max_order_diff <= cfg.r1_abs_tol
    return {
        "permutation": perm,
        "equivalent_within_r1": equivalent,
        "max_abs_diff_after_inverse_permute": max_order_diff,
        "bitwise_equal_after_inverse_permute": torch.equal(remapped, run_a.preds),
        "verdict_mismatches": mismatches,
        "trusted": equivalent and not mismatches,
    }


def check_neighbor_isolation(model, batch: TelemetryBatch, ref_preds: torch.Tensor,
                             cfg: AuditConfig) -> dict:
    """空/高缺测边界序列不得影响同批相邻序列的输出（业务要求 3）。"""
    cuts = window_schedule(batch.max_steps, cfg.window_sizes[0])
    anchor_rows = [i for i, length in enumerate(batch.lengths.tolist()) if length >= 20]
    edge_rows = [i for i, length in enumerate(batch.lengths.tolist()) if length <= 1]
    full_run = windowed_forward(model, batch, cuts, snapshots=False)
    details = []
    trusted = True
    for anchor in anchor_rows:
        for edge in edge_rows:
            order = sorted({edge, anchor})
            mini = batch.permute(order)
            mini_run = windowed_forward(model, mini, cuts, snapshots=False)
            local_row = order.index(anchor)
            diff = (mini_run.preds[local_row] - full_run.preds[anchor]).abs()
            diff = diff.where(batch.valid[anchor], torch.zeros_like(diff))
            max_diff = float(diff.max().item())
            ref_diff = (mini_run.preds[local_row] - ref_preds[anchor]).abs()
            ref_diff = ref_diff.where(batch.valid[anchor], torch.zeros_like(ref_diff))
            max_vs_ref = float(ref_diff.max().item())
            ok = max_diff <= cfg.r1_abs_tol and max_vs_ref <= cfg.r1_abs_tol
            trusted = trusted and ok
            details.append({
                "anchor_seq": batch.seq_ids[anchor],
                "edge_seq": batch.seq_ids[edge],
                "max_abs_diff_vs_full_batch": max_diff,
                "max_abs_diff_vs_reference": max_vs_ref,
                "tolerance": cfg.r1_abs_tol,
                "trusted": ok,
            })
    return {"details": details, "trusted": trusted}


def check_snapshots(model, batch: TelemetryBatch, ref_preds: torch.Tensor,
                    cfg: AuditConfig, artifact_dir: str) -> dict:
    """快照稳定性、与独立参考一致性、快照恢复续推偏差（业务要求 6）。"""
    import os

    cut = min(64, batch.max_steps // 2)
    cuts = window_schedule(cut, cfg.window_sizes[0])
    if not cuts or cuts[-1] != cut:
        cuts = [cut]
    run_first = windowed_forward(model, batch, cuts, snapshots=True)
    run_second = windowed_forward(model, batch, cuts, snapshots=True)
    snap_a = take_snapshot(model, batch, cut, run_first.snapshots[cut])
    snap_b = take_snapshot(model, batch, cut, run_second.snapshots[cut])
    stable = snapshots_elementwise_stable(snap_a, snap_b)

    # 与独立全序列路径在同一切点的 carry 比对。
    # 分段调用 GRU 与整段调用存在 1e-16 级浮点归约差异，按 r1 容差判定；
    # 同一条分段路径重复取得的快照仍要求逐元素稳定（见 repeat_fingerprint_equal）。
    ref_carry = prefix_carry_reference(model, batch, cut)
    carry_diff = float((snap_a.carry - ref_carry).abs().max().item())
    carry_match = carry_diff <= cfg.r1_abs_tol

    # 由快照恢复后续推演，与全序列参考逐位置比对
    resumed = resume_from_snapshot(model, batch, cut, snap_a.carry)
    later_valid = batch.valid.clone()
    later_valid[:, :cut] = False
    if later_valid.any():
        resume_err = (resumed - ref_preds).abs().where(
            later_valid, torch.zeros_like(ref_preds))
        resume_max = float(resume_err.max().item())
    else:
        resume_max = 0.0
    resume_ok = resume_max <= cfg.snapshot_abs_tol

    # 落盘并重新加载，验证凭据可作为后续批次起点持久化传递
    os.makedirs(artifact_dir, exist_ok=True)
    path = os.path.join(artifact_dir, f"snapshot_cut{cut}.pt")
    save_snapshot(snap_a, path)
    reloaded = load_snapshot(path)
    reload_ok = (
        reloaded.carry_fingerprint == snap_a.carry_fingerprint
        and torch.equal(reloaded.carry, snap_a.carry)
        and reloaded.input_fingerprint == snap_a.input_fingerprint
    )

    return {
        "cut": cut,
        "snapshot_file": path,
        "metadata": snap_a.as_metadata(),
        "repeat_fingerprint_equal": stable,
        "carry_matches_full_sequence_reference": carry_match,
        "carry_max_abs_diff_vs_reference": carry_diff,
        "resume_max_abs_error": resume_max,
        "resume_tolerance": cfg.snapshot_abs_tol,
        "reload_stable": reload_ok,
        "trusted": bool(stable and carry_match and resume_ok and reload_ok),
    }


def run_full_audit(cfg: AuditConfig, artifact_dir: str = "artifacts/audit") -> dict:
    """执行完整对齐审计并返回可直接落盘的结构化结论。"""
    configure_threads(cfg.torch_threads)
    torch.manual_seed(cfg.seed)
    reference = load_reference(cfg, scale=1)
    batch = reference["batch"]
    ref_preds = reference["preds"]
    ref_grads = reference["grads"]
    model = build_model(cfg)
    assert fingerprint_model(model) == reference["metadata"]["model_fingerprint"]

    output_records = run_output_matrix(model, batch, ref_preds, cfg)
    gradient_records = run_gradient_matrix(model, batch, ref_grads, cfg)
    order_check = check_order_invariance(model, batch, ref_preds, cfg)
    isolation_check = check_neighbor_isolation(model, batch, ref_preds, cfg)
    snapshot_check = check_snapshots(model, batch, ref_preds, cfg, artifact_dir)

    # 反向验证：注入窗口 carry 丢失故障，审计必须捕获边界台阶
    fault_records = run_output_matrix(
        model, batch, ref_preds, cfg, corrupt=True)
    fault_detected = any(not record["trusted"] for record in fault_records)

    all_violations = [
        violation
        for record in output_records + gradient_records
        for violation in record["violations"]
    ]
    alignment_ok = (
        all(record["trusted"] for record in output_records)
        and all(record["trusted"] for record in gradient_records)
        and order_check["trusted"]
        and isolation_check["trusted"]
        and snapshot_check["trusted"]
    )

    # 3 倍规模复核：r1/r2 不放宽
    scaled = load_reference(cfg, scale=3)
    scaled_model = build_model(cfg)
    scaled_output = run_output_matrix(
        scaled_model, scaled["batch"], scaled["preds"], cfg)
    scaled_gradient = run_gradient_matrix(
        scaled_model, scaled["batch"], scaled["grads"], cfg)
    scale_alignment_ok = (
        all(record["trusted"] for record in scaled_output)
        and all(record["trusted"] for record in scaled_gradient)
    )

    return {
        "config": asdict(cfg),
        "reference_metadata": reference["metadata"],
        "model_fingerprint": fingerprint_model(model),
        "base_scale": {
            "output_matrix": output_records,
            "gradient_matrix": gradient_records,
            "order_invariance": order_check,
            "neighbor_isolation": isolation_check,
            "snapshot": snapshot_check,
            "alignment_ok": alignment_ok,
        },
        "fault_injection": {
            "detected_boundary_misalignment": fault_detected,
            "violation_count": sum(
                len(record["violations"]) for record in fault_records),
            "sample_violations": [
                violation
                for record in fault_records
                for violation in record["violations"]
            ][:8],
        },
        "scaled_x3": {
            "coverage": scaled["metadata"]["coverage"],
            "alignment_ok": scale_alignment_ok,
            "output_trusted_configs": sum(
                1 for record in scaled_output if record["trusted"]),
            "output_total_configs": len(scaled_output),
            "gradient_trusted_configs": sum(
                1 for record in scaled_gradient if record["trusted"]),
            "gradient_total_configs": len(scaled_gradient),
            "limits_relaxed": False,
        },
        "violations": all_violations,
        "overall_ok": alignment_ok and scale_alignment_ok,
    }
