#!/usr/bin/env bash
# End-to-end demo: generate fixed-seed graph -> validate -> full run ->
# repeat run -> 3 shards -> merge -> consistency comparisons.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"

"$PY" -c "import numpy" 2>/dev/null || "$PY" -m pip install -r requirements.txt

GRAPH="data/graph_seed_20261202.json"
CONFIG="configs/default.json"

echo "== [1/7] generate fixed-seed graph =="
"$PY" -m skillrec.cli generate --out "$GRAPH" --seed 20261202

echo "== [2/7] validate graph =="
"$PY" -m skillrec.cli validate --graph "$GRAPH" --report out/validation_report.json >/dev/null

echo "== [3/7] whole run =="
"$PY" -m skillrec.cli run --graph "$GRAPH" --config "$CONFIG" --out out/full

echo "== [4/7] repeat run (determinism) =="
"$PY" -m skillrec.cli run --graph "$GRAPH" --config "$CONFIG" --out out/repeat >/dev/null

echo "== [5/7] three target shards =="
for i in 0 1 2; do
  "$PY" -m skillrec.cli run --graph "$GRAPH" --config "$CONFIG" \
    --out "out/shard$i" --shard-index "$i" --shard-count 3 >/dev/null
done

echo "== [6/7] merge shards =="
"$PY" -m skillrec.cli merge --inputs out/shard0 out/shard1 out/shard2 --out out/merged

echo "== [7/7] consistency checks =="
"$PY" -m skillrec.cli compare --a out/full/result_bundle.json --b out/repeat/result_bundle.json
"$PY" -m skillrec.cli compare --a out/full/result_bundle.json --b out/merged/result_bundle.json
if diff -r out/full out/repeat >/dev/null; then
  echo "BYTE-IDENTICAL: out/full and out/repeat"
else
  echo "NOTE: out/full and out/repeat differ at file level (semantic compare above is authoritative)"
fi

echo
echo "Coverage report (markdown): out/full/coverage_report.md"
echo "Neighbour list (CSV):       out/full/neighbor_list.csv"
echo "Rankings:                   out/full/rankings.json"
echo "Contributions:              out/full/contributions.json"
