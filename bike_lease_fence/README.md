# 公共自行车站点租约主属协调与栅栏令牌核对系统

车辆调配场景：站点终端间歇性断连，旧终端离线期间错过租约续约，恢复后仍以
“旧主”身份携带过期栅栏令牌上报车辆数；调度侧已把站点交给新终端接管并在
新令牌下写入。本项目在本地用确定性事件流复现该争议，推进每终端租约状态机、
发放严格递增的栅栏令牌、逐请求裁决，并把全部轨迹/清单/归属/移交持久化到
SQLite，再用一套**独立重放核算**比对持久化结果、输出单调性核对报告。

仅使用 Python 标准库 + 标准库 `sqlite3`，无第三方依赖。

## 快速运行

```bash
cd bike_lease_fence

# 1) 一键：固定种子生成事件流 -> 状态机/令牌裁决 -> SQLite -> 独立审计 -> 报告
python3 run.py run                 # 默认种子 20261202
./run.sh                           # 等价入口
python3 run.py run --seed 42       # 换种子（S06 随机载荷/分支变化，脚本场景不变）

# 2) 重放同一份事件流（data/stream.json 由 run 生成，可随样本分发）
python3 run.py replay --stream data/stream.json

# 3) 只生成事件流样本
python3 run.py generate --seed 20261202 --out data/stream.json

# 4) 回看 SQLite 复盘产物
python3 run.py query --db data/bike_fence.db --site S02
python3 run.py query --site S02 --terminal T02-OLD --section trace
python3 run.py query --site S02 --section rejected
python3 run.py query --section audit

# 5) 验收测试（17 个用例）
python3 -m unittest discover -s tests -v
```

也可以在工作区根目录直接运行：`python3 bike_lease_fence/run.py run`
（默认库/报告/样本路径始终解析到项目目录下的 `data/` 与 `reports/`）。

## 产物

| 路径 | 内容 |
| --- | --- |
| `data/stream.json` | 固定种子生成的声明 + 79 条事件流（序号/逻辑时刻可逐字节复现），`replay` 的输入 |
| `data/bike_fence.db` | SQLite 库：原始事件、声明、逐终端轨迹、令牌台账、请求裁决、版本化归属、移交（含在途处置）、车辆数历史、站点配置、审计发现与汇总 |
| `reports/dispatch_report.md` | 调配员复盘报告：验收清单、场景覆盖、版本化归属表、移交依据链与在途处置、逐终端轨迹、令牌序列、拒绝清单、S02 争议链、终态 |
| `reports/audit_report.md` | 独立核算报告：逐站点逐请求比对与偏差来源、令牌单调性结论、验收对照 |

## 核心规则（与实现/审计同一规格，两套独立代码）

- **逻辑时刻**：所有时间为整数 tick，系统不读取外部时钟。时间线由输入事件
  时刻与租约到期时刻（`授予/续约时刻 + 声明 lease_ttl`）共同驱动；同一逻辑
  时刻先处理到期迁移，再按 `(time, seq)` 稳定排序处理事件。
- **租约状态机**（每终端）：`IDLE → ACTIVE（APPLY 授予）`；`ACTIVE → ACTIVE`
  （RENEW 续约并延长到期）；`ACTIVE → EXPIRED`（到期时刻触发）；
  `ACTIVE → RELEASED`（主动释放）；在优先级抢占下 `ACTIVE → REVOKED`。
  失联/重连只更新链路在线轨迹，不直接改变租约；租约是否有效只由时刻与时长判定。
- **优先级仲裁**：站点有在任主属时，申请者声明优先级严格更高才触发抢占式
  移交；否则申请被拒（不发令牌）。站点无主时，上一任主属与申请者不同则走
  移交流程，同一终端结束后再申请为同终端新租约。
- **栅栏令牌（每站点独立计数，严格递增）**：
  - 每次 GRANT/RENEW 分配一个令牌并写入 `token_ledger`（`GRANT`/`RENEW`）；
  - 主属终端变更时：先写 `FREEZE` 标记冻结旧主当前令牌（不消耗计数），
    再分配一个 `BARRIER`，其值恰为“移交前最大发放值 + 1”（计数提升），
    随后向新主发放 `GRANT` 首令牌；
  - 因此发放序列（GRANT/RENEW）任意后发严格大于先发，且移交后新主首令牌
    一定大于旧主所有令牌。
- **请求裁决**：写入/配置携带令牌 `t`，当前主属令牌 `c`：
  - 站点有主且 `t >= c` → `ALLOW`（`t == c` 为等值边界，放行），车辆数/配置落库；
  - `t < c` → `REJECT/STALE_TOKEN`，记录请求序号、请求终端（旧主标识）、
    携带令牌、当前主属/令牌与完整依据链，车辆数不变；
  - 站点无主 → `REJECT/NO_OWNER`。
- **版本化归属**：每次确立主属写一行 `ownership_version(site, version, ...)`，
  移交产生独立版本号并在旧版本写 `superseded_at`；`v_current_ownership` 只返回
  每站最高版本，`Storage.ownership_at(site, t)` 支持按时刻回看，绝不返回已被
  覆盖的旧归属。移交记录 `handover` 附带跨移交在途请求的拦截/生效清单。

## 样本场景（种子 20261202，6 站点 13 终端 79 事件）

| 站点 | 覆盖情形 |
| --- | --- |
| S01 滨江站 | 多终端竞争、高优先级抢占移交、等值令牌放行、旧主写入/配置被拦 |
| S02 中心站 | **核心争议**：旧主 t3 失联、t8 到期错过续约、t9 重连；新主 t10 接管（BARRIER=3，令牌 4），#21 写入 12 辆；旧主 #22 携令牌 2 迟写被拒（2<4），车辆数保持 12；旧主 t19 重新获租得令牌 6，#26（6==6）为首个越界放行请求 |
| S03 东湖站 | 失联窗口内 BARRIER 提升计数（旧令牌 1 → BARRIER 2 → 新主 3）、配置栅栏、同优先级申请被拒、反向接管；被拒配置未改容量（保持 40） |
| S04 西站 | 同一逻辑时刻 t5：X 到期 → X 同刻重申请（seq#46）→ Y 高优先级抢占（seq#47），严格按事件序号推进 |
| S05 北站 | 同一终端连续续约令牌链 `1→2→3`、主动释放、同终端再获租 `4`、被高优先级 Q 接管（Q 续约 `6→7`） |
| S06 南站 | 种子 `random.Random(seed)` 驱动的车辆数/配置/额外续约分支；无主窗口写入 NO_OWNER、等值边界、跨移交在途 |

相同种子下 `generate_stream(seed).to_json()` 逐字节一致；换种子只改变 S06 的
随机载荷与可选续约分支，全部规定场景标签始终覆盖（测试 `test_all_required_scenarios_covered`）。

## 独立审计（`bike_fence/audit.py`）

审计模块不导入引擎，仅从 `ScenarioBundle` 重新实现时间线、令牌发放、裁决与
归属，然后比对 SQLite 持久化结果：

- 令牌台账逐行比对（token/kind/holder/时刻/序号/原因）；
- 40 个请求逐请求比对裁决与当前令牌，并标注偏差来源：
  `TOKEN_ISSUANCE`（当前令牌/台账不一致）或 `FENCE_ADJUDICATION`（令牌一致
  但裁决不一致）；
- 归属版本、移交记录、车辆数历史与站点终态逐行比对；
- 单调性：各站 GRANT/RENEW 序列、各终端持有序列严格递增；每次 BARRIER 等于
  移交前最大发放值 + 1；栅栏边界规则 `ALLOW ⇔ carried >= current` 复核。

比对结果写入 `audit_finding` / `audit_summary` 表并渲染 `reports/audit_report.md`；
有任何偏差或单调性破坏时 `run`/`replay` 退出码为 1。测试中还包含篡改 DB
裁决/令牌后审计必须报出对应来源的反向用例。

## 代码结构

```
bike_lease_fence/
├── run.py                 # 脚本入口（python3 run.py ...）
├── run.sh                 # 一键运行
├── requirements.txt       # 仅标准库说明
├── README.md
├── bike_fence/
│   ├── model.py           # 声明/事件/场景包与 JSON 序列化
│   ├── generator.py      # 固定种子场景生成（6 站点原型 + 种子随机背景）
│   ├── engine.py          # 逻辑时钟时间线、租约 FSM、令牌台账、移交、裁决
│   ├── storage.py         # SQLite schema、持久化、版本化查询与视图
│   ├── audit.py           # 独立重放核算 + 逐请求偏差来源 + 单调性
│   ├── report.py          # Markdown 报告与验收清单
│   └── cli.py             # run / replay / generate / query
├── tests/test_acceptance.py  # 17 个 unittest 验收用例
├── data/                  # 运行后生成 stream.json 与 bike_fence.db
└── reports/               # 运行后生成两份 Markdown 报告
```

## 常用 SQL 回看

```sql
-- 某站点全部移交版本（含失效时刻，按版本区分移交前后归属）
SELECT version, terminal_id, token, granted_at, expires_at, superseded_at, handover_from
FROM ownership_version WHERE site_id='S02' ORDER BY version;

-- 某时刻的有效归属（t=12 时应为 S02 -> T02-NEW v2）
SELECT version, terminal_id FROM ownership_version
WHERE site_id='S02' AND granted_at <= 12
  AND (superseded_at IS NULL OR 12 < superseded_at)
ORDER BY version DESC LIMIT 1;

-- 某次写入为何被拒（含完整依据链 JSON）
SELECT request_seq, writer_terminal, carried_token, current_owner, current_token,
       reason_code, basis_chain
FROM adjudication WHERE request_seq = 22;

-- 某终端的令牌轨迹
SELECT ledger_order, token, kind, time, event_seq FROM token_ledger
WHERE site_id='S02' AND holder_terminal='T02-OLD' ORDER BY ledger_order;
```

## 本次规范样本验收结果（种子 20261202）

- 流水线退出码 0；独立审计 `PASS`，40 个请求、43 行台账、17 个归属版本、
  9 次移交、31 条车辆数历史全部与独立核算一致，偏差 0。
- 40 个请求中 21 个放行；19 个拒绝 = 17 个 `STALE_TOKEN`（令牌低于当前主属
  令牌）+ 2 个 `NO_OWNER`（#51、#70，站点处于无主窗口）。
- 核心争议：#22 旧主迟写 `token=2 < current=4` 被拒，站点车辆数保持新主值 12；
  首个越界请求 #26（`token=6 == current=6`）放行。
- `python3 -m unittest discover -s tests`：17 个用例全部通过。
