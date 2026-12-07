"""一键运行完整离线流水线：python scripts/run_pipeline.py"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from battery_anomaly import config
from battery_anomaly.pipeline import run


def main() -> None:
    result = run()
    cm = result["cost_search"].confusion
    print(f"批次 {config.BATCH_ID} 流水线完成")
    print(f"留出集 AUC={result['model_art'].test_auc:.4f}")
    print(f"校准 ECE: {result['calib'].raw_ece:.4f} -> {result['calib'].calibrated_ece:.4f}")
    print(f"代价最优阈值={result['cost_search'].threshold:.4f} "
          f"期望总代价={result['cost_search'].expected_total_cost:.2f}")
    print(f"混淆矩阵 TP={cm['tp']} FP={cm['fp']} FN={cm['fn']} TN={cm['tn']}")
    print(f"SQLite: {config.DB_PATH}")
    print(f"报告: {config.REPORT_DIR / 'summary.md'}")


if __name__ == "__main__":
    main()
