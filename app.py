#!/usr/bin/env python3
"""资源版本存储服务入口。

用法::

    python3 app.py                      # 监听 127.0.0.1:8765，数据目录 ./data
    python3 app.py --port 8765 --data-dir data

也可通过环境变量 ``RVS_HOST`` / ``RVS_PORT`` / ``RVS_DATA_DIR`` 覆盖默认值。
"""

from __future__ import annotations

from rvs.server import main


if __name__ == "__main__":
    raise SystemExit(main())
