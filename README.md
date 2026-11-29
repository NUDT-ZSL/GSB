实验仪器数据平台的存储维护工程师要维护多个采集网关持续上报的测量记录：仪器标识、网关标识、测量时刻、到达序号、测量值、单位与批次号构成每条记录。网关断线重连后，同一测量时刻的记录会迟到、乱序甚至重复到达，各仪器自行声明允许迟到窗口与重复判定键。若直接覆盖写入，原始轨迹与版本依据就会丢失，工程师无法说明某一时刻最终可见的测量值来自哪一批次。为此需要在本地 SQLite 表上实现按批次事务写入、版本链归并、局部可见状态重算与全量重建比对的完整链路。

任务环境与准备：
准备 Linux（WSL Ubuntu） 上的 Python 3 运行环境，仅使用标准库与内置 sqlite3 模块，无需安装第三方包或外部数据库服务。
在工作目录中创建题目程序入口与样本生成参数文件，固定随机种子生成测量记录流、重连事件序列与各仪器允许迟到窗口声明。
提供独立全量重建脚本入口，与增量和局部重算路径分开实现，用于逐键逐版本比对。

业务要求：
1. 解析固定种子生成的仪器测量记录流与网关重连事件序列，把测量时刻与允许迟到窗口统一到同一逻辑时刻刻度，输出去重判定键的归一化结果及每字段来源版本。
2. 以仪器标识与测量时刻构成版本键，按到达序号维护该键下的记录版本链，每条版本登记来源批次、到达序号与由事件序列推导出的逻辑到达时刻。
3. 对每条新到达记录依据重复判定键与允许迟到窗口裁决为接受、合并冗余或隔离，合并时保留有效测量值与单位，隔离时记录超窗宽度与所属批次。
4. 在本地 SQLite 上按批次事务写入测量记录与变更谱系，单批事务要么全部可见要么全部不可见，并支持按已提交批次续算而不重复写入或遗漏记录。
5. 迟到窗口内新记录到达后仅对其影响到的版本键做局部重算，重算须更新可见状态并输出该键的删除与插入差异清单，未受影响键的谱系保持不变。
6. 验证迟到窗口边界语义：到达时刻与窗口右端点恰好相等的记录按接受处理，超出窗口的记录按隔离处理，并在差异清单中体现该边界判定依据。
7. 以独立全量重建基准逐键逐版本核对最终可见记录集合与测量值、单位、归属批次，输出不一致键版本明细与差异计数。
8. 按仪器与测量时刻汇总记录完整性、重复率与迟到隔离率报表，报表数值可按原始事件流独立复算且与逐条裁决记录吻合。

验收：
以独立全量重建逐键逐版本核对最终可见记录与字段值，并检查批次事务原子性与窗口边界裁决符合声明语义。

## 实现与运行

目录中已提供固定输入样本（`artifacts/`）、固定种子生成参数
（`sample_config.json`）及两个独立入口：

- `main.py`：增量批事务、版本链、局部可见重算、报表和产物导出。
- `rebuild_full.py`：不导入增量实现的独立全量重建与逐键逐版本比对。

仅依赖 Python 3 标准库和内置 `sqlite3`。

### 默认样本完整链路

```bash
python3 main.py all
```

该命令会：

1. 按 `batch_id` 分组，每个批次在 `BEGIN IMMEDIATE` 事务中写入。
2. 跳过数据库中已经提交且批次指纹一致的批次，实现续算。
3. 对每条新记录计算逻辑到达时刻、迟到宽度、去重键和裁决。
4. 仅重算当前 `(instrument_id, measurement_tick)` 版本键的可见状态。
5. 导出报表与差异明细。
6. 调用独立全量重建，逐到达、逐版本、逐字段来源、逐隔离记录和逐报表项比对。

默认数据库为 `artifacts/platform.db`。也可以只执行某一阶段：

```bash
python3 main.py ingest --limit-batches 4
python3 main.py all
python3 main.py export
python3 main.py verify
python3 rebuild_full.py
python3 main.py reset
```

`ingest --limit-batches N` 只提交本次最多 N 个新批次；随后再次运行会从已提交
批次之后继续，不会重复写入已有批次。

### 固定种子重新生成样本

`sample_config.json` 固定了随机种子、仪器声明、迟到窗口、重连 gap、重复上报
和边界记录。生成器不会默认覆盖题目自带样本：

```bash
python3 generate_samples.py
python3 main.py all \
  --db generated_fixture/platform.db \
  --records generated_fixture/records.jsonl \
  --declarations generated_fixture/instrument_declarations.json \
  --events generated_fixture/reconnect_events.json \
  --output-dir generated_fixture/out
```

已有生成结果时需显式使用 `--force`。

### 核心语义

- 逻辑到达时刻：`arrival_seq + 累计 gap_ticks`。仅当记录到达序号严格大于
  重连事件的 `after_arrival_seq` 时，该事件的 gap 才计入。
- 迟到宽度：`logical_arrival_tick - measurement_tick`。
- 窗口右端点：`late_ticks == late_window_ticks` 接受（闭区间）；只有
  `late_ticks > late_window_ticks` 才隔离，并记录
  `over_window_ticks = late_ticks - late_window_ticks`。
- 版本键：`(instrument_id, measurement_tick)`。每条到达都进入版本链，登记批次、
  到达序号、逻辑到达时刻、前一版本和前一个可见候选版本。
- 去重方案 A：重复判定键包含 `gateway_id`，同一时刻不同网关形成版本。
- 去重方案 B：重复判定键不包含 `gateway_id`，同一仪器/时刻的重复上报合并。
- 合并：每个版本永久保留；可见值、可见单位分别取最新一条有效字段，并保存
  字段级来源版本。无效的新字段不会覆盖旧的有效字段。
- 局部重算：只扫描被当前记录命中的版本键，重新选择字段来源。仅当可见行发生
  变化时写入 `DELETE`/`INSERT` 差异；超窗记录写入 `ISOLATE` 差异。
- 原子性：批次状态、原始到达、版本链、可见状态、来源和差异日志在同一事务内
  提交，任一步失败整批回滚。

### 主要产物

- `artifacts/platform.db`：SQLite 数据库。
- `normalized_keys.jsonl`：归一化去重键、逻辑时刻、迟到宽度和裁决。
- `decisions.jsonl`：逐到达裁决及版本链前驱。
- `version_chain.jsonl`：完整版本链。
- `visible_measurements.jsonl`：最终可见记录及值/单位的来源版本和批次。
- `visible_provenance.jsonl`：每个可见字段的来源版本明细。
- `change_diff.jsonl`：可见状态 `DELETE`/`INSERT` 与隔离 `ISOLATE` 差异。
- `late_isolations.jsonl`：超窗宽度、窗口和所属批次。
- `key_metrics.csv`、`instrument_metrics.csv`：逐键与逐仪器完整性、重复率、
  迟到隔离率。
- `full_rebuild_compare.json`：独立全量重建差异明细与计数。
- `full_rebuild_baseline.json`：独立重建基准快照。
- `summary.json`：批次、版本、可见键、隔离数和边界用例汇总。

### 验证

```bash
python3 -m unittest discover -s tests -v
python3 rebuild_full.py
```

独立重建以 `/usr/bin/env python3` 和标准库重新解析原始输入，不用增量路径生成
的版本表作为基准。比对覆盖 144 条到达、144 个版本、最终可见键、值、单位、
归属批次、每字段来源版本、10 条隔离记录、批次指纹以及全部报表项。当前默认
样本的差异计数为 0。
