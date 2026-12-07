# AGENTS.md

本仓库是一个**本机离线**的法律文献检索核验组件（Python 3.10+，仅依赖 NumPy；SQLite 用标准库 `sqlite3`）。

## 常用命令

- 一键验收（跑组件 + 全部测试）：`bash scripts/run_check.sh`
- 仅运行核验：`.venv/bin/python -m legal_verify verify samples output`（无 venv 时用 `python3`）
- 查看真值核对：`output/truth_report.json`（`all_passed=true` 且 CLI 退出码 0）
- 回看账目：`.venv/bin/python -m legal_verify query output/legal_verify.sqlite3 --citation C01`
- 按条文回看：`.venv/bin/python -m legal_verify query output/legal_verify.sqlite3 --article ART-LIAB`
- 列出运行与指纹：`.venv/bin/python -m legal_verify query output/legal_verify.sqlite3 --runs`
- 测试：`.venv/bin/python -m pytest -q`（29 个用例）

## 目录结构

- `legal_verify/`：组件包。`intervals.py`（NumPy 半开区间/切换点/指纹）、`coverage.py`（精确字符覆盖三档）、`engine.py`（时间线、关系校验、链式逐跳裁定、引证结论、建议、缺口诊断）、`ledger.py`（SQLite 账目与运行指纹隔离）、`truth.py`（内嵌真值核对）、`report.py`（JSON/Markdown 产物）、`cli.py`（`verify`/`query`）。
- `samples/`：固定构造样本，运行时不访问外部网络或文献库。
  - `version_registry.json`：条文与判例的历次版本（半开区间 + 条款正文）。
  - `citation_relations.json`：引用关系（含 `citation_time`）。
  - `answer_citations.json`：检索回答引证清单，每条内嵌 `expected_version`/`expected_support` 等真值。
- `tests/`：pytest 验收测试；`scripts/`：环境准备与一键校验；`output/`：最近一次运行产物（JSON + SQLite + Markdown）。

## 关键约定（修改时必须保持）

- 区间一律半开 `[effective_from, effective_to)`，`effective_to=null` 为开放区间；切换日归入新版，同时该跳必须标记 `boundary_switch_point` 异常。
- 两种判断分别留痕、不得互相掩盖：版本区间裁定（`adjudicated_version`/跳迹）与文本覆盖判定（`support_label`）独立输出。
- 覆盖判定只做精确连续子串/字符单元覆盖，禁止用相似度提升档位；位置越界或正文为空强制 `不支持` 并写明缘由。
- 引用链异常跳（含硬断裂）必须继续输出后续跳；缺口三分类优先级：`doc_not_found` → `chain_time_broken` → `no_version_at_time`。
- 同一引证同时错版与区间不可衔接时，头部结论为“错版”（版本错配优先），`interval_unconnectable` 标记与端点保留。
- SQLite 所有结果表带 `run_id`；版本登记集合指纹变化时新运行 `current`、旧运行 `archived`，查询默认只取当前运行。
- 样本真值字段是验收基线：改动样本或算法后必须让 `bash scripts/run_check.sh` 全绿；如有意调整真值，需同步更新 `samples/answer_citations.json` 内嵌期望值与 `tests/`。
