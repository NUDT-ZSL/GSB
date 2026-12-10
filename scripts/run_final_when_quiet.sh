#!/usr/bin/env bash
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

quiet_hits=0
for attempt in $(seq 1 90); do
  load1="$(awk '{print $1}' /proc/loadavg)"
  top_cpu="$(ps -eo pcpu= --no-headers | awk '{s += $1} END {print s + 0}')"
  echo "[quiet-wait] attempt=$attempt time=$(date +%T) load1=$load1 total_pcpu=$top_cpu"
  if awk -v load_value="$load1" -v cpu_value="$top_cpu" 'BEGIN { exit !(load_value < 5.0 && cpu_value < 1400.0) }'; then
    quiet_hits=$((quiet_hits + 1))
    if [[ "$quiet_hits" -ge 2 ]]; then
      echo "[quiet-wait] quiet window confirmed"
      break
    fi
  else
    quiet_hits=0
  fi
  sleep 10
done

export PATH=/usr/bin:/bin:$PATH
python3 tools/run_acceptance.py 2>&1 | tee artifacts/records/final_acceptance_console.log
exit ${PIPESTATUS[0]}
