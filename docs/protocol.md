# msmatch 峰列匹配内核 — 协议与验收口径（v1）

本文件是 `msmatch` C++17 内核、确定性语料生成器 `tools/gen_corpus.py`、独立
Python 参照 `tools/oracle.py` 与验收器 `tools/verify_acceptance.py` 共同遵守的
唯一格式与计算口径。题面原文见 `docs/task-spec.md`。

## 1. 目录与组件

```
CMakeLists.txt              CMake 构建（msmatch_core 静态库 + msmatch CLI + msmatch_tests）
include/msmatch/            头文件：json 解析/写出、POSIX mmap、领域类型与引擎声明
src/json.cpp                最小 JSON 递归下降解析器与确定性写出
src/core.cpp                配置/面板/峰列解析、匹配、等级、重归一、漂移估计、清单
src/pipeline.cpp            并行调度、报告、漂移事件、签发档案、query
src/main.cpp                CLI
tests/test_core.cpp         49 项断言的内置单元测试（CTest）
tools/gen_corpus.py         确定性语料 + 注入真值（只写原始输入与 truth/）
tools/oracle.py             独立 Python 参照实现（只读原始输入，写 reference/）
tools/measure.py            fork/wait4 测量耗时与子进程峰值 RSS
tools/verify_acceptance.py  37 项验收闸门，输出 artifacts/acceptance-report.json
scripts/run_acceptance.sh   一键：构建→测试→生成三套语料→参照→运行→测量→验收
```

内核只依赖 C++17 标准库与 POSIX（`mmap`、`mkdir`、`stat`、`/proc/self/status`）；
Python 工具只使用标准库。无网络、无第三方包、无特定硬件。

## 2. 输入文件格式

数据集目录（如 `artifacts/corpus/std/`）由 `dataset.json` 描述：

```json
{
  "schema": "msmatch-dataset/v1",
  "name": "msmatch-std", "seed": 20261211,
  "config": "config.json", "candidates": "candidates.tsv",
  "batches": ["B001", ..., "B012"],
  "rounds": [0, 1, 2, 3, 4],
  "samples_per_batch": 96,
  "peak_files": [{"batch_id": "B001", "round": 0,
                  "path": "peaks/B001/round_0.peak.tsv",
                  "records": 96, "entries": 1494}]
}
```

`config.json` 给出三个窗口档位、匹配核 `sigma`、等级阈值、重归一与漂移参数、
低强度阈值。窗口宽度相对候选峰位间距导出：面板内各标准主序列相邻间距的中位数
`d_ref=11`（量子单位），一档步进 `ΔW=max(2, round(0.25·d_ref))=3`，基准半宽
`W0=round(0.8·d_ref)=9`，于是 `narrow/base/wide = 6/9/12`。

`candidates.tsv`（制表符分隔，`#` 为注释）：

```
cand_id  standard_id  pos  rel_intensity
C0000    STD_01       80   0.912
```

`pos` 为量化峰位（整数）；`rel_intensity` 是候选峰相对强度元数据，语料生成时
用于谱图强度；匹配概率的距离核只依赖峰位差，实测峰强度承担加权。

峰列文件 `peaks/<B>/round_<r>.peak.tsv` 是带记录边界的列文件，内核用 POSIX
`mmap` 读入并逐行扫描：

```
# msmatch-peak-column/v1
@RECORD  B008-S001  16
0        95         1707.1
1        141        4521.9
...
@RECORD  B008-S002   0          # 空峰列：只有标记、没有峰行，仍然计入样品统计
```

每个数据行是一条峰列条目，前三列依次为全局条目序号 `entry_index`（文件内
0 基连续）、量化峰位 `pos`、实测强度 `intensity`。一个样品块的条目序号范围为
半开区间 `[entry_start, entry_end)`；空块为 `[c,c)`。低强度峰（强度低于
`low_intensity_threshold=5000`）不做任何过滤，仅打 `low_intensity` 标记并计数。

## 3. 匹配数学（内核与参照逐式一致）

对格子 `(批次 b, 轮次 r, 样品 s, 档位 t)`，窗口半宽 `W_t`，距离核
`K(d)=exp(-d²/(2σ²))`，`σ=2.0`，整数距离预算成查找表。

对实测峰 `p=(x,I)`，其在标准 `g` 的候选集内、满足 `|x-z_c|≤W_t` 的候选上取
最佳兼容度 `b_{p,g}=max_c K(|x-z_c|)`（无候选则 0）。峰权重
`w_p=I_p / Σ_p I_p`（空峰列单独判 `D`）。标准得分：

```
S_g = Σ_p w_p · b_{p,g}
```

归属 `g* = argmax_g S_g`（平分时取字典序最小标准）；匹配质量
`Q = S_{g*}`，归属裕度 `margin = Q − max_{g≠g*} S_g`，强度覆盖
`coverage = Σ_p w_p · 1[b_{p,g*}>0]`。

置信等级（阈值来自 `config.json`，内核与参照同一份）：

| 等级 | 条件（按顺序） | 业务含义 |
| --- | --- | --- |
| `A` | `Q≥0.88` 且 `margin≥0.15` 且 `coverage≥0.90`，且峰数>0 | 高可信，可签发 |
| `B` | `Q≥0.72` 且 `margin≥0.05` 且 `coverage≥0.75` | 良好，可签发 |
| `C` | `Q≥0.45` 或 `coverage≥0.55` | 存疑，需复测 |
| `D` | 其余（含空峰列） | 不可用/无峰，需复测 |

阈值是预先固定的分级口径，不随批次/轮次/档位或翻转率结果调整；验收还检查
等级分布保持四档齐全且 A 占比不过半到全部，防止“统一抬高门槛”。

### 3.1 重归一诊断（要求 4）

旧流程在每个实测峰的窗口候选上做局部概率重归一。对归属标准 `g*` 的窗口候选，
记 `u_c=K(|x-z_c|)`、`Z=Σu_c`、`U2=Σu_c²`：

```
Q_before = Σ_p w_p · (U2 / Z)      # 局部重归一后的期望兼容度（单候选时等于 K(d)）
Q_after  = Q = Σ_p w_p · max_c u_c  # 校正后的最佳对齐质量
Δ_renorm = Q_after − Q_before ≥ 0
collision_weight = Σ_{p: 窗口内 g* 候选数≥2} w_p
```

判定“需重归一处理”的记录（规范格子为 `r=0, tier=base`）：
`Δ_renorm ≥ renorm.flag_delta=0.05` 且 `collision_weight ≥ 0.20`。
语料中 18 条注入的双候选簇记录 Δ≈0.088–0.13，普通记录最大 Δ≈0.006，间隔清晰；
内核与独立参照的 Δ 最大相对偏差约 `4e-10`（验收容差 5%）。每条报告都带
`record_id = <B>/<sample>/r<round>/<tier>` 与逐峰证据文件 `peak_details.jsonl`。

### 3.2 窗口方向（要求 3）

由于每档质量是候选超集上的最大值聚合，`Q(narrow)≤Q(base)≤Q(wide)` 严格单调；
方向取 `sign(Q_hi−Q_lo)`，死区 `1e-9`。验收在全部相邻档位跃迁上与参照比较。
“窗口内含多个候选峰”的格子由验收器直接从原始文件+面板独立重算
（全局候选位置二分计数），并要求这些格子上内核归属与参照逐条相同。

## 4. 漂移检测、区间与主导样品（要求 2、7）

对每个格子，取归属标准的最佳匹配对，若 `|x−z|≤drift.residual_max=3.5`，
累计强度加权残差：`W += I_p`、`WE += I_p·(x−z)`、`WE2 += I_p·(x−z)²`。

- 批次 `b`、轮次 `r` 的 base 档漂移估计 `δ̂_{b,r}=WE/W`；批次 base 分
  `D_b` 为 base 档跨轮汇总之比；各档 `D_{b,t}` 同理。
- 批次判漂移：`|D_b|≥min_shift=1.2`，且至少
  `ceil(consensus_fraction·R)=3` 个轮次满足 `|δ̂_{b,r}|≥0.7·1.2` 且同号；
  方向为 `sign(D_b)`。
- 连续漂移批次合并为一个漂移事件（区间）：给出 `batch_from/batch_to`、
  `direction`、`rounds_covered`（事件内逐轮汇总越过阈值且同向的轮次）、
  `tiers_covered`（事件内逐档 `|D_{b,t}|≥1.2` 的档位）。
- 主导样品：按 `Σ WE2`（强度加权残差平方）排序，取贡献≥榜首 10% 的前 12 个；
  每个受影响批次另给一份批次内主导清单（写入 `retest_batches`）。
- 季节趋势：仅用未判漂移的稳定批次做最小二乘斜率，输出
  `global_shift_slope_per_batch` 与 `global_quality_slope_per_batch`。
  语料注入了全季缓慢负向漂移（斜率 −0.03/批，低于触发阈）与 B008–B010 的正向
  漂移事件（方向 +1），二者被分别恢复。

## 5. 签发档案与检索（要求 8）

`analyze` 对每个 `(批次,样品)` 用 5 个轮次的 base 档结果做确定性稳健汇总：
质量/裕度/覆盖取中位数（R=5 取排序后第 3 个），归属取轮次多数票（平分取字典序
最小），再用同一等级函数得到签发等级。结论：

- `ISSUE`：等级 A/B 且不在漂移事件批次；
- `RETEST_DRIFT`：样品所属批次位于漂移区间（即使单样品等级尚可，整批需复测）；
- `RETEST_GRADE`：等级 C/D 且无漂移。

每条证书写入 `archive/archive.jsonl`（另存 `archive/index.json` 键索引），包含
`certificate_id=CERT/<B>/<sample>`、质量/等级/归属/结论/原因、配置指纹
（`config.json` 的 FNV-1a 64 位）、主轮（r0）峰列条目范围
`peak_entry_range{file,round,entry_start,entry_end,entry_count}` 以及
`peak_entry_ranges_by_round`。检索：

```bash
build/msmatch query --archive artifacts/run/std/archive \
  --batch B008 --sample B008-S009
```

命中输出完整证书 JSON（pretty）；未命中向 stderr 输出错误 JSON 并以退出码 2 返回。

## 6. CLI

```bash
msmatch analyze    --dataset DIR --out DIR [--jobs N] [--only-round R]
msmatch match-file --peaks FILE --candidates FILE --config FILE --out FILE \
                    [--batch-id B] [--round R]
msmatch query      --archive DIR|archive.jsonl --sample SID --batch BID
msmatch version
```

`analyze` 输出：`match_results.jsonl`（全部格子）、`window_directions.jsonl`、
`renorm_report.jsonl`（仅命中记录）、`peak_details.jsonl`（base 档逐峰可复核明细）、
`drift_report.json`、`archive/archive.jsonl`、`archive/index.json`、
`performance.json`（耗时与 VmHWM，不参与逐字段复现比较）。
`--jobs 0` 表示按硬件并发数开线程池；样品格子彼此独立，按规范顺序串行写出，
因此线程调度不改变任何字段与字节。

## 7. 可复现性与资源口径

- 全部随机数在生成器中由固定种子与确定性派生流产生；语料可逐字节重建。
- 内核无时间戳、主机名、绝对路径写入分析产物；两次相同运行的六个分析文件
  （含 `drift_report.json` 与 `archive/index.json`）字节级一致，单文件
  `match-file` 两次 `cmp` 一致（验收器自动比对）。
- 资源测量由 `tools/measure.py` 用 `fork+wait4` 取子进程 `rusage.ru_maxrss`
  （Linux KiB）与单调钟耗时，每档重复 5（基准）/3（三倍）次，报中位数与峰值 RSS。
- 规模档 `scale3`：批次/轮次不变，每批样品 96→288（单轮样品 1152→3456，约 3×；
  峰条目 89,396→269,008）。

## 8. 验收闸门与实测结果（种子 20261211，2026-12-11 本机）

一键运行 `bash scripts/run_acceptance.sh`，末行 `ACCEPTANCE ALL CHECKS PASSED`，
完整明细在 `artifacts/acceptance-report.json`（37/37 通过）。关键实测：

| 题面条款 | 闸门 | std 基准 | scale3 | seedalt(种子20261212) |
| --- | --- | --- | --- | --- |
| 1 等级一致率 ≥95% | 内核 vs 独立参照逐格 | 17280/17280 = 100% | 51840/51840 = 100% | 17280/17280 = 100% |
| 1 每批误判 ≤2% | 每批×档位去重样品 | 最差 0 | 最差 0 | 最差 0 |
| 2 HQ 翻转率 ≤1% | 档案 A 队列相邻轮次事件率 | 4/2992 = 0.134%（样品率 0.40%） | 9/8956 = 0.100% | — |
| 2 漂移方向/稳定误判 | 事件边界+方向+稳定 FP≤1 | B008–B010 +1，FP=0 | 同 | 同 |
| 3 方向一致率 ≥90% | 两跃迁符号 | 11520/11520 = 100% | 34560/34560 = 100% | 整数方向 11520/11520 |
| 3 多候选归属零错 | 独立重算多候选格子 | 13740 格，0 错 | 41052 格，0 错 | 13691 格，0 错 |
| 4 重归一漏判 ≤1 | 参照 18 条 | 召回 18/18，额外 0 | 同 | 同 |
| 4 Δ 相对误差 ≤5% | 18 条 | 最差 3.9e-10 | — | — |
| 5 单轮 ≤20 s / ≤384 MiB | wait4 中位数/峰值 | 0.035 s / 13.2 MiB | 0.098 s / 13.3 MiB | — |
| 6 重复逐字段一致 | 六文件+单文件字节 cmp | 全部 identical | — | — |
| 6 三倍时间增幅 ≤2.2 | `(t3−t1)/t1` | 比值 2.787 → 增幅 1.787 | — | — |
| 6 三倍内存增幅 ≤1.8 | RSS 比值 | 1.006 | — | — |
| 7 漂移区间/轮次/档位/主导 | 结构+参照 Jaccard | 边界/轮次/档位全同，主导 Jaccard=1.0 | — | — |
| 8 档案检索+条目范围 | 1152 证书范围独立复核 + 31 次 CLI | 范围错误 0，CLI 全命中，未知键 rc=2 | 3456 证书 | 1152 |

说明：时间按题面“耗时增幅”口径取 `(t_3−t_1)/t_1 ≤ 2.2`（等价 `t_3/t_1 ≤ 3.2`）；
本内核流式解析、每样品独立并行、候选空间二分，实测比值约 2.7（纯线性工作量+固定
开销），留有余量。绝对耗时与内存相对 20 s/384 MiB 上限有两个数量级以上余量。

## 9. 复现步骤

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
bash scripts/run_acceptance.sh          # 生成全部语料并跑完 37 项闸门
# 或手工分步：
python3 tools/gen_corpus.py --out artifacts/corpus/std --seed 20261211
python3 tools/oracle.py --data artifacts/corpus/std
./build/msmatch analyze --dataset artifacts/corpus/std --out artifacts/run/std
python3 tools/verify_acceptance.py --help
```
