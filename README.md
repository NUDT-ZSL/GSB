# glacier-reduce — 冰川监测站逐区段加权位移速率内核

面向夏季消融期历史位移观测批次回放的原生 C11 归约内核。它把变长 JSONL 观测记录按
**起始时刻半开窗口 `[start,end)`** 归入观测区段，严格按监测站权重口径
`w = obs_freq × (mismatch ? mismatch_factor : matched_factor)` 做加权归约，输出逐区段
加权位移速率、有效样本计数与覆盖标记，并为每次外部调用留下可对照的审计台账。

针对题面四个现场症状，根因级处理如下：

- **批切分漂移**：每次调用对整批做全局充分统计量归约（`Σw`、`Σw·r`），从不平均各批速率；
  另提供 `glacier merge`，任意切分的分片结果合并后与整批参考一致（实测相对偏差 ~2e-15）。
- **边界错归相邻区段**：归属规则固定为 `start <= t < end`，整数纪元秒精确比较；
  左边界归本窗、右边界归下一窗；39 条 curated 边界/零权/极端权重样本逐条比对。
- **长批后 RSS 缓慢上涨**：生产路径流式单遍读取，只保留 `O(区段数)` 累加器，无逐行/逐记录
  堆分配、不缓存整批；审计台账按批次数限额滚动。120 次同进程重复调用 VmRSS 增量 128 KiB。
- **偶发迟滞**：无每记录分配、无排序、无整批缓冲；连续外部调用尾耗时紧（最终轮 base
  p95/中位 ≈ 1.07、max/中位 ≈ 1.25），且不随批规模恶化——迟滞属调度/进程启动噪声，
  与批规模无关（完整归因见 `reports/acceptance.md`）。

题面原文归档于 `docs/TASK_PROMPT.md`；数据契约、归属规则、权重口径、标记与测量定义见
`docs/SPEC.md`。

## 一键验收（推荐）

```bash
bash build.sh                  # 用 /usr/bin/gcc 构建 build/glacier（自动避开失效的 gcc 包装）
python3 tests/test_contract.py # 18 项契约检查：三方比对/边界/确定性/台账限额/分片合并
python3 tools/acceptance.py    # 全量 18 道闸门，生成 reports/acceptance.{json,md}
# 或一条命令完成上面三步并留存契约日志：
bash tools/run_acceptance.sh
# 快速冒烟（缩减调用次数，约 20 秒）：
make test && python3 tools/acceptance.py --quick
```

仅依赖 C11 标准库（`gcc`/`clang`、`make`）与 Python 3 标准库；无第三方包、无网络、无 GPU。
全量验收在本机（i7-14650HX / 24 核 / WSL2 Ubuntu 26.04 / gcc 15.2 / Python 3.14）约 1 分钟，
产出 `reports/acceptance.json`（机器可读）与 `reports/acceptance.md`（人类报告），
任一硬指标失败时 `tools/acceptance.py` 退出码非 0。

## 实测结果（最终轮 `tools/acceptance.py`，详见 `reports/acceptance.json`；重复运行有正常波动）

| 业务要求 | 实测 | 界限 | 结论 |
| --- | --- | --- | --- |
| r1 逐区段速率/计数/标记 vs 独立参考 | 4 个剖面最大相对偏差 `0.0`（与 Python 参考逐位相同），差异区段 0，标记全一致 | 速率 rel ≤ 1e-9 | PASS |
| r5 边界/零权/6 数量级极端权重 | 39 条 curated 样本归属与区段标记/高精度速率全部一致；edge 加速比 **3.02×**、尾比 1.12/1.25 | 同 r1/r2/r3 | PASS |
| r2 外部连续调用吞吐 vs 逐条朴素基准 | base **3.38×**（fast 29.20 ms / 4.11 M rec/s；naive 98.62 ms）；edge 3.02×；多轮复测 2.9–3.4× | ≥ 2.5× | PASS |
| r3 尾耗时分布（base 120 次外部调用） | p95/中位 **1.07**，max/中位 **1.25**；edge 1.12/1.25；scale3x 1.03/1.03 | p95≤2.0、max≤4.0 | PASS |
| r4 峰值 RSS / 4× 记录增长 | mem4x（48 万条）VmHWM **2700 KiB（2.6 MiB）**；4×/base 增长 **0.983** | ≤256 MiB；增长≤1.5× | PASS |
| r7 调用审计/重复对照/留存限额 | 结果字节级一致；台账计数字段单值；cap=5 调 12 次后仅留最新 5 行 | 逐字段可对照、限额有效 | PASS |
| r8 记录×3 且区段×3（36 万条/384 段） | 速率仍逐位一致；吞吐保留率 **1.014**（3× 规模单记录成本持平）；尾比 1.03/1.03；RSS 仍 ~2.6 MiB | 保留≥0.60；内存硬界；r1 不变 | PASS |
| 批切分不变性 | 8 片分别调用 + `merge` vs 整批参考 maxrel `2.4e-15`，标记一致 | ≤1e-9 | PASS |

## 目录结构

```
include/glacier_reduce.h      # 内核公共 ABI（引擎/统计/处理/合并/台账/工具）
src/
  cli.c                       # glacier 子命令：process / bench / merge / version
  kernel.c                    # 流式单遍解析、二分归属、朴素线性扫描、加权归约、标记、结果 JSON、merge
  json_min.c/.h               # 小型 JSON DOM（仅用于配置与朴素基准的逐行通用解码）
  ledger.c                    # JSONL 审计台账 + 批次数限额滚动
  sha256.c/.h                 # 结果文件 SHA-256（审计可复核）
tools/
  gen_corpus.py               # 固定种子监测站批次包生成器（base/edge/scale3x/mem4x/quick）
  reference.py                # 独立加权归约参考（纯 Python，不链接内核）
  validate.py                 # 逐区段/逐记录/edge 预期比对器（可作库复用）
  acceptance.py               # 全量验收驱动，产出 reports/acceptance.{json,md}
  run_acceptance.sh           # build + contract + acceptance 一键脚本
tests/test_contract.py        # 18 项无第三方依赖契约测试
docs/SPEC.md                  # 数据契约、归属规则、权重口径、标记与测量口径（唯一口径约定）
docs/TASK_PROMPT.md           # 题面原文归档
Makefile / build.sh           # 构建入口（make test / make benchmark / make verify）
reports/                      # acceptance.json / acceptance.md / contract-test.log（验收证据）
```

## CLI 用法

```bash
# 单批处理（外部调用一次 = 一个批次包）
./build/glacier process \
  --records  <pkg>/records.jsonl \
  --windows  <pkg>/windows.json \
  --rules    <pkg>/weight_rules.json \
  --result   out/result.json \
  [--assignments out/assignments.jsonl]   # 逐记录归属（边界逐条核对用）
  [--ledger audit.jsonl] [--ledger-max-entries 2048]  # 审计台账与留存限额
  [--batch-id ID] [--audit-seq N] \
  [--kernel fast|naive]                    # fast=交付内核；naive=逐条朴素基准

# 基准：file-stream（每次调用重新读文件）或 --core（解码一次后重复归约核心）
./build/glacier bench --records ... --windows ... --rules ... \
  --mode fast --warmup 12 --count 120 [--core] [--timings timings.jsonl]

# 任意批切分的分片充分统计量合并
./build/glacier merge --inputs chunk-0.json,chunk-1.json,... \
  --rules <pkg>/weight_rules.json --result merged.json [--batch-id ID]

./build/glacier version
```

`process` 的 stdout 最后一行是单行 JSON 摘要（`elapsed_ns` 为内核归约耗时，
`peak_rss_kb` 取自 `/proc/self/status` 的 `VmHWM`，`result_sha256` 为结果文件摘要）；
结果 JSON 本身保持确定性、不含时间戳，因此同一输入重复调用字节级一致。

## 监测站数据包（可重复取得）

`tools/gen_corpus.py` 以固定种子按 `docs/SPEC.md` 契约生成题面所述的本地文本/结构化配置包：

```bash
python3 tools/gen_corpus.py --root /tmp/station-base --profile base
python3 tools/gen_corpus.py --root /tmp/station-edge --profile edge   # 边界/零权/极端权重 curated
python3 tools/gen_corpus.py --root /tmp/station-scale --profile scale3x
python3 tools/gen_corpus.py --root /tmp/station-mem4 --profile mem4x
```

包内 `config.json`（批大小、连续调用次数、全部阈值）、`windows.json`（区段半开窗口）、
`weight_rules.json` + `weight_rules.txt`（频次×失配权重口径与最小覆盖数）、
`records.jsonl`（变长记录：可变观测跨度 `span_s` 与可选元数据）。
内核从 `weight_rules.json` 读取权重因子与覆盖阈值，不硬编码业务口径；
对任何符合 `docs/SPEC.md` 的同构数据包（包括监测站另行提供的真实批次）均可直接处理，
用 `tools/reference.py` 生成独立参考后经 `tools/validate.py` 比对。

## 测量与公平性

- **朴素基准** `--kernel naive`：每条记录用通用 JSON DOM 解码后取值，对区段窗口做逐条
  线性扫描，逐条判定权重并标量累加（无索引、无专用单遍扫描、无批级优化），与快速内核
  同机、同工具链、同输入顺序、同为连续外部子进程调用；其结果同样与独立参考逐位一致。
- **吞吐倍数**取预热后足够次数（fast 120 / naive 40）的中位单次外部墙钟之比；
  原始逐次耗时写入 `reports/bench/timing-*.jsonl`。
- **尾耗时**用最近秩 p95 与最大值，裁决 `p95/median ≤ 2.0`、`max/median ≤ 4.0`。
- **内存**取子进程 `VmHWM`；4× 记录批对比基准批；长驻探针在同一进程内重复整批处理并
  对比 `VmRSS`。
- 数值口径：C 以 `-ffp-contract=off` 编译，速率表达式
  `displacement_m * 86400.0 / span_s` 与 Python 参考同序双精度运算，验收中最大相对偏差为 0。

## 环境说明

- 构建需 C11 编译器（已验证 `/usr/bin/gcc` 15.2.0 与 Make 4.4）；`build.sh` 会依次尝试
  `$CC`、`/usr/bin/gcc`、`/usr/bin/clang`、`gcc`、`clang`、`cc`，并验证编译器可运行，
  可绕过用户 PATH 中失效的 gcc 包装脚本。Makefile 在未显式指定 `CC` 时也会自动探测可用编译器。
- Python 仅使用标准库（已验证 3.14；3.10+ 即可）。
- 全部输入与产物均在本地，不访问网络。
