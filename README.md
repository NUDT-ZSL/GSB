# 法律文献检索核验组件 `legal_verify`

在法规集中修订后，对检索问答系统的引证清单做**本机离线**重审：把
**版本区间匹配**（裁定引用时刻应采用哪一版）与**精确字符覆盖**（核对所选版本条款文字是否支撑回答主张）
作为两条独立判断线，分别输出结论并分别写入 SQLite 账目，互不掩盖；同时沿裁判文书引用链逐跳留痕，
识别链式旧版带入、切换点异常、时间断裂与文献编号缺失。

- 运行环境：Python 3.10+（开发验证使用 3.14），仅依赖 `numpy`；SQLite 使用标准库 `sqlite3`，无需外部数据库服务。
- 样本为工作区内固定构造内容，运行时不访问任何外部文献库或网络。
- 入口接收**样本目录**与**输出目录**；核验账目写入 `<输出目录>/legal_verify.sqlite3`，可与样本同时复跑核对。

## 快速开始

```bash
# 可选：准备虚拟环境并安装 NumPy / pytest（本镜像已用 uv 建好 .venv）
bash scripts/setup_env.sh

# 一键验收：对 samples/ 跑核验 + 全部 pytest（真值 13/13、29 个用例）
bash scripts/run_check.sh

# 或手动运行（在仓库根目录）
python3 -m legal_verify verify samples output
# 已存在 .venv 时也可用 .venv/bin/python -m legal_verify verify samples output
```

`verify` 退出码：`0` 表示样本内嵌真值全部核对通过；`1` 表示真值存在不一致；`2` 表示样本加载/参数错误。

## 命令行接口

```bash
# 核验：位置参数依次为样本目录、输出目录
python3 -m legal_verify verify <样本目录> <输出目录> [--db 账目路径] [--quiet] \
    [--registry-file f] [--relations-file f] [--answers-file f]

# 回看 SQLite 裁决路径（默认只查当前 run，避免版本集合变动后新旧账目混用）
python3 -m legal_verify query output/legal_verify.sqlite3 --citation C01
python3 -m legal_verify query output/legal_verify.sqlite3 --article ART-LIAB
python3 -m legal_verify query output/legal_verify.sqlite3 --runs
python3 -m legal_verify query output/legal_verify.sqlite3 --citation C01 --run-id <run_id> --json

# 等价根入口
python3 main.py verify samples output
```

子命令 `verify` 可省略，即 `python3 -m legal_verify samples output` 等价于 `verify samples output`。

样本目录默认按文件名识别 `version_registry.json`、`citation_relations.json`、`answer_citations.json`
（也接受 `versions.json` / `relations.json` / `answers.json` 等候选名）。

## 样本与内嵌真值

三份样本均为固定本地内容，覆盖任务要求的四类情形：**多次修订**（`ART-RENT` 三版区间）、
**链式同名条文**（`ART-LIAB` 同一编号承载《合同法》107 条 → 《民法典》577 条，经 `J3→J2→ART-LIAB` 链）、
**跨生效区间引用**（`ART-GAP` 2014-07→2016-07 登记缺口、`R11/R16` 冲突）、**仅部分支持**（`C02/C07`）。

每条引证在 `answer_citations.json` 中内嵌真值字段：`expected_version`、`expected_chain_terminal_version`、
`expected_consistency`、`expected_support`、`expected_gap_cause`、`expected_first_break_record_id`、
`expected_interval_unconnectable`、`expected_suggestion_kind`；文件级 `expected_gap_counts` 与
`required_scenarios` 一并参与核对，结果写入 `output/truth_report.json`。

| 引证 | 条文 | 回答版本 | 裁定版本 | 链上终跳版本 | 一致性 | 支持档位 | 缺口成因/首断点 | 建议类型 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C01 | ART-LIAB | v1 | **v2** | v1 | 错版 | 支持 | — | version_replace |
| C02 | ART-LIAB | v2 | v2 | v1 | 一致 | 部分支持 | — | claim_trim |
| C03 | ART-LIAB | v2 | v2 | v1 | 一致 | 不支持 | — | reword_required |
| C04 | ART-RENT | v3 | v3 | v3 | 一致 | 支持 | 切换点跳 R04 | — |
| C05 | ART-RENT | v2 | **v3** | v3 | 错版 | 支持 | 三段链，中间切换点 R06 | version_replace |
| C06 | ART-RENT | v3 | v3 | v3 | 一致 | 不支持（位置越界） | — | fix_position |
| C07 | ART-RENT | v3 | v3 | v3 | 一致 | 部分支持 | — | claim_trim |
| C08 | ART-NOTICE | v1 | **v2** | v2 | 错版 | 不支持（新版正文改写） | — | reword_required |
| C09 | ART-NOTICE | v2 | v2 | v2 | 一致 | 不支持（正文为空） | — | repair_text |
| C10 | ART-GAP | v1 | 无 | v1 | 无法裁定 | 不支持 | no_version_at_time / C10 | repair_version_gap |
| C11 | ART-GAP | v1 | 无 | 无 | 无法裁定 | 不支持 | chain_time_broken / R11 | fix_chain |
| C12 | ART-LIAB | v2 | 无 | v1 | 无法裁定 | 不支持 | chain_time_broken / R13（R14 后续跳仍输出） | fix_chain |
| C13 | ART-GHOST | v1 | 无 | 无 | 无法裁定 | 不支持 | doc_not_found / C13 | fix_doc_id |

缺口计数真值：`chain_time_broken=2`、`no_version_at_time=1`、`doc_not_found=1`。
全量关系中时间不可衔接记录为 `R11`、`R16`、`R17`（输出含引用记录编号、双方区间与冲突区间端点）。

## 核验方法

**版本区间判断（第一条线）**

- 每个版本建立半开区间 `[effective_from, effective_to)`；`effective_to=null` 为开放区间。
  日期转 Gregorian 序数，用 NumPy 布尔掩码做包含/相交判定（`legal_verify/intervals.py`）。
- 切换日 `t = 旧版 effective_to = 新版 effective_from` 按半开规则归入新版，同时把该跳标记为
  `boundary_switch_point` 异常并在命中依据中写明切换双方。
- 要求 1：对每条引用关系，解析引用方在 `citation_time` 的生效区间（或关系显式登记的 `citing_version`），
  与被引文献**全部候选版本区间**做半开相交；不相交即进入不可衔接清单，给出双方区间、最近缺口的冲突端点。
- 要求 2：从目标裁判文书出发按 `rel_id` 确定性 BFS 找到到被引条文的路径，逐跳输出
  被引文献编号、裁定版本号、版本区间、命中依据与异常标记；`outside_all_intervals` 为硬断裂，
  无论异常与否都继续输出后续跳（C12 的 R13 断裂后仍记录 R14）。
- 要求 3：每条引证的正式裁定版本 `adjudicated_version`，是在链定位到被引条文后、以**引证时刻**
  （`citation_time`，即答复给出该引证的时刻）做区间裁定应采用的印次；链上终跳的历史裁定
  `chain_terminal_version` 单独留痕，二者不同记 `chain_drift`——这正是“中间判决旧链把失效表述带入新答复”
  的机器判定（C01：链上 R02 于 2018 年裁定 v1，引证时刻 2026 年应采用 v2）。
- 同一引证同时“版本错配”与“区间不可衔接”时，头部结论以**版本错配优先**，
  `interval_unconnectable` 标记与 `unconnectable_evidence`（含端点）完整保留（C01/C05/C08 均触发）。
- 缺口分类按固定优先级：回答文献编号不在登记库 → `doc_not_found`；链不存在/某跳时刻无版本 →
  `chain_time_broken`（首个硬断点关系编号即 `first_break_record_id`）；链完整但引证时刻无版本 →
  `no_version_at_time`（首断点记录为引证编号，证据给出所在登记缺口端点）。

**精确字符覆盖判断（第二条线，独立留痕）**

- 先按 `cited_position` 在**裁定版本**的 `provisions` 中定位条款：数字为 1 基序号，字符串匹配 `locator`；
  越界或正文空白直接判 `不支持` 并写明可用位置/空正文缘由。
- 主张经 NFKC 与标点切分为断言单元；每个单元必须作为**精确连续子串**出现在条款正文中，
  用 NumPy 字符掩码汇总覆盖率。全部实质单元（长度≥2）精确命中 → `支持`；部分命中 → `部分支持`；
  无实质精确覆盖 → `不支持`。输出每个单元的命中情况与原文证据片段。
- 不使用任何相似度/向量/语义打分，相似但不精确的表述（如否定词、插入语）不会提升档位（见
  `tests/test_coverage.py`）。

**修订建议（要求 5）**

- 错版且裁定版本完全支持 → `version_replace`（附带目标版本区间与命中依据）。
- 错版但裁定版本仅部分支持 → 换版 + `claim_trim`；错版且裁定版本不支持 → `reword_required`
  （明确“需改换表述”，保留版本依据，不得只换版本号，典型 C08）。
- 版本一致但覆盖不足 → `claim_trim` / `fix_position` / `repair_text` / `reword_required`；
  缺口类引证给出 `fix_chain` / `repair_version_gap` / `fix_doc_id` 处置建议。

## 输出产物（`<输出目录>/`）

- `version_timeline.json`：按文献编号自然序、区间起点排序的规范化版本时间线。
- `unconnectable_relations.json`：不可衔接引用清单（记录编号、双方区间、冲突端点、逐候选相交结果）。
- `chain_hops.json`：每条引证的链路径与逐跳裁定/异常/依据。
- `citation_verdicts.json`：逐引证一致性结论、错版说明、不可衔接标记、覆盖三档与证据、建议。
- `revision_suggestions.json`：修订/处置建议（含所选版本区间与命中依据）。
- `gap_diagnostics.json`：三类缺口计数、明细与每类首个断点记录编号。
- `truth_report.json`：内嵌真值逐字段核对报告（验收依据）。
- `verification_summary.md`：面向研究员的中文汇总报告。
- `legal_verify.sqlite3`：核验账目（表 `runs / meta / version_timeline / relation_checks /
  citations / hops / gap_diagnostics / suggestions`，含按条文、引证的索引）。
- `ledger_manifest.json`：当前 run、三类样本指纹、版本集合指纹守卫结果与产物路径。

## SQLite 账目与版本集合变更隔离

- 每次 `verify` 生成一个 `run_id` 并写入全部账目行；重复复跑保留历史 run，最新 run 置 `current`，
  旧 run 置 `archived`。
- `runs.registry_fingerprint` 是对**版本登记集合**规范化后 SHA-256（覆盖每个版本的编号、区间、条款正文，
  与记录顺序无关）；另有关系文件、回答文件与合并样本指纹。
- 启动时比对 `meta.registry_fingerprint`：版本集合整体变化会在控制台与 `ledger_manifest.json` 的
  `fingerprint_guard.registry_set_changed=true` 提示；`query` 默认只解析当前 run，
  也可用 `--run-id` 回看旧 run——新旧账目按 `run_id` 物理隔离，绝不混用
  （隔离行为由 `tests/test_ledger_cli.py::test_registry_change_isolates_old_and_new_accounts` 固化）。

## 代码结构与测试

```
legal_verify/
  intervals.py   # 半开区间、NumPy 掩码、切换点、缺口、指纹
  coverage.py    # 位置解析与精确字符覆盖三档
  loader.py      # 样本加载与基础校验
  engine.py      # 时间线/关系校验/链遍历/引证裁定/建议/缺口诊断
  truth.py       # 内嵌真值核对
  ledger.py      # SQLite 账目写入与查询、指纹守卫
  report.py      # JSON + Markdown 产物
  cli.py         # verify / query 子命令
  __main__.py
main.py          # 根入口
samples/         # 三份固定样本（含内嵌真值）
tests/           # 29 个 pytest 用例（区间、覆盖、样本验收、CLI、SQLite 隔离）
scripts/         # setup_env.sh、run_check.sh
```

运行测试：`.venv/bin/python -m pytest -q`（或 `bash scripts/run_check.sh`）。

## 离线与复跑说明

组件运行期不发起任何网络请求；NumPy 仅用于区间掩码与覆盖字符统计，SQLite 为 Python 标准库。
样本为固定内容，删除 `output/` 后重跑同一命令可完整复现报告与账目（时间戳字段除外；
账目以追加 run 的方式保留复跑历史）。
