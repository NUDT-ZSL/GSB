"""端到端编排：固定种子生成 -> 归因 -> 报告产物 -> SQLite 持久化 -> 重载逐字节校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, generate_dataset
from .kernel import build_analysis, canonical_bytes, canonical_checksum
from .report import write_report_files
from . import storage

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "attribution.db"
DEFAULT_OUT = ROOT / "output"


def run_pipeline(
    seed: int = DEFAULT_SEED,
    db_path: str | Path = DEFAULT_DB,
    out_dir: str | Path = DEFAULT_OUT,
) -> dict[str, Any]:
    """运行完整归因流水线并返回全部产物与校验结果。"""
    db_path = Path(db_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    dataset = generate_dataset(seed)
    bundle = build_analysis(dataset)
    artifacts = write_report_files(out_dir, bundle)

    storage.write_all(db_path, dataset, bundle)

    reloaded = storage.load_bundle(db_path)
    first_bytes = canonical_bytes(bundle)
    reload_bytes = canonical_bytes(reloaded)
    first_checksum = canonical_checksum(bundle)
    reloaded_checksum = canonical_checksum(reloaded)
    bytes_identical = first_bytes == reload_bytes

    reload_check = {
        "first_checksum": first_checksum,
        "reloaded_checksum": reloaded_checksum,
        "checksum_match": first_checksum == reloaded_checksum,
        "canonical_bytes_identical": bytes_identical,
        "canonical_byte_length_first": len(first_bytes),
        "canonical_byte_length_reloaded": len(reload_bytes),
        "db_path": str(db_path.resolve()),
        "note": "reloaded bundle is reconstructed from normalized SQLite tables",
    }
    (out_dir / "reload_verification.json").write_text(
        json.dumps(reload_check, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "canonical_bundle.reloaded.json").write_bytes(reload_bytes)

    # 原始固定种子数据集快照，便于人工核对输入与重复运行。
    (out_dir / "seed_dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")

    return {
        "dataset": dataset,
        "bundle": bundle,
        "artifacts": artifacts,
        "reload_check": reload_check,
        "db_path": str(db_path),
        "out_dir": str(out_dir),
    }
