# 发型造型离线推演内核

仅使用 Python 3 标准库实现的可重复核验交付物，覆盖发型工程状态演化、
二维正投影轮廓匹配、逐束容差判定、差异归因、剩余操作前瞻与撤销/重做
局部重算。无需图形界面、第三方包或线上服务。

## 运行方式

在项目根目录执行：

```bash
python3 main.py
```

可选参数：

```bash
python3 main.py --seed 20261129 --output-dir outputs
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

默认种子 `20261129` 是可手工核算的规范样本；其它种子走确定性随机生成，
同一种子反复装载得到完全相同的输入。

## 项目结构

```text
main.py                       命令行入口
expected_annotation.json      规范样本的人工标注期望值
hairkernel/
  models.py                   发丝束、操作、目标容差与业务异常
  geometry.py                 可见区间、遮挡、外轮廓与面积/点偏移
  engine.py                   操作校验、演化、快照、撤销/重做
  matching.py                 三维度判定、整体度量、差异归因
  lookahead.py                前瞻推演与参数允许闭区间
  samplegen.py                固定种子生成器与 JSON 装载器
  scenarios.py                可达性派生演示场景
  reference.py                独立全量重算参考实现与字段比较
  cli.py                      输出编排
tests/test_kernel.py          标准库 unittest 核验
outputs/                      一次运行生成的固定命名结果
```

## 几何与判定口径

* 每束发丝含唯一标识、名称、初始长度、卷曲半径、RGB 颜色、根部锚点与
  `layer_order`；`layer_order` 越小越靠上，上层遮挡下层。
* 发丝从锚点 `(x, 0)` 沿 `+y` 生长，长度 `L` 覆盖整数毫米单元段
  `0..L-1`；与上层区间重叠的单元段不计入可见轮廓。
* 卷曲横向摆动为整数 `curl_radius // 2`，发尾点为
  `(root_x + curl_radius // 2, root_y + 可见长度)`。
* 外轮廓是按发尾 `x` 排序的底链与发根顶链组成的闭合多边形；面积由鞋带
  公式计算，结果为整数平方毫米。
* 轮廓差异包含面积差绝对值与按发丝标识配对的发尾最大欧氏偏移（保留
  两位小数）。
* 长度、卷曲半径按整数闭区间容差判定；颜色逐通道比较，三个通道都满足
  才算颜色维度达标；长度、半径、颜色三维度全部满足才算该束达标。
* 贡献份额采用留一消融：基线轮廓分减去“移除该束后”的轮廓分。轮廓分
  `area_difference + 100 * max_point_offset`，严格为正且大于阈值 0 的
  发丝进入归因候选。

## 固定输出文件

一次运行在 `outputs/` 下生成：

| 文件 | 内容 |
| --- | --- |
| `sample_input.json` | 固定种子生成的发丝、操作与目标发型 |
| `step_snapshots.json` | 每步全量发丝状态快照及同步判定 |
| `contour_metrics.json` | 面积差、最大点偏移、容差结论与轮廓折线 |
| `tolerance_report.json` | 达标/未达标清单，含实际值、目标值、上下界 |
| `attribution_report.json` | 留一贡献份额、候选发丝与可读归因 |
| `lookahead_report.json` | 可达结论、不可达操作序号与参数闭区间 |
| `undo_redo_report.json` | 回退再前进的局部重算与全量重算字段比对 |
| `run_summary.json` | 运行元信息、越界拒绝与总体一致性结论 |

JSON 始终按稳定字段顺序写出，适合直接逐字段 diff。

## 越界操作业务码

| 业务码 | 触发条件 |
| --- | --- |
| `E_CUT_NEGATIVE` | 剪发截断长度为负 |
| `E_PERM_NEGATIVE` | 烫发目标卷曲半径为负 |
| `E_COLOR_OUT_OF_RANGE` | 染色通道不在 `[0, 255]` |
| `E_UNKNOWN_STRAND` | 操作引用不存在的发丝标识 |

非法指令在施加前被拒绝，已提交前序步骤和快照不被修改。规范样本第 9 条
故意为负剪发，用于演示该行为。

## 前瞻与局部重算

前瞻报告包含两个场景：

* `reachable_lookahead`：派生可达样本，明确给出“可达成目标”，不罗列
  参数区间；
* `early_lookahead`：主样本执行到第 4 步后的前瞻，对仍可调整的剩余操作
  反解闭区间；已执行且无剩余指令可修复的维度标记为
  `no_remaining_operation`，提示需要回退。

撤销/重做演示从第 8 步回退到第 5 步，再前进到第 8 步。每一步都与
`hairkernel.reference` 从初始状态完整重放的结果做递归字段比较，
`field_differences` 必须为空。`IncrementalEvaluator` 以发丝完整状态为
缓存键，首次调用建立缓存；之后每条撤销/重做只重算受影响的 1 束，其余
4 束直接复用，报告中的 `recomputed_strand_ids` 与 `reused_strand_ids`
记录了实际重算/复用情况。

## 规范样本关键标注

`expected_annotation.json` 固化了终态可见区间、轮廓面积差 `425mm²`、
最大点偏移 `20.0mm`、达标发丝 `S1/S4/S5`、未达标发丝 `S2/S3` 等期望值；
测试会直接读取该文件并比对实际输出。
