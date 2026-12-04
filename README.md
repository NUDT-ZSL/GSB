桥梁健康监测服务按副本组部署，应变、位移、振动三类传感器持续上传事件；服务弹性伸缩带有冷却与稳定窗口，窗口内若有传感器事件实际到达则当前伸缩决策应保留，否则需回滚重审。运维员在冷却窗口里反复扩缩容，却拿不到窗口内到底有没有传感器事件、事件来自哪类设备、是否恰好压在窗口边界上的账目，也不敢据此回滚或保留决策。各传感器设备时钟互不同步且存在漂移，事件时间戳只有按设备时钟读出，必须先把多源事件映射到统一时间基，再按稳定窗口切分统计覆盖；同一批事件在时钟偏差修订后，要能定位到唯一一个发生分歧的窗口。工作区从零搭建，全部样本由确定性生成器在本地产出。

任务环境与准备：
准备 Python 3 运行环境，全部样本与参数由仓库内置的固定种子生成器产出，不使用任何第三方包和外部服务。
在仓库根目录提供可执行的本地程序入口，按种子与参数生成事件流与伸缩决策记录，并输出偏差估计表、窗口覆盖账目、裁决结果与诊断视图的数据文件。

业务要求：
1. 从生成的桥梁传感器事件工程中解析应变、位移、振动三类事件，按设备标识与事件原始时间戳建立逐设备有序事件序列；对同一设备同刻重复事件保留到达序号，对时间戳回退的乱序事件按到达序标注待校正，输出规范化事件序列与异常标注清单。
2. 依据事件中携带的往返时延样本与参考锚点事件，估计每台设备相对统一时间基的时钟偏差；偏差估计须给出取值与不确定区间，锚点稀疏或时延离散过大的设备标为低置信度并保留原始时间戳参与后续统计，输出逐设备偏差估计表。
3. 按估计偏差把事件时刻映射到统一时间基，对低置信度设备给出偏差区间下的时刻区间；以统一时间基按稳定窗口切分事件，统计每个窗口内到达事件数、三类设备分布与窗口起止时刻，输出逐窗口覆盖账目。
4. 对每条伸缩决策定位其所在稳定窗口，依据窗口内事件覆盖计数做出保留、回滚或证据不足三类裁决，并输出触发裁决的事件计数、设备类型构成与所用偏差估计来源。
5. 识别未落入任何稳定窗口、落在窗口起止边界上以及时刻区间跨越窗口边界的事件，列为未覆盖事件清单，按无窗口、边界跨窗、低置信度跨窗三类原因归类，并给出其映射后时刻与所属设备。
6. 在修订某台设备的时钟偏差后，仅重算受该设备事件影响的稳定窗口覆盖计数与涉及伸缩决策的裁决，输出被重算窗口集合与受影响决策列表；再与全量重算逐窗口比对，定位首个分歧窗口及其覆盖计数差异。
7. 内置固定种子的确定性生成器，产出含已知时钟偏差真值、事件时刻真值、故障域无关的传感器事件流、伸缩决策记录与稳定窗口参数，同一份种子与参数重复构造出的样本逐字节相同，供上述解析、偏差估计与覆盖裁决反复核对。
8. 提供逐窗口与逐伸缩决策的诊断视图，展示窗口内到达事件明细、被排除为未覆盖的事件与原因、以及裁决所依赖的偏差估计表项，使运维员能据此说明某次伸缩决策为何被保留或回滚。

验收：
以生成器内嵌的偏差与事件时刻真值核对偏差估计及窗口覆盖计数，用边界与漂移样本检查裁决分支，并验证偏差修订后局部重算与全量重算逐窗口一致。

## 本地实现与运行

本仓库已从零实现为 Python 3 标准库程序，不依赖第三方包或外部服务。根目录入口为可执行文件 `main.py`：

```bash
python3 --version
./main.py run --seed 20261205
```

`run` 会依次完成：固定种子生成样本、解析规范化、时钟偏差估计、统一时间映射、窗口覆盖、决策裁决、定向偏差修订、局部/全量重算对照和真值验收。默认输入目录是 `data/generated/`，默认输出目录是 `output/`。

也可以分步执行：

```bash
./main.py generate --seed 20261205 --data-dir data/generated
./main.py analyze --data-dir data/generated --output-dir output
./main.py verify --seed 20261205 --output-dir output
python3 -m unittest discover -s tests -v
```

可选 `--params-file custom-params.json` 传入 JSON 参数覆盖；`data/generated/parameters.json` 本身就是完整参数样例。

修订实验可通过参数指定另一台设备和偏差：

```bash
./main.py analyze \
  --data-dir data/generated \
  --output-dir output-revision \
  --revision-device STRAIN-S02 \
  --revision-bias -2520
```

## 关键口径

- 统一时间基为参考控制器时钟的毫秒时间戳；设备映射公式为 `mapped_time_ms = device_timestamp_ms - point_bias_ms`。
- 时钟估计使用参考 RTT 锚点的最低往返时延时钟滤波样本，并按 RTT 非对称界、偏移离散度、锚点稀疏度和漂移余量给出不确定区间。
- `DISP-D02` 只有 3 个锚点且 RTT/偏移离散大，被标为 `low`；其事件保留原始时间戳和点映射，同时输出 `[mapped_time - uncertainty, mapped_time + uncertainty]`，不作为唯一可靠覆盖证据。
- 稳定窗口默认时长 `120000 ms`、起点间隔 `180000 ms`、共 10 个窗口；窗口间 60 s 间隔对应冷却/ settle 间隙。
- 窗口覆盖主账目采用严格内部时刻 `start < mapped_time < end`；恰好落在边界的事件进入未覆盖清单并标记 `boundary_cross_window`，避免边界约定造成隐性计数。
- 裁决规则：
  - `retain/保留`：窗口内至少有一个高置信且未被区间边界污染的严格内部事件。
  - `insufficient_evidence/证据不足`：没有可靠内部事件，但存在精确边界事件或低置信区间跨窗候选。
  - `rollback/回滚`：窗口内可靠计数为 0，且没有边界或不确定候选。
- 决策时刻按半开区间 `[start, end)` 定位窗口；`DEC-007` 恰好位于 `W03` 起点。

## 内置场景

默认种子 `20261205` 生成 6 台设备、三类传感器、232 条到达事件、55 个时钟锚点样本和 15 条伸缩决策。样本刻意包含：

- 6 组同设备同刻重复事件，重复记录保留全局到达序号。
- 每台设备的到达序相邻乱序交换，产生时间戳回退和 `pending_correction` 标注。
- 6 台设备的已知 `bias_ms` 与 `drift_ppm` 真值，写入 `data/generated/ground_truth.json`。
- `W03` 中 `STRAIN-S02` 的修订哨兵事件位于窗口起点；基线为边界待裁定，将该设备偏差从 `-2370 ms` 修订为 `-2520 ms` 后，事件映射到 `W03` 内部 `+150 ms`。
- 因而基线相对修订结果只有 `W03` 覆盖计数 `0 -> 1`，首个且唯一分歧窗口为 `W03`；`DEC-007`、`DEC-008` 从证据不足变为保留。
- `W04` 只有高置信边界事件，触发边界证据不足；`W05` 只有 `DISP-D02` 低置信跨窗事件；`W06` 完全无事件，`DEC-011`、`DEC-012` 触发回滚。
- 窗口间隙和时间范围外另有 9 个 `no_window` 事件。

## 主要产物

输入样本位于 `data/generated/`：

- `parameters.json`：种子、窗口、冷却和置信度参数。
- `device_registry.json`：设备与传感器类型注册。
- `stable_windows.json`：统一时间基下的稳定窗口。
- `sensor_events.jsonl`：按全局到达序排列的原始传感器事件。
- `clock_anchors.jsonl`：RTT 参考锚点交换样本。
- `scaling_decisions.jsonl`：扩缩容决策记录。
- `ground_truth.json`：时钟真值、事件真实时刻、真值窗口账目和预期裁决。
- `generation_manifest.json`：生成计数与文件清单。

分析产物位于 `output/`：

- `device_sequences.json`：逐设备有序事件序列及重复/回退事件 ID。
- `normalized_events.csv` / `normalized_events.json`：规范化序列、异常标志、偏差来源、映射时刻和区间。
- `anomaly_list.csv` / `anomaly_list.json`：重复时间戳与时间戳回退异常清单。
- `clock_bias_estimates.csv` / `clock_bias_estimates.json`：偏差点估计、不确定区间、置信度和真值核对列。
- `window_coverage.csv` / `window_coverage.json`：逐窗口总数、三类分布、设备分布、边界/跨窗计数和事件明细。
- `decision_verdicts.csv` / `decision_verdicts.json`：每条决策的窗口、裁决、触发计数、构成、候选和偏差来源。
- `uncovered_events.csv` / `uncovered_events.json`：无窗口、边界跨窗、低置信度跨窗清单。
- `revision_recompute.json`：重算窗口、受影响决策、局部/全量对照和首个分歧窗口。
- `revision_window_comparison.csv`、`revision_affected_decisions.csv`：修订对照表格。
- `diagnostic_views.md` / `diagnostic_views.json`：逐窗口和逐决策诊断视图。
- `verification_report.json`：真值核对、分支检查、确定性字节复现和修订一致性报告。

## 验收方式

运行 `./main.py run` 后，`output/verification_report.json` 中 6 项检查应全部通过；`python3 -m unittest discover -s tests -v` 应运行 10 个测试并全部通过。相同种子和参数重复生成时，`data/generated/` 中所有文件的 SHA-256 清单逐字节一致。
