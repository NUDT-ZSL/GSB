# 社区口述史双塔关联检索

这是一个仅依赖 NumPy 的确定性口述史关联原型。它从人物、绰号、废弃旧称和事件片段生成模拟档案，清洗口语填充词，构造两类混淆负样本，分别训练段落塔与条目塔，并用多正例 InfoNCE、难负样本重加权和索引缓存输出可人工复核的候选。

## 环境与运行

要求 Python 3 和 NumPy：

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

固定种子和生成参数在 `oral_history_config.json`。配置可放在仓库根目录，也可复制到仓库同级目录后用 `--config` 指定：

```bash
cp oral_history_config.json ../oral_history_config.json
python3 -m oral_history.cli run --config ../oral_history_config.json
```

常用命令：

```bash
# 完整生成、训练、模型选择、评估、建索引与候选导出
python3 -m oral_history.cli run --config oral_history_config.json

# 两次生成并比较规范化字节的 SHA-256
python3 -m oral_history.cli verify-generation --config oral_history_config.json

# 向已经持久化的索引提交新段落
python3 -m oral_history.cli query \
  --text "嗯，那个，阿海在东关街参加夜班交接，一只铝饭盒……"

# 自动化验收测试
python3 -m unittest discover -s tests -v
```

默认产物在 `artifacts/oral_history/`。可用 `--output-dir` 改写输出目录。

## 实现要点

- `generator.py`：所有随机流由种子和用途派生；人物绰号可跨年代复用，地点包含废弃旧称。每个事件至少有一段进入训练，再按段落比例留出验证/测试，避免目录条目冷启动。
- `tokenizer.py`：NFKC 规范化、固定填充词删除、中文字符/字母数字/标点切分、统一词表；超长样本以 `[TRUNC]` 标记并记录丢弃词元数量。
- `pairs.py`：每个段落的三条关联条目均作为多正例；同时构造 `same_place_diff_person` 和 `same_person_diff_event` 两类负对，并保留来源段落与条目 ID。
- `model.py`：段落塔和条目塔参数完全独立，共享词表；每塔包含词元嵌入、正弦位置编码、掩码注意力池化、归一化嵌入。InfoNCE 的前向与反向传播均为手写 NumPy 实现。
- `training.py`：每个锚点在完整目录上按当前相似度挖掘难负样本，分类统计占比，记录重加权前后损失；生成器标记的伪负条目始终不进入训练分母，并给出相似度阈值审计。
- `evaluation.py`：优先按验证集 Top-1、Top-5、MRR 选择温度/维度配置；`evaluation.json` 同时给出两类混淆分组的判别准确率和测试集结果。
- `index.py`：持久化条目嵌入和每段查询的段落嵌入、Top-k 候选、文本哈希及配置指纹。同一文本重复提交会命中同指纹缓存；不同指纹则新增版本并记录 `supersedes_record_id`。

## 主要输出

| 文件 | 内容 |
| --- | --- |
| `paragraphs.jsonl` / `entries.jsonl` | 段落、目录条目及关联 ID |
| `sources.jsonl` | 生成来源、模板、人物/地点/事件引用 |
| `token_sequences.jsonl` / `entry_token_sequences.jsonl` | 词元、长度、截断标记与丢弃数量 |
| `sample_pairs.jsonl` / `pair_summary.json` | 正负对、混淆类型、来源 ID 与统计 |
| `loss_curve.csv` / `loss_curves.json` | 每配置逐轮损失、正对平均相似度、难负统计 |
| `evaluation.json` / `selected_config.json` | 模型选择、Top-1/Top-5、混淆分组准确率 |
| `candidates.jsonl` | 验证段落 Top-k 候选与相似度 |
| `index/entry_embeddings.npy` | 条目归一化嵌入矩阵 |
| `index/paragraph_records.jsonl` | 带配置指纹的段落嵌入和候选历史 |

默认配置的参考结果：验证集 Top-1/Top-5 为 `1.000/1.000`，测试集 Top-1/Top-5 为 `0.933/0.978`。所有候选都标记 `requires_human_review=true`，不自动写入正式档案。

## 验证

测试覆盖：生成字节一致性、填充词删除与截断标记、两类混淆负对、手工梯度与有限差分对照、重复训练损失序列完全一致、伪负过滤审计、以及同文本按配置指纹缓存/分版。
