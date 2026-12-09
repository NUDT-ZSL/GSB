"""按页计权账目与更新步轨迹的落盘、回读与目录重置。

每次运行先重置输出目录，保证重跑后不残留上一轮记录。
文件：
  ledger_pages.csv     每条唯一页 + 每条重复投递各一行
  trajectory.npz       逐更新步参数快照（参考与微批次）
  summary.json         裁决与审计摘要
  manifest.json        配置、语料指纹与边界标记
"""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .audit import Verdict
from .config import Config
from .corpus import Corpus
from .reference import ReferenceRun
from .trainer import TrainRun

_LEDGER = "ledger_pages.csv"
_TRAJ = "trajectory.npz"
_SUMMARY = "summary.json"
_MANIFEST = "manifest.json"

_LEDGER_FIELDS = [
    "page_id", "window_index", "step_index", "declared_weight",
    "applied_weight", "n_valid_lines", "padded_length", "valid_ratio",
    "bucket_index", "page_loss", "is_duplicate", "first_delivery_position",
    "reference_page_loss", "param_abs_at_step",
]


def reset_run_dir(run_dir: str | Path) -> Path:
    path = Path(run_dir)
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_run(
    run_dir: str | Path,
    cfg: Config,
    corpus: Corpus,
    run: TrainRun,
    ref: ReferenceRun,
    verdict: Verdict,
) -> Path:
    path = reset_run_dir(run_dir)

    step_param_abs: dict[int, float] = {}
    if run.n_steps and ref.n_steps:
        diff = np.abs(run.step_snapshots - ref.step_snapshots)
        per_step = diff.reshape(diff.shape[0], -1).max(axis=1)
        step_param_abs = {int(i): float(v) for i, v in enumerate(per_step)}

    with (path / _LEDGER).open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_LEDGER_FIELDS)
        writer.writeheader()
        for entry in run.ledger:
            row = asdict(entry)
            if not entry.is_duplicate and 0 <= entry.page_id < corpus.n_pages:
                row["reference_page_loss"] = float(
                    ref.page_losses[entry.page_id]
                )
            else:
                row["reference_page_loss"] = ""
            row["param_abs_at_step"] = (
                step_param_abs.get(entry.step_index, "")
                if entry.step_index >= 0 else ""
            )
            writer.writerow(row)

    np.savez_compressed(
        path / _TRAJ,
        micro_snapshots=run.step_snapshots,
        reference_snapshots=ref.step_snapshots,
        micro_window_of_page=run.window_of_page,
        reference_window_of_page=ref.window_of_page,
        micro_page_losses=run.page_losses,
        reference_page_losses=ref.page_losses,
    )

    with (path / _SUMMARY).open("w", encoding="utf-8") as fh:
        json.dump(verdict.to_dict(), fh, ensure_ascii=False, indent=2,
                  sort_keys=True)
    with (path / _MANIFEST).open("w", encoding="utf-8") as fh:
        json.dump({
            "config": asdict(cfg),
            "corpus_fingerprint": corpus.fingerprint(),
            "edge_flags": cfg.edge_flags(),
            "bucket_upper": list(cfg.bucket_upper),
        }, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def readback_page(run_dir: str | Path, page_id: int) -> dict:
    """回读某页的窗口、计权与对应更新步参数偏差。"""
    path = Path(run_dir)
    with (path / _LEDGER).open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if int(r["page_id"]) == page_id]
    if not rows:
        raise KeyError(f"目录 {run_dir} 中找不到页 {page_id}")
    unique = next((r for r in rows if r["is_duplicate"] == "False"), None)
    data = unique or rows[0]
    return {
        "page_id": int(data["page_id"]),
        "window_index": int(data["window_index"]),
        "step_index": int(data["step_index"]),
        "declared_weight": float(data["declared_weight"]),
        "applied_weight": float(data["applied_weight"]),
        "valid_ratio": float(data["valid_ratio"]),
        "page_loss": (None if data["page_loss"] == "nan"
                      else float(data["page_loss"])),
        "reference_page_loss": (
            None if data["reference_page_loss"] == ""
            else float(data["reference_page_loss"])
        ),
        "param_abs_at_step": (
            None if data["param_abs_at_step"] == ""
            else float(data["param_abs_at_step"])
        ),
        "duplicate_records": sum(1 for r in rows if r["is_duplicate"] == "True"),
        "is_duplicate_only": unique is None,
    }


def load_summary(run_dir: str | Path) -> dict:
    with (Path(run_dir) / _SUMMARY).open(encoding="utf-8") as fh:
        return json.load(fh)


def load_trajectory(run_dir: str | Path) -> dict:
    loaded = np.load(Path(run_dir) / _TRAJ)
    return {key: loaded[key] for key in loaded.files}
