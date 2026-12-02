# 森林冠层多站点日志裁决内核

面向森林冠层长期观测项目的本机可重复运行裁决工具。它从样地基线快照出发，重放各区域站点的事务日志，按 `(样地编号, 物种编号)` 聚合逻辑对象，重建版本向量与逐字段历史，区分因果先后和并发写入，输出自动合并记录、同字段冲突清单、人工确认清单和取值来源表，并写入 SQLite。

实现仅使用 Python 3 标准库；核心运行依赖为 `sqlite3`、`argparse`、`json`、`unittest`、`hashlib`，另使用 `pathlib`、`dataclasses`、`random` 等标准库工具。无需安装第三方包。

## 目录结构

- `canopy_kernel/generator.py`：固定种子确定性样例生成器。
- `canopy_kernel/parser.py`：基线/日志解析、字段别名、校验和幂等去重。
- `canopy_kernel/vectors.py`：版本向量标准化、偏序比较与分量最大值合并。
- `canopy_kernel/kernel.py`：重放决策、字段级裁决、冲突和来源追溯。
- `canopy_kernel/comparison.py`：正序/逆序/随机乱序结果的逐对象逐字段比对。
- `canopy_kernel/output.py`：JSON 清单与 SQLite 表输出。
- `canopy_kernel/cli.py` / `__main__.py`：命令行入口。
- `generate_samples.py` / `run_cli.py`：项目根目录便捷入口。
- `tests/`：32 个 `unittest` 用例，包含生成样例验收、CLI/SQLite、解析去重、来源待核和随机乱序属性回归。
- `samples/`：生成器产出的基线、日志、内嵌偏序与期望值、清单哈希。
- `scripts/verify_acceptance.py`：任务验收脚本。

## 快速运行

```bash
cd forest_canopy_reconciler

# 生成仓库内样例（固定种子，重复运行逐字节一致）
python3 -m canopy_kernel.cli generate --output-dir samples --seed 20261203
# 或直接使用根目录生成器入口
python3 generate_samples.py --output-dir samples --seed 20261203

# 运行全部单元测试
PYTHONPATH=. python3 -m unittest discover -s tests -v

# 执行完整验收：期望值核对、三序一致、SQLite 行数、生成器复现
python3 scripts/verify_acceptance.py

# 执行一次裁决
python3 -m canopy_kernel.cli reconcile \
  --baseline samples/baseline_snapshot.json \
  --logs samples/transaction_log.json \
  --output-dir output/run \
  --order input \
  --seed 20261203
```

也可以使用脚本：

```bash
bash scripts/generate_samples.sh
bash scripts/run_tests.sh
bash scripts/run_acceptance.sh
bash scripts/run_reconcile.sh output/run input
```

支持的重放顺序为 `input`、`reverse`、`shuffle`；`shuffle` 使用 `--seed` 固定 Fisher–Yates 打乱结果。

## 输入格式

基线快照支持 JSON 对象或数组。对象形式：

```json
{
  "snapshot_id": "BASE-2026Q4",
  "records": [
    {
      "plot_id": "P01",
      "species_id": "SP01",
      "version_vector": {"SITE_A": 0, "SITE_B": 0, "SITE_C": 0},
      "values": {
        "dbh_cm": 18.0,
        "crown_width_m": 4.0,
        "health_grade": "B"
      }
    }
  ]
}
```

事务日志支持 JSON 数组、`{"entries": [...]}` 对象或 JSONL。单条日志示例：

```json
{
  "entry_id": "TX-P03-SP03-A-001",
  "site_id": "SITE_A",
  "plot_id": "P03",
  "species_id": "SP03",
  "logical_time": 1,
  "version_vector": {"SITE_A": 1, "SITE_B": 0, "SITE_C": 0},
  "changes": {"dbh_cm": 26.4, "crown_width_m": 6.3}
}
```

字段名兼容 `dbh`、`胸径`、`crown_width`、`冠幅`、`health`、`健康等级` 等别名，统一规范化为 `dbh_cm`、`crown_width_m`、`health_grade`。站点、样地、物种和逻辑时刻也支持常见中文/英文别名。

## 裁决规则

1. 幂等键为 `(plot_id, species_id, site_id, logical_time)`。同一逻辑对象、站点和逻辑时刻的重复投递只保留一条有效更新；重复但内容不一致会返回 `E_DUPLICATE_CONTENT_CONFLICT`。
2. 重放时以当前已合并版本向量为右操作数，以日志条目的版本向量为左操作数：
   - 候选向量逐分量大于等于且至少一分量严格更大：`causal_successor`。
   - 当前向量严格支配候选：`causal_predecessor`。
   - 两个向量各有独立增量、互不相干：`concurrent`。
   - 完全相等：`equal`。
   每条判定都写入 `replay_decisions.json` 和 SQLite `replay_decisions` 表，并保存候选向量、重放前当前向量和合并后向量。
3. 最终值按字段建立观测历史。对同一字段，若存在唯一未被其他观测严格支配的版本向量，则采纳该观测；因果链中旧值不会覆盖新值，晚到的无关字段旧事务也不会丢失其字段值。
4. 并发事务只合并不同字段：例如 A 改胸径、B 改冠幅时两个值都保留。
5. 同一字段出现不可偏序且取值不同的并发更新时，合并记录中该字段输出 `null`，不选择、不覆盖任何一方；双方值、站点、日志条目、逻辑时刻和版本向量写入 `field_conflicts.json`、`manual_confirmation.json`、`field_conflicts` 和 `conflict_candidates` 表。
6. 人工清单按 `plot_id`、`species_id`、`field_name` 排序。人工确认前，原始候选值始终保留。
7. 每个采纳值写入 `value_sources.json` 和 `value_sources` 表，包含来源类型、站点、日志条目、逻辑时刻、版本向量、重放关系、裁决依据和追溯状态。基线未变更字段标记为 `baseline_snapshot` 来源；若出现多个不可唯一追溯到单一日志条目的相同并发值，会标记 `pending_verification` 并说明原因。

## 输出文件与 SQLite 表

每次运行在 `--output-dir` 下覆盖生成：

- `merged_records.json`：逐对象合并记录、字段值、状态、冲突字段和对象版本向量。
- `field_conflicts.json`：逐字段冲突及全部候选。
- `manual_confirmation.json`：排序后的人工确认清单。
- `value_sources.json`：每个采纳值的来源追溯表。
- `replay_decisions.json`：每条日志的偏序判定和参与比较的向量。
- `duplicate_deliveries.json`：重复投递分组与幂等处理结果。
- `object_audits.json`：逐对象逐字段更新历史。
- `reconciliation_report.json`：计数与输出清单。
- `canopy_reconciliation.db`：SQLite 数据库，包含 `merged_records`、`merged_fields`、`value_sources`、`field_conflicts`、`conflict_candidates`、`manual_confirmations`、`replay_decisions`、`duplicate_deliveries`、`parsed_log_entries`、`run_meta` 表及索引。

可直接查询人工清单：

```bash
sqlite3 output/acceptance/canopy_reconciliation.db \
  "SELECT plot_id, species_id, field_name, status FROM manual_confirmations ORDER BY plot_id, species_id, field_name;"
```

## 顺序无关验收

内核最终字段矩阵通过全量字段历史和版本向量极大元裁决生成，不依赖输入列表顺序。`canopy_kernel.comparison` 将结果扁平化为 `(样地, 物种, 字段) -> 值`，按固定排序找到第一个差异字段。`scripts/verify_acceptance.py` 对同一批样例分别执行 `input`、`reverse`、固定种子 `shuffle`，并断言字段矩阵和冲突签名完全一致。

重放审计中的“处理时当前向量/关系”会反映本次投递顺序；这是重放审计上下文。业务合并值、冲突候选和人工清单的业务签名保持一致。

## 业务码与退出码

| 业务码 | 退出码 | 触发条件 |
| --- | ---: | --- |
| `OK` | 0 | 生成或裁决成功，包括存在待人工确认冲突 |
| `E_SITE_ID_MISSING` | 2 | 日志条目缺少站点编号 |
| `E_LOG_FORMAT` | 2 | 日志条目结构、字段、逻辑时刻或版本向量非法 |
| `E_JSON_PARSE` | 2 | JSON/JSONL 语法无法解析 |
| `E_BASELINE_FORMAT` | 2 | 基线快照结构或记录非法 |
| `E_DUPLICATE_CONTENT_CONFLICT` | 2 | 同站点同逻辑时刻重复投递内容不一致 |
| `E_INPUT_FILE_NOT_FOUND` | 2 | 输入文件不存在或不可读 |
| `E_OUTPUT_WRITE` | 3 | 输出目录、JSON 或 SQLite 写入失败 |
| `E_CANOPY_INTERNAL` | 1 | 未预期运行错误 |

错误以结构化 JSON 输出到 stderr，例如：

```json
{
  "ok": false,
  "business_code": "E_SITE_ID_MISSING",
  "exit_code": 2,
  "message": "第 1 条日志缺少站点编号(site_id)",
  "details": {"source_index": 0}
}
```

## 样例覆盖

默认种子 `20261203` 生成 5 个逻辑对象、14 条原始投递、12 条唯一日志、2 组重复投递：

- `P01/SP01`：同站点因果链 + 跨站点因果后继 + 重复投递。
- `P02/SP02`：A 改胸径、B 改冠幅的不同字段并发。
- `P03/SP03`：同字段胸径冲突，同时各自保留其他字段更新。
- `P04/SP04`：健康等级同字段冲突，其中一方重复投递，验证候选不重复。
- `P05/SP05`：三个站点分别并发修改三个不同字段。

`samples/expected_reconciliation.json` 内嵌 9 条版本向量偏序边、12 条默认重放关系、5 条期望合并记录、2 组期望冲突和 13 条期望来源。
