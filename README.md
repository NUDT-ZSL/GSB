# 机场地面保障影子通道隔离准入回放

本项目在单机离线进程中回放各班组保障事件与订阅请求，逐条执行可见性矩阵、跨班组写入白名单、影子通道投递和账号绑定校验，并将完整证据链写入 SQLite。系统不创建、不连接任何生产通道。

## 项目结构

```text
config/experiment.json          固定种子、班组规模、违规比例、输入输出路径
data/                            生成后的账号、矩阵、白名单、请求样本
isolation_replay/                装载、裁决、模拟器、报告、生成器、SQLite 实现
artifacts/                       报告 JSONL 与 SQLite 证据库
tests/                           pytest 准入、违规、投递、对账与幂等测试
scripts/generate_sample_data.py  重新生成固定种子样本
```

## 环境与运行

```bash
python3 -m pip install -r requirements.txt
python3 scripts/generate_sample_data.py
python3 -m isolation_replay run
pytest -q
```

生成器只依赖固定种子和配置文件，重复执行会得到字节一致的样本。`run` 会先确认 SQLite 路径可写，再装载、裁决和投递。

## 输入格式

`data/requests.csv` 用 `record_type` 区分 `event`、`subscription` 与 `mixed`，用 `operation` 表示 `subscribe`、`write` 或 `both`。有效请求统一形成规范化清单，保留原始相对顺序；以下记录进入装载错误清单：

- `source_team` 不在影子账号清单。
- `(source_team, equipment_id)` 不在账号清单绑定关系内。
- `topic` 为空。
- `request_time` 无法解析或相对上一条有效请求不是单调递增（允许相同时刻）。
- 请求标识为空或重复、操作类型未知。

每条装载错误包含 `source_file`、`source_line`、`request_id`、`team`、`field`、`reason` 与原始值。

`data/shadow_accounts.csv` 定义班组、账号、设备、独立影子通道和连接状态。`data/visibility_matrix.csv` 定义班组到话题的允许关系，缺项视为拒绝；话题支持 `*?[]` glob。`data/write_whitelist.csv` 只约束跨班组写入，同班组写入无需白名单。

## 裁决与投递

- 订阅准入由可见性矩阵决定；跨班组写入由白名单决定。
- 每个裁决记录 `admitted`、目标影子通道、订阅/写入各自的准入结果、命中的矩阵或白名单条目编号；缺项记录为 `MISSING:VISIBILITY:...`、`MISSING:WRITE-WHITELIST:...` 或 `MISSING:CHANNEL:...`。
- 同一请求同时触发订阅和写入违规时，只生成一条违规证据，`violation_types` 与 `boundary_rule_ids` 同时列出全部命中规则。
- 每个有效请求只生成一条投递记录，`delivery_seq` 与请求顺序一致。状态为 `delivered`、`failed` 或 `not_delivered`。
- 投递前校验目标通道存在、通道已订阅话题、来源账号已连接、目标账号已绑定通道。裁决通过但通道缺失、未订阅或账号未绑定，会记录 `failed`，不会伪造成功。

## 报告与放行建议

`artifacts/isolation_report.json` 包含：

- 按班组的有效请求数、准入通过数、订阅拦截数、写入拦截数、装载错误数、投递成功/失败数。
- 全局违规数量、违规类型统计与投递状态统计。
- `reconciliation` 逐项检查请求、裁决、投递、违规和班组汇总是否一致。

建议规则：

- 存在已准入的跨班组订阅或跨班组订阅违规：`阻断`。
- 仅存在被拦截的跨班组写入违规：`有条件放行`。
- 无边界违规但存在通道/账号落点失败或装载错误：`有条件放行`。
- 无违规且全部投递有落点：`放行`。

当前固定样本生成 48 条原始请求，其中 38 条有效、10 条装载错误、13 条合并违规请求；25 条准入并成功投递，13 条被拦截且未投递。报告对账通过，但存在跨班组订阅违规，因此建议为 `阻断`。

## 证据链回查

```bash
python3 -m isolation_replay query --request-id REQ-0009
python3 -m isolation_replay query --team RAMP_B
```

按请求标识返回规范化请求、裁决、违规、投递和装载错误；装载错误请求标识同样可回查。按班组返回班组报告、该班组相关装载错误及所有出站/入站请求的完整证据链。

SQLite 使用确定性 `run_id`（由配置哈希、种子和输入文件指纹生成）。同一固定种子输入重复运行时，请求、裁决、违规、投递和报告字段保持一致，不会追加重复业务记录。
