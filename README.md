# GSB 高山宇宙线饱和截断补偿内核

这是一个可审计、可复现的 C++17/CMake 批处理内核，用于把饱和截断探测时段并入长期累计曝光。它不删除截断时段，也不使用固定放大系数；而是对每个副本拟合带右删失的 Poisson 似然，再从条件尾分布重建被截断计数。

当前工作区已包含确定性的同源重复副本、独立未截断参照时段和边界夹具，并完成实际验收：

| 验收项 | 实测 | 界限 |
|---|---:|---:|
| 补偿后副本间相对漂移 | 0.3792% | 0.8% |
| 分段经验分位最大偏差 | 1.9417% | 3% |
| 尾部贡献相对偏差 | 1.0677% | 5% |
| 截断比例 >30% 时段尾部偏差 | 0.8375% | 5%（未放宽） |
| 批处理/逐时段顺序基线耗时 | 3.193× | 3.0×，或按互换规则不超过 4.0× |
| 峰值 RSS/输入字节 | 1.178× | 3.193× 时互换上限 1.400× |
| 发布结论 | `publish` | 全部共同达标 |

完整实测见 `docs/ACCEPTANCE.md`，方法口径见 `docs/METHOD.md`，机器可读的完整结果在 `fixtures/main/result.json`。
小体积验收摘要另见 `artifacts/acceptance_summary.json`。

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure
```

GoogleTest 优先使用系统安装；若系统未提供，则使用 `third_party/googletest` 的可离线构建副本。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会重新构建、生成 `main/perf/edge` 夹具、运行逐时段单线程基线、运行补偿批处理并启用 `--require-publish`，最后运行边界测试。任何统计或性能门槛不满足都会以非零状态退出。

## 直接运行

```bash
./build/gsb_compensate --config fixtures/main/campaign.ini \
  --baseline-time-ms <顺序基线毫秒数> \
  --require-publish
```

输出：

- JSON：逐时段账目、显式不可信时段清单、逐分段累计量、尾部贡献、漂移区间与来源、受影响段清单、稳定性记录、性能与发布结论。
- 可选 CSV：`--ledger-csv <path>`；逐时段审计账目。

顺序基线可单独测量：

```bash
./build/gsb_sequential_baseline \
  --config fixtures/main/campaign.ini \
  --output fixtures/main/baseline.json
```

基线输出 `elapsed_ms`，把它传给 `--baseline-time-ms` 即可让补偿内核在同一输入上做性能判定和有限的耗时/内存互换。

## 输入 CSV

`observations.csv` 必需列：

```csv
copy_id,interval_id,start_s,end_s,event_count,exposure_s,saturation_cap,saturated,delivery_sequence
```

- `copy_id`：重复实验副本标识。
- `interval_id`：探测时段标识；同一副本内重复投递按该列识别。
- `start_s/end_s`：时段物理边界，秒。
- `event_count`：饱和时记录为 `saturation_cap`。
- `exposure_s`：有效曝光，必须有限且严格大于零；不得超过物理时长。
- `saturation_cap`：饱和上限；未饱和行也应提供，以便量化参照匹配。
- `saturated`：`1/0` 或 `true/false`。饱和行必须满足 `event_count == saturation_cap`。
- `delivery_sequence`：可选投递序号；同 ID 同载荷视为重复投递，同 ID 异载荷视为冲突。

`reference.csv` 列：

```csv
reference_id,exposure_s,event_count,saturation_cap
```

参照时段必须未截断，允许 `event_count > saturation_cap`。尾部比较只在同一 `saturation_cap` 下、按曝光长度的条件尾样本计算。

## 配置

```ini
[input]
observations=observations.csv
reference=reference.csv

[output]
json=result.json
ledger_csv=ledger.csv

[campaign]
max_drift_relative=0.008
max_quantile_relative=0.03
max_tail_relative=0.05
max_time_ratio=3.0
max_memory_ratio=1.5
hard_max_time_ratio=4.0
hard_max_memory_ratio=1.9
time_swap_step=0.3
memory_swap_step=0.1
min_tail_correction_fraction=0.01
quantiles=0.10,0.20,0.30,0.40,0.50,0.60,0.70,0.80,0.90
require_performance_evidence=true

[copy.A]
exposure_lengths_s=1.0
boundaries_s=0,5600,11200,16800,22400,28000
```

相对路径以配置文件所在目录为基准。每个副本的分段边界随结论一并输出，确保副本漂移不是不同分段口径混算的结果。

## 发布判定

只有以下条件同时成立才输出 `publish`：

- 所有副本都有有限率估计，补偿后相对漂移不超过配置上限，且不呈随副本序号的单调抬升。
- 每个分段与匹配曝光的独立未截断参照在经验分位上的最大相对偏差不超过上限。
- 每个饱和组的尾部贡献与独立参照相对偏差不超过上限；`>30%` 组不设额外宽容。
- 补偿幅度未被压低到配置的最小尾修正比例以下。
- 若要求性能证据，耗时与峰值内存满足基础界限或耗时的有限互换。
- 所有输出累计量有限；没有全饱和或不可识别副本导致率缺失。

边界输入不会被静默吞掉：全饱和、单短曝光饱和、饱和时段内部分段边界、零曝光、重复/冲突投递都会进入逐时段账目、不可信清单和稳定性记录，累计量保持有限数值。

## 目录

```text
include/gsb/compensation.hpp   公共接口与报告结构
src/compensation.cpp           解析、删失似然、尾重建、分段与诊断
src/main.cpp                   补偿 CLI
src/sequential_baseline.cpp    逐时段单线程基线
tools/generate_fixtures.cpp    确定性副本、参照与边界夹具生成器
tests/compensation_test.cpp    GoogleTest 单元/端到端/边界测试
scripts/run_acceptance.sh      一键重建与验收
fixtures/main/                 主副本、参照、配置与完整结果
fixtures/edge/                 边界夹具与明确拒绝结论
docs/METHOD.md                 统计与判定口径
docs/ACCEPTANCE.md             实测记录与复验命令
```
