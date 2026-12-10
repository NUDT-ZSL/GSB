# Energy Ledger Kernel（ELT1）

面向办公楼分项电表季度结算的 C++17 内核。它从原始表底值、乘率和分项标识独立复算时段电量，合并重复登记，识别人工/远传数据源冲突，处置恒定、回退、漏抄、单点和重复登记边界，并在 `±0.5%` 至 `±8%` 六个误差档下重算五个分项的季度占比、趋势、跳变定位与补抄清单。

初始工作区只提供题面 `README.md`，没有挂载既有台账或验收器。因此本工程同时交付：

- `energyledger_core`：解析、精确复算、对账、误差扫描和诊断内核；
- `energy_ledger`：语料生成与全量分析 CLI；
- `energy_tests`：不依赖 GoogleTest 的内置集成测试；
- `energy_gtest`：发现 GoogleTest 时自动构建的 GoogleTest 用例；
- `tools/verify_acceptance.py`：只用 Python 标准库的独立验收器；
- `scripts/run_acceptance.sh`：一键构建、测试、生成台账、分析和验收。

题面原文保存在 `docs/task-spec.md`，协议见 `docs/protocol.md`，命令示例见 `docs/usage.md`。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本使用系统 `/usr/bin/g++` 和 CMake，自动运行 CTest、生成固定种子台账、执行六档全量分析，并调用独立 Python 验收器。成功时最后一行输出：

```text
ACCEPTANCE ALL CHECKS PASSED
```

最新机器上的确定性证据位于：

- `artifacts/runs/energy-report.json`：C++ 内核完整报告；
- `artifacts/runs/acceptance-report.json`：独立验收器逐项结果；
- `artifacts/runs/run-acceptance.log`：一键脚本完整日志。

标准语料规模为 1 栋楼、59 个规范计量点、64 条登记记录、20,992 条读数；每点覆盖 92 天 × 4 个计费时段，共 368 个时段。

## 手动构建

```bash
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DCMAKE_PREFIX_PATH="$HOME/.local/gtest-1.17"
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure
```

若系统未安装 GoogleTest，CMake 会跳过 `energy_gtest`，但 `energy_tests` 仍覆盖十进制精确计算和完整标准语料集成验收。题面声明 GoogleTest 可用；本机当前镜像实际未预装，因此脚本会使用已解包到 `$HOME/.local/gtest-1.17` 的 GTest 1.17。

## 常用命令

```bash
# 生成确定性 ELT1 台账及 ground truth
./build/energy_ledger generate-corpus \
  --out artifacts/corpus/standard --seed 20261211

# 全档位分析并写出 JSON
./build/energy_ledger analyze \
  --ledger artifacts/corpus/standard/ledger.txt \
  --out artifacts/runs/energy-report.json

# 独立验收（会另起一次 CLI 测量墙钟和 VmHWM）
python3 tools/verify_acceptance.py \
  --root "$PWD" \
  --ledger "$PWD/artifacts/corpus/standard/ledger.txt" \
  --truth "$PWD/artifacts/corpus/standard/ground_truth.json" \
  --report "$PWD/artifacts/runs/energy-report.json" \
  --binary "$PWD/build/energy_ledger" \
  --verification-out "$PWD/artifacts/runs/acceptance-report.json"
```

CLI 退出码：`0` 成功且内部检查通过；`3` 分析完成但内部检查发现未解释问题；`2` 参数、文件或协议错误。

## 核心口径

- 时段电量使用精确十进制运算：`E = (reading - prev_reading) × multiplier`；与 `recorded_kwh` 按数值精确比较，不使用浮点容差判定复算一致。
- 同一规范计量点的多条登记先按校表标记、乘率铭牌一致性、序列完整性、回退/非法值罚分和来源稳健性选择唯一登记来源。
- 同一计量点、同一计费时段的多来源记录按相对差异 `> 0.2%` 判定数据源不一致；一致对照记录应完全同值。
- 恒定读数保留零差值贡献；回退和非有限值用同计量点同时段有效中位数补正；整段漏抄按计费时段网格补齐；单点计量保留直接贡献；所有计量点均不删除。
- 误差档为 `0.005, 0.010, 0.020, 0.040, 0.060, 0.080`。每条规范时段按台账 `error_bias` 施加有界误差系数；局部台阶事件关联现场校表校正项后冲回，并保留跳变定位。
- 占比在全部档位重新计算；报告同时给出最终占比、未校正原始响应、趋势方向、单调区间、跳变位置和补采清单。

## 当前标准语料验收结果

| 要求 | 实测结果 | 门槛 |
|---|---:|---:|
| 台账记录精确复算 | 20,991/20,991 | 不一致为 0 |
| 混源冲突召回 | 43/43 = 1.000 | ≥ 0.90 |
| 一致对照误报 | 0 条（22 个对照时段） | ≤ 2 |
| 五分项最大占比偏差 | 0.545 pp | ≤ 1.5 pp |
| 单调响应区间 | 25/25 = 100% | ≥ 70% |
| 未解释大跳变 | 0 处；另定位 1 处已解释台阶 | ≤ 2 |
| 重复登记人工勾稽 | 5/5 = 1.000 | ≥ 0.90 |
| 边界有限性/删除点 | 非有限输出 0、未声明删除 0 | 双零 |
| AC-LIGHT 区分度比值 | 最大档差/最小档差 ≈ 1.039 | ≥ 0.5 |
| 最高占比排序 | 六档均为空调 | 不变 |
| 全档位 CLI 墙钟 | 约 0.12–0.16 s | ≤ 6 s |
| 峰值常驻内存 | 约 48.8 MiB | ≤ 192 MiB |

这些数字由固定种子生成的代表性台账和 `tools/verify_acceptance.py` 独立计算；更换为符合 `docs/protocol.md` 的真实 ELT1 台账后，可直接用同一 CLI 和验收器复算。

## 目录

- `include/energyledger/`：公共类型、精确十进制和报告接口；
- `src/`：解析、内核、生成器、JSON 报告和系统工具；
- `tools/cli_main.cpp`：命令行入口；
- `tools/verify_acceptance.py`：独立验收 oracle；
- `tests/`：内置测试与 GoogleTest；
- `scripts/run_acceptance.sh`：统一验收入口；
- `docs/`：题面、协议和使用说明；
- `artifacts/`：生成语料与报告（语料和运行日志可重新生成）。
