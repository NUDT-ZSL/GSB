"""训练引擎：微批次前向反向、梯度累积、尾批次处理、裁剪与更新账目。

两种运行模式共享同一批次顺序文件与初始化快照：
- accum     ：按调度配置的微批次大小与累积步数运行（业务要求 2、3、4）；
- reference ：累积步数为 1、批大小等于累积后有效批量（业务要求 5）。
"""

import json

import numpy as np

from . import model, optim
from .common import E_GRAD, OUTPUT_DIR, write_json


def _flat_order(batch_order):
    order = []
    for epoch in batch_order["epochs"]:
        order.extend(epoch["order"])
    return order


def _group(seq, size):
    return [seq[i:i + size] for i in range(0, len(seq), size)]


def run_training(mode, schedule, out_dir, fault_inject=None):
    """执行一次完整训练，返回结果字典；非有限梯度时返回 E_GRAD。

    fault_inject: 可选回调 (update_step, grads) -> grads，仅用于自检，
    在梯度归一化之后、有限性检查之前调用。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    blocks_by_id = {b["block_id"]: b for b in _load_blocks()}
    batch_order = _load_batch_order()
    params, _ = model.load_snapshot(OUTPUT_DIR / "init_snapshot.npz")
    params = {k: v.copy() for k, v in params.items()}

    if mode == "accum":
        micro_size = int(schedule["micro_batch_size"])
        accum_steps = int(schedule["accum_steps"])
    elif mode == "reference":
        micro_size = int(schedule["micro_batch_size"]) * int(schedule["accum_steps"])
        accum_steps = 1
    else:
        raise ValueError(f"未知运行模式: {mode}")

    order = _flat_order(batch_order)
    micro_batches = _group(order, micro_size)
    windows = _group(list(range(len(micro_batches))), accum_steps)
    n_updates = len(windows)

    total_steps_cfg = schedule["lr_schedule"]["total_steps"] or n_updates
    opt_cfg = schedule["optimizer"]
    optimizer = optim.SgdMomentum(params, opt_cfg["momentum"])
    max_norm = float(opt_cfg["max_grad_norm"])

    ledger, micro_records = [], []
    trajectory = {f"init.{name}": params[name].copy() for name in model.PARAM_NAMES}
    update_losses = []

    for update_step, window in enumerate(windows):
        accum = {name: np.zeros_like(params[name]) for name in model.PARAM_NAMES}
        window_loss_sum = 0.0
        window_tokens = 0
        window_samples = 0
        n_padded = 0

        for slot in range(accum_steps):
            if slot < len(window):
                micro_id = window[slot]
                batch = [blocks_by_id[i] for i in micro_batches[micro_id]]
                loss_sum, n_valid, cache = model.forward(params, batch)
                grads = model.backward(params, cache)
                for name in model.PARAM_NAMES:
                    accum[name] += grads[name]
                window_loss_sum += loss_sum
                window_tokens += n_valid
                window_samples += len(batch)
                micro_records.append({
                    "micro_id": micro_id,
                    "update_step": update_step,
                    "n_samples": len(batch),
                    "n_valid_tokens": n_valid,
                    "loss": loss_sum / n_valid if n_valid else 0.0,
                    "empty": False,
                })
            else:
                # 尾批次补齐空批次：零贡献，不触碰梯度缓冲（业务要求 4）。
                n_padded += 1
                micro_records.append({
                    "micro_id": None,
                    "update_step": update_step,
                    "n_samples": 0,
                    "n_valid_tokens": 0,
                    "loss": 0.0,
                    "empty": True,
                })

        # 按累积期间的有效 token 总数重新归一化梯度（业务要求 3）。
        if window_tokens > 0:
            for name in model.PARAM_NAMES:
                accum[name] /= window_tokens

        if fault_inject is not None:
            accum = fault_inject(update_step, accum)

        # 有限性检查先于任何参数/优化器状态写入，避免半更新状态（业务要求 6）。
        bad = optim.first_non_finite(accum)
        if bad is not None:
            error = {"status": "E_GRAD", "param": bad, "update_step": update_step}
            write_json(out_dir / "error.json", error)
            return {"code": E_GRAD, **error}

        clipped, pre_norm, post_norm, was_clipped = optim.clip_grads(accum, max_norm)
        lr = optim.lr_at_step(schedule["lr_schedule"], float(opt_cfg["base_lr"]),
                              update_step, total_steps_cfg)
        params = optimizer.step(params, clipped, lr)

        accum_loss = window_loss_sum / window_tokens if window_tokens else 0.0
        update_losses.append(accum_loss)
        ledger.append({
            "update_step": update_step,
            "micro_range": [window[0], window[-1]],
            "n_micro_actual": len(window),
            "n_micro_padded": n_padded,
            "n_samples": window_samples,
            "n_valid_tokens": window_tokens,
            "accum_loss": accum_loss,
            "grad_norm_pre_clip": pre_norm,
            "grad_norm_post_clip": post_norm,
            "clipped": was_clipped,
            "lr": lr,
        })
        for name in model.PARAM_NAMES:
            trajectory[f"step_{update_step:04d}.{name}"] = params[name].copy()

    np.savez(out_dir / "param_trajectory.npz",
             **{k: np.asarray(v) for k, v in trajectory.items()})
    write_json(out_dir / "ledger.json", {
        "mode": mode,
        "micro_batch_size": micro_size,
        "accum_steps": accum_steps,
        "n_updates": n_updates,
        "entries": ledger,
    })
    write_json(out_dir / "micro_losses.json", {"records": micro_records})
    write_json(out_dir / "update_losses.json", {"losses": update_losses})
    return {"code": 0, "status": "OK", "n_updates": n_updates,
            "final_loss": update_losses[-1]}


def _load_blocks():
    from .samples import load_blocks
    return load_blocks(OUTPUT_DIR / "blocks.json")


def _load_batch_order():
    from .common import read_json
    return read_json(OUTPUT_DIR / "batch_order.json")
