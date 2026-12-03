#!/usr/bin/env python3
"""光谱实验室反事实工作台 —— 本地 Flask 运行入口。

用法：
    python run.py                 # 启动 http://127.0.0.1:5000
    python -m spectra_lab.pipeline  # 先跑流水线生成 outputs/
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spectra_lab.web.app import create_app  # noqa: E402

app = create_app()


if __name__ == "__main__":
    print("光谱反事实工作台启动：http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
