# 法律援助多信道咨询录音复核工具（legal-aid-review）

一套**本机离线运行、仅依赖 NumPy** 的处理工具，面向法律援助资料管理员的两类工作：

1. **声纹身份核验与工单合并**：对电话窄带（`phone_narrowband`）、桌面麦克风
   （`desktop_mic`）、压缩网络（`network_compressed`）三类信道的匿名咨询录音做
   分帧特征、信道分组倒谱均值归一化（CMN）、固定维池化声纹嵌入与余弦相似度矩阵，
   按声明阈值给出**接受 / 需人工复核 / 拒绝**三档判定，并与不做信道补偿的简化
   参考打分器做排序相关性与判定不一致对照。
2. **逐音素偏误核查**：用发音词典把目标文本展开为音素序列，在 VAD 有效语音段内
   做允许停顿/插入的 Viterbi/分段动态规划强制对齐，输出每个音素的帧与采样点边界；
   对照标准发音模板计算音素后验与偏差，识别**替换 / 遗漏 / 含混**三类偏误并给出
   置信度；对电话信道中受高频衰减影响的爆破音（`b p d t g k`）按信道权重
   下调判定，避免把信道损失误判为发音错误。

样本构造器按固定种子生成整批合成咨询录音与标注（说话人标签、逐音素起止采样点、
信道清单、注入偏误真值），同一配置重复运行**逐字节一致**，作为后续核验的唯一输入。

## 目录结构

```
legal_aid_review/
├── config/batch_config.json        # 声明参数：采样率/帧长/帧移、信道、说话人、阈值、录音计划
├── data/batch_v1/                  # 固定输入批次（构造器产物，含 SHA256SUMS.json）
│   ├── batch_manifest.json         # 批次清单 + 词典快照 + 全部录音元数据
│   ├── audio/<rec_id>.wav         # 16kHz 16-bit 单声道 WAV，WAV meta chunk 内嵌标签与音素网格
│   └── annotations/<rec_id>.json   # 逐录音标注：音素网格、停顿、注入偏误真值
├── output/report/                  # 管理员裁决报告与全部 CSV/JSON 产物
├── src/legal_aid_review/
│   ├── dictionary.py               # 受控发音词典（拼音音素集）与文本展开
│   ├── wavio.py                    # 确定性 WAV 读写 + 内嵌 meta chunk
│   ├── phoneme_model.py            # 参数化标准音素声学模型（合成器 + 标准模板库）
│   ├── channels.py                 # 三类信道仿真（窄带/桌面麦/压缩网络）
│   ├── sample_builder.py           # 固定种子样本构造器与批次写出
│   ├── vad.py                      # 能量 VAD 与语音段合并
│   ├── features.py                 # 分帧、MFCC、质心/滚降/ZCR、信道组 CMN
│   ├── embeddings.py              # 固定维池化 + L2 嵌入 + 余弦矩阵 + 三档判定
│   ├── reference_scorer.py         # 独立的无补偿简化余弦参考打分器 + Spearman
│   ├── aligner.py                  # 分段 Viterbi 强制对齐（时长先验、停顿/插入间隙）
│   ├── canonical.py                # 标准模型生成的同文本规范发音参考
│   ├── phoneme_check.py           # 音素后验、三类偏误识别、爆破音信道加权/保护记录
│   ├── validate.py                 # 整批输入校验（缺参考/数量不符/未知信道 → 整批拒绝）
│   ├── pipeline.py                 # 端到端编排与报告数据聚合
│   ├── report.py                   # Markdown/JSON/CSV 报告与筛选
│   ├── acceptance.py               # 31 项验收检查（含异常夹具）
│   └── cli.py                     # 命令行入口 generate/run/query/accept
├── tests/test_core.py              # 纯函数单元测试
├── scripts/run_all.sh              # 一键复现（生成→核验→单测→验收）
└── .venv/                          # 项目虚拟环境（已安装 numpy，可重建）
```

## 环境准备

需要 Python ≥ 3.10 与 NumPy（开发环境为 Python 3.14 + NumPy 2.5.5）。
已在项目内创建 `.venv` 并安装 NumPy；如需重建：

```bash
cd legal_aid_review
python3 -m venv .venv          # 若 ensurepip 缺失，可用: uv venv .venv --python $(which python3)
.venv/bin/pip install -r requirements.txt
# 或: uv pip install --python .venv/bin/python numpy>=2.0
```

所有命令均通过 `PYTHONPATH=src` 运行，无需安装包：

```bash
export PYTHONPATH="$PWD/src"
.venv/bin/python -m legal_aid_review.cli --help
```

## 一键复现

```bash
bash scripts/run_all.sh
```

该脚本会：重写 `config/batch_config.json` → 重新生成 `data/batch_v1` →
运行完整核验并写出 `output/report/` → 运行单元测试 → 运行 31 项验收检查。

## 分步使用

```bash
# 1) 构造固定批次（给定声明配置；同配置重复运行逐字节一致）
.venv/bin/python -m legal_aid_review.cli generate \
  --config config/batch_config.json --out data/batch_v1

# 2) 校验 + 全流程核验，产出报告
.venv/bin/python -m legal_aid_review.cli run \
  --batch data/batch_v1 --out output/report

# 3) 按咨询人/信道筛选“需人工复核”条目
.venv/bin/python -m legal_aid_review.cli query \
  --report output/report/report.json --review-only --speaker C02
.venv/bin/python -m legal_aid_review.cli query \
  --report output/report/report.json --review-only --channel phone_narrowband --format csv
.venv/bin/python -m legal_aid_review.cli query --report output/report/report.json \
  --scope pair --review-only --speaker C03

# 4) 验收（对照内嵌标签与异常夹具）
.venv/bin/python -m legal_aid_review.cli accept --batch data/batch_v1

# 单元测试
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

## 声明参数与固定批次

`config/batch_config.json` 声明：采样率 `16000 Hz`、帧长 `400` 样本（25 ms）、
帧移 `160` 样本（10 ms）、13 阶 MFCC / 40 个 Mel 滤波器；三类信道及其
爆破音权重（电话窄带 `plosive_weight=0.35`，其余为 1.0）；4 位候选咨询人
`C01–C04`（基频/声道长度/频谱倾斜/语速各异，`C02/C04` 为音色相近对）；
三档阈值（矩阵 `accept_cos=0.70`、`review_cos=0.40`；候选人核验
`candidate_accept_cos=0.55` 且要求裕度 `candidate_margin_min=0.05`）；
固定种子 `20261204`。

批次含 4 段参考录音（每位咨询人一段桌面麦注册音）与 12 段待办录音
（4 人 × 3 信道），其中 11 段注入了 11 个偏误音素（6 替换、2 遗漏、3 含混），
另有 1 段干净电话录音作为爆破音信道陷阱对照。每段 WAV 的 `meta` chunk 内嵌
`speaker_id/channel/text` 与完整 `phoneme_grid`；同名 JSON 标注含逐音素
起止采样点与 `ground_truth_errors`（仅验收使用，分析器不读取真值）。

## 方法与业务要求对应

| 业务要求 | 实现模块 | 关键产物 |
| --- | --- | --- |
| 1. 固定种子多信道构造器、标签/边界/信道清单、逐字节复现 | `sample_builder.py` `phoneme_model.py` `channels.py` `wavio.py` | `data/batch_v1/`、`SHA256SUMS.json` |
| 2. 分帧 MFCC＋质心/滚降/ZCR，按信道组 CMN，记录补偿前后同人跨信道得分 | `features.py` `pipeline.py` | `report.json: cmn_before_after_cross_channel`、三套矩阵 CSV |
| 3. 固定维池化嵌入＋L2＋两两余弦矩阵＋三档判定（含分值/阈值） | `embeddings.py` `pipeline.py` | `similarity_matrix_main_cmn.csv`、`pair_decisions.csv` |
| 4. 词典展开音素＋VAD 语音段内强制对齐（停顿/插入），输出帧/采样点边界，失败可定位 | `dictionary.py` `vad.py` `aligner.py` | `phone_scores.csv`、`alignment_errors` |
| 5. 模板后验＋替换/遗漏/含混识别＋置信度＋电话爆破音降权 | `phoneme_model.py` `canonical.py` `phoneme_check.py` | `phoneme_findings.csv`、`channel_guards.csv` |
| 6. 独立无补偿简化余弦参考打分＋Spearman 排序相关＋判定不一致清单 | `reference_scorer.py` `pipeline.py` | `ranking_comparison`、`reference_disagreements` |
| 7. 缺参考/标注数量不符/未知信道整批拒绝并定位 | `validate.py` | `BatchValidationError.issues`（CLI 退出码 3，写 `validation_rejection.json`） |
| 8. 汇总裁决报告，按录音标识排序，按咨询人/信道筛选复核条目 | `report.py` `cli.py` | `report.md`、`report.json`、`review_items.csv`、`query` |
| 验收 | `acceptance.py` `tests/` | 31/31 检查通过 |

## 本次固定批次的核验结果（摘要）

- 构造器两次运行 33 个文件哈希完全一致；规范配置可复现 `data/batch_v1` 全部哈希。
- 强制对齐 462 个音素：98.7% 的起止边界在内嵌标注 ±3 帧（30 ms）内，平均漂移约 1.0 帧。
- 11/11 个注入偏误按音素序号定位且**类型全部判对**；37 条候选偏误清单（含若干需人工
  复核的候选），9 个电话信道爆破音全部被信道权重抑制（调整后置信度约 0.28–0.35），
  无一条爆破音被记为发音错误。
- 身份核验：12 段待办中 7 段高置信接受且与登记咨询人一致，5 段进入人工复核
  （含 `Q-C02-net`/`Q-C03-net` 两个近 tie/音色相近案例、`Q-C03-desk` 低分跨文本案例），
  无一把真实同人硬判为拒绝；候选 top-1 正确 10/12（另 2 个为小裕度 tie，已转复核）。
- 补偿排序改善：同一咨询人跨信道对的平均百分位排名由无 CMN 的 `0.448` 提升到
  补偿后的 `0.779`；得分与“同人跨信道”标签的 Spearman 由 `-0.087` 提升到 `+0.425`；
  独立参考打分与主流程在 120 对录音上的判定不一致 83 对（见报告清单）。
- 异常输入：缺失 `REF-C03`、删除标注/增加音频、未知信道 `phone_unknown_modem` 三类
  夹具均被整批拒绝并给出录音/候选人定位；静音录音返回 `ALIGN_NO_SPEECH` 可定位错误。

> 说明：本项目的录音与“标准发音模板”均由内置参数化声学模型按固定种子合成，
> 用于在离线、可复核的条件下验证整套流程与判据；算法（MFCC/CMN/DP 对齐/后验/
> 余弦打分/Spearman/校验）均为通用 NumPy 实现，可替换为真实录音与真实声学模型。
