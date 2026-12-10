# Glaze Kernel Acceptance Report

- Generated at: `2026-12-10T05:03:31.805644+00:00`
- Overall verdict: **PASS**
- Machine: `Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43` / `x86_64` / 24 CPUs
- Compiler: `g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0`

## Correctness

| Corpus | Batches | Groups | Batch diffs | Group diffs | Conflict diffs | Pass |
|---|---:|---:|---:|---:|---:|---|
| `smoke` | 58 | 13 | 0 | 0 | 0 | yes |
| `edge` | 138 | 23 | 0 | 0 | 0 | yes |
| `correctness` | 330 | 39 | 0 | 0 | 0 | yes |
| `order` | 240 | 24 | 0 | 0 | 0 | yes |
| `perf` | 1600 | 64 | 0 | 0 | 0 | yes |

## Large-Scale Reference Checks

| Corpus | Batches | Codes | Batch diffs | Group diffs | Conflict diffs | Pass |
|---|---:|---:|---:|---:|---:|---|
| `base_1000_batches` | 1000 | 8304152 | 0 | 0 | 0 | yes |
| `four_x_4000_batches` | 4000 | 33237053 | 0 | 0 | 0 | yes |

## Split And Order Invariance

- Maximum batch field differences across order/split variants: `0`
- Repeated canonical JSON SHA-256 identical: `True`

| Variant | Batch diffs | Group diffs | Conflict diffs | Pass |
|---|---:|---:|---:|---|
| `shuffled` | 0 | 0 | 0 | yes |
| `reversed` | 0 | 0 | 0 | yes |
| `round_robin_shards_in_file_order` | 0 | 0 | 0 | yes |
| `round_robin_shards_reversed` | 0 | 0 | 0 | yes |
| `range_shards_in_file_order` | 0 | 0 | 0 | yes |

## Performance (same benchmark run)

- Corpus codes per call: `1305125`
- Measured calls: `170` (+ `31` warmup)
- p50 / p95 / p99 / max ms: `17.738` / `20.724` / `23.979` / `37.902`
- Aggregate throughput: `72,755,558.4` codes/s (threshold 2,000,000)
- p95 threshold: 40 ms; verdict: **PASS**

## Memory

| Corpus | Peak RSS via wait4 (KiB) | Kernel VmHWM (KiB) | Limit |
|---|---:|---:|---:|
| `base_1000_batches` | 32,692 | 27,936 | 262,144 KiB |
| `four_x_4000_batches` | 32,692 | 30,856 | 262,144 KiB |
- RSS 4x/base ratio: `1.105` (limit 1.30)
- Memory verdict: **PASS**

## Reproduction

```bash
cd glaze_kernel
make acceptance
```

Detailed machine report: `artifacts/acceptance/acceptance-report.json`.
