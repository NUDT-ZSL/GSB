# GSB 灯光 cue 解析 — 端到端验收报告

- 运行命令：`python run.py demo --seed 20261206`
- 程序版本：lightcue 1.0.0（Python 3.10 + NumPy）
- 固定种子：`20261206`（重复运行生成文件 SHA256 见 `data/run_summary.json`）
- 采样步长：50 cs（1/100 秒）
- 总体验收：**PASS**

## 1. 样本覆盖

- cue 总数 20：可执行 15、断链 3、歧义 2
- 缺失引用 3、歧义引用 2、缺参记录 1
- 冲突 5：同刻争用 2、间隔过短 1、淡窗重叠 2
- 姿态采样 167 点，被占用灯具 7 盏

## 2. 时间基与真值核对

- 逐 cue 时刻/状态与 `data/truth.json` 及手算检查：**全部一致**
- NumPy 姿态 vs 纯 math 独立复算最大偏差：`0.000e+00`（容差 `1e-08`）
- 核对计数：冲突 5/5，姿态点 167/167

## 3. 修订与局部重解析

- 修订内容：联排修订脚本（确定性）：1) 素材索引补登被替换的 G-502 花瓣图案片，解除 C13 断链；2) 将 C09 快切乙从 8.60s 推迟到 10.00s，使 F03 上 C08/C09 起点间隔达到 200cs 最小间隔，消除相邻过短冲突。
- 依赖闭包 cue：`['C08', 'C09', 'C12', 'C13', 'C14']`
- 依赖闭包灯具：`['F03', 'F05']`
- 局部重解析 vs 全量重解析：**逐 cue 完全一致**；首个差异 cue：`None`
- 快照覆盖确认：修订前后变化 cue `['C08', 'C09', 'C13']`（均落在闭包内）
- 冲突变化：移除 1 条、新增 0 条

## 4. 产物索引

- 基线时刻表与清单：`out/timetable.csv`、`out/missing_refs.csv`、`out/ambiguous_refs.csv`、`out/conflicts.csv`、`out/pose_samples.csv`
- 验收明细：`out/verification_report.txt` / `out/verification_report.json`
- 诊断视图：`out/diagnostic.txt` 与 `out/diagnostic/<cue_id>.txt`；修订后 `out/revised/diagnostic_revised.txt`
- 快照：`out/snapshot_before.json`（修订前）、`out/snapshot_after_local.json`（局部）、`out/snapshot_after_full.json`（全量）
- 增量对照：`out/incremental_compare.json`；修订后报告：`out/revised/`
- 种子与派生参数/哈希：`data/run_summary.json`
