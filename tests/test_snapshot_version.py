import json
from pathlib import Path

import numpy as np
import pytest

from fusionlab.config import FusionConfig
from fusionlab.pipeline import run_pipeline
from fusionlab.pyramid import reconstruct_from_top
from fusionlab.snapshots import SnapshotStore, StaleSnapshotError


def test_snapshot_version_gate_and_layer_reconstruction(tmp_path: Path):
    root = tmp_path / "snapshots"
    config = FusionConfig(snapshots_root=str(root))
    result = run_pipeline(config, verbose=False)
    store = SnapshotStore(root)

    manifest = store.gate_for_reconstruction(result.run_dir, config)
    assert manifest["param_version"] == config.param_version

    loaded = store.load_fused_pyramid(result.run_dir, config)
    rebuilt = reconstruct_from_top(loaded["fused_top"], loaded["fused_details"])
    error = float(np.max(np.abs(np.clip(rebuilt, 0, 1) - loaded["fused_base"])))
    assert error < 1e-10


def test_stale_param_version_refuses_layers(tmp_path: Path):
    root = tmp_path / "snapshots"
    config = FusionConfig(snapshots_root=str(root))
    result = run_pipeline(config, verbose=False)
    store = SnapshotStore(root)

    changed_config = config.with_overrides(seed=config.seed + 1)
    assert changed_config.param_version != config.param_version
    with pytest.raises(StaleSnapshotError):
        store.gate_for_reconstruction(result.run_dir, changed_config)
    with pytest.raises(StaleSnapshotError):
        store.load_fused_pyramid(result.run_dir, changed_config)


def test_previous_snapshot_retained_and_compared(tmp_path: Path):
    root = tmp_path / "snapshots"
    config = FusionConfig(snapshots_root=str(root))
    first = run_pipeline(config, verbose=False)
    second = run_pipeline(config, verbose=False)

    assert first.run_dir.exists() and second.run_dir.exists()
    assert first.run_dir != second.run_dir
    comparison_path = second.run_dir / "reports" / "previous_comparison.json"
    assert comparison_path.exists()
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    assert comparison["same_param_version"] is True
    assert comparison["previous_run"] == first.run_dir.name
    # 同种子同参数两次运行的底图逐像素一致（可重复性 + 轮次比较基准）
    assert comparison["fused_base_diff"]["max_abs_diff"] < 1e-12

    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert len(index) == 2
