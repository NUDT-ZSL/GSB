"""混合语料蒸馏训练器。

要点：
  - 领域/通用样本按配比精确落位：n_domain(step) 用分数（Fraction）精确计算，
    余数按 Bresenham 式进位规则分配到具体步，完全可复现；
  - 每步记录实际配比，训练记录可还原步级构成；
  - 每轮结束写检查点（带格式版本号），支持断点续训；
    所有随机性由 (seed, epoch, step) 确定性派生，续训与不间断训练逐轮损失一致。
"""

import json
import math
import os
from dataclasses import dataclass, field, asdict
from fractions import Fraction

import numpy as np

from .alignment import align_teacher_distribution
from .distill import (clip_grad_norm, kl_loss_and_grad, soften_teacher,
                      validate_lr, validate_temperature)
from .errors import BizError, E_CKPT_MISSING, E_CKPT_VERSION, E_RATIO_INVALID
from .models import load_model, logits_all

CHECKPOINT_VERSION = 2
TRAIN_LOG_VERSION = 2


@dataclass
class TrainConfig:
    run_id: str
    seed: int = 42
    temperatures: list = field(default_factory=lambda: [2.0])  # 温度方案：按轮循环
    ratio: float = 0.5          # 领域样本占比
    batch_size: int = 16
    epochs: int = 3
    lr: float = 0.1
    max_grad_norm: float = 5.0

    def validate(self):
        if not self.temperatures:
            raise BizError(E_RATIO_INVALID, "温度方案不能为空")
        for t in self.temperatures:
            validate_temperature(t)
        r = float(self.ratio)
        if not math.isfinite(r) or r < 0.0 or r > 1.0:
            raise BizError(E_RATIO_INVALID, f"配比必须在 [0,1]，收到 {self.ratio!r}")
        if int(self.batch_size) < 1:
            raise BizError(E_RATIO_INVALID, f"批大小必须为正整数，收到 {self.batch_size!r}")
        if int(self.epochs) < 1:
            raise BizError(E_RATIO_INVALID, f"轮数必须为正整数，收到 {self.epochs!r}")
        validate_lr(self.lr)
        if not math.isfinite(self.max_grad_norm) or self.max_grad_norm <= 0:
            raise BizError(E_RATIO_INVALID, f"梯度裁剪阈值必须为正有限数，收到 {self.max_grad_norm!r}")

    def temperature_at(self, epoch: int) -> float:
        return float(self.temperatures[epoch % len(self.temperatures)])


def domain_count_at_step(global_step: int, batch_size: int, ratio: float) -> int:
    """第 global_step 步的领域样本数。

    用分数精确累计 floor((step+1)*B*r) - floor(step*B*r)，
    余数按确定位置进位，跨步合计严格等于 B*r 的累计值，可复现。
    """
    r = Fraction(str(ratio))
    b = int(batch_size)
    return (int((global_step + 1) * b * r) // 1
            - int(global_step * b * r) // 1)


def _epoch_shuffle(seed: int, epoch: int, n: int) -> np.ndarray:
    rng = np.random.default_rng((seed, epoch))
    return rng.permutation(n)


def _sample_loss_grad(model, seq, teacher_logits, mapping, temperature):
    """单序列：返回 (loss_sum, n_valid, n_masked, grad_emb, grad_w)。"""
    emb, w_out = model["emb"], model["w_out"]
    grad_emb = np.zeros_like(emb)
    grad_w = np.zeros_like(w_out)
    s2t = mapping["student_to_teacher"]
    loss_sum, n_valid, n_masked = 0.0, 0, 0

    for sid in seq:
        tid = s2t.get(str(int(sid)))
        if tid is None:
            n_masked += 1  # 学生独有词：教师无目标，掩蔽该位置
            continue
        t_probs = soften_teacher(teacher_logits[int(tid)], temperature)
        aligned, _ = align_teacher_distribution(t_probs, mapping)
        if not np.any(aligned):
            n_masked += 1
            continue
        z_row = emb[int(sid)] @ w_out
        loss, grad_row = kl_loss_and_grad(z_row, aligned, temperature)
        loss_sum += loss
        n_valid += 1
        grad_emb[int(sid)] += grad_row @ w_out.T
        grad_w += np.outer(emb[int(sid)], grad_row)

    return loss_sum, n_valid, n_masked, grad_emb, grad_w


def _latest_checkpoint(run_dir: str):
    ckpt_dir = os.path.join(run_dir, "checkpoints")
    if not os.path.isdir(ckpt_dir):
        return None
    metas = [f for f in os.listdir(ckpt_dir) if f.startswith("ckpt_epoch") and f.endswith(".json")]
    if not metas:
        return None
    latest = max(metas, key=lambda f: int(f[len("ckpt_epoch"):-len(".json")]))
    epoch = int(latest[len("ckpt_epoch"):-len(".json")])
    with open(os.path.join(ckpt_dir, latest), "r", encoding="utf-8") as f:
        meta = json.load(f)
    return epoch, meta, os.path.join(ckpt_dir, f"ckpt_epoch{epoch}.npz")


def _save_checkpoint(run_dir: str, epoch: int, global_step: int,
                     model: dict, config: TrainConfig) -> None:
    ckpt_dir = os.path.join(run_dir, "checkpoints")
    os.makedirs(ckpt_dir, exist_ok=True)
    np.savez(os.path.join(ckpt_dir, f"ckpt_epoch{epoch}.npz"),
             emb=model["emb"], w_out=model["w_out"])
    meta = {
        "checkpoint_version": CHECKPOINT_VERSION,
        "epoch": epoch,
        "global_step": global_step,
        "config": asdict(config),
    }
    with open(os.path.join(ckpt_dir, f"ckpt_epoch{epoch}.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def load_checkpoint(run_dir: str):
    """加载最近检查点；版本不匹配时抛出 E_CKPT_VERSION。"""
    found = _latest_checkpoint(run_dir)
    if found is None:
        raise BizError(E_CKPT_MISSING, f"运行目录 {run_dir} 下无可用检查点")
    epoch, meta, npz_path = found
    if meta.get("checkpoint_version") != CHECKPOINT_VERSION:
        raise BizError(
            E_CKPT_VERSION,
            f"检查点版本不兼容: 文件版本 {meta.get('checkpoint_version')}，"
            f"当前支持 {CHECKPOINT_VERSION}，已拒绝加载以防索引错位",
        )
    data = np.load(npz_path)
    model = {"emb": data["emb"].astype(np.float64), "w_out": data["w_out"].astype(np.float64)}
    return epoch, meta, model


def train(config: TrainConfig, run_dir: str, vocabs: dict, mapping: dict,
          corpus: dict, teacher: dict, student_init: dict,
          resume: bool = False, target_epochs: int = None) -> dict:
    """执行（或续训）蒸馏训练，返回训练记录并落盘 train_log.json。"""
    config.validate()
    os.makedirs(run_dir, exist_ok=True)

    teacher_logits = logits_all(teacher)
    start_epoch = 0
    step_records = []

    if resume:
        ckpt_epoch, meta, model = load_checkpoint(run_dir)
        stored = meta["config"]
        # 续训沿用检查点内的训练方案，保证与不间断训练一致
        config.temperatures = list(stored["temperatures"])
        config.ratio = stored["ratio"]
        config.batch_size = stored["batch_size"]
        config.lr = stored["lr"]
        config.max_grad_norm = stored["max_grad_norm"]
        config.seed = stored["seed"]
        start_epoch = ckpt_epoch + 1
        log_path = os.path.join(run_dir, "train_log.json")
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8") as f:
                step_records = json.load(f)["steps"]
    else:
        model = {"emb": student_init["emb"].copy(), "w_out": student_init["w_out"].copy()}

    total_epochs = int(target_epochs) if target_epochs else config.epochs
    if total_epochs <= start_epoch:
        raise BizError(E_CKPT_MISSING,
                       f"目标轮数 {total_epochs} 不大于已完成轮数 {start_epoch}，无需训练")

    domain_pool = corpus["domain_train"]
    general_pool = corpus["general_train"]
    steps_per_epoch = math.ceil((len(domain_pool) + len(general_pool)) / config.batch_size)

    for epoch in range(start_epoch, total_epochs):
        temperature = config.temperature_at(epoch)
        dom_order = _epoch_shuffle(config.seed, epoch, len(domain_pool))
        gen_order = _epoch_shuffle(config.seed, epoch, len(general_pool))

        for step_in_epoch in range(steps_per_epoch):
            global_step = epoch * steps_per_epoch + step_in_epoch
            n_domain = domain_count_at_step(global_step, config.batch_size, config.ratio)
            n_general = config.batch_size - n_domain

            dom_idx = [dom_order[(step_in_epoch * config.batch_size + k) % len(domain_pool)]
                       for k in range(n_domain)]
            gen_idx = [gen_order[(step_in_epoch * config.batch_size + k) % len(general_pool)]
                       for k in range(n_general)]

            grad_emb = np.zeros_like(model["emb"])
            grad_w = np.zeros_like(model["w_out"])
            loss_sum, n_valid, n_masked = 0.0, 0, 0
            loss_dom_sum, n_dom_valid = 0.0, 0
            loss_gen_sum, n_gen_valid = 0.0, 0

            for seq, is_domain in (
                [(domain_pool[i], True) for i in dom_idx]
                + [(general_pool[i], False) for i in gen_idx]
            ):
                ls, nv, nm, ge, gw = _sample_loss_grad(
                    model, seq, teacher_logits, mapping, temperature)
                grad_emb += ge
                grad_w += gw
                loss_sum += ls
                n_valid += nv
                n_masked += nm
                if is_domain:
                    loss_dom_sum += ls
                    n_dom_valid += nv
                else:
                    loss_gen_sum += ls
                    n_gen_valid += nv

            if n_valid > 0:
                grad_emb /= n_valid
                grad_w /= n_valid
            (grad_emb, grad_w), grad_norm = clip_grad_norm(
                [grad_emb, grad_w], config.max_grad_norm)

            model["emb"] -= config.lr * grad_emb
            model["w_out"] -= config.lr * grad_w

            step_records.append({
                "epoch": epoch,
                "step_in_epoch": step_in_epoch,
                "global_step": global_step,
                "loss": loss_sum / n_valid if n_valid else None,
                "loss_domain": loss_dom_sum / n_dom_valid if n_dom_valid else None,
                "loss_general": loss_gen_sum / n_gen_valid if n_gen_valid else None,
                "temperature": temperature,
                "lr": config.lr,
                "n_domain": n_domain,
                "n_general": n_general,
                "actual_ratio": n_domain / config.batch_size,
                "grad_norm": grad_norm,
                "masked_positions": n_masked,
            })

        _save_checkpoint(run_dir, epoch, (epoch + 1) * steps_per_epoch - 1, model, config)

    epoch_records = []
    for epoch in range(total_epochs):
        losses = [s["loss"] for s in step_records
                  if s["epoch"] == epoch and s["loss"] is not None]
        epoch_records.append({
            "epoch": epoch,
            "loss_mean": float(np.mean(losses)) if losses else None,
            "temperature": config.temperature_at(epoch),
            "n_steps": len(losses),
        })

    log = {
        "train_log_version": TRAIN_LOG_VERSION,
        "checkpoint_version": CHECKPOINT_VERSION,
        "config": asdict(config),
        "steps_per_epoch": steps_per_epoch,
        "epochs": epoch_records,
        "steps": step_records,
    }
    with open(os.path.join(run_dir, "train_log.json"), "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)

    np.savez(os.path.join(run_dir, "student_final.npz"),
             emb=model["emb"], w_out=model["w_out"])
    return log
