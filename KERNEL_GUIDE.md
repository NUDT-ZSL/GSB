# 索道沿线视觉监控编排内核（ropeway_kernel）

面向“终端事件流乱序补传 + 训练节点周期性回收”场景的本机、可反复运行的编排内核。
仅使用 Python 3 标准库（开发验证版本 Python 3.14，语法兼容 3.10+），无需安装第三方包。

## 快速运行

```bash
# 一条命令：固定种子生成输入 → 分片/通信/重排规划 → 四个验收案例 → 磁盘复核
python3 ropeway_kernel.py all
# 或
bash scripts/run_demo.sh

python3 ropeway_kernel.py selftest     # 隔离临时目录端到端自检 + 两次生成字节一致性
python3 ropeway_kernel.py verify       # 仅从 outputs/ 落盘产物重新执行 16 项验收检查
python3 ropeway_kernel.py generate --seed 20261208
python3 ropeway_kernel.py run
python3 ropeway_kernel.py validate-config \
    --config outputs/generated/shard_config_invalid.json   # 期望退出码 2 并输出业务码
python3 -m ropeway all                 # 等价入口
```

不带子命令时 `python3 ropeway_kernel.py` 默认执行 `all`。所有产物确定性覆写，重复运行逐字节一致
（已用 sha256 快照比对验证）。

## 目录结构

```
ropeway_kernel.py            # 内核入口（argparse 子命令）
ropeway/
  generator.py                # 固定种子生成事件流/补传片段/台账/参数/分片配置/抢占序列
  util.py                    # 确定性哈希/RNG、JSON/JSONL、业务码与异常
  sharding.py                # 要求1：张量并行轴×数据并行副本分片、闭合/越界校验与业务码拒绝
  comm.py                    # 要求2：梯度规约组、参数广播组、逐轮节点对、粒度-预算权衡
  ordering.py                # 要求3：(event_ts, arrival_seq) 重排、微批/步/DP 分配
  ledger.py                  # 追加式消费账本 + 一次性绑定守卫（重复步声明拒绝）
  bounds.py                  # 要求4：累积中断时的安全续训下界与不变量校验
  state.py                   # 确定性参数/Adam 动量方差状态与更新（用于对齐证明）
  checkpoint.py              # 要求5：分片检查点保存、校验和/位点/成员审计
  reference.py               # 要求7：独立参考位点计算器 + 逐样本分歧归因
  recovery.py                # 要求6：重建通信组、迁移 diff、选择性重载、重算闭包
  simulation.py              # 规划阶段 + mid/backfill/migration/audit 四个案例回放
  report.py                  # 从磁盘产物执行验收并生成 Markdown/JSON 报告
  cli.py / __main__.py       # 命令行分发
scripts/run_demo.sh          # 一键演示脚本
outputs/
  generated/                 # 固定种子输入（含 seed_manifest.json  sha256 清单）
  kernel/                    # 共享规划产物与参考核对
  cases/<case>/              # 每个恢复点条件下的下界/检查点/审计/恢复/对齐产物
  verification_report.md     # 验收报告（16/16 PASS）
  verification_report.json
  run_manifest.json
```

## 固定输入与刻意构造的验收条件

种子 `20261208`。生成规模：5 个参数张量（共 2192 个元素）、6 个终端、144 个事件、
4 个补传片段、3 个抢占事件、6 个 worker 节点 + 2 个备用节点 + 1 个归档节点。

- 几何配置：`dp_size=3`、`tp_size=2`、`microbatch_size=4`、`accumulation_steps=4`，
  每个优化步消耗 `K*D*M = 48` 个样本、12 个微批；144 个样本恰好 3 个完整步。
- `BF-CROSS`（T05，规范序号 42–59）刻意跨越规范样本下标 48（步 0/步 1 边界），
  重排后其样本分别绑定到 `step_index=0`（6 个）与 `step_index=1`（12 个），用于“补传跨步”。
- `PRE-01` 在开步 `step=1` 完成 2/4 个累积槽后触发集群级暂停（累积中间），全部分片可紧急落盘。
- `PRE-02` 同坐标回收 `node-w03`（显式绑定 `(tp=0,dp=1)` 的 5 个参数分片），
  替换为 `node-spare-01`；`PRE-03` 在 `step=2` 同构回收 `node-w05`（`(tp=0,dp=2)` 的 5 片），
  替换为 `node-spare-02`。
- `shard_config_invalid.json` 含两类缺陷：`vision.stem.conv.weight` 三片下标闭合到 15
  （轴长 16，`E_SHARD_INDEX_NOT_CLOSED`）且 `tp_size` 声明不一致；
  `head.cls.weight` 的 `tp=1` 片 `[8,24)` 超出轴长 16（`E_SHARD_RANGE_OUT_OF_BOUNDS`），
  并连带产生 placement 缺失等共 10 条带分片标识的拒绝记录。

## 核心语义约定

1. **分片标识**：`{param_name}.tp{t}.dp{d}`，持有参数沿 TP 轴的半开区间 `[axis_start, axis_end)`
   的切片；逐片记录归属节点、起止下标、轴长、张量总元素数与切片元素数。
2. **重排与一次性绑定**：排序键 `(event_ts, arrival_seq, canonical_index, event_id)`；
   微批 `b` 映射 `step=b//(K*D)`、`dp=(b%(K*D))//K`、`slot=(b%(K*D))%K`。
   每个 `event_id` 只有唯一规范绑定；同一补传重复推送幂等跳过，
   若尝试把同一样本声明到另一个优化步，账本以 `E_LEDGER_DUPLICATE_SAMPLE` 拒绝
   （案例中 18/18 次冲突声明全部被拒）。
3. **安全下界（保守边界）**：抢占发生在开步 `g` 的第 `c` 个槽之后时，已提交步为 `g-1`
   （不可回退）；全局步下界为 `g`，微批下界为开步窗口首微批，分片内样本偏移为开步起点。
   因梯度累积器不入库，重算闭包为开步内已处理的 `[0,c)` 槽（每 DP 2 个微批/8 样本），
   重放后从槽 `c` 继续。下界不变量由 `bounds.check_bound_invariants` 校验。
4. **检查点**：每个分片保存参数 `theta`、Adam 动量 `momentum_m`、方差 `variance_v`、
   优化器步与通信组成员，并带 `state_sha256`。提交点写版本化
   `checkpoints/durable/step_<g>/<shard>.json`；抢占时写 `checkpoints/emergency/...`。
   审计校验文件存在、校验和、通信组成员完整、位点不越过已消费区间、`opt_step` 与提交前沿一致；
   缺失/错乱分片标记 `non_resumable` 并给出业务码与原因。
5. **恢复与对齐**：重建 RED/BCAST 组并按 `(param,tp,dp)` 比较节点归属，
   仅对 owner 变化的分片生成 `reload_action`（从最近 durable 检查点重载）与重算闭包；
   未迁移分片保留内存累积器。内核用同一确定性梯度函数 `grad(shard_id, mb_index)` 驱动
   “无中断理想轨迹”与“抢占-恢复轨迹”，逐分片比较 `theta/m/v`：四个案例最终最大绝对差均为 `0.0`。
6. **粒度权衡**：对 `tp∈{1,2,4}` 分别构建映射并计算每步 round-slot 数
   `P*T*3*(D-1)`（30/60/120；预算 80）、边数（70/140/280）、抢占节点爆炸半径与
   重算计算量/重载元素数，按 `0.5*通信归一 + 0.5*回退归一` 打分。`tp=2` 以 60/80 预算
   将 `node-w03` 回退重算量从 4384 降到 2192、重载元素从 6576 降到 3288，且避免 `tp=4` 超预算，
   故为选定粒度；`granularity_evaluation.json` 含预算敏感性表与选择理由。

## 要求与验收映射

| 任务要求 | 主要产物 |
| --- | --- |
| 1 分片切分与业务码拒绝 | `outputs/kernel/shard_mapping.json`、`config_validation.json`、`invalid_config_rejection.json`；命令 `validate-config` |
| 2 通信组/逐轮节点对/粒度理由 | `outputs/kernel/comm_plan.json`、`granularity_evaluation.json` |
| 3 乱序重排/微批分配/逐样本位点/跨步不重复 | `outputs/kernel/microbatch_plan.json`、`per_sample_records.json`、`consumption_ledger.jsonl`；`cases/backfill_cross_step/ingestion_report.json` |
| 4 安全续训下界 | `cases/mid_accumulation/lower_bound.json`、`cases/node_migration/lower_bound_PRE-02/03.json` |
| 5 分片检查点与可续训校验 | 各案例 `checkpoints/`、`checkpoint_audit.json`、`emergency_audit_PRE-*.json`、`cases/checkpoint_audit/` |
| 6 重建组/迁移/选择性重载/闭包/对齐 | `cases/node_migration/recovery_plan_PRE-02/03.json`、`resume_alignment.json`；mid/backfill 的 `resume_alignment.json` |
| 7 独立参考计算器与首个分歧归因 | `outputs/kernel/reference_check.json`、`shard_interval_reference_check.json`、`divergence_detector_selftest.json` |
| 8 固定种子可复核生成 | `outputs/generated/seed_manifest.json`（每文件 sha256）；`selftest` 字节一致性 |
| 验收总览 | `outputs/verification_report.md` / `.json`（16 项检查）、`outputs/run_manifest.json` |

## 业务码表

`E_SHARD_UNKNOWN_PARAM`、`E_SHARD_RANGE_OUT_OF_BOUNDS`、`E_SHARD_INDEX_NOT_CLOSED`、
`E_SHARD_SLICE_OVERLAP`、`E_SHARD_SLICE_EMPTY`、`E_SHARD_TP_SIZE_MISMATCH`、
`E_PLACEMENT_NODE_UNKNOWN`、`E_PLACEMENT_MISSING`、`E_PLACEMENT_DUPLICATE`、
`E_LEDGER_DUPLICATE_SAMPLE`、`E_CHECKPOINT_MISSING`、
`E_CHECKPOINT_POSITION_BEYOND_CONSUMED`、`E_CHECKPOINT_POSITION_DISORDER`、
`E_CHECKPOINT_CHECKSUM_MISMATCH`、`E_CHECKPOINT_GROUP_MEMBERS_MISSING`、
`E_RECOVERY_SHARD_BLOCKED`。

## 复现说明

- 固定种子仅通过 `--seed` 或 `SEED` 环境变量（演示脚本）修改；所有随机数来自
  `sha256(seed/stream, ...)` 派生的整数种子，不依赖进程内 `hash()` 盐值或墙上时钟。
- 每次 `all` 先重写 `outputs/generated/` 再重建 `outputs/kernel/` 与 `outputs/cases/`
  （案例目录先清空），因此可在同一输入上比较不同恢复点条件的结果。
- 验收脚本 `verify` 不依赖内存状态，全部从落盘 JSON/JSONL 重新加载并复核；
  退出码 0 表示 16 项检查全部通过。
