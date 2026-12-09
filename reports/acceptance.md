# 冰川逐区段加权速率内核 — 验收报告

- 生成时间（UTC）：2026-12-09T11:03:46Z
- 总体结论：**PASS**
- 机器：Intel(R) Core(TM) i7-14650HX（24 逻辑核，内存 7.6 GiB）
- 工具链：gcc (Ubuntu 15.2.0-16ubuntu1) 15.2.0；Python 3.14.4

## 闸门结果

| 要求 | 闸门 | 结果 | 实测 | 限值 | 说明 |
| --- | --- | --- | --- | --- | --- |
| r1/r5/r8 | correctness-base | ✅ PASS | `{"max_rate_rel_err": 0.0, "diff_section_count": 0, "attribution_error_count": 0, "edge_passed": true, "curated_record...` | `rel<=1e-9, diff=0, attr=0, markers exact` | N=120000 S=128 maxrel=0.000e+00 diff=0 attrerr=0 edge=True |
| r1 | naive-baseline-correct-base | ✅ PASS | `0.0` | `1e-09` | DOM-naive baseline matches independent reference |
| r1/r5/r8 | correctness-edge | ✅ PASS | `{"max_rate_rel_err": 0.0, "diff_section_count": 0, "attribution_error_count": 0, "edge_passed": true, "curated_record...` | `rel<=1e-9, diff=0, attr=0, markers exact` | N=80039 S=133 maxrel=0.000e+00 diff=0 attrerr=0 edge=True |
| r1 | naive-baseline-correct-edge | ✅ PASS | `0.0` | `1e-09` | DOM-naive baseline matches independent reference |
| r1/r5/r8 | correctness-scale3x | ✅ PASS | `{"max_rate_rel_err": 0.0, "diff_section_count": 0, "attribution_error_count": 0, "edge_passed": true, "curated_record...` | `rel<=1e-9, diff=0, attr=0, markers exact` | N=360000 S=384 maxrel=0.000e+00 diff=0 attrerr=0 edge=True |
| r1/r5/r8 | correctness-mem4x | ✅ PASS | `{"max_rate_rel_err": 0.0, "diff_section_count": 0, "attribution_error_count": 0, "edge_passed": true, "curated_record...` | `rel<=1e-9, diff=0, attr=0, markers exact` | N=480000 S=128 maxrel=0.000e+00 diff=0 attrerr=0 edge=True |
| r2 | external-throughput-speedup-vs-naive | ✅ PASS | `3.3769` | `>= 2.5` | fast median 29.20ms (4108969 rec/s) naive median 98.62ms (1216778 rec/s) calls fast=120 naive=40 |
| r3 | base-tail-p95-and-max | ✅ PASS | `{"p95_median": 1.0749, "max_median": 1.2465}` | `p95<=2.0, max<=4.0` | p95=31.39ms max=36.40ms median=29.20ms |
| r5 | edge-speedup-vs-naive | ✅ PASS | `3.0223` | `>= 2.5` | edge N=80039 S=133 fast 21.09ms naive 63.74ms |
| r5/r3 | edge-tail-bounds | ✅ PASS | `{"p95_median": 1.1182, "max_median": 1.2457}` | `p95<=2.0, max<=4.0` | edge fast p95/med=1.118 max/med=1.246 |
| r8 | scale3x-throughput-retention | ✅ PASS | `1.0137` | `>= 0.6 (drop<=40%)` | N x3 S x3; base 4108969 rec/s -> scale3x 4165309 rec/s; median 29.20ms -> 86.43ms; scale tail p95/med=1.031 max/med=1.032 |
| r4 | peak-rss-abs-256MiB | ✅ PASS | `2700` | `262144` | mem4x (N=480000) VmHWM=2700 KiB (2.6 MiB); base HWM=2748 KiB |
| r4 | rss-growth-4x-records<=1.5 | ✅ PASS | `0.9825` | `<= 1.5` | HWM 4x/base = 2700/2748 = 0.983 |
| r4/leak | long-run-rss-no-monotonic-growth | ✅ PASS | `{"rss_before_kb": 2504, "rss_after_kb": 2632, "delta_kb": 128, "hwm_kb": 2632, "calls": 120}` | `delta <= 8192 KiB over repeated in-process calls` | 120 in-process whole-batch calls on base; VmRSS 2504 -> 2632 KiB (delta 128); HWM 2632 KiB |
| r6/r7 | repeated-call-result-byte-identical | ✅ PASS | `true` | `True` | two identical process calls produce identical result bytes |
| r7 | audit-ledger-fields-comparable | ✅ PASS | `{"rows": 30, "calls": 30, "distinct_field_values": {"record_count": 1, "unassigned_count": 1, "assigned_counts": 1, "...` | `30 rows; deterministic fields single-valued` | 每调用一行审计；条数/各段计数/结果 sha256 逐字段一致，耗时与时间戳按调用变化 |
| r7 | ledger-retention-cap | ✅ PASS | `{"rows": 5, "cap": 5, "seqs": [7, 8, 9, 10, 11]}` | `exactly newest 5 rows after 12 calls` | 限额 5、调用 12 次后留存 5 行，序号 [7, 8, 9, 10, 11] |
| story/r1 | chunk-split-merge-matches-whole-batch-reference | ✅ PASS | `{"max_rate_rel_err": 2.381533643287092e-15, "diff_section_count": 0}` | `rel<=1e-9, diff=0, markers exact` | base 批切成 8 片分别调用后 merge；maxrel=2.382e-15 |

## 性能与资源实测

- 基准外部调用：fast 中位 29.20 ms （p95/med=1.075, max/med=1.246, 4,108,969 rec/s）；朴素基准中位 98.62 ms；**加速比 3.377×**（要求 ≥2.5）。
- 边界/极端权重剖面：fast 中位 21.09 ms，加速比 3.022×，p95/med=1.118，max/med=1.246。
- ×3 规模：fast 中位 86.43 ms，吞吐保留率见闸门 r8。
- 内存：基准 VmHWM 2748 KiB；4× 记录批 2700 KiB（2.6 MiB，增长比 0.983）；长驻探针 VmRSS 增量 128 KiB。

## 对观测站的归因说明

- 迟滞：尾耗时为偶发调度/进程启动噪声，与批规模无单调关系：base/edge/scale3x 的 p95/中位分别为 1.075/1.118/1.031，max/中位为 1.246/1.246/1.032，均在 2.0/4.0 界内且不随 N、S 放大而恶化。
- 内存：常驻内存不随批规模上涨：基准批 VmHWM=2748 KiB，4 倍记录批 VmHWM=2700 KiB（比值 0.983，限 1.5）；同一进程 120 次整批调用后 VmRSS 增量 128 KiB。旧系统‘连续长批 RSS 缓慢上涨’来自逐调用留存/无界台账，本内核流式单遍归约、仅保留 O(区段数) 累加器，台账按批次数限额滚动。
- 吞吐：外部连续调用加速比 base=3.38x、edge=3.02x（界 2.5）；记录与区段同时 ×3 后吞吐保留率 1.014（界 0.60）。

## 复现方式

```bash
bash build.sh                 # 构建 C11 内核 build/glacier
python3 tests/test_contract.py # 快速契约/边界/台账/合并测试
python3 tools/acceptance.py    # 全量验收并刷新 reports/acceptance.{json,md}
# 或一键： bash tools/run_acceptance.sh
```

所有输入包由 `tools/gen_corpus.py` 以固定种子生成，重复运行逐字节可重复；独立参考为 `tools/reference.py`（纯 Python 逐条实现），比对器为 `tools/validate.py`。
