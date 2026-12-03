# 游乐设施传输链路变更风险诊断

本项目用确定性样本评估“设备状态上报 -> 多级传输链路 -> 检测事件”的变更风险，输出受影响设备/检测项、异常分类、风险分级、审批建议、回滚轨迹及无变更基准差异，并持久化到 SQLite，提供 127.0.0.1 上的 JSON 行诊断服务。

运行环境为 Python 3.10+。业务实现只依赖标准库 `sqlite3`、`socket`、`json`、`argparse`、`random`（另用 `sys` 读取命令行参数）；不安装第三方包。

## 快速开始

```bash
# 完整分析：生成变更样本、独立生成基线、计算风险/回滚/差异、写 SQLite
python3 main.py analyze --seed 20261204 --db artifacts/audit.db --output artifacts/analysis.json

# 将完整报告直接输出到标准输出
python3 main.py analyze --seed 20261204 --output -

# 确定性、受影响集、独立风险参考、回滚差异、SQLite 回查自检
python3 main.py selftest --output artifacts/selftest.json --db artifacts/selftest.db

# 独立参考实现从报告重算风险等级
python3 reference_check.py artifacts/analysis.json

# 启动诊断服务（先完成 analyze）
python3 main.py serve --db artifacts/audit.db --host 127.0.0.1 --port 8765

# 审计回查
python3 main.py audit --db artifacts/audit.db --plan-id CHG-RIDE-20261204-N6-L5
python3 main.py audit --db artifacts/audit.db --check-id C-D2-02

# 标准库 unittest 验收
python3 -m unittest discover -s tests -v
```

无子命令时默认执行 `analyze`，因此 `python3 main.py --seed 42` 等价于 `python3 main.py analyze --seed 42`。
`analyze` 总会在标准输出打印完整报告；指定 `--output` 时还会同时写文件，过程摘要则写到标准错误，避免污染 JSON 输出。

## 默认固定样本结果

默认参数为 `seed=20261204, device_count=6, chain_depth=5, event_horizon=120`。

- 变更方案：`CHG-RIDE-20261204-N6-L5`
- 变更目标：设备 `D2`，链路节点 `L2`、`L3`
- 直接受影响设备：`D2`、`D4`
- 间接受影响设备：`D3`、`D5`、`D6`
- 受影响检测项：`C-D2-01`、`C-D2-02`、`C-D3-01`、`C-D3-02`、`C-D4-01`、`C-D5-01`、`C-D6-01`

异常分类：

| 检测项 | 异常类型 |
| --- | --- |
| `C-D2-01` | `STALE` |
| `C-D2-02` | `MISSING`, `STALE` |
| `C-D3-01` | `DUPLICATE` |
| `C-D3-02` | `DUPLICATE`, `MISSING` |
| `C-D4-01` | `STALE` |
| `C-D5-01` | `MISSING` |
| `C-D6-01` | 无 |

风险分级：

| 检测项 | 分数 | 等级 |
| --- | ---: | --- |
| `C-D2-01` | 5.75 | `MEDIUM` |
| `C-D2-02` | 10.75 | `CRITICAL` |
| `C-D3-01` | 4.25 | `MEDIUM` |
| `C-D3-02` | 8.25 | `HIGH` |
| `C-D4-01` | 6.25 | `MEDIUM` |
| `C-D5-01` | 7.25 | `HIGH` |
| `C-D6-01` | 2.75 | `LOW` |

审批建议为 `BLOCK`（阻断），因为存在 `CRITICAL` 检测项 `C-D2-02`。

原始回滚剧本写成 `RB-02(L3) -> RB-03(L2)`，但 `L2` 是 `L3` 的上游，且 `RB-02` 声明依赖 `RB-03`。系统输出两个冲突依据（显式依赖与拓扑顺序），调整为：

```text
RB-01 QUIESCE(L2)
RB-03 RESTORE_ROUTE(L2)
RB-02 RESTORE_ROUTE(L3)
RB-04 RESET_DEVICE(D2)
RB-05 RESET_DEVICE(D3)
RB-06 RESET_DEVICE(D4)
RB-07 REPLAY_EVENTS(MISSING_DETECTIONS)
RB-08 VERIFY(ALL)
```

回滚后逐检测项与独立无变更基准比较：结论全部一致，仅 3 个回放检测事件存在 `+3` 逻辑时刻抖动，均在容忍窗口内，因此无不可容忍差异，首个差异项为 `C-D2-02`。

## 样本生成与校验

```bash
python3 main.py generate --seed 20261204 --output artifacts/sample.json
python3 main.py generate --seed 20261204 --with-baseline --output artifacts/sample_and_baseline.json
python3 main.py validate --input artifacts/sample.json
```

生成器包含：

- 设备台账：`device_id`、`subsystem`、`check_ids`、`report_period`、`ingress_node`、`status_types`
- 链路拓扑：节点、上游连接、允许状态类型
- 按逻辑时刻排序的状态上报事件与检测事件
- 变更方案：涉及设备/链路节点、变更类型、故障注入声明、回滚剧本
- 历史异常事件记录与历史回滚记录

装载时校验设备/检测项/节点引用、状态类型、事件节点一致性、状态上报/检测事件时刻非递减、事件标识唯一、拓扑无环。失败统一输出 `E_SAMPLE_INVALID`，工程摘要按 `category/code/message/refs` 排序，并给出按类别汇总的 issue 数；不是合法 JSON 的样本同样归一为该校验错误。

## 风险计算

风险分数严格按以下公式计算，报告与独立参考实现均使用它：

```text
impact_score =
    propagation_weight (DIRECT=2.0, INDIRECT=1.0)
    + min(2.0, 0.25 * affected_check_count)

severity_score =
    sum(anomaly_type_weights)
    + min(3.0, 0.5 * history_occurrences)

anomaly_type_weights:
    MISSING=4.0, STALE=2.0, DUPLICATE=1.0

risk_score = impact_score + severity_score
```

等级阈值：

- `LOW`: `score < 4.0`
- `MEDIUM`: `4.0 <= score < 7.0`
- `HIGH`: `7.0 <= score < 10.0`
- `CRITICAL`: `score >= 10.0`

审批策略：任意 `CRITICAL` 为 `BLOCK`；否则存在 `HIGH` 为 `CONDITIONAL`；否则为 `PASS`。每个风险项都输出 `rationale`，包含传播类型、受影响总数、异常类型/次数、历史频次、各项权重和分数。

## 传播与异常

传播图方向为：

```text
上游链路 -> 下游链路 -> 挂接设备 -> 检测项
变更设备 -> 其入口链路 -> 下游链路/设备 -> 检测项
```

直接受影响为变更方案显式设备及显式链路节点上的设备；间接受影响为沿下游方向可达、且不在直接集合中的设备。每项均带 `path`，例如 `link:L3 -> link:L4 -> device:D3 -> check:C-D3-02`。

异常推演按逻辑时刻进行：

- `STALE`：相邻状态上报间隔大于 `report_period * stale_multiplier`
- `DUPLICATE`：同一设备、同一状态类型相邻事件间隔不超过 `duplicate_window`
- `MISSING`：检测项在应有检测时隙的 `detection_tolerance` 窗口内无检测事件

输出同时给出变更前（独立基线）与变更后的异常汇总、检测项结论和逐项原因。

## SQLite 审计

默认数据库为 `artifacts/audit.db`。核心五类实体及关联：

- `change_plan`: 变更方案
- `check_item`: 检测项
- `risk_grade`: 风险等级与逐项依据，外键关联 `change_plan`、`check_item`
- `rollback_step`: 回滚步骤与每步预期状态，外键关联 `change_plan`
- `diff_item`: 回滚后差异项，外键关联 `change_plan`、`check_item`
- `plan_affected_check`: 方案与受影响检测项的关联及传播路径

`risk_grade` 保存 `risk_level`、`risk_score`、`impact_score`、`severity_score`、传播路径、异常类型、历史频次和完整 `rationale_json`；`rollback_step` 保存可行序列、动作、目标及 `expected_state_json`，其中包含各受影响设备的 `state_event_counts`、逐检测项的 `detection_event_stream`（事件数、期望时隙数、缺失时隙、结论）、`device_states` 和 `replayed_events`；`diff_item` 保存基线/回滚值、路径、容忍标记和时隙差。

审计命令支持 `--plan-id`、`--check-id` 单独或组合过滤，返回检测项、风险依据、该方案完整回滚轨迹及检测项差异。

## 诊断服务协议

服务只允许绑定 `127.0.0.1`，TCP 上按“一行一个 JSON 对象”收发。请求按检测项查询，`plan_id` 可选：

```json
{"check_id":"C-D2-02","plan_id":"CHG-RIDE-20261204-N6-L5"}
```

成功响应采用 PostgreSQL 风格的结果集字段 `columns`、`rows`、`row_count`，并返回 `request_count`：

```json
{
  "status": "OK",
  "code": "OK",
  "command": "SELECT",
  "columns": ["plan_id", "check_id", "...", "rollback_summary"],
  "rows": [{"plan_id":"...", "check_id":"C-D2-02", "risk_level":"CRITICAL", "...": "..."}],
  "row_count": 1,
  "request_count": 1
}
```

每行 `rows` 中包含 `risk_rationale`、`propagation_path`、`rollback_summary`（步骤序列、每步剩余异常与检测结论）、`diff_summary`。

以下情况使用统一业务错误码 `E_DIAG_REQUEST`：

- 畸形 JSON
- 请求不是 JSON 对象
- 缺少 `check_id`
- 未知检测项或变更方案

服务每处理一行都输出请求日志并携带递增的 `request_count`；响应体也带同一计数。绑定端口失败时输出 `E_PORT_IN_USE` 并以非零码退出；非回环地址输出 `E_HOST_INVALID`；未初始化的审计库输出 `E_DB_UNAVAILABLE`。

## 代码结构

```text
main.py                     # 命令行入口
reference_check.py          # 独立风险等级重算入口
safe_link/generator.py      # 确定性样本与结构校验
safe_link/engine.py         # 传播图、异常、风险、回滚、基准差异
safe_link/store.py          # SQLite 五类实体持久化与审计查询
safe_link/server.py         # 127.0.0.1 JSON 行诊断服务
safe_link/reference_risk.py # 不依赖分析引擎的独立风险公式
safe_link/cli.py            # generate/analyze/validate/audit/serve/selftest
tests/test_acceptance.py    # 标准库 unittest 验收
```

所有样本、回滚轨迹与基线均由本地生成器产生；同一 seed 和参数重复执行得到相同报告与数据库记录。
