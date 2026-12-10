# 量具重复性试验测量系统可比性裁定内核（gsb-gauge）

面向季末量具重复性试验复核的本地裁定组件。输入按轮次组织的重复测量记录与独立
工件真值台账，输出逐轮测量系统可比性结论、位置归属（主导操作者 / 受影响工件 /
量程档位）、条件留痕、逐工件逐轮相邻可分辨与放行清单、重复编入工件一致性核对、
极端读数与缺失配对标记，以及覆盖题面八项业务约束的验收指标。

技术栈为 C++17 + CMake，零第三方依赖，`g++` 与 `cmake` 即可构建，运行不访问网络。

## 关于输入数据

基线仓库只包含题面 `README`，没有随仓库附带数据文件。本组件因此提供一个确定性的
数据生成器 `gsb_gen`，按题面描述构造同结构本地数据：10 轮连续采集、三班操作者
轮换、后段量程档位更换、若干标称值极接近的相邻工件、一件跨两个批次重复编入的
工件、每单元 2–3 次重复且含缺失配对、少量极端读数，以及独立真值台账（标定值与
扩展不确定度）。固定种子 `20261210`，重复生成字节级一致。生成结果放在
`data/`，其中 `trials.json` 与 `truth_ledger.json` 就是组件的正式输入；
`ground_truth.json` 只是测试夹具的注入清单，裁定内核从不读取它。

裁定内核是格式驱动的：把题面“按题面格式整理的本地数据”放到任意目录，按下面的
Schema 提供两个 JSON 文件（键名同时接受英文与题面中文别名），即可对真实数据
裁定；`gsb_accept` 的 10 件/40 件同结构输入验证与 `gsb_tests` 也覆盖了
加载与一致性规则。

## 一键构建与验收

```bash
bash build.sh          # 探测可用 C++ 编译器并执行 cmake -S . -B build + 构建
bash scripts/verify.sh # 构建 -> 生成 data/ -> 裁定 -> 单测 -> ctest -> 闸门验收 -> 时间/内存探针
```

`build.sh` 会用真实编译测试挑选编译器；当 PATH 上的 `g++` 是指向已失效工具链的
包装脚本时，自动改用 `/usr/bin/g++`（本机为 g++ 15.2）。也可以手动：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
./build/gsb_gen --parts 10 --seed 20261210 --out data
./build/gsb_adjudicate --data data --outdir reports
./build/gsb_tests
ctest --test-dir build --output-on-failure
./build/gsb_accept --workdir build/accept-work --out artifacts/acceptance_report.json
```

常用 CLI：

```bash
# 目录模式：读取 <dir>/trials.json 与 <dir>/truth_ledger.json
./build/gsb_adjudicate --data data --outdir reports
# 显式文件模式（台账路径可省略，若 trials.json 内嵌 ledger 字段）
./build/gsb_adjudicate --trials data/trials.json --ledger data/truth_ledger.json --outdir reports
# 生成 40 件同结构输入
./build/gsb_gen --parts 40 --rounds 10 --seed 20261210 --out build/probe/n40-data
```

## 输入 Schema

`trials.json`（`schema: "gsb-gauge-trials/1"`）：

```json
{
  "schema": "gsb-gauge-trials/1",
  "unit": "mm",
  "rounds": [
    {
      "round_id": "R01",
      "batch_id": "LOT-A-26Q4",
      "operators": ["OP-A"],
      "range_gears": ["G25"],
      "range_nominal_mm": 25.0,
      "part_ids": ["WA-01", "WA-02"],
      "cells": [
        {
          "part_id": "WA-01",
          "operator": "OP-A",
          "range_gear": "G25",
          "range_nominal_mm": 25.0,
          "order_index": 1,
          "planned_replicates": 3,
          "values": [10.01, 9.99, null]
        }
      ]
    }
  ]
}
```

- `values` 按计划重复次数排列，数值为测量值，`null` 表示该次记录缺失；整对缺失
  用全 `null` 或空读数表示。加载器同时接受扁平 `records`（每条一次测量）与
  中文键名（`轮次标识`、`操作者编号`、`工件编号`、`量程档位`、`测量顺序序号`、
  `测量值`、`批次` 等）。
- 单元可携带自己的 `operator` / `range_gear` / `batch_id`，因此一轮内出现多
  操作者、多档位或跨批次记录也能处理；轮次级字段作为缺省。

`truth_ledger.json`（`schema: "gsb-truth-ledger/1"`）：

```json
{
  "schema": "gsb-truth-ledger/1",
  "unit": "mm",
  "ledger": [
    {"part_id": "WA-01", "calibrated_value": 10.000,
     "calibration_uncertainty": 0.010, "coverage_factor": 2.0}
  ]
}
```

`calibration_uncertainty` 为扩展不确定度 U，`coverage_factor` 默认 2；内核使用
标准不确定度 U/k 参与台账对照。

## 输出清单（`reports/`）

- `round_verdicts.json`：逐轮裁定。含轮次标识、批次、操作者组合、量程档位、
  工件数量与台账值域、裁定（`comparable` / `retest_required` /
  `not_comparable`）、对台账的条件偏移、轮内稳健重复标准差、主导来源
  （`operator` / `range_gear` / `data_quality` / `none`）、`dominant_operator`、
  `affected_parts`、`affected_gears`、原因与单轮耗时。
- `condition_trace.jsonl`：每行一轮的“试验条件 + 裁定”成对留痕，供跨季复核
  判断结论变化来自测量条件还是系统本身。
- `part_verdicts.json`：逐工件 × 逐轮的稳健中心、条件校正中心、相对台账偏差、
  总体放行（`release` / `conditional_release` / `retest` / `hold`）、需重测原因，
  以及相对台账顺序中左右相邻工件的完整判定：台账间距、原始/校正间距、不确定度、
  单轮 z 与系统尺度 z、单轮朴素可分辨、官方裁定、方向是否正确、台账检出限。
- `duplicate_parts.json`：跨批次重复编入工件的每个批次位置（轮次、可比性、放行、
  原始/校正中心、台账偏差、标记）、一致性状态与 `unmarked_inconsistency`。
- `quality_flags.json`：全部极端读数（含稳健 z 与处理方式）与缺失配对
  （计划/实有次数、类型），以及处理策略声明：保留留痕、稳健裁定、不静默删除、
  不按默认值补测。
- `batch_summary.json`：批次总裁定、计数、条件效应分解、性能（总耗时、单轮 p95、
  进程峰值 RSS）、输入槽位与实有读数计数。
- `adjudication_report.md`：面向质检员的中文报告，含逐轮归属表、效应分解、
  重复核对、质量标记、逐工件清单与接近对两层判定矩阵。

`artifacts/acceptance_report.json` 由 `gsb_accept` 独立计算，是八项约束的
量化验收证据；`build/accept-work/n10|n40/reports/` 是验收进程内子进程产出的
同款报告。

## 裁定方法

1. 单元位置用重复值中位数（对单个极端读数崩溃点高），轮内重复尺度用“单元均值
   残差的稳健 MAD”为主、重复极差/d2（n=2→1.128，n=3→1.693）为辅，避免小样本
   中位数残差把尺度估小。
2. 以台账标定值为独立锚点，对 `单元稳健中心 − 台账值` 做稳健加性分解：以出现
   最多的档位为参考档（偏移 0），先在参考档内估计各操作者偏移，再估计各档位偏移；
   残差稳健 σ 作为拟合质量。该分解把“换档整体偏移”和“操作者轮换方向反转”
   定位到具体操作者与档位。
3. 逐轮可比性由条件偏移、轮内稳健 σ、可用单元比例与质量关键度按固定容差裁定
   （容差集中在 `src/data.hpp`：偏移 0.040 mm、σ 0.055 mm 为需重测线，
   0.300 mm / 0.090 mm 为不可比线，可用比例 0.60）。含极端/缺失的轮次仍给出
   确定裁定，受影响工件进入清单与重测范围。
4. 相邻工件可分辨采用两层结论：单轮朴素检验用该轮 σ 与实际重复次数的中位数
   标准误（系数 1.2533）和 z≥2；官方裁定改用全研究估计的系统尺度，并要求
   台账间距超过系统检出限且系统尺度 z≥2。接近到系统分辨限以下的相邻对稳定判
   不可分辨，明显间距对稳定可分辨，从根因上控制换档/轮换边界的结论翻转，而不是
   统一抬高门槛。
5. 重复编入一致性规则：同一工件出现在 ≥2 个批次时，逐批次给出可比性与放行；
   两处结论一致且校正后均与台账一致则 `agreed_release`；否则把两处同时置为
   `retest` 并记 `both_marked_retest`，内核结构上保证 `unmarked_inconsistency=0`。

## 确定性夹具与已验证结果（种子 20261210）

10 件/轮结构的条件时间线：R01–R04 为 OP-A / G25 完好基线；R05 轮换到 OP-B
（偏移约 −0.070 mm）；R06 进入批次 LOT-B 仍为 OP-B；R07 轮换到 OP-C
（约 +0.055 mm）；R08–R10 更换到 G100 档位（档位偏移约 +0.150 mm，重复 σ
由 0.035 增至 0.075 mm）。三个条件更换边界为 R04→R05（操作者）、
R06→R07（操作者）、R07→R08（档位）。夹具含 7 条极端读数（其中 1 条落在
重复工件 WP-004 的 R09）与 6 个缺失配对（含 R09 整对缺失、R10 整对缺失等）；
WP-004 是两个批次面板唯一共享的工件，其台账真值 12.000 mm，在两个面板中都
被标称间距 0.05–0.065 mm 的近邻包围。

在当前环境实测（`bash scripts/verify.sh`，g++ 15.2，24 核）：

- 逐轮结论与独立台账核对口径一致 10/10（100%，要求 ≥90%）；R01–R04 完好轮
  误判失效 0 轮（要求 ≤1）。
- 三个条件更换边界的相邻工件结论翻转均为 0 个工件（上限为总工件数 10%，
  即 ≤1）；40 件结构同样为 0。
- 可继续放行工件 18 件，台账按系统检出限支持 18 件（WP-004 因跨批次规则两处
  均标记需重测）；40 件结构为 78/78；大间距相邻对官方可分辨率 1.00，不存在
  靠抬高门槛使全部不可分辨的情况。
- 重复工件 WP-004 两处均为 `both_marked_retest`，未标记不一致 0；7/7 极端
  读数与 6/6 缺失配对全部在结果中标注，10 轮均有确定裁定。
- 单轮裁定 p95（最近秩）约 0.03–0.2 ms（限值 900 ms）；全部 10 轮判定计算
  耗时约 0.3–0.4 ms，CLI 进程墙钟约 0.01 s 量级（限值 120 s）。
- 裁定进程峰值常驻约 3.5–6 MiB（`getrusage` 与 `/usr/bin/time -v` 两个口径，
  限值 192 MiB）；10→40 件峰值内存增幅在 1.2–1.74 倍之间（验收子进程
  `getrusage` 口径约 1.24 倍，`/usr/bin/time -v` 口径 6096→10592 KiB
  约 1.74 倍，限值 2.0），未跳过任何轮次或工件。
- `gsb_tests` 94 项断言全部通过（统计、JSON、夹具世界、闸门、加载往返、重复冲突
  规则，以及 5 个随机种子的稳健性）；CTest 2/2 通过。

## 代码结构

- `src/jsonmini.hpp`：零依赖 JSON 解析/序列化。
- `src/data.hpp`：领域结构与判定容差常量。
- `src/stats.{hpp,cpp}`：确定性随机流、中位数/MAD/分位数、重复尺度估计。
- `src/loader.cpp`：JSON/别名加载与文件读写。
- `src/generator.{hpp,cpp}`：确定性数据集与注入清单生成、落盘。
- `src/reference.{hpp,cpp}`：独立台账核对口径、边界翻转分析、八项闸门指标。
- `src/adjudicator.{hpp,cpp}`：条件分解、逐轮/逐工件裁定、重复一致性规则。
- `src/report.cpp`：全部 JSONL/JSON/Markdown 输出。
- `src/cli_*.cpp`：`gsb_adjudicate`、`gsb_gen`、`gsb_tests`、`gsb_accept`。
- `scripts/verify.sh`：一键构建与全量验收；`build.sh`：编译器探测与构建。
