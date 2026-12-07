# 冷链船舶船岸货况事件整形内核

本项目只用 Python 3 标准库实现一套可反复运行、可逐项回查的冷链船岸链路整形内核：
固定种子生成舱位/链路/事件样本，完成输入拒绝、十进制令牌桶、优先级队列、按轻重丢弃、
超时转人工补录、滑动窗口速率核验、下一次到港建议账目和 SQLite 原子落库。

## 一键运行与验收

```bash
# 重新生成 samples/ 下的固定种子样本（默认种子 20261208）
python3 scripts/generate_samples.py

# 运行内核，写出 artifacts/run/ 与 artifacts/db/coldchain_link.db
python3 main.py run --run-id RUN-DEFAULT-1093

# 运行内嵌真值、令牌链、窗口账目、SQLite 回查和重放一致性验收
python3 scripts/acceptance_check.py

# 标准库单元测试
python3 -m unittest discover -s tests -v
# 若环境装有 pytest，也可运行：
python3 -m pytest -q
```

验收脚本成功时输出 `[PASS] checks=41/41 mismatches=0`，报告写入
`artifacts/acceptance/acceptance_report.json`；失败时退出码为 `1`。

## 目录结构

- `coldchain_link/loader.py`：三类输入加载、字段校验、舱位引用、序号去重和时刻倒序拒绝。
- `coldchain_link/common.py`：`Decimal` 转换、原子 JSON/JSONL 写入、哈希与序列化。
- `coldchain_link/model.py`：舱位、链路配置版本、货况事件和拒绝记录模型。
- `coldchain_link/token_bucket.py`：十进制令牌桶、滚动补桶、版本切换保留令牌。
- `coldchain_link/queueing.py`：优先级堆、队列快照、丢弃受害者选择。
- `coldchain_link/kernel.py`：事件驱动编排、入队/出队、丢弃、超时和守恒账目。
- `coldchain_link/windows.py`：逻辑时刻到滑动核验窗口编号的归属。
- `coldchain_link/accounting.py`：逐窗口事件数、令牌消耗和越界判定。
- `coldchain_link/advice.py`：舱位×优先级统计与突发容量/队列上限建议。
- `coldchain_link/storage.py`：SQLite schema、单事务原子写入和回查 API/CLI 查询。
- `coldchain_link/generator.py`：固定种子样本与内嵌真值生成器。
- `coldchain_link/verification.py`：独立验收和重放比对。
- `samples/`：已生成的舱位清单、两版本链路配置、91 条原始事件和 `ground_truth.json`。
- `scripts/`：生成、运行和验收便捷脚本。
- `tests/`：令牌桶、队列裁决、样本端到端、SQLite 版本历史测试。

## 输入文件

默认输入目录 `samples/` 包含：

| 文件 | 内容 |
| --- | --- |
| `cabins.json` | 舱位清单：`cabin_id`、名称、货类、箱量等 |
| `link_config.json` | 链路配置版本数组、令牌速率、突发容量、窗口长度、队列上限、单程时延、新鲜度参数和 `simulation_end_at` |
| `events.jsonl` | 每行一条货况事件，按处理顺序排列 |
| `ground_truth.json` | 生成器内嵌的拒绝、时钟偏移、丢弃、超时和窗口真值 |
| `generator_manifest.json` | 种子、记录数和文件清单 |

事件必须包含：

- `event_id`：事件标识；
- `cargo_key`：货况业务键；
- `cabin_id`：必须能在舱位清单中解析；
- `sequence_no`：全样本唯一整数，布尔值不算序号；
- `collected_at`：船端采集逻辑时刻，十进制秒偏移；
- `sent_at`：船端发送/进入整形序列的逻辑时刻；
- `priority`：`HIGH`、`MEDIUM`、`LOW` 或 `P1/P2/P3`。

所有速率、容量和逻辑时刻均以十进制字符串进入 `Decimal`，不经过 `float` 累加。
当 `collected_at > sent_at` 时标记 `clock_skew=true`，用于复现“采集时刻晚于发送时刻”。

以下记录进入 `rejections.json` 并排除出后续整形：引用不存在舱位、采集逻辑时刻相对前一条
可解析时刻倒序、序号重复、缺少业务键/时刻/序号、优先级或十进制数非法。拒绝清单保留事件标识、
输入行号、原因码和完整原因列表；`input_summary.json` 给出接收总数、有效数、拒绝数以及
按舱位的接收/有效分布。

## 核算口径

### 令牌桶与窗口

- 首个配置版本在其 `effective_at` 初始化，令牌数等于 `burst_capacity`。
- 每次推进到事件或令牌就绪时刻时，按配置时间段分段滚动：
  `tokens = min(burst_capacity, tokens + refill_rate * elapsed)`（桶满时不重复累积）。
- 配置速率或突发容量在 `effective_at` 切换时，先按旧参数补到切换边界，再切换新版本；
  当前令牌数原样保留，后续按新参数续算。若突发容量下调导致保留令牌高于新容量，也不立即截断，
  待消耗到新容量以下后再恢复补充。
- 事件在优先级队列出队并实际占用链路时消耗 `token_cost`（样本均为 `1`）。
  `token_ledger.jsonl` 逐条记录入桶/消耗时刻、配置版本、消耗前后令牌、窗口编号和排队时长。
- 窗口采用长度 `window_seconds=10` 的周期滑动核验网格，步长等于窗口长度；窗口为半开区间
  `[start, end)`。`t=10.000` 归入 `W02`，`t=30.000` 归入 `W04`，跨窗事件按令牌消耗
  （入桶）时刻归属，而不是按输入文件位置或岸端到达时刻。
- 窗口判定使用十进制比较：`token_consumed > contract_average_rate * window_seconds` 时为
  `OVER_LIMIT/越界`，并列出全部成因事件序号和同刻突发序号。

### 队列排序与丢弃

队列使用堆排序，出队键为：

```text
(priority_rank 升序, collected_at 升序, sequence_no 升序, event_id 升序)
```

即高优先级先出；同优先级按船端采集时刻；采集时刻相同按序号。每次入队、出队、容量驱逐、
令牌压力丢弃和超时移除都在 `queue_snapshots.jsonl` 中保存操作前后的完整/摘要队列快照。

队列长度在入队后超过当前版本 `queue_capacity` 时登记 `capacity_triggers.json`，包含触发时刻、
触发事件序号、配置版本、容量和入队后长度。丢弃选择键为：

```text
(priority_rank 降序即低优先级优先,
 expired 优先,
 到期时刻/采集时刻最早,
 collected_at, sequence_no, event_id)
```

也就是先丢最低优先级；同优先级若已有到期事件，先丢时效最差（到期最早/逾期最多）者；
否则丢采集最早者。容量上限和令牌不足两类触发都只选择上述受害者逐条丢弃，不清空队列。
样本中没有任何 `HIGH` 事件被丢弃，高优先级未过期事件不会被低优先级事件挤掉。

### 超时处置

链路采样给出单程时延估计 `one_way_delay_seconds=1.500`，业务新鲜度预算为
`freshness_seconds`。内核把“最晚出队/发送时刻”定义为：

```text
deadline_at = collected_at + freshness_seconds - one_way_delay_seconds
```

其含义是：若事件在 `deadline_at` 前出队，按 `dequeue_at + one_way_delay` 估计的岸端到达
时刻仍不晚于 `collected_at + freshness_seconds`。调度器在每个时钟推进点和到达组边界扫描到期
事件；超时事件移出待整形队列，写入 `timeout_records.jsonl`，转人工补录，并记录到期时刻、
实际移出（出队）时刻和 `actual_dequeue_at - deadline_at` 超出量。

### 建议账目

`advice_account.json` 与 `advice_report.md` 按 `舱位 × 优先级` 汇总总数、发送/丢弃/超时数、
丢弃率、超时率、平均排队时长、最大排队时长、组内峰值队列和涉及窗口；再据此给出：

- `queue_capacity` 调整值及触发次数、`queue_full` 丢弃、最大同刻到达和依据舱位/窗口；
- `burst_capacity` 调整值及令牌不足丢弃、最大突发组、越界窗口超额令牌；
- 老龄低优先级组的老化提权/超时转出建议；
- 每个越界窗口的成因序号和建议额外打散秒数。

## 默认样本验收真值

固定样本包含 91 条原始记录：86 条进入整形，5 条拒绝。最终账目守恒为
`63 SENT + 19 DROPPED + 4 TIMEOUT = 86`。

| 窗口 | 成功事件数 | 令牌消耗 | 合同速率 | 判定 |
| --- | ---: | ---: | ---: | --- |
| `W01 [0,10)` | 21 | 21.000 | 2.000/s | 越界 |
| `W02 [10,20)` | 22 | 22.000 | 2.000/s | 越界 |
| `W03 [20,30)` | 11 | 11.000 | 1.000/s | 越界 |
| `W04 [30,40)` | 9 | 9.000 | 1.000/s | 未越界 |
| `W05 [40,50)` | 0 | 0.000 | 1.000/s | 未越界 |

内嵌丢弃真值：

- `queue_full`：`EVT-0111` 至 `EVT-0118`、`EVT-0407` 至 `EVT-0410`、`EVT-0809`/`EVT-0810`，共 14 条。
- `token_insufficient`：`EVT-0119`、`EVT-0206`、`EVT-0411`、`EVT-0414`、`EVT-0416`，共 5 条。
- 超时人工补录：`EVT-0811`/`EVT-0812`/`EVT-0813`/`EVT-0814`，到期时刻分别为
  `26.600/26.700/26.800/26.900`。
- 时钟偏移真值包含突发尾部 `EVT-0118`、`EVT-0119`、`EVT-0120` 和最后一组
  `EVT-1101` 至 `EVT-1106`。

`scripts/acceptance_check.py` 不仅比对上述清单，还独立重算十进制令牌链、窗口求和、
JSONL 与 SQLite 回查一致性，并验证固定种子重新生成和两次重放核心文件哈希一致。

## SQLite 回查

每次 `run` 在一个 SQLite 事务中写入 `runs`、`link_configs`、`run_configs`、`rejections`、
`event_accounts`、`token_ledger`、`queue_snapshots`、`drop_records`、`timeout_records`、
`capacity_triggers`、`window_accounts` 和 `advice_records`。配置版本以独立表保存，同一数据库
中多次运行使用不同 `run_id` 时，旧运行和旧配置账目不会被覆盖；相同 `run_id` 重跑只替换该运行。

常用回查：

```bash
# 按舱位和窗口区间查看事件终态/原因
python3 main.py query --cabin C01 --window-from W01 --window-to W03

# 回查某条超时事件
python3 main.py query --event-id EVT-0811
python3 main.py query --table timeouts --cabin C01 --window W03

# 回查丢弃与窗口账目
python3 main.py query --table drops --cabin C04
python3 main.py query --table windows
python3 main.py query --table ledger --window W02
```

也可在 Python 中调用 `coldchain_link.storage.query_events` 和 `query_table`。

## 产物说明

默认运行产物位于 `artifacts/run/`：

- `run_report.json`：完整运行账目（含 Decimal 字符串和全部快照）。
- `input_summary.json`：输入分布、舱位和配置快照及文件 SHA-256。
- `rejections.json`、`event_accounts.jsonl`、`token_ledger.jsonl`。
- `queue_snapshots.jsonl`、`capacity_triggers.json`。
- `drop_records.jsonl`、`timeout_records.jsonl`。
- `window_accounts.json`、`window_accounts.csv`。
- `cabin_priority_statistics.json`、`advice_account.json`、`advice_report.md`、`summary.txt`。

SQLite 默认路径为 `artifacts/db/coldchain_link.db`；验收数据库为
`artifacts/db/acceptance.db`，验收报告为 `artifacts/acceptance/acceptance_report.json`。
