# 湿地声学分层抽样诊断内核 — 交付说明

本工程在 Linux/WSL、C++17、CMake 与 GoogleTest 下实现了一套可离线复现的城市湿地声学监测季报诊断内核。它不依赖线上站点或付费资源；语料、观察方案、全量顺序对照和验收指标均由本地脚本构造与核对。

## 一键验证

```bash
bash scripts/build.sh
python3 scripts/run_acceptance.py
```

也可以直接运行一站式入口（自动构建并验收）：

```bash
bash scripts/run_acceptance.sh
```

`scripts/run_acceptance.py` 会在缺少构建产物时自动调用构建脚本。完整报告写入 `artifacts/acceptance_report.json`；可复现示例语料与结果位于 `examples/quarterly_wetland_demo/`。

也可以只运行单元测试：

```bash
ctest --test-dir build --output-on-failure
./build/acoustic_tests
```

## 可执行程序

- `acoustic_gen`：生成确定性上报流水、完整顺序语料、方案集、目录/权重和注入真值。
- `acoustic_diagnose`：读取上报流水与观察方案，输出逐轮估计、稳定系数、漂移事件、逐分层账目、延迟/代表性归因、可采信区间和补采名单。
- `acoustic_baseline`：独立扫描 `full_sequence.csv`，按文件顺序聚合全量顺序真值，并给出 HF7 分位。
- `acoustic_tests`：GoogleTest 单元与端到端回归。

典型调用：

```bash
./build/acoustic_gen --out-dir work/demo \
  --seed 20261210 --rounds 24 --stations 10 \
  --delay-slices riparian_forest|night --delay-ms 180000 \
  --delay-impact 8 --drift-site core_marsh --change-round 13 --drift-delta 0.05

./build/acoustic_diagnose \
  --reports work/demo/reports.csv \
  --schemes work/demo/schemes.csv \
  --catalog work/demo/catalog.csv \
  --weights work/demo/weights.csv \
  --out work/demo/quarterly_diagnostic.json

./build/acoustic_baseline \
  --full-sequence work/demo/full_sequence.csv \
  --out work/demo/full_order_baseline.json
```

## 输入契约

`reports.csv` 使用 UTF-8 CSV，首行为表头。核心列支持英文规范名和中文别名：

| 规范列 | 含义 |
|---|---|
| `record_id` | 流水记录标识 |
| `station_id` | 站点标识 |
| `site_type` | 站点类型分层 |
| `time_band` | 时段分层 |
| `round` | 上报/观测轮次编号 |
| `delay_ms` | 观测延迟毫秒 |
| `effective_duration_s` | 单轮录音有效时长（秒） |
| `rare_calls` | 稀有物种鸣声计数 |
| `total_calls` | 总有效鸣声计数 |
| `backfill` | 是否补采记录（`true/1/是/补采`） |

`schemes.csv` 列：`scheme_id,stratification,round_order,weight_mode,description`。生成器默认给出 3 种分层口径（`cross_design`、`time_group_calibrated`、`station_cluster_calibrated`）与 3 种轮次次序（`ascending`、`descending`、`wave_parity`）的 9 个组合。

`catalog.csv` 列出全部应存在的 `site_type,time_band,prior_rate`，使整季零上报分层不会从输出中消失。`weights.csv` 提供 `target_weight` 与可选 `prior_rate`，用于把时段/站点簇口径回收回原始目标尺度。

## 统计与诊断口径

1. **流式聚合**：诊断程序逐行读取 CSV，按 `(round, site_type, time_band)` 聚合计数、时长、延迟和补采拆分；不保存原始行，输出 JSON 采用流式写入，避免大型 DOM 双倍内存。
2. **回收权重/尺度校正**：对固定高延迟切片，使用同延迟档内“普通上报 vs 补采记录”的率比作为校准点，按有效样本量加权拟合随轮次恢复的曲线；校正普通稀有计数后与补采计数合并。未校准时保持原始率，并在 `warnings` 与归因中标记可判定性。
3. **原始尺度换算**：每个 `(round, site_type)` 按配置的目标时段权重加权各切片校正率；同时保留原始池化率、校正率和 9 个方案值。最终共识取方案中位数，枚举次序不影响规范排序后的结论。
4. **分位结论**：所有分位使用 Hyndman–Fan type 7 线性插值；单值样本所有分位等于该值，空样本输出 `defined=false`。零总计数轮次使用同站点已观测轮次中位数；整季无报告站点使用目录先验，并明确标记 `prior_only`，不会输出 NaN/Infinity。
5. **漂移定位**：对校准后的 `(rare,total)` 序列扫描单一持续向上阶跃，使用二项对数似然增益、最小效应和最小增益阈值；选择增益最大的切分点作为首次漂移轮次。切片级使用同一变更点前后统计与独立切片变点检验，按似然增益、效应和加权位移计算责任分。
6. **来源账目**：`round_accounts` 对每个轮次、每个站点类型列出全部时段切片的原始率、校正率、计数、权重、贡献、前后率、位移、似然增益、责任分、轮次范围和证据；漂移事件的 `contributions` 与 `responsible_slices` 可由同一输入重算。
7. **偏差归因**：`delay_attributions` 区分固定延迟造成的早轮低估；`representativeness_attributions` 比较目标权重与实际上报呼叫份额，识别时段欠采样/权重错配；真实阶跃由漂移事件和校正后仍存在的持续增益支持。
8. **补采名单**：P0 为整季零上报或单观测切片；P1 为真实持续漂移的责任切片；P2 为延迟校准和时段代表性偏差切片。合并同一站点的切片、轮次和原因并按优先级排序。

## 输出关键字段

- `site_series[].rounds[]`：逐轮 `raw_ratio`、`estimate`、`corrected_ratio`、`stabilized_ratio`、`scheme_estimates`、`stability_coefficient`、`acceptable`、`acceptance_status`、分位。
- `drift_events[]`：首次轮次、前后率、效应、增益、置信度、责任切片和完整贡献账目。
- `round_accounts[]`：每轮逐分层漂移来源账目与判定依据。
- `delay_attributions[]` / `representativeness_attributions[]`：延迟与代表性偏差名单、轮次范围和量化估计。
- `acceptable_intervals[]`：按站点合并的可采信连续轮次区间。
- `recollect_list[]`：补采站点、切片、轮次、优先级、原因和动作。
- `edge_diagnosis`：轮次数、目录切片数、零季节点、零计数轮和单观测切片计数。
- `runtime`：内核墙钟与进程峰值 RSS；完整进程峰值另由验收脚本通过 `/usr/bin/time -v` 测量。

## 本地验收覆盖与最新结果

`scripts/run_acceptance.py` 构造并运行以下套件（固定种子，可重复）：

- 12 个无注入对照种子：不得出现漂移；逐轮偏差与方案一致性检查。
- 16 个常规注入 + 4 个弱信号注入种子：漂移目标为站点类型全域切片，并注入一个独立固定延迟切片；统计首次轮次 ±1 命中率、责任切片集合精确率/F1、延迟名单匹配。
- 12 个劣化种子：延迟切片占 12 个规范切片中的 6 个，降低每轮计数规模；检查方案差异、漂移命中率、硬偏差和 RSS。
- 边界语料：R=3 小于 13 个目录切片、整季零上报站点、全局零计数轮、单一整季观测切片、零稀有计数层。
- 确定性：同一输入连续 3 次的核心结论 deep-equal；反转 `schemes.csv` 枚举次序后规范结论一致；5 次大体量运行耗时波动。
- 资源：诊断/独立基线外部墙钟比、完整进程 RSS、R24→R48 轮次翻倍的外部峰值 RSS 增长，以及 R192/519k 上报行规模的峰值 RSS。

最近一次 `artifacts/acceptance_report.json` 的结果：

| 套件 | 结果 |
|---|---:|
| 无注入对照 | 12/12 无漂移；最大绝对偏差 0.469 pp；中位偏差最大 0.057 pp |
| 常规+弱信号注入 | 20/20 漂移命中 ±1；责任切片精确率/F1=100%；延迟名单匹配 100%；最大偏差 0.617 pp |
| 劣化配置 | 12/12 漂移命中；方案相对差约 0；最大偏差 0.870 pp；中位偏差最大 0.118 pp |
| 边界情形 | 正常完成；单切片计数=1、零季节点=1、零计数轮=1；最大偏差 0.222 pp |
| 重复与重排 | 三轮核心字段一致；方案枚举反转后一致；5 次 R192 压力运行的耗时相对中位最大偏差 7.6%（阈值 15%；极差/中位 12.7%，CV 5.1%） |
| 资源 | 诊断/基线墙钟中位数比约 1.48x（阈值 3x）；R24→R48 RSS 5364→6136 KiB，增长 1.14x（阈值 1.2）；519k 行压力语料完整进程峰值约 16.5 MiB（上限 128 MiB） |
| GoogleTest | 全部通过 |

这些数值来自本仓库自带的确定性合成语料和同一构建，证明内核在题述统计与资源门槛下的行为；接入真实流水时应保留原始 CSV、方案配置和结果 JSON，并可用同一命令重算账目。

## 设计边界

- 验收生成器的 `truth_site_round.csv`/`full_sequence.csv` 是本地独立全量顺序对照，诊断程序本身不读取真值或注入标签。
- 漂移检测器默认识别持续向上阶跃；若真实业务需要向下变化或渐变，可在 `findPersistentStep` 与配置阈值中扩展，并重新运行蒙特卡洛验收。
- 当前内存倍增验收覆盖主目标区间 R24→R48 和 519k 行压力语料；内核采用流式读取/输出，但完整结构化结论仍按轮次保留以便输出逐轮账目。若未来轮次规模达到数万以上，应把 `round_accounts` 改为分块 JSON 输出或增加滚动归档。
