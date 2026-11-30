# 林区巡护表达式编译引擎

本仓库提供一个仅依赖 Python 3 标准库的本地引擎，用于装载林区巡护/防火通信事件计划，把过滤、投影、聚合表达式编译为 Python 函数，并与逐节点解释基准进行逐批逐组比对。输入是 JSON 表达式计划与列式 JSON 数据，不依赖外部服务。

## 快速开始

```bash
# 校验计划和列式数据
python3 -m forest_engine validate \
  --plan samples/fire_patrol_plan.json \
  --data samples/fire_patrol_data.json

# 编译、落盘重载、解释执行、融合账目与比对报告
python3 -m forest_engine run \
  --plan samples/fire_patrol_plan.json \
  --data samples/fire_patrol_data.json \
  --batch-size 4 \
  --out-dir artifacts/sample-run

# 等价入口
python3 forest_cli.py run \
  --plan samples/fire_patrol_plan.json \
  --data samples/fire_patrol_data.json \
  --batch-size 4 \
  --out-dir artifacts/sample-run

# 运行内置样本
python3 -m forest_engine demo --batch-size 4

# 自动化验收
python3 -m unittest discover -v
```

`run` 成功时退出码为 `0`；编译/解释偏差或源码重载偏差返回 `1`；`E_PLAN`/`E_DATA` 等业务错误返回 `2`；其他执行错误返回 `3`。业务错误以 JSON 输出，包含 `code`、`message` 与可定位的 `path`。

## 计划格式

计划由线性算子链组成，依次引用 `source` 或前一算子：

```json
{
  "plan_id": "demo",
  "batch_size": 4,
  "schema": {
    "temperature": {"data_type": "float", "nullable": true},
    "fire_points": {"data_type": "int", "nullable": true}
  },
  "operators": [
    {
      "id": "filter_1",
      "kind": "filter",
      "input": "source",
      "predicate": {
        "id": "f",
        "kind": "compare",
        "op": "ge",
        "data_type": "bool",
        "null_semantics": "propagate",
        "args": [
          {"id": "t", "kind": "column", "name": "temperature", "data_type": "float", "null_semantics": "source"},
          {"id": "twenty", "kind": "int_const", "value": 20, "data_type": "int", "null_semantics": "never_null"}
        ]
      }
    },
    {
      "id": "project_1",
      "kind": "project",
      "input": "filter_1",
      "outputs": [
        {"name": "temperature", "expr": {"id": "pt", "kind": "column", "name": "temperature", "data_type": "float", "null_semantics": "source"}},
        {"name": "fire_points", "expr": {"id": "pf", "kind": "column", "name": "fire_points", "data_type": "int", "null_semantics": "source"}}
      ]
    },
    {
      "id": "aggregate_1",
      "kind": "aggregate",
      "input": "project_1",
      "group_by": ["temperature"],
      "aggregates": [
        {
          "id": "agg_1",
          "name": "fire_total",
          "op": "sum",
          "data_type": "int",
          "null_policy": "skip",
          "input": {"id": "a", "kind": "column", "name": "fire_points", "data_type": "int", "null_semantics": "source"}
        }
      ]
    }
  ]
}
```

也支持顶层简写：`filter`、`projection`（输出数组或名称到表达式对象）、`aggregate`（含 `group_by` 与 `aggregates`）。简写会展开为 `filter_1 -> project_1 -> aggregate_1` 线性链。

### 表达式节点

每个表达式节点必须同时声明 `id`、`kind`、`data_type`、`null_semantics`。缺失任一声明即返回 `E_PLAN`，不做静默推断。支持的 `kind`：

- `column`：`name`，列必须存在于当前算子输入的模式。
- `int_const`、`float_const`、`string_const`、`bool_const`：`value`，常量类型必须与声明一致。
- `const`：`value`，按 `data_type` 校验。
- `compare`：`op` 为 `eq/ne/lt/le/gt/ge`，`args` 为两个表达式；结果必须声明为 `bool`。
- `arith`：`op` 为 `+ - * / %`，`args` 为两个数值表达式；`/` 结果必须为 `float`，任一操作数为 `float` 时结果也必须为 `float`，否则为 `int`。
- `logic`：`op` 为 `and/or/not`，操作数为 `bool`；`not` 必须恰好一个操作数。
- `null_check`：`op` 为 `is_null/is_not_null`，一个操作数；结果必须为 `bool` 且 `null_semantics=never_null`。

算子的声明同样会校验：过滤根必须为 `bool`；投影输出名不可重复；聚合输入表达式和 `group_by` 必须存在于聚合算子输入模式；聚合项必须声明唯一 `id`、输出 `name`、`op`、`data_type` 和 `null_policy`。

### 空值与类型规则

节点 `null_semantics` 支持：

- `source`：列节点的原始空值语义，可空性由模式中的 `nullable` 声明。
- `propagate`：任一操作数为 `None` 时结果为 `None`。
- `three_valued`：比较/算术与 `propagate` 相同；`and/or/not` 按 SQL 三值逻辑求值，例如 `false AND unknown = false`、`true OR unknown = true`、`NOT unknown = unknown`。
- `strict`：遇到 `None` 抛出 `E_EXEC`。
- `never_null`：声明结果不应为空；运行时遇到空值抛出 `E_EXEC`。列模式为可空时不能声明此语义。

过滤只保留谓词严格为 `True` 的行；`False` 与 `None` 均不进入后续算子。整型与浮点比较使用数值提升后的值；整型/浮点算术把结果转换为声明的 `float` 或 `int`。

### 聚合口径

支持的聚合 `op` 与 `null_policy`：

- `count`：`count_non_null` 统计非空值，`count_rows` 统计输入行（含空值），结果必须为 `int`。
- `sum`：`skip` 跳过空值，全空时结果为 `None`；`empty_zero` 跳过空值，全空时结果为 `0`；`propagate` 只要出现空值结果即为 `None`。
- `avg`：`skip` 跳过空值，分母为非空计数，全空为 `None`；`propagate` 只要出现空值即为 `None`，结果必须为 `float`。
- `min/max`：`skip` 或 `propagate`，结果类型与输入类型一致。

每组聚合状态在批之间保持一致，最终结果与逐批账目中的 `cumulative` 均由同一状态终态化。

## 编译、融合与执行

- 编译路径为每个表达式节点生成独立函数，并生成投影、过滤、融合及聚合增量/终态函数。
- 融合仅限紧邻的 `filter -> project` 对，不使用范围更宽的链式融合，便于把偏差归因到明确的两个算子。
- 融合函数在过滤通过的同一行上直接计算投影，避免为未通过过滤的行物化投影批次。
- 编译结果源码先写入 `compiled_plan.py`，再通过 `importlib` 从文件重新装载并执行；CLI 会把内存执行与文件重载执行再做一次逐批比对。
- 解释基准在 `forest_engine/interpreter.py` 中逐节点递归求值，拥有独立的空值/类型/聚合状态实现，不调用编译函数或使用编译中间结果。

`fusion_mapping.json` 包含：

- `fused_products`：每个融合产物的算子、覆盖节点编号集合及逐节点账目。
- `node_ledger`：所有表达式节点与聚合节点的 `evaluation_count`、`stage`、`stage_kind`、`operator_id`、`role`。
- `fusion_policy`：当前保守融合策略。

## 批处理与产物

批号从 `1` 开始。每批账目记录 `batch_rows`、`filtered_rows`（进入聚合的过滤后行数）、`is_tail`、本批各组各聚合的 `increments` 与跨批 `cumulative`。`batch_size` 可由计划提供，也可由命令行覆盖。

边界行为：

- 总行数为零时不产生批次，输出空 `result`、空 `ledger`，但保留 `group_by`、`aggregate_outputs` 等结构；
- 总行数小于批规模或 `batch_size == 总行数` 时只产生一个尾批；
- 最后一行数不足批规模时，最后一批 `is_tail=true`。

`run` 产物：

- `compiled_plan.py`：可重新装载的编译源码。
- `compiled_result.json`：内存编译路径的批结果、账目、终态与节点求值次数。
- `interpreted_result.json`：独立解释基准结果。
- `comparison_report.json`：编译与解释的逐批、逐组、逐节点比对。
- `compiled_reload_report.json`：内存编译对象与落盘源码重载对象的比对。
- `fusion_mapping.json`：融合范围与节点账目。
- `ledger.json`、`interpreted_ledger.json`：两条路径的逐批账目。

比对不通过时，`differences` 中每项包含 `batch_index`、`group_key`、`group_label`、`node_id`、`field`、`compiled_value`、`interpreted_value`，轨迹差异还会包含 `row_index` 与 `occurrence`。

## Python API

```python
import json
from forest_engine import (
    load_dataset, load_plan, compile_plan,
    execute_compiled, execute_interpreted, compare_executions,
)

plan_raw = json.load(open("samples/fire_patrol_plan.json", encoding="utf-8"))
data_raw = json.load(open("samples/fire_patrol_data.json", encoding="utf-8"))
dataset = load_dataset(data_raw)
plan = load_plan(plan_raw, schema=dataset.schema, batch_size=4)

program = compile_plan(plan)
compiled = execute_compiled(plan, dataset, program, batch_size=4)
interpreted = execute_interpreted(plan, dataset, batch_size=4)
print(compare_executions(compiled, interpreted)["ok"])
```

## 文件结构

- `forest_engine/loader.py`：JSON 装载、模式/类型/空值声明校验。
- `forest_engine/compiler.py`：源码生成、内存编译、落盘重载。
- `forest_engine/executor.py`：编译路径批执行与聚合状态。
- `forest_engine/interpreter.py`：独立逐节点解释基准。
- `forest_engine/fusion.py`：保守融合规划和节点账目。
- `forest_engine/compare.py`：逐批、逐组、逐节点比对报告。
- `forest_engine/cli.py`：本地命令行入口。
- `samples/`：覆盖空值、混合数值类型、尾批与零行的 JSON 样本。
- `tests/test_engine.py`：标准库 unittest 验收。
