#!/usr/bin/env bash
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EVIDENCE_ROOT="${EVIDENCE_ROOT:-$ROOT/evidence/final}"
SEED="${SEED:-20261209}"
mkdir -p "$EVIDENCE_ROOT"

run_case() {
    local name="$1" port="$2" connections="$3" ratio_bp="$4" repair_at="$5" \
          duration="$6" fixed_offset="$7"
    local server_name="matrix-${name}"
    local out_dir="${EVIDENCE_ROOT}/${name}"

    echo "=== MATRIX CASE ${name} port=${port} c=${connections} ratio_bp=${ratio_bp} ==="
    "$ROOT/scripts/stop_server.sh" --name "$server_name" >/dev/null 2>&1 || true
    "$ROOT/scripts/start_server.sh" \
        --name "$server_name" --port "$port" --workers 64 \
        --query-us 120 --long-ms 100 --long-concurrency 1
    local pid
    pid="$(cat "$ROOT/run/${server_name}.pid")"

    python3 "$ROOT/scripts/run_continuous_campaign.py" \
        --name "$name" --out-dir "$out_dir" \
        --port "$port" \
        --control-socket "$ROOT/run/${server_name}-control.sock" \
        --server-pid "$pid" \
        --connections "$connections" --duration "$duration" \
        --repair-at-seconds "$repair_at" \
        --baseline-window-seconds 100 \
        --fixed-window-offset-seconds "$fixed_offset" \
        --fixed-window-seconds 100 \
        --seed "$SEED" --ratio-bp "$ratio_bp" --evaluate
    local rc=$?
    echo "CASE ${name} rc=${rc}" | tee -a "$EVIDENCE_ROOT/matrix-run.log"

    "$ROOT/scripts/stop_server.sh" --name "$server_name" >/dev/null 2>&1 || true
    return "$rc"
}

run_case "S1-duration300-c16-r02" 18082 16 200 120 300 20 || true
run_case "S2-duration240-c64-r10" 18083 64 1000 120 240 20 || true
run_case "S3-duration360-c48-r20" 18084 48 2000 120 360 20 || true

python3 "$ROOT/scripts/aggregate_matrix.py" \
    --root "$EVIDENCE_ROOT" \
    --output "$EVIDENCE_ROOT/matrix-summary.json" \
    --markdown "$EVIDENCE_ROOT/matrix-summary.md"
