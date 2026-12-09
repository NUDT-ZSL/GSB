# 海洋浮标遥测归档 · 生成 / 处理内核 / 对照测量

面向任务书的完整自建体系：固定种子生成多浮标、多时段遥测归档卷与独立真值，
流式处理内核做字典解析、缺陷定位与可信判定，对照测量程序按任务 8 条业务要求
逐项验收并产出持久账目与性能摘要。仅依赖 C++17 标准库，无第三方包、无外部服务。

## 一键运行（WSL Ubuntu）

```bash
bash run_all.sh
# 或在 buoy_archive/ 下：
bash scripts/prepare_toolchain.sh
source build_env.sh
$BA_MAKE CXX="$BA_CXX" -j"$(nproc)" all test
./build/buoy-gen campaign --root out/campaign --seed 20261209
./build/buoy-measure all --root out/campaign \
    --kernel "$PWD/build/buoy-kernel" --report out/reports --env out/reports/env.txt
```

`run_all.sh` 自动完成工具链检测（`~/.local/bin/g++` 指向已失效的旧 relay
工具链包装时，脚本选用 `/usr/bin/g++` 并在 `toolbin/` 建立可用 shim）、
构建、编解码自测、全量生成与全部验收，最终打印
`out/reports/VERIFICATION_REPORT.md`；任一门槛失败时退出码非 0。

## 三个程序

- `build/buoy-gen`：固定种子生成归档卷与逐成员/逐时段真值。
  `campaign --root out/campaign --seed 20261209 [--quick]`；
  `one --out A.buoyarc --truth-dir DIR [--ratio 0.2 --maxrun 2 ...]`。
- `build/buoy-kernel`：流式处理内核，按目录偏移逐帧读取，常驻内存与卷大小无关。
  `process --archive A.buoyarc --outdir DIR`；
  `aggregate --events events.csv --outdir DIR`。
- `build/buoy-measure`：对照测量与验收，子命令 `verify` / `split` / `bench` / `all`，
  公共参数 `--root --kernel --report [--env]`。
- 编解码往返与截断自测：`make test`（或 `./build/test_codec`）。

## 生成的归档方案（固定种子 20261209）

`out/campaign/schemes/` 为 4 个正确性方案，每卷 6 浮标 × 36 时段 = 216 成员，
覆盖共享字典被后续成员本地覆写、越界槽引用、长度前缀不符、内层比特流截断、
坏魔数与多成员连续损坏：

- `r20_run2`：畸形占比 20%，连续损坏游程长度 2（需求 3 的 20% 档）。
- `r20_run6`：20% 档 + 连续 6。
- `r50_run2`：50% 档 + 连续 2。
- `r50_run6`：50% 档 + 连续 6，并含与时段边界对齐的整槽损坏（缺测与跨槽恢复起点）。

`out/campaign/perf/` 为 `s24`（约 24 MiB）与 `s200`（约 200 MiB）两档规模，
每档含 `r0`（良构）、`r20`（20% 畸形/连续 6）、`r50`（50% 畸形/连续 6）。

每个方案目录随附真值：`truth_fields.csv`、`truth_refs.csv`、
`truth_member_trust.csv`、`truth_slot_ledger.csv`、`truth_intervals.csv`、
`truth_actions.csv`、`truth_runs.csv`、`scheme.json`。

## 持久账目（值班员可回溯）

内核在 `out/campaign/accounts/<scheme>/` 写出：

- `records.csv`：逐时段字段表（按时刻、浮标排序，含成员状态）。
- `ref_violations.csv`：每个越界引用的成员、块偏移、链位置、槽位、卷内绝对偏移。
- `dict_ref_audit.csv`：全部字典引用及 `shared/local/oob` 解析结果（覆写区分证据）。
- `member_ledger.csv` 与 `ledger.jsonl`：逐成员判定、拒收类别与完整证据。
- `slot_ledger.csv`：逐时段可信权重与 `usable/degraded/missing`。
- `usable_intervals.csv`：可信度加权的可直接通报区间（连续 usable 时段）。
- `action_list.csv`：需补传 `retransmit` 或标缺测 `mark_missing` 的时段、原因与成员。
- `recovery_runs.csv`：连续损坏游程与重新可采信的时刻起点（时段单位）。
- `events.csv`：切分合并用成员事件交换格式；`summary.json`：计数/耗时/峰值 RSS。

## 验收产物与门槛

`out/reports/` 下：

- `gate_report.md/json`：需求 1/2/3/7 逐方案比对（字段差异 0；越界定位一致率 ≥98%；
  覆写误判成员 0；类别与账目差异 0；恢复起点两档 ≥95% 且降幅 ≤3pp）。
- `split_report.md/json`：需求 5，整卷 vs 4/16/64 成员切分 vs 边界/内部切点，差异条目 0。
- `perf_summary.csv`、`perf_runs.csv`、`perf_gates.json`、`perf_report.md`：
  需求 4/8，200 MiB 档耗时倍数 ≤1.8、峰值 RSS ≤1 GiB、50% 相对 20% RSS 增幅 ≤25%
  （每档 3 轮，耗时取中位数，RSS 取 VmHWM 最大）。
- `VERIFICATION_REPORT.md` 总览与最终判定；`measure_console.log` 运行日志；`env.txt` 环境。

格式细则见 `docs/FORMAT.md`。

## 代码结构

- `src/core/common.hpp`：字节序/CRC32/RNG/CSV/JSON/文件/RSS/时间。
- `src/core/codec.*`：比特流 token 链编解码、字典合并、最长匹配压缩。
- `src/core/format.*`：卷/帧/目录序列化、流式读取、成员解析与缺陷分类。
- `src/core/trust.*`：成员事件、时段权重/区间/行动清单/恢复游程、账目视图。
- `src/gen/generator.cpp`：`buoy-gen`；`src/kernel/kernel.cpp`：`buoy-kernel`；
  `src/measure/measure.cpp`：`buoy-measure`；`tests/test_codec.cpp`：自测。
