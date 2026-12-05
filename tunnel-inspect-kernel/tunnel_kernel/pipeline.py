"""端到端流水线：生成/载入 -> 解析 -> 内核推进 -> 补传重推比对。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .generator import generate_dataset
from .parser import load_input_dir, parse_dataset
from .repush import RepushOutcome, run_repush
from .model import ParsedDataset


@dataclass
class RunBundle:
    mode: str
    config: dict[str, Any]
    raw: dict[str, Any]
    truth: Optional[dict[str, Any]]
    ds: ParsedDataset
    horizon: int
    timeout_limit: int
    repush: RepushOutcome


def build_run(
    seed: int = 20261206,
    batch_count: int = 12,
    timeout_limit: int = 80,
    input_dir: Optional[str] = None,
    horizon: Optional[int] = None,
) -> RunBundle:
    if input_dir:
        raw, truth = load_input_dir(input_dir)
        ds = parse_dataset(raw)
        limit = int(timeout_limit or ds.config.get("timeout_limit") or 80)
        run_horizon = int(horizon if horizon is not None else ds.horizon)
        mode = "input-dir"
        config = {
            "seed": seed,
            "batch_count": ds.config.get("batch_count", len(ds.manifests)),
            "timeout_limit": limit,
            "horizon": run_horizon,
            "input_dir": input_dir,
        }
    else:
        generated = generate_dataset(seed, batch_count, timeout_limit)
        raw = generated.raw
        truth = generated.truth
        ds = parse_dataset(raw, seed=seed)
        limit = int(timeout_limit)
        run_horizon = int(horizon if horizon is not None else ds.horizon)
        mode = "deterministic-generator"
        config = {
            "seed": seed,
            "batch_count": batch_count,
            "timeout_limit": limit,
            "horizon": run_horizon,
        }

    repush = run_repush(ds, limit, run_horizon)
    return RunBundle(
        mode=mode,
        config=config,
        raw=raw,
        truth=truth,
        ds=ds,
        horizon=run_horizon,
        timeout_limit=limit,
        repush=repush,
    )
