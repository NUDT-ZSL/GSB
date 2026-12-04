# 分拨中心输送拥堵与分拣诊断内核

仅使用 Python 标准库实现的本机确定性内核，按逻辑时刻推进包裹在输送边和分拣设备上的移动，输出逐包裹行程、拥堵区间、故障改派清单、吞吐量/利用率/SLA 统计、瓶颈诊断、拓扑视图和调整重算一致性报告。

## 快速运行

```bash
# 1. 生成固定种子样本（仓库已生成默认样本）
python3 main.py generate --seed 20261205 --out samples/known_peak_seed_20261205

# 2. 校验拓扑、包裹、事件；错误带 nodes[1]/edges[3]/packages[2] 等条目编号
python3 main.py validate -i samples/known_peak_seed_20261205

# 3. 一次性生成 JSON、文本报告和 SVG 拓扑诊断视图
python3 main.py diagnose -i samples/known_peak_seed_20261205 -d artifacts/diagnosis

# 4. 仅推演并写出完整结果
python3 main.py run -i samples/known_peak_seed_20261205 -o artifacts/result.json \
  --report artifacts/report.txt --svg artifacts/network_view.svg

# 5. 调整 E_M1 容量 2 -> 4，推导受影响集合并核对局部重算与全量推演
python3 main.py adjust -i samples/known_peak_seed_20261205 \
  --outdir artifacts/adjustment_e_m1_cap4 \
  --kind edge_capacity --target E_M1 --value 4

# 6. 调整 SORT_D2 的设备优先级/队列策略
python3 main.py adjust -i samples/known_peak_seed_20261205 \
  --outdir artifacts/adjustment_d2_fifo \
  --kind device_priority --target SORT_D2 --value 1 --queue-mode fifo

# 7. 运行已知样本验收和单元测试
python3 scripts/acceptance_check.py
python3 -m unittest discover -s tests -v
```

验收命令当前包含 14 项检查：确定性重复、种子可复现、真值拥堵区间、已知 `E_M1` 瓶颈、故障影响包裹与改派、调整后完成时刻、SLA 违约清单、无故障手工时刻、无故障瓶颈区间、容量/优先级局部重算一致性和编号错误校验。

## 输入格式

输入可以是包含 `scenario.json` 的目录，也可以是包含 `topology.json`、`packages.json`、`events.json` 的目录，或单个场景 JSON。

```json
{
  "name": "晚高峰样本",
  "nodes": [
    {"id": "SRC_A", "kind": "source", "name": "A线入口"},
    {"id": "D1", "kind": "sorting", "name": "1号分拣口",
     "device": {"id": "SORT_D1", "node": "D1", "rate": 1, "capacity": 4, "priority": 1, "queue_mode": "priority"}}
  ],
  "edges": [
    {"id": "E_M1", "from": "J_MERGE", "to": "D1", "length": 12, "speed": 2, "capacity": 2}
  ],
  "packages": [
    {"id": "P001", "arrival_time": 0, "origin": "SRC_A", "destination": "D1",
     "priority": 1, "deadline": 18}
  ],
  "events": [
    {"id": "EVT_D1_FAILURE", "type": "failure", "device_id": "SORT_D1",
     "start": 12, "end": 36, "reason": "电机故障"}
  ]
}
```

- `length / speed` 得到边上的精确通行时间；内部使用 `fractions.Fraction`，避免浮点累积导致重复推演不一致。
- 边 `capacity` 是同时在途容量；边前等待队列单独记录。拥堵判定使用“在途数 + 等待数 >= 容量”。
- 设备 `rate` 是每逻辑时刻处理包裹数，服务时长为 `1 / rate`；`capacity` 是分拣口积压阈值。
- `priority` 越小优先级越高；默认严格优先级，同优先级按入队时刻、稳定 id 排序。设备支持 `priority`、`fifo`、`aging` 三种队列模式。
- `events.type` 支持 `failure` 和 `maintenance`；同一设备的重叠窗口按当前生效区间处理。
- 校验器会输出 `entry`、`item_id`、`code`、`message`，例如 `edges[2]`、`packages[3]`，并对缺失端点、非正参数、容量非正整数、目的地不可达、事件设备不存在和时间窗倒置返回错误。

## 推演与诊断语义

- 路由默认选择通行时间最短的有向路径；等时路径按边 id 序列字典序稳定选择。
- 包裹逐边记录请求时刻、进入时刻、离开时刻、通行时间和准入等待；逐节点记录到达、离开、排队开始、分拣开始/完成和排队等待。
- 故障或维护生效时，受影响设备停止开始新服务；已在设备队列中的包裹优先选择当前可达的活跃替代分拣口，绕行路径包含指定绕行边。
- 若替代分拣口不可达，包裹保留在原设备队列，窗口结束后继续处理；每条故障影响记录包含最终决定、替代设备和调整后完成时刻。
- 拥堵区间记录开始/解除时刻、持续时长、峰值在途/排队/总积压、涉及包裹和资源 id；重叠且由路由依赖或共同包裹连接的区间会归并为 `upstream_chain`，孤立区间标记为 `single_point`。
- 诊断输出各边/节点/设备吞吐量、设备利用率、排队峰值、按目的地和优先级的违约数量与平均延误，并按评分排序瓶颈边和瓶颈设备。
- 根因分为 `capacity_shortage`、`equipment_failure`、`priority_allocation`；诊断证据包含拥堵区间、利用率、故障重叠、改派路径和按优先级等待差异。

## 调整与局部重算

`sorting_kernel.recompute.recompute_adjustment(scenario, adjustment, baseline_result=...)` 会：

1. 深拷贝场景并应用 `edge_capacity` 或 `device_priority` 调整。
2. 依据调整目标、拥堵区间、连锁拥堵链、故障事件和改派路径推导 `affected_package_ids`、资源集合与时间窗。
3. 生成局部合并轨迹：受影响包裹使用调整后的确定性重算记录，未受影响包裹逐字段保留基线记录。
4. 可选运行调整后全量推演，并逐包裹比较完整轨迹；若发现推导闭包外仍有变化，会自动扩展依赖闭包。
5. 输出调整前后瓶颈排序、根因、SLA 和按优先级等待分布差异。

CLI 的 `adjust` 命令会写出 `baseline_result.json`、`adjusted_scenario.json`、`adjusted_result.json`、`local_recompute_trajectories.json`、`recompute_report.json`、`diagnosis_diff.json`、`adjusted_report.txt` 和 `adjusted_view.svg`。

## 样本真值

默认种子 `20261205` 的样本包含：

- 已知容量瓶颈边 `E_M1`（`J_MERGE -> D1`，长度 12、速度 2、容量 2、通行 6）。
- 已知故障 `EVT_D1_FAILURE`：`SORT_D1` 在逻辑时刻 `[12, 36)` 停机，`P001`–`P008` 全部改派到 `SORT_D2`。
- `samples/known_peak_seed_20261205/truth.json` 附带拥堵区间、故障影响、调整后完成时刻、违约清单和无故障手工核算时刻。
- 无故障手工基线中，`P001` 在 `D1` 的到达/分拣开始/完成分别为 `14/14/15`，`P008` 为 `33/33/34`；验收脚本会移除事件后重新推演并逐项核对。

## 目录

- `sorting_kernel/model.py`：数据模型、精确时间与 JSON 序列化。
- `sorting_kernel/validation.py`：加载、编号校验和归一化。
- `sorting_kernel/routing.py`：确定性最短路与替代分拣口选择。
- `sorting_kernel/simulator.py`：事件驱动推演、拥堵追踪和故障改派。
- `sorting_kernel/diagnostics.py`：统计、SLA、瓶颈根因和调整差异。
- `sorting_kernel/generator.py`：固定种子样本与人工真值。
- `sorting_kernel/recompute.py`：调整、影响域和局部/全量一致性核对。
- `sorting_kernel/view.py`：文本报告与 SVG 拓扑视图。
- `sorting_kernel/acceptance.py`：已知样本验收。
- `main.py`：CLI 入口。
- `tests/test_kernel.py`：单元与回归测试。
- `scripts/acceptance_check.py`：验收脚本入口。

所有结果均由确定性排序和稳定 tie-break 产生；同一输入重复运行不会使用当前时间、随机数或环境状态。
