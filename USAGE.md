# 珠宝缺陷候选复检与偏好配对组件 · 使用说明

本机、确定性、无外部服务。核心依赖仅 `NumPy`，PNG 编解码、IoU、连通域、规则引擎、统计与报告均使用 Python 标准库加 NumPy 实现。

## 1. 环境准备

```bash
bash setup.sh
python3 --version
```

`setup.sh` 会检查 Python3 与 NumPy，缺失时按 `requirements.txt` 安装（开发验证环境为 Python 3.14 + NumPy 2.5）。

## 2. 一键运行

```bash
./run.sh run --strict
```

等价于 `python3 -m jewelry_review run --strict`。`run` 依次完成：读取 `config/jewelry_review.json`（固定种子、样本场景、路径、检测/分组/规则/配对/评估参数）；合成 12 张宝石表面与切面图像并落盘内嵌真值与预标注参考；候选提取；IoU 分组与类别矛盾标记；逐候选逐规则矩阵；接受/拒绝裁决与证据；同组偏好配对与不可配对标记；内嵌真值核对；统计与报告；固定种子双跑一致性；人工构造夹具验收。

`--strict` 在一致性、夹具、GT 核对任一未通过时以退出码 2 结束。

## 3. 其他命令

- `./run.sh generate`：只生成合成图像、真值与预标注参考。
- `./run.sh repro`：只做固定种子双跑一致性核对，不一致退出码 1。
- `./run.sh fixture`：只跑人工构造矛盾组的择优配对验收。
- `python3 tests/run_checks.py`：44 项验收检查（几何已知值、合成确定性、夹具、全流程不变量、GT 核对、双跑一致性）。

## 4. 目录与产物

- `config/jewelry_review.json`：唯一配置入口。
- `jewelry_review/`：组件包（synthesis/pngio/detect/geometry/grouping/rules/adjudicate/pairing/evaluation/stats/report/reproducibility/acceptance_fixture/pipeline/cli）。
- `tests/fixtures/contradiction_groups.json`：人工构造类别矛盾与框位部分重叠候选组。
- `data/images|ground_truth|reference/`：运行生成的图像（PNG `tEXt` 块 `defect_truth` 内嵌真值）、真值、预标注参考。
- `outputs/candidates/`：候选 JSON/JSONL/CSV 与检测诊断。
- `outputs/groups/candidate_groups.json`：候选组、内联成员框位/置信度、pair IoU 与类别矛盾标记。
- `outputs/rules/rule_matrix.json` 与 `rule_checks.json`：逐候选逐规则通过矩阵与证据。
- `outputs/adjudication/adjudications.json`：接受/拒绝、理由编号与结构化证据。
- `outputs/dataset/`：`preference_pairs.json|jsonl|csv`、`group_rankings.json`、`unpaired_groups.json|jsonl`、`decision_records.jsonl`、`candidate_decisions.csv`。
- `outputs/reports/`：`quality_adjudication_report.md`、`quality_stats.json`、`gt_evaluation.md|json`、`review_checklist.md|json`。
- `outputs/consistency/`：`consistency_report.md|json` 与 `runs/run_a|run_b` 完整双跑工作区。
- `outputs/acceptance_fixture/contradiction_pairing_result.json`：人工夹具验收结果。
- `outputs/manifest.json`：配置哈希与全部产物 SHA-256。

## 5. 关键约定

- 类别代码：`chip`=崩边、`scratch`=划痕、`surface_flaw`=表面瑕疵。
- 标识：候选 `GEM-0001-C001`、真值 `GEM-0001-D01`、参考框 `GEM-0001-REF01`、组 `GEM-0001-G01`、偏好对 `PAIR-GEM-0001-G01-01`、复检项 `REVIEW-GEM-0001-G01`。
- 分组以空间同一位置为目标（IoU/中心距/框间隙/尺度相近包含），不按类别拆分，同位不同类候选进入同组并标记矛盾。
- 偏好对只在同组接受候选之间构建，禁止跨组；证据分权重为置信度 0.42、参考 IoU 0.26、簇证据 0.20、定位 0.12，同分按置信度、候选编号兜底。
- 所有随机数由 `seed + 场景 offset` 派生；落盘 JSON 固定键序、Markdown 不含时间戳，固定种子重跑字节一致。

## 6. 验收对应

- 内嵌真值核对：`data/images/*.png` 的 `defect_truth` 与 `data/ground_truth/*.json`；结论见 `outputs/reports/gt_evaluation.md`。
- 人工矛盾组择优配对：`tests/fixtures/contradiction_groups.json` 与 `outputs/acceptance_fixture/contradiction_pairing_result.json`。
- 固定种子重跑一致性：`outputs/consistency/consistency_report.md`（候选标识、裁决、理由编号、配对关系、文件哈希逐项比对）。
