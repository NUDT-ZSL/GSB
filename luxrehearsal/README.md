# luxrehearsal — 展厅夜间调光变更风险排演离线内核

面向“闭馆后新布展调光方案变更前风险排演”的本机离线评估内核：输入展厅灯具终端台账、
订阅依赖拓扑、逐逻辑时刻的确认/状态/照度事件、变更声明（含回滚剧本）与历史变更记录，
输出受影响范围与传播路径、逐终端传播状态与未生效原因、展项照度风险分级与多终端归因、
历史同类统计与审批建议、15 步回滚模拟及回滚后照度对基准快照的差异，并生成可按展项
回查完整推理链的确定性 JSON/Markdown 报告。

- 仅使用 Python 3.11+ 标准库，无第三方包、无网络、无外部数据库。
- 全部样本由固定种子 `20261205` 生成器在仓库内产出；重复执行同一输入报告逐字节一致。
- 自带内嵌真值 `data/ground_truth.json`、25 个手工推演/异常码单元测试与 146 项端到端验收核对。

## 快速开始

```bash
cd luxrehearsal

# 1) 准备 Python 3.11（可选；已有 python3.11+ 可跳过）
bash scripts/setup_env.sh          # 用 uv 安装 CPython 3.11 并创建 .venv

# 2) 生成固定种子样本（data/input/*.json 与 data/ground_truth.json）
python run.py generate             # 若存在 .venv，Makefile/脚本会自动选用

# 3) 运行评估内核：读 JSON 输入目录 → 写 JSON 报告（同时写同名 .md）
python run.py evaluate --input data/input --output reports/report.json

# 4) 验收：真值核对 + 复现性 + 全部单元测试
python scripts/verify.py

# 或一键全流程
./scripts/run_all.sh

# 或使用 Make
make all                           # generate → evaluate → test → verify
```

也可以 `python -m luxeval.cli evaluate --input data/input --output reports/report.json`。

按展项回查推理链：

```bash
python scripts/query_exhibit.py --list
python scripts/query_exhibit.py EX-A2 --section chain
python scripts/query_exhibit.py EX-C2 --section risk
```

## 目录结构

```
luxrehearsal/
├── run.py                     # 程序入口（evaluate/generate）
├── Makefile / pyproject.toml / requirements.txt
├── scripts/
│   ├── setup_env.sh           # Python 3.11 环境准备（uv）
│   ├── run_all.sh             # 一键全流程
│   ├── verify.py              # 端到端验收（146 项核对 + 测试）
│   └── query_exhibit.py       # 按展项主键回查推理链
├── luxeval/                   # 内核包（纯标准库）
│   ├── generate.py            # 固定种子场景生成器 + 无变更基准独立推演
│   ├── oracle.py              # 独立参考推演（产出内嵌真值）
│   ├── validate.py            # 装载/校验与 E_xxx 错误码、环检测
│   ├── graph.py               # 传播图、可达性、直接/间接影响、路径
│   ├── states.py              # 终端配置传播状态机（三层失败原因）
│   ├── risk.py                # 风险分/等级/持续窗/多终端归因
│   ├── history.py             # 历史统计、审批矩阵、监控清单评分
│   ├── rollback.py            # 回滚步骤依赖序模拟 + 基准比对
│   ├── physics.py / rules.py   # 照度模型与公式常量
│   ├── engine.py / report.py / cli.py / jsonio.py / errors.py
├── tests/                     # unittest：手工最小数据集 + 样本锚点
├── data/
│   ├── input/                 # 生成的 9 个输入 JSON（仓库内样本）
│   └── ground_truth.json      # 内嵌真值（终端/风险/回滚/审批/影响）
├── reports/                   # 生成的 report.json / report.md
└── docs/
    ├── DESIGN.md              # 数据契约、语义、公式与判定规则
    └── VERIFICATION.md        # 手工推演数值与验收记录
```

## 输入文件契约（`--input` 目录）

| 文件 | 内容 |
| --- | --- |
| `terminals.json` | 终端台账：`terminal_id`、`zone`、`role`、`subscribed_channels`、`report_period_ticks` |
| `channels.json` | 通道目录：`channel_id`、`zone`、`baseline_version`、`active`/`retired_at_tick` |
| `subscriptions.json` | 终端-通道订阅边（须与台账订阅一致） |
| `topology.json` | `channel_dependencies`（下游通道中继）、`terminal_links`（中继终端）、`exhibit_dependencies`（展项-终端-通道-权重） |
| `exhibits.json` | 展项：`exhibit_id`、`zone`、`design_lux` |
| `events.json` | 统一逻辑时刻事件流（`terminal_confirm`/`terminal_status`/`exhibit_measurement`），`time` 全局严格递增 |
| `change.json` | 变更声明：涉及终端/通道目标与版本比例、`policy` 阈值、`rollback_script` 步骤依赖 |
| `history.json` | 历史变更记录（展区、类型、终端/展项计数） |
| `baseline_snapshot.json` | 同一生成器无变更注入独立推演的变更前照度基准快照 |

## 错误码（非零退出 + 归一化 JSON 错误摘要到 stderr）

| 码 | 触发条件 | 退出码 |
| --- | --- | --- |
| `E_IO` | 输入目录/文件缺失、不可读、JSON 非法 | 2 |
| `E_SCHEMA` | 字段缺失/类型错误/枚举非法/计数不一致 | 2 |
| `E_REF_TERMINAL` / `E_REF_CHANNEL` / `E_REF_EXHIBIT` | 终端/通道/展项引用不存在（含台账、拓扑、事件、变更、回滚） | 2 |
| `E_CYCLE_TOPO` | 通道依赖图或终端中继图存在有向环 | 2 |
| `E_EVENT_ORDER` | 事件时刻未严格单调递增 | 2 |
| `E_EVENT_REF` | 事件引用未知实体 | 2 |
| `E_ROLLBACK_CYCLE` | 回滚步骤依赖存在环或指向未知步骤 | 2 |
| `E_POLICY` | 策略阈值缺失或非法（如中阈值≥高阈值、容差越界） | 2 |
| `E_INTERNAL` | 未预期内部错误（设置 `LUXEVAL_DEBUG=1` 可看堆栈） | 1 |

错误摘要形如 `{"ok": false, "error": {"code": "E_EVENT_ORDER", "message": "...", "details": [...]}}`。

## 报告要点

- `impact`：传播图节点/边、每台终端直接/间接分类与最短传播路径、每个展项的全部绑定传播路径。
- `terminal_states`：15 台终端的最终状态（`confirmed`/`unconfirmed`/`stale`/`propagation_failed`）、
  原因码（`FAIL_CHANNEL_MISSING`/`FAIL_UPSTREAM_UNCONFIRMED`/`FAIL_CONFIRM_TIMEOUT` 等）、
  判定时刻、时限、最近回报与状态迁移日志。
- `risk.exhibits`：逐展项最大相对偏差、超阈样本数与持续窗、幅度/时长分项、风险分与
  `high/medium/low` 等级、全部采样点、逐绑定归因与采样错位说明。
- `history` + `approval` + `watch_list`：同展区同类型历史未确认率/偏离率（含分区）、
  9 条规则轨迹与放行/带条件放行/阻断结论、带分数与理由的重点监控清单。
- `rollback`：15 步按依赖序的执行记录、每绑定回滚版本与传播结果、每步后 8 展项照度核对、
  全部状态变化；`baseline_comparison` 给出逐展项差值、容忍判定、首个差异/首个不可容忍展项与路径。
- `exhibit_dossiers`：以展项编号为主键的完整推理链（路径→状态→风险依据→归因→回滚→基准差异→审批上下文）。

## 复现与验收

- 生成器使用固定种子与确定性 RNG（每展项独立派生流），JSON 以固定缩进/结尾换行写出，
  所有列表显式排序；报告不含墙钟时间。`scripts/verify.py` 会重新生成样本并与库内文件逐字节比对、
  两次评估报告逐字节比对、与 `data/ground_truth.json` 逐项核对并运行全部测试。
- 手工推演锚点（见 `docs/VERIFICATION.md`）：EX-A2 稳态偏差 −10%、风险 83.52 高；
  回滚后 EX-A1 差 +3.75%（可容忍）、EX-A2 差 +12.5%（不可容忍，根因 LT-A02 回滚无确认）；
  主样本审批结论 `block`，监控顺序 `LT-LG01, LT-B03, LT-A03, LT-B00, LT-A02, LT-A04, LT-A05`。
