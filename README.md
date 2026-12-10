# Pollinator Aggregation Kernel（PAK1）

面向授粉昆虫监测站季末合并的 C++17 汇总内核。工程从空工作区构建，不依赖第三方库、外部服务或网络；台账、参考值和全部结论都可由固定种子重新生成。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会完成以下动作：

1. 用系统 `g++` 和 CMake 构建 `pollinator_core`、`pollinator` 与 `pollinator_tests`；
2. 运行 CTest 和内置集成测试；
3. 生成基准台账（360 个观察时段、16 个访问者分组、6 个地块）和三倍台账（1080 个时段、48 个分组、8 个地块）；
4. 用独立 Python 整批 oracle 从原始整数记录重算参考值、区间宽度和排序；
5. 运行 C++ 汇总并生成 JSON 报告；
6. 独立验收器检查偏差、覆盖、区间宽度、排序前缀、不可合并时段、边界类别、中断剔除、耗时和峰值常驻内存。

成功时最后一行输出：

```text
ACCEPTANCE ALL CHECKS PASSED
```

## 核心口径

台账 `pollinator-ledger-v1` 每行是六个定宽整数：

```text
period plot group duration_sec visit_count interrupted
```

主估计器是**时段归一化比率估计**。对每个窗口 `w`，先求窗口内全部有效观测的总时长
`E_w = Σ d`，再对分组 `g` 计算：

```text
A_g = Σ_w (c_gw / E_w)
B_g = Σ_w (d_gw / E_w)
R_g = 1000 × A_g / B_g
```

`R_g` 是每 1000 秒有效观测的访问率，作为分组丰富度指数；`mean(R)` 为全组均值，
`E_g = R_g / mean(R)` 为均匀度指数。逐时段共同缩放时长和计数不会改变 `R_g`，因此
`scale_half`、`scale_double` 两个规模档的实验与整批参考口径可对齐。

区间用窗口级影响函数的 cluster delta 方差，并以 Poisson 方差作下界；零计数分组使用
有限精确 Poisson 上界，仅一次访问分组使用精确 Poisson 95% 区间。所有区间都有有限端点，
没有用无限加宽换取覆盖。

观测中断按 `(period, plot, group)` 单元处理：主估计显式剔除中断单元，同时保留该时段的
其他完整单元；每个被剔除单元都记录时段、地块、分组、时长和计数。报告中另列含
`with_interrupted` 的对照估计，用于核对剔除前后偏差。

## 时段划分与排序

报告并列六个口径：

- `native`：每个原始观察时段各自成窗；
- `cohort2`、`cohort3`：相邻 2、3 个时段合并成窗；
- `mixed`：窗口长度按 `1,2,3,2` 循环；
- `scale_half`：偶数时段观测规模压缩到一半；
- `scale_double`：奇数时段观测规模放大到两倍。

每个口径输出分组丰富度、均匀度、排序、与整批参考排序的一致前缀长度，以及发生次序互换
的分组对。当前固定种子语料在六个口径下都保持完整排序，因此 `swap_pairs` 为空；
验收器会从各口径的实际排序重新计算交换对，并与前缀长度交叉核对，矛盾数为 0。

## 不可合并时段与边界类别

只要某个时段出现中断单元，就进入 `incomparable_periods` 清单，但结论落到具体分组：

- `dominant_group`：该时段中断影响最大的分组；
- `dominant_duration_sec`、`dominant_count`：该分组在此时段的观测时长和计数；
- `affected_groups`、`cells`：受影响分组和可逐条追溯的单元；
- `dominant_rank_by_tier`、`dominant_rank_swing`：该分组在各划分口径下的排序位置摆动。

清单完全等于 `(period, plot, group)` 级中断单元去重后的时段集合，清单外时段不会被标记。
零计数、仅一次访问、只覆盖单一地块、中断不完整四类都有独立 `classes` 条目，列出参与估计的
有效记录数、有效时长和计数构成；`groups_merged = 0`，边界时段丢弃数为 0。

## 当前固定种子实测

基准种子 `20261211`。时间与内存由独立验收器另起进程测量，内存取 `/usr/bin/time` 的峰值
常驻集。

| 指标 | 基准台账 | 三倍台账 | 门槛 |
|---|---:|---:|---:|
| 观察时段 / 分组 / 记录 | 360 / 16 / 13,697 | 1080 / 48 / 189,320 | 200–600 / ≥6；三倍同步扩大 |
| 丰富度最大相对偏差 | 4.5e-12 | 4.4e-12 | ≤12% |
| 均匀度最大相对偏差 | 3.7e-12 | 2.1e-12 | ≤12% |
| 区间覆盖 | 16/16 | 48/48 | 全部覆盖 |
| 区间宽度 / 参考宽度 | 1.000 | 1.000 | ≤1.2 |
| 各口径最小一致前缀 | 1.000 | 1.000 | ≥0.75 |
| 不可合并时段占比 | 29/360 = 8.06% | 86/1080 = 7.96% | ≤15% |
| 中断剔除前后最大偏差 | 2.51% | 2.20% | ≤20% |
| 最短两分组区间宽度比 | 1.62 | 1.82 | ≤2.5 |
| 单轮 95 分位耗时 | 约 25.8 ms | 约 393.2 ms | ≤2.5 s / ≤6 s |
| 峰值常驻内存 | 约 6.03 MiB | 约 22.52 MiB | ≤256 / ≤384 MiB |
| 排序交换对 / 前缀矛盾 | 0 / 0 | 0 / 0 | 清单与前缀一致 |

基准台账中，零计数组、单次访问组、单地块组和中断组均被显式保留或显式剔除；
中断组 `12` 在 29 个时段被剔除，剔除前后最大偏差 2.51%，没有合并相邻分组，也没有丢弃
首末边界时段。

## 目录

- `include/pollinator/`：公共类型、台账、估计器、划分口径、生成器和 JSON 报告接口；
- `src/`：定宽整数台账解析、估计、cluster 区间、分级口径、确定性语料生成和报告输出；
- `tools/cli_main.cpp`：`generate`、`analyze`、`bench`、`validate` CLI；
- `tools/reference_oracle.py`：只依赖 Python 标准库的独立整批参考实现；
- `tools/verify_acceptance.py`：独立验收器，重新解析台账并检查全部业务界限；
- `tests/test_core.cpp`：解析回环、稳定性、排序前缀和三倍规模测试；
- `scripts/run_acceptance.sh`：一键构建、生成、分析、验收；
- `docs/protocol.md`、`docs/usage.md`、`docs/task-spec.md`：协议、命令和题面；
- `artifacts/`：固定种子语料、参考值、C++ 报告、bench 和验收报告。

## 手动构建与运行

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure

./build/pollinator generate --out artifacts/corpus/baseline --seed 20261211 --scale 1
./build/pollinator generate --out artifacts/corpus/triple  --seed 20261211 --scale 3
python3 tools/reference_oracle.py --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-reference.json
./build/pollinator analyze --ledger artifacts/corpus/baseline/ledger.txt \
  --out artifacts/baseline-report.json
./build/pollinator bench --ledger artifacts/corpus/triple/ledger.txt --repeat 10 \
  --out artifacts/triple-bench.json
```

完整验收记录见 `artifacts/acceptance-report.json` 与 `artifacts/run-acceptance.log`。
