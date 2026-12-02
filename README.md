# 整数逻辑帧连招裁决内核

该工程用 Python 3 标准库实现动作窗口推进、输入命中、预输入缓冲、取消转接、断连归因与节拍修正提示。所有帧位均为整数逻辑帧，不依赖第三方包。

## 快速开始

```bash
python3 generate_sample.py --seed 42 --out-dir .
python3 run_adjudication.py --verify-replay --out-dir out
python3 -m unittest -v
python3 incremental_check.py --move JAB --buffer-frames 2 --out-dir out-incremental
```

默认样本由固定种子 `42` 生成，重复生成和重复裁决均得到一致结果。`run_adjudication.py` 会把按键真值与实际结果逐条比对；真值不一致时返回非零退出码。

## 工程文件

- `combo_engine.py`: 窗口模型、场景解析、规划器、缓冲队列、裁决内核、归因与提示。
- `generate_sample.py`: 由关节角序列生成招式窗口、按键序列和按键真值。
- `run_adjudication.py`: 全量裁决入口，输出 JSON 与逐帧状态 CSV。
- `incremental_engine.py`: 受影响区间识别、局域重算与全量对照。
- `incremental_check.py`: 命令行增量调整和一致性验收。
- `moves.json`、`inputs.json`: 种子 `42` 的默认招式表与按键序列。
- `joint_angles.json`: 生成招式窗口所用的关节角序列。
- `tests/test_combo_engine.py`: 标准库 `unittest` 验收用例。

按键序列配置示例：

```json
{
  "seed": 42,
  "buffer_frames": 4,
  "players": [
    {"student_id": "S01", "start_frame": 1, "move_order": ["JAB", "CROSS"]}
  ],
  "inputs": [
    {
      "input_index": 0,
      "student_id": "S01",
      "frame": 5,
      "move_key": "JAB",
      "expected": {"result": "hit_via_buffer", "release_frame": 7}
    }
  ]
}
```

`expected` 可省略；存在时会与裁决结果逐条比对。没有显式 `players` 时，引擎按输入中的学员自动建立默认顺序。

## 招式时间轴

每个招式在实例开始时进入局部帧 `1`。配置字段如下：

```json
{
  "id": "JAB",
  "startup_frames": 6,
  "hit_window": {"start": 7, "end": 9},
  "cancel_window": {"start": 8, "end": 13},
  "recovery_frames": 6,
  "transitions": ["CROSS"],
  "buffer_frames": 4
}
```

- 起手窗口：`[1, startup_frames]`
- 判定窗口：`[hit_window.start, hit_window.end]`，闭区间
- 取消窗口：`[cancel_window.start, cancel_window.end]`，闭区间
- 后摇窗口：`[hit_window.end + 1, hit_window.end + recovery_frames]`
- 自然总时长：`hit_window.end + recovery_frames`

判定、取消与后摇可以重叠，逐帧表同时给出 `state`、`primary_phase` 和四个窗口布尔标记。重叠状态使用组合名，例如 `active+cancel`、`cancel+recovery`。

## 输入与缓冲规则

输入按 `(frame, input_index)` 稳定排序并逐帧推进。同一学员、同一帧、同一招式键只接受首次按键；后续相同按键记为 `duplicate`，不改变状态，也不入队。

按键结果：

- 直接命中 `hit`：按键帧位于判定窗口闭区间内。
- 缓冲命中 `hit_via_buffer`：按键在窗口外，但满足缓冲释放条件。
- 缓冲过期 `expired`：超过可释出边界或队列容量后丢弃。
- 取消转接 `transition`：当前招式取消窗口内按下允许的后续招式键。
- 不可取消 `uncancelable`：允许的后续招式键落在当前取消窗口之外。
- `duplicate`：同帧重复按键。

每个学员、每个招式有独立 FIFO 队列。队列容量为 `max(1, buffer_frames)`，容量满时淘汰最旧输入并记录 `capacity_overflow`；队列长度在每个事件和每个逐帧日志中给出。

缓冲边界：

- 提前输入：按键帧 `< hit_start`，最早在 `hit_start` 释出；若 `press_frame + buffer_frames < hit_start`，则在缓冲期限内无法释出并记为 `input_too_early`。
- 迟到输入：判定窗口之后但不超过 `hit_end + buffer_frames` 时进入缓冲并释出；超过该边界立即过期，记为 `late_beyond_buffer`。
- 缓冲可接受释出区间为 `[hit_start, hit_end + buffer_frames]`，其中直接命中仍只认判定窗口闭区间。

## 取消转接与后摇核算

只有当前招式 `transitions` 中列出的目标招式，且按键帧位于当前取消窗口内，才会发生转接。转接帧是前招最后一帧的下一帧，也是后招局部帧 `1`。

- 前招结束帧为 `transition_frame - 1`。
- 前招已结算的后摇帧数按转接前实际推进的帧数计算。
- 剩余后摇直接截断，后续帧表不再输出前招，也不会补结算。
- 转接事件同时输出前招已结算/被截断帧数、后招最终后摇结算帧数和 `old_recovery_backfilled: false`。

## 断连归因与修正提示

每次失败按键只绑定一个主要原因：

- `input_too_early`: 早于判定窗口起始，且缓冲期限内未释出。
- `late_beyond_buffer`: 晚于 `hit_end + buffer_frames`。
- `uncancelable_press`: 允许的后续招式键不在取消窗口内。

归因记录包含按键帧、原窗口区间、缓冲上限、实际过期帧和窗口内状态。修正提示按 `student_id + move_id` 合并，`occurrence_count` 记录该招式连续问题的发生次数；每个案例给出：

- `boundary_frame`: 应修正到的真实窗口边界。
- `offset_frames`: 与窗口边界的绝对差值。
- `direction`: `提前`、`延后` 或 `混合`。
- `suggested_frame`: 建议按键帧。

## 增量重算

增量入口不会无条件重算整表：

```bash
python3 incremental_check.py --move JAB --buffer-frames 2
python3 incremental_check.py --move JAB --hit-start 8 --hit-end 9
python3 incremental_check.py --move JAB --hit-end 10
```

受影响范围识别依据：

- 仅调整缓冲帧数：只重算该招式的队列事件、命中、归因和状态行。
- 仅缩短判定窗口起点：重算该招式及直接转接目标，因为不可取消归因仍引用前招窗口。
- 调整判定窗口终点、后摇、取消窗口或转接关系：持续时间或转接时点可能变化，沿转接图和学员招式顺序把下游依赖纳入受影响区间。
- 未受影响区间的帧表、命中、队列日志、转接和输入结果直接复用基线结果。

`incremental_report.json` 输出受影响招式、帧区间、重算状态行数、复用行数和 `matches_full`。`incremental_check.py` 同时生成一份全量重算结果，并对状态迁移、缓冲、命中、转接、归因、提示和真值逐项对照。

全量结果在这里只作为验收 oracle；增量结果本身由受影响区间的新帧表与基线未受影响区间的复用结果拼接而成。

## 输出

`run_adjudication.py` 生成：

- `adjudication.json`: 完整裁决结果。
- `state_transition_table.json` / `.csv`: 每个学员、每个招式实例的逐帧状态。
- `run_plan.json`: 招式实例起止与后摇结算。
- `hits.json`: 命中帧、原始按键帧、消耗按键序号和判定方式。
- `buffer_log.json` / `buffer_events.json`: 逐帧队列长度与入队、释出、过期事件。
- `transitions.json`: 取消转接及前后招后摇核算。
- `attributions.json`: 三类断连归因。
- `correction_hints.json`: 按学员与招式合并的节拍修正提示。
- `truth_check.json`: 按键真值逐条对照。
