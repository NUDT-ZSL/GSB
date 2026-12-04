# 船坞检测资料汇聚网关 · 离线裁决内核

面向“船体超声 / 图像检测终端 → TLS → 汇聚网关 → 后端资料服务”的离线确定性裁决系统。
它按逻辑时刻推进连接事件，把 **ClientHello 服务名解析 → 证书映射路由 → 上游连接池复用 →
空闲超时回收 → 瞬断加权转投** 逐条算清，落盘可回溯轨迹与复用效率账目，并用一套
**独立编写的连接池推进实现** 交叉比对验收。

- 仅使用 Python 3 标准库（开发验证：Python 3.14；兼容 3.10+），无需第三方包、无需外部服务。
- 同一种子 + 同一事件数 + 同一池参数，重复运行生成的全部产物**逐字节一致**（产物不含墙钟时间）。

## 快速开始

```bash
cd dockyard_gateway_kernel

# 单次运行：指定种子、事件数量与三项连接池参数
python3 run.py \
  --seed 20261204 --events 180 \
  --max-connections 2 --max-concurrency 1 --idle-timeout 120

# 也可以用模块方式
python3 -m gw_kernel --seed 20261204 --events 180 \
  --max-connections 2 --max-concurrency 1 --idle-timeout 120

# 独立连接池推进实现比对（验收用）
python3 tools/independent_pool_check.py data/runs/seed-20261204-n180-mc2-cc1-it120

# 单元测试（含 TLS 畸形偏移、边界时序、FIFO、转投、重跑字节一致、比对器子进程）
python3 -m unittest discover -s tests -v

# 一键演示（紧参数问题态 + 调优态 + 比对 + 测试 + 对比账目）
bash tools/run_demo.sh

# 对比两次参数调整的后端账目
python3 tools/compare_runs.py \
  data/runs/seed-20261204-n180-mc2-cc1-it120 \
  data/runs/seed-20261204-n180-mc8-cc4-it260
```

`--data-dir` 可指定数据根目录（默认项目内 `data/`）。运行目录命名为
`data/runs/seed-<种子>-n<事件数>-mc<最大连接数>-cc<每连接并发>-it<空闲超时ms>/`，
不同参数组合互不覆盖，便于横向对比。

## 目录结构

```
dockyard_gateway_kernel/
├── run.py                     # 命令行入口（python run.py ...）
├── requirements.txt           # 仅标准库说明
├── gw_kernel/
│   ├── tls_codec.py           # ClientHello 构造器 + 带字节偏移的解析器（SNI/ALPN/版本）
│   ├── generate.py            # 固定种子的确定性输入构造（合法/畸形 Hello、映射、健康瞬断）
│   ├── engine.py              # 裁决内核：解析后路由 + 事件驱动连接池 + 回收 + 转投 + 账目诊断
│   ├── report.py              # 中文 Markdown 报告渲染
│   ├── serialize.py           # 确定性 JSON/JSONL 落盘与哈希
│   ├── cli.py                 # 参数解析、编排、产物落盘
│   └── __main__.py            # python -m gw_kernel
├── tools/
│   ├── independent_pool_check.py  # 独立解析+逐毫秒相位扫描池实现，逐项比对内核产物
│   ├── compare_runs.py            # 两次运行的后端账目差异对比
│   └── run_demo.sh                # 一键演示与验收
├── tests/test_kernel.py       # 15 个 unittest 用例
└── data/runs/                 # 运行生成的输入与裁决产物（已附演示运行）
```

## 输入数据（程序按种子生成，写入运行目录）

| 文件 | 内容 |
| --- | --- |
| `input_events.jsonl` | 每行一条连接事件：`conn_id`、`arrival_t`(逻辑毫秒)、`clienthello_hex`（完整 Handshake 消息十六进制）、`upstream_hold_ms`（该次上行写入占用时长，驱动并发与完成） |
| `mapping.json` | 9 个服务名 → 主后端 + 每服务多张不同签发批次证书（`fingerprint`、`issuer_batch`、`not_before_t`、`not_after_t`、`enabled`） |
| `health.json` | 5 个后端的静态权重 `weight` 与 `outages` 瞬断事件（`backend_id/start_t/end_t/cause`） |
| `pool_params.json` | `max_connections`/`max_idle_connections`（每后端最大上游连接数，即题述“最大空闲连接数”；CLI 标志 `--max-connections` 与别名 `--max-idle-connections`）、`max_per_connection`（单连接并发上限，`--max-concurrency`）、`idle_timeout_ms`（`--idle-timeout`） |
| `generation_manifest.json` | 种子、事件数与全部输入文件 sha256 |

种子构造的场景覆盖：约 16% 畸形 Hello（缺少 SNI、SNI 空列表、扩展长度篡改/总长越界、
6 类非法域名、报文截断）、约 10% 完全未登记 SNI、约 10% 已登记但证书全部不可用的服务
（过期/停用/未生效三种批次）、检测高峰同刻突发簇（单时刻最多 9 条）、2~4 次后端瞬断。

## 关键裁决语义（内核与独立比对器共同遵守）

- **字节坐标**：`clienthello_hex` 是完整 TLS Handshake 消息：字节 0=`0x01`，字节 1..3=body 长度，
 字节 4 起为 ClientHello body；所有 `error_offset` 均相对原始字节串起点的 0 基偏移。
- **解析失败分类**：`SNI_MISSING`（缺少服务名）、`EXTENSION_LENGTH_MISMATCH`（扩展/列表长度与
 实际字节不符）、`SNI_DOMAIN_INVALID`（域名不符合 LDH 形态）、`CLIENTHELLO_TRUNCATED`/
  `CLIENTHELLO_MALFORMED`/`CLIENTHELLO_HEX_INVALID`。同一时刻多条事件严格按 `conn_id` 升序处理。
- **证书选择**：`enabled == true 且 not_before_t <= t < not_after_t`（到期边界即失效）；
  种子数据保证同一时刻至多一张命中，内核按 `(not_before_t, fingerprint)` 确定性取唯一并记录候选数。
  服务未登记 → `SNI_NOT_REGISTERED`；已登记无可用证书 → `CERT_NO_USABLE`；两类拒绝都**不进入连接池**。
- **池判定策略** `least_active_then_oldest`：在 `active < max_per_connection` 的已建连接中，
  选当前并发最小者、并列取创建序号最小者复用；无可用连接且 `established < max_connections` 时新建；
  否则进入 FIFO 等待队列并记录 `enqueue_t`。每次判定的快照含 `established/idle/busy/total_concurrency/
  queue_depth` 与三项触发参数，候选连接逐条列出并发占用与是否合格。
- **同一逻辑时刻的微步顺序**（边界可复现的核心）：
  1. 到点完成事件按 `assign_seq` 处理，每次释放并发后立即接纳该后端 FIFO 队列；
  2. 到达空闲超时边界的连接按创建序号关闭并归还容量，每次关闭后立即接纳队列——
     **边界时刻的关闭先于同一时刻的到达请求**，故该请求不能复用刚关闭的连接，只能用释放容量新建；
  3. 瞬断开始：清扫该后端“已建立且未完成上行写入”的请求（按 `(conn_id, attempt_no)` 排序），
     用 `sha256(seed|outage|conn|attempt|trigger)` 定点加权选健康后端转投，并改派其等待队列；
     随后关闭该后端全部连接（原因 `backend_outage`）；
  4. 瞬断结束恢复健康；
  5. 同刻到达事件按 `conn_id` 升序路由/池裁决；主后端恰在瞬断窗口内的到达也走加权转投。
- **空闲回收**：连接最后一个请求完成时进入空闲并记录 `idle_since`，`idle_since + idle_timeout_ms`
  为关闭边界；期间被复用则该空闲段以 `ended_by=reused` 闭合。关闭输出空闲起止、跨度、原因与
  `capacity_released=1` 容量事件。仿真一直推进到所有请求完成、所有连接关闭/回收的静止点。
- **瞬断转投**：目标只从“当前无瞬断引用”的其他后端中按静态 `weight` 做确定性加权抽样；
  无健康后端时记 `status=unreachable`，不计为已路由。转投请求在新后端重走完整池规则
  （可立即复用/新建或排队），`xfer_wait_ms` 为转投时刻到新后端接纳时刻的等待。
- **尝试号全局递增**：每条连接的初始尝试与每次转投后的新尝试使用递增 `attempt_no`，
  保证占用、完成事件与轨迹链无歧义。

## 产物说明（运行目录）

| 产物 | 内容 |
| --- | --- |
| `parse_records.jsonl` | 每条事件的解析结论；失败记录含连接编号、分类、`error_offset`、详情与解析出的 SNI/ALPN/版本 |
| `route_records.jsonl` | 逐连接路由：服务名、选中证书 `fingerprint/cert_id/batch/有效期`、后端，或两类拒绝及完整依据 |
| `pool_events.jsonl` | 全局有序台账（`lseq` 连续）：`conn_open/conn_closed/request_enqueue/pool_decision/request_complete/transfer/outage_mark`，池判定带快照与候选表 |
| `transfers.jsonl` | 转投清单：放弃后端、目标、触发类型、原因码、加权抽样位置、转投后等待、新归属 |
| `connection_traces.jsonl` | **按连接编号的完整裁决轨迹**：解析、路由依据、每次池判定的快照/候选/等待/复用计数、转投链、最终归属 |
| `connections.jsonl` | 每条上游连接：创建/关闭时刻、关闭原因、累计复用次数、全部空闲段（起止与结束原因） |
| `backend_accounts.json` | 分后端账目：判定数、复用/新建、复用率、每连接均复用、空闲回收、触顶入队、最长等待、峰值连接/并发、转投进出与等待、证书拒绝，以及评分式诊断结论与调参建议 |
| `summary.json` | 总计数、恒等式（各后端复用次数之和=台账复用判定数）、容量不变量、全局诊断与全部产物 sha256 |
| `report.md` | 运维可读中文报告：失败表、拒绝清单、转投清单、账目表、逐后端诊断与建议 |
| `verification_report.json` | 独立比对器写出的逐项一致性报告（运行 `independent_pool_check.py` 后生成） |

## 验收：独立比对器

`tools/independent_pool_check.py` **不导入 `gw_kernel`**，而是从输入文件出发：
自带一套独立编写的 ClientHello 结构解析（同样的偏移坐标约定）与证书选择逻辑，
再用**逐毫秒相位扫描**（与内核事件堆不同的实现形态）按同一微步规范推进连接池，
然后逐项比对内核产物：

1. 逐条解析结论（状态/失败码/偏移/SNI/ALPN/版本）；
2. 逐条路由结论（拒绝码/后端/证书指纹）；
3. 池归属序列（`conn_id, attempt_no, t, backend, action, 连接序号, wait_ms, 复用计数`）完全有序一致；
4. 连接生命周期（创建/关闭时刻、原因、复用次数）；
5. 转投清单（含确定性加权目标与等待时长）；
6. 分后端账目全部指标；
7. 内核台账自身的容量不变量审计。

退出码 0 即全部一致，并写入 `verification_report.json`。本仓库已用
`seed=20261204/n=180` 的紧参数（`mc2 cc1 it120`）、调优参数（`mc8 cc4 it260`）、
中等参数以及 6 组跨种子/边界参数（含 `T=0`、`M=1`、`C=4/5`、中文种子、`n=200`）
全部跑通比对；`tests/test_kernel.py` 的 CLI 用例还会在临时目录两次同参运行并逐字节比较全部产物。

## 演示账目（seed=20261204, n=180）

紧参数 `--max-connections 2 --max-concurrency 1 --idle-timeout 120`（问题态）：

- 180 事件：解析失败 29、未登记拒绝 18、无可用证书拒绝 11、路由成功 122；
- 池判定 123（复用 67 / 新建 56），**并发触顶入队 46 次**，ULTRA 后端最长等待 658ms、
  转投后最长等待 247ms；空闲回收 55 条连接；瞬断转投 13 条全部找到健康后端。

调优参数 `--max-connections 8 --max-concurrency 4 --idle-timeout 260`：

- 同一输入序列：复用升至 91/123，**触顶入队与排队等待归零**，空闲回收降至 31，
  各后端诊断由 `POOL_CAPACITY_INSUFFICIENT` 转为 `HEALTHY`；映射类拒绝（证书/未登记）
  数量不受池参数影响，仍需运维调整映射表与证书批次。

`tools/compare_runs.py` 会输出每个后端每项指标的 A/B/Δ，可直接用于评估调参效果。

## 运维判读指引

- 报告第 2 节的 `error_offset` 指向终端发来的畸形 Hello，属于终端/TLS 栈问题，不是网关映射问题；
  第 3 节两类拒绝才是映射表问题：`SNI_NOT_REGISTERED` 需补服务登记，
  `CERT_NO_USABLE` 需检查证书 `enabled` 与有效期窗口（注意同一服务多批次的交接边界）。
- 后端诊断标签可叠加：`MAPPING_CERT_GAP`（拒绝偏多且不占池）、
  `POOL_CAPACITY_INSUFFICIENT`（触顶/等待/低复用/高 churn，调 `--max-connections`、
  `--max-concurrency`，回收过频时调大 `--idle-timeout`）、
  `OUTAGE_TRANSFER_WAIT`（瞬断转投在目标端排队，需为高权重健康后端预留容量）。
- 按 `conn_ref`（如 `C-00010`）在 `connection_traces.jsonl` 中即可回看该连接
  每一次判定的快照与候选连接，定位“为什么没有复用已有连接”。
