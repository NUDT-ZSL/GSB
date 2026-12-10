# 浮游生物类别占比诊断内核

面向海洋监测船队季末汇总的 C++17 内核。它把分航次回传的计数台账按站、类别和
航次做确定性加权汇总，输出可直接写入监测报告的类别占比与区间，并给出重复回传、
缺测、有效长度口径、分箱边界和漂移归因。

工程从空工作区构建，不依赖网络、第三方 C++ 库或外部数据。固定种子语料、独立
Python oracle、C++ 单元测试和独立验收器均在仓库内。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本完成 Release 构建、CTest、固定种子数据生成、独立精确参考重算和全部业务界限
检查。成功时最后一行输出：

```text
ACCEPTANCE ALL CHECKS PASSED
```

详细结果见 `artifacts/acceptance-report.json`，逐项运行结果在 `artifacts/runs/`。

当前固定种子的一轮结果：

| 检查 | 结果 | 业务界限 |
| --- | ---: | ---: |
| 独立精确汇总最大相对偏差 | `2.2e-11` | `≤2%` |
| 区间覆盖 | `304/304` | `≥90%` |
| 半尺度/重复登记最大占比变化 | `0` | `≤6%` |
| 乱序逐字段差异 | `0` | `0` |
| 边界航次最大区间宽度比 | `0.49` | `≤1.5` |
| 三倍规模耗时比 | `约1.8` | `≤2.2` |
| 峰值 RSS（基准/三倍） | `约7.8/15.1 MiB` | `≤512 MiB`，增幅 `≤2.5x` |

## 核心口径

每行台账的主字段为：

```text
station,voyage,category,length_bin,effective_length,count,duplicate,missing
```

对站 `s` 的类别 `c`，主估计严格使用有效序列长度直接汇总：

```text
N_sc = Σ (count_i × effective_length_i)
D_s  = Σ_c N_sc
p_sc = N_sc / D_s
```

合并总体为 `Σ_s N_sc / Σ_s D_s`。有效长度在解析时转换为 `10^-9` 固定点整数，
分子、分母和二阶矩都用 128 位整数累加，因此不因输入行、航次或站次序改变末位，
也不因整体长度尺度等比缩放改变占比。

区间使用保守加权 Wilson 形式：

- 先由计数与有效长度一、二阶矩估计设计效应；
- 设计效应封顶为 `2.20`，避免极端长序列把一个航次的影响力放大到失控；
- 使用最坏 Bernoulli 方差 `0.25` 的宽度底线和有限样本修正；
- 单条序列、零计数、全等长度都给出有限端点。

这使区间实际覆盖不低于业务下限，同时保证加入边界航次后的宽度不会因单个极端值
出现数量级膨胀。

## 输入

台账支持 CSV、TSV、空格、分号或竖线分隔，自动识别表头。中文表头和下列英文别名
均可使用：

| 业务字段 | 常用列名 |
| --- | --- |
| 站编号 | `station`, `station_id`, `station_no`, `站编号` |
| 航次序号 | `voyage`, `voyage_id`, `voyage_seq`, `航次序号` |
| 类别标签 | `category`, `category_label`, `类别标签` |
| 序列长度分箱 | `length_bin`, `bin`, `序列长度分箱` |
| 有效序列长度 | `effective_length`, `weight`, `有效序列长度` |
| 观测计数 | `count`, `observed_count`, `观测计数` |
| 重复回传标识 | `duplicate`, `duplicate_flag`, `重复回传标识` |
| 缺测标记 | `missing`, `missing_flag`, `缺测标记` |

可选列 `length_version` 用于识别同一批台账中混用的有效长度口径。无表头时按上述
字段顺序解析。UTF-8 BOM、注释行、空行和 `# key=value` 元数据行均被支持。

类别体系与长度口径文件为本地键值文本，例如：

```text
# taxonomy.txt
version=category-v1
category=Diatom
category=Dinoflagellate

# length_spec.txt
version=effective-length-v1
basis=count_times_effective_sequence_length
description=类别占比=Σ(观测计数×有效序列长度)/同站全部类别加权长度
missing_length=1
extreme_length=500000
bin_boundaries=100,500,1000,5000
boundary_labels=5000-extreme
```

完整协议见 `docs/protocol.md`。

## 构建与运行

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure

./build/phyto_diagnose data/ledger.csv \
  --taxonomy data/taxonomy.txt \
  --length-spec data/length_spec.txt \
  --json report.json \
  --csv report.csv
```

可执行文件 `phyto_diagnose`、`gsb_diagnose`、`diagnose` 行为相同。

常用参数：

- `--input DIR` / `--ledger PATH`：追加台账文件或目录；
- `--taxonomy PATH`：类别体系；
- `--length-spec PATH`：有效长度口径；
- `--previous-report PATH`：旧报告，仅用于把旧口径区间标为待重核；
- `--json PATH`：原子替换写入完整 JSON；
- `--csv PATH`、`--jsonl PATH`：逐站-类别明细；
- `--strict-fields`：发现字段不足立即报错；
- `--benchmark-repeats N`：同进程连续诊断并输出 P95 与峰值 RSS；
- `--selftest`：内置冒烟测试。

## 输出要点

JSON 顶层包括：

- `methodology`：实际口径版本、参与记录数、参与集合哈希、重复记录哈希、分箱边界、
  缺测/重复策略和旧口径状态；
- `overall`：合并总体逐类别占比与区间；
- `stations[].categories[]`：逐站逐类别占比、区间、采信裁定、复核状态和漂移归因；
- `resample_list`：需补采的站与航次，精确到类别和原因；
- `boundary_review_list`：极端长序列/分箱边界航次，带站、类别和航次位置；
- `pending_recheck_list`、`untrusted_list`：不可采信或待重核条目；
- `superseded_previous_intervals`：口径变化时旧区间范围统一标为待重核；
- `validation`、`timing`、`result_digest`：自检计数、耗时/RSS 和确定性摘要。

所有站、类别、航次和漂移证据都按规范次序输出。`result_digest` 与参与记录集合
哈希均为次序无关结果，可直接用于两次复核的逐字段比较。

## 属性映射

| 业务约束 | 实现 |
| --- | --- |
| 直接加权汇总偏差 ≤2% | 固定点整数分子/分母，独立 oracle 重算 |
| 乱序离散 ≤8%、覆盖 ≥90% | 确定性整数聚合；保守加权区间 |
| 半尺度/重复登记不翻转 | 比例按尺度不变式；重复标记隔离 |
| 三倍耗时与内存 | 流式聚合、按规模自适应并行、按块合并、小于 512 MiB |
| 乱序逐字段一致 | 规范排序、整数矩量、次序无关摘要 |
| 边界航次区间不膨胀 | 设计效应封顶、边界复核清单但保留汇总 |
| 漂移归因与重采 | 站-类别-航次级重复/缺测/分箱/口径证据 |
| 口径版本与旧结论 | 参与集合哈希；旧区间统一待重核，不返回旧值 |

## 目录

- `include/phyto/`、`src/`：类型、解析、诊断、统计和输出；
- `tests/test_core.cpp`：边界形态、尺度不变、乱序摘要和区间单元测试；
- `tools/generate_dataset.py`：固定种子基准/半尺度/重复/边界/三倍语料；
- `tools/reference_oracle.py`：基于 `Fraction` 的独立精确加权参考；
- `tools/verify_acceptance.py`：逐项业务验收；
- `scripts/run_acceptance.sh`：一键构建、测试、生成和验收；
- `docs/protocol.md`、`docs/usage.md`、`docs/task-spec.md`：协议、示例与题面。
