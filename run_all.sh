#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

chmod +x scripts/*.sh scripts/*.py
bash scripts/generate_certs.sh "$ROOT/certs"
make -j2
mkdir -p results

{
  echo "=== Ice Workshop deterministic acceptance run: $(date -Is) ==="
  echo "host=$(hostname) kernel=$(uname -r) cpu=$(nproc) mem=$(free -h | awk '/^Mem:/ {print $2}')"
  python3 "$ROOT/scripts/test_attribution_guard.py" --out-dir "$ROOT/results/guard-test" > "$ROOT/results/guard-test.console.log"
  python3 - <<'PY'
import json
from pathlib import Path
result = json.loads(Path("results/guard-test/guard-test-result.json").read_text())
print(f"attribution guard test: passed={result['passed']} assertions={len(result['assertions'])}")
PY
  python3 scripts/run_benchmark.py --clients 400 --repeat 5 --out-root "$ROOT/results"
  python3 scripts/run_benchmark.py --clients 900 --repeat 1 --out-root "$ROOT/results"
  python3 scripts/verify_runs.py --results-root "$ROOT/results"
  echo "=== acceptance completed: $(date -Is) ==="
} 2>&1 | tee "$ROOT/results/terminal-capture.log"
