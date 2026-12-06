# 榫卯工序术语归档工具

一套纯 Python 标准库实现的本机离线命令行工具，用于归档学徒提交的榫卯工序文字记录。它完成中文分词与词性标注、确定性依存分析、工艺术语候选匹配、工序归属、多义项加权打分、低置信复核、义项回填归档、SQLite 确认留痕和人工样本质量统计。

## 运行环境

- Python 3.9+（开发验证环境为 Python 3.14）
- 仅使用标准库：`argparse`、`csv`、`json`、`re`、`sqlite3`、`unittest` 等
- 不需要安装第三方包，不需要网络或外部服务

## 快速开始

在仓库根目录执行：

```bash
python3 mortise_archive.py process data/records \
  --data-dir data \
  --output-dir output \
  --db mortise_archive.db \
  --gap-threshold 1.0
```

也可以使用模块方式：

```bash
python3 -m mortise_tenon.cli process data/records
```

处理完成后，控制台会打印候选数、归档步骤数、待复核数、样本准确率和复核 UID。SQLite 数据库默认生成在当前工作目录的 `mortise_archive.db`。

## 教师复核与沿用

查看当前未确认复核项：

```bash
python3 mortise_archive.py reviews --status open
```

教师根据上下文确认正确义项：

```bash
python3 mortise_archive.py confirm <review_uid> \
  --sense pao-prep-flat \
  --by 王老师 \
  --note "备料平刨义"
```

重新处理同一批记录：

```bash
python3 mortise_archive.py process data/records \
  --output-dir output \
  --db mortise_archive.db
```

确认结论按稳定的“记录编号 + 句序号 + 句内起止偏移 + 术语 ID”定位，重跑时自动沿用；该复核项不再进入 `review_queue.json` 的待复核清单。每次 `confirm` 都会向 `confirmation_log` 追加一条操作留痕，并更新 `confirmed_occurrences` 当前结论。

检索已归档步骤：

```bash
python3 mortise_archive.py search --term 刨 --process 备料
python3 mortise_archive.py search --term 刨 --process 成型 --sense pao-shaping-shoulder --json
python3 mortise_archive.py confirmations
python3 mortise_archive.py stats
```

## 数据文件

- `data/terminology.json`：工艺术语、候选词形、义项编号、定义、工序、工具类别、对象词和上下文词。
- `data/tools.json`：备料/成型工具清单、别名、工具类别及关联义项。
- `data/works.json`：作品、部件、部件所在工序、别名和关联义项。
- `data/lexicon.json`：基础分词词典与词性标注。
- `data/annotated_samples.json`：教师人工标注的 21 条义项样本。
- `data/records/*.txt`：固定规则构造的工序文字记录，包含记录编号、作品编号、学徒、日期和 `【备料】`/`【成型】` 段落。

当前夹具特意包含：

- `ZM-2026-001`：备料记录，`刨` 对应 `pao-prep-flat`，`锉` 对应 `cuo-prep-end`。
- `ZM-2026-002`：成型记录，`刨` 对应 `pao-shaping-shoulder`，`锉` 对应 `cuo-shaping-fit`。
- `ZM-2026-003` / `ZM-2026-004`：圈椅备料与成型的重复验证记录。
- `ZM-2026-005`：缺少工序或工具证据、工具均势的练习补记，用于低置信复核和标注纠正。

## 分析与消歧规则

1. 按换行和句末标点 `。！？!?` 切句，保留句末标点；token 的 `start/end` 是相对于 `sentence.text` 的零基 Python 字符偏移，测试逐字校验 `sentence.text[start:end] == token.text`。
2. 分词采用领域词典最长匹配，输出词形、偏移和中文词性标签。
3. 依存分析使用确定性规则构造主语、宾语、工具状语、修饰语、介词标记、并列、标点等弧；每句恰有一个 `root`，所有 token 沿 `dependent -> head` 可达根节点。
4. 在分词结果中精确匹配术语 `candidate_forms`，输出术语、原文片段、偏移、词性、工序归属和归属方式。没有显式段落时，用工具、作品部件和工序关键词投票；证据均势或缺失时标记 `process_unresolved=true`。
5. 每个义项按以下证据加权：
   - 工序一致 `+3.0`，工序冲突 `-2.0`；
   - 直接依存工具邻接命中类别约 `+4.0`，冲突 `-1.5`；
   - 直接宾语邻接命中对象词 `+2.0~3.5`，冲突 `-1.0`；
   - 作品部件关联 `+0.8~1.5`；
   - 同句工具、动作词形、对象词和上下文词提供补充分；
   - 负分证据用于区分跨工序义项。
6. 多义术语若最高分与次高分差距小于 `--gap-threshold`（默认 `1.0`），或没有任何正分上下文证据，则标记低置信且不强行选择。
7. 只有已选定义项或教师确认项进入有序归档；低置信项进入复核清单。归档步骤按 `工序顺序 -> 句序号 -> 偏移` 排序。

## 输出产物

默认写入 `output/`：

- `segmentation.json`：切句、分词、词性和逐字偏移。
- `dependencies.json`：每句根节点、token 和依存弧。
- `candidates.json` / `disambiguation.json`：候选、工序归属、各义项得分、证据片段和最终选择。
- `review_queue.json` / `review_queue.csv`：当前待教师复核清单。
- `archive.json` / `archive.jsonl` / `archive.csv`：有序工序归档、义项编号、原句和回填句。
- `quality_stats.json`：人工样本核对结果、准确率、低置信纠正率和误选依据。
- `run_summary.json`：本次运行计数、依赖校验、数据库统计和输出路径。

SQLite 表包括：

- `runs`：每次处理运行。
- `review_items`：复核项及当前状态。
- `confirmation_log`：每次确认的操作留痕。
- `confirmed_occurrences`：每个稳定候选当前生效的教师结论。
- `archive_records` / `archive_steps`：可 SQL 检索的归档记录与步骤。

## 质量与验收

运行自动化测试：

```bash
python3 -m unittest discover -s tests -v
```

也可以运行独立端到端验收脚本；它会在临时目录中执行首跑、确认、重跑和稳定性检查，不污染仓库默认数据库：

```bash
python3 scripts/verify_acceptance.py
```

测试覆盖：

- 全部 token 偏移与原文逐字对齐；
- 全部句子依赖树单根、无环且可达；
- 21 条人工样本定位和指标计算；
- 同一 `刨`/`锉` 术语跨备料、成型记录分化为不同义项；
- 阈值调大后均势候选进入低置信；
- CLI 确认、SQLite 留痕、重跑沿用、待复核减少和归档步骤稳定；
- `search` 命令按工序、术语和义项过滤。

在仓库固定夹具上，首次干净运行的质量结果为：21 条样本中 17 条由规则自动判定且全部正确，选择准确率 `100.0%`；4 条低置信样本全部有人工标注可纠正，低置信标注纠正率 `100.0%`；误选列表为空。

## 设计边界

本工具是面向固定工艺语料和可扩展规则数据的离线参考实现，不调用外部分词或模型服务。新增记录时只需保持 UTF-8 TXT 与现有 JSON 模式；若出现新词，可在 `data/lexicon.json` 或术语/工具数据中补充词形、词性和证据词。评分权重集中在 `mortise_tenon/disambiguation.py`，阈值可通过 CLI 调整。
