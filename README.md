# 渡轮码头广播韵律与时长预测组件

本项目在本地完成中文广播稿的分词、词性标注、带声调音素映射、韵律短语切分、重音标注、音节/音素时长预测、播报窗口均衡和增量重算。运行时不调用在线服务，除 Python 标准库外只依赖 NumPy。

## 快速运行

```bash
python3 -m pip install -r requirements.txt
python3 -m ferry_prosody predict --out out/full
python3 -m ferry_prosody incremental \
  --text data/revised_broadcast.txt \
  --previous-cache out/full/prediction_cache.json \
  --out out/incremental
python3 -m unittest discover -v
```

默认输入为：

- `data/ferry_broadcast.txt`：渡轮播报文本。
- `data/syllable_phonemes.json`：音节音素、汉字读音、分词词表与回退表。
- `data/context.json`：潮位、延误、泊位变更、逐句播报窗口。

仓库内同时保留了本次实际运行生成的 `artifacts/demo/full` 与
`artifacts/demo/incremental`，可直接查看标注、诊断和窗口报告。

也可显式指定：

```bash
python3 -m ferry_prosody predict \
  --text data/ferry_broadcast.txt \
  --dict data/syllable_phonemes.json \
  --context data/context.json \
  --window-min 4000 \
  --window-max 5000 \
  --delayed \
  --berth-changed \
  --out out/full
```

## 处理流程

1. 按句末标点和换行分句；按时间、航班号、数字、中文词表、标点和单字进行词法切分并标注词性。
2. 阿拉伯数字和时间扩展为可朗读中文，例如 `17:30 -> 十七点三十分`；航班号按字母加逐位数字朗读，例如 `MF8307 -> M F 八三零七`。
3. 汉字通过 `characters -> syllable_phonemes` 映射为 `声母|韵母|声调` 音素序列。回退顺序为部件、单字近似表、声韵母拆分、通用占位音；所有回退项标记 `low_confidence` 并生成诊断，不会静默丢弃。
4. 按标点、连词和语义提示词生成主韵律短语。多个警示提示词或括号插入语会在主短语内生成有序、互不重叠的次级叶短语。
5. 使用 NumPy 特征向量和系数做音节时长回归。潮位变化、延误和泊位变更只作用于警示、时间类短语的基值。
6. 按词性和短语类型标记重音，以重音加权、非重音压缩的方式将音节时长精确闭合到短语目标。
7. 对每句预测总时长做窗口均衡。超过上界时按音节弹性系数压缩；低于下界时优先拉伸警示、时间短语。随后重新闭合每个叶短语。
8. 由整数音节时长累加生成毫秒时间轴，再把音节时长拆分为连续的音素时间轴。增量模式按句子哈希复用上次结果，只重算变更句及相邻停顿节点。

## 输出文件

`annotations.tsv` 是下游 TTS 前端的主标注文件，字段与顺序固定：

```text
syllable_index	phonemes	start_ms	duration_ms	phrase_id	stress
0	sh|ou|4	0	125	S001-P01	0
```

`phonemes.tsv` 给出逐音素时间轴，字段与顺序固定：

```text
phoneme_index	syllable_index	phoneme	start_ms	duration_ms	phrase_id	stress
0	0	sh	0	50	S001-P01	0
```

同列字段之外的文件：

- `prosody.tsv`：主/次短语、父短语、层级、类型、叶节点、音节与词元起止、调整前/后目标时长。
- `syllables.tsv`：逐音节预测时长、调整前时长、置信区间、重音与低置信标记。
- `tokens.tsv`：词元、朗读形式、词性、字符区间、音节区间和低置信标记。
- `pauses.tsv`：句后停顿节点及类型。
- `window_report.json`：逐句窗口参数、调整触发原因、调整前后总时长、短语目标闭合情况，以及按短语类型汇总的时长变化。
- `diagnostics.json`：与标注分离的业务诊断清单。
- `prediction_cache.json`：增量预测缓存。
- `incremental_report.json`：重算句、沿用句、重算/沿用停顿节点及全量一致性校验结果。
- `summary.json`：本次运行的汇总索引。

所有时间轴均从 `0ms` 开始，下一项起点严格等于上一项起点加持续时长；不允许负时长或音素间空洞。`phonemes.tsv` 中同一音节的音素时长之和严格等于 `annotations.tsv` 的音节时长。

## 词典格式

```json
{
  "syllable_phonemes": {
    "du4": ["d", "u", "4"],
    "de5": ["d", "e", "5"]
  },
  "characters": {
    "渡": {"pinyin": "du4"},
    "的": {"pinyin": "de5"}
  },
  "words": {
    "登船口": "N",
    "暂停": "V",
    "泊位": "N"
  },
  "components": {
    "渡": "度"
  },
  "single_char_fallback": {
    "龘": {"pinyin": "da2", "phonemes": ["d", "a", "2"]}
  },
  "latin": {
    "M": {"pinyin": "m5", "phonemes": ["m", "5"]}
  },
  "generic_fallback": ["?", "5"]
}
```

`characters` 也支持直接给 `phonemes`、`readings` 列表或 `confidence`。声调使用 `1-4`，轻声使用 `5`。

## 上下文与窗口

```json
{
  "tide": {
    "current_level": 3.6,
    "baseline_level": 2.8,
    "change": 0.8,
    "alert": true
  },
  "events": {
    "delayed": true,
    "delay_minutes": 45,
    "berth_changed": true
  },
  "window": {
    "scope": "sentence",
    "min_ms": 3800,
    "max_ms": 5200,
    "closure_tolerance_ms": 0.51,
    "sentences": {
      "S001": {"min_ms": 4600, "max_ms": 4800}
    }
  }
}
```

窗口作用域固定为 `sentence`，因此每句可独立闭合和增量重算。若配置为 `document`，加载器会输出 `INVALID_CONTEXT` 并降级为逐句窗口，避免把单句窗口误当成整稿总时长约束。

## 诊断错误码

| 错误码 | 场景 | 处理 |
| --- | --- | --- |
| `EMPTY_TEXT` | 输入为空或没有可朗读内容 | 输出空标注并继续生成诊断文件 |
| `DICTIONARY_INVALID` | 词典文件不可读或顶层格式错误 | 命令行以非零码退出 |
| `DICT_PHONEME_MISSING` | 汉字或音节缺少高置信音素 | 使用回退音素，标记低置信并继续 |
| `PHONEME_FALLBACK` | 使用了声韵母拆分或部件近似 | 记录来源并继续 |
| `PHRASE_BOUNDARY_AMBIGUITY` | 叶短语重叠或漏盖音节 | 记录错误且不静默丢弃音节 |
| `INVALID_WINDOW` | 下界大于上界 | 交换上下界并记录错误 |
| `WINDOW_UNREACHABLE` | 窗口与可达时长范围无交集 | 贴靠最近可达边界并继续 |
| `DURATION_CLOSURE_EXCEEDED` | 短语闭合、负时长或时间轴校验失败 | 保留输出并记录错误 |
| `INCREMENTAL_FULL_MISMATCH` | 增量与全量结果不一致 | 记录差异，建议回退全量 |
| `INCREMENTAL_SCOPE_FALLBACK` | 文档级窗口不适合局部增量 | 自动整稿重算 |
| `INTERNAL_SENTENCE_ERROR` | 单句内部异常 | 跳过该句输出，其余句子继续 |

## Python API

```python
from pathlib import Path

from ferry_prosody import (
    PhonemeDictionary,
    compare_predictions,
    load_context,
    predict_document,
    write_outputs,
)

dictionary = PhonemeDictionary.load("data/syllable_phonemes.json").dictionary
context = load_context("data/context.json")
text = Path("data/ferry_broadcast.txt").read_text(encoding="utf-8")

first = predict_document(text, dictionary, context)
revised = text.replace("18:10", "18:25")
incremental = predict_document(
    revised,
    dictionary,
    context,
    previous=first,
    verify_full=True,
)
full = predict_document(revised, dictionary, context)
assert compare_predictions(incremental, full)[0]
write_outputs(incremental, "out/incremental")
```

## 验收样例

`data/ferry_broadcast.txt` 含 4 句、109 个音节。示例上下文下：

- 同时出现 `陈述`、`警示`、`时间列举`、`登船指示` 四类短语。
- `因潮位上涨暂停靠泊` 生成警示父短语及 `因潮位上涨`、`暂停靠泊` 两个次级叶短语。
- `S001`、`S004` 触发压缩，`S003` 触发优先级拉伸，`S002` 无需调整；四句总时长均落入各自窗口。
- 延误与正常上下文的总时长不同，逐音节差异只出现在警示和时间短语。
- 修改第三句后，增量报告只重算 `S003`，`S001`、`S002`、`S004` 沿用，并与关闭增量后的全量预测逐句逐音素一致。
