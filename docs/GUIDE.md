# 密室机关确定性推演内核 · 使用与设计说明

仅依赖 Python 3 标准库。把关卡工具产出的机关定义、线索清单、事件序列、场景邻接装载为条件依赖图，
按事件序列做确定性状态迁移，输出逐事件状态表、线索最短解锁路径、三类阻断归因、动画时序核验、
稳定停机判定，以及局部调整后的增量重推与全量对账。

## 快速开始

```bash
bash run_demo.sh            # 生成 -> 检查 -> 全量 -> 增量对照 -> 92 项验收

./bin/puzzle-sim generate --out samples/generated --seed 20261203
./bin/puzzle-sim check    --sample samples/generated
./bin/puzzle-sim full    --sample samples/generated --out records/full.json
./bin/puzzle-sim incremental --sample samples/generated --base records/full.json \
    --adjustments samples/generated/adjustments.json \
    --out records/inc.json --patched-out samples/generated_patched
./bin/puzzle-sim acceptance
# 等价入口：python3 -m puzzle_kernel.cli ...
```

验收脚本 `python3 tests/acceptance_check.py`（纯标准库，92 项检查）。最近运行全部通过，
同种子生成与重复记录字节一致。

## 目录与模块

- `puzzle_kernel/model.py`：四个 JSON 装载与一致性检查，错误码带编号定位。
- `puzzle_kernel/conditions.py`：条件表达式求值与引用抽取。
- `puzzle_kernel/graph.py`：条件依赖图、边、前向闭包、调整影响面（新旧图并集）。
- `puzzle_kernel/engine.py`：四态迁移、编号升序级联不动点、线索单调闭包、停机判定。
- `puzzle_kernel/paths.py`：线索可达性、最短解锁路径、逐前置时刻复核。
- `puzzle_kernel/diagnose.py`：反向追踪与 `missing_prereq / condition_mutex / reset_swallow` 归因。
- `puzzle_kernel/animation.py`：动画先后推导与三类错序核验。
- `puzzle_kernel/generator.py`：固定种子生成含全部异常模式的主样本。
- `puzzle_kernel/incremental.py`：调整应用、作用域重推、片段比对、调整后样本写出。
- `puzzle_kernel/records.py`：确定性记录写出与记录逐项比对。
- `samples/generated`（生成器产出主工程）、`samples/hand_graph`（最短路径手工图）、
  `samples/mutex`（互斥最小样本）、`samples/reset_swallow`（复位吞没最小样本）、`samples/bad_all`（错误负样本）。

## 数据格式要点

- `scenes.json`：`scenes:[{id,name,objects:[...]}]` 与无向 `adjacency:[[a,b]]`。
- `clues.json`：`clues:[{id,name,prerequisites:[...],unlock_mode?:"source"|"prereq"}]`。
  `prereq` 聚合线索在全部前置满足时解锁；默认 `source` 需事件 `clue` 或机关 `grants` 来源发生。
- `mechanisms.json`：`{id,name,scene?,trigger:条件,reset?:{once,when:条件},grants?:[线索],animation?:{segments:[...]}}`。
- `events.json`：事件 `step` 从 1 连续；`type` 为 `move/pickup/inspect/operate/wait`；
  move 用 `from_scene/to_scene` 并校验邻接；`target` 须为已登记场景对象；`clue` 须为已登记线索。
- 条件 op：`all / any / not / mech(states) / clue(held) / scene / event_type / event / step`。
- 动画段：`anchor:"migration"` + `maps_to:"triggered|reset|held"`（可 `offset_steps`），
  或 `anchor:"step"` + `start_step`；`duration_steps` 含端点；`loop:true` 表示循环。

## 错误码（退出码 2，拒绝推演）

`E_DUP_MECHANISM`（定位 `mechanism_id`）、`E_MECH_DANGLING_DEP`（`mechanism_id`+`missing`+`path`）、
`E_CLUE_CYCLE`（`cycle` 环上编号）、`E_EVENT_UNREGISTERED_SCENE`（`event_id`+`scene_id`）、
`E_EVENT_UNREGISTERED_OBJECT`（`object_id`）；另有 `E_DUP_CLUE`、`E_CLUE_DANGLING_PREREQ/REF/GRANT`、
`E_SCENE_DANGLING_ADJ`、`E_EVENT_SCENE_NOT_ADJACENT`、`E_EVENT_DUP_STEP` 等。
输出为 `{"ok":false,"errors":[{code,message,locator}]}`。`samples/bad_all` 覆盖核心四类。

## 推演语义

每事件步：应用事件效果 → 结算相位把上一步 `triggered` 按编号升序迁为 `held`（`hold`）
→ 级联相位按机关编号升序反复扫描至不动点：`untriggered` 且 trigger 成立则 `triggered`（fire），
`triggered/held` 且 reset 成立则 `reset`（一次性终态）。同刻多机关同时满足严格按编号升序迁移，
低编号机关的新状态立即被高编号机关条件看到。状态矩阵 `state_table[m][0..N]` 每格为
`untriggered/triggered/held/reset` 之一；迁移流含步内 `seq` 与全局 `tick`。

## 路径与归因

- 最短路径在真实轨迹上构造因果动作链：条件树 `any` 取最短满足分支，递归汇集线索前置与机关状态依赖，
  按时刻排序去重；`path_length_mech` 为机关动作数，`mechanism_sequence` 为动作序列；
  `verify_path` 重建触发时刻世界重算条件并校验前置时刻。
- 归因沿依赖图反向锥逐条受阻边生成 finding，每条绑定真实 `edge_id` 并附证据步：
  缺失前置（源从未达成）、条件互斥（负状态要求被升序先迁移打破或静态矛盾）、
  复位吞没（源 `fire` 后 `reset`，附 fire/reset 步与活跃窗口）。`cone_edges` 给出锥内全部边状态。
- 停机边界：最后一次 `fire/reset` 步为 `halt_step`，写入稳定集合；无复位证据的未触发链一律按
  缺失前置归因，避免误报复位吞没（生成样本幽灵链 M07→M08→C_GHOST_CLUE 验证）。

## 动画核验码

`ANIM_BEFORE_TRIGGER`（动画早于触发，M02 第3步 vs 第4步）、
`ANIM_AFTER_TRIGGER`（晚于触发，M06 错锚段第6 vs 第5）、
`ANIM_RESET_NOT_CONVERGED`（M01 第5步复位而灯光段循环/越界）、
`ANIM_MULTI_SEGMENT_CONFLICT`（M06 两段激活锚定 [5,6]）、
`ANIM_TRIGGER_MIGRATION_MISSING`（锚点机关从未触发）。`animation.order` 为确定性动画先后序列。

## 增量与确定性

调整 op：`set_trigger`、`set_reset`（`reset:null` 删除）、`set_clue_prerequisites`、
`add/remove_clue_prereq`。影响面在新旧图并集上从变更节点前向闭包求得；局部引擎只重算覆盖集合，
其余节点从基线记录镜像复用；随后对调整后工程全量重推并做片段+记录逐项比对，不一致时以全量为准并报差异
（退出码 4）。生成样本调整覆盖机关 `[M01,M02,M03,M04,M05]`、线索 `[C_LAMP_CLUE,C_MASTER,C_TWIN]`；
调整后关键线索全部第 5 步可达，增量记录与调整后独立全量记录比对差异为 0。

记录为无时间戳的 UTF-8 JSON，含配置指纹、状态矩阵/迁移流、路径长度、归因分类、动画核验与增量覆盖集合；
固定种子下样本与记录重复运行字节一致。

## 验收对照

| 验收项 | 样本 | 断言要点 |
| --- | --- | --- |
| 互斥归因 | `samples/mutex` | `condition_mutex@M02::trigger::root.all[1]` + `missing_prereq@M03::...` |
| 复位吞没 | `samples/reset_swallow` | `reset_swallow@M02::trigger::root.all[1]`，fire1/reset2 |
| 最短路径 | `samples/hand_graph` | 长度 3，序列 `[M1,M2,M_T]`，复核通过 |
| 动画时序 | `samples/generated` | 三类错序机关/时刻；对齐段实际=期望 |
| 停机边界 | `samples/generated` | `halt_step=5`；幽灵链全 `missing_prereq` |
| 增量一致 | generated+adjustments | 覆盖集合精确；与 patched 全量 `compare_records` 差异 0 |
| 错误码 | `samples/bad_all` | 四类核心码 + 编号定位 + 退出码 2 |
| 确定性 | 任意 | 生成文件/全量/增量记录重复字节相同 |
