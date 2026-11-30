# 房屋租赁合同服务测试选择内核

这是一个可在本机运行的发布准入工具。它读取提交差异、模块与测试依赖图、历史失败记录和流水线配置，计算受影响测试闭包，在单批耗时与并行通道约束下排批，并将结果写入 JSON 准入报告和 SQLite 快照。

## 环境

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
```

实现只使用 Python 标准库 `json`、`sqlite3`、`unittest`，以及结构校验所需的 `jsonschema`。

## 快速运行

全量计算样例：

```bash
python3 -m rental_selector \
  --diff data/diff.json \
  --graph data/graph.json \
  --pipeline data/pipeline.json \
  --history data/history.json \
  --now 2026-12-01T09:00:00Z \
  --snapshot artifacts/selector-snapshot.sqlite \
  --output artifacts/admission-report.json
```

也可以将入口写成 `python3 main.py ...`，参数完全相同。

基于最近一次 SQLite 快照做局部增量计算，并额外执行一次全量审计：

```bash
python3 -m rental_selector \
  --graph data/graph.updated.json \
  --incremental \
  --verify-full \
  --now 2026-12-01T09:00:00Z \
  --snapshot artifacts/selector-snapshot.sqlite \
  --output artifacts/admission-report.incremental.json
```

`--fail-on-blocked` 可让 CLI 在结论为 `blocked` 时返回退出码 `2`。报告写入失败等运行错误才会返回退出码 `1`；输入结构错误会进入报告，不会中断分析。

## 输入合同

四类输入均为 JSON。加载后会先归一化，再由 `rental_selector/schemas/` 下的 JSON Schema 校验。

**变更差异**

`changes` 支持 `added`、`modified`、`deleted`、`renamed`，也接受 `A/M/D/R`、`R100` 和常见中文状态别名。重命名使用 `old_path` 和 `new_path`。绝对路径或越出仓库根目录的路径会被记录为阻塞错误。

```json
{
  "changes": [
    {"status": "modified", "path": "services/contract/domain/pricing.py"},
    {"status": "renamed", "old_path": "a/old.py", "new_path": "a/new.py"}
  ]
}
```

**依赖图**

模块的 `dependencies` 表示“当前模块依赖哪些模块”。模块的 `paths` 是仓库相对目录前缀或 glob。一个文件命中多个模块时，选择最具体的声明并产生 `ambiguous_module_mapping` 警告；证据保留全部命中的模块。

测试的 `modules` 是直接依赖。工具沿模块依赖继续展开，得到测试的直接与传递依赖闭包。

```json
{
  "modules": [
    {"id": "contract-domain", "paths": ["services/contract/domain/"], "dependencies": ["contract-schema"]}
  ],
  "tests": [
    {
      "id": "tests.contract.test_domain_unit",
      "modules": ["contract-domain"],
      "duration_seconds": 6,
      "risk_weight": 8
    }
  ]
}
```

**流水线配置**

必填字段是 `parallel_channels` 和 `batch_time_limit_seconds`。回归补选与覆盖策略可选。

```json
{
  "parallel_channels": 2,
  "batch_time_limit_seconds": 25,
  "regression": {
    "enabled": true,
    "lookback_days": 14,
    "minimum_failures": 1,
    "statuses": ["failed", "error"],
    "max_tests": 3
  },
  "coverage_policy": {
    "minimum_module_coverage_ratio": 1.0,
    "block_on_coverage_gap": false,
    "block_on_unmapped_changes": false
  }
}
```

**历史失败**

每条记录至少包含 `test_id` 和 ISO-8601 格式的 `occurred_at`；`status` 缺省为 `failed`。只有未受影响、在回看窗口内、失败次数达到阈值且状态匹配的测试才进入回归补选集合。

## 计算规则

- 从变更文件映射出的模块作为种子，沿模块反向依赖计算受影响模块闭包；即某模块变更会波及依赖它的模块。
- 测试依赖闭包与受影响模块闭包有交集时，该测试进入 `affected_test_ids`。每条命中记录包含具体模块和最短依赖路径。
- 模块依赖成环、重复模块、重复测试、悬空模块/测试依赖、非法路径和 Schema 错误都会成为阻塞依据。环错误携带完整闭环链，例如 `a -> b -> c -> a`。
- 批次排序键为风险权重降序、耗时降序、测试标识升序。按此顺序使用 first-fit 装入容量为 `batch_time_limit_seconds` 的批次，再按批次风险顺序分配到负载最低的并行通道。
- 单项测试耗时超过单批上限、缺少合法耗时或配置非法时，报告给出可定位冲突并判定不可行。测试不会跨批次重复。
- 每个受影响模块的覆盖率为“选中测试数 / 依赖该模块的全部测试数”。模块证据包含 `module_id`、`test_id` 和 `dependency_path`。没有任何测试依赖的模块进入 `uncovered_risk_points`；有依赖但零选中的模块另列入 `unselected_risk_points`。
- 未映射变更单独保存在 `changes.unmapped_changes` 和 `coverage.unmapped_changes`，不会静默丢弃。

## 准入结论

报告输出三个机器可读结论：

- `passed` / `通过`：结构有效、批次可行且没有覆盖缺口或未映射变更。
- `conditional` / `有条件通过`：批次可行且配置有效，但存在覆盖缺口或未映射变更，策略允许有条件放行。
- `blocked` / `阻塞`：存在阻塞性校验错误、依赖环、批次不可行、增量一致性失败，或覆盖策略明确要求缺口阻塞。

`decision.basis` 固定列出输入校验、环检测、批次可行性、覆盖完整性、未映射变更和回归补选六类依据；`decision.blocking_reasons` 与 `decision.conditional_reasons` 给出逐条原因。

## SQLite 快照

`--snapshot` 指向的数据库包含：

- `snapshots`：完整依赖图、差异、配置、历史、选择缓存状态和报告。
- `snapshot_modules` / `snapshot_tests`：按快照拆分的模块与测试定义，便于核对依赖图变化。
- `admission_reports`：每次准入报告的历史记录。

增量模式比较新旧图与变更种子，只失效并重算相关模块闭包和测试。报告中的 `incremental.recomputed_module_closure_ids`、`recomputed_test_ids` 与 `reused_*` 字段直接展示重算范围。`--verify-full` 会增加 `incremental.verification`，用受影响模块、受影响/回归测试、批次和覆盖证据的指纹与全量计算逐项比对。

## 样例预期

`data/graph.json` 的全量运行应得到：

- 受影响模块：`contract-api`、`contract-domain`、`notification`
- 4 个受影响测试、1 个回归补选测试
- 2 个批次，每批耗时不超过 25 秒
- 3 个受影响模块覆盖率均为 `1.0`
- `docs/contract-release-playbook.md` 作为未映射变更使结论为 `conditional`

改用 `data/graph.updated.json` 后，增量报告只应重算新增 `fraud-check` 模块的闭包和 `tests.fraud.test_contract_risk_rules`；`--verify-full` 应与全量计算指纹一致。
