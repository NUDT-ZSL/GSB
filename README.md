# msmatch — 质谱峰列匹配与批次签发 C++ 内核

面向质谱 QC 研究员的可复核、可重复、资源受控的峰列匹配内核。它把实测峰列与候选
峰位按窗口档位对齐，以峰强度加权匹配概率给出逐样品质量指标、归属与 A/B/C/D 置信
等级，区分**真实仪器漂移**与**匹配概率局部重归一伪影**，并产出漂移区间、复测批次、
主导样品与可按 `(样品标识, 批次号)` 检索的签发档案（含峰列条目序号范围）。

仓库同时交付：C++17 内核与 CLI、49 项 CTest 单元断言、确定性语料生成器（内置题面
全部现象与已知真值）、独立 Python 参照实现、独立验收器（37 项闸门）与一键脚本。
**最新一次完整验收：`37/37 CHECKS PASSED`，末行 `ACCEPTANCE ALL CHECKS PASSED`**，
报告见 `artifacts/acceptance-report.json`（该文件随仓库提交；语料与运行产物由脚本
重建，已在 `.gitignore` 忽略）。题面原文保存在 `docs/task-spec.md`，格式/数学/闸门
口径见 `docs/protocol.md`。

## 一键验收（新工作区）

```bash
bash scripts/run_acceptance.sh
```

脚本依次：CMake Release 构建（默认 `/usr/bin/g++`，可用 `CXX=...` 覆盖）→ CTest →
生成三套确定性语料（标准 12 批×5 轮×96 样、约 3 倍规模 288 样/批、 alternate 种子）
→ 运行独立 Python 参照 → 内核全量/重复/单文件运行 → `fork+wait4` 计时与峰值 RSS →
执行 37 项阈值核对。成功时最后一行为 `ACCEPTANCE ALL CHECKS PASSED`，退出码 0。

仅构建与单元测试：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

环境：Linux/WSL Ubuntu，`g++`（C++17）、`cmake`/`make`、`python3`（仅标准库）；
内核只用标准库与 POSIX（`mmap` 读峰列、`/proc/self/status` 取 VmHWM），无网络、
无第三方依赖、无特定硬件。

## 常用命令

```bash
# 全季签发：全部批次×轮次×三窗口档位，产出结果/漂移/重归一/档案
./build/msmatch analyze --dataset artifacts/corpus/std --out artifacts/run/std --jobs 0

# 单轮（跨全部批次）资源测量口径，可加 --only-round 0
./build/msmatch analyze --dataset artifacts/corpus/std --out out_round0 --only-round 0

# 单个峰列文件×三档位（用于同文件重复比对）
./build/msmatch match-file --peaks artifacts/corpus/std/peaks/B008/round_0.peak.tsv \
  --candidates artifacts/corpus/std/candidates.tsv \
  --config artifacts/corpus/std/config.json --out /tmp/file.jsonl \
  --batch-id B008 --round 0

# 实验室档案系统按 样品+批次 检索已签发证书（质量/等级/结论/条目范围）
./build/msmatch query --archive artifacts/run/std/archive \
  --batch B008 --sample B008-S009
./build/msmatch version
```

`query` 命中输出完整证书 JSON；未命中返回非零退出码与 JSON 错误。

## 结果与题面八条要求的对应

| 要求 | 实现与证据 | 实测（标准档，详见 `docs/protocol.md`） |
| --- | --- | --- |
| 1 等级一致率 ≥95%、批误判 ≤2%、空峰/低强度计入 | `src/core.cpp` 匹配与分级；`tools/oracle.py` 独立参照；`verify_acceptance.py` 逐格+逐批核对 | 内核 vs 参照 17280/17280=100%；每批×档位误判 0；空格子 1020、低强度条目 31881 全保留 |
| 2 高质量翻转 ≤1%、漂移方向一致、稳定误判 ≤1 | 跨轮中位签发等级界定 HQ；`src/pipeline.cpp` 残差估计与事件检测 | 档案 A 队列翻转事件率 0.134%（3× 规模 0.100%）；漂移 B008–B010 方向 +1 与参照/注入全同；稳定批次误判 0 |
| 3 窗口变档方向 ≥90%、多候选归属逐条一致、方向错判 0 | 单调最佳对齐聚合；验收器独立重算多候选格子 | 方向 11520/11520=100%（另两种语料同）；多候选格子 std 13740 / scale 41052 / alt 13691，归属 0 错 |
| 4 重归一 Δ 相对误差 ≤5%、漏判 ≤1、记录可复核 | `matchCell` 的 `Q_before/Q_after/Δ` 与标志规则；`renorm_report.jsonl`+`peak_details.jsonl` | 参照 18 条全部命中、无多余；Δ 最差相对误差 3.9e-10；每条带 `record_id` |
| 5 单轮 ≤20 s、RSS ≤384 MiB | 流式 mmap 解析、每样品独立线程池、紧凑结构；`tools/measure.py` wait4 实测 | 基准单轮中位 0.035 s、峰值 13.2 MiB；3× 规模 0.098 s、13.3 MiB |
| 6 重复逐字段一致、3× 增幅时限 | 确定性运算顺序与规范序列化；验收字节比对+规模测量（jobs=1/8/24 输出亦字节一致） | 6 个分析文件与单文件两次运行全部字节一致；时间比值 2.787（增幅口径 1.787≤2.2），RSS 比值 1.006≤1.8 |
| 7 复测批次漂移区间+轮次+档位+主导样品 | `drift_report.json` 的 `episodes` 与 `retest_batches` | DRIFT-E01 = B008..B010，覆盖轮次 0–4、三档位；主导样品与参照 Jaccard=1.0；每批附清单 |
| 8 按样品+批次检索历史签发与条目序号范围 | `archive/archive.jsonl`+`index.json`；`msmatch query` | 1152 张证书条目范围独立复核 0 错；31 个 CLI 键全命中，未知键 rc=2 |

三套语料共享同一固定种子口径：标准档（seed 20261211，96 样/批）、约三倍规模
（288 样/批，269,008 峰条目）、换种子泛化（seed 20261212）。语料显式注入：
全季缓慢负向漂移（低于触发阈）、B008–B010 正向漂移事件与高强度主导样品、18 条
双候选簇重归一记录、约 6% 空峰列、约 36% 低强度峰、降级噪声样品与大量自然多候选
窗口。生成器只写原始峰列/面板/配置与 `truth/injection.json`；参照标签由独立 Python
实现从原始文件计算，内核不读取任何参照或真值。

## 输出文件

- `match_results.jsonl`：每个 `(批次,轮次,样品,档位)` 的质量、重归一前后值、标志、
  归属、裕度、覆盖、多候选计数与等级。
- `window_directions.jsonl`：相邻档位质量差与方向。
- `renorm_report.jsonl`：命中重归一处理的格子（含 `canonical_r0_base` 规范记录）。
- `peak_details.jsonl`：base 档逐峰最佳候选/距离/是否低强度，供逐条复核。
- `drift_report.json`：批次漂移分、轮次/档位分、漂移事件区间、覆盖维度、主导样品、
  复测批次清单与季节趋势。
- `archive/archive.jsonl`、`archive/index.json`：批次/样品签发证书与键索引。
- `performance.json`：内核自报耗时与 VmHWM（不参与复现字节比对）。
- `artifacts/acceptance-report.json`：37 项闸门的完整通过状态与明细（提交保留）。

## 设计要点

- **把伪影与真实漂移分开**：分级使用距离感知的校正质量 `Q`（候选超集最佳对齐，
  不受局部归一化分母膨胀影响）；旧的局部重归一质量 `Q_before` 仅用于诊断与 Δ 解释，
  只在结构特征明确的记录上触发校正标志。
- **稳定性不靠抬门槛**：等级阈值是配置中固定的预注册口径，内核与参照共用；HQ 队列
  按跨轮中位数签发等级界定，翻转率在三套语料上均远低于 1%，且等级分布保持四档齐全。
- **资源受控且可扩展**：mmap 顺序读、解析为紧凑条目、样品级并行且无共享写、输出
  按规范顺序序列化；内存峰值与规模近似无关（3× RSS 比 1.005）。
- **可复核**：所有判定可回溯到 `record_id`、条目序号范围与逐峰明细；验收器用独立
  解析/独立扫描/独立 Python 参照交叉核对，而不是只读取内核自报。

## 仓库结构

```
CMakeLists.txt  README.md  .gitignore
docs/           task-spec.md（题面原文）、protocol.md（格式/数学/闸门口径）
include/msmatch/  core.hpp json.hpp mmap_file.hpp
src/             main.cpp core.cpp pipeline.cpp json.cpp
tests/           test_core.cpp（CTest）
tools/           gen_corpus.py oracle.py verify_acceptance.py measure.py
scripts/         run_acceptance.sh
artifacts/       acceptance-report.json（验收证据，提交）；corpus/run/measure 为生成物（忽略）
```
