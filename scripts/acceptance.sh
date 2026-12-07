#!/usr/bin/env bash
# cavlab 一键验收：单元测试 -> 固定种子生成 -> 分析(两次,验证版本) -> 回读 -> 验收账目
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"

echo "==================================================================="
echo "[0/6] 清理旧结果目录（数据由固定种子重新生成，结果全量重建）"
echo "==================================================================="
$PY - <<'PYCLEAN'
import shutil
from pathlib import Path
path = Path("results")
if path.exists():
    shutil.rmtree(path)
path.mkdir(parents=True, exist_ok=True)
PYCLEAN

echo "==================================================================="
echo "[1/6] Python 环境与 NumPy"
echo "==================================================================="
$PY -c "import sys, numpy; print(sys.version.split()[0], 'numpy', numpy.__version__)"
$PY -m pip install -q -r requirements.txt

echo "==================================================================="
echo "[2/6] 核心算法单元测试"
echo "==================================================================="
$PY -m unittest discover -s tests -v

echo "==================================================================="
echo "[3/6] 按固定种子生成波形 / 模板 / 验收样本"
echo "==================================================================="
$PY run.py generate

echo "==================================================================="
echo "[4/6] 首次分析并持久化（发布 v001 版本）"
echo "==================================================================="
$PY run.py analyze

echo "==================================================================="
echo "[5/6] 回读一致性核对 + 再次分析（发布 v002，历史不覆盖）"
echo "==================================================================="
$PY run.py readback
$PY run.py analyze
$PY run.py history
$PY - <<'PYCHECK'
import json
from pathlib import Path
idx = json.loads(Path("results/key_index.json").read_text(encoding="utf-8"))
assert len(idx["keys"]) == 16, f"expected 16 keys, got {len(idx['keys'])}"
for slug, versions in idx["keys"].items():
    assert len(versions) == 2, f"{slug} expected 2 versions, got {len(versions)}"
    for entry in versions:
        assert Path(entry["dir"], "key_result.json").exists()
        assert Path(entry["dir"], "spectra.npz").exists()
print("版本化检查通过：16 个测点-工况键均有 v001/v002，版本目录与频谱文件齐全")
PYCHECK
$PY run.py readback

echo "==================================================================="
echo "[6/6] 验收账目（解析 DFT / 容差 / 退化分支 / 回读）"
echo "==================================================================="
$PY run.py verify

echo "==================================================================="
echo "全部验收步骤通过 ✔"
echo "查看报表: results/runs/<latest>/report.txt"
echo "验收报告: results/acceptance/acceptance_report.json"
echo "==================================================================="
