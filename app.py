#!/usr/bin/env python3
"""根目录便捷入口：启动群舞复盘工作台 Flask 诊断服务。

用法: python app.py [host] [port]   （默认 127.0.0.1:8765）
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

from dance_workbench.api import create_app  # noqa: E402
from dance_workbench.config import data_dir_for, load_config  # noqa: E402


def main() -> int:
    cfg = load_config()
    data_dir = data_dir_for(cfg)
    app = create_app(data_dir)
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
    print(f"[app] 诊断服务 http://{host}:{port} 素材目录 {data_dir}")
    print("[app] 诊断页面 http://127.0.0.1:%d/  健康检查 /api/health" % port)
    app.run(host=host, port=port, threaded=True, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
