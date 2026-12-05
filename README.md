# 温室灰度路由与镜像核验内核

本项目是一个仅依赖 Python 标准库的本机可重复运行内核，用于温室试验平台固件分批升级期间的灰度路由裁决、旁路镜像批次切分、影子回执一致性核对、账目回溯和终端诊断。

## 快速开始

```bash
python3 --version
python3 main.py generate --both
python3 main.py verify --input samples/default --output output/default
python3 main.py run --input samples/fault_demo --output output/fault_demo
python3 -m unittest discover -s tests -v
python3 tools/acceptance_check.py
```

或直接运行一键演示：

```bash
chmod +x scripts/run_demo.sh tools/acceptance_check.py
./scripts/run_demo.sh
```

默认固定种子为 `20261206`。生成器会创建两套样本：

- `samples/default/`：180 条消息、18 个终端、6 种版本/配置分组、62 条镜像消息和 6 个批次；影子回执与镜像集合完全一致。
- `samples/fault_demo/`：相同输入和真值，但确定性注入 1 条回执缺失（`MSG-000009`，批次 1，终端 `GH-T-009`，版本 `v2.5.0`）和 1 条重复回执（`MSG-000032`，批次 2，终端 `GH-T-014`，版本 `v3.1.2`）。

## 项目结构

```text
main.py                         # 项目入口，转发到 greenhouse_gray.cli
greenhouse_gray/
  validation.py                 # 消息字段、时刻单调性、路由/镜像/批次配置校验
  hashing.py                    # SHA-256 路由桶与镜像稳定采样
  routing.py                    # 版本+配置匹配、0..99 落点与百分比区间裁决
  mirror.py                     # 镜像采样；镜像结果不参与主路路由
  batching.py                   # 按逻辑时刻排序和容量切批
  consistency.py                # 逐批次缺失/重复/多余回执核对
  diagnostics.py                # 终端视图、版本分组和问题分类
  verification.py               # 与 expected.json 真值逐条比对
  ledger.py                     # SQLite 本地账目和终端/批次/消息查询
  report.py                     # Markdown 运维报告
  generator.py                  # 固定种子确定性样本与真值生成器
  pipeline.py                   # 端到端流水线和产物持久化
  cli.py                        # generate/run/verify/diagnose/query/demo
samples/
  default/                      # 干净完整样本及 expected.json
  fault_demo/                   # 故障注入样本及 fault_injection.json
tests/test_kernel.py            # 标准库 unittest 覆盖
tools/acceptance_check.py       # 不导入内核的独立验收脚本
scripts/run_demo.sh             # 一键生成、运行、测试和验收
output/                         # 运行后生成的 JSON/JSONL/Markdown/SQLite 账目
```

## 输入样本约定

`telemetry.jsonl` 每行一条遥测消息，必填字段：

```json
{
  "message_id": "MSG-000001",
  "terminal_id": "GH-T-001",
  "firmware_version": "v2.4.7",
  "config_digest": "cfg-climate-control-9a17f0d3",
  "logical_time": "2026-12-06T08:00:00+08:00",
  "measurement": {"temperature_c": 24.2}
}
```

逻辑时刻支持 ISO-8601 字符串（含时区或 `Z`）以及秒/毫秒数值时间戳。流内逻辑时刻按相邻记录做非递减单调性校验；相等时刻允许，排序时以 `message_id` 作为确定性 tie-break。

`routing_rules.json` 的每条规则包含：

- `rule_id`、`priority`、`name`；
- `match.firmware_version` 与 `match.config_digest`：精确字符串、字符串列表或 `"*"`；
- `targets`：目标服务实例、`route_kind`（`primary` 或 `new_version`）和整数 `percentage`。

每条规则的目标百分比之和必须等于 `100`，单个百分比必须在 `0..100`。`targets.json` 是目标服务实例清单；规则引用的 `service_id` 必须存在于清单中。

`mirror_rules.json` 支持多条按版本/配置匹配的镜像规则，每条包含 `mirror_percentage`、`sample_salt` 和 `shadow_service_id`。`batch_config.json` 配置 `batch_capacity`。`shadow_receipts.jsonl` 是影子服务回执集合，每条至少包含 `message_id`。

## 核心判定算法

### 路由哈希

路由键严格使用终端标识与配置摘要的字面拼接：

```text
material = terminal_id + config_digest
bucket = int(SHA-256(material).hexdigest(), 16) % 100
```

`bucket` 固定落在 `0..99`。同一终端、同一配置摘要始终得到同一落点；命中规则后，按规则目标顺序构造累计整数百分比区间，例如 `90/10` 对应主路 `[0,90)`、新版本 `[90,100)`。

### 镜像采样

镜像采样值使用：

```text
sample = SHA-256(rule_id + U+001F + sample_salt + U+001F + logical_epoch_ms) mod 100
mirror_selected = sample < mirror_percentage
```

镜像判定在主路路由完成后执行，只决定是否复制到影子服务，不读取、不修改主路结论。影子回执也不会回写路由决策。

### 批次切分

仅对 `mirror_selected=true` 的消息处理：

1. 按 `(logical_epoch_ms, message_id)` 升序排列；
2. 按 `batch_capacity` 连续切块；
3. 批次号从 `1` 递增，批次编码为 `MB-0001`、`MB-0002`；
4. 每批记录消息标识集合、条数、首末逻辑时刻。

分区完整性检查保证每条镜像消息只属于一个批次、数量一致、无重叠且批次首时刻单调。

### 一致性核对

内核按消息标识统计影子回执：

- 期望批次内某消息回执数为 `0`：`MISSING_RECEIPT`（缺失）；
- 回执数大于 `1`：`DUPLICATE_RECEIPT`（重复）；
- 回执标识不属于任何期望镜像消息：`EXTRA_RECEIPT`（额外回执）；
- 无法解析或缺少 `message_id` 的回执进入 `malformed_receipts`。

每个批次报告都包含 `first_inconsistent_message_id`、`first_issue_type`、`first_category` 和 `first_terminal_id`，并附带完整问题明细。报告按批次顺序和批内逻辑顺序确定“首个不一致”。

## 命令用法

生成自定义种子样本：

```bash
python3 main.py generate --seed 42 --out samples/custom --profile clean
python3 main.py generate --seed 42 --out samples/custom-fault --profile fault
```

运行任意样本目录：

```bash
python3 main.py run --input samples/default --output output/default
python3 main.py run --input samples/fault_demo --output output/fault_demo
```

`run` 默认把账目写到 `<output>/ledger.sqlite3`。加 `--strict` 时，影子一致性或内嵌真值失败会返回退出码 `1`；配置校验失败返回 `2`。

逐条核对生成器内嵌真值和独立哈希：

```bash
python3 main.py verify --input samples/default --output output/default
python3 tools/acceptance_check.py --sample samples/default --output output/default
```

终端诊断视图：

```bash
python3 main.py diagnose --input samples/fault_demo --output output/fault_demo
python3 main.py diagnose --input samples/fault_demo --output output/fault_demo --terminal GH-T-009
```

账目回溯：

```bash
python3 main.py query --ledger output/default/ledger.sqlite3 --terminal GH-T-013 --format table
python3 main.py query --ledger output/fault_demo/ledger.sqlite3 --batch 2 --format table
python3 main.py query --ledger output/fault_demo/ledger.sqlite3 --message MSG-000032
python3 main.py query --ledger output/default/ledger.sqlite3 --run-id DEMO-CLEAN
```

JSON 是默认输出格式；`--format table` 提供精简表格。同一账目可保留多次运行记录，`query` 默认查询最新运行，也可用 `--run-id` 查询历史裁决。

## 输出产物

每次运行在输出目录生成：

- `validation_report.json`：配置、目标清单和消息校验结论；
- `message_diagnostics.jsonl`：逐条字段、时刻、拒绝代码和原因；
- `routable_messages.jsonl`：通过校验并进入路由的标准化消息模型；
- `routing_decisions.jsonl`：逐消息桶值、命中规则、区间、目标服务和主路/新版本结论；
- `mirror_decisions.jsonl`：逐消息镜像采样、比例、规则编号、影子服务和主路结论；
- `mirror_batches.json`：完整批次清单和分区完整性；
- `consistency_report.json`：逐批次缺失/重复报告与首个问题定位；
- `terminal_diagnostic_view.json`：终端视图、版本分组、问题终端和分类；
- `expected_verification.json`：与 `expected.json` 的逐条比对结果；
- `run_summary.json`：计数和状态汇总；
- `report.md`：运维可读 Markdown 报告；
- `ledger.sqlite3`：SQLite 账目，包含 `runs`、`message_records`、`batches`、`consistency_reports`、`terminal_diagnostics` 表及终端/批次索引。

## 诊断分类

终端视图将问题分为：

- `HEALTHY`：路由和镜像归属均一致；
- `MIRROR_COPY_ISSUE`：路由真值一致，但影子回执缺失/重复或存在额外回执；
- `ROUTING_DEVIATION`：实际路由与内嵌独立期望不一致；
- `ROUTING_AND_MIRROR_ISSUE`：两类问题同时存在。

在默认故障演示中，`GH-T-009` 和 `GH-T-014` 均为 `MIRROR_COPY_ISSUE`，且 `route_deviation_count=0`，可直接判断问题位于镜像复制链路而非灰度路由比例。

## 验收说明

- `python3 main.py verify` 对 180 条消息逐条比较独立 SHA-256 桶、规则、目标服务、路由结论、镜像采样和批次号，并比较 6 个批次的标识集合、顺序和时刻；当前默认样本结果为 `passed: true`、`mismatch_count: 0`。
- `python3 tools/acceptance_check.py` 不导入内核代码，重新计算哈希并读取持久化产物，确认干净样本所有批次无缺失、无重复。
- `python3 -m unittest discover -s tests` 覆盖哈希稳定性、百分比校验、字段/单调性拒绝、端到端真值、故障定位、CLI 和 SQLite 查询。

所有逻辑均使用 Python 标准库，不访问网络，不依赖外部服务。
