"""测试辅助：构造指向临时目录的配置与样本。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cache_freshness.config import load_config  # noqa: E402
from cache_freshness.generator import generate_bundle  # noqa: E402


def make_config(tmp: Path, capacity: int = 24, seed: int = 20261204) -> dict:
    cfg = load_config(ROOT / "config" / "kernel.json")
    cfg["seed"] = seed
    paths = {
        "sample_dir": str(tmp / "sample"),
        "queries": str(tmp / "sample" / "queries.jsonl"),
        "followup_queries": str(tmp / "sample" / "queries_followup.jsonl"),
        "documents": str(tmp / "sample" / "documents.json"),
        "events": str(tmp / "sample" / "events.json"),
        "manual_events": str(tmp / "sample" / "events_manual.json"),
        "dictionary_dir": str(tmp / "sample" / "dicts"),
        "database": str(tmp / "data" / "kernel.db"),
        "output_dir": str(tmp / "output"),
    }
    cfg["paths"] = paths
    cfg["_paths"] = paths
    cfg["cache"]["capacity"] = capacity
    return cfg


def build_sample_config(capacity: int = 24) -> tuple[dict, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="cfk-test-"))
    cfg = make_config(tmp, capacity=capacity)
    generate_bundle(cfg)
    return cfg, tmp


def synthetic_query(query_id: str, src: str, tgt: str, raw: str, at: str) -> dict:
    return {
        "query_id": query_id,
        "seq": int(query_id.lstrip("T")) if query_id.lstrip("T").isdigit() else 1,
        "query_at": at,
        "src_lang": src,
        "tgt_lang": tgt,
        "raw_query": raw,
    }
