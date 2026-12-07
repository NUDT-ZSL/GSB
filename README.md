# 木材分级传输分选线离线故障推演

本项目用 Python 3 标准库复算分选线检测服务故障的传播范围、区段可用性损失、限流/旁路降级预案和恢复顺序，并把每次推演依据写入带版本号的历史记录。主程序不依赖第三方包，不启动外部服务。

## 快速开始

```bash
python3 scenario_generator.py --seed 42 --out artifacts/sample
python3 main.py --input artifacts/sample --out artifacts/run --history-dir artifacts/history
python3 -m unittest discover -s tests -v
```

阈值敏感性也可直接做一次 what-if：

```bash
python3 main.py --input artifacts/sample --out artifacts/run-low-limit \
  --history-dir artifacts/history --rate-limit-scale 0.5
```

默认样本为 `throttle` 推荐；把有效限流阈值缩放到 `0.5` 后，推荐会变为 `bypass`。这一变化同时出现在 `result.json`、`summary.md` 和历史的版本记录中。

## 输入文件

`--input` 可指向目录，也可指向单文件 `scenario.json`。

- `graph.json`：统一节点与依赖边。节点 `type` 为 `section`、`service` 或 `link`；边 `source -> target` 表示 `target` 依赖 `source`，因此 `source` 失效会沿边传播到 `target`。
- `ledger.json`：区段台账，包含 `declared_capacity`、`capacity`、`rate_limit`、`weight`。
- `detection_events.json`：检测事件，包含 `id`、`time`、`section`、`service`、`count`。
- `control_events.json`：故障/恢复事件，包含 `id`、`time`、`type`（`fault`/`recovery`）、`target`，恢复事件可带 `cost`。
- `config.json`：限流覆盖值、旁路路由、阈值扫描、并列时的稳定优先项和恢复代价覆盖。

生成器还会写出统一快照 `scenario.json` 和 `manifest.json`。相同 seed 重新生成时，全部文件逐字节一致。

## 计算口径

- 逻辑时刻窗口：每个检测事件归属于时间不大于它、且最晚的控制事件；同一时刻有多个控制事件时归属于最后一个。故障状态持续到下一条控制事件。
- 失效传播：维护活动故障源集合，在 DAG 上做多源最短路径搜索。输出每个失效服务的最短深度与对应故障源；恢复事件撤掉对应故障源后重新计算。
- 区段损失：对每个逻辑窗口计算区段阻断比例，再按
  `归一化业务权重 * 区段检测事件占比 * 区段阻断比例`
  聚合。输出每个区段的检测占比、可用性损失和加权贡献，以及累计阻断检测事件数。
- 限流预案：每个区段每个检测时刻片最多接受 `rate_limit` 个事件；被截掉的事件计入阻断。
- 旁路预案：配置的区段将事件导流到备用链路，每个链路每个检测时刻片最多承载其 `capacity`；未配置区段的健康事件走原路径。旁路不修复已经失效的检测服务路径。
- 推荐顺序：先比权重可用性损失，再比受影响服务数、总服务负载，最后按 `tie_break_preference` 稳定决胜，因此始终给出唯一预案。
- 恢复顺序：先恢复依赖更上游的故障节点；同层按 `恢复代价 -> 依赖深度 -> 节点标识` 稳定排序。生成后再逐步校验前置节点是否已恢复，缺失恢复动作或前置冲突会输出冲突位置并抑制不可行顺序。

## 输出

`artifacts/run/` 中的主要文件：

- `result.json`：完整输入摘要、逐事件传播、区段损失、预案对比、阈值敏感性、恢复顺序、独立校验、审计和留档信息。
- `verification.json`：逐事件、逐服务、逐区段的独立全量重算结果与差异定位。
- `summary.md`：交班复盘用简要表格与结论。
- `validation.json`：结构校验结果；输入非法时只写该拒绝报告，不继续推演。
- `manifest.json`：输出文件摘要。

历史目录：

- `index.json`：版本、运行记录和最新摘要索引。
- `version-XXXX-<digest>.json`：输入快照、逐事件失效集合、区段损失、预案理由、恢复顺序和验收摘要。
- `runs/run-XXXX.json`：每次运行记录；相同输入复用同一内容版本，输入内容变化时新增版本并保留旧版本。

## 结构校验

校验器会拒绝继续推演，并按冲突类型和涉及标识汇总以下问题：重复节点/边/事件标识、依赖边端点缺失、依赖环、区段台账缺失或错配、容量/限流阈值/权重非法、阈值超过声明容量、旁路区段或链路不存在、检测或控制事件引用未知节点等。非法输入返回退出码 `2`。

## 验收覆盖

标准库测试覆盖：

- 生成器确定性及链式、菱形、同刻多故障形态；
- 统一节点模型和结构化校验；
- 失效集合、最短深度、恢复后重算；
- 独立全量重算逐事件逐服务核对及注入差异定位；
- 限流阈值改变引起的推荐翻转；
- 限流后受影响服务数不增、旁路容量约束和需求缩放单调性；
- 恢复顺序可达、稳定排序、前置冲突与缺失恢复动作；
- 历史版本复用、内容变化识别和旧版本保留。
