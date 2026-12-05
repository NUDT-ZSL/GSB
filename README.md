海洋观测网络的训练协调员在每个夜间训练轮次中，需要让各浮标站点把本地训练得到的模型更新上传到中心节点聚合。偏远站点的链路速率低、平均时延高，同样大小的更新往往要花数倍时间才能传完；若统一设定截止时刻，这些站点长期被排除在聚合之外，模型逐渐偏向近岸站点。协调员手上有各站点的链路速率、平均时延与在线窗口画像，每轮的候选站点集合、每轮上传预算与各站点更新大小，需要先推算每个站点本轮预计的上报完成时刻与预算占用，再在预算内编排参与集合与上报窗口，随后推进聚合窗口，对已到达的更新做加权聚合，对迟到与缺失的更新逐条给出裁决与归因，并把逐轮账目与轮次快照留存下来以便中断后续算。

任务环境与准备：
准备 Python 3 运行环境，并安装 NumPy 用于加权聚合计算；SQLite 使用 Python 标准库 sqlite3 访问本地数据库文件。
在空工作区中建立程序入口，使用固定种子生成本地确定性样本，不依赖网络或外部浮标数据，全部在 Linux（WSL Ubuntu）本机执行。

业务要求：
1. 实现确定性上报事件生成器：按固定种子产出浮标站点清单（站点编号、链路速率、平均时延、在线窗口起止）、逐轮候选站点集合、每轮上传预算配置，以及逐条上报事件（上报开始时刻、完成时刻、更新大小、丢失标记）；同一固定种子必须生成逐字节相同的序列化事件流，供后续各阶段重复消费。
2. 按每个候选站点的链路速率、平均时延与本轮更新大小推算其上报预计完成时刻与预算占用，输出逐站点的估算明细；对更新大小超出站点在线窗口内可传输量的站点判定为本轮不可行，并给出不可行原因，不编造完成时刻。
3. 在每轮上传预算约束下构造可行参与站点集合与上报窗口分配：结合预计完成时刻与预算占用决定站点取舍与窗口先后，使分配结果不超出该轮预算，并对被排除的候选站点给出排除依据（预算不足、窗口越界或不可行）。
4. 推进逐轮聚合窗口：窗口结束时收集已到达的有效更新，按各更新携带的样本权重做加权聚合，输出聚合结果、参与账目与窗口内有效更新集合；权重合计为零的轮次须显式标记为空聚合而不是返回零向量。
5. 对迟到与缺失更新执行容错裁决：依据迟到幅度、站点历史纳入比例与更新是否携带有效载荷判定是否补入聚合，记录每条未纳入更新的归因（迟到超窗、载荷缺失、窗口已结算或预算拒绝），并汇总迟到比率与缺失比率。
6. 输出每轮预算占用账目与参与账目，逐轮列出预算额度、已分配额度、实际占用额度、参与站点数、纳入更新数与未纳入数，账目须能解释分配额度与实际占用之间的差额来源，差额无法归因的作为对账不平项单独输出。
7. 将轮次进度、已聚合轮次、参与清单与预算账目写入 SQLite，在中断后从最近轮次快照续算剩余轮次；续算须识别已结算轮次而不重复计入其更新，且续算账目与不中断连续运行逐轮一致。
8. 实现独立加权聚合核算模块，按裁决后的有效更新集合重新计算每轮聚合结果作为基准，逐轮比对内核输出的聚合向量与参与账目，超出容差时报告偏差来源（窗口裁剪、容错纳入或权重归一），并输出浮标级纳入比例统计供协调员复核偏远站点是否被系统性排除。

验收：
以固定画像核对参与集合不超上传预算且账目守恒，用构造的迟到缺失样本判断容错裁决与归因，以独立加权聚合核算和快照续算逐轮一致复验聚合结果。

---

## 交付实现与运行说明

本仓库已实现上述全部要求，纯 Python 3 + NumPy + 标准库 `sqlite3`，无网络依赖，全部样本由固定种子 `20261206` 确定性生成。

### 快速运行

```bash
python3 -m pip install -r requirements.txt   # 仅需 numpy（环境已具备时可跳过）
python3 main.py generate                     # 生成 data/scenario.json 与 data/event_stream.jsonl
python3 main.py run                          # 全量 12 轮：估算→调度→聚合→裁决→账目→SQLite→报告
python3 main.py verify                       # 独立加权核算 + 浮标纳入比例复核
python3 main.py selftest                     # 7 项验收自检（含构造样本与续算一致性）
python3 -m pytest -q                         # 16 个 unittest/pytest 用例
bash run_demo.sh                             # 一键串起 generate/run/verify/selftest

# 中断与续算（真实进程级演示）
python3 main.py run --stop-after 5           # 处理 0..4 轮后提交快照并退出
python3 main.py run --resume                 # 从 SQLite 最近快照续算 5..11 轮
```

### 代码结构（`ocean_fl/`）

- `scenario.py`：固定种子画像/候选集/预算/逐条事件生成；canonical JSONL 事件流与 SHA256，同种子逐字节相同。
- `estimation.py`：`T = size/rate + avg_latency`、最早完成时刻、窗口可传输量；容量/ETA 越界判不可行并给原因。
- `scheduler.py`：风险优先（截止 slack 升序）+ 历史公平 + 长传输优先的确定性贪心；预算与窗口双重校验，排除依据为 `infeasible` / `window_out_of_bounds` / `budget_insufficient`。
- `aggregation.py`：NumPy 加权平均内核；空集或权重和 ≤ 0 时返回 `empty=True, vector=None`（不返回零向量）。
- `adjudication.py`：迟到/缺失裁决纯函数；四类归因 `late_beyond_window` / `payload_missing` / `window_settled` / `budget_rejected`；容错补入需同时满足迟到 ≤ 180s 且站点历史纳入比例 ≥ 0.5；含历史比例跟踪与迟到率/缺失率汇总。
- `ledger.py`：逐轮预算额度/已分配/实际占用/参与/纳入/未纳入账目；差额恒等式 `A = O + 传输丢失 + 载荷缺失 + 大小偏差 + 不平残差`，残差非零即输出对账不平项。
- `persistence.py`：SQLite 表 `rounds`（含完整快照 JSON）、`station_rounds`、`budget_ledger`、`run_state`；单轮事务提交，续算只读取 `settled` 轮快照重建历史，不重复计入。
- `verification.py`：独立纯标准库 `math.fsum` 重算基准，逐轮比对内核向量与账目；量化 `window_clipping` / `fault_tolerance_inclusion` / `weight_normalization` 三类偏差来源；输出浮标级与梯队纳入比例。
- `pipeline.py` / `cli.py` / `acceptance.py`：编排、命令行与验收自检。

### 主要产物

- `data/event_stream.jsonl`（规范化事件流）、`data/scenario.json`、`data/event_stream.sha256`、`data/ocean_fl.db`
- `outputs/round_records.json`：逐轮完整记录（估算、计划、逐站点裁决、两次聚合、账目）
- `outputs/verification_report.json`：独立核算比对、偏差来源、浮标/梯队纳入统计
- `outputs/round_ledger.csv`、`outputs/estimation_details.csv`、`outputs/station_rounds.csv`、`outputs/station_inclusion_stats.csv`
- `outputs/report.md`：人可读逐轮账目、归因计数与公平性复核表；`outputs/acceptance_check.json`：自检结构化结果

### 验收对照

- 预算守恒：所有轮次 `allocated ≤ budget`，计划/裁决/对账三类守恒均为真，`unreconciled_bytes` 合计为 0（见 `selftest` 的 `end_to_end_ledger_conservation`）。
- 构造样本：`tests/test_ocean_fl.py::TestAdjudicationConstructed` 与 `acceptance.check_constructed_adjudication` 覆盖准时、小幅迟到+高历史补入、历史不足/超 grace 拒绝、超结算时刻、丢失、空载荷、预算拒绝、不可行映射。
- 续算一致：`snapshot_resume_matches_uninterrupted_round_by_round` 与 `TestEndToEndAndResume` 证明中断 5 轮后续算的逐轮快照与不中断运行 canonical 完全一致，且 `station_rounds` 无重复。
- 独立核算：内核与 `math.fsum` 基准最大绝对误差约 `3e-16`（容差 `1e-9`），12 轮全部通过。
