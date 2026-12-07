"""仅生成试验批次/循环段/代价表：python scripts/generate_data.py"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from battery_anomaly import config
from battery_anomaly.synthetic import generate


def main() -> None:
    gen = generate()
    print(f"已生成批次 {config.BATCH_ID}: {gen['meta']['n_cells']} 块电池, "
          f"异常 {gen['meta']['n_anomaly']} 块, 种子 {config.SEED}")
    print(f"输出目录: {config.RAW_DIR}")


if __name__ == "__main__":
    main()
