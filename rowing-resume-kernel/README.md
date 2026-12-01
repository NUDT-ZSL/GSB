# 赛艇训练抢占恢复内核（rowing-resume-kernel）

赛艇水上训练终端持续回传桨频、分段计时与船体姿态通道，样本用于桨频异常识别模型训练。
训练跑在抢占式集群上，任务被回收后若只按优化器步级检查点粗粒度续训，梯度累积中间微批
会被**重复消费**或**整体跳过**，抢占后晚到的补传片段也会改变异常判定窗口。

本项目是一个**纯 Python 标准库、本地可重复运行**的内核：从分片索引与采样配置展开每个全局步
的样本消费区间，在抢占事件处推导可安全续训的微批下界，用样本键账本核对重启前后
**既不重复也不遗漏**，并输出运维恢复报告与逐键比对结论。

## 快速开始

```bash
cd rowing-resume-kernel

# 一键：重建固定种子数据 → 四个 CLI 动作 → 独立验收 → 单元测试
./run_demo.sh

# 或只运行四个动作（数据已由固定种子生成在 data/）
python3 -m rowing_kernel.cli sites      # 位点解析（别名 resolve-sites / 位点解析）
python3 -m rowing_kernel.cli recover    # 恢复推导 + 运维报告（别名 derive-recovery / 恢复推导）
python3 -m rowing_kernel.cli ledger     # 账本核验（别名 verify-ledger / 账本核验）
python3 -m rowing_kernel.cli compare     # 续训比对（别名 compare-resume / 续训比对）

# 独立验收计算器（不导入内核包，按规格独立重算）
python3 tools/acceptance_check.py

# 单元测试
python3 -m unittest discover -s tests
```

也可使用可执行入口 `./bin/rowing-kernel sites`；工作区根目录的 `../run_demo.sh` 会转调本项目演示脚本。
全部实现仅使用标准库（`json/csv/random/hashlib/datetime/argparse/unittest` 等），
不需要 `pip install` 任何第三方包，Python ≥ 3.10（验收环境为 Python 3.14）。

## 目录结构

```
rowing-resume-kernel/
├── run_demo.sh                  # 一键全流程（生成数据+四动作+验收+测试）
├── bin/rowing-kernel            # CLI 可执行包装
├── requirements.txt             # 说明：仅标准库
├── rowing_kernel/
│   ├── planner.py               # 位点展开：区间/微批边界/rank 归属/确定性打乱重放
│   ├── recovery.py              # 抢占下界推导 + 晚到补传/回填分析
│   ├── ledger.py                # 账本加载、集合差集、重叠/缺失定位、计划核对
│   ├── compare.py                # 续训段 vs 基线逐键比对 + 异常指标指纹
│   ├── anomaly.py               # 桨频时间窗统计与异常判定（确定性）
│   ├── report.py                # Markdown 报告渲染
│   ├── cli.py / __main__.py     # 四个命令行动作
│   └── fixtures.py              # 固定种子数据与账本生成器（python -m rowing_kernel.fixtures）
├── data/
│   ├── config/sampling_config.json
│   ├── index/shard_index_pre.json   # 抢占前分片索引（训练/基线计划依据）
│   ├── index/shard_index_post.json   # 抢占后追加 9 个早采集补传键的索引
│   ├── stream/rowing_samples.jsonl   # 201 条终端样本（192 原始 + 9 晚到）
│   ├── events/preemption_events.json # 抢占事件（落在全局步 3 的累积中间）
│   └── ledger/
│       ├── ledger_preempted.jsonl      # 被回收运行账本（微批序数 0..13/rank）
│       ├── ledger_resume_safe.jsonl     # 内核安全续训账本（序数 14..23/rank）
│       ├── ledger_resume_naive.jsonl    # 粗粒度检查点重启的对照账本（序数 12..23）
│       ├── ledger_baseline.jsonl        # 未中断参考运行全量账本（序数 0..23）
│       ├── ledger_backfill.jsonl         # 晚到补传键回填账本
│       └── ledger_manifest.json         # 账本角色与比对期望
├── tools/acceptance_check.py    # 独立位点计算器 + 33 项验收断言
├── tests/test_kernel.py         # 17 个 unittest 用例
└── out/                         # 运行产物（sites/report/ledger_diff/compare）
```

## 采样与位点语义（验收计算器按同一规格独立实现）

配置字段：`micro_batch_size=B=4`（每 rank 每微批样本数）、`grad_accum_steps=G=4`
（每个优化器全局步的微批数）、`world_size=R=2`（数据并行 rank 数）、`seed=20261202`。

- 每个 rank 按 `rank_shards` 列出的顺序拼接其归属分片的规范键列表（分片内顺序以索引 `keys` 为准）。
  本场景：rank0 = `[shard-00(48), shard-02(48)]`，rank1 = `[shard-01(48), shard-03(48)]`，
  每 rank 拼接流 96 键。
- 每个全局步占用连续步块 `S = B*G = 16` 个规范位置；每 rank 共 `96/16 = 6` 个全局步
  （0-based 步 0..5），每步 `G=4` 个微批、每微批 `B=4` 键；全量计划 `6×4×4×2 = 192` 键。
- 步块内打乱：对每个 rank 使用 `random.Random(seed + rank*1_000_003)` 派生独立流，
  按全局步顺序执行标准 Fisher–Yates（`randrange(i+1)`），得到排列 `perm`，
  `perm[p]` 表示消费位置 `p` 对应的步块内规范下标；微批 `k` 取排列位置
  `[k*B, (k+1)*B)` 的键。打乱序列是 `(seed, rank, step)` 的纯函数，
  可用“从头重放前若干步的 Fisher–Yates”复现任意步排列（`replay_step_permutation`）。
- 微批全局序数 `ordinal = global_step*G + mb_index`（每 rank 独立编号，DP 锁步一致）。

## 内置抢占场景与推导结论

事件 `PREEMPT-ROW-20261202-001`（`2026-12-02T10:15:42+08:00`，spot 回收）：
检查点 `ckpt-rowing-step003` 已提交 **3** 个优化器更新（步 0/1/2）；抢占发生在
全局步 **3**（0-based）的累积窗口内，该步已完成 **2** 个微批（步内索引 0、1）。

内核推导：

- 每 rank 已完成微批序数高水位 `done = 3*4 + 2 = 14`；
- **恢复全局步 = 3**（不回退到已提交步之前，也不跳过未消费样本）；
- **微批下界（步内）= 2**，即从步 3 的第 3 个微批（序数 14）开始；
- 下界游标在拼接流偏移 `14*4 = 56`：rank0 映射到 `shard-02#offset 8`，
  rank1 映射到 `shard-03#offset 8`；恢复首个微批的实际首键分别为
  `ROW-B03-AM-S02-0007`（`shard-02#6`，排列后）与 `ROW-B04-AM-S03-0013`（`shard-03#12`）；
- 安全续训段为序数 `14..23`：每 rank 10 个微批 / 40 键，全 rank 80 键，
  覆盖步 3 尾部（微批 2、3）与步 4、步 5。

对照的粗粒度重启（从检查点边界步 3 重新开始，账本序数 12..23）与抢占前账本
（序数 0..13）产生 **16 个重叠键**（每 rank 步 3 的微批 0、1 共 8 键），
首个重叠分歧独立定位为：
`ROW-B03-AM-S02-0001 @ global_step=3, mb_index=0, rank=0, shard-02#offset 0`。

## 晚到补传与异常窗口影响

抢占后 `shard_index_post.json` 相对 pre 索引追加 9 个键（`shard-00` 5 个、`shard-01` 4 个），
其 `collected_at` 为 `2026-11-20T06:19`/`06:21`，早于分片原有范围起点 `06:30`，
且均带 `retransmission=true` 与晚到 `ingested_at`。内核判定两个分片都需要回填消费，
并通过确定性的 60 秒时间窗桨频统计给出影响：

- `20261120T0621` 窗（shard-00）：回填前无样本（窗口缺失、漏判）；回填后 n=5、
  均值 32.23 spm、峰值 45.19 spm（含桨频尖峰），判定为异常；
- `20261120T0619` 窗（shard-01）：回填前无样本；回填后 n=4、均值 35.52、
  峰值 42.68 spm，判定为异常。

回填键单独走 `ledger_backfill.jsonl`（按分片组成不超过 B=4 的回填微批，尾批允许不足），
与主续训段严格分离；续训段只覆盖 `shard-02/shard-03`（无晚到键），因此与基线指标严格可比。

## 四个动作与产物

| 动作 | 命令 | 主要产物 | 内容 |
| --- | --- | --- | --- |
| 位点解析 | `sites [--index pre\|post] [--index-path ...]` | `out/sites.json`、`out/sites.csv`、`out/rank_assignment.json` | 全部全局步的步块区间、排列、微批边界与逐键坐标；含重复解析指纹一致性 |
| 恢复推导 | `recover` | `out/recovery_report.md`、`out/recovery_report.json` | 恢复步/微批下界/分片偏移、rank 归属对照、重放摘要、晚到回填与窗口影响、账本结论、风险提示 |
| 账本核验 | `ledger [--pair NAME]` | `out/ledger_diff.json` | 三对账本差集、逐键分类、重叠条目、首个重叠/缺失坐标、坐标核对、期望判定 |
| 续训比对 | `compare` | `out/resume_compare.md`、`out/resume_compare.json` | 续训段 vs 基线对应段逐键顺序/集合比对、计划重放三方一致、桨频窗口指标指纹与可比性依据 |

所有命令支持 `--data-dir` 与 `--out-dir`；数据文件缺失或字段非法时以退出码 2 报错。

## 验收结果（`python3 tools/acceptance_check.py`）

独立计算器不导入 `rowing_kernel`，仅读取 `data/` 与 `out/sites.json`，按本文档规格
独立实现区间展开与 Fisher–Yates，共 33 项检查全部通过，要点：

- 192 个样本位点的键序列与坐标和内核 `sites.json` **逐样本一致**，序列指纹相同；
- 安全续训账本与抢占前账本交集为 0，并集恰为 192 个计划键 → **无重复、无遗漏**；
- 逐 rank 消费顺序与独立计划切片完全一致；
- naive 粗粒度重启 16 个重叠键，首个分歧坐标与内核 `ledger_diff.json` 互证；
- 内存截断实验可定位首个缺失位点（`ROW-B04-AM-S03-0027 @ step4/mb18/rank1`）；
- 续训段 80 键与未中断基线对应段逐键顺序一致，桨频窗口指标指纹相同；
- 9 个晚到键全部进入回填账本且未被主账本消费，恢复报告字段与账本结果对应。

`python3 -m unittest discover -s tests`：17 个用例全部通过（含 CLI 四动作临时目录冒烟与中文别名）。

## 确定性与可重复性

- 数据生成全部由固定种子 `20261202` 与固定规格派生，时间戳为固定值，不读取系统时钟；
  重复执行 `python3 -m rowing_kernel.fixtures` 产物一致。
- 位点展开是纯函数：同一 `sampling_config.json` + 同一分片索引得到相同序列指纹
  （`out/sites.json` 的 `determinism.stable_across_repeated_parsing=true`）。
- 打乱仅依赖 Python 标准库 `random.Random` 的稳定 Mersenne Twister + Fisher–Yates 调用顺序；
  恢复时必须使用同一配置文件与同一内核版本。

## 语义边界与运维提示

- 本内核的 exactly-once 保证针对**样本键消费账本**：微批级位点是恢复下界的权威依据。
  若训练运行时未在微批粒度持久化梯度累加器，优化器步 3 的部分累加梯度需由调度/训练框架
  按其语义重算整个累积窗（此时账本在该窗可能出现受控重叠），不得直接跳过；报告风险节已明示。
- 晚到补传是独立的数据修正通道：回填后应重算受影响时间窗的桨频统计与异常标签，
  并将回填段与主续训段分开评估，避免异常判定漂移。
- 抢占事件计数应与账本高水位交叉核对；不一致时以账本位点为准并人工介入。
