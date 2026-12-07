"""按批次与试验编号从 SQLite 回查完整处置画像。

用法: python scripts/query_cell.py C015
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from battery_anomaly import config
from battery_anomaly.persistence import query_cell


def main() -> None:
    if len(sys.argv) != 2:
        print("用法: python scripts/query_cell.py <cell_id>")
        raise SystemExit(2)
    tables = query_cell(config.DB_PATH, config.BATCH_ID, sys.argv[1])
    for name, frame in tables.items():
        print(f"===== {name} =====")
        if frame.empty:
            print("(无记录)")
        else:
            print(frame.to_string(index=False))
        print()


if __name__ == "__main__":
    main()
