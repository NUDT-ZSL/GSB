"""可集成组件调用示例：直接使用包 API，而非命令行。

运行：.venv/bin/python scripts/integration_example.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dental_archive import load_config, run_pipeline


def main() -> None:
    config = load_config("configs/example.json",
                         {"output_dir": "artifacts/integration_run"})
    summary = run_pipeline(None, config)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
