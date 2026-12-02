# 桌游稀有事件保底抽取模拟器

一套可在本机反复运行的确定性抽取、保底核验、频率偏差和参数对比工具。它使用固定种子和整数加权随机，输出逐轮记录、保底触发记录、双口径频率偏差报告、规则符合性清单、参数对比报告和文本时间轴。

## 环境准备

目标环境为 Linux/WSL Ubuntu、Python 3.10+。当前容器已验证 Python 3.14 与 NumPy 2.5；Python 3.10 下 pip 会选择兼容的 NumPy 版本。

```bash
python3 --version
python3 -m pip install -r requirements.txt
```

`requirements.txt` 声明 `numpy>=1.24,<3`。NumPy 用于计数聚合和偏差计算；抽取随机数本身只使用 Python 标准库的整数随机接口，不使用浮点随机数。

## 快速运行

根目录已提供样例事件池 `events.json`、基线保底配置 `guarantee_config.json` 和权重调整表 `events_weight_adjusted.json`。下面命令使用同一固定种子运行基线与权重调整场景，并在基线输出目录生成完整参数对比报告：

```bash
python3 draw_simulator.py run \
  --seed 20261203 \
  --events events.json \
  --threshold 8 \
  --draws 1200 \
  --output-dir output/quickstart/baseline \
  --guarantee-config guarantee_config.json \
  --tolerance 0.20 \
  --timeline-start 1 \
  --timeline-end 96 \
  --compare-events events_weight_adjusted.json \
  --compare-threshold 8 \
  --compare-output-dir output/quickstart/weight_adjusted
```

也可以直接运行一键演示：

```bash
./scripts/run_demo.sh
```

演示脚本会生成权重调整对比、阈值 N=8 与 N=6 对比，运行独立参考核验和全部单元测试。可用环境变量调整：

```bash
SEED=20261203 DRAWS=1200 OUT=output/demo ./scripts/run_demo.sh
```

## 命令行参数

基础运行支持直接传参，无需输入 `run` 子命令；`python3 draw_simulator.py --seed ...` 会自动按 `run` 处理。

| 参数 | 说明 |
|---|---|
| `--seed` | 整数固定种子；相同种子、事件池和参数产生字节一致的记录 |
| `--events` | 事件池 JSON 路径，可为事件数组或 `{"events": [...]}` |
| `--threshold` | 保底阈值 N，必须为正整数 |
| `--draws` | 抽取次数，必须为正整数 |
| `--output-dir` | 结果输出目录 |
| `--guarantee-config` | 可选保底配置，提供 `rare_ids`、`rare_rarity`、`tolerance`、`timeline_width` |
| `--rare-ids` | 逗号分隔的显式稀有事件 ID，覆盖配置和稀有度标签 |
| `--rare-rarity` | 未显式指定 ID 时，按该 `rarity` 标签选择稀有集合，默认 `rare` |
| `--tolerance` | 容差数值，默认 `0.20` |
| `--tolerance-mode` | `relative`（相对期望次数偏差，默认）或 `absolute_frequency`（绝对频率差） |
| `--timeline-start/--timeline-end` | 额外生成局部 `timeline_range.txt`，不影响完整 `timeline.txt` |
| `--compare-events` | 调整后事件池；提供后运行第二次模拟并生成对比报告 |
| `--compare-threshold` | 调整后阈值；不传则沿用基线阈值 |
| `--compare-output-dir` | 调整后运行目录，默认为 `<output-dir>/adjusted` |

查看已有记录的局部时间轴：

```bash
python3 draw_simulator.py timeline \
  --records output/demo/baseline/draw_records.json \
  --events events.json \
  --guarantee-config guarantee_config.json \
  --start 20 \
  --end 80 \
  --width 24
```

## 事件池与配置格式

`events.json` 中每个事件包含整数 `id`、整数 `weight`、非空 `rarity` 和可选 `name`：

```json
[
  {"id": 101, "name": "传说卡牌", "weight": 80, "rarity": "rare"},
  {"id": 1, "name": "银币碎片", "weight": 280, "rarity": "common"},
  {"id": 9001, "name": "已下架事件", "weight": 0, "rarity": "common"}
]
```

权重为 `0` 的事件仍保留在权重快照和图例中，但不会落入随机区间。事件池不能为空，不能有重复 ID 或负权重，且总正权重必须大于 0。

`guarantee_config.json` 示例：

```json
{
  "threshold": 8,
  "rare_rarity": "rare",
  "rare_ids": [101, 102],
  "tolerance": 0.2,
  "tolerance_mode": "relative",
  "timeline_width": 24
}
```

若 `rare_ids` 为空、稀有标签没有匹配事件，或稀有集合没有正权重，程序会记录告警并停用强制保底；计数器仍逐轮记录。此时符合性报告不会把“未强制”判为违规，而是明确标记保底未启用。

## 抽取与保底语义

每轮按当前有效权重构造整数区间 `[0, total_weight)`，调用 `random.Random(seed).randrange(total_weight)` 得到唯一整数，再按事件顺序累加有效权重定位事件。普通轮使用全部基础权重；保底轮只使用稀有集合的基础权重，非稀有事件有效权重记为 0。

计数器记录抽取前和抽取后两个值：

- 初始计数器为 0。
- 抽取到稀有集合中的事件，无论自然出现还是保底强制，计数器清零。
- 普通轮抽到非稀有事件，计数器加一。
- 当抽取前计数器恰好等于 N 时，本轮必须进入保底分支，并从稀有集合按基础权重抽取；触发后计数器清零。
- 因此 N=8 表示连续 8 次非稀有结果后，下一轮为保底轮；样例种子下第一次保底出现在第 28 轮。

## 输出文件

每次 `run` 在输出目录生成：

| 文件 | 内容 |
|---|---|
| `draw_records.json` | 逐次抽取记录数组，包含轮次、分支、强制标记、抽取前后计数器、整数随机值、完整有效权重快照、结果事件等 |
| `frequency_deviation_report.json` / `.md` | 各事件实际次数/频率、无保底与含保底修正的期望次数、绝对/相对偏差、容差标记和差异说明 |
| `compliance_checklist.json` / `.md` | 规则核验状态、全部触发记录、违规轮次、违规类型和当时计数器值 |
| `parameter_comparison.json` / `.md` | 提供对比参数时的前后频率表、触发次数变化、权重变更和首次序列分叉轮次；未提供时生成当前运行说明 |
| `timeline.txt` | 完整文本时间轴、事件简写图例、稀有轮次和触发轮次分布 |
| `timeline_range.txt` | 仅在指定范围时生成的局部时间轴 |
| `guarantee_triggers.json` | 保底触发记录的独立聚合 |
| `run_manifest.json` | 参数、事件池 SHA-256、稀有策略、告警和输出文件清单 |

所有 JSON 均使用固定键顺序和 UTF-8、两空格缩进、末尾换行；报告不含运行时间戳，相同输入可复现字节一致的 `draw_records.json`。

## 理论概率口径

无保底口径假设每轮独立按基础权重抽取：

```text
P_i^0 = w_i / W
E_i^0 = draws × P_i^0
```

含保底修正口径把每轮分为普通轮和保底轮。设 `B` 为当前有限抽取视界内期望保底轮数，`A = draws - B` 为期望普通轮数，`W_R` 为稀有集合基础权重总和，则：

```text
E_i^G = A × w_i/W + B × (w_i/W_R)   （i 属于稀有集合）
E_i^G = A × w_i/W                    （i 不属于稀有集合）
```

`B` 由保底周期的 renewal/Markov 递推精确计算，而不是用实际触发次数冒充理论值。差异来源是：保底轮在计数器达到 N 后将分布从全事件权重替换为稀有子集条件权重，并强制稀有结果；这会提高稀有事件的修正期望、降低普通事件在保底轮中的计数机会。有限起点和截断也使有限视界 `B/draws` 不同于长期稳态触发率。

## 核验与测试

运行单元测试：

```bash
python3 -m unittest discover -s tests -v
```

对任意已生成目录运行独立参考核验：

```bash
python3 scripts/verify_outputs.py output/demo/baseline
python3 scripts/verify_outputs.py output/demo/weight_adjusted
```

独立脚本会重新聚合记录、用单独的状态分布动态规划计算含保底期望、重放计数器和合规规则，并比对报告结果。测试还覆盖字节级复现、零权重事件、空稀有集合、非法输入退出码、子进程入口、对比分叉和时间轴范围。

## 退出码

- `0`：运行和报告生成成功。
- `2`：输入文件、JSON、参数或 CLI 取值错误；错误信息写入标准错误流。
- `1`：其他文件或运行时错误。

## 样例结果摘要

使用 `events.json`、`guarantee_config.json`、种子 `20261203`、N=8、1200 轮时，当前随仓库生成的 `output/demo/baseline` 结果为：

- 合规核验 `PASS`，违规 0 条。
- 保底触发 77 次；独立理论期望保底次数约 75.46，长期稳态保底频率约 6.31%。
- 以 20% 相对偏差容差看，所有事件的含保底修正口径均在容差内。
- 权重调整为 `events_weight_adjusted.json`（N 仍为 8）后，保底触发由 77 次变为 62 次；事件序列首次在第 7 轮分叉，保底标记首次在第 67 轮分叉。
- 阈值由 N=8 改为 N=6 的同种子对比中，保底触发由 77 次变为 115 次；事件序列和保底标记均首次在第 11 轮分叉，详细轮次见 `output/demo/threshold_comparison/n8/parameter_comparison.md`。

这些数字是固定种子样例的一次可复现结果；修改种子、次数、权重或 N 后应重新运行并查看新报告。
