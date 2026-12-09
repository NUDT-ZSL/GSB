# 浮标遥测归档任务 · 端到端验收报告

本报告由 `buoy-measure all` 对固定种子生成的归档卷、独立真值与处理内核自动比对产生；全部代码仅使用 C++17 标准库。

## 运行环境

```
# 工具链与运行环境（由 run_all.sh 生成）

- 时间(UTC): 2026-12-09 06:14:24
- 内核: Linux 6.18.58.1-microsoft-standard-WSL2 x86_64
- g++: g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0
- make: GNU Make 4.4.1
- CPU 核数: 24
- 内存:
                   total        used        free      shared  buff/cache   available
    Mem:           7.6Gi       3.0Gi       462Mi       538Mi       4.9Gi       4.7Gi
    Swap:          2.0Gi       245Mi       1.8Gi
- 磁盘(项目所在分区):
    /dev/sdd       1007G   79G  877G   9% /
```

## 门槛总览

- 需求1 逐时段字段与逐成员真值完全一致、良构成员无连带丢失：PASS（详见 `gate_report.md`）
- 需求2 越界引用定位 ≥98% 且本地覆写合法引用零误判：PASS
- 需求3 20%/连续2 → 50%/连续6 恢复起点一致率 ≥95% 且降幅 ≤3pp：PASS
- 需求5 整卷与 4/16/64 成员切分及边界/内部切点切分逐条一致：PASS（详见 `split_report.md`）
- 需求4/8 200MiB 耗时倍数 ≤1.8、峰值 RSS ≤1GiB、50% 相对 20% RSS 增幅 ≤25%：PASS（详见 `perf_report.md`）

## 产物索引

- 逐方案账目（持久账户）：`out/campaign/accounts/<scheme>/`（records/ledger/ref_violations/slot_ledger/intervals/action_list/recovery_runs/ledger.jsonl）
- 正确性闸门：`gate_report.json` / `gate_report.md`
- 切分一致性：`split_report.json` / `split_report.md` 与 `split/<scheme>/<mode>/`
- 性能对照：`perf_summary.csv` / `perf_runs.csv` / `perf_gates.json` / `perf_report.md`
- 归档与真值：`out/campaign/schemes/` 与 `out/campaign/perf/`（固定种子 20261209，见 `campaign_manifest.json`）

## 最终判定

**ALL GATES PASS**
