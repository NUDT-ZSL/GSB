# 跨语言检索缓存新鲜度裁决内核（`cache_freshness`）

面向“跨语言索引重建后，按原文/目标语种检索仍返回旧版本条目”的问题，
本项目用 Python 3.10+ 标准库（仅 `sqlite3`）实现一套可离线复核的
**缓存新鲜度裁决内核**：每条缓存命中都可追溯到所依赖的文献号、文献版本
与索引版本；入库/索引事件沿依赖索引精确失效；进程重启后依赖反查与失效
依然准确；并以关闭缓存的全回源重算为独立基准，逐查询核对文献号集合与
排序位置。

## 一分钟运行

```bash
bash scripts/run_demo.sh          # 生成样本 -> 基准 -> 缓存时间线 -> 比对
                                  # -> 事件失效/重启核对 -> 单测 -> 29 项验收
python3 scripts/verify_acceptance.py   # 单独跑端到端验收（临时目录，不污染工作区）
python3 -m unittest discover -s tests -v
```

`run_demo.sh` 结束时应看到 `结果: 29/29 项通过 -> ACCEPTED`，并在
`output/acceptance_report.json` 中保留逐项结果。

## 手动命令序列

```bash
# 0) 首次运行自动按固定种子 20261204 生成 sample/（也可显式 generate）
python3 main.py --config config/kernel.json generate

# 1) 独立基准：关闭缓存，按查询+事件时间线全回源（事件随时间生效）
python3 main.py --config config/kernel.json baseline \
  --timeline --events sample/events.json \
  --output output/baseline_timeline.json

# 2) 缓存内核：全新 SQLite，同一条时间线
python3 main.py --config config/kernel.json run \
  --timeline --events sample/events.json --reset-db \
  --output output/run_timeline.json

# 3) 逐篇比对（文献号集合 + 排序位置 + 融合分），按语种对汇总
python3 main.py --config config/kernel.json compare \
  --baseline output/baseline_timeline.json \
  --actual output/run_timeline.json \
  --output output/comparison_report.json

# 4) 重启后核对：按文献号反查依赖 -> 应用手工事件 -> 再反查
python3 main.py --config config/kernel.json deps --doc DOC-EN-QUANTUM-01 \
  --output output/deps_before.json
python3 main.py --config config/kernel.json apply-events \
  --events sample/events_manual.json --output output/manual_apply.json
python3 main.py --config config/kernel.json deps --doc DOC-EN-QUANTUM-01 \
  --output output/deps_after.json

# 5) 载入校验 / 反查索引版本 / 账本汇总
python3 main.py --config config/kernel.json reconcile --output output/reconcile_report.json
python3 main.py --config config/kernel.json deps --index-version idx-v1-20260101
python3 main.py --config config/kernel.json report --output output/ledger_summary.json
```

`--config` 放在子命令前后均可；不带子命令仅给配置时，默认执行一次
`run`（按 `sample/queries.jsonl` 顺序回答）。

## 目录结构

```
config/kernel.json             # 种子、路径、容量、淘汰策略、融合权重、生成参数
main.py                        # 根目录入口
cache_freshness/
  config.py                    # 配置加载；相对路径相对项目根（config 的上一级）解析
  normalize.py                 # casefold + NFKC 全半角归一 + 空白压缩
  dictionary.py                # sample/dicts/dict_*.json 双向双语词典
  retrieval.py                # 双路召回、合并去重、融合排序、缓存键构造
  storage.py                   # SQLite：缓存/依赖索引/失效/淘汰/查询日志/文献/状态
  generator.py                 # 固定种子样本生成器（重复生成字节一致）
  kernel.py                    # 裁决内核：回答、事件失效、容量淘汰、载入校验
  runner.py                    # 查询流与事件时间线编排（cached / baseline）
  compare.py                   # 基准逐篇比对与语种对汇总
  cli.py                       # 命令行
tests/                         # 15 个 unittest（归一化/键隔离/失效/淘汰/篡改/重启）
scripts/run_demo.sh            #  canonical 端到端演示
scripts/verify_acceptance.py   # 29 项端到端验收闸门
sample/                        # 生成的样本工程（首次运行自动生成）
  queries.jsonl                # 64 条跨语言查询流（含归一化变体与查询时刻）
  queries_followup.jsonl       # 手工事件失效范围核对用定向查询
  documents.json               # 48 篇 zh/en/ja 文献元数据（标题+摘要+版本）
  events.json                  # 入库（新增融合主题/气候文献修订）+ 索引重建时间线
  events_manual.json           # 手工编辑事件样例（带 _hand_edited 与使用说明）
  dicts/dict_{zh_en,zh_ja,en_ja}.json
  manifest.json
data/kernel.db                 # SQLite 缓存库 + 依赖索引 + 账本（演示后持久状态）
output/                        # 基准、运行、比对、失效、校验、验收等 JSON/日志
```

## 核心裁决规则

**缓存键（要求 1）**

```
cache_key = "ck:{index_version}:{src}->{tgt}:{normalize(raw_query)}"
```

- `normalize` = NFKC（全角→半角、`\u3000`→空格）→ `casefold()` → 空白串压缩为
  单个空格并去首尾；词内空格保留，因此 `气 候` 与 `气候` 是不同键。
- 键显式包含**有序**语种对与索引版本：`zh->en` 与 `en->zh`、同一规范化词在
  不同语种对、不同索引版本下均为不同键（`tests/test_normalize_and_keys.py`）。

**双路召回与融合（要求 2）**

- `source_route`：仅扫描 `language == 原文语种` 的文献，对规范化查询词元在
  标题（权重 3）与摘要（权重 1）上做出现次数计分；CJK 短语按子串计数。
- `translation_route`：经双向双语词典把规范化查询译为目标语种（同语种恒等），
  扫描 `language == 目标语种` 的文献，同法计分。
- 按 `doc_id` 合并去重，保留每篇的 `route_scores` 与 `sources`；
  `fused_score = 1.0*source + 1.0*translation`（权重可配置），
  按 `(-fused_score, doc_id)` 确定性排序并截断到 `candidate_limit`。
- 缓存与基准调用**同一个** `retrieve()`，保证比对的是同一套召回语义。

**依赖索引（要求 3）**

SQLite 中三张核心表：

- `cache_entries`：键、语种对、规范化词、索引版本、结果 JSON、
  `doc_ids_json`、`doc_versions_json`、`hit_count`、`created_at`、`last_hit_at`；
- `dep_key_doc(cache_key, doc_id, doc_version)`：缓存键→文献号（含版本），
  并在 `doc_id` 上建反向索引；
- `dep_key_index(cache_key, index_version)`：缓存键→索引版本，并在
  `index_version` 上建反向索引。

于是 `deps --doc DOC-ZH-CLIMATE-01` 与 `deps --index-version idx-v1-20260101`
都能列出依赖它的全部缓存键与语种对。写入缓存时键与依赖在同一事务提交。

**事件精确失效（要求 4）**

- `document_ingest`：先把事件内文献 upsert 进 `documents` 表（版本持久化），
  再对每个事件文献号反查 `dep_key_doc`，仅删除命中的缓存键及其依赖记录；
- `index_rebuild`：按事件 `from_index_version` 反查 `dep_key_index`，
  失效该版本全部键，然后把状态中的当前索引版本推进到 `to_index_version`
  （新查询自然使用含新版本的键）；
- 每次失效向 `invalidation_log` 写 `invalidated_at/run_id/event_id/event_type/
  reason/scope/cache_key/pair/index_version/trigger_doc_ids`，即失效清单；
- 不依赖事件文献/索引版本的键原样保留，后续查询继续 `hit`（验收脚本断言
  重建后 12:00 之后仍有 ≥5 次命中；新增文献事件无既有依赖时失效 0 键）。

样本时间线把事件与查询按 `occurred_at/query_at` 稳定交错：
`EVT-001` 新增核聚变三语文献（其概念只在阶段 1 查询中出现，故无陈旧键）、
`EVT-002` 把 `DOC-ZH-CLIMATE-01` 修订到 v2（仅失效 `zh->en`、`en->zh` 两个
依赖键）、`EVT-003` 重建 `idx-v1 → idx-v2`（失效 21 个旧版本键、覆盖全部
9 个语种对）；`events_manual.json` 模拟管理员手工修订
`DOC-EN-QUANTUM-01` 至 v3 并新增一篇教育文献，用于重启核对。

**容量淘汰（要求 5）**

- 仅统计 `status='active'` 的键；插入后若超过 `cache.capacity`，按
  `(hit_count ASC, last_hit_at ASC, cache_key ASC)` 选 victim
  （低频优先、同频最久未用优先），循环淘汰到容量以内；
- 淘汰在同一事务删除 `cache_entries` 与两张依赖表的记录，并写 `eviction_log`；
- 被淘汰键再次查询时查无此键 → 完整回源重建（查询原因标注
  `capacity_lfu_lru`），绝不会返回残缺结果；单测与验收用 `capacity=3`
  验证 6 个不同键后活动数恒为 3、淘汰 3 条、首键重算与直接重算逐篇一致。

**载入校验与自愈（要求 6）**

`run`/`apply-events` 启动时与 `reconcile` 命令执行四类检查，报告每类条数与
首个不一致键（`output/reconcile_report.json`）：

1. `orphan_dependency`：依赖索引存在而缓存已缺失的键 → 清理孤立项；
2. `unregistered_cache_key`：缓存键在 `dep_key_index` 未登记；
3. `missing_doc_dependency`：结果含文献但 `dep_key_doc` 漏记文献号/版本
   （对应“依赖索引漏记文献号”的事故模式）；
4. `doc_version_mismatch`：缓存记录的文献版本与 `documents` 当前元数据不符。

后三类键一律删除缓存与依赖并写 `invalidation_log`（`event_id=RECONCILE`），
随后查询自动回源重建。`scripts/verify_acceptance.py` 会直接篡改 SQLite
（删依赖行、插孤儿依赖、改文献版本）验证检测与修复。

**逐查询输出与基准比对（要求 7、8）**

- 每条查询在控制台与结果 JSON 中给出 `query_id/pair/norm_query/cache_key/
  index_version/decision(hit|source)/source_reason/hit_count_after/
  translated_query/candidates(含来源与各来源得分)`；
- `baseline` 模式所有查询均为 `source(full_source_baseline)`，且与缓存运行
  回放**同一条时间线、同一事件效果**，保证每个查询时刻世界状态一致；
- `compare` 对每条查询比较有序 `doc_id` 序列：集合不同报 `fields=["doc_set"]`
  （含 missing/extra），集合相同顺序不同报 `["order"]`（含逐篇位置对照），
  分数漂移报 `["score"]`；输出 `first_mismatch`（含查询键与差异字段）、
  全部 `mismatches` 与按语种对的 `queries/hit_count/source_count/
  invalidated_entries/evicted_entries/mismatch_query_count`。

本次固定种子的 canonical 结果：64 条查询与基准 **0 不一致**；缓存运行
22 次命中 / 42 次回源（其中 2 次为文档事件失效后回源）；事件失效
2+21+1 个键。

**持久化与重启（验收）**

缓存、依赖索引、文献当前版本、索引版本与全部账本都在 `data/kernel.db`。
`verify_acceptance.py` 用独立临时库演示：进程 A 写入量子查询键 → 新进程
`deps --doc DOC-EN-QUANTUM-01` 仍能反查到 → 新进程 `apply-events
events_manual.json` 精确失效 → 再反查为空 → 新进程查询回源并读到
`DOC-EN-QUANTUM-01` v3，且与直接重算结果一致。

## 配置说明（`config/kernel.json`）

- `seed`：样本生成固定种子（默认 20261204）；
- `paths.*`：样本、数据库、输出位置；相对路径相对于配置文件所在目录的
  上一级（即项目根）解析，也可写绝对路径（验收脚本即生成绝对/临时配置）；
- `cache.capacity`：活动缓存键容量（canonical 配置 24；验收用 200 与 3
  分别覆盖无淘汰时间线与淘汰专项）；
- `retrieval.*`：标题/摘要权重、两路融合权重、`candidate_limit`、分数小数位；
- `generation.*`：查询数、语种与语种对、概念数等。

## 产物如何向业务方解释

- 哪些查询过期过：`output/run_timeline.json` 中 `decision=source` 且
  `source_reason` 为 `document_ingest`/`index_rebuild`/`capacity_lfu_lru`/
  `reconcile:*` 的记录；
- 每次失效的原因、事件标识、语种对与键：`data/kernel.db` 的
  `invalidation_log` 表或 `output/manual_apply.json`；
- 哪些查询结果与独立基准不一致：`output/comparison_report.json`
  （本次为 0；若构造篡改/漏记场景，`first_mismatch` 直接给出键与字段）；
- 某文献号/索引版本影响过哪些缓存键：`deps` 命令或 `dep_key_doc` /
  `dep_key_index` 表。

## 依赖与运行环境

- Python 3.10+（开发与验证环境为 Python 3.14，SQLite 3.46）；
- 仅使用标准库：`json、sqlite3、argparse、unicodedata、re、random、
  datetime、pathlib、subprocess、unittest` 等；无第三方包、无需联网。
