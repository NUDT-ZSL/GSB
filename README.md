# 讲义多版本段落归并工具

本工具对同一讲义的多个修订稿按段落做联合归并，识别公式结构变体、步骤换序、插入步骤与真实结论冲突，并将结论、分数分解和版本谱系持久化到 SQLite。实现仅使用 Python 3 标准库和 `sqlite3`，不依赖第三方包。

## 快速开始

```bash
# 1. 运行归并，生成数据库和 JSON 报告
python3 lecture_merge.py build \
  --input data \
  --db out/lecture_merge.db \
  --report out/merge_report.json \
  --replace

# 2. 按当前最新一次运行查询某段落为何归入某组
python3 lecture_merge.py query \
  --db out/lecture_merge.db \
  --paragraph v3-p06

# 3. 查看待审冲突、低置信归并项和统计
python3 lecture_merge.py query --db out/lecture_merge.db --conflicts
python3 lecture_merge.py query --db out/lecture_merge.db --low-confidence
python3 lecture_merge.py query --db out/lecture_merge.db --stats

# 4. 查看某段落跨运行的归属历史（旧结论会明确标为 inactive）
python3 lecture_merge.py query --db out/lecture_merge.db --history v3-p06

# 5. 重新归并但不删除数据库：新运行成为 current，旧归属自动 superseded
python3 lecture_merge.py build --input data --db out/lecture_merge.db

# 6. 核验当前运行、标注准确率、独立签名和历史隔离
python3 lecture_merge.py verify --db out/lecture_merge.db
```

运行单元测试：

```bash
python3 -m unittest discover -v
```

## 输入格式

样本位于 `data/lecture_versions.json`，人工标注位于 `data/annotations.json`。一个讲义文件可以包含多个版本，一个版本包含若干有序段落，每段可带零个或多个独立公式。

```json
{
  "lecture_id": "L-01",
  "title": "讲义标题",
  "versions": [
    {
      "version_id": "v1",
      "revision_no": 1,
      "label": "原始稿",
      "paragraphs": [
        {
          "paragraph_id": "v1-p01",
          "order": 1,
          "text": "段落正文",
          "formulas": [
            {
              "formula_id": "v1-p01-f1",
              "latex": "\\frac{x}{y}",
              "step_index": 0
            }
          ]
        }
      ]
    }
  ]
}
```

- `lecture_id`、`version_id`、`paragraph_id` 必须唯一且稳定。
- `revision_no` 决定版本次序；`order` 决定段落在版本内的位置。
- `step_index` 从 `0` 开始，将公式关联到该段的步骤。未提供时按公式顺序分配；显式 `steps` 数组也可用 `formula_ids` 指定关联。
- 正文中 `$...$` 行内公式会自动提取并生成稳定的公式 ID。
- `--input` 可以是单个 JSON 文件或目录。目录中的标注文件会按 `lecture_id` 自动关联。

人工标注格式支持 `paragraph_correspondences` 和 `expected_groups`。差异标签使用：

- `replacement`：公式结构等价，但正文、公式写法或步骤次序发生变化。
- `addition`：只在新版本插入段落或步骤，未重新解释已有结论。
- `conflict`：数值、结论或步骤依据不一致，不能作为重复内容合并。

## 处理流程

1. **正文分词**：NFKC 归一化、大小写统一、中文最大匹配词典分词、同义词归一，并输出词元序列。未知中文按单字保留，不静默丢弃。
2. **公式归一化**：解析 LaTeX 子集为规范表达式树；`\frac{x}{y}`、`x y^{-1}` 收敛为同一结构，`\sqrt{x}`、`x^{1/2}` 收敛为同一结构，`Sin (x)`、`\sin x`、`\operatorname{SIN}(x)` 统一为 `sin(x)`。
3. **结构签名**：
   - 主签名：规范 AST 的稳定 JSON 哈希；
   - 形状签名：将数值常量替换为占位符，用于发现“结构相同但数值改变”的冲突；
   - 独立签名：后序类型化 RPN 编码的哈希，用于交叉验证结构匹配；
   - 签名组成以 `depth/node/operator/arity/operand_types` 输出。
4. **步骤对齐**：步骤按出现位置建模，使用带权二分匹配允许换序，同时输出左右版本每个匹配步骤的位置。LIS 计算次序一致性。
5. **联合归并**：分数由词汇相似度、结构签名一致度、步骤覆盖与次序组成。仅在候选分数、结构证据和连通性满足约束时迭代合并；直接语义冲突建立排斥边，冲突段落不会被强并。
6. **差异分类**：组内公式结构等价且表述变化记为 `replacement`；仅新版本出现或步骤数增加记为 `addition`；数值、结论或步骤依据不一致记为 `conflict`。
7. **谱系**：每个组在每个版本记录出现/缺席、段序、公式与正文指纹，并生成相邻版本的后继差异边。
8. **异常**：未知公式符号、空公式、空段落、无法对齐的步骤序列全部写入 `anomalies` 表并在报告中可见。

## SQLite 结构

主要表：

| 表 | 内容 |
| --- | --- |
| `runs` | 每次构建的运行 ID、输入哈希、参数、前后运行关系 |
| `paragraphs` / `tokens` / `steps` | 段落文本、词元和步骤序列 |
| `formulas` | 原始/归一化公式、主签名、形状签名、独立签名、签名组成 |
| `candidate_pairs` / `step_alignments` | 跨版本候选分数、冲突原因、步骤位置对齐 |
| `groups` / `group_members` / `differences` | 分组、分数分解、差异类型、判定依据 |
| `lineage_snapshots` / `lineage_edges` | 每个组在各版本的位置与后继差异类型 |
| `anomalies` / `low_confidence` / `review_conflicts` | 异常、低置信项、待审冲突 |
| `assignment_history` | 每次运行产生的段落归属版本；旧归属带 `is_active=0` 与 `superseded_by_run_id` |
| `annotation_checks` / `evaluation_summary` | 人工标注验收和独立签名核验 |

查询约定：

- 普通 `query --paragraph/--group/--conflicts/...` 只读取 `is_current=1` 的最新完成运行。
- SQLite 视图 `current_run`、`current_assignments`、`current_groups`、`current_group_members` 同样排除旧运行。
- `--history` 显式展示所有归属版本，但会同时返回 `is_active`、`run_id` 和 `superseded_by_run_id`，不会把旧结论当作当前结论。
- `--replace` 重建数据库；不加该参数时追加新运行，并自动将上一运行的活动归属标为被替代。

## 样本验收结果

当前样本覆盖：

- 定义域段落一对多拆分：`v1-p02 -> v2-p02 + v2-p03`；
- 分式/负指数、根式/分数指数等价改写；
- 步骤换序及左右位置映射；
- 第二次修订插入教学提示；
- 结论从 `x=-1` 改为 `x=1` 的冲突且不合并；
- 未知符号、空公式和无法对齐步骤的异常记录。

最终构建结果：

- 分组：7 组；人工标注 `pair-F1=1.000`、精确组匹配 `1.000`；
- 三类差异判定：`9/9`；
- 主签名与独立签名等价关系：`496/496` 对一致（32 个公式）；
- `verify` 检查：每段恰好一次归属、无残留活动旧归属、全部标注通过。
