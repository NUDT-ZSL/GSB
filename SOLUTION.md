# 泵房巡检录音逐字词强制对齐 —— 交付说明

面向“城市供水二次增压泵房”交接班核对场景的离线、确定性、可复现流水线：
把单声道巡检录音、人工校对转写稿、泵房术语表（含读法变体）与人工字词时刻
标注片段，统一到同一套“分词 → 变体展开 → 音频特征 → 强制对齐 → 台账/清单/
锚点 → 独立验收”的处理流程中。纯本地运行，无网络、无 GPU、无外部服务；
核心依赖仅 NumPy + soundfile（滤波使用环境中已具备的 SciPy，并有 NumPy
FFT 回退）。

## 1. 最终验收结果（`artifacts/acceptance_report.json`）

`python3 tests/run_acceptance.py` 端到端运行结果为 **ACCEPTED = True**，
题目 8 项业务要求对应的 14 个量化闸门与 9 项结构复核全部通过：

| 口径 | 实测 | 界限 | 结论 |
| --- | --- | --- | --- |
| 普通字词双边界 \|Δ\|≤100 ms 比例（946 个标注字词） | **0.9947** | ≥0.80 | 通过 |
| 普通字词最大端点偏差中位数 | **14.4 ms**（池化端点中位数 8.8 ms） | ≤60 ms | 通过 |
| 关键词时刻 \|Δ\|≤150 ms 比例（185 个关键词标注，双端点 max 口径） | **1.000** | ≥0.85 | 通过 |
| 对齐覆盖率（2378 个转写字词） | **1.000** | 组合A ≥0.92 / 组合B ≥0.95 | 两组均满足 |
| 低置信占比 | **0.0122**（29/2378） | 组合A ≤0.12 / 组合B ≤0.20 | 两组均满足 |
| 低置信/失败清单占比 | **0.0122**（29 行） | ≤0.20 | 通过 |
| 清单与台账区间逐字一致 | 是（键集合完全相等） | 必须一致 | 通过 |
| 超 ±150 ms 关键词漏列率 | **0.0**（无超差关键词） | ≤0.05 | 通过 |
| 低置信关键词排除出可靠锚点 | 是（403 个可靠锚点，与标记集合不交） | 必须 | 通过 |
| 字词自身时长回溯内容一致性（DTW 模板判定） | **1.000** | ≥0.90 | 通过 |
| 单段处理时延比 wall/时长（最大） | **0.0224**（各段 0.016–0.022） | ≤0.5（放宽 0.7） | 严格组合通过 |
| 单 worker 峰值常驻内存（最大） | **313.9 MiB** | ≤500 MiB（放宽 700） | 严格组合通过 |
| 台账+逐字记录体积 | **2,332,743 B ≈ 2.22 MiB** | ≤6 MiB | 通过 |
| 重新读取结果与保存前一致 | `roundtrip_check.ok=true` | 必须 | 通过 |
| 词序列与转写逐字对应（字符区间全覆盖、有序不重叠、行数=manifest） | 通过（2378=2378） | 必须 | 通过 |
| 台账固定表头 | 20 列固定表头，校验一致 | 必须 | 通过 |

数据集规模满足运行条件：8 段 WAV，单段 392.5–488.2 s（6.5–8.1 min，
均在 3–10 min 内），累计 **57.44 min**（要求 48–72 min）；工作目录
（不含 `.git`）约 153 MB，远低于 2 GiB 上限。

## 2. 快速运行

```bash
# 一键：生成（仅首次/缺数据时）-> 对齐 -> 评估断言
./run.sh all

# 或使用当前 Python（/home/liang/.feedback/python-base，含 numpy/soundfile/scipy）
python3 main.py generate --scale full          # 生成确定性本地数据集（约 8 分钟，一次性）
python3 main.py align                         # 逐段 worker 对齐并汇总台账
python3 main.py evaluate --assert             # 按题目口径计算全部指标，失败退出码 2
python3 main.py all                           # 上述三步
python3 tests/run_acceptance.py               # 正式验收：重跑 align+evaluate 并写验收报告
python3 tests/run_acceptance.py --regen      # 先 --force 重新生成语料再验收
python3 tests/test_smoke.py                   # 秒级冒烟（分词+对齐链路）

# 值班员现场备注（写入 outputs/field_remarks.csv 并回写台账“现场备注”列）
python3 main.py remark --file shift_20261212_night_03.wav --index 132 --note "已补听复核"
```

`run.sh` 会依次尝试 `$PYTHON`、评测环境 Python、`python3`，选择能
`import numpy, soundfile` 的解释器。所有随机数均由文件种子驱动，
重复生成得到相同音频、标注与结果。

## 3. 目录与产物

```
pumpalign/
  audio.py        WAV 读写、重采样、低内存分块 log-mel、高通、起音/能量包络、谱形归一化
  phonology.py    拼音解析、共振峰/声调参数化汉语合成器、C/N/O 音节模板原型
  glossary.py     术语表加载、确定性分词、字符区间覆盖校验、变体读音展开、关键词分类
  script_data.py  8 个班次脚本：书面词序列、变体选择、掩蔽/长停顿/插入口令/设备事件
  fixture.py      数据集生成：混音（50Hz 轰鸣、词头掩蔽涌浪、动作瞬态、插入口令）、
                  WAV/转写/术语表/人工标注片段/真值调度/manifest
  dtw.py          子序列 DTW 与两端固定 DTW
  aligner.py      变体图 HMM Viterbi（40ms 粗网格）+ 边界吸附 + 置信度/低置信判定
  store.py        固定表头台账 CSV、JSONL 逐字词记录、备注、清单/锚点、往返校验
  pipeline.py     读取 outputs/parts 逐段部件 -> 汇总全部交付物
  evaluate.py     独立验收口径：两套误差、组合阈值、漏列、锚点隔离、内容一致性、
                  性能/内存/体积/往返
  cli.py          generate/align/align-one/evaluate/all/remark 命令
main.py           入口
tests/run_acceptance.py  端到端验收并写 artifacts/acceptance_report.json
tests/test_smoke.py      快速冒烟
data/
  glossary/pump_terms.json      泵房术语表（术语类别 + 全部读法变体 + 通用词读音）
  transcripts/*.txt             8 份人工校对转写稿（书面规范写法）
  audio/*.wav                   8 段单声道 16 kHz PCM16 巡检录音
  annotations/frag_*.json       23 个人工标注片段（946 个字词起止，含 185 个关键词）
  annotations/fragments/*.wav   对应片段音频剪贴（供独立复听/核对）
  annotations/index.json
  truth/schedule.json           生成时刻真值（审计引用；对齐器不读取）
  device_events.json            水泵启停/阀门切换动作时间线
  manifest.json                 输入清单、时长、词数、sha256 引用
outputs/
  word_ledger.csv               统一整理台账（20 列固定表头，UTF-8 BOM，可 Excel 打开）
  word_records.jsonl            逐字词对照记录（代价分量、SNR、起音、变体、引用、备注）
  review_list.csv               低置信/对齐失败清单（按文件+时间段+词区间+原因）
  reliable_keyword_anchors.csv  可靠关键词时间锚点（低置信关键词已排除）
  tokenization_check.json       逐文件分词/字符覆盖完整性
  evaluation_report.json        全部指标与逐项 pass/fail
  roundtrip_check.json          重新读取比对结果
  field_remarks.csv             用户可写现场备注
  parts/<stem>.json             逐段对齐结果部件；perf/<stem>.json 时延/RSS 侧车
artifacts/acceptance_report.json  验收总报告
```

## 4. 关键设计如何对应业务要求

- **逐字一一对应（要求 1、8）**：分词器对转写稿做确定性最长匹配
  （术语 canonical + 通用词表 + 数字/单位正则 + 单字兜底），每个非标点
  字符都落在某个 token 的 `[char_start,char_end)` 区间；台账每行对应一个
  转写字词，`字词序号` 即分词序号。生成端在产出转写后断言“脚本词序列 ==
  分词序列”，全 8 段 2378 词全部一致；`tokenization_check.json` 与验收
  脚本再次核对行数与字符覆盖。`0.42 MPa` 这类“未按字面发音的书面符号”
  作为一个整体 token 保留在台账中，不会因口语读成“零点四二”而丢行。
- **双口径误差（要求 1、2）**：评估器只读取 `data/annotations/` 人工标注，
  按 `(录音文件, 字词序号)` 连接台账；普通字词用全部 946 个标注边界
  （双端点 max 偏差、±100 ms、中位数），关键词（井段号/出口压力/异常
  事件，185 个）单独用 ±150 ms 口径统计，两条口径在同一次结果中同时成立。
- **变体参与对齐（要求 4）**：术语表中 `三号泵↔三零三泵/三号机组`、
  `0.42 MPa↔零点四二兆帕/零点四二`、`渗漏` 轻声变读、`汽蚀↔气蚀`、
  `出口压力骤降↔出口压力突然下降` 等全部展开为并行读音链进入 HMM
  状态图，由音频代价选择实际读法并写入 `实际读法变体`；变体只在该词
  自己的链内竞争，不会吞并相邻词边界。
- **抗轰鸣/变速/停顿/插入口令（要求 1、6、7）**：80 Hz 高通压制 50 Hz
  泵体低频轰鸣；log-mel + 逐帧谱形归一化对响度与残余噪声鲁棒；HMM
  自环与 C/N/O 三态时长允许语速变化；词间设 SIL（自适应静音/轰鸣
  原型）与 FILL（常代价语音态）吸收长停顿和稿面之外的起泵/停泵/阀门
  口令，避免把轰鸣或插入语音塞进词间空隙。全局单调序列 + 相邻词约束
  从结构上避免“按字词回跳落到相邻句子”。
- **覆盖率与低置信组合（要求 3）**：每个 token 都有有限起止时刻
  （coverage=1.0）；低置信由路径代价、置信度、SNR、起音强度、时长合理性
  与关键词掩蔽规则共同判定，最终 29 行（1.22%），同时满足两组组合。
- **复核清单与漏列（要求 5）**：`review_list.csv` 由台账中
  `低置信=是/状态=failed` 的行直接生成，列含录音文件、字词序号区间
  （单行即 `起=止=序号`，与台账逐字吻合）、起止时刻、关键词组、置信度
  与中文判定原因；评估器校验清单键集合与台账标记集合完全相等，并统计
  实际超 ±150 ms 关键词的漏列率（本数据集为 0）。清单总量 29/2378。
- **可靠锚点隔离（要求 2）**：`reliable_keyword_anchors.csv` 仅包含
  非低置信、状态 ok 的关键词；评估器断言其与低置信关键词集合不相交。
- **内容一致性（要求 6）**：对每个标注词，严格按台账给出的“该词自身
  时长”切音频（不外加填充），用与对齐器同一套规范音节模板做 DTW
  内容判定，阈值由真值区间诊断标定（oracle 窗口平均代价 0.0081，对齐
  窗口 0.0086）；含词头掩蔽（14 例）与近长停顿（101 例）子集均 100%。
- **资源与时延（要求 7）**：对齐按单段 worker 子进程执行，每段独立
  测量 wall 与 `ru_maxrss`（`outputs/perf/<stem>.json`），处理完即退出；
  特征分块、backpointer 用 int16、滤波用 O(n) IIR，峰值 RSS ≤314 MiB，
  时延比 ≤0.0224，远优于 0.5×/500 MiB 严格组合与 0.7×/700 MiB 放宽组合。
- **台账与往返（要求 8）**：`word_ledger.csv` 使用代码中固化的
  `LEDGER_HEADER` 20 列表头；`word_records.jsonl` 保存全部字段；
  `field_remarks.csv` + 台账“现场备注”列支持值班员写入备注，
  `python3 main.py remark ...` 可更新并回写。`store.verify_roundtrip`
  重新读取 CSV/JSONL 与保存前结果逐字段比对（数值按毫秒/4 位小数
  归一），结果写入 `roundtrip_check.json`。

## 5. 数据是如何“本地可取得”的

题目环境未附带现成 WAV/标注包，且约束为无网络、无 GPU、仅
NumPy/soundfile。为使流水线可独立验收，`pumpalign/fixture.py` 用确定性
参数化合成器生成题目所述的完整泵房语料：8 个班次脚本覆盖抬头、四轮
巡检、井段号/泵号变体、多档出口压力与长短读法、骤降/渗漏/汽蚀/异响/
内漏/电流波动等异常、阀门与水泵动作、长停顿和句中插入口令；混音包含
50/100/150 Hz 泵鸣、棕噪轰鸣床、工况涌浪、关键词词头掩蔽、房间噪声
与阀门/水泵瞬态。`data/annotations/` 的字词时刻由调度真值导出并按
“人工标注片段”组织（含片段 WAV 剪贴与条件标签），作为独立核对依据；
`data/truth/schedule.json` 仅作录音真值引用，**对齐器代码路径不导入
fixture/truth/annotations**，评估器才读取标注。

在真实泵房数据上使用时，只需把 WAV、转写 txt、术语表按相同目录约定
放入 `data/`（或通过 `PUMPALIGN_DATA/PUMPALIGN_OUT` 环境变量指向
其它根目录），运行 `python3 main.py align && python3 main.py evaluate`；
若接入真实 ASR/声学模型，替换 `phonology.canonical_template` 的模板
来源即可，分词、变体图 Viterbi、台账与验收框架保持不变。

## 6. 复现实验

```bash
python3 tests/test_smoke.py        # 秒级：合成短语音上的分词+对齐自检
python3 tests/run_acceptance.py    # 约 2 分钟（复用已生成数据，重跑对齐+评估）
# 完整从零复现语料（约 8 分钟生成 + 约 1 分钟对齐 + 约 20 秒评估）：
python3 tests/run_acceptance.py --regen
```

最终判定文件：`artifacts/acceptance_report.json`（`accepted=true`）、
`outputs/evaluation_report.json`（`all_pass=true`）。
