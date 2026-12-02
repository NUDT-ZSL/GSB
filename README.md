朗读教学平台把教师端上传的录音文件经正向代理、反向代理两级转发后投递到作业队列，再由队列分发给批改服务。每逢晚间作业高峰，部分教师录音上传延迟骤增甚至丢失，运维人员看到的只有端到端失败率，无法判断问题出在正向代理出口、反向代理入口还是后端队列写入段，也无从区分是上行方向拥塞还是下行应答受阻。平台需要一套在本机离线运行的归因内核，输入按固定种子生成的录音上传请求流、代理与服务拓扑、逐链路段健康采样及连接中断事件，按逻辑时刻推进连接状态，核算每个请求上、下行各链路段的分段时延与丢弃计数，识别劣化区间，并把质量劣化唯一归因到具体链路段与方向，供运维据此调整代理或队列配置。

任务环境与准备：
使用 Python 3 运行环境，仅依赖标准库，无需额外安装第三方包。
工作目录内放置生成的代理拓扑文件、请求与事件流样本及策略声明，运行入口为本地命令行程序。

业务要求：
1. 装载代理与服务拓扑文件，其中节点含正向代理、反向代理与作业队列三类角色并携带地址与端口，链路段以有向边声明两端节点、方向属性与基准时延；装载时校验地址格式与端口取值区间，对重复节点标识、指向不存在节点的链路段、自环边和非法端口逐条记录拒绝原因并跳过，装载成功的拓扑须能建立请求到所经链路段序列的映射并在报告中给出映射结果。
2. 实现确定性事件生成器，按固定种子产出录音上传请求序列（含请求标识、教师端、文件大小、到达时刻）、各请求经正向代理与反向代理转发的连接建立、转发开始、转发完成与关闭事件，以及各链路段按逻辑时刻的健康采样；同一随机种子在重复运行与不同事件装载顺序下必须产出逐字节一致的请求流、事件流与拓扑文件。
3. 按逻辑时刻推进每条请求在正反向代理上的连接状态机，逐事件经历待建连、已建连、转发中、已完成四态，同一时刻的建连与关闭事件按事件序号定序，输出每请求的状态轨迹（含迁移时刻与触因）；若请求在转发中遭遇链路中断，须标记为中断态并冻结其已计入各段的分段时延，不得把中断后的事件倒灌回该请求。
4. 对每个正常完成的请求，按上行方向（客户端到队列）与下行方向（队列回到客户端）分别切片逐链路段时延，上行累加建连与转发传输时延、下行累加应答回传时延，并记录各段丢弃字节数；输出逐请求双向分段时延明细与双向总时延，任一请求的双向总时延须等于其所有链路段分段时延之和。
5. 基于各链路段逐时刻健康采样做滑动窗口聚合，窗口长度由策略声明给出；健康值低于阈值的连续区间标记为劣化区间。对每个质量劣化的请求按其端到端时延区间与各段劣化区间求时间重叠，结合重叠时长与该段丢弃字节比例加权形成瓶颈段排序，主因段必须落在健康采样中实际存在劣化区间的链路段上，并给出劣化方向（上行或下行）。
6. 对连接中断事件仅识别受影响请求，从最近一次持久化的逐请求链路段快照重建这些请求的链路段序列并重新核算分段时延与丢弃计数，其余请求沿用原结果；输出局部重建后的逐请求结果，并与全量重算结果逐请求逐段比对，给出差异清单；若某请求中断发生在建连阶段则不做分段核算而单独列为建连失败。
7. 提供链路质量诊断视图，可按请求标识或链路段查询该请求的上行与下行分段时延明细、各段丢弃计数、所属劣化区间与瓶颈归因结论，视图数据必须来自同一处理结果且与报告中的归因段和方向一致；对无劣化记录的请求须明确标注为未归因，不得凭空给出瓶颈段。
8. 持久化逐请求链路段快照与历史归因记录，快照整体替换时须识别版本变化并拒绝把旧版本快照与新拓扑混用，混用时报告明确的版本冲突；恢复流程须说明历史归因记录保留策略，使中断重建后仍能追溯每个请求在中断前一刻的链路段状态。

验收：
用拓扑真值与人工构造的单一代理节点突发丢弃样本核对逐段时延、丢弃计数与瓶颈段及方向，并验证中断局部重建与全量重算逐请求逐段一致。

---

## 实现与运行说明

本仓库已实现一个仅依赖 Python 3 标准库的离线归因内核，包代码位于 `attribution_kernel/`，根目录入口为 `run_attribution.py`。已生成的固定种子样本位于 `data/`，完整运行产物位于 `output/`。

**快速开始**

```bash
python3 run_attribution.py generate --output-dir data --seed 20261203 --requests 32 --teachers 6
python3 run_attribution.py validate-topology --topology data/topology.json
python3 run_attribution.py validate-topology --topology fixtures/topology_invalid.json --format json > output/topology_validation_report.json
python3 run_attribution.py run --data-dir data --output-dir output
python3 run_attribution.py query --output-dir output --request-id REQ-0006
python3 run_attribution.py query --output-dir output --edge-id e-up-fp-rp --format json
python3 run_attribution.py recover --data-dir data --output-dir output
python3 run_attribution.py history --output-dir output --request-id REQ-0005
python3 run_attribution.py acceptance --output-dir output/acceptance
python3 -m unittest discover -s tests -v
python3 scripts/acceptance_check.py
```

也可以使用模块入口：`python3 -m attribution_kernel --help`。

**目录与产物**

- `data/topology.json`：节点（教师端、正向代理、反向代理、作业队列）与有向链路段；包含地址、端口、方向和基准时延。
- `data/policy.json`：固定种子、滑动窗口长度、健康阈值、归因权重和历史保留策略。
- `data/requests.jsonl`：请求标识、教师端、文件大小、应答大小和逻辑到达时刻。
- `data/connection_events.jsonl`：每条链路段的建连开始、建连完成、转发开始、转发完成、关闭和连接中断事件；`seq` 用于同一逻辑时刻定序。
- `data/health_samples.jsonl`：各链路段逐逻辑时刻的健康值与丢包率。
- `data/interruptions.jsonl`：从事件流筛选出的中断记录。
- `fixtures/topology_invalid.json`：人工构造的非法拓扑夹具，覆盖重复节点、非法地址、非法端口、自环、悬空边、被拒源节点和非法方向。
- `output/topology_validation_report.json`：非法拓扑夹具的逐条拒绝原因报告。
- `output/analysis_result.json`：唯一规范处理结果，包含拓扑校验、路径映射、状态轨迹、逐段核算、劣化区间、归因排序、快照标识和汇总不变量。
- `output/report.md`：面向运维的中文报告。
- `output/recovery_result.json` 与 `output/recovery_comparison.json`：快照局部重建结果及与全量重算的逐请求逐段差异。
- `output/snapshots/segment_snapshot.json`：最新整体替换快照；`output/snapshots/runs/<snapshot_id>.json` 为按运行保存的不可变快照。
- `output/attribution_history.jsonl`：只追加的历史归因记录；`output/history_retention.json` 说明保留和追溯策略。
- `output/version_conflict.json`：旧快照与新拓扑版本/指纹不一致时生成的冲突报告。
- `output/acceptance/acceptance_report.json`：内置真值与重建验收结果。

**核算与归因口径**

- 事件按 `(time_ms, seq)` 排序；请求遇到第一个 `link_interrupted` 后只处理其前缀，中断后的事件不会进入该请求核算。
- 上行段时延为 `connection_established - connect_begin` 与 `forward_complete - forward_start`（中断时为中断时刻）之和；下行段时延只累加应答传输区间。
- 段丢弃字节由健康采样的 `loss_rate/drop_rate` 在实际传输区间上做确定性分段积分并取整；结果同时保存加权丢包率和积分明细。
- 滑动窗口从每个采样时刻开始，窗口长度取自策略；窗口平均健康严格低于阈值时记为低健康窗口，重叠/相接的低健康窗口合并为劣化区间。
- 归因候选只来自实际存在劣化区间的链路段。得分使用归一化端到端重叠时长和段丢弃比例：`score = w_overlap * overlap_ms / request_duration + w_drop * dropped_bytes / payload_bytes`；按得分、重叠时长、丢弃字节、时延和路径序确定性排序，唯一主因携带边方向。
- 无重叠劣化区间的请求在查询和报告中均标记为 `unattributed`；建连阶段中断标记为 `setup_failed`，不输出分段核算。

**恢复与版本策略**

- `run` 先全量分析并原子写入快照，再从该快照重建受中断影响请求，同时用原始输入做一次全量重算并比对。
- `recover` 对未受影响请求沿用 `output/analysis_result.json`，对受影响请求从快照中的 `path_edge_ids` 恢复链路段序列并重算。
- 快照包含 `topology_version` 和拓扑文件 SHA256；恢复前强制兼容检查，版本或内容指纹不一致时退出码为 `2` 并写出 `output/version_conflict.json`。
- 历史归因 JSONL 采用 append-only 策略，不覆盖旧结论；每个中断请求的中断前逐段状态保存在快照 `requests.<request_id>.pre_interruption_state`，历史记录中也保存逐段状态摘要。

**已验证验收**

- `python3 run_attribution.py acceptance` 的 17 项检查全部通过，其中人工单一代理突发样本精确核对六段时延 `[30, 210, 60, 30, 20, 10]ms`、目标段丢弃 `250` 字节、主因 `e-fp-rp-up/uplink`。
- 中断局部重建与全量重算在 12 个请求、66 个已核算段上零差异；32 请求标准样本的 4 个中断请求（含 1 个建连失败）也完成零差异比对。
- 固定种子重复生成的 7 个数据文件 SHA256 逐字节一致；打乱事件行顺序后规范分析结果一致。
- `python3 -m unittest discover -s tests -v` 的 6 个测试全部通过。
