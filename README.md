# 法律条文片段重排工作台

本地可重复运行的命令行工具，用于对被切分、打乱的法规修订版本片段做术语归一、
候选衔接图构建、最大权线性重排、连贯度评分、歧义复核、证据持久化与单句修订局部重算。

仅依赖 Python 3 标准库（`sqlite3`、`json`、`argparse`、`unittest`、`dataclasses` 等），
无需安装任何第三方包。运行入口：

```bash
python3 -m legal_reorder.cli <子命令> [参数]
```

## 目录结构

```
legal_reorder/
  config.py       权重、连接词优先序、引用模式、窗口等全部可调参数
  errors.py       稳定错误码与异常类型
  models.py       Token / Anchor / Sentence / Clue / Edge / ReviewItem 数据模型
  io_utils.py     JSON 加载与输入校验
  preprocess.py   修订标记剥离、切句、分词、术语归一、引用锚点抽取
  graph.py        回指解析、三类线索、结构骨架、加权有向衔接图
  reorder.py      Held-Karp 精确求解（含确定性同权裁决）与贪心回退
  scoring.py      逐句可信度与整体连贯得分（解析式可复算）
  review.py       歧义与冲突检测、人工复核清单、降级标记
  persistence.py  SQLite 快照写入与证据回看
  revision.py     单句修订、依赖闭包、局部重算、与全量逐句比对
  evaluation.py   人工标注样本评估
  pipeline.py     端到端编排
  cli.py          四个子命令与异常注入
data/             片段、术语表、案例引述、人工标注与异常输入样本
tests/            标准库 unittest 测试（20 个用例）
artifacts/        运行产物（SQLite 快照、JSON 结果、修订载荷示例）
```

## 数据格式

- 片段文件：`{"version_id": "...", "fragments": [{"sent_id", "item_no", "text"}]}`
- 术语表：`{"terms": [{"term": 规范名, "surfaces": [表面形式...]}]}`
- 案例引述：`{"citations": [{"case_id", "from_sent_id", "to_sent_id", "quote"}]}`
- 人工标注：`{"samples": [{"sample_id", "version_id", "fragments",
  "reference_order", "key_edges": [{"from","to","label"}]}]}`

## 四个子命令

### 1. 重排 `reorder`

```bash
python3 -m legal_reorder.cli reorder \
  --fragments data/fragments_v1.json \
  --terms data/terms.json \
  --citations data/citations.json \
  --db artifacts/final_v1.sqlite \
  --run-id final-v1 \
  --output artifacts/final_v1.json
```

输出包含：归一化句子表示（词形/术语标签/引用锚点/OOV 与缺条项标记）、
三类线索与加权边、覆盖全部句子的线性句序与总权重、与原始顺序的差异位置、
逐句可信度、整体与基线连贯得分、人工复核清单。

### 2. 证据回看 `evidence`

```bash
# 按句子编号回看
python3 -m legal_reorder.cli evidence --db artifacts/final_v1.sqlite \
  --run-id final-v1 --sentence-id S6
# 按线索编号回看
python3 -m legal_reorder.cli evidence --db artifacts/final_v1.sqlite \
  --run-id final-v1 --clue-id C001-ANA
# 按版本标识定位最新快照（版本不一致返回错误码 6）
python3 -m legal_reorder.cli evidence --db artifacts/final_v1.sqlite \
  --version-id reg-demo-v1 --sentence-id S6
```

### 3. 单句修订局部重算 `revise`

修订载荷 JSON 可同时改句子文本（触发重新归一）与引用锚点：

```bash
python3 -m legal_reorder.cli revise \
  --fragments data/fragments_v1.json \
  --terms data/terms.json \
  --citations data/citations.json \
  --sentence-id S2 \
  --revision-file artifacts/revision_s2.json \
  --db artifacts/final_rev.sqlite \
  --output artifacts/final_rev.json
```

输出依赖闭包（受影响句子与衔接边）、局部次序、全量重算次序、合并次序、
是否逐句一致以及首个分歧位置。

### 4. 样本评估 `evaluate`

```bash
python3 -m legal_reorder.cli evaluate \
  --annotations data/annotations.json \
  --terms data/terms.json \
  --citations data/citations.json \
  --output artifacts/final_eval.json
```

输出逐样本的位置一致比例、关键衔接关系标签命中，以及汇总均值。

## 算法要点

- **术语归一**：术语表最长匹配 + CJK 词串内部术语扫描；未登录多字串按句标 `oov_terms`，
  缺失条项号标 `missing_item`，标记在后续所有步骤保留。
- **引用锚点**：识别“前条 / 本条第X项 / 本条 / 该款 / 前述条款”等缩写，
  中文数字转规范项次；指示回指优先在同条项窗口绑定先行语，跨条项仅作折扣弱边，
  无先行语则进入冲突复核而非强行裁定。
- **三类线索**：指代回指（权重 3.0 × 可靠度）、连接词（2.0，按
  `CONNECTIVE_PRIORITY` 定优先序）、术语共享（0.5，同条项无向亲和）。
- **结构骨架**：条项号升序、同条项句号升序、删除句沉底、未解析回指句靠后，
  辅以全局位次弱奖励与逆序温和惩罚，保证条项块连续且不压过真实线索。
- **求解**：句数 ≤ 16 用 Held-Karp 位掩码 DP 求最大权 Hamilton 路径；
  同权时按“连接词类型优先序 → 条项号升序 → 句号升序”确定性裁决；
  超过上限回退贪心启发式并在结果中标注 `greedy_fallback`。
- **连贯得分**：
  `coherence = 100 × (0.6 × 选中边数/(n-1) + 0.4 × 选中边折扣权重和/((n-1) × 单边上限))`，
  完全由重排后实际选中的边解析式聚合；弱边打 0.5 折，未解析锚点句可信度再乘 0.6。

## 错误码

| 退出码 | 含义 | 触发示例 |
| --- | --- | --- |
| 2 | 条文片段为空 | `data/bad_empty.json` |
| 3 | 句子编号重复 | `data/bad_duplicate.json` |
| 4 | 术语表缺失对应条目 | `--strict-terms` 命中未登录词 |
| 5 | 引用锚点越界 | `data/bad_anchor.json` |
| 6 | 版本标识冲突 | `evidence --version-id` 与快照不符 |
| 7 | 证据记录不存在 | 回看未知句子/线索编号 |
| 8 | 修订目标缺失或非法 | 修订不存在的句子 |
| 9 | 命令行注入的异常输入 | `--inject-error` |

每个子命令都支持 `--inject-error {empty_input,duplicate_id,missing_term,
anchor_out_of_range,revision_missing}` 注入异常，异常输入只输出错误 JSON 到 stderr
并返回对应退出码，不产生任何重排结论。

## 复现与测试

```bash
# 运行全部单元/端到端测试
python3 -m unittest discover -s tests -v

# 一键复现四个子命令
python3 -m legal_reorder.cli reorder --fragments data/fragments_v1.json \
  --terms data/terms.json --citations data/citations.json \
  --db artifacts/demo.sqlite --run-id demo
python3 -m legal_reorder.cli evidence --db artifacts/demo.sqlite --run-id demo --sentence-id S6
python3 -m legal_reorder.cli revise --fragments data/fragments_v1.json \
  --terms data/terms.json --citations data/citations.json \
  --sentence-id S2 --revision-file artifacts/revision_s2.json --db artifacts/demo.sqlite
python3 -m legal_reorder.cli evaluate --annotations data/annotations.json \
  --terms data/terms.json --citations data/citations.json
```

当前随仓样本的评估结果：位置一致比例 1.0、关键衔接标签命中率 1.0；
单句修订的局部重算与全量重算逐句一致（无分歧位置）。
