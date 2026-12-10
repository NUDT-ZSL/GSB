#!/usr/bin/env bash
# One-command reproducible verification for the gauge comparability component.
# Builds, regenerates the deterministic 10-part canonical dataset, adjudicates
# it, runs unit tests and the gate harness (10 and 40 parts), and records
# independent process time/memory probes.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

bash "$ROOT/build.sh"

mkdir -p artifacts build/probe

echo "== regenerate canonical 10-part dataset (deterministic seed) =="
./build/gsb_gen --parts 10 --rounds 10 --seed 20261210 --out data

echo "== adjudicate canonical dataset =="
./build/gsb_adjudicate --data data --outdir reports | tee artifacts/adjudicate_stdout.txt

echo "== unit tests =="
./build/gsb_tests

echo "== ctest (unit tests + acceptance gates) =="
ctest --test-dir build --output-on-failure

echo "== acceptance gate harness (writes artifacts/acceptance_report.json) =="
./build/gsb_accept --workdir build/accept-work --out artifacts/acceptance_report.json

echo "== independent /usr/bin/time memory probes =="
if [ -x /usr/bin/time ]; then
  /usr/bin/time -v ./build/gsb_adjudicate --data data --outdir build/probe/n10-reports \
    > build/probe/n10.stdout 2> artifacts/process_time_memory_n10.txt || true
  ./build/gsb_gen --parts 40 --rounds 10 --seed 20261210 --out build/probe/n40-data
  /usr/bin/time -v ./build/gsb_adjudicate --data build/probe/n40-data \
    --outdir build/probe/n40-reports > build/probe/n40.stdout \
    2> artifacts/process_time_memory_n40.txt || true
  grep -E "Maximum resident set size|Elapsed \(wall clock\) time" \
    artifacts/process_time_memory_n10.txt artifacts/process_time_memory_n40.txt || true
else
  echo "/usr/bin/time unavailable; process RSS is reported inside batch_summary.json"
fi

echo "== acceptance summary =="
python3 - <<'PY'
import json
p = "artifacts/acceptance_report.json"
d = json.load(open(p, encoding="utf-8"))
for scale in ("n10", "n40"):
    m = d[scale]
    print(scale, "all_passed=", m["all_passed"],
          "agreement=", m["round_agreement_matches"], "/", m["rounds"],
          "flip_max=", round(m["max_flip_ratio"], 4),
          "releasable=", m["kernel_releasable_parts"], "/",
          m["ledger_supported_releasable_parts"],
          "dup_unmarked=", m["duplicate_unmarked_inconsistencies"],
          "p95_ms=", round(m["p95_round_ms_nearest_rank"], 3),
          "rss_kib=", round(m["peak_rss_kib"], 1))
print("memory_growth_ratio=", round(d["memory_growth_ratio_10_to_40"], 3),
      "overall_pass=", d["overall_pass"])
if not d["overall_pass"]:
    raise SystemExit(1)
PY

echo "VERIFY_OK: all acceptance gates passed"
