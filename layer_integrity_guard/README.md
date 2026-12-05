# 模型制品分层完整性裁决程序

面向化学实验步骤识别模型的课前分发场景：按依赖拓扑序校验数百个制品层，区分静默损坏与缓存缺口，计算受影响闭包，搜索可回退历史版本，复用跨版本共享层，并输出每台终端的装载准入结论。

仅使用 Python 3 标准库，无第三方依赖。

## 快速执行

```bash
cd layer_integrity_guard

# 1. 生成固定种子样本（36 层、5 台终端、边缘夹具）
python3 generate_samples.py

# 2. 两次独立进程运行整案校验并生成差异清单
python3 run_demo.py

# 3. 用样本内嵌指纹真值、历史覆盖和边缘拒绝码做验收
python3 acceptance_check.py

# 4. 运行单元测试
python3 -m unittest discover -s tests -v

# 一键执行以上全部检查
./run_all.sh
```

主要产物：

- `generated_data/seed-20261206/manifest.json`：期望版本分层清单与真值指纹。
- `generated_data/seed-20261206/history.json`：三个历史版本覆盖清单，含一个不完整版本。
- `generated_data/seed-20261206/classroom_event.json`：课堂事件推送的期望版本。
- `generated_data/seed-20261206/terminals/`：5 台终端的缓存状态与真实层内容文件。
- `outputs/run_1.json`、`outputs/run_2.json`：两次独立运行的完整裁决报告。
- `outputs/consistency_report.json`：四项关键结果逐项比对与差异清单。
- `outputs/difference_list.md`：同一差异清单的人类可读表格。
- `outputs/acceptance_report.json`：207 项验收断言结果。
- `outputs/edge_invalid_result.json`、`outputs/edge_dep_broken_result.json`、`outputs/edge_history_incomplete_result.json`：边界路径输出。

## 单终端校验

```bash
python3 run_check.py verify \
  --manifest generated_data/seed-20261206/manifest.json \
  --cache generated_data/seed-20261206/terminals/T01_SILENT_CORRUPT/cache_state.json \
  --history generated_data/seed-20261206/history.json \
  --event generated_data/seed-20261206/classroom_event.json \
  --output outputs/t01_report.json

python3 run_check.py case \
  --case-dir generated_data/seed-20261206 \
  --output outputs/case_report.json
```

`case` 模式自动发现 `terminals/*/cache_state.json`，并在 `terminal_summary` 中给出终端清单裁决。

## 输入约定

分层清单每层包含：

```json
{
  "id": "L019",
  "length": 1024,
  "fingerprint": "sha256:<64位小写或大写十六进制>",
  "depends_on": ["L018", "L001"]
}
```

缓存状态支持 `entries` 多版本内容寻址记录，也支持 `layers` 按层标识映射。条目可带相对 `cache_state.json` 的 `path`；存在内容文件时程序会重新计算 SHA-256 与字节长度，而不是只信任缓存元数据。

历史版本包含 `version`、`sequence`、`complete`、`layers`，每层同样声明 `id/length/fingerprint`；`complete=false` 或 `missing_layer_ids` 表示历史版本自身不完整。

## 判定规则

1. **依赖图**：Kahn 堆按清单原始序号做确定性拓扑排序；悬空依赖、依赖环分别收集，任一存在即返回业务码 `E_DEP_BROKEN`，并列出涉及层、缺失依赖和环成员。
2. **拓扑校验**：依赖必须先于依赖方通过。首个直接本地检查失败的层作为首个失败层，输出其 1-based 拓扑位置；失败根层的全部传递依赖层标记为 `UNCHECKED`。同一拓扑层中的独立分支仍会继续校验。
3. **故障分类**：
   - 指纹不一致且长度一致：`SILENT_CORRUPTION`（静默损坏）。
   - 本地无可用层或内容文件缺失：`CACHE_GAP`（缓存缺口）。
   - 指纹或长度不一致的其他情况：`LENGTH_MISMATCH`。
   - 每条诊断带 `affected_closure`（根层加传递下游）和闭包规模；按失败类型输出并集闭包、单诊断闭包规模累加值和未校验层核算。
4. **回退搜索**：按 `sequence`/发布时间倒序检查历史版本。候选必须满足：版本完整、覆盖全部当前失败根层、候选各层指纹与长度在终端缓存中全部校验通过。命中后输出最近候选版本、复用层、候选专用缓存层和引用计数。
   - 没有任何完整历史版本：`RB_HISTORY_INCOMPLETE`（历史版本自身不完整）。
   - 有完整版本但覆盖或指纹依赖不满足：`RB_DEPENDENCY_UNSATISFIABLE`（依赖不可满足）。
5. **准入裁决**：
   - 全部层通过：`可装载` / `LOADABLE`。
   - 仅缓存缺口或损坏但无可用回退候选：`需补取` / `FETCH_REQUIRED`，按失败根层长度估算补取字节。
   - 存在指纹损坏类故障且找到已验证回退候选：`需回退` / `ROLLBACK_REQUIRED`。
   - 终端清单逐项给出裁决、失败类型、首个失败层、回退版本/原因码、缓存命中数和网络字节量。
6. **跨版本复用**：以 `(layer_id, fingerprint)` 为内容键统计被期望版本和历史版本引用的版本数。只有精确指纹一致且当前拓扑校验通过的层才进入 `cross_version_reusable_layers`；同 ID 不同指纹、当前路径未通过、候选未引用等情况输出原因码。
7. **严格输入**：缺少 `fingerprint`、`length` 非正整数或指纹格式不合法时，请求直接拒绝，业务码 `E_INVALID_INPUT`，错误明细包含层标识与字段名；不会用默认值继续，也不会生成准入结论。依赖图损坏返回 `E_DEP_BROKEN`。
8. **固定种子重复执行**：`run_demo.py` 在两个独立 Python 进程中生成同一份固定样本并运行整案校验；一致性比对忽略真实计时字段，逐项比较逐层状态、首个失败层、回退候选和准入裁决。

## 当前固定样本结果

| 终端 | 故障设计 | 首个失败层（位置） | 诊断与闭包 | 回退/原因 | 裁决 |
| --- | --- | --- | --- | --- | --- |
| `T00_READY` | 全部缓存正常 | 无 | 0 | 不需要 | 可装载 |
| `T01_SILENT_CORRUPT` | `L019` 等长异指纹，含旧版候选缓存 | `L019`（19） | 静默损坏 1 条，闭包 7 层 | `v2026.11.10` | 需回退 |
| `T02_MULTI_GAP` | `L011`、`L012` 同层独立缺口 | `L011`（11） | 缓存缺口 2 条，闭包分别 17、21 层 | `RB_DEPENDENCY_UNSATISFIABLE` | 需补取 |
| `T03_ONE_GAP` | 仅 `L023` 缺失 | `L023`（23） | 缓存缺口 1 条，闭包 6 层，补取 1338 字节 | `RB_DEPENDENCY_UNSATISFIABLE` | 需补取 |
| `T04_MIXED_NO_ROLLBACK` | `L014` 缺口 + `L016` 静默损坏 | `L014`（14） | 两类诊断各 1 条，闭包 11、13 层 | `RB_DEPENDENCY_UNSATISFIABLE` | 需补取 |

`outputs/consistency_report.json` 中 `consistent=true`、四项关键差异数为 0、忽略计时字段后的完整业务差异数为 0。`outputs/acceptance_report.json` 记录 207 项通过的独立核对。

## 代码结构

- `layer_guard/schema.py`：严格 JSON 输入解析与指纹格式校验。
- `layer_guard/topology.py`：确定性拓扑排序、Kosaraju SCC、环/悬空检测与传递闭包。
- `layer_guard/verifier.py`：缓存内容复算、拓扑传播校验、故障分类和闭包核算。
- `layer_guard/rollback.py`：历史版本搜索、引用计数和跨版本复用。
- `layer_guard/adjudicate.py`：准入裁决策略与网络字节汇总。
- `layer_guard/sample.py`：固定种子样本和边缘夹具生成。
- `layer_guard/consistency.py`：两次运行的规范化差异比对。
- `layer_guard/cli.py`、`runner.py`：命令行与整案编排。
- `tests/test_layer_guard.py`：9 个标准库单元测试。
