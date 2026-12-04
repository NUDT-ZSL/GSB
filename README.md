# 定向赛事通视与漏打卡归因诊断

本程序面向定向运动赛事技术员：在固定格网地形上核对检查点视域、重演轨迹打卡事件，并对漏打卡给出可核对的规则归因。实现只依赖 Python 标准库。

## 快速开始

```bash
python3 main.py verify
python3 main.py generate
python3 main.py terrain
python3 main.py analyze
python3 main.py query 2
python3 main.py revise 2 --move-to 14,5
python3 main.py query 2 --move-to 14,5
```

任意读取数据的命令在缺省文件不存在时会按固定种子 `42` 自动生成 `generated/terrain_seed42.json`。`verify` 会逐项执行内嵌真值验收并以退出码 `0/1` 表示是否通过。

## 固定样本

地图为 `21 x 17` 格网，包含等高线、不可通行山脊、6 个检查点、起点和固定轨迹。内嵌三类规则真值：

- 山脊遮挡：CP2 漏打卡，CP1 到 CP2 的射线视线被山脊格 `(8,8)` 截断。
- 越界：前往 CP4 的轨迹事件 `(22,4)` 越过东北图廓，边界参考格为 `(20,4)`。
- 顺序互斥：CP6 先于 CP5 打卡，形成互斥检查点对 `[5,6]`。

每检查点另嵌入严格射线视域的“可见格数量 + 指纹 + 必须看见/必须看不见格”，见数据文件中的 `visibility_truth`。

## 方法与口径

- 逐格射线：使用 Amanatides-Woo 格网步进，遍历半径内全部目标格，按视线插值高程与不可通行格判定遮挡。对每个被遮挡目标记录首个遮挡来源：`ridge`（山脊/地形格）或 `bounds`（视域或图廓边界）。
- 视域扫描：按角度步进（缺省 `2°`）并以 `0.5` 格径向推进，每个角度记录首个低于前向地形天际线的格。扫描用于低成本对照，可能漏掉细窄棱线。
- 差异核对：逐格比较两通道。差异分为 `scan_false_positive_narrow_occluder`、`scan_angular_gap`、`scan_horizon_false_negative`、`blocker_source_mismatch`，并统一附上严格射线的遮挡来源。
- 证据图：从起点及每个检查点出发，对课程顺序中所有后续检查点建立可视证据边；计划后继不可见时记录断链边。可达性同时输出取证最短路径与严格顺序可达链。
- 反向归因：按 `ridge`、`out_of_bounds`、`order_exclusive` 三个分支保留全部候选证据，再按规则优先级给出复核结论和建议。
- 修订：检查点移动只重算自身视域，并向后传播可达性闭包；地形修订按视域圆盘与修订格相交确定重算集合。增量结果随后与全量重算逐检查点比较可见集、遮挡源、出边、断链边和可达顺序。

## 诊断视图

`query` 输出文本格网：

- `@` 查询检查点，`o` 射线可见格，`!` 遮挡来源格，`#` 不可通行格，`+` 等高线格。
- `s` 扫描误判为可见的格，`T` 可见计划后继，`X` 被遮挡的计划后继，`B` 越界边界参考格。

文本尾部给出双通道差异、入链断点、三类归因分支、复核结论与修订建议。`--json` 输出完整机器可读结果；`--no-grid` 省略文本网格。

## 常用修订命令

```bash
# 移动检查点
python3 main.py revise 2 --move-to 14,5

# 修改视野半径
python3 main.py revise 1 --radius 7

# 修改地形高程和可通行性（可重复指定）
python3 main.py revise --terrain-elev 8,8,5 --terrain-passable 8,8,1

# 查询单点，并在同一命令触发增量/全量对照
python3 main.py query 2 --move-to 14,5 --json
```

## 验收与测试

```bash
python3 main.py verify
python3 -m unittest discover -s tests -v
```

`verify` 检查：

1. 6 个检查点的射线视域数量与指纹符合内嵌真值。
2. 山脊遮挡、越界、顺序互斥三类归因分别命中 `ridge`、`out_of_bounds`、`order_exclusive`。
3. 两通道存在可核对差异，且均标记严格来源为射线。
4. 检查点位置修订、地形修订和越界修订后，受影响集合非空，增量与全量差异集为空。

## 代码结构

- `main.py`：命令行入口。
- `orienteering/generator.py`：固定种子地形、检查点、轨迹和真值生成器。
- `orienteering/model.py`：数据模型、解析校验和 JSON 读写。
- `orienteering/visibility.py`：逐格射线、角度扫描和差异归因。
- `orienteering/evidence.py`：证据图、轨迹重演、可达链和反向归因。
- `orienteering/analysis.py`：全量分析编排与视域真值核对。
- `orienteering/incremental.py`：修订依赖闭包、增量重算与全量比较。
- `orienteering/diagnostic.py`：单检查点文本网格与查询视图。
- `orienteering/cli.py`：子命令与文本/JSON 输出。
