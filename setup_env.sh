#!/usr/bin/env bash
# 准备 WSL Ubuntu 下的 Python 3 运行环境并自检。
# 本项目仅使用 Python 标准库（sqlite3 / json / unittest / argparse / subprocess），
# 不需要 pip 安装任何第三方包，也不强制创建虚拟环境。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

echo "[1/3] Python 版本"
python3 --version

echo "[2/3] 标准库 sqlite3 自检"
python3 - <<'PY'
import sqlite3
import sys
print(f"python={sys.version.split()[0]} sqlite_library={sqlite3.sqlite_version}")
conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE t(x INTEGER)")
conn.execute("INSERT INTO t VALUES (1)")
assert conn.execute("SELECT x FROM t").fetchone()[0] == 1
print("sqlite3 smoke test OK")
PY

echo "[3/3] 字节码编译检查"
python3 -m compileall -q gatekernel tools run.py tests
echo "环境就绪：仅依赖 Python 3 标准库。"
echo "下一步：bash run_demo.sh  或  python3 run.py run --case samples/gate_shift_case.json"
