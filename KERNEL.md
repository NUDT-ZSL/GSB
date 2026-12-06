# 定向运动成绩卡审核内核 (orient_audit)

仅使用 Python 3 标准库实现的本机、可反复运行的赛事成绩审核内核。入口运行时由
固定种子生成地形 / 规则 / 轨迹本地样本，随后完成装载校验、空间查询、到达离开
事件求值、禁入区格网穿越判定、顺序裁决、违规清单与依据片段输出，并执行局部
修改的增量重算与全量比对、构造样本验收。

## 运行

```bash
python3 run_audit.py                 # 生成样本 -> 全量审核 -> 增量比对 -> 验收
./run.sh                             # 等价包装脚本
python3 -m orient_audit.cli all      # 模块方式
python3 -m orient_audit.cli generate  # 只生成 data/*.json
python3 -m orient_audit.cli audit    # 只审核已有 data/
python3 -m orient_audit.cli selftest # 临时目录全量验收
python3 -m unittest discover -s tests -v
```

默认读写仓库根目录下的 `data/` 与 `output/`；可用 `--data-dir`、`--out`、
`--seed` 覆盖（选项放在子命令之后，例如 `python3 run_audit.py audit --data-dir D --out O`）。

运行成功时 `output/acceptance_report.txt` 末尾为 `合计 32/32 项通过`，进程退出码 0；
输入 schema 不合法时打印 `[E_SCHEMA]`（含 `object_id` 与 `field`）并以退出码 2 结束；
查询参数越界抛出/记录 `E_PARA`。

## 目录与产物

- `orient_audit/samplegen.py`：固定种子 `20261206` 的样本生成器（7 名构造选手）。
- `orient_audit/schema.py`：三份 JSON 的装载与校验，失败抛 `SchemaError(E_SCHEMA)`。
- `orient_audit/spatial.py`：不可变栅格 `SpatialGrid`、两个纯查询、精确分数格网遍历。
- `orient_audit/events.py`：检查点半径圆的线段求交、到达/离开、连续停留段、边界采样。
- `orient_audit/audit.py`：逐段地形违规、检查点状态、顺序裁决、证据片段、bundle 汇总。
- `orient_audit/incremental.py`：删除/插入编辑、按采样点稳定 id 的段缓存增量重算、`deep_diff`。
- `orient_audit/report.py`：`audit_result.json`、`violations.csv`、`audit_report.md`。
- `orient_audit/acceptance.py`：32 项验收 + 14 组变异增量矩阵。
- `data/terrain.json`、`data/rules.json`、`data/tracks.json`：生成的输入样本。
- `data/edits/*.json`：头条局部修改后的轨迹文件。
- `output/audit_result.json`：完整结构化结果（含每人每 CP 明细、违规、证据片段）。
- `output/violations.csv`：违规事件清单（按选手编号 + 首次违规时刻稳定排序）。
- `output/audit_report.md`：可人工阅读的中文报告（含依据片段全文与增量比对表）。
- `output/incremental_compare.json`：两个头条场景 + 14 组变异的增量/全量逐项比对。
- `output/acceptance_report.txt`：验收明细。

重复运行同一输入时，所有产物逐字节相同（JSON 以 `sort_keys=True` + 固定缩进 +
`\n` 写出；清单排序键与构造顺序固定；产物中不写入墙钟时间）。

## 坐标与边界归属（声明规则）

- 栅格 `rows=18`（`y`/行轴 `r`）、`cols=26`（`x`/列轴 `c`）。格 `(r,c)` 对应
  半开区域 `[c,c+1) × [r,r+1)`；整数坐标 `(x,y)` 归属格 `(r=y,c=x)`，合法域
  `0<=x<cols, 0<=y<rows`，越界查询返回 `E_PARA`。
- 半径判定为连续平面上以检查点 `(x,y)` 为圆心、`radius` 为半径的圆；声明
  `radius_boundary=include`：采样点 `dist² == radius²` 时计为半径内（确定性结论，
  结果中 `boundary_samples` 记录全部边界采样及归属）。
- 半径内格集合查询按格锚点 `(c,r)` 到查询点的欧氏距离 `<= radius`（边界计入），
  按 `(r,c)` 升序输出。
- 线段穿格采用精确分数参数切分：在所有 `x(t)`/`y(t)` 命中整数格线的参数处切开，
  每个开区间中点定位唯一格，端点按半开 floor 规则补入；线段中点恰在格界
  （含格顶点）时记录 `boundary_cases` 与归属格，同一段格序列连续去重，
  保证不重复、不漏记。

## 判定口径

- 检查点有效通过：存在至少 `min_consecutive_inside=2` 个连续采样点位于半径内
  （边界点计入），即一个合格停留段。
- 每检查点状态：`通过` / `未到达` / `绕行跳过` / `顺序颠倒`，证据不足时额外标记
  `无法判定`（`INSUFFICIENT_SAMPLES`）。
- 顺序裁决：按合格停留的首次到达时刻（线段-圆交点插值优先于采样时刻）排序实际
  到达序列；某 CP 的所有前序 CP 均更早合格到达才判 `通过`，否则判 `顺序颠倒`
  并生成 `ORDER_EARLY`（条款 `R-ORDER-02`）。
- 无合格停留但线段/采样接触过半径圆：`无法判定`（采样不足），选手整体 `无法判定`。
- 全程距 CP 最近距离 `<= radius + skip_proximity_band(=2)` 却无合格停留：
  `绕行跳过` + `SKIP_CHECKPOINT`（`R-SKIP-01`）；否则 `未到达` + `MISSING_CHECKPOINT`
  （`R-ORDER-01`）。
- 时间戳出现逆序：选手整体 `无法判定`（`timestamp_non_monotonic`）。
- 逐采样段格序列中出现禁入区格：按 `(选手, 段, 禁入区)` 聚合一条 `ZONE_CROSS`，
  映射该区 `clause_id`（`RZ-A→R-ZONE-01` 等），附区段时刻、命中格、完整格序列、
  中点边界情形与证据片段编号。
- 经过 `obstacle` 障碍格记录 `OBSTACLE_CROSS`（`R-TERRAIN-01`）。
- 整体结论：存在无法判定条件 → `无法判定`；否则有任一违规 → `违规`；否则 `合法`。

## 构造样本期望（验收基线）

| 选手 | 场景 | 期望结论 | 关键核对 |
| --- | --- | --- | --- |
| P01 | 标准合法，CP1 含 `(1,3)`/`(5,3)` 半径边界采样 | 合法 | 三 CP 通过，0 违规 |
| P02 | 沿 y=7 绕过 CP2（最近距离 3，半径 2+带宽 2），提前合格到达 CP3 | 违规 | CP2 绕行跳过(`R-SKIP-01`)、CP3 顺序颠倒(`R-ORDER-02`) |
| P03 | 在 RZ-A（r9–12,c15–18）来回穿插，含 x=19 中点格界段与 `(15,9)→(15,13)` 长段 | 违规 | 7 条 `ZONE_CROSS/R-ZONE-01`，含格 `[9,15]`、中点边界记录 |
| P04 | 南部走廊金样，含中点恰为格顶点 `(16,14)` 的段 | 合法 | 三 CP 通过、0 违规、顶点边界记录 |
| P05 | 与 P04 同几何但一个时间戳逆序（t=90→12） | 无法判定 | `timestamp_non_monotonic` |
| P06 | CP3 由单段 `(21,8)→(21,14)` 穿越，根参数 1/6、5/6，无半径内采样 | 无法判定 | CP3 `INSUFFICIENT_SAMPLES`，无违规 |
| P07 | 段 `(10,8)→(8,8)` 经过障碍格 `[8,9]`（中点 `(9,8)` 格顶点），终点远离 CP3 | 违规 | `OBSTACLE_CROSS/R-TERRAIN-01` 含 `[8,9]`；CP3 未到达 + `MISSING_CHECKPOINT/R-ORDER-01` |

违规总数基线为 11 条（P02×2、P03×7、P07×2）。

## 增量重算

编辑操作：`delete_samples(start_index,end_index)`（删除闭区间采样）或
`insert_samples(at_index, points=[{t,x,y,sid?}])`。每个采样点有稳定 `sid`
（生成文件自带 `Pxx-S####`，插入点使用 `Pxx-INS-*`/`Pxx-MUT-INS-*`），
段以 `(sid_a,sid_b)` 为缓存键。增量运行从基线 `AuditCache` 播种，仅对编辑接缝
产生的新段重新执行格网遍历与圆判定，未受影响段复用原判定；随后用同一规范化
管线重建该选手结果，并与编辑后轨迹的全新全量结果做 `deep_diff` 逐项比较，
输出 `match` 与首个分歧路径（如 `$.checkpoints[0].status`）。头条两个场景与
对 7 名选手各做的删除/插入共 14 组变异全部一致。
