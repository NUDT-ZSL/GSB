"""端到端对照实验：分块稀疏注意力 vs 全注意力基线。

两种模式使用：
  * 同一份固定种子生成的报告/窗口数据；
  * 同一样本打乱顺序（``order_seed``）；
  * 同一模型初始化（``ModelConfig.seed``，仅注意力模式不同）；
输出可复现配置、逐轮指标、显存明细、检查点与可读权衡报告。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

import numpy as np

from .data.reports import WindowBuildDiagnostic, build_reports, build_window_dataset
from .model.layers import DefectExtractor, ModelConfig
from .training.metrics import pr_f1
from .training.optim import fixed_order
from .training.trainer import Trainer, fit_budget
from .utils.errors import E_EMPTY_LABELS, fail


@dataclass
class ExperimentConfig:
    seed: int = 2026
    order_seed: int = 77
    n_train_reports: int = 40
    n_val_reports: int = 16
    window_len: int = 48
    stride: int = 20
    max_tokens: int = 4096
    d_model: int = 32
    d_hidden: int = 64
    n_layers: int = 2
    block_size: int = 8
    window_blocks: int = 1
    global_token_ratio: float = 1 / 48
    epochs: int = 30
    lr: float = 0.01
    memory_budget_bytes: int = 4_000_000
    initial_batch_size: int = 8
    output_dir: str = "outputs"


def _prepare_data(cfg: ExperimentConfig):
    train_reports = build_reports(cfg.n_train_reports, seed=cfg.seed)
    val_reports = build_reports(
        cfg.n_val_reports, seed=cfg.seed + 10_000, min_paras=6, max_paras=12
    )
    train_windows = build_window_dataset(
        train_reports, cfg.window_len, cfg.stride, cfg.max_tokens
    )
    diag_train = WindowBuildDiagnostic.last_no_defect_windows
    val_windows = build_window_dataset(
        val_reports, cfg.window_len, cfg.stride, cfg.max_tokens
    )
    diag_val = WindowBuildDiagnostic.last_no_defect_windows
    if not any(len(w.event_keys) for w in val_windows):
        raise fail(E_EMPTY_LABELS, "验证集事件为空，拒绝产出 F1")
    return train_windows, val_windows, {
        "no_defect_windows_train": diag_train,
        "no_defect_windows_val": diag_val,
        "n_train_windows": len(train_windows),
        "n_val_windows": len(val_windows),
    }


def run_mode(mode: str, cfg: ExperimentConfig, train_windows, val_windows,
             order: np.ndarray) -> dict:
    model_cfg = ModelConfig(
        d_model=cfg.d_model,
        d_hidden=cfg.d_hidden,
        n_layers=cfg.n_layers,
        mode=mode,
        block_size=cfg.block_size,
        window_blocks=cfg.window_blocks,
        seed=cfg.seed,
    )
    model = DefectExtractor(model_cfg)
    trainer = Trainer(
        model,
        lr=cfg.lr,
        memory_budget_bytes=cfg.memory_budget_bytes,
        initial_batch_size=cfg.initial_batch_size,
    )
    bs, estimated = fit_budget(
        model, train_windows, cfg.window_len,
        cfg.memory_budget_bytes, cfg.initial_batch_size,
    )
    history = []
    for epoch in range(cfg.epochs):
        train_loss = trainer.train_epoch(train_windows, order, cfg.window_len)
        metrics = trainer.evaluate(val_windows)
        history.append({
            "epoch": epoch + 1,
            "train_loss": train_loss,
            "val_precision": metrics["precision"],
            "val_recall": metrics["recall"],
            "val_f1": metrics["f1"],
        })

    final_metrics = trainer.evaluate(val_windows)
    peak = trainer.peak_memory_bytes()
    result = {
        "mode": mode,
        "micro_batch_size": bs,
        "estimated_batch_bytes": estimated,
        "loss_curve": trainer.loss_curve,
        "history": history,
        "final_metrics": final_metrics,
        "layer_memory": trainer.layer_memory_report(),
        "peak_memory_bytes": peak,
    }
    ckpt_path = os.path.join(cfg.output_dir, f"checkpoint_{mode}.npz")
    np.savez(ckpt_path, **{k: np.asarray(v) for k, v in model.state_dict().items()
                           if k != "config"}, config=json.dumps(model_cfg.__dict__))
    result["checkpoint"] = ckpt_path
    return result


def _tradeoff_report(sparse: dict, full: dict, cfg: ExperimentConfig,
                     data_diag: dict) -> str:
    mem_save = full["peak_memory_bytes"] - sparse["peak_memory_bytes"]
    mem_save_ratio = mem_save / full["peak_memory_bytes"]
    f1_loss = full["final_metrics"]["f1"] - sparse["final_metrics"]["f1"]
    lines = [
        "船体缺陷事件抽取：分块稀疏注意力 vs 全注意力 权衡报告",
        "=" * 60,
        f"随机种子 seed={cfg.seed}，数据顺序种子 order_seed={cfg.order_seed}",
        f"分块大小 block_size={cfg.block_size}，窗口块数 window_blocks="
        f"{cfg.window_blocks}，全局令牌比例={cfg.global_token_ratio:.4f}",
        f"显存预算={cfg.memory_budget_bytes} 字节，"
        f"稀疏 micro_batch={sparse['micro_batch_size']}，"
        f"全注意力 micro_batch={full['micro_batch_size']}",
        f"训练/验证窗口数={data_diag['n_train_windows']}/"
        f"{data_diag['n_val_windows']}，"
        f"无缺陷窗口(训练/验证)="
        f"{data_diag['no_defect_windows_train']}/"
        f"{data_diag['no_defect_windows_val']}",
        "-" * 60,
        f"验证 F1：稀疏={sparse['final_metrics']['f1']:.4f} "
        f"全注意力={full['final_metrics']['f1']:.4f} "
        f"质量损失={f1_loss:+.4f}",
        f"精确率/召回率（稀疏）：{sparse['final_metrics']['precision']:.4f}/"
        f"{sparse['final_metrics']['recall']:.4f}",
        f"精确率/召回率（全注意力）：{full['final_metrics']['precision']:.4f}/"
        f"{full['final_metrics']['recall']:.4f}",
        f"各层显存峰值总和：稀疏={sparse['peak_memory_bytes']} B，"
        f"全注意力={full['peak_memory_bytes']} B",
        f"显存节省={mem_save} B（{mem_save_ratio * 100:.2f}%）",
        "-" * 60,
        "各层显存明细（峰值字节，前向/反向/保存张量）：",
    ]
    for s_layer, f_layer in zip(sparse["layer_memory"], full["layer_memory"]):
        lines.append(
            f"  {s_layer['layer']}: 稀疏 fwd={s_layer['forward_peak_bytes']} "
            f"bwd={s_layer['backward_peak_bytes']} "
            f"saved={s_layer['saved_tensors_peak_bytes']} | "
            f"全注意力 fwd={f_layer['forward_peak_bytes']} "
            f"bwd={f_layer['backward_peak_bytes']} "
            f"saved={f_layer['saved_tensors_peak_bytes']}"
        )
    lines.append("-" * 60)
    lines.append("逐轮 F1：")
    for hs, hf in zip(sparse["history"], full["history"]):
        lines.append(
            f"  epoch {hs['epoch']:02d}: 稀疏损失={hs['train_loss']:.4f} "
            f"F1={hs['val_f1']:.4f} | 全注意力损失={hf['train_loss']:.4f} "
            f"F1={hf['val_f1']:.4f}"
        )
    return "\n".join(lines) + "\n"


def run_experiment(cfg: ExperimentConfig | None = None) -> dict:
    cfg = cfg or ExperimentConfig()
    os.makedirs(cfg.output_dir, exist_ok=True)
    train_windows, val_windows, data_diag = _prepare_data(cfg)
    order = fixed_order(len(train_windows), cfg.order_seed)

    sparse_result = run_mode("sparse", cfg, train_windows, val_windows, order)
    full_result = run_mode("full", cfg, train_windows, val_windows, order)

    config_path = os.path.join(cfg.output_dir, "config.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(asdict(cfg), f, ensure_ascii=False, indent=2)

    metrics_path = os.path.join(cfg.output_dir, "metrics.json")
    payload = {
        "config": asdict(cfg),
        "data_diagnostic": data_diag,
        "sparse": {k: v for k, v in sparse_result.items()
                   if k not in ("layer_memory",)},
        "full": {k: v for k, v in full_result.items()
                 if k not in ("layer_memory",)},
        "layer_memory": {
            "sparse": sparse_result["layer_memory"],
            "full": full_result["layer_memory"],
        },
    }
    with open(metrics_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    curve_path = os.path.join(cfg.output_dir, "loss_curve.csv")
    with open(curve_path, "w", encoding="utf-8") as f:
        f.write("epoch,sparse_loss,sparse_f1,full_loss,full_f1\n")
        for hs, hf in zip(sparse_result["history"], full_result["history"]):
            f.write(
                f"{hs['epoch']},{hs['train_loss']:.6f},{hs['val_f1']:.6f},"
                f"{hf['train_loss']:.6f},{hf['val_f1']:.6f}\n"
            )

    report = _tradeoff_report(sparse_result, full_result, cfg, data_diag)
    report_path = os.path.join(cfg.output_dir, "tradeoff_report.txt")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)
    return {
        "config_path": config_path,
        "metrics_path": metrics_path,
        "curve_path": curve_path,
        "report_path": report_path,
        "sparse": sparse_result,
        "full": full_result,
    }
