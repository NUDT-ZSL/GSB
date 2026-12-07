# 输入与输出约定

全部文件为 UTF-8 纯文本，组件仅依赖 Python 3 标准库，可完全离线运行。

## 输入文件

### `data/manuscript.txt` 手稿转写文本
- 空行与 `#` 开头的行视为注释。
- 标记行：`@<修改阶段> [<页序>]`，例如 `@S2 p03`；缺少页序时写作 `@S3`，其下词条标注为 `MISSING_PAGE` 无法对齐。
- 词条行（制表符分隔）：`原始行号<TAB>词形<TAB>同阶段上下文词（空格分隔）`。

### `data/versions.tsv` 版本描述
表头：`stage	page	slot	entry_id	lemma`
- `(stage, page, slot)` 唯一确定一个版本词条；重复槽位报 `ERR_FORMAT`。
- 同一 `entry_id` 跨修改阶段表示同一词元；同一阶段内不同 `entry_id` 禁止并入同一词元。

### `data/variants.tsv` 异体字对照表
表头：`variant	canonical	rule_id`，逐字归一，例如 `聲	声	V01`。

### `data/rules.tsv` 形态规则表
表头：`rule_id	type	target	expansion	note`
- `type=prefix|suffix`：前后缀剥离规则。
- `type=abbreviation`：缩写还原，`expansion` 为全形。
- 规则无法覆盖的复合片段整体保留为 `unsegmented`，不强行拆分。

### `data/samples.tsv` 人工核对样本
表头：`form	lemma	category`，`category ∈ {variant, abbreviation, affix}`。

## 输出文件（写入 `--out` 目录，原子替换）

| 文件 | 内容 |
| --- | --- |
| `mapping.jsonl` | 词形—词元—版本对应表，每行一条完整记录（切分片段、规则编号、候选分项证据与总分、版本约束、冲突、歧义状态） |
| `ambiguity_review.jsonl` | 歧义词形复核清单：并列候选、判定依据、冲突来源、规则与证据 |
| `aligned_input.tsv` | 对齐结果与切分输入表；无法对齐词条保留原始行号并给出 `align_reason` |
| `segmentation.tsv` | 每个词形的片段、规则编号、缩写还原依据与异体字归一记录 |
| `evaluation.json` | 样本比对结果：错误清单、总准确率、三类分项准确率、未覆盖清单与分母调整说明 |
| `run_manifest.json` | 输入文件 SHA-256、版本描述快照与打分参数，供回读比对 |

## 打分与裁决

- 总分 = `0.55 × 词干相似度 + 0.25 × 前后缀一致性 + 0.20 × 同阶段上下文共现`。
- 候选与最高分差距不超过 `0.15` 时全部保留为并列候选，不在打分阶段裁决。
- 版本约束优先：同一 `entry_id` 跨阶段归入同一词元；同阶段不同 `entry_id` 互相阻断。
- 版本约束与打分/上下文冲突时记录 `conflicts` 并以版本约束为准；存在并列候选或上下文矛盾时标记 `ambiguous`，词条仍保留在对应表中。

## 命令

```bash
# 重跑（同输入逐字段一致）
./run.sh out

# 回读：版本描述被替换时标出受影响词元与需重核条目
python3 -m manuscript_lemma readback --out out --versions data/versions.tsv

# 按阶段/页序/词元回看归并依据
python3 -m manuscript_lemma query --out out --stage S2 --page p03 --lemma 纪念碑

# 测试
python3 -m unittest discover -s tests
```

输入缺失输出 `[ERR_INPUT_MISSING] file=<文件名>`；格式错误输出 `[ERR_FORMAT] file=<文件名> detail=...`，均以退出码 2 结束，且不写出半成品文件。

