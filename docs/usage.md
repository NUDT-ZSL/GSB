# Build and verification

Use the system GCC because the user-level `g++` wrapper can point at a removed
relay toolchain:

```bash
cmake -S . -B build -DCMAKE_CXX_COMPILER=/usr/bin/g++ -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
./build/subtitle_gate selftest
```

Generate the fixed local corpus and run acceptance:

```bash
python3 tools/subtitle_codec.py --out workloads/generated
python3 tools/run_acceptance.py --tier full
```

Reports are written to `artifacts/reports/acceptance-rebuilt.json` and
`acceptance-rebuilt.md`; the latest machine-readable copy is also copied to
`artifacts/reports/acceptance.json`.

## Direct processing

```bash
./build/subtitle_gate process \
  --stream workloads/generated/perf.stream \
  --out-dir /tmp/subtitle-run \
  --run-id example \
  --mode byte \
  --profile

./build/subtitle_gate readback --ledger /tmp/subtitle-run/deliveries.jsonl
```

`--profile` records per-block latencies and computes p95/max in `result.json`.

## One command

```bash
./scripts/run_all.sh full
TIER=quick ./scripts/run_all.sh
```
