# 空气质量列式执行内核（aqcolumn）

本机离线运行的列式过滤/聚合内核，处理夜间断链后集中补传的观测记录与实时上报混合数据。
仅依赖 NumPy 与 Python 标准库（含 `sqlite3`），无需任何外部服务。

## 环境准备

```bash
python3 -m pip install -r requirements.txt   # numpy；sqlite3 为标准库
python3 -m unittest discover -s tests        # 验收测试
```

## 三版 Schema 归一化

`aqcolumn/schema.py` 描述三个归档版本，`aqcolumn/generator.py` 按固定整数种子
生成对应列式块；`normalize_block` 统一为内部列模型
（`site_id / pollutant / obs_time / concentration / source`）。

| 差异轴 | v1 | v2 | v3 |
| --- | --- | --- | --- |
| 字段命名 | 英文 snake_case | 拼音缩写 | 短缩写 |
| 来源标记 | `RT` / `BF` | `0` / `1` | `R` / `B` |
| 时刻刻度 | epoch 秒 | epoch 厘秒（100ms） | ISO-8601 字符串 |
| 空值编码 | 浓度 NaN、时刻 -1 | 标志位 `1=空` | 标志位 `0=空` |
| 污染物码 | `PM2.5` 等 | 数字 1..6 | `p25/p10/...` |

统一空值位图以布尔数组保存（`True=缺失`），按 `numpy.packbits` 打包为
`ceil(n/8)` 字节；厘秒/亚秒时刻向下取整到整秒并在 `time_alignment` 留痕。
版本差异清单见报告的 `schema_versions` 段。

## 过滤与级联

表达式支持 JSON 树（主形式）与紧凑字符串，例如：

```bash
python3 -m aqcolumn.cli run \
  --batches 64,128,256 \
  --db artifacts/aqcolumn.db --report artifacts/report.json
```

也可用 `--filter` 指向表达式文件（JSON 或 `site_id >= 100 and concentration <= 0.25`
这类字符串）。不传 `--filter` 时使用内置默认表达式。

- 顶层合取谓词先做确定性定长抽样的选择率估计，再按选择率从高到低排序。
- 首个谓词在全表求值，输出初始选择率、空值淘汰数与选择向量字节数。
- 选择向量在级联链上按位收缩，每级仅对上一级存活行求值，保存
  `selected_bitmap` / `null_bitmap`（相对该级输入行打包）与逐级选择率。
- 三值逻辑：空值进入空值掩码（`TRI_NULL`），既不计真也不计假；
  `AND/OR/NOT` 按 SQL 三值规则传播，逐谓词输出空值淘汰行数。
- 级联结果同时与全表向量化求值、纯 Python 逐行标量求值比对。

## 批处理状态

`--batches` 给的批规模序列复用同一份列数据，仅改变切片，使批规模成为唯一
解释变量；每个批次标记为 `empty` / `all_selected` / `none_selected` /
`partial`（整除时追加一个可观测的终态空批），并物化最终全局行号。

## 补传分流与去重

- 实时（`source=0`）与补传（`source=1`）分流，按站点×污染物输出
  浓度均值、超限计数、补传计入清单与“受补传影响站点”标记。
- 重复补传按块内 `(source, obs_time)` 联合键判定，首见批次保留、
  重复批次进入 `duplicate_backfill_batches`，同一观测不会重复计入均值。
- 聚合结果由独立的纯 Python 逐行重算器交叉核对。

## SQLite 账目与回溯

默认写入 `artifacts/aqcolumn.db`，含 `runs / blocks / level_trace /
batch_states / vector_accounting / aggregations` 六张表。回溯某批在各过滤级
的收缩记录：

```bash
python3 -m aqcolumn.cli trace --db artifacts/aqcolumn.db \
  --batch-size 64 --batch-index 0 --site 102
python3 -m aqcolumn.cli verify --batches 64,128,256   # 位图/聚合一致性自检
```

`verify` 会解码库内位图并与内存逐级结果逐字节比对，再用逐行 oracle 重算聚合。
空值密集样本通过 `--null-dense` 生成（浓度空值约 45%、时刻空值约 25%）。

## 模块布局

- `aqcolumn/schema.py`：三版 schema、RawBlock→UnifiedBlock 归一化、差异清单
- `aqcolumn/generator.py`：固定种子生成器、真值行、补传/重复到达事件
- `aqcolumn/expression.py`：JSON/字符串表达式解析与合取展开
- `aqcolumn/engine.py`：三值逻辑、选择率估计、级联算子、逐行 oracle
- `aqcolumn/batching.py`：批规模驱动与四种批次状态
- `aqcolumn/dedup.py`：补传去重、分流聚合、独立逐行聚合 oracle
- `aqcolumn/storage.py`：SQLite 账目与按站点/污染物回溯
- `aqcolumn/pipeline.py` / `aqcolumn/cli.py`：端到端编排与命令行
- `tests/`：归一化、3VL、级联、批态、去重、回溯、真值核对测试
