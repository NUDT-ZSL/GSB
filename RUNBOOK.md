# GSB 卫星地面站聚合链路内核 — 运行手册

仅依赖 Python 3 标准库（`sqlite3`、`json`、`argparse`、`dataclasses`、`unittest` 等），
无需安装第三方包。在 WSL Ubuntu / 任意 Linux 上均可运行（开发与验收环境为 Python 3.14）。

## 快速开始

```bash
# 一键：单元测试 + 独立验收 + 全流程演练（生成 gsb_ledger.db 与 reports/*.json）
./run_demo.sh

# 或分步执行（默认读取 samples/，账本写入仓库根目录 gsb_ledger.db）
python3 main.py load --reset --json
python3 main.py render --json
python3 main.py migrate --json
python3 main.py fault --json
python3 main.py shaping --json
python3 main.py query --stream S-2026-003 --json
python3 main.py query --member L-02 --json

# 独立验收（自带另一套哈希参考与暴力最小迁移枚举，退出码 0 表示全部通过）
python3 tools/verify_acceptance.py

# 单元测试
python3 -m unittest discover -s tests -v

# 重新生成固定种子样本（一般无需执行；样本已入库）
python3 tools/generate_samples.py
```

所有动作都支持 `--json` 输出结构化结果；不加 `--json` 时输出人类可读摘要。
全局可选参数：`--db`、`--streams`、`--members`、`--faults`、`--config`。

## 目录结构

```
main.py                     # CLI 入口（python3 main.py <action>）
run_demo.sh                 # 一键测试+验收+演练
gsb_kernel/                 # 内核包
  hashcore.py               # FNV-1a64 五元组哈希 + 权重区间划分（哈希规范的唯一实现 A）
  models.py                 # Stream/Member/FaultEvent/AppConfig 与枚举、默认配置
  errors.py                 # 业务错误码与 Issue
  loader.py                 # JSON 装载、五元组/容量/健康状态校验、规范化
  ledger.py                 # SQLite 账本 schema 与读写/查询
  metrics.py                # 利用率与双指标偏斜
  migration.py              # 最小迁移集合精确搜索（按基数递增枚举）
  fault.py                  # 故障健康权重重映射 + 恢复待回迁策略
  shaping.py                # 逐成员逐优先级令牌桶仿真与丢包/队列/容量核算
  engine.py                 # 动作编排（装载/迁移/故障/整形/渲染/查询）
  cli.py                    # argparse 命令行
samples/
  streams.json              # 26 条合规流 + 3 条故意不合规流（校验演练）
  members.json              # 5 条合规成员（含 degraded/down）+ 3 条不合规成员
  faults.json               # F-EVT-001 L-02 故障 / F-EVT-002 L-02 恢复
  config.json               # 哈希种子、阈值、健康权重因子、整形参数、丢包上限
  scenarios/overload/       # 人工构造：单一成员 M-A 超阈值（最小迁移 k=1）
  scenarios/fault/          # 人工构造：F-B 故障 + 恢复（3 条受影响流）
tools/generate_samples.py   # 固定种子生成器（含场景寻优）
tools/verify_acceptance.py  # 独立实现 B：逐流比对账本 + 暴力核对最小迁移 + 验收
tests/test_kernel.py        # 13 个 unittest 用例
reports/                    # 演练生成的结构化报告与规范化表
gsb_ledger.db               # 运行后生成的 SQLite 账本（仓库工作目录）
```

## 输入格式与校验

流清单顶层可为 `{"streams": [...]}` 或直接数组。每条流：

| 字段 | 说明 | 校验/错误码 |
| --- | --- | --- |
| `stream_id`（或 `id`） | 流标识 | 缺失 `E_STREAM_ID_MISSING`；重复 `E_DUPLICATE_STREAM_ID` |
| `src_ip`/`src_port`/`dst_ip`/`dst_port`/`protocol` | 五元组 | 缺字段 `E_STREAM_FIVETUPLE_INCOMPLETE`；IP 非法 `E_STREAM_IP_INVALID`；端口非 1..65535 `E_STREAM_PORT_INVALID`；协议非法 `E_STREAM_FIVETUPLE_INCOMPLETE` |
| `priority` | `1`高/`2`中/`3`低，或 `high/medium/low` | `E_STREAM_PRIORITY_INVALID` |
| `bandwidth_mbps` | 带宽需求，正数 | `E_STREAM_BANDWIDTH_INVALID` |
| `burst.frame_size_bytes`、`burst.burst_frames` | 帧突发特征（也支持平铺字段） | `E_STREAM_BURST_INVALID` |

成员状态：`link_id`（缺失 `E_MEMBER_ID_MISSING`，重复 `E_DUPLICATE_LINK_ID`）、
`capacity_mbps`（正数，否则 `E_MEMBER_CAPACITY_INVALID`）、
`current_utilization`（0..1 分数，否则 `E_MEMBER_UTILIZATION_INVALID`；
注意：由流需求算出的“分配利用率”允许超过 1，那正是拥塞/超阈值信号）、
`health`（`healthy/degraded/down`，兼容 `ok/up/warning/fault/outage` 等别名，
非法 `E_MEMBER_HEALTH_INVALID`）、`weight`（正数，默认 1，非法 `E_MEMBER_WEIGHT_INVALID`）。

故障事件：`event_id`、`link_id`（须在成员表中，否则 `E_FAULT_LINK_UNKNOWN`）、
`type`（`fault/recover` 及别名，非法 `E_FAULT_TYPE_INVALID`）、`ts`、`reason`。

任何不合规条目都记录到 `validation_errors` 表与 `reports/validation_issues.json`，
带流/链路标识与稳定错误码，然后跳过该条继续装载；CLI 不因坏条目中断
（若连一个合规成员都没有，`load` 返回明确业务错误 `GSB ERROR`，退出码 3）。

## 哈希与归属规范（可复现）

- 规范串：
  `gsb-five-tuple-v1;seed=<种子>;proto=<大写协议>;src_ip=<ip>;src_port=<端口>;dst_ip=<ip>;dst_port=<端口>`
- 整数哈希 = 规范串 UTF-8 的 **FNV-1a 64**（无符号，范围 `[0, 2^64)`）。
  不使用 Python 内置 `hash`（受 `PYTHONHASHSEED` 影响），跨进程/跨机器一致。
- 权重先转定点整数 `round(weight*1000)`（最小 1）；按累计权重对 `2^64`
  做整数下划分界，末段终点强制 `2^64`。段 `i` 为半开区间 `[start_i, end_i)`，
  哈希 `h` 的属主为第一个满足 `h < end_i` 的成员（`bisect_right`）。
- 账本中哈希以**十进制 TEXT** 存储（无符号 64 位可能超过 SQLite 有符号 INTEGER 上限），
  内核与独立验收均按整数比对。
- 初始归属按成员文件中的合规顺序建区间；同一输入+种子逐流可复现
  （验收 Phase 1 用两次独立装载的账本逐流比对）。
- 初始属主为 `degraded/down` 的流不丢弃：`current_assignments.assignment_state`
  分别标记 `owner_degraded/owner_unavailable`，并在装载结果中单独列出。

## 利用率与偏斜

- 成员分配利用率 `util = Σ(归属该成员流的 bandwidth_mbps) / capacity_mbps`；
  流数为归属计数（含 0 流成员）。
- 偏斜双指标：`max_util - mean(各成员 util)` 与成员间流数的**总体标准差**
  （除以成员数 n）。两者连同逐成员指标写入 `member_metrics` / `skew_summary`
  （`stage='initial'`）。

## 最小迁移搜索（`migrate`）

对每个计算利用率 `> overload_threshold`（默认 0.85）的源成员（或 `--member` 指定）：

1. 合格目标：非源、运行健康非 `down`、当前计算利用率严格低于源、
   有物理剩余容量；并受阈值余量约束 `demand_t + bw ≤ T*cap_t`。
2. 按迁出流**基数 k 从小到大**枚举源流子集，再枚举每条流的目标分配，
   逐方案校验：源迁移后 `util < T`（严格）、所有被写入目标 `util ≤ T`（不越阈）、
   全局 `max-avg` 偏斜严格下降、物理容量不超限。
3. 第一个存在可行解的 k 即**可证明的最小集合规模**；同基数下按
   `(迁移后 gap, 迁移后流数标准差, 排序流ID元组, 目标分配元组)` 确定性择优。
4. 不可行时返回 `feasible=false` 与结构化阻塞码：
   `NO_ELIGIBLE_TARGET`（无合格目标）、
   `INSUFFICIENT_TARGET_THRESHOLD_HEADROOM`（目标阈值内总余量不足）、
   `NO_FEASIBLE_COMBINATION`（枚举全部子集/分配无满足约束方案），
   并在 `migration_runs.blocked_reason/plan_json.blocking` 给出量化原因。
5. 默认执行迁移：追加 `ownership_ledger(stage='migration')`、更新
   `current_assignments`（状态 `migrated`）、写 `migration_runs/items`，
   并重算 `member_metrics(stage='after_migration')`、`skew_summary` 与
   `shaping_stats(stage='after_migration')`。`--dry-run` 只搜索与记账不改当前归属。

主样本 L-01 初始 util≈1.091，最小迁移为 2 条流（S-2026-002→L-04 200Mbps、
S-2026-020→L-03 191Mbps），迁移后 L-01≈0.700，目标最高≈0.596。

## 故障演练与恢复策略（`fault`）

- 处理 `samples/faults.json` 全部事件，或 `--event <id>` 单事件，
  或 `--link <id> [--type fault|recover]` 临时注入。
- `fault` 事件：把该链路运行态置 `down`；取其**当前**归属上的全部流
  （含此前迁移进来的流），用剩余可用成员的健康权重
  `weight × health_factor`（healthy=1.0 / degraded=0.5 / down=0.0）
  对**同一批流哈希值**重新做区间划分；每条切换写 `fault_switches` 与
  `ownership_ledger(stage='fault')`，原因含事件 ID、原由与落入区间。
- `recover` 事件：链路运行态恢复为基础健康，但 `member_runtime.return_state`
  置 `pending_return`；**不移动任何流**，并为该故障迁出的每条流追加
  `ownership_ledger(stage='recovery_hold', action='recovery_hold')`
  （from=to=当前属主，原因明确“不自动回抢”）。
- 演练后重算 `stage='after_fault'` 的指标与整形。

主样本：F-EVT-001 将 L-02 上 6 条流按健康权重重映射（确定性全部落入 L-01
新区间 `[0, 0.4*2^64)`）；F-EVT-002 恢复 L-02 并标记待回迁，6 条流保持在 L-01。

## 令牌桶突发整形（`shaping`，且 load/migrate/fault 自动计算）

- 粒度：每成员 × 每优先级（1 高 / 2 中 / 3 低）一行 `shaping_stats`，
  另每成员一行 `shaping_member_totals`。
- 整数策略参数：令牌速率 `token_rate_bps`（字节/秒，整数）与桶容量
  `bucket_capacity_bytes`（整数）。自动分配：高优先级保底
  `floor(capacity_bps × protected_share_high=0.4)`，且取 `max(保底, min(容量, 高优持续需求))`；
  中优先级取剩余速率中其需求部分；**低优先级只分配剩余速率**。
  配置中 `token_rate_mbps` / `bucket_capacity_bytes` 可给正整数覆盖（null=自动）。
- 流量模型：持续带宽按周期均匀到达（带小数累加器的整数字节核算），
  帧突发 `frame_size_bytes×burst_frames` 按确定性相位周期注入；
  以 `period_s=0.1s`、`substeps=10` 细粒度仿真 90 周期。
- 令牌桶不符合字节与队列溢出计为预计丢包；严格优先级工作保守调度
  （高先服务，天然获得受保护最小份额，低只用剩余服务额度）；
  每子步服务不超过 `capacity_bps×step_s`，故逐周期发送总量
  `max_period_sent_bytes ≤ cap_per_period_bytes`（`within_capacity=1`）。
- 高优先级预计丢包率必须 ≤ 配置 `loss_cap."1"`（主样本/验收场景为 0.01 或 0.02）；
  验收脚本对人工拥塞样本逐行核对该上限与容量不变量。

## SQLite 账本（`gsb_ledger.db`）

- `runs`：每次 CLI 动作一个 run（动作、时间、种子、配置快照）。
- `validation_errors`：装载校验问题（含错误码、引用 ID、原始 JSON）。
- `streams` / `members`：规范化主表（含五元组 JSON 与规范化负载）。
- `ownership_ledger`：**只追加**的逐流归属事件账
  （initial_assign / migrate / fault_remap / recovery_hold；含哈希、前后属主、规则、原因、明细）。
- `current_assignments`：每流当前属主与状态（初始/迁移/故障/待回迁保持）。
- `member_runtime`：基础健康、运行健康、有效权重、`return_state`（active/pending_return）。
- `member_metrics` / `skew_summary`：各 stage 的利用率与偏斜快照。
- `migration_runs` / `migration_items`：迁移方案与逐流迁移明细（含不可行结论）。
- `fault_events` / `fault_switches`：故障事件与逐流切换记录。
- `shaping_stats` / `shaping_member_totals`：逐成员逐优先级整形统计与容量核算。

复核查询：

```bash
python3 main.py query --stream S-2026-003 --json   # 该流全部归属事件/切换/迁移
python3 main.py query --member L-02 --json         # 该成员相关全部历史
sqlite3 gsb_ledger.db "SELECT stage,action,stream_id,from_link_id,to_link_id,reason FROM ownership_ledger WHERE stream_id='S-2026-003' ORDER BY ledger_id;"
sqlite3 gsb_ledger.db "SELECT code,ref_id,message FROM validation_errors;"
sqlite3 gsb_ledger.db "SELECT source_link_id,feasible,min_stream_count,blocked_code FROM migration_runs;"
sqlite3 gsb_ledger.db "SELECT event_id,stream_id,from_link_id,to_link_id FROM fault_switches;"
sqlite3 gsb_ledger.db "SELECT link_id,priority,token_rate_bps,bucket_capacity_bytes,drop_rate FROM shaping_stats WHERE stage='initial';"
```

## 验收与自检

- `tools/verify_acceptance.py`（独立实现，不导入 `gsb_kernel`）共 47 项检查：
  Phase 1 用独立 FNV/区间/利用率复算并逐流比对账本，外加跨两次装载的可复现性；
  Phase 2 对 `samples/scenarios/overload` 用暴力枚举确认最小迁移基数=1 且约束成立，
  并核对高优丢包上限与容量；Phase 2b 单链路样本确认 `NO_ELIGIBLE_TARGET` 不可行结论落账；
  Phase 3 对 `samples/scenarios/fault` 独立复算健康权重重映射、切换原因、
  恢复后 `pending_return` 且归属不变；Phase 4 在主样本上跑 migrate+fault 并与暴力最小基数（2）一致。
- `tests/test_kernel.py` 13 个用例覆盖哈希向量/区间边界、校验错误码、建账与历史、
  迁移最小性/不可行/ dry-run、故障与恢复保持、整形上限与容量、CLI JSON 出口。
- `./run_demo.sh` 顺序执行上述测试、验收与全流程演练，最终仓库留下
  `gsb_ledger.db` 与 `reports/` 下的结构化报告（`load_report.json`、
  `mapping_report.json`、`migration_report.json`、`fault_report.json`、
  `shaping_report.json`、`query_*.json`、规范化表与校验问题）。
