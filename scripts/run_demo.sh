#!/usr/bin/env bash
set -euo pipefail

# Reproducible local kernel demo using only the Python standard library.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PYTHON_BIN="${PYTHON:-python3}"
SEED="${SEED:-20260715}"
CLEAN_ROOT="samples/flood_batch"
CORRUPT_ROOT="samples/flood_corrupt"
ART="artifacts/flood_kernel"
SCAN_RETRY_TASK="SCAN_TELEMETRY:T_20260716H14:telemetry-001"
PERMANENT_TASK="SCAN_TELEMETRY:T_20260715H00:telemetry-000"
AGG_RETRY_TASK="AGG_TELEMETRY:BUCKET-00"

mkdir -p "$ART" scripts

"$PYTHON_BIN" -m compileall -q flood_gate_kernel tests

echo "== 1/8 Generate deterministic clean and corrupt sample batches =="
"$PYTHON_BIN" -m flood_gate_kernel.cli generate --root "$CLEAN_ROOT" --seed "$SEED"
"$PYTHON_BIN" -m flood_gate_kernel.cli generate --root "$CORRUPT_ROOT" --seed "$SEED" --corrupt

echo "== 2/8 Parse query definitions into physical plans =="
"$PYTHON_BIN" -m flood_gate_kernel.cli plan \
  --root "$CLEAN_ROOT" \
  --output "$ART/plan.json" \
  --slots 4 \
  --scan-target-rows 800

echo "== 3/8 Run independent per-query full-scan baseline =="
"$PYTHON_BIN" -m flood_gate_kernel.cli baseline \
  --root "$CLEAN_ROOT" \
  --output "$ART/baseline.json"

echo "== 4/8 Run shared scan with no injected failure and compare =="
"$PYTHON_BIN" -m flood_gate_kernel.cli run \
  --root "$CLEAN_ROOT" \
  --output "$ART/shared_clean.json" \
  --compare-baseline "$ART/baseline.json" \
  --results-csv "$ART/results_clean.csv" \
  --report-md "$ART/report_clean.md" \
  --slots 4 --retry-limit 2

"$PYTHON_BIN" -m flood_gate_kernel.cli compare \
  --baseline "$ART/baseline.json" \
  --shared "$ART/shared_clean.json" \
  --output "$ART/comparison_clean.json"

echo "== 5/8 Inject one transient skew-scan split failure =="
"$PYTHON_BIN" -m flood_gate_kernel.cli run \
  --root "$CLEAN_ROOT" \
  --output "$ART/shared_scan_retry.json" \
  --compare-baseline "$ART/baseline.json" \
  --results-csv "$ART/results_scan_retry.csv" \
  --report-md "$ART/report_scan_retry.md" \
  --fault "{\"target\":\"task_id\",\"task_id\":\"$SCAN_RETRY_TASK\",\"fail_attempts\":1}" \
  --slots 4 --retry-limit 2

echo "== 6/8 Inject one transient shuffle-aggregation bucket failure =="
"$PYTHON_BIN" -m flood_gate_kernel.cli run \
  --root "$CLEAN_ROOT" \
  --output "$ART/shared_agg_retry.json" \
  --compare-baseline "$ART/baseline.json" \
  --results-csv "$ART/results_agg_retry.csv" \
  --report-md "$ART/report_agg_retry.md" \
  --fault "{\"target\":\"task_id\",\"task_id\":\"$AGG_RETRY_TASK\",\"fail_attempts\":1}" \
  --slots 4 --retry-limit 2

echo "== 7/8 Inject permanent task failure and parse-anomaly partition batch =="
"$PYTHON_BIN" -m flood_gate_kernel.cli run \
  --root "$CLEAN_ROOT" \
  --output "$ART/shared_permanent_failure.json" \
  --results-csv "$ART/results_permanent_failure.csv" \
  --report-md "$ART/report_permanent_failure.md" \
  --fault "{\"target\":\"task_id\",\"task_id\":\"$PERMANENT_TASK\",\"fail_attempts\":99}" \
  --slots 4 --retry-limit 1

"$PYTHON_BIN" -m flood_gate_kernel.cli baseline \
  --root "$CORRUPT_ROOT" \
  --output "$ART/baseline_corrupt.json"

"$PYTHON_BIN" -m flood_gate_kernel.cli run \
  --root "$CORRUPT_ROOT" \
  --output "$ART/shared_corrupt.json" \
  --compare-baseline "$ART/baseline_corrupt.json" \
  --results-csv "$ART/results_corrupt.csv" \
  --report-md "$ART/report_corrupt.md" \
  --slots 4 --retry-limit 1

echo "== 8/8 Run standard-library regression tests =="
"$PYTHON_BIN" -m unittest discover -s tests -v

cat <<'EOF'

Demo complete. Key artifacts:
  artifacts/flood_kernel/plan.json
  artifacts/flood_kernel/baseline.json
  artifacts/flood_kernel/shared_clean.json
  artifacts/flood_kernel/report_clean.md
  artifacts/flood_kernel/shared_scan_retry.json
  artifacts/flood_kernel/report_scan_retry.md
  artifacts/flood_kernel/shared_agg_retry.json
  artifacts/flood_kernel/report_agg_retry.md
  artifacts/flood_kernel/shared_permanent_failure.json
  artifacts/flood_kernel/shared_corrupt.json
  artifacts/flood_kernel/report_corrupt.md
  artifacts/flood_kernel/results_*.csv
EOF
