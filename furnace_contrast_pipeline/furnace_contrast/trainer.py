from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .checkpoint import save_checkpoint
from .config import Config
from .losses import contrastive_pair_loss, select_hard_negative_weights
from .model import AdamOptimizer, backward_encoder, clip_gradients, forward_encoder, initialize_parameters
from .io_utils import write_csv, write_json


HISTORY_FIELDS = [
    "epoch",
    "loss_total",
    "loss_before_reweight",
    "loss_after_reweight",
    "loss_reweight_delta",
    "loss_positive",
    "loss_negative_before_reweight",
    "loss_negative_after_reweight",
    "positive_mean_similarity",
    "negative_mean_similarity",
    "gradient_norm",
    "train_fragments",
    "positive_pairs",
    "negative_pairs",
    "cross_kiln_negative_pairs",
    "cross_kiln_negative_ratio",
    "same_kiln_negative_pairs",
    "hard_pair_total",
    "hard_same_kiln_diff_defect",
    "hard_cross_kiln_same_defect",
    "hard_cross_kiln_same_defect_soft",
    "hard_cross_kiln_same_defect_suppressed",
    "hard_cross_kiln_diff_defect",
    "hard_cross_kiln_same_normal",
    "hard_mean_sim_same_kiln_diff_defect",
    "hard_mean_sim_cross_kiln_same_defect",
]


def flatten_history_row(row: dict[str, Any]) -> dict[str, Any]:
    hard = row.get("hard_negative", {})
    counts = row.get("pair_counts", {})
    flat = {field: row.get(field, "") for field in HISTORY_FIELDS if field not in {
        "train_fragments",
        "positive_pairs",
        "negative_pairs",
        "cross_kiln_negative_pairs",
        "cross_kiln_negative_ratio",
        "same_kiln_negative_pairs",
    }}
    flat["epoch"] = row["epoch"]
    flat["train_fragments"] = counts.get("train_fragments", "")
    flat["positive_pairs"] = counts.get("positive_pairs", "")
    flat["negative_pairs"] = counts.get("negative_pairs", "")
    flat["cross_kiln_negative_pairs"] = counts.get("cross_kiln_negative_pairs", "")
    flat["cross_kiln_negative_ratio"] = counts.get("cross_kiln_negative_ratio", "")
    flat["same_kiln_negative_pairs"] = counts.get("same_kiln_negative_pairs", "")
    flat["hard_pair_total"] = hard.get("hard_pair_total", "")
    for key in (
        "same_kiln_diff_defect",
        "cross_kiln_same_defect",
        "cross_kiln_same_defect_soft",
        "cross_kiln_same_defect_suppressed",
        "cross_kiln_diff_defect",
        "cross_kiln_same_normal",
    ):
        flat["hard_" + key] = hard.get(key, "")
    flat["hard_mean_sim_same_kiln_diff_defect"] = hard.get(
        "mean_similarity_same_kiln_diff_defect", ""
    )
    flat["hard_mean_sim_cross_kiln_same_defect"] = hard.get(
        "mean_similarity_cross_kiln_same_defect", ""
    )
    return flat


class Trainer:
    def __init__(
        self,
        cfg: Config,
        x_train: np.ndarray,
        pairs: dict[str, Any],
        run_dir: str | Path,
    ) -> None:
        self.cfg = cfg
        self.x_train = x_train
        self.pairs = pairs
        self.run_dir = Path(run_dir)
        self.params = initialize_parameters(cfg, np.random.default_rng(cfg.seed + 987654321))
        self.optimizer = AdamOptimizer(self.params, cfg)
        self.history: list[dict[str, Any]] = []

    def train_epoch(self, epoch_index: int) -> dict[str, Any]:
        cfg = self.cfg
        embedding, cache = forward_encoder(self.params, self.x_train, cfg)
        weights, hard_stats = select_hard_negative_weights(embedding, self.pairs, cfg)

        loss_before, _, before_components = contrastive_pair_loss(
            embedding, self.pairs, cfg, negative_weights=None, need_grad=False
        )
        loss_after, d_embedding, after_components = contrastive_pair_loss(
            embedding, self.pairs, cfg, negative_weights=weights, need_grad=True
        )

        gradients = backward_encoder(self.params, cache, d_embedding)
        gradient_norm = clip_gradients(gradients, cfg.grad_clip_norm)
        self.optimizer.step(self.params, gradients)

        row = {
            "epoch": epoch_index + 1,
            "epoch_index": epoch_index,
            "loss_total": round(float(loss_after), 10),
            "loss_before_reweight": round(float(loss_before), 10),
            "loss_after_reweight": round(float(loss_after), 10),
            "loss_reweight_delta": round(float(loss_after - loss_before), 10),
            "loss_positive": round(float(after_components["loss_positive"]), 10),
            "loss_negative_before_reweight": round(
                float(before_components["loss_negative"]), 10
            ),
            "loss_negative_after_reweight": round(
                float(after_components["loss_negative"]), 10
            ),
            "positive_mean_similarity": round(
                float(after_components["positive_mean_similarity"]), 8
            ),
            "negative_mean_similarity": round(
                float(after_components["negative_mean_similarity"]), 8
            ),
            "gradient_norm": round(float(gradient_norm), 8),
            "pair_counts": self.pairs["counts"],
            "hard_negative": hard_stats,
        }
        return row

    def persist_history(self) -> None:
        write_json(self.run_dir / "training_history.json", self.history)
        csv_rows = [flatten_history_row(row) for row in self.history]
        write_csv(self.run_dir / "loss_curve.csv", csv_rows, HISTORY_FIELDS)

        hard_rows: list[dict[str, Any]] = []
        hard_history: list[dict[str, Any]] = []
        for row in self.history:
            stats = row["hard_negative"]
            hard_history.append({"epoch": row["epoch"], "hard_negative_stats": stats})
            flat = {"epoch": row["epoch"]}
            for key, value in stats.items():
                if isinstance(value, (dict, list)):
                    continue
                flat[key] = value
            flat["weight_config_json"] = json.dumps(
                stats["weight_config"], ensure_ascii=False, sort_keys=True
            )
            hard_rows.append(flat)
        write_json(self.run_dir / "hard_negative_stats.json", hard_history)
        if hard_rows:
            fields = ["epoch"] + [key for key in hard_rows[0] if key != "epoch"]
            write_csv(self.run_dir / "hard_negative_curve.csv", hard_rows, fields)

    def train(self, target_epochs: int, start_epoch: int = 0) -> list[dict[str, Any]]:
        checkpoint_dir = self.run_dir / "checkpoints"
        for epoch_index in range(start_epoch, target_epochs):
            row = self.train_epoch(epoch_index)
            self.history.append(row)
            self.persist_history()
            completed_epoch = epoch_index + 1
            save_checkpoint(
                checkpoint_dir / f"checkpoint_epoch_{completed_epoch:04d}.npz",
                self.params,
                self.optimizer,
                completed_epoch,
                self.cfg,
            )
            save_checkpoint(
                checkpoint_dir / "latest_checkpoint.npz",
                self.params,
                self.optimizer,
                completed_epoch,
                self.cfg,
            )
        return self.history
