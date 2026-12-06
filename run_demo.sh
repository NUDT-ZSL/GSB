#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

python3 -m papercraft.cli generate-samples --out samples --seed 20261207
python3 -m papercraft.cli batch samples --db papercraft.sqlite --output-root output/runs
python3 -m papercraft.cli query --plan-id PC-NORMAL-001 --db papercraft.sqlite

python3 - <<'PY'
import json
from pathlib import Path
source = Path("samples/PC-NORMAL-001.plan.json")
data = json.loads(source.read_text(encoding="utf-8"))
data["title"] = "闭合正常：十字立方体纸模基准（v2 版本追踪探针，仅修订描述）"
data["revision_note"] = "用于验证同一 plan_id 内容哈希变化后版本递增且旧版本保留。"
target = Path("output/version_probe/PC-NORMAL-001-v2.plan.json")
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 -m papercraft.cli run output/version_probe/PC-NORMAL-001-v2.plan.json --db papercraft.sqlite --output-root output/runs
python3 -m papercraft.cli query --plan-id PC-NORMAL-001 --db papercraft.sqlite

python3 -m papercraft.cli acceptance --workdir .
