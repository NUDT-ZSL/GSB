# CellLab 培养板多编排增殖一致性诊断内核

本工作区交付无第三方依赖的 C++17/CMake 原生诊断内核，用于细胞培养传代增殖批次放行前的加权比例估计、跨编排一致性、传代/稀释核对、零孔与截顶处理、归属回读和放行裁定。原始题面见 `docs/TASK_PROMPT.md`，完整输入协议见 `docs/PROTOCOL.md`，实测验收指标见 `docs/VALIDATION.md`。

## 构建与验收

```bash
bash scripts/build.sh
python3 scripts/run_acceptance.py
```

`scripts/build.sh` 构建 Release 可执行文件并运行 CTest。若 shell 中的 `g++` 包装器指向失效临时工具链，脚本默认使用 `/usr/bin/g++`，也可用 `CXX=/path/to/g++` 覆盖。

验收驱动生成固定种子的小批次、2400 孔常规批次、1 孔边界、1200 孔零/截顶极端批次和 300 孔注入故障批次，并执行独立 Python 复算、跨编排极差、质量台账、传代/稀释偏差、确定性、查询隔离、耗时比和 RSS 增长检查。结果写入 `artifacts/acceptance/acceptance_report.json` 与 `artifacts/acceptance.md`。

## 快速示例

```bash
./build/celllab_generate \
  --out examples/cell_culture_demo/fixture \
  --case standard --wells 240 --seed 20261210

./build/celllab_diagnose \
  --input examples/cell_culture_demo/fixture \
  --out examples/cell_culture_demo/report.json \
  --estimates examples/cell_culture_demo/estimates.json \
  --ledger examples/cell_culture_demo/attribution.jsonl

./build/celllab_query \
  --input examples/cell_culture_demo/fixture \
  --plate P01 --well A01
```

`celllab_query` 只读，输出某孔各条计数对应的有效视野、稀释/尺度权重和加权贡献；它与 `attribution.jsonl` 使用同一确定性归属函数。重跑诊断并指定同一 `--ledger` 时，台账以截断方式重建，不残留上一轮归属。

仓库还保留小型混合故障示例 `examples/incident_review_demo/`：`--case incident` 注入单一编排尺度跳变、历史累计单向漂移和异常孔；其 `report.json` 结论为 `HOLD`，分歧条目覆盖 120 个孔，并列出 `DILUTION_CONVERSION_JUMP` 与 `HISTORY_CHAIN_DRIFT`。

## 命令

- `celllab_generate`：生成 CSV 批次、编排/历史/配置/合并/排除文件和 `truth.json`。
- `celllab_diagnose`：输出 `report.json`；`--ledger` 时额外写 `attribution.jsonl` 与 `cross_ranges.jsonl`。
- `celllab_query`：按 `--plate`、`--well` 和可选 `--scheme` 回读归属。
- `celllab_baseline`：最简顺序聚合基线，用于耗时倍数对照。
- `celllab_tests`：核心不变量测试，也由 CTest 运行。

`--input` 可以是批次目录，也可以直接指向 `observations.csv`；目录模式自动读取同目录辅助 CSV。

## 统计口径

```text
conversion      = dilution_factor * scale_factor
adjusted_count  = count * conversion
capacity_weight = effective_area * effective_fields
well_ratio      = adjusted_count / capacity_weight
plate_ratio     = sum(adjusted_count) / sum(capacity_weight)
```

板级估计等价于以 `effective_area * effective_fields` 加权的逐记录比例平均。C++ 与 `scripts/celllab_reference.py` 使用同一口径独立实现；验收门限为相对差异 0.5%，固定种子语料实测通常为机器精度量级。

跨编排相对极差采用 `(max-min)/min`，门限 1.5%。空编排保留在 `scheme_summary` 中并记为零容量；单孔编排以最小正容量参与该孔估计。内核不丢弃编排、不合并孔位来压低极差。

累计量使用每孔跨编排中位比例乘以该孔各编排容量中位数，再逐孔求和：

```text
adjudicated_increment = Σ_well median_s(ratio_well,s) * median_s(capacity_well,s)
projected_cumulative  = previous_cumulative + adjudicated_increment
```

历史链、上一代衔接和 4 档以上稀释/尺度组合的累计偏差均以 `total_raw_count` 为分母，门限 0.2%。

零计数贡献严格为 0。截顶记录保留原始 `count=cap` 与 `raw_ratio`；当同孔有至少 6 个完整编排时，内核用其他未截顶编排的中位值生成 `corrected_ratio`，并在 `censor_corrections` 和 `cross_ranges.jsonl` 中保留完整追溯。

## 放行结论

- `RELEASE`：全部硬门通过且无孔位质量复核项，`release_list` 覆盖全部孔。
- `REVIEW_REQUIRED`：统计硬门通过但存在零孔/截顶等质量条目；`release_list` 仅含无标记孔，`review_items` 给出原因和指标。
- `HOLD`：跨编排极差、历史链、代际衔接或稀释换算任一硬门失败；`release_list` 为空，并给出对应故障码。

报告包含 `passage_reconciliation`（本批累计量与上一代衔接）、`cross_scheme_disagreements`（超门限编排分歧孔）、`quality_ledger`（排除编排/记录与并入计数）和排序后的 `review_items`。主报告只保留汇总与当前批次分歧，全量逐孔明细走流式 JSONL，不随孔数在主报告中无界复制。

## 工程结构

- `include/celllab/celllab.hpp`：数据结构与 CLI 接口。
- `src/celllab_core.cpp`：CSV 解析、紧凑聚合、诊断、JSON 报告、台账和 CLI。
- `src/generator.cpp`：确定性语料与故障注入。
- `apps/`：四个可执行入口。
- `tests/test_core.cpp`：CSV、加权、中位数和归属测试。
- `scripts/celllab_reference.py`：独立 Python 复算。
- `scripts/run_acceptance.py`：端到端验收。
- `docs/PROTOCOL.md`：输入文件和字段契约。

## 确定性与资源

固定种子输入重复运行时，剔除 `runtime` 计时字段后的报告逐字段一致。内核逐行读 CSV、流式写台账，并使用整数 ID 和紧凑聚合；验收中的 800→2400 孔 RSS 中位数约 5.5→6.7 MiB，增长约 1.21 倍，低于 256 MiB 绝对上限和 25% 增幅门限。具体实测值以最新 `artifacts/acceptance/acceptance_report.json` 为准。
