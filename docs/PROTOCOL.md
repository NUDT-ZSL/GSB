# CellLab 本地观测资料协议

本项目没有依赖外部数据服务。当前交付的标准输入是一个批次目录，包含 UTF-8 CSV 与少量键值/JSON 资料；`celllab_generate` 会生成完全符合该协议的固定种子语料。若接入已有本地记录，可将字段映射到下列列名，解析器同时接受若干常见别名。

## 目录

```text
batch-dir/
├── observations.csv   # 必需：每个“孔 × 观测编排”一行；合并片段也可由 merges.csv 提供
├── schemes.csv        # 可选：编排清单、角色、容量和状态
├── history.csv        # 可选：历史传代增量与累计汇总
├── config.csv         # 可选：batch_id、previous_cumulative、reported_current_cumulative 等
├── merges.csv         # 可选：边界计数并入其他孔位的逐条转移
├── exclusions.csv     # 可选：被排除的零容量/重复记录及其单独口径
└── truth.json         # 仅生成器/验收使用；真实诊断不依赖该文件
```

`celllab_diagnose --input batch-dir` 读取目录；也支持 `--input path/to/observations.csv`，此时辅助文件从 CSV 所在目录读取。

## `observations.csv`

标准列：

| 列 | 类型 | 含义 |
| --- | --- | --- |
| `record_id` | string | 计数记录唯一标识；查询和台账按此回读 |
| `scheme_id` | string | 观测编排标识，如 `S01_FULL_D1_C1`；同一批至少 6 个完整编排 |
| `plate_id` | string | 培养板标识，如 `P01` |
| `well_id` | string | 孔位标识，如 `A01` |
| `well_index` | int | 可选的紧凑孔序号；生成器按 `0..N-1` 写入，用于低内存 ID 映射 |
| `count` | integer | 该记录的增殖细胞计数 |
| `area` | number | 有效孔面积 |
| `fields` | number/integer | 有效视野数 |
| `dilution_id` | string | 稀释档位，如 `D1`、`D10` |
| `scale_id` | string | 计数尺度组合，如 `C1`、`C4` |
| `dilution_factor` | number | 稀释换算乘数，例如 10 倍稀释记 `10` |
| `scale_factor` | number | 计数尺度换算乘数 |
| `status` | string | `valid`、`zero`、`capped_boundary` 等；包含 `cap` 时也会识别截顶 |
| `cap` | integer | 边界/仪器截顶值；为空表示未截顶 |
| `capped` | bool | 可选显式截顶标记 |
| `field_ids` | `;` 分隔 | 各有效视野 ID，如 `F01;F02` |
| `field_counts` | `;` 分隔 | 各视野计数，顺序与 `field_ids` 对齐，总和等于 `count` |

没有 `field_ids/field_counts` 时，内核仍按 `fields` 生成 `F01..Fnn` 的等权视野归属，并在台账中标记 `equal_effective_field_share`。

解析器接受的常见别名字段包括 `id`、`observation_id`、`scheme`、`arrangement_id`、`plate`、`well`、`cell_count`、`effective_area`、`effective_fields`、`dilution_weight`、`scale_multiplier` 等。

## `schemes.csv`

列：`scheme_id,role,status,covered_wells,capacity,note`。

标准语料包含 8 个编排：

- `S01_FULL_D1_C1` 至 `S06_FULL_D10_C4`：6 个完整编排，覆盖全部孔，并使用 6 种稀释/尺度组合、4 个稀释档位和 3 个计数尺度；
- `S07_SINGLE_MIN`：仅覆盖 `P01/A01`，面积 120、视野数 1，代表最小正容量编排；
- `S08_EMPTY`：无观测行，`status=empty_capacity_zero`，代表零有效容量空编排。

空编排不产生比值，但始终出现在 `scheme_summary` 和验收覆盖检查中；单孔编排参与 `P01/A01` 的跨编排极差。

## `history.csv` 与 `config.csv`

`history.csv` 列：`generation,batch_increment,cumulative,note`。生成器写入 6 代一致链；故障语料会把第 6 代累计值单向抬高 2% 的原始计数总量，用于验证 `HISTORY_CHAIN_DRIFT`。

`config.csv` 是 `key,value`：

- `batch_id`
- `current_generation` / `previous_generation`
- `previous_cumulative`
- `reported_current_cumulative`
- `seed`、`case`

若没有 `config.csv`，内核使用历史末行累计值并以当前诊断增量构造衔接对照。

## `merges.csv`

列：`merge_id,scheme_id,target_plate_id,target_well_id,source_plate_id,source_well_id,well_index,count,area,fields,dilution_id,scale_id,dilution_factor,scale_factor,reason`。

每条合并作为一个带 `is_merge=true` 的观测参与目标孔/编排加权，同时在 `quality_ledger.merged_counts` 和归属台账中保留来源孔、目标孔、独立比值与权重。验收要求每条合并的独立口径相对生成真值偏差不超过 0.5%。

## `exclusions.csv`

列与观测记录相近，并增加 `reason`、`status`、`duplicate_of`。标准语料包含：

- `EX-001`：`S08_EMPTY/P00/Z00` 的零容量记录，面积和视野数均为 0；
- `EX-002`：与首条 `S01` 记录同口径的重复计数，因重复而排除。

排除项不进入加权和累计，但逐条出现在 `quality_ledger.excluded`，并输出 `standalone_ratio`。

## 输出

`report.json` 的主要字段：

- `weighting_protocol`：公式文字和极差口径；
- `runtime`：墙钟秒数、进程 CPU 秒数和 `getrusage` 峰值 RSS KiB；
- `input_counts`：记录数、合并数、唯一孔数、原始计数总量；
- `plate_scheme_ratios`：每个 `(plate_id,scheme_id)` 的调整和、容量和与加权比；
- `well_cross_summary`：孔数、失败数、最大 `range_over_min`、完整 JSONL 路径；
- `scheme_summary`：每编排记录数、因子、调整总量、容量总量、加权比和标准化累计量；
- `passage_reconciliation`：历史行、前一代累计、当前裁定增量、投影/上报当前累计、链误差、衔接误差、稀释偏差及门限布尔值；
- `extreme_batch`：零孔数、零贡献、截顶孔/记录数和裁定放行累计量；
- `censor_corrections`：每条截顶编排的原始比、校正比和依据；
- `quality_ledger`：排除项与合并项；
- `review_items`：排序后的复核条目；
- `cross_scheme_disagreements`：仅超门限孔位；
- `release`：`decision`、`batch_gate_pass`、`release_count`、`release_list`、`review_count`。

加 `--ledger attribution.jsonl` 时，每行是一条记录的归属 JSON，包含记录/编排/板孔、稀释与尺度权重、原始计数、调整计数、面积、视野、容量权重、加权比、截顶标记以及逐视野归属。同目录还会写 `cross_ranges.jsonl`，每行是一个孔在所有编排下的原始/校正比值和极差。

`celllab_query` 直接读取输入并输出同一归属对象数组，不依赖上一次运行的内存状态；因此查询不会改变报告，重复运行也不会残留旧孔位归属。

## 生成场景

| case | 规模与注入 | 主要验收点 |
| --- | --- | --- |
| `small` | 12 孔、8 编排、2 条合并 | 小规模 r1/r2/r3 |
| `standard` | 2400 孔、25 板、固定种子 | 数千孔精度、极差、性能、确定性 |
| `edge` | 1 孔全零、空/单孔编排 | 边界不崩溃、零贡献、台账完整 |
| `extreme` | 1200 孔、约 35% 零孔、137 条截顶 | 累计偏差 ≤1%、零孔非零检查、≤3x 耗时 |
| `incident` | 300 孔、S04 尺度因子 +30%、历史漂移 +2%、异常孔 | `HOLD` 与三类故障码/复核清单 |
| `scale` | `--wells N --scale-factor K` | N→KN 规模的比例/累计稳定性和 RSS 增长 |

所有随机数均来自固定种子的 `std::mt19937_64`，不使用时间或网络，因此同一构建和输入连续运行的结论逐字段一致。
