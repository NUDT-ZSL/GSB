# 沿海验潮观测分批推理与归口平台

本仓库实现一套自包含的验潮记录值班处理链路：读取 UTF-8 制表分隔语料，按到达顺序切微批次运行固定权重潮型分类网络，将记录按身份稳定归入累积窗口，汇总站位类别占比，并与同一批记录的整体核算口径对账。另提供 Flask 查询服务，供按样本编号、站位编号追溯处置原因、窗口、有效位置计权和类别概率。

## 快速开始

```bash
# 1. 生成 4000 条基准语料、12000 条增长语料、重排语料及整体核算 oracle
python3 scripts/generate_corpus.py

# 2. 基准批分批推理并对账
python3 -m tide_platform.cli run \
  --input data/base_observations.tsv \
  --oracle data/base_oracle \
  --output validation/base_results

# 3. 一键验收（正确性、重排不变性、时间、进程树峰值内存）
python3 scripts/validate.py

# 4. 启动归口查询
python3 -m tide_platform.cli serve \
  --result-dir validation/base_results \
  --host 127.0.0.1 --port 8000
```

单元测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输入格式

语料使用 UTF-8、制表分隔。表头支持中英文别名，核心列如下：

| 业务字段 | 推荐列名 | 说明 |
| --- | --- | --- |
| 样本编号 | `样本编号` / `sample_id` | 记录身份的一部分 |
| 站位编号 | `站位编号` / `station_id` | 站位汇总键 |
| 深度档 | `深度档` / `depth_band` | 记录身份的一部分 |
| 采样点数 | `波长采样点数` / `length` | 数值数组声明长度 |
| 潮位值 | `整数量化潮位值` / `values` | JSON、逗号、分号、竖线或空白分隔 |
| 有效掩码 | `有效位置掩码` / `mask` | `0/1` 位串或数值数组 |
| 尾部补位长度 | `尾部补位点位长度` / `tail_padding` | 末段强制视为补位 |
| 到达序号 | `到达序号` / `arrival_seq` | 决定微批次顺序，不决定窗口归属 |
| 样本计权 | `样本计权` / `sample_weight` | 非负数，窗口和站位加权使用 |
| 重复送检标记 | `重复送检标记` / `duplicate_flag` | 可识别重传 |
| 作废标记 | `作废标记` / `void_flag` | 作废记录不进任何汇总 |

解析规则：

- 有效位置为 `mask == 1` 且索引小于 `length - tail_padding` 的位置。
- 补位点位强制置零，不参与归一化、卷积分箱、概率平均或计权。
- 记录身份键为 `样本编号 + 站位编号 + 深度档`。同一身份的重传副本折叠为一条，`copy_count` 保留重传次数。
- 身份相同的副本选择内容哈希最小者；选择与到达先后无关。任一副本带作废标记则整体作废。
- 整段无有效位置记为 `rejected`；有作废标记记为 `void`；其余记录（含单有效位置）记为 `normal`。

## 推理与归口规则

固定网络说明在 `artifacts/model_spec.json`，固定参数在 `artifacts/model_weights.npz`。

- 每条记录在有效位置上做逐记录 z-score。
- 有效位置映射到 128 个位置分箱；空分箱被排除。
- 网络为 `1→8(k=7, ReLU)→8(k=5, ReLU)→4(k=1)` 的一维卷积头。
- 每个分箱输出四类 softmax，记录概率按分箱内有效位置数加权平均。
- 输出概率固定到 `1e-12` 格点并整数归一，消除微批次划分和到达顺序带来的浮点末位差异。
- 样本判定取记录概率的最大类别。

微批次大小默认 64，按 `(到达序号, 记录身份)` 排序后切分。整体核算使用同一网络但独立分批路径计算，再与微批次结果逐记录比对。

累积窗口按记录身份稳定散列到 8 个窗口：

```text
window = BLAKE2b(sample_id + station_id + depth_band) mod window_count
```

窗口归属只由身份决定，与到达序号、重传位置和文件行序无关。聚合求和按身份排序后使用 `math.fsum`，避免累加顺序误差。

## 处置与汇总口径

- `normal`：给出类别、窗口、记录概率与有效位置计权。
- `rejected`：整段无有效位置，不分配汇总窗口，不计权。
- `void`：作废，不分配汇总窗口，不计权。
- `valid_weight_sum = sample_weight × valid_positions`，补位点贡献为零。
- 窗口/站位加权类别概率为 `Σ(weight × probability) / Σ(weight)`。
- 站位记录条数只统计 `normal` 记录；作废和拒收仅出现在查询与审计中。
- `small_sample = 0 < record_count < 5`，结果附条数与易受单条记录影响的说明。
- `empty = record_count == 0`，结果给出空站结论。
- 高补位记录不被剔除，站位不合并。

## 输出文件

`run` 在 `--output` 目录写出：

| 文件 | 内容 |
| --- | --- |
| `records.tsv` | 每条记录的处置、类别、窗口、有效位置数、计权、四类概率、`valid_weight_sum` |
| `windows.tsv` | 每窗口记录数、总权、位置计权、加权概率和、类别占比、硬分类计数 |
| `stations.tsv` | 每站记录数、拒收/作废数、空站/小样本标记、逐类别占比 |
| `summary.json` | 状态计数、窗口审计、分批一致性、月度预警闸门、需补采站位、耗时与峰值 RSS |
| `reconciliation.json` | 与整体核算口径的样本、概率、类别、窗口、站位偏差和超限明细 |

整体核算 oracle 目录使用相同格式，文件名为 `overall_records.tsv`、`overall_windows.tsv`、`overall_stations.tsv`。`scripts/generate_corpus.py` 使用独立整体路径生成这些文件。

## 查询服务

```text
GET /health
GET /api/samples/<sample_id>
GET /api/stations/<station_id>
GET /api/summary
```

未加 `/api` 的同名路径也可直接查询，根路径提供简单检索页。

- 样本查询返回：所属窗口、处置状态与原因、有效位置数、样本计权、`valid_weight_sum`、四类概率、重传次数。
- 站位查询返回：参与汇总的记录条数、空站/小样本标记、逐类别占比及硬分类计数。
- 拒收、作废记录的样本编号仍可查询并显示原因，但不会贡献窗口或站位占比。
- `summary.json.gate.ready_for_monthly_warning` 给出本轮能否并入当月预警汇总；`stations_requiring_resampling` 列出空站、小样本站及整体口径偏差超限站位。

## 验收结果

`python3 scripts/validate.py` 覆盖以下检查：

- 微批次与整体路径类别不一致数为零。
- 逐记录四类概率相对偏差不超过 `1e-6`；超限记录和所属站位写入对账文件。
- 目标窗口重复、漏计、错记均为零。
- 原语料与到达顺序重排语料逐记录窗口、类别、计权、概率完全一致。
- 补位比例不低于 50% 的记录，位置计权相对偏差为零；改写补位区数值不改变概率。
- 空段、单有效位置、重传三次、同站三深度档、空站、小样本站均被覆盖。
- 站位占比与整体口径的逐站最大绝对偏差不超过 `0.001`。
- 基准与增长档在时间/峰值内存上限内完成。

本机一次实测（机器负载不同会有波动）：

```text
基准 4145 次送检 / 最大 512 点：约 0.98 秒，进程树峰值约 78 MiB
增长 12492 次送检 / 最大 1536 点：约 1.57 秒，进程树峰值约 530 MiB
增长耗时相对基准：约 1.61 倍（增幅 61%）
```

耗时比与内存明细以 `validation/validation_report.json` 为准。

## 目录结构

```text
tide_platform/
  parsing.py       TSV/数组/别名解析，大文件分块并行读入
  model.py         固定权重 NumPy 分类网络
  engine.py        去重、状态、微批次、整体路径、窗口/站位汇总
  reconcile.py     整体核算口径对账
  output.py        稳定 TSV/JSON 写出
  web.py           Flask 归口查询
  cli.py           运行与查询服务命令
artifacts/
  model_spec.json
  model_weights.npz
scripts/
  build_model.py      重建固定权重
  generate_corpus.py  生成基准/增长/重排语料及 oracle
  validate.py         完整验收与性能内存测试
tests/
  test_platform.py
```
