#!/usr/bin/env python3
"""Demonstrate the stable business-error path for a bad adapter declaration."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from buoy_merge.errors import BusinessError  # noqa: E402
from buoy_merge.io_utils import load_tensors, read_json  # noqa: E402
from buoy_merge.lora import Adapter, builtin_adapter_paths, load_adapter, validate_adapter  # noqa: E402
from buoy_merge.model_np import ModelConfig  # noqa: E402


def main() -> int:
    base = load_tensors(ROOT / "artifacts" / "base" / "model.safetensors")
    config = ModelConfig.from_dict(read_json(ROOT / "artifacts" / "base" / "config.json"))
    adapter = load_adapter(builtin_adapter_paths(ROOT / "artifacts" / "adapters")[0], base, config)
    tensors = {key: value.copy() for key, value in adapter.tensors.items()}
    prefix = adapter.declared_targets[0]
    bad_shape = tensors[f"{prefix}.lora_B"].shape
    tensors[f"{prefix}.lora_B"] = np.zeros((bad_shape[0] + 1, bad_shape[1]), dtype=np.float32)
    bad = Adapter(
        adapter_id="demo_bad_adapter",
        task=adapter.task,
        rank=adapter.rank,
        alpha=adapter.alpha,
        target_modules=list(adapter.target_modules),
        tensors=tensors,
        declared_targets=list(adapter.declared_targets),
        target_prefix=dict(adapter.target_prefix),
    )
    try:
        validate_adapter(bad, base, config)
    except BusinessError as exc:
        print(json.dumps({"business_error": exc.as_dict()}, ensure_ascii=False, indent=2))
        return 0
    print("expected a business error, but validation succeeded", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

