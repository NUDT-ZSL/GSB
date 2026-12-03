"""端到端冒烟/复核测试：从零生成确定性样本 → 全管线 → 验收核对。

直接运行：``python3 tests/smoke_test.py``
退出码 0 表示全部关键不变量与 57 项验收检查通过。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from am_transfer import config as C  # noqa: E402
from am_transfer.acceptance import run_acceptance  # noqa: E402
from am_transfer.dataset import build_dataset  # noqa: E402
from am_transfer.io_csv import read_csv_dicts  # noqa: E402
from am_transfer.pipeline import run_pipeline  # noqa: E402


def main() -> int:
    print("[smoke] 运行完整管线（重新生成确定性样本）...")
    run_pipeline(regenerate_data=True, run_independent_compare=True)

    print("[smoke] 校验规范化矩阵与缺测标记 ...")
    ds = build_dataset(persist=False)
    assert ds.feature_names == C.FEATURE_NAMES, "特征顺序必须与规范模式一致"
    assert ds.Xz.shape[1] == C.N_FEATURES == 13
    assert np.isfinite(ds.Xz).all(), "补齐+规范化后不得有 NaN/Inf"
    missing_marks = read_csv_dicts(C.TABLES_DIR / "missing_marks.csv")
    assert len(missing_marks) == int(ds.missing_mask.sum()), "缺测标记数量必须与原始缺测一致"

    print("[smoke] 校验权重裁剪台账 ...")
    dist = {r["target_batch"]: r for r in read_csv_dicts(C.TABLES_DIR / "weight_distribution.csv")}
    weight_rows = read_csv_dicts(C.TABLES_DIR / "weight_table.csv")
    for bid in C.CURRENT_BATCH_IDS:
        n = int(dist[bid]["n_source_samples"])
        changed = int(dist[bid]["clip_changed_count"])
        assert changed >= int(np.ceil(C.CLIP_TOP_FRAC * n)), f"{bid} 裁剪比例不足 15%"
        bid_rows = [r for r in weight_rows if r["target_batch"] == bid]
        assert all(float(r["clipped_weight"]) <= C.WEIGHT_CAP + 1e-6 for r in bid_rows)
        assert abs(np.mean([float(r["weight_used_for_training"]) for r in bid_rows]) - 1.0) < 2e-3

    print("[smoke] 运行验收核对 ...")
    ok, checks = run_acceptance()
    failed = [c for c in checks if not c.ok]
    for check in checks:
        print(f"[{'PASS' if check.ok else 'FAIL'}] {check.name}")
    if not ok:
        print(f"[smoke] 验收失败 {len(failed)} 项")
        return 1
    print(f"[smoke] SMOKE_OK：管线与 {len(checks)} 项验收全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
