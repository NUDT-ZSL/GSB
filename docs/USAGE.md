# 地形沙盘说明依存审校工具

本地运行的中文地形说明句法一致性审校工具。仅依赖本机 Python 3 与 NumPy，
所有输入（稿件、人工标注样本、术语表）均来自本地文件，不访问任何外部服务。

## 目录结构

```
terrain_proof/
  preprocess.py           # 切句、正向最大匹配分词、词性标注、逐字偏移
  parser.py               # NumPy 打分矩阵 + 贪心解码的依存分析、树形打印、根自洽校验
  glossary.py             # 地形类型/关系词/标准事实术语表加载与校验
  extraction.py           # 依据依存路径抽取主-关系-宾三元组、关系词缺失检测
  rules.py                # R01-R04 规则引擎、扣分与逐句/整篇评分
  independent_checker.py  # 独立规则校验（只消费句法树+术语表）与分歧比对
  evaluation.py           # 标注样本加载、词性/UAS/LAS、三元组 P/R/F1
  storage.py              # 按稿件标识持久化、内容哈希、历史版本
  pipeline.py             # 主流水线与报告组装
  cli.py                  # review/check/evaluate/view 命令行入口
data/
  glossary.json           # 地形类型、关系词、标准事实术语表
  annotated_samples.json  # 人工标注依存样本（head 为 1 基索引，0 为根）
  sample_manuscript.txt   # 沙盘说明示例稿件
tests/acceptance.py       # 端到端验收脚本
```

## 安装

```bash
python3 -m pip install -r requirements.txt
```

## 命令行用法

完整审校（持久化报告并打印可读结果）：

```bash
python3 -m terrain_proof review \
  --text data/sample_manuscript.txt \
  --glossary data/glossary.json \
  --samples data/annotated_samples.json \
  --manuscript-id ms01
```

独立规则校验（只消费句法树与术语表，输出与主流程的告警分歧，零分歧退出码 0）：

```bash
python3 -m terrain_proof check \
  --text data/sample_manuscript.txt \
  --glossary data/glossary.json
```

基于人工标注样本计算标记准确率与三元组指标：

```bash
python3 -m terrain_proof evaluate \
  --samples data/annotated_samples.json \
  --glossary data/glossary.json
```

按稿件回看报告与历史版本：

```bash
python3 -m terrain_proof view --manuscript-id ms01
python3 -m terrain_proof view --manuscript-id ms01 --versions
```

## 规则编号

| 编号 | 规则 | 扣分 | 判定依据 |
| --- | --- | --- | --- |
| R01 | 主客体颠倒 | 15 | 三元组主宾与术语表 `canonical_facts` 方向相反 |
| R02 | 关系词缺失 | 15 | 句中 >=2 个地形词但无任何 REL/DIR 关系谓词 |
| R03 | 关系方向冲突 | 15 | 有向关系（`subject_to_object`）的顺序与标准事实冲突 |
| R04 | 关系词术语冲突 | 15 | 关系谓词或方位词未在术语表登记，或登记用法冲突 |

单句满分 100，每条告警扣 15 分、下限 0；整篇得分为各句平均分。

## 报告可回溯字段

每个词同时带句内偏移 `start/end` 与文档偏移 `doc_start/doc_end`，与原文逐字对齐；
每个三元组记录 `dependency_path`、`support_tokens` 与对应字符 `spans`；
每条告警携带规则编号、扣分理由、原句、三元组与依存路径，可从告警直接定位原文。

## 持久化与版本

报告写入 `reports_store/<稿件标识>/latest.json`，并以稿件内容 SHA-256 识别变化：
内容不变重复提交标记 `unchanged`；内容变化时旧版本归档到 `history/v<n>.json`，
新版本号递增，历史版本完整保留。

## 容错行为

人工标注样本缺失或单个样本格式不符时，错误进入报告 `evaluation.load_errors`，
有效样本继续参与评估，整体审校不中断；术语表不可用时返回 `status=failed`
并给出明确原因（退出码 2），避免静默产出空结果。

## 验收

```bash
python3 tests/acceptance.py
```

覆盖：依存标记词性/UAS/LAS 准确率、三元组精确率/召回率、三类句法案例的告警与评分、
独立校验分歧（含模拟依存分析错误）、字符偏移对齐、报告确定性、版本化与容错。
