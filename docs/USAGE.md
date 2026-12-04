# 山地救援 UDP 接收端恢复内核 — 使用与设计说明

本项目是一个仅依赖 Python 3 标准库（`sqlite3`、`json`、`random`、`argparse`、`unittest` 等）的本机可反复运行的接收端恢复内核。它把固定种子生成的救援终端 UDP 数据报发送记录与无线链路到达真值作为输入，完成序列号重排序、有限窗口维护、空洞定时器与重传请求、去重与乱序统计、超时不可恢复判定与上报，并用 SQLite 持久化全部窗口状态，支持进程中断/异常退出后续接。

## 一键验收

在仓库根目录（WSL Ubuntu，Python 3.9+，无需安装第三方包）执行：

```bash
bash scripts/run_demo.sh
```

或使用 Make：

```bash
make demo        # 环境检查 + 生成 + 主内核 + 参考器 + 比对 + 重启验证 + 单元测试
make test        # 仅运行 unittest 套件（20 个用例）
make compare     # 生成并运行主内核/参考器/比对/真值交叉核对
make restart     # 仅运行 SQLite 重启续接验收
```

`scripts/run_demo.sh` 任一阶段失败即非零退出；全部通过时打印 `ALL ACCEPTANCE CHECKS PASSED`。当前固定种子 `20261205`、80 个数据报的基准结果为：交付 66/80（完整率 0.825）、重复到达 12 次（涉及 12 个序列号）、窗口内乱序缓存 59 次、不可恢复 14 个（与注入丢包集合完全一致）、重传超时触发 42 次（= 14 个丢包序列号 × 3 次上限），主内核与独立参考器 0 条差异，SQLite 重启/崩溃恢复后快照与一次不间断运行逐表相同。

## 目录结构

```
configs/default.json              固定预设：seed/丢包率/乱序深度/重复率/W/RTO/max_timeouts/路径
rescue/
  config.py                       配置加载、路径解析、JSONL 读写、发送记录校验
  generator.py                    固定种子生成器：发送记录 + 网络事件真值 + 注入摘要
  storage.py                      SQLite 持久化层（11 张表 + 快照）
  kernel.py                       主重组内核（事件驱动虚拟时钟、窗口、定时器、去重、持久化）
  reference.py                    独立参考重组器（不导入 kernel/storage，纯函数时间线模拟）
  compare.py                     报告逐条比对与差异类型、与注入真值交叉核对
  verification.py                 重启/硬崩溃续接验收（子进程跑真实 CLI + DB 快照比对）
  cli.py / __main__.py            命令行入口：generate/run/reference/compare/snapshot/verify-restart
tests/                            20 个 unittest 用例（生成确定性、场景、等价性、持久化、CLI）
scripts/check_env.sh              Python/sqlite3 环境检查
scripts/run_demo.sh               一键验收流水线
data/                             运行产物（生成数据、SQLite、报告、重启验证证据）
```

## 数据产物

生成器（`python3 -m rescue generate`）写出：

- `data/generated/send_records.jsonl`：每个序列号一行，字段含 `seq`、`index`、`payload_hex`（自描述载荷字节）、`send_ts_ms`（发送时刻，虚拟毫秒）、`session_id`。序列号从 `start_seq` 起按发送顺序单调连续分配。
- `data/generated/network_events.jsonl`：接收端实际到达轨迹，按 `(arrival_ts_ms, event_id)` 排序。丢包数据报没有到达行；乱序通过为原始包增加 `reorder_depth_units * send_interval_ms` 的确定性额外时延注入；一部分已到达包再追加一个 `kind="duplicate"` 的副本事件。每行带 `event_id`、`arrival_index`、`arrival_ts_ms`、`delay_ms`、`payload_hex`。
- `data/generated/truth_summary.json`：注入真值（`lost_seqs`、`duplicate_seqs`、`arrival_count_by_seq`、`max_reorder_overtake`、文件 sha256 等）。参考器不读取该文件；它只依据发送记录与配置重算，真值文件仅用于额外交叉核对。

所有随机流由 `seed` 派生为 5 条独立 `random.Random` 流（丢包/乱序/时延/重复/载荷），同一种子逐字节复现，换种子结果不同（有测试覆盖）。

## 核心语义（主内核与参考器共同遵守的规格）

时钟为确定性虚拟毫秒时钟，由事件到达时间与定时器截止时间驱动，不依赖墙钟，因此可复现、可比对。

1. 会话期望序列号 `expected` 初始化为首条发送记录的序列号（默认 `1001`），会话范围为 `[start_seq, start_seq + N - 1]`。读入发送记录时校验单调性与连续性，缺口/重复/回退输出诊断（`validate_send_records`，CLI 打印到 stderr，错误级诊断会拒绝运行）；运行期到达的序列号超出会话范围记 `seq_out_of_range` 诊断并拒绝。
2. 重排序窗口容量固定为 `W`，覆盖区间 `[expected, expected + W - 1]`（且不超过会话末端）。到达包分类：
   - `seq == expected`：立即交付，并沿缓冲连续级联交付，窗口向前滑动；
   - `expected < seq <= expected + W - 1`：乱序包，按序列号缓存入 `buffered`，记 `ooo_count` 与 `ooo_events`（含 `expected_seq`、`gap`）；
   - `seq` 已交付或已在缓冲：重复包，只交付一次，记 `dup_count` 与 `duplicate_arrivals`（含到达时刻与原因 `already_delivered` / `already_buffered`）；
   - `seq < expected` 且已交付：按重复处理，不回退窗口、不改 `expected`；
   - `seq > expected + W - 1`：超出窗口，记 `beyond_window` 诊断且不缓存（默认配置的固定种子数据保证不触发；边界场景由单测覆盖）。
3. 窗口内每个未到达序列号都是一个空洞，在 `holes` 表维护独立定时器：首次截止时间锚定为 `max(空洞创建时刻, 该序列号 send_ts_ms) + timeout_ms`（RTO 从发送/发现缺口的较晚时刻起算）；每次超时后若仍未达上限，`timeout_count` 加一，截止时间顺延 `fired_at + RTO`，并在 `requests` 表按序列号 upsert 唯一一条最新重传请求（`generated_at_ms` 为本次触发时刻、`timeout_count` 为累计次数）。数据报到达（无论此前超时几次）即移除该空洞及其待重传请求。同一时刻多个定时器到期按 `(deadline, seq)` 确定性顺序触发。
4. 某空洞累计超时达到 `max_timeouts` 后：写入 `unrecoverable` 上报记录（`seq`、`last_timeout_ms`、`timeout_count`、`reported_at_ms`），从 `holes` 与 `requests` 移除；内核的 `pump` 逻辑跳过该序列号推进 `expected`，并继续交付其后已缓存的连续包、跳过其他已不可恢复序列号，直到指向下一个活动空洞或会话结束。若该包在被判定不可恢复之后才到达，记 `late_after_unrecoverable` 诊断，窗口不回退（默认基准数据留有充足时序余量，不出现该情况；有专门单测）。
5. 到达轨迹处理完毕后 `drain_timeouts()` 继续驱动定时器，直到所有空洞都被交付或判定不可恢复，保证一次完整运行得到确定的终态。

乱序计数口径说明：报告中的 `ooo_count` 采用标准定义——到达时序列号严格大于当前 `expected` 且落在窗口上界内（即领先期望、需要缓存等待的包），每条都有明细可查。早于 `expected` 的到达属于已交付/已跳过区间，按重复或迟到判定处理，不计入乱序。

## SQLite 持久化与续接

数据库默认路径 `data/state/rescue.db`（配置 `paths.db`，可用 `run --db` 覆盖）。表：

- `meta`：`initialized`、`kernel`、`session_id`、`start_seq/end_seq/total_sent`、`expected_seq`、`clock_ms`、`event_cursor`（已处理事件数）、`finished`、`trace_fingerprint`；
- `delivered(seq, ord, payload_hex, delivered_at_ms)`：按交付顺序，重启后不重复交付；
- `buffered(seq, payload_hex, arrived_at_ms, event_id)`：窗口内有序缓存；
- `holes(seq, created_at_ms, deadline_ms, timeout_count, last_timeout_ms)`：空洞与定时器；
- `requests(seq, generated_at_ms, timeout_count, last_timeout_ms)`：每序列号仅最新一条待重传请求；
- `unrecoverable(seq, last_timeout_ms, timeout_count, reported_at_ms)`：不可恢复上报；
- `dup_events / ooo_events / timeout_log / diag_events`：审计明细；
- `counters(key, value)`：各计数器。

每个到达事件在一个事务内完成“定时器推进 + 分类 + 状态写入 + 游标推进 + 提交”；`--until-time` 截断运行会额外把时钟推进到截断时刻并提交。重启时 `ReassemblyKernel` 从全部表重建内存状态，CLI 依据 `event_cursor` 跳过已处理事件。`verify-restart` 用子进程真实执行：截断到虚拟时刻 1400ms 的中断运行 → 同库续跑；另做 `--crash-after 15` 触发 `os._exit(77)` 模拟硬杀 → 同库续跑；再与全新库不间断运行及参考器报告三方比对，并逐表比较 SQLite 快照。

## 命令参考

```bash
# 1) 生成固定种子数据（参数全部来自 configs/default.json，可复制后改 seed/丢包率/乱序深度）
python3 -m rescue generate --config configs/default.json

# 2) 主内核完整运行（--fresh 先删除旧库；--verbose 打印每个事件分类）
python3 -m rescue run --config configs/default.json --fresh \
  --report data/output/main_report.json --verbose

# 中断/续接演示：先在 1400ms 截断（写出 interrupted 报告并持久化），再直接重跑同一 DB
python3 -m rescue run --config configs/default.json --until-time 1400 \
  --report data/output/partial.json --label partial
python3 -m rescue run --config configs/default.json \
  --report data/output/main_report.json --label resume

# 硬崩溃模拟（处理 15 个新事件后 exit 77），随后续接
python3 -m rescue run --config configs/default.json --db /tmp/crash.db --fresh \
  --crash-after 15
python3 -m rescue run --config configs/default.json --db /tmp/crash.db

# 3) 独立参考重组器
python3 -m rescue reference --config configs/default.json \
  --report data/output/reference_report.json

# 4) 逐条比对（不一致时退出码 2；加 --truth 做注入真值核对，真值不符退出码 3）
python3 -m rescue compare \
  --main data/output/main_report.json \
  --reference data/output/reference_report.json \
  --out data/output/comparison.json \
  --truth data/generated/truth_summary.json

# 5) 查看数据库状态快照
python3 -m rescue snapshot --db data/state/rescue.db --out data/output/db_snapshot.json

# 6) 重启续接验收（可指定隔离工作目录与结果报告）
python3 -m rescue verify-restart --config configs/default.json \
  --work-dir data/restart_check --report data/output/restart_verification.json

# 7) 测试
python3 -m unittest discover -s tests -t . -v
```

相对路径按运行目录解析（脚本已切到仓库根）；也可用全局/子命令 `--root DIR` 指定基准目录，或用 `--db/--send-log/--events/--report` 覆盖配置中的路径。

## 报告与比对字段

主报告与参考报告使用同一 schema（`rescue-report/v1`），关键统计：

- `delivered_order` / `delivered_sorted`：交付序列（本实现中交付顺序即序列号递增顺序）；`delivered_count`、`completeness = delivered_count / total_sent`；
- `duplicate_count`、`duplicate_set`、`duplicate_arrivals`（含时刻与原因）；
- `ooo_count`、`ooo_events`；
- `unrecoverable_count/set/records`（含最后超时时刻与累计次数）；
- `retrans_request_total`（超时触发总次数 = 生成的重传请求次数）、`pending_requests`（终态通常为空，截断运行时为当前待重传列表）；
- `timeout_events`（每次超时的序列号/触发时刻/当次计数）、`counters`、`diagnostics`、`input_diagnostics`、`clock_ms`、`final_expected_seq`、`trace_fingerprint`。

`compare` 输出 `match` 与 `mismatches[]`，差异类型包括 `scalar_mismatch`、`set_only_in_main`、`set_only_in_reference`、`list_element_mismatch`、`dict_value_mismatch`、`per_seq_status_mismatch` 等，并给出字段、序列号与双方取值。

## 自定义场景

复制 `configs/default.json` 修改即可：`seed` 换种子；`loss_rate` 控制原始包丢弃概率；`reorder_depth` 控制最大乱序位移（单位为发送间隔）；`dup_rate` 控制重复副本比例；`window_w` 为 W；`timeout_ms` 为 RTO；`max_timeouts` 为不可恢复上限；`restart_cutoff_ms` 为重启验收截断时刻。若要构造边界用例，可直接调用 `rescue.generator.generate_dataset` 或像 `tests/` 那样手工构造 `send_records` 与 `events` 字典，再用 `ReassemblyKernel` / `run_reference` 运行。

设计上建议让 `window_w` 足够覆盖“丢包头部在 `max_timeouts * timeout_ms` 内跳过期间到达的新序列号”以及 `reorder_depth * send_interval_ms` 的乱序时延；默认预设已在固定种子上验证满足该余量，因此注入丢包集合与最终不可恢复集合严格相等、健康包不会被误判。

## 测试覆盖

- `tests/test_generator.py`：同种子逐字节确定性、异种子不同、序列号连续、事件有序且与载荷一致、真值集合一致、发送记录校验能发现缺口/重复；
- `tests/test_kernel_reference.py`：固定基准与 5 组极端参数（高丢包/大深度/小窗口等）下主内核与参考器 0 差异；手工精确场景覆盖顺序交付、乱序+两类重复+超时后到达恢复、达到上限不可恢复并级联跳过、越界/超窗诊断、不可恢复后迟到不回退；
- `tests/test_persistence_restart.py`：截断续接与全新运行报告及 SQLite 快照一致、完成库重载不重复交付、待重传请求跨重启保留；
- `tests/test_compare_cli.py`：比对器差异分类与退出码、CLI 全链路、`verify-restart` 子进程隔离验收。
