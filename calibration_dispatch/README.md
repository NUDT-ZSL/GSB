# 光谱校准块读取派出台（calibration_dispatch）

集中校准时段，多台测量仪器把历史波长区间读取任务派发到共享块卷。本项目在
本地从零构建一个**确定性、可反复运行、可重启恢复**的派出台，仅使用
Python 3 标准库（开发/验收环境 Python 3.14，Linux/WSL Ubuntu）。

能力对应任务要求：配额声明归一为统一租户模型 → 波长/块区间映射为条带
区间并合并重叠与相邻 → 按权重与保障份额逐逻辑时刻加权公平派出 →
配额账目与低剩余标记 → 状态持久化与重启续派 → 中途追加的局部/全量
重算一致性比对 → 仪器+轮次查询接口（CLI 与 HTTP，整数业务码）。

## 快速开始

```bash
cd calibration_dispatch
./run_demo.sh            # 生成样本 -> 全量派出 -> 追加比对 -> 97 项验收 -> 查询示例
# 或分步执行：
python3 sample_generator.py            # 固定种子 20261205 生成全部样本
python3 dispatcher.py run --fresh      # 全量派出，写 dispatch_state.json 与 reports/
python3 dispatcher.py append-check     # 追加事件：局部重算 vs 全量重算
python3 acceptance_check.py            # 验收自检（临时目录，不污染正式产物）
python3 query.py -i INS-01 -r 2        # 查询某仪器某轮
python3 query_interface.py serve --port 8791   # 本地 HTTP 查询服务
```

统一入口 `python3 main.py <generate|run|append-check|query|serve|check>`。

## 目录与产物

代码与入口（同一目录）：

- `sample_generator.py`：确定性样本生成器（固定整数种子，重复生成逐字节一致）。
- `quota_normalizer.py`：配额声明归一器（权重刻度、块数单位、校验与修正清单）。
- `stripe_planner.py`：块/波长 → 条带区间映射、重叠/相邻合并。
- `scheduler.py`：加权分配、逐轮调度状态机、状态持久化、配额账目、追加比对。
- `dispatcher.py`：派出台主程序 CLI（`run` / `append-check`，省略子命令默认 `run`）。
- `query_interface.py` / `query.py`：查询接口（CLI + 标准库 HTTP 服务）。
- `acceptance_check.py`：97 项验收自检，写出 `acceptance_report.json`。
- `main.py`：统一入口；`run_demo.sh`：一键演示；`requirements.txt`：无第三方依赖说明。

生成的样本与运行产物（运行后出现）：

- `platform_config.json`：块大小 4096B、条带宽度 16 块、总量 192 块（12 条带）、
  波长 400–700nm（每条带恰好 25nm）、每逻辑轮容量 128 块。
- `stripe_metadata.json`：条带切分与每条带的波长区间分布（种子驱动）。
- `quota_declarations.json`：6 台仪器的配额声明，含异构刻度/单位与 2 条故意违规声明。
- `batch_arrivals.json`：24 个批次、6 个逻辑到达轮次；同一仪器多次出现，
  包含恰好覆盖整条带、跨条带部分重叠、完全不重叠三种形态。
- `append_events.json`：第 4 轮中途追加（INS-06 配额升版、新增 INS-07 与 4 个批次）。
- `scenarios/<guarantee_exhausted|over_cap|full_overlap>/`：三个专项样本及
  `expectations.json` 真值断言。
- `dispatch_state.json`：状态文件（租户占用、已派出批次、延后队列、逐轮记录），
  每轮提交后原子替换写入。
- `reports/merge_plan.json`：按到达轮次的合并读取计划（需求 3 产物）。
- `reports/dispatch_timeline.json`：逐轮派出顺序、分配明细、延后原因、批次终态。
- `reports/quota_ledger.json`：租户配额账目与恒等式校验。
- `reports/corrections.json` / `reports/tenant_model.json`：修正清单与归一租户模型。
- `reports/deferred_queue.json`：最终延后队列；`reports/append_compare.json`：追加比对报告。

## 关键语义约定

**几何映射**：块 `b` 属于条带 `b // 16`；批次 `[start_block, start_block+block_count)`
映射为闭条带区间 `[first, last]`。波长区间由同一份几何的块边界波长公式
`wl(b)=400 + b*300/192` 给出，并用条带半开波段 `[s_lo,s_hi)` 交叉校验，
全部样本的块映射与波长映射一致（边界点相接不算相交）。

**合并规则**：同一到达轮次内，条带区间相交或下标相邻（`lo <= cur_hi+1`）即
传递合并为一个并集组。每组记录 `before_stripe_count`（成员条带跨度之和，
重复计数）、`after_stripe_count`（并集条带数）、`saved_stripes` 与
`saved_blocks = saved_stripes × 条带宽度`（即把零散条带读取收敛为整条带读取
所消除的条带-块当量）、成员批次与仪器列表，以及形态：

- `full_overlap`：所有成员条带区间完全相同；
- `partial_intersection`：存在相交但不完全相同（组内 `pair_relations`
  逐对标注 `full/partial/adjacent/disjoint`，完全重叠与部分相交可区分）；
- `adjacent_only`：仅靠相邻链入组；`single`：独立组。

**配额归一**：权重按 `weight_raw / weight_scale` 精确归一为正整数
（如 `20/10 → 2`）；保障/上限按 `blocks / stripes(×16) / kib(×1024/4096)`
统一为块。校验 `weight>=1` 且整数、`guarantee <= cap`；违规声明按其
`correction_policy` 裁剪（权重钳到 1；保障钳到上限），修正清单逐条给出
`declaration_id/instrument/field/original/corrected/constraint/rule`。
原始声明文件不被修改，未修正声明在租户模型中保留原始值与刻度轨迹。

**逐轮调度**（轮次 = 逻辑时刻；第 1..6 轮为到达轮，之后为延后队列排空轮）：

1. 候选 = 上一轮延后队列（按原序号）+ 本轮新到达批次；按仪器编号升序处理分配。
2. 每租户申报保障量 `g_claim = min(剩余保障 G-usedG, 需求, 剩余上限 C-used)`。
   保障申报总量 ≤ 轮容量时全额先行；否则按仪器编号升序依次满足至容量耗尽。
3. 剩余容量为盈余池：对“超出保障且未到上限”的可接纳量，按归一权重
   `floor(pool*w/Σw)` 取整分配；取整余数与上限裁剪余量按仪器编号升序
   逐块补齐（`weighted_allocate`）。
4. 批次原子装箱：按仪器内序号顺序，先查 `used+count <= C`，否则
   `cap_exceeded`（终态延后）；再查 `count <= 本轮预算剩余`，否则
   `round_share_insufficient`。派出批次记录资金层级 `guarantee/surplus/mixed`。
5. 每轮输出 `dispatched_order`（全局按批次序号）与每条延后记录的原因/明细；
   账目恒等式：每轮 `Σ dispatched.block_count` 等于该轮派出批次块数之和，
   且 `Σ 租户 used` 等于各轮派出之和。

**配额账目**：每租户输出 `guarantee_blocks/cap_blocks/used_blocks/
used_guarantee_blocks/remaining_guarantee_blocks/remaining_cap_blocks/
avg_batch_blocks/over_cap_blocks/low_remaining_guarantee`。其中
`over_cap_blocks` 为因会突破上限而被拒绝的申请块数（`dispatched_over_cap_blocks`
恒为 0）；`low_remaining_guarantee = remaining_guarantee < 该仪器单批次平均申请量`。

**状态与重启**：`dispatch_state.json` 保存租户 `used_blocks`、`dispatched`
（批次→轮次）、`deferred`（含原因历史）与全部轮次记录；每轮处理完即原子落盘。
`dispatcher.py run` 在状态为 `paused/running` 时从 `next_round` 与延后队列
续跑，已派出批次以批次号为键不会重复；`--stop-after-round N` 用于制造
暂停点。验收证明“暂停-恢复”与“从头全量”的逐批次轮次、逐轮记录、租户占用
完全一致。

**追加局部重算**：`append_events.json` 中的声明版本带 `valid_from_round=4`。
`dispatcher.py append-check` 同时执行：(a) 合并全部输入从头全量；
(b) 基础样本跑到第 3 轮快照后挂载追加数据集，仅重算第 4 轮起的受影响轮次。
随后对逐批次时序、受影响轮次记录、配额账目、合并计划、最终延后队列做递归
逐项 diff，写入 `reports/append_compare.json`（`matched=true`）。

## 查询接口业务码

`python3 query.py -i INS-01 -r 2 [--workdir D] [--state PATH]`，
或 HTTP `GET /query?instrument=INS-01&round=2`（另有 `/health`）。
返回 JSON `{"code": int, "message": str, "data": {...}}`，CLI 退出码等于业务码：

| code | 含义 |
| --- | --- |
| 0 | 成功（含该轮该仪器的合并条带区间、当轮派出量、轮后剩余保障/上限） |
| 2 | 参数错误（仪器为空或轮次非正整数） |
| 10 | 仪器编号不存在（附已知仪器列表） |
| 11 | 查询轮次超出已推进轮次（附最大已推进轮次） |
| 13 | 状态文件缺失（提示先运行派出台） |
| 99 | 内部异常兜底（接口本身不抛出未处理异常） |

HTTP 服务对业务错误也返回 HTTP 200 + 业务码体，便于本地程序统一解析；
`serve --port` 可换端口（默认 8791，若被占用会给出友好提示并以码 98 退出）。

## 验收

```bash
python3 acceptance_check.py          # 97 项检查，约 1 秒
```

覆盖：两次生成逐字节一致；3 条修正记录字段精确；独立并查集真值核对 6 个
到达轮次的合并组；三类形态与成对 `full` 记录；账目恒等式与低剩余标记；
主样本 23 批派出轮次表与 B020 上限延后；三个专项场景 41 条期望
（保障用尽后的盈余加权分配、超上限拒绝同时放行小批次、全重叠/部分相交
合并）；第 3 轮暂停→恢复与全量 deep-equal 且无重复派出；追加局部/全量
五项比对全相等；查询函数/HTTP/CLI 与业务码 0/2/10/11/13；已完成状态
幂等重跑报告字节不变。结果写入 `acceptance_report.json`，全部通过时
打印 `ACCEPTANCE PASS` 并以 0 退出。

## 说明

- 所有 JSON 均以 `sort_keys=True、indent=2、末尾换行` 确定性写出；样本不含
  时间戳，固定种子下可逐字节复现。
- 调度以块为整数核算单位（与“统一块数单位”和账目恒等式一致），合并后的
  读取计划以整条带为 IO 形态；轮容量、条带宽度等均在 `platform_config.json`
  中可调，专项场景使用更小几何（128 块/8 条带、轮容量 64）。
- 本目录是 git 仓库工作区内的独立子项目，未执行任何 git 提交。
