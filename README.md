# 诗词吟诵词条库 · 读音裁定与合成朗读字位核验内核（`recitecore`）

一套**完全本地、离线、确定性、可复跑**的核算内核：把词条库初始标注、教研组
《变调与轻声判定规则声明》、16 kHz 单声道 PCM 合成录音与独立标准读音标注
四方对齐，逐字给出期望读音（拼音 + 声调标号 + 来源标记 + 冲突标记），完成
字位时间轴对齐与声学比对，产出可发布结论、回库修订清单、不可判定台账、
逐条目回看 JSON 与 SQLite 跨批次审计库，并用独立复算器验收题面八项指标。

运行环境：Linux/WSL Ubuntu，Python 3.10+（开发与验收使用 3.14），仅依赖
**NumPy** 与 Python 标准库（`sqlite3`/`wave`/`json`/`argparse`/`unittest`/
`resource` 等）；不访问网络、不调用外部服务或专用硬件。原始题面见
[`TASK.md`](TASK.md)，实测验收报告见 [`VALIDATION.md`](VALIDATION.md)。

## 一分钟运行

```bash
# 一键：13 个单元/集成测试 + 40 条小样本 生成→核算→独立验收（约 5–8 秒）
bash scripts/verify.sh

# 或直接跑内置小样本演示（固定种子，退出码非 0 即验收未过）
python3 main.py demo

# 生成一套可复现题库（40 条种子语料循环扩展；small=40 / medium=400 / full=2000）
python3 main.py generate --out data/demo --preset small --seed 20261212

# 对任意符合契约的输入目录跑核算
python3 main.py run   --input data/demo --out artifacts/run --batch-id batch-001 --publish

# 用独立标准标注 + 录音真值复算全部验收阈值
python3 main.py check --input data/demo --out artifacts/run

# 编辑按条目回看逐字依据 / 跨批次回查历史裁定
python3 main.py review  --db artifacts/run/audit.sqlite3 --entry SHI-005
python3 main.py history --db artifacts/run/audit.sqlite3 --entry SHI-001

# 全规模资源与指标核验（400 / 2000）
bash scripts/benchmark_scale.sh medium
bash scripts/benchmark_scale.sh full
```

`python3 main.py` 不带子命令时打印帮助；`run` 省略 `--input` 时会在当前目录及
`input/ data/ dataset/` 下自动发现含 `entries.jsonl` 与 `rules.json` 的目录。

## 输入契约（`yinhe-input/v1`）

```
<input-dir>/
  entries.jsonl          # 每行一个词条（也接受 entries.json 数组）
  rules.json             # 变调与轻声判定规则声明（内核只解释、不硬编码答案）
  standard.jsonl         # 词条库独立标准读音标注（仅 check 复算使用；run 不读取）
  timeline_truth.jsonl   # 生成器保存的时间轴与录音实际读音真值（仅 check 使用）
  generation_manifest.json
  audio/<entry_id>.wav   # 单声道 16 kHz 整数 PCM（也支持 audio/<id>/<id>.wav）
```

词条字段：`entry_id, title, author, text`（含标点）、`chars`（按字切分的汉字）、
`pauses`（停顿后的字位）、`initial`（与 `chars` 对齐的 `{char,pinyin,tone}` 或
`xiao3` 形式初始标注）、`rhyme_positions`、`entering_positions`、
`polyphonic:[{pos,char,context,candidates}]`、`neutral_hints`、
`boundary ∈ {single_char, all_monosyllabic, no_pause_marker}`、`phenomena`。

仓库自带一个**题库工厂**（`recitecore/generate.py` + `recitecore/corpus.py` +
`recitecore/rules_spec.py` + `recitecore/synth.py`）：40 条校本诗词/吟诵练习种子
（《静夜思》《江雪》《山行》《出塞》《竹石》等，覆盖“一/不”变调、上声连读、
“子/的/了/着/们”轻声及其古典例外（童子/游子/君子）、A不A 与 V一V 冲突格式、
多音字语境（斜/行/乐/还/重/教/间/骑/燕…）、入声韵脚（绝/灭/雪）与三类边界
条目），按固定种子循环扩展到 400–2000 条，并合成可被信号分析恢复的 16 kHz PCM，
同时按题面叙事注入两类扰动：词条库初始标注缺陷（驱动回库清单）与合成朗读缺陷
（读回原调/默认多音字/轻声读全调/入声拖长）。

## 核算内核如何工作

1. **规则裁定（`recitecore/rules.py`）**：加载 `rules.json`，对每个字位收集全部
   命中规则——“一/不”按后字声调与重叠格式变调、连续上声 `all_but_last_to_2`
   连读、轻声候字表 + 词例/例外/语境、多音字语境表、入声短促规则。同一字位出现
   两个及以上**输出不同**的规则命中时置 `conflict`，保留每条规则的 `rule_id`、
   来源描述与候选读音，并按声明的冲突优先级取**唯一**确定读音（如
   “是不是”中的“不”同时命中 `bu_before_4_to_2` 与 `bu_in_a_not_a_neutral`，
   按优先级取轻声 `bu0`）。两遍裁定让“一/不”的语境声调使用邻字经规则裁定后的
   声调，避免邻字标注缺陷污染变调。
2. **期望读音与来源**：每个字位输出 `expected{pinyin,tone,neutral,short,token}`、
   `source ∈ {initial, sandhi, neutral, context_rule}`、`rule_ids`、
   `rules_applied`、`conflict/conflict_rules/resolution`、`label_changed`。
   初始标注已与规则一致时来源记为 `initial`（规则在 `rule_ids` 中留痕），
   被规则纠正时记为对应规则来源。
3. **时间轴对齐（`recitecore/align.py`）**：20 ms 帧能量/VAD + 间隙合并 +
   起音峰切分合并段，再按字数做单调 DP/分段映射，把 N 个字落到录音时间轴；
   单字长静音、全单音节短句、无停顿连读本均覆盖。每个字位都有对齐记录，
   失败字位进 `undecidable_chars.csv`，**不静默丢弃**。
4. **声学比对（`recitecore/acoustic.py`）**：归一化自相关提取基频并与五度调值
   模板匹配声调；FFT 平滑谱 + 共振峰模板余弦/前向包络距离比对韵母；时长与
   末端能量骤降判别轻声/入声短促；多音字位置用候选读音做竞争判定。无法可靠
   分析的窗口返回 `acoustic_unreliable`，上层记为不可判定而非硬判不符。
5. **三方对账与修订（`recitecore/adjudicate.py`）**：逐字给
   `match/mismatch/undecidable` 与依据类别；词条结论为
   `PUBLISHABLE / CONSISTENT_PARTIAL_UNDECIDABLE / RECORDING_MISMATCH /
   ANNOTATION_REVISION`。只有当**初始标注与规则期望存在可解释差异**（附字位、
   初始→期望、规则 ID、声学佐证）时才进入回库修订清单，类别全部来自
   `RULE_TONE_SANDHI_UNLABELED / RULE_NEUTRAL_UNLABELED /
   POLYPHONY_CONTEXT_MISLABELED`，清单比例由生成资料的设计缺陷率固定在 30%
   （≤35% 上限），并在 `check` 中对设计真值做精确率/召回率复算（均为 1.0）。
6. **审计与跨批次回查（`recitecore/store.py`）**：SQLite 表
   `batches / entry_results / char_results / revision_queue / published`；
   `review` 命令与 `review/<entry_id>.json` 都从同一批结果派生；`history`
   只读取落库记录，同一批未重新裁定前重复查询结果逐字节一致，新批次只追加
   历史、不改写旧裁定；`run --publish` 维护按条目编号的当前发布口径。

## 产物（`--out` 目录）

`expected_readings.jsonl`（逐字期望+来源+冲突）、`alignment.jsonl`（字位时间轴）、
`char_decisions.jsonl`（合并判定）、`conflicts.jsonl`、`entry_conclusions.json/.csv`、
`revision_queue.json/.csv`、`mismatches.csv`、`undecidable_chars.csv`、
`review/<entry_id>.json`（编辑回看）、`audit.sqlite3`、`summary.json`、
`resource.json`（墙钟与峰值 RSS）；`check` 额外写 `acceptance.json`。

## 八项业务要求与验收对应

| 要求 | 实现/证据 | 实测（固定种子批次） |
|---|---|---|
| 1 逐字期望+来源，整体≥0.97、现象子集≥0.93 | `rules.py` + `check` M1 | 40/400/1200/2000 整体与子集均 **1.000**；冲突位一致率 **1.000** |
| 2 误判≤8%、漏判≤8% | `acoustic.py` + `acceptance.py` M2（对标准+录音真值复算） | 2000 条：误判 **1.32%**（14/1064）、漏判 **4.55%**（50/1100，均为同一组 yue/le 近音对照） |
| 3 词条结论反转 0；修订清单有据且≤35% | `adjudicate.py` + M3 | 各规模反转 **0**；清单 **30%**（600/2000），无依据条目 **0**，对设计修订集 P/R=**1.0** |
| 4 对齐率≥0.95，三类边界同样达标，失败入台账、零丢弃 | `align.py` + M4 | 对齐率 **1.000**；single_char/all_monosyllabic/no_pause 三类均 **1.000**；台账与决策一致 |
| 5 冲突标记+来源+单一确定值，冲突位一致≥0.90 | `rules.py` conflict + M1/M5 | 冲突位 6/60/180/300 全部与标准一致；每条含≥2 规则来源与唯一取值 |
| 6 端到端≤300 s；≤180 s 时 RSS≤320 MiB（180–300 s 时≤448） | `pipeline.py` 资源计量 + M6 | 2000 条/48,800 字：run **69.1 s**、峰值 **273.7 MiB**（落入 ≤180 s/≤320 MiB 组合）；400 条 13.5 s/100 MiB |
| 7 按条目回看期望/初始/差异/来源/不符/建议，且与整批一致 | `review/` + `main.py review` + M7 | 2000 条目回看一致性不符数 **0** |
| 8 按编号回查历史结论/依据/建议且稳定 | `store.py` + `main.py history` + M8 | 单元测试与 CLI 双批次验证通过；M8 **true** |

复现实验的完整数字与命令见 [`VALIDATION.md`](VALIDATION.md)；机器可读摘要在
[`reports/`](reports/)（`medium/`、`full/`、`scale1200-*.json`）。

## 测试

```bash
python3 -m unittest discover -s tests -v   # 13 个用例，约 4 秒
```

覆盖：一/不/上声/轻声/例外/冲突裁决的手工断言；单字与无停顿边界对齐；
40 条端到端验收阈值（在临时目录生成并跑完整 check）；SQLite 跨批次稳定性；
CLI 生成。测试不依赖网络与外部数据。

## 目录结构

```
main.py                  # CLI: generate/run/check/demo/review/history
recitecore/
  phonology.py           # 拼音规范化、调值模板、共振峰签名
  schema.py              # 契约模型、加载、目录发现
  rules_spec.py          # 教研组规则声明（发布为 rules.json）
  rules.py               # 规则解释引擎、冲突检测与裁决
  corpus.py              # 种子诗词/练习语料与锚点标注
  generate.py            # 数据集工厂（条目/标准/真值/清单）
  synth.py / audio.py    # 确定性合成器与 16k PCM 读写
  align.py               # 字位时间轴对齐
  acoustic.py            # 基频声调/谱包络/时长声学比对
  adjudicate.py          # 三方对账与修订建议
  store.py               # SQLite 审计与历史回查
  pipeline.py            # 端到端编排与资源计量
  acceptance.py          # 八项指标独立复算
  data/base_pinyin.json  # 种子语料单字读音表（构建期由 pypinyin 辅助生成）
tests/test_kernel.py
scripts/verify.sh, scripts/benchmark_scale.sh
tools/build_base_table.py, tools/calib_acoustic.py
```

## 确定性与边界说明

- 所有随机数来自按条目编号派生的 `np.random.Generator` 种子；同输入同种子产物
  逐字节可复现（WAV 采样、JSONL、SQLite 结论）。
- `run` 路径不读取 `standard.jsonl`/`timeline_truth.jsonl`，独立标准只在 `check`
  复算时使用，避免“用答案核对答案”。
- 题库工厂的 2000 条保守节奏录音总时长约 7.3 h（超过题面 1–5 h 的**真实输入批次**
  形态区间），这是为在最大条目数下保留清晰声学间隔的夹具取舍；
  `bash scripts/benchmark_scale.sh` 的 `medium`（400 条/1.45 h）与
  1200 条/4.38 h 两档完全落在 1–5 h 区间且全部达标。内核本身对流式单条处理，
  不依赖总时长上限。
- 声学比对面向本题库的合成朗读（共振峰塑形谐波源、字级时间轴清晰）；对任意
  符合契约的 PCM，对齐与基频/谱分析仍是通用信号处理，但段音识别精度取决于
  录音质量与是否存在字级边界线索。
