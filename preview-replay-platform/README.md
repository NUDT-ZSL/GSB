# 包装制版平台 · 预览服务改版影子回放平台

面向包装制版平台预览服务改版上线前的影子验证工具：用**固定种子确定性生成**多客户渠道历史预览请求，
按渠道染色规则把请求回放到影子实例，在**整数毫秒逻辑时钟**下施加延迟/错误注入，判定降级与熔断轨迹、
逐请求记录副作用写入并核对生产缓存/跨租户隔离边界、对同一批请求执行影子新版本与基线旧版本两次独立回放
并逐字段比对、按实例 × 逻辑时段汇总容量并定位瓶颈，最终产出可复核的放行结论。

- 仅依赖 **Python 3.10+ 标准库**（`json / random / heapq / dataclasses / argparse / unittest / hashlib` 等），无需第三方包、无需外部服务。
- 所有时序均为整数毫秒逻辑时钟；熔断恢复由逻辑事件定时触发，**不做真实挂钟等待**。
- 同一种子 + 同一配置下，请求负载与全部回放结果**逐字段、逐字节可复现**。

## 环境准备（WSL Ubuntu）

当前验证环境：Ubuntu 26.04.1 LTS，`/usr/bin/python3` 为 Python 3.14.4（Python 3.10+ 均可）。

```bash
# 直接使用系统 Python 即可（本项目零第三方依赖）
python3 --version

# 可选：项目内虚拟环境（若镜像缺少 ensurepip，venv 解释器仍可用于运行本项目）
sudo apt install -y python3-venv        # 仅在需要完整 pip/venv 时
python3 -m venv .venv
.venv/bin/python --version
```

`run_demo.sh` 会自动优先使用 `.venv/bin/python`，否则回退到 `python3`。

## 快速开始

```bash
cd preview-replay-platform

# 一键：校验 -> 生成负载 -> 双版本回放 -> 诊断查询 -> 单元测试 + 56 项端到端验收
./run_demo.sh

# 或分步执行
python3 run.py validate --config config/replay_config.json
python3 run.py generate --config config/replay_config.json --out outputs/requests.json
python3 run.py replay   --config config/replay_config.json --out-dir outputs
python3 run.py report   --out-dir outputs          # 机器报告 report.json
python3 run.py report   --out-dir outputs --md     # 人类报告 outputs/summary.md
```

诊断查询（JSON 驱动，结果直接来自回放落盘产物，与内部记录逐项一致）：

```bash
python3 run.py query --out-dir outputs --request-id REQ-PROBE-PROD-01
python3 run.py query --out-dir outputs --channel channel_south_print --view landing
python3 run.py query --out-dir outputs --instance shadow-b --view traces
python3 run.py query --out-dir outputs --instance shadow-b --view violations
python3 run.py query --out-dir outputs --request-id REQ-REG-0001 --view diff
```

## 目录结构

```
preview-replay-platform/
├── run.py                     # 根命令行入口（等价 python -m preview_replay.cli）
├── run_demo.sh                # 一键演示 + 测试 + 验收
├── requirements.txt           # 空依赖声明（仅标准库）
├── config/
│   ├── replay_config.json     # 主配置：种子/负载/影子清单/染色规则/阈值/白名单/写路径/基线/比对字段
│   └── injections.json        # 注入脚本：实例 + 逻辑时刻窗口 + 额外延迟 + 错误率
├── preview_replay/
│   ├── config.py              # JSON 加载 + 启动校验（错误带 JSON 路径，一次性收集）
│   ├── errors.py              # ConfigIssue / ConfigValidationError
│   ├── model.py               # Request 领域模型
│   ├── util.py                # 规范 JSON / 哈希 / 分位数
│   ├── generator.py           # 固定种子确定性负载生成 + 渲染耗时/内容指纹模型
│   ├── router.py              # 染色路由（规则首条命中）+ 基线轮询路由
│   ├── simulator.py           # 整数毫秒离散事件引擎（队列/注入/降级/熔断/半开恢复）
│   ├── isolation.py           # 写入路径解析 + 白名单/租户边界违规判定与证据
│   ├── capacity.py            # 实例×时段峰值扫描、耗时统计、瓶颈选择
│   ├── compare.py             # 影子 vs 基线逐字段比对
│   ├── report.py              # report.json + summary.md 放行报告
│   ├── artifacts.py           # 产物 JSON/文本读写
│   ├── pipeline.py            # 端到端编排（both/shadow/baseline 三种模式）
│   ├── query.py               # JSON 诊断视图
│   └── cli.py / __main__.py   # 命令行入口
├── tests/
│   ├── test_core.py           # 15 个 unittest 单元测试
│   └── acceptance_check.py    # 56 项端到端验收（题目验收主线）
└── outputs/                   # 回放产物（运行后生成，随项目保留为证据）
```

## 配置声明

`config/replay_config.json` 关键段：

| 配置段 | 作用 |
| --- | --- |
| `seed` | 固定种子 `20261203`，驱动渠道/租户/版面参数/到达时刻与逐请求错误抽签 |
| `logical_clock.duration_ms` | 逻辑时钟总时长（120000ms），注入与样本时刻不得越界 |
| `workload` | 常规流量 180 条（分层均匀到达 + 渠道权重）、6 条未知渠道、4 类场景样本 |
| `shadow_instances` | 影子实例清单（`shadow-a/b/c`，worker 数 6/2/4） |
| `routing_rules` | 6 条染色规则，按数组顺序首条命中；`instance` 必须在影子清单内 |
| `rejection` | 未命中规则的拒绝路由码与原因（禁止静默默认落点） |
| `circuit` | 滑动窗口 8000ms、最小样本 5；降级 `error_rate≥0.30 或 在途≥10`；熔断 `error_rate≥0.55 或 在途≥16`；恢复 `recovery_ms=12000`；半开探针 2 |
| `capacity` | 时段窗口 10000ms、排队告警 6、p95 告警 2000ms 与瓶颈选择规则 |
| `isolation.whitelist` | 影子写入白名单 `shadow-cache://*`（缺失即拒绝启动） |
| `isolation.boundary_rules` | `B-PROD-WRITE / B-TENANT-SHARED / B-TENANT-MISMATCH / B-WHITELIST-DENY` |
| `write_routing` | 影子/基线写入目标模板与可见性（数据化声明，引擎按序首条匹配） |
| `baseline` | 基线旧版本 2 实例、`round_robin` 路由、无染色/无熔断/无注入 |
| `diff.compare_fields` | 比对字段：`status, latency_ms, preview_fingerprint, write_kind, error_code, degraded` |
| `injections_file` | 指向 `injections.json`（相对配置文件目录） |

`config/injections.json` 4 条注入（均只引用影子实例）：

| ID | 实例 | 窗口 ms | 额外延迟 | 错误率 | 目的 |
| --- | --- | --- | --- | --- | --- |
| `INJ-A-LATENCY` | `shadow-a` | 8000–14000 | 1200 | 0 | 延迟抬升观测 |
| `INJ-B-OVERLOAD` | `shadow-b` | 29000–44000 | 1600 | 0.60 | 28 条洪峰叠加，驱动降级/两轮熔断恢复 |
| `INJ-C-ERROR` | `shadow-c` | 44000–60000 | 500 | 0.55 | 错误率阈值判定 |
| `INJ-C-BURST` | `shadow-c` | 70000–79000 | 900 | 0.70 | 10 条错误洪峰，驱动第二台熔断与恢复 |

## 确定性负载与场景样本

同种子生成 **228** 条请求（相同种子下两次生成 `requests.json` 字节级一致，验收 1.2/1.3 核对）：

- 180 条常规请求：6 个渠道按权重抽样，到达时刻在 120s 内分层均匀分布，租户取自 5 个租户，
  请求体含制版参数（幅面/色数/DPI/页数/复杂度/`plate_id`/`cache_profile`/`visibility`）。
- 6 条未知渠道请求（`channel_unknown_market/popup`，配置中与规则渠道池显式不重叠）→ 拒绝路由。
- 越界写样本 4 条（固定 ID，便于验收锚定）：
  - `REQ-PROBE-PROD-01/02`（`channel_legacy_web` → R-05 → `shadow-b`，6000/18000ms）：
    请求体 `cache_profile=legacy-shared` 命中 `WR-S-02`，写入
    `prod-preview-cache://legacy-node/shared/<cache_key>`，同时违反生产白名单与租户共享边界。
  - `REQ-PROBE-CROSS-01/02`（`channel_chain_shared` → R-06 → `shadow-c`，12000/24000ms）：
    请求体 `visibility=shared` 命中 `WR-S-03`，写入 `shadow-cache://shared/<channel>/<cache_key>`，
    违反跨租户可见性边界。
- 过载样本 28 条 `REQ-BURST-OL-001..028`（`channel_south_print` → R-02 → 最小规格 `shadow-b`，
  30000–35785ms 均匀到达）+ 错误洪峰 10 条 `REQ-BURST-ERR-001..010`（→ `shadow-c`，7000–71800ms）。

## 判定模型

**染色路由（要求 2）**：规则按声明顺序求值，渠道出现在 `match_channels` 即落点该规则 `instance`，
输出 `target_instance / rule_id / rule_no（1 基序号）/ reason`；全部不命中则 `target_instance=null`、
`route_code=ROUTE_REJECTED_NO_COLOR_RULE` 并给出含渠道标签与规则总数的原因，绝不使用默认实例。

**逻辑时钟回放（要求 3）**：事件堆按 `(时刻, 优先级)` 驱动，同一毫秒顺序为
`RECOVER(0) → COMPLETE(1) → ARRIVE(2)`。每实例维护 worker 槽位、FIFO 排队、完成指标滑窗；
请求在到达时刻准入，槽满则排队，完成时同毫秒交接下一排队请求。服务耗时 =
`80 + 版面复杂度×10`（两版本共用同一纯函数）+ 注入额外延迟；注入错误按
`Random(f"{seed}|{instance}|{request_id}")` 确定性抽签，与调度顺序无关。

熔断/降级状态机（每实例独立）：

```
CLOSED ──满足降级条件──> DEGRADED ──满足熔断条件──> OPEN
  ^                        │                          │
  │                        └─指标回落─> CLOSED         │ 到 open_until=opened_at+recovery_ms
  │                                                   v
  └──────────── 探针成功 ─────────────────────── HALF_OPEN（放 2 个探针）
                       探针失败 ──> 重新 OPEN 并重新计时
```

降级条件：`在途数(处理中+排队) ≥ 10` 或（窗口样本 ≥5 且错误率 ≥0.30）；
熔断条件：`在途数 ≥ 16` 或（样本 ≥5 且错误率 ≥0.55）。降级期间新启动请求返回低质兜底指纹、
渲染工作量折减并标记 `degraded`；OPEN 期间新请求快速拒绝（`circuit_open`，不排队不写缓存）。
每次迁移记录 `at_ms / type / instance / state_from→state_to / triggered_conditions /
trigger_metrics(inflight,error_rate,samples,errors) / thresholds`；恢复事件在精确整数时刻触发，
轨迹中 `recovery.elapsed_ms` 恒等于配置 `recovery_ms`。

**隔离判定（要求 4）**：每条成功/降级请求按 `write_routing` 解析副作用写入 `WriteRecord`
（目标 URL、存储 scheme、host、可见性、产生时刻）。判定器独立复核：
目标命中 `isolation.whitelist` 的 allow 模式（支持 `prefix*`）为存储边界通过；
命中 `prod_storage_prefixes` → `B-PROD-WRITE`；否则 → `B-WHITELIST-DENY`；
`visibility=shared` 或路径含 `/shared/` → `B-TENANT-SHARED`；路径 `/tenant/<x>/` 与请求租户不一致
→ `B-TENANT-MISMATCH`。一条写入可命中多条规则，违规清单逐条给出
`violation_id / request_id / channel / tenant_id / target_store / target / boundary_rule_id /
matched_boundary_rule / produced_at_ms / evidence`。隔离判定只作用于**影子回放**写入；
基线写入生产租户私有缓存是基线版本的正常行为，单独留档、不计入影子违规。

**双版本比对（要求 5）**：`replay --mode both` 在同一进程内用两套独立 runtime 分别执行影子
（染色路由 + 注入 + 熔断 + 新写路径）与基线（轮询路由、无故障、旧写路径）；也可用
`replay --mode baseline/shadow` 在**独立进程**中复跑（验收 5.2/5.3 逐字段比对两次运行记录）。
比对器对同一 `request_id` 取声明字段做严格相等比较，输出 `diff.json`：每个差异请求含
`changed_fields[{field, shadow_value, baseline_value}]` 与字段名列表；全部相等的请求进入
`identical_request_ids`，不出现在差异清单。

**容量汇总与瓶颈（要求 6）**：按 `capacity.window_ms`（10000ms）对齐分桶；
并发峰值由处理区间 `[start_ms, finish_ms)` 端点扫描求最大重叠，排队峰值由排队区间
`[arrival_ms, start_ms)` 同样扫描；耗时统计给出 count/avg/p50/p95/p99/max。
过载单元格判定：`queue_peak ≥ queue_warn(6)` 或 `p95 ≥ latency_warn_ms(2000)` 或
`并发峰值 ≥ workers 且 queue_peak>0`（满槽但无排队视为健康满载）。
瓶颈在过载单元格中按 `(queue_peak, concurrency_peak, p95)` 降序取首，
`capacity.json.bottleneck` 附带完整 `rank_basis` 与选择规则，所有数字可由
`shadow_results.json` 逐请求区间复算（验收 4.1 独立扫描核对每个单元格）。

**诊断视图与报告（要求 7）**：`query` 只读 `outputs/` 产物并按过滤条件返回
`landing / traces / violations / results / diff` 段落，支持 `--request-id/--channel/--instance`
与 `--view`；`report` 输出 `report.json`，`summary.md` 为人类可读版。`report.json` 含五道门禁
（配置校验/路由/影子作用域/隔离/容量）与放行决策：隔离违规 → `BLOCK`；
无隔离违规但容量过载 → `HOLD`；仅告警 → `CONDITIONAL_GO`；全过 → `GO`。

**启动校验（要求 8）**：`validate` 与 `replay/generate` 启动时执行完整校验，一次性收集全部问题，
错误对象为 `{"ok":false,"error":"CONFIG_VALIDATION_FAILED","issues":[{"path","message"}]}`，
CLI 以退出码 2 输出；`replay` 在校验通过前不创建产物目录。覆盖：规则引用实例不在清单、
注入窗口越界、错误率/阈值非法、白名单缺失、模板变量非法、未知渠道池与规则渠道重叠、
注入目标非影子实例、注入脚本缺失/JSON 非法等。

## 产物清单（`outputs/`）

| 文件 | 内容 |
| --- | --- |
| `requests.json` | 固定种子负载（228 条，唯一输入） |
| `routing.json` / `routing_baseline.json` | 影子染色落点文档 / 基线轮询落点文档 |
| `shadow_results.json` / `baseline_results.json` | 两版本逐请求完整结果（时序、状态、指纹、错误、写入内嵌） |
| `traces.json` | 影子/基线熔断降级轨迹 + 注入时刻表 |
| `writes.json` | 两版本全部副作用写入记录 |
| `violations.json` | 隔离违规清单 + 分类汇总 |
| `diff.json` | 差异请求清单、差异字段与值、一致请求 ID |
| `capacity.json` | 实例×时段单元格、过载单元格、实例汇总、瓶颈定位 |
| `report.json` | 门禁、汇总指标、放行决策与后续动作 |
| `summary.md` | 人类可读放行报告 |
| `query_*.json` | 演示用诊断查询结果 |

## 本次种子下的验收结果

运行 `./run_demo.sh`（或 `.venv/bin/python tests/acceptance_check.py`）：

- 单元测试：`15 tests ... OK`。
- 端到端验收：**56 项全部 PASS**（`ACCEPTANCE RESULT: ALL CHECKS PASSED`）。
- 关键实测数字（种子 `20261203`，确定性可复现）：
  - 路由：228 条 = 命中染色 222 + 拒绝 6；六渠道真值锚点全部一致。
  - 轨迹：影子侧 13 条（`shadow-b` 两轮熔断-恢复周期、`shadow-c` 一次降级清除 + 一轮熔断-恢复），
    每次恢复逻辑历时精确 12000ms；基线轨迹 0、注入命中 0。
  - 违规：6 条证据 / 4 个请求（`prod_storage_write` ×2、`cross_tenant_visibility` ×4）。
  - 容量：瓶颈 `shadow-b` 时段 `[30000,40000)`，并发峰值 2/2（占用率 1.0）、排队峰值 13、
    p95 13114ms、avg 7830.29ms、max 13114ms；过载单元格另有 `shadow-b [40000,50000)`
    （排队 6，排空尾峰）与 `shadow-c [70000,80000)`（p95 2596ms）。
  - 比对：差异 75 / 一致 153；差异字段频次 `latency_ms=71, status=59, preview_fingerprint=59,
    write_kind=59, error_code=55, degraded=7`；独立进程基线复跑记录逐字段一致。
  - 结论：`BLOCK（不予放行）`——阻断项为 4 个请求的越界写（生产缓存直写 + 跨租户共享），
    容量项要求对 `shadow-b [30000,40000)` 扩容/调权后复核。

验收主线与脚本核对项的对应：

| 题目验收要求 | 验收脚本检查 |
| --- | --- |
| 渠道标签真值核对落点 | `2.0–2.3`：独立按规则顺序求值，比对全部 228 条 `target/rule_id/rule_no` |
| 越界写样本核对违规清单 | `3.1–3.6`：独立边界判定复算 `(request, boundary_kind)` 集合 + 四要素证据 |
| 过载样本核对瓶颈定位 | `4.1–4.6`：独立区间扫描复算单元格峰值/分位 + 规则复算选择 + 洪峰锚点 |
| 基线独立回放核对差异清单 | `5.1–5.8`：独立进程 `--mode baseline` 复跑，独立复算差异集/字段/值 |
| 配置非法拒绝启动 | `9.1–9.6`：四类非法配置 + 多错误收集 + replay 不产产物 |
| 查询与内部记录一致 | `7.1–7.9`：查询结果与各产物文件逐项相等 |

## 自定义场景

复制 `config/replay_config.json` 与 `injections.json` 到任意目录并修改（注意 `injections_file`
相对该配置目录解析），然后：

```bash
python3 run.py validate --config /path/to/my_config.json
python3 run.py replay   --config /path/to/my_config.json --out-dir /path/to/out
```

调种子即可生成另一组确定性负载；调 `workload.scenario_probes` 可增减越界/过载样本；
调 `circuit / capacity` 阈值可观察熔断与瓶颈判定变化；把 `isolation.whitelist` 改为
`["shadow-cache://*", "prod-preview-cache://*"]` 并移除共享写规则后，隔离门禁将转为 PASS
（容量仍可能给出 HOLD/WARN），报告决策随之变化——可用于验证放行门禁的数据驱动行为。
