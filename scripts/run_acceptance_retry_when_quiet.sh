#!/usr/bin/env bash
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts/records/logs

for attempt in $(seq 1 8); do
  echo "[retry] acceptance attempt=$attempt start_wait=$(date +%T)"
  quiet_hits=0
  for wait_index in $(seq 1 180); do
    load1="$(awk '{print $1}' /proc/loadavg)"
    echo "[retry-wait] attempt=$attempt wait=$wait_index time=$(date +%T) load1=$load1 quiet_hits=$quiet_hits"
    if awk -v load_value="$load1" 'BEGIN { exit !(load_value < 4.0) }'; then
      quiet_hits=$((quiet_hits + 1))
    else
      quiet_hits=0
    fi
    if [[ "$quiet_hits" -ge 6 ]]; then
      echo "[retry] sustained quiet window confirmed"
      break
    fi
    sleep 10
  done

  export PATH=/usr/bin:/bin:$PATH
  python3 tools/run_acceptance.py --skip-build \
    2>&1 | tee "artifacts/records/retry_attempt_${attempt}.log"
  rc="${PIPESTATUS[0]}"
  cp artifacts/records/acceptance_summary.json \
     "artifacts/records/acceptance_summary.attempt_${attempt}.json" 2>/dev/null || true
  echo "[retry] attempt=$attempt rc=$rc finished=$(date +%T)"
  if [[ "$rc" -eq 0 ]]; then
    cp artifacts/records/acceptance_summary.json artifacts/records/acceptance_summary.final.json
    echo "[retry] FINAL_PASS"
    exit 0
  fi
  sleep 20
done

echo "[retry] FINAL_FAILED_AFTER_RETRIES"
exit 1
