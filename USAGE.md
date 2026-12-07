# 使用说明（USAGE）

区域供热调度平台 · 换热站多段上传分片回收裁决内核。纯 Python 3 标准库实现
（`json / argparse / dataclasses / datetime / pathlib / hashlib / unittest`），
Python ≥ 3.10，无需安装第三方包、无需外部服务。

## 快速开始

```bash
# 1) 生成题目所需的全部本地样本（确定性种子 20261208）
python3 run.py generate --data-dir data

# 2) 提交输入目录与输出目录，执行完整裁决
python3 run.py run --input data/sample --output output/sample --run-id demo-sample-001

# 3) 验收自检：独立基准逐分片核对 + 三类交叠样本 + 容量缺口 + 故障定位
python3 run.py verify

# 4) 一键全流程（生成→裁决→验收→策略增量→重提交流→单元测试）
bash scripts/run_demo.sh
# 或
python3 run.py demo

# 单元测试（stdlib unittest，11 个用例）
python3 -m unittest discover -s tests -v
```

本机验证解释器：`/home/liang/.feedback/python-base/bin/python3`（Python 3.14.4）
与系统 `python3`（3.14.4）均通过。

## 目录结构

```
run.py                     # CLI 入口（也可 python3 -m heat_reclaim ...）
heat_reclaim/              # 内核包
  model 等价模块：
  timeutil.py               # 逻辑时刻解析/格式化（UTC ISO-8601）
  io_utils.py bundle.py     # 本地文件读写、输入装载与校验、文件指纹
  catalog.py                # 需求1 会话-分片归一分片目录、重复上报覆盖
  closure.py                # 需求2 对象引用闭包 + 策略保护关系（含版本）
  expiry.py                 # 需求3 保留窗口过期判定与受阻分片标注
  reclaim.py                # 需求4 回收选取、容量核算、逐分片裁决
  integrity.py               # 需求5 不相交与引用完整性、冲突定位
  reconcile.py              # 与既有推送记录对账
  ledger.py                 # 需求7 append-only 版本化裁决台账
  incremental.py            # 需求6 策略变更增量重算 + 逐分片等价
  generator.py              # 需求8 确定性样本生成器（内嵌基准）
  reference.py              # 需求8 独立参考实现（oracle）
  verify.py cli.py pipeline.py
tests/test_heat_reclaim.py # 11 个 unittest 用例（含全量验收与 CLI 增量）
scripts/run_demo.sh         # 一键复现
data/                       # 生成的输入样本（generate 可重建）
output/                     # 运行结果（按 --output 指定）
```

## 输入文件约定（`--input` 目录）

目录下需要 `sessions.json`、`objects.json`、`policies.json`、`capacity.json`；
`push_records.json` 可选（缺失时跳过推送对账）。样本由 `generate` 生成，
可直接作为“题目给定样本文件”的格式范本，也可用同构文件替换。

### `sessions.json` — 会话上报记录

支持扁平上报行（推荐，天然表达重复上报）或嵌套会话两种形态：

```json
{
  "schema": "heat-reclaim/sessions/v1",
  "reports": [
    {
      "report_id": "RPT-001",
      "session_id": "HS-20261012-ST01-A",
      "station_id": "ST-01",
      "shard_index": 2,
      "shard_id": "HS-20261012-ST01-A#p002",
      "bytes": 131072,
      "logical_time": "2026-10-12T10:00:00Z"
    }
  ]
}
```

- 全局分片键默认 `{session_id}#p{shard_index:03d}`，也可用 `shard_id` 显式指定。
- 同一 `(session_id, shard_index)` 多行：`logical_time` 最晚者胜出；同时刻以
  文件中靠后出现者为准；`overwrite_count = 上报行数 - 1`。
- 会话最后活动时刻 = 该会话所有胜出分片最后活动时刻的最大值。

### `objects.json` — 已完成遥测对象清单

```json
{
  "schema": "heat-reclaim/objects/v1",
  "objects": [
    {
      "object_id": "OBJ-HEAT-T-20261013-ST01",
      "object_type": "temperature",
      "station_id": "ST-01",
      "committed_at": "2026-10-13T00:30:00Z",
      "status": "committed",
      "references": ["HS-20261012-ST01-A#p002", {"shard_id": "HS-...#p003"}],
      "composed_of": ["OBJ-LEAF-1"]
    }
  ]
}
```

- `references` 元素可为分片 id 字符串或 `{"shard_id": ...}`。
- `composed_of` 表达对象组合；组合关系沿对象图传递形成引用闭包，分片的对象
  保护来源同时列出直接声明对象与传递组合对象（含 `reference_path`）。

### `policies.json` — 保留策略规则（带版本）

```json
{
  "schema": "heat-reclaim/policies/v1",
  "policy_set_id": "RET-SET-20261201-V1",
  "rules": [
    {
      "policy_id": "POL-HEAT-RET-01",
      "version": "v1",
      "name": "ST01十月初中断会话整段保留",
      "enabled": true,
      "effective_at": "2026-09-01T00:00:00Z",
      "retention_hours": 720,
      "protect": true,
      "selector": {"session_prefix": "HS-20261012-ST01-A"}
    }
  ]
}
```

选择器维度（维度间 AND、维度内列表 OR）：`session_ids`、`session_prefix`、
`station_ids`、`shard_ids`、`shard_prefix`、`all_sessions`；空 selector 视为
全量匹配。`enabled=false` 或 `protect=false` 的规则不产生删除保护。
`retention_hours` 可选，用于覆盖命中会话的保留窗口（多条命中取最大值，最保守）。
每个策略来源都会回带 `version`，供需求 6 的版本核对。

### `capacity.json` — 容量配置与告警评估时刻

```json
{
  "schema": "heat-reclaim/capacity/v1",
  "alert_id": "CAP-ALERT-20261208-HEAT",
  "as_of": "2026-12-08T00:00:00Z",
  "capacity_bytes": 4000000,
  "default_retention_hours": 720
}
```

### `push_records.json` — 既有推送记录（对账用，可选）

两类记录：`kind=session_report`（此前推送的会话分片汇总，比对分片集合/数量/
字节）与 `kind=reclaim_plan`（此前推送的回收清单，逐条复核当前裁决，若已变为
受保护则报 `push_conflict` 并定位来源）。样本中包含 4 条匹配、1 条漂移、
1 条含 2 个过期冲突分片的历史回收推送。

## 裁决语义（与需求逐条对应）

1. **分片目录**：`session_catalog.json` 给出每会话分片索引、字节数、
   胜出时刻、上报次数与覆盖次数、会话最后活动汇总。
2. **保护闭包**：`protection_closure.json` 的 `shard_protection_sources` 列出
   每个受保护分片的全部来源（对象 direct/transitive + 策略@version）；
   `object_reference_closure` 与 `policy_protection` 给出反向映射；
   悬空引用列入 `dangling_references`。
3. **过期会话**：`expired_sessions.json` 中 `expired=true` 的会话按最后活动
   旧→新排列，`expiry_basis` 给出“最后活动 + 窗口 = 截止时刻 vs as_of”的
   完整依据。约定 `as_of >= retention_deadline` 即窗口届满。过期会话若含任一
   受保护分片，`disposition=blocked_by_protection` 且 `blocked_shards` 逐片
   列出（含来源）；否则 `eligible_for_reclaim`。
4. **回收与容量**：`reclaim_plan.json` 的 `reclaim_ids` 是**全部**安全可回收
   分片（过期且无保护），按分片最后活动旧→新排序并带累计字节；
   `capacity_accounting` 给出当前占用、可回收字节、全量回收后占用/余量/缺口；
   `capacity_targeted_first_batch` 是按旧→新累计达到容量上限的最小前缀；
   `remaining_occupancy_partition` 为回收后剩余占用的互斥构成
   （对象引用保护 / 仅策略保护 / 窗口内保留），
   `remaining_occupancy_by_protection_source` 为按单个对象/策略来源的归因拆分
   （多分片多来源时在各来源下重复归因，已注明）。缺口分支时
   `gap_branch=true` 并给出 `after_reclaim_gap_bytes`。
5. **完整性**：`integrity_check.json` 核对清单∩闭包为空、每个对象声明引用在
   回收后仍存在；`conflicts` 中每条冲突定位到 `shard_id + object_id +
   object_sources + policy_sources(含版本)`。
6. **策略变更增量**：`run --incremental-state <上次 state/analysis_state.json>`
   走增量路径；或 `policy-demo` 一键演示 v1→v2。产出
   `incremental_report.json`（变更策略、受影响/复用分片、provenance）与
   `equivalence_report.json`（增量合并 vs 整体重算 vs 独立基准，逐分片一致）。
7. **版本台账**：每次 `run` 向 `<output>/ledger/` 追加：
   - `shard_decision_events.jsonl`：全局 append-only 事件流，每分片每次运行一个
     新 `record_version`（按分片单调递增），事件内含裁决、原因码、保护来源、
     过期依据与当次容量账目；
   - `by_session/<session_id>.jsonl`：按会话组织的同构事件；
   - `shard_history.json` / `latest_decisions.json`：版本索引与最新裁决。
   回看命令：
   ```bash
   python3 run.py ledger --ledger output/sample/ledger --shard 'HS-20261012-ST01-A#p002'
   python3 run.py ledger --ledger output/resubmit/ledger --session RS-SESSION-1
   ```
8. **基准核对与三类样本**：`verify` 用独立实现 `heat_reclaim/reference.py`
   从原始文件重算基准，并与生成器内嵌 `expectations.json`、流水线结果三方
   比对；对 `data/scenarios/` 下三个样本执行手写断言；用故障注入证明首个
   不一致分片定位（`output/verify_report.json -> fault_injection`）。

## 输出文件清单（每次 `run --input I --output O`）

| 文件 | 内容 | 对应需求 |
| --- | --- | --- |
| `session_catalog.json` | 会话/分片归一目录与覆盖统计 | 1 |
| `protection_closure.json` | 引用闭包、策略保护、来源版本 | 2 |
| `expired_sessions.json` | 过期清单、依据、受阻分片 | 3 |
| `reclaim_plan.json` | 回收清单、排序轨迹、容量账目与构成 | 4 |
| `integrity_check.json` | 不相交/引用完整性结论与冲突 | 5 |
| `reconciliation.json` | 推送记录对账 | 开篇对账要求 |
| `shard_decisions.json` | 逐分片最新裁决 | 7 |
| `run_report.json` | 全量汇总报告 | 全部 |
| `report.md` | 运维可读 Markdown 报告 | 复盘 |
| `state/analysis_state.json` | 供下次增量复用的状态快照 | 6 |
| `ledger/` | 版本化裁决台账（JSONL + 历史索引） | 7 |

所有 JSON 均原子写入（临时文件 + `os.replace`），同一输入可反复执行；
台账为追加语义，重复运行会产生新记录版本而不覆盖历史结论。

## 退出码

- `0`：运行/验收成功（`verify` 全部核对通过）。
- `1`：`verify`/演示发现不一致或断言失败。
- `2`：输入目录/文件缺失或字段不合法（错误信息输出到 stderr）。

## 自定义数据接入

把你们的真实导出按上述 schema 放入一个目录（文件名保持约定），运行：

```bash
python3 run.py run --input /path/to/your/input --output /path/to/output \
    --run-id 20261208-alert-001
```

策略变更后，把新 `policies.json` 放在新输入目录，并复用上一次输出的状态：

```bash
python3 run.py run --input /path/to/input-v2 --output /path/to/output-v2 \
    --incremental-state /path/to/output-v1/state/analysis_state.json \
    --run-id 20261209-policy-v2
```

若会话/对象/容量文件指纹也发生变化，增量路径会自动回退为整体重算并在
`incremental_report.json` 中以 `mode=full_fallback` 标注。
