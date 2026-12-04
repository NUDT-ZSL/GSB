# 电池试验平台 · 预取与通信重叠内核

本机可重复运行的确定性内核：按样本消费顺序推进多级预取队列，逐训练步记录
入队/出队、队列水位、背压暂停/恢复、梯度桶就绪与通信区间、空等归因、
预取命中率与有效吞吐；支持中断检查点续训、固定输入重放与逐字节生成复现。

## 快速开始

```bash
# 一键：环境检查 -> 单元测试 -> 固定种子生成工作区 -> 四场景运行
#       -> 重放比对 -> 中断续训 -> 26 项验收 -> 生成报告
bash run/run_all.sh

# 仅重新验收（依赖已生成的 workspace/ 与 output/）
PYTHONPATH=src python3 -m battery_kernel.cli verify --workspace workspace --output output

# 单独使用 CLI
PYTHONPATH=src python3 -m battery_kernel.cli generate --workspace workspace --byte-repro
PYTHONPATH=src python3 -m battery_kernel.cli run --workspace workspace --scenario normal
PYTHONPATH=src python3 -m battery_kernel.cli run --workspace workspace \
    --scenario interrupt_mid_accum --use-config-interrupt \
    --checkpoint output/interrupt_mid_accum/checkpoint_at_interrupt.json
PYTHONPATH=src python3 -m battery_kernel.cli resume --workspace workspace \
    --scenario interrupt_mid_accum \
    --checkpoint output/interrupt_mid_accum/checkpoint_at_interrupt.json \
    --out output/interrupt_mid_accum/resume
PYTHONPATH=src python3 -m battery_kernel.cli replay --workspace workspace --scenario normal
```

也可 `python3 -m pip install -e .` 后直接使用 `battery-kernel` 命令；
不安装时 `run/run_all.sh` 与所有测试通过 `PYTHONPATH=src` 运行，仅依赖 NumPy。

## 目录结构

```
src/battery_kernel/
  generator.py    固定种子生成器：4 个场景的 .npy 分片、manifest、config、step_script
  workspace.py     工作区装载、JSON/JSONL/CSV 落盘、sha256 与目录哈希
  engine.py       单进程离散事件内核（虚拟微秒）：队列管线/背压/桶通信/快照
  accounting.py   重叠账目、命中率、空等三分类归因、瓶颈摘要、事件流/账目比对
  checkpoint.py    检查点校验（业务码拒绝续训）与快照恢复
  pipeline.py     单次运行、中断-续训、重放比对、all 编排与产物落盘
  verify.py       独立账本重建、验收断言、检查点业务码子进程测试、Markdown 报告
  cli.py          命令行入口与 BUSINESS_CODE 输出
  codes.py        业务码目录
tests/test_kernel.py  6 个自包含单元测试（生成复现/预算/背压/续训等价/业务码）
run/run_all.sh    一键复现脚本（日志在 run/logs/）
workspace/        生成器写出的输入（scenarios/<场景>/{manifest,config,step_script,shards}）
output/           逐训练步账目、时间线、摘要、检查点、重放/续训/验收报告
```

## 内置四个构造场景（主种子 20261205，场景种子由确定性派生）

| 场景 | 构造意图 | 关键验收分支 |
| --- | --- | --- |
| `normal` | 常规节奏，深预取；末桶就绪贴近反向末尾，通信尾部未完全重叠 | 步 1 冷启动队列不足；步 2–12 通信未重叠；10 次水位背压循环 |
| `tiny_memory` | 样本 4096 B、预算恰为 6 个样本（24576 B），读取快于解码 | 5 次 `MEM_BUDGET` 背压，峰值字节恰等于预算且不突破；步 1–5 归因背压未及时恢复 |
| `empty_queue` | 读取 22 ms/样本慢于步内计算，两级队列容量均为一个批 | 全部 8 步起步水位为 0，全部归因队列不足，平均命中率 0 |
| `interrupt_mid_accum` | 8 步、累积组大小 4；中断点为第 2 步（累积位置 2/4）的 `grad_bucket_1` 就绪事件 | 检查点含 1 个已完成桶与 2 个未就绪桶；续训合并 8 步与不中断运行事件/账目逐一条一致 |

## 内核语义（确定性，无随机数）

- 时间单位为整数微秒；事件堆 `(time, seq, kind, payload)` 全局定序。
- 样本严格按 `manifest.consumption_order` 推进；每个逻辑训练步消费
  `step_script.steps[*].sample_order_indices` 声明的连续切片，
  出队时断言与消费位点连续，杜绝重复/跳过。
- 队列层级、每层容量、高/低水位完全由 `manifest.queues` 声明；
  读取事件入第 0 级，相邻级间由搬运事件逐级流转，训练从最后一级整批出队。
- 背压：任一队列 `水位 >= high_watermark` 或 `已分配字节 >= memory.threshold_bytes`
  即暂停上游读取，记录时刻、依据码、当时水位/字节与消费位点；
  所有触发依据回落到恢复条件（队列 `< low_watermark`、字节
  `<= budget * resume_ratio`）后记录恢复时刻。硬门禁保证
  `已分配 + 在途预留 <= budget` 且队列不超容量。
- 通信：反向区间按脚本 `ready_offset_us` 产生桶就绪事件；只有就绪桶进入
  FIFO 通信引擎，按 `communication.batch_buckets` 成批，时长
  `latency + ceil(bytes / bandwidth_bytes_per_us)`；`comm_start >= ready_at`
  由引擎与验收双重断言，未就绪桶绝不提前发送。
- 逐步指标：`prefetch_hit_rate`（计划起点时已在末级队列的样本占比）、
  `sample_wait_us`（计划起点到实际出队）、`comm_join_wait_us`
  （反向结束到本步全部桶通信完成）、`idle_wait_us`、
  `throughput_samples_per_s`、通信重叠区间与
  `overlap_ratio_vs_comm`（桶通信区间与本步反向区间半开交集 / 通信总时长）。
- 空等归因（每步仅一类，策略写入 `config.attribution_policy`）：
  样本等待窗口与背压暂停区间相交 → `backpressure_recovery_late`；
  否则样本等待 → `queue_insufficient`；无样本等待但有通信汇合等待
  → `comm_not_overlapped`；否则 `none`。

## 中断续训与重放

- 中断阶段在声明的桶就绪事件成为堆顶、但尚未派发时拍摄完整快照
  （事件堆、各级队列引用、在途搬运/读取、消费位点、步运行时、
  桶就绪/通信状态、通信队列、背压记录），写入
  `output/interrupt_mid_accum/checkpoint_at_interrupt.json`。
- 续训先经 `checkpoint.validate_checkpoint` 校验 schema、种子、
  manifest/config/script 的 sha256、位点范围与连续性、队列引用与清单
  属性、水位计数、桶状态与“通信不得早于就绪”、事件堆类型；
  全部通过后才重建引擎并继续。
- `resume_consistency.json` 比较 `阶段一 trace + 续训 trace` 与不中断参考运行：
  域事件流 canonical 逐条比对、逐训练步 enriched 账目比对、背压记录比对、
  消费序列与 24 个桶通信调度顺序比对。
- `replay` 用同一批工作区文件全新运行，产物在 `output/<场景>_replay/`，
  `replay_comparison.json` 给出 `match` 与首个偏离步/事件类型。
- 生成器复现：同种子再生成到 `workspace/_byte_repro/`，对 27 个场景文件
  （12 个 JSON + 15 个 `.npy`）逐文件 sha256 比对，结果见
  `output/generator_byte_repro.json`。

## 业务码（续训拒绝，CLI 退出码 2 并打印 `BUSINESS_CODE=<code>`）

`CKPT_NOT_FOUND`、`CKPT_BAD_JSON`、`CKPT_SCHEMA_VERSION`、
`CKPT_SEED_MISMATCH`、`CKPT_MANIFEST_HASH_MISMATCH`、
`CKPT_CONFIG_HASH_MISMATCH`、`CKPT_SCRIPT_HASH_MISMATCH`、
`CKPT_SCENARIO_MISMATCH`、`CKPT_CURSOR_OUT_OF_RANGE`、
`CKPT_CURSOR_ORDER_GAP`、`CKPT_QUEUE_REF_INVALID`、
`CKPT_WATER_MISMATCH`、`CKPT_BUCKET_STATE_INVALID`、
`CKPT_HEAP_INVALID`、`CKPT_RECORD_MISSING`；
运行侧另有 `INTERRUPT_TARGET_MISSING`、`SCENARIO_NOT_FOUND`、
`INPUT_FILE_MISSING`、`VERIFY_FAILED`。
`output/checkpoint_refusal_tests.json` 记录 12 个子进程用例
（11 种篡改/缺失 + 1 个合法续训）全部符合预期。

## 主要输出（`output/`）

- `<场景>/step_accounts.jsonl|.csv`：逐训练步全量账目（水位、引用、
  时序区间、命中率、空等、吞吐、重叠、归因）。
- `<场景>/event_trace.jsonl`：全部域事件（read_start/enqueue/dequeue/
  step_*/compute_interval/bucket_ready/comm_scheduled/comm_done/
  backpressure_pause/resume/samples_released/run_complete）。
- `<场景>/backpressure_events.jsonl`：配对的暂停/恢复记录与依据快照。
- `<场景>/timeline.json`、`bottleneck_summary.json`、`run_summary.json`。
- `interrupt_mid_accum/`：`checkpoint_at_interrupt.json`、
  `interrupt_phase/`、`resume/`、`merged_*`、`resume_consistency.json`。
- `generator_byte_repro.json`、`run_manifest.json`、
  `verification_results.json`、`VERIFICATION_REPORT.md`。

最近一次 `bash run/run_all.sh` 结果：单元测试 6/6 通过；验收 26/26 通过；
生成器逐字节复现 True；四场景重放一致 True；中断续训整体一致 True；
12 个检查点业务码用例全部通过。
