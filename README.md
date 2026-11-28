# 高校公共实验平台故障事件压缩与溯源内核

本仓库实现一个完全离线、固定种子可复现的 Python 内核：读入本地生成的监测事件流与实验室/网关/仪器组无向拓扑，按时序窗口压缩故障事件，推演簇内传播路径与源头候选，并把每条原始事件的归并映射持久化到 SQLite，支持逐簇反查与晚到事件重算审计。

内核不连接真实仪器、外部数据库或线上服务。运行时只依赖 Python 3、NumPy（数值距离矩阵）和标准库 `sqlite3`。除 NumPy 外无需安装第三方包。

## 环境准备

```bash
cd /home/liang/feedback/uid42a8691e-default-528
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

已使用 Python 3.14 + NumPy 2.5 + SQLite 3.46 验证。Python 3.10 及以上均可。

## 快速运行

生成 clean、类型冲突、拓扑断裂三组固定种子样本，运行 clean 样本，打印逐簇回溯报告，并核对两个故障变体：

```bash
python main.py demo --seed 42 --out artifacts/demo
```

主要产物：

```text
artifacts/demo/samples/clean/{events.json,topology.json,manifest.json}
artifacts/demo/samples/type_conflict/...
artifacts/demo/samples/topology_break/...
artifacts/demo/run/analysis.json          # 簇、聚合、传播、拆分、晚到重算全量结果
artifacts/demo/run/timeline.json          # 每个簇只出现一次的时间线
artifacts/demo/run/timeline_lanes.json    # 实验室/仪器组/连片网关泳道索引
artifacts/demo/run/mapping.json           # 事件->簇、簇->事件、簇内到达顺序
artifacts/demo/run/analysis.sqlite        # 归并映射与回溯索引
artifacts/demo/run/input_validation.json  # 输入核对与具体事件/边定位
artifacts/demo/run/run_validation.json    # 覆盖率、聚合/路径复算、批处理一致性
artifacts/demo/run/trace_report.txt       # 逐簇回溯核对报告
artifacts/demo/demo_summary.json          # clean 结果与故障变体核对摘要
```

## 常用命令

```bash
# 生成固定种子样本；variant 可为 clean / type_conflict / topology_break
python main.py generate --seed 42 --variant clean --out artifacts/sample

# 执行压缩、溯源、SQLite 持久化并打印报告
python main.py run \
  --events artifacts/sample/events.json \
  --topology artifacts/sample/topology.json \
  --out artifacts/run --seed 42 --variant clean

# 只打印摘要，不打印完整逐簇报告
python main.py run --events ... --topology ... --out ... --summary-only

# 重新打印已保存报告的核对结果
python main.py report --run-dir artifacts/demo/run

# 只做输入核对；失败时返回非零并定位事件或拓扑边
python main.py verify \
  --events artifacts/demo/samples/topology_break/events.json \
  --topology artifacts/demo/samples/topology_break/topology.json
```

也可使用样本生成入口：

```bash
python generate_samples.py --seed 42 --variant clean --out artifacts/sample
python -m kernel generate --seed 42 --variant topology_break --out artifacts/broken
```

## 数据契约

`events.json` 是事件数组，每条事件包含：

- `event_id`、`node_id`、`node_kind`：事件与仪器/网关标识
- `lab_id`、`group_id`：所属实验室与仪器组
- `event_type`：`startup`、`shutdown`、`reading_limit`、`thermal_anomaly`、`transport_interrupt`、`calibration_due`、`retransmit`、`calibration_action`、`recovery_confirm`
- `event_time`、`arrival_seq`：真实事件时间与到达序号（二者刻意不完全一致，用于晚到与乱序）
- `value`、`duration`：数值与持续时长

`topology.json` 是唯一计算输入，包含 `labs`、`gateways`、`groups`、`instruments`、无向 `edges`，以及 `window_width` 与 `similarity_threshold`。所有拓扑边都带稳定 `edge_id`，核对失败可直接定位到具体边。

## 算法要点

1. **时间窗口**：以 `floor(event_time / window_width)` 分桶；窗口宽度可由拓扑或 `--window-width` 配置。窗口内事件按 `(event_time, arrival_seq, event_id)` 规范化排序。
2. **距离模型**：`0.50 * 拓扑距离归一化 + 0.30 * 类型不一致惩罚 + 0.10 * 数值相对差`。拓扑不连通为无穷大；因此不同实验室且无网关路径的事件不可能在聚类阶段合并。
3. **凝聚式聚类**：窗口内使用完全链接（complete linkage），候选簇间最大事件对距离必须不超过 `similarity_threshold` 才允许合并，从结构上保证“超阈值事件对不得同簇”。
4. **拆分审计**：聚类后按真实事件时间做兼容性分组；不同实验室且网关拓扑不连通，或事件类型不同且数值相对差超过阈值的事件对视为不兼容。孤立事件被拆出，剩余组成员两两兼容。
5. **簇聚合**：起止时刻取自成员 `event_time` 的真实最小/最大值；输出仪器集合、网关集合、真实时间顺序类型序列、分类型峰值、实验室/仪器组/连片网关泳道，以及停机、重传、校准处置、恢复确认等时间线节点。
6. **传播推演**：簇内按网关邻接（默认最多 2 跳）与时间先后建立单父传播森林；对根事件和每个网关分支的最早事件分别评分，输出源头候选排序、路径与判定依据。前两名候选时间差或分数差过近时显式设置 `ambiguous_source=true`，不强行唯一化。
7. **晚到重算**：按 `arrival_seq` 推进；事件落入已关闭窗口时只重算该窗口，输出重算前后的新增/消失/变化簇及受影响事件集合，并逐项比较其他窗口的完整簇指纹。最终结果会与“全部事件按事件时间排序后一次性重跑”的批次结果逐簇比较。
8. **SQLite 追溯**：`event_cluster_map` 对每条事件唯一映射，`trace_index` 以 `(cluster_id, arrival_seq)` 建立按簇回溯索引；`events` 与 `clusters` 表保存原始/聚合载荷。`coverage_report()` 检查无遗漏、无重复、簇成员数与映射数一致。

## 报告读法

`trace_report.txt` 每个簇输出：

- 簇 ID、窗口、真实起止时刻、成员数、原始预拆分簇 ID
- 实验室、仪器组、网关、仪器集合，类型序列，各类型峰值
- 时间线节点（停机、重传、校准处置、恢复确认等）
- SQLite 按到达序号反查成员，核对是否与聚类成员集合一致
- 源头候选排序、判定依据、歧义标记、扩散路径
- 拆分记录及逐条拆分依据

报告尾部列出晚到重算差异、受影响事件和未受影响窗口/簇指纹，以及全局拆分明细。

## 验收测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子输出字节级可复现
- 每条原始事件恰好归属一个簇，SQLite 映射与回溯索引全覆盖
- 任一簇内不存在距离超过阈值的事件对
- 聚合字段可由原始成员重新计算，时间线同簇只出现一次
- 传播边满足时间先后与网关邻接，候选排序/歧义标记有效
- 晚到事件只影响命中窗口，其他窗口成员集合与聚合字段逐项不变，增量结果与批次重跑一致
- 基线孤立 `shutdown` 事件按“类型不同且数值差超阈值”拆分，剩余簇聚合与路径复算一致
- 类型冲突变体定位到具体冲突事件；拓扑断裂变体定位到具体缺失边

## 代码结构

```text
kernel/models.py       事件、拓扑、簇数据模型与距离缓存
kernel/topology.py     拓扑加载、无向 BFS 距离、结构核对
kernel/generator.py    固定种子样本与故障变体生成
kernel/clustering.py   窗口分配、NumPy 距离矩阵、完全链接凝聚聚类
kernel/aggregate.py    簇聚合、峰值、泳道、时间线与复算校验
kernel/propagation.py  传播森林、路径、候选排序与歧义判定
kernel/splitting.py    兼容性审计与孤立事件拆分
kernel/pipeline.py     晚到重算、批次一致性、结果序列化
kernel/persistence.py  SQLite 映射、回溯索引与覆盖率检查
kernel/validation.py   输入/运行核对与事件/边定位
kernel/report.py       逐簇回溯报告
kernel/runner.py       端到端编排与产物写出
kernel/cli.py          命令行入口
tests/test_kernel.py   验收测试
```
