# 机械臂拼装解谜 · 弱网预测-回滚内核

面向“多名学员拖动机械臂关节拼装零件”的弱网课堂场景：学员端先按本地输入前瞻推进，服务端权威快照延迟到达后再回滚重演。本项目是一个**仅使用 Python 3 标准库**、可在本机反复运行的确定性内核，负责：

1. 装载并逐条校验关卡配置、学员指令、网络事件、服务端权威快照；
2. 用固定种子生成整套可逐字节复现的基线场景；
3. 逐学员逐逻辑时刻产出客户端预测轨迹（含丢包空洞等待/补齐策略）；
4. 快照到达时回滚到权威时刻并重放已发出的合法输入，输出回滚台账与 `E_REPLAY` 闸门；
5. 仅依据权威状态做目标容忍闭区间拼装判定，给出逐关节角度证据；
6. 输出预测-权威残差序列、超限时段与回滚重放一致性报告；
7. 汇总为字段顺序固定、重复运行逐字节一致的 `result.json` 与教师可读 `report.md`。

## 快速开始

```bash
cd robot_assembly_kernel
python3 --version            # 已在 Python 3.14 验证；3.8+ 即可，无需 pip 安装

# 方式一：两条可执行入口（推荐）
./generate_sample.py --seed 20261203 --out data/sample
./run_kernel.py --input data/sample --output results/result.json

# 方式二：一键全流程（生成 + 内核 + 20 个测试 + 独立参考核对）
./run_all.sh

# 也可以用模块入口
python3 -m robot_kernel.cli generate --seed 20261203 --out data/sample
python3 -m robot_kernel.cli run --input data/sample --output results/result.json
```

默认参数下，入口脚本以自身所在目录解析默认路径，在任意工作目录调用均可。

## 目录结构

```
robot_assembly_kernel/
├── generate_sample.py        # 可执行入口：固定种子生成样本输入
├── run_kernel.py             # 可执行入口：运行内核并写出结果
├── run_all.sh                # 一键复现 + 测试 + 验收核对
├── requirements.txt          # 仅标准库说明
├── README.md                 # 本文件
├── data/sample/              # 生成的基线输入（level/commands/network/snapshots/manifest）
├── results/                  # result.json + report.md（运行产物）
├── robot_kernel/
│   ├── constants.py          # 业务码、模式常量与固定分组顺序
│   ├── geometry.py           # 固定步长推进、闭区间判定、最大偏差（纯函数）
│   ├── io_utils.py          # 确定性 JSON 序列化与 sha256
│   ├── loader.py             # 装载 + 指令校验（E_DUP/E_ORDER/E_TICK/E_ANGLE）
│   ├── gaps.py               # 丢包区间合并为输入空洞与策略元数据
│   ├── predictor.py          # 客户端预测器 + 可 tick 索引快照缓存
│   ├── rollback.py           # 全量重演 + 快照到达回滚台账/段内 E_REPLAY
│   ├── judge.py              # 权威状态闭区间拼装判定
│   ├── residuals.py         # 残差序列、超限时段、一致性报告
│   ├── generator.py          # 种子驱动的整套场景生成器
│   ├── engine.py             # 编排并组装固定顺序结果字典
│   ├── report.py             # Markdown 报告渲染
│   └── cli.py / __main__.py  # 命令行
└── tests/
    ├── reference_predictor.py  # 独立参考预测器（不导入内核实现）
    ├── verify_reference.py      # 验收脚本：逐时刻核对预测/重演/判定/残差
    ├── scenario_builder.py     # 手算测试场景构造器
    ├── test_handcalc.py        # 手算边界样本（端点/差值/残差/E_REPLAY/空洞）
    └── test_kernel.py          # 端到端、确定性、装载校验、缓存隔离测试
```

## 输入文件契约

输入目录包含四个 JSON（生成器产出的样例见 `data/sample/`）：

- `level.json`：`time_window{start_tick,end_tick}`、`step_deg`（固定步长）、`replay_tol_deg`（重演一致性容差）、`residual_limit_deg`（残差/补齐闸门上限）、`gap_policy.short_hole_max_length`、`students` 名册，以及 `joints[]`：每个关节的 `id/name/init_deg/min_deg/max_deg/target_deg/tol_deg`。目标容忍区间为闭区间 `[target-tol, target+tol]`。
- `commands.json`：`{"seed": int, "commands": [...]}`，每条指令为 `{student_id, seq, tick, targets: {关节id: 目标角}}`；`seq` 为同学员内指令序号，`tick` 为逻辑时刻，`targets` 可只包含本次拖动的关节。
- `network.json`：`latency_tiers[]`（延迟档位）与 `events[]`，事件类型：
  - `latency`：`{student_id, tier_id, start_tick, end_tick}`；
  - `loss_interval`：`{id, student_id, start_tick, end_tick}`（丢包区间，端点包含）；
  - `snapshot_arrival`：`{id, student_id, snapshot_id, confirm_tick, arrival_tick, delay_ticks}`（服务端快照到达时刻）。
- `snapshots.json`：`snapshots[]`，每项 `{id, student_id, tick, kind:"authoritative", angles:{关节id: 角度}}`，角度必须覆盖关卡全部关节且 tick 在时间窗内。

## 核心语义（判定与复现的统一口径）

- **时间与运动学**：tick 为整数逻辑时刻；快照 `S[t]` 表示积分完所有 `tick <= t` 的指令后的状态。从 `S[start-1]=init` 出发，每个 tick 先按 `(tick, seq)` 稳定顺序应用该 tick 指令更新各关节最新目标角（同 tick 多条后写覆盖），再对每个关节执行一次固定步长推进：`x' = move_toward(x, g, step)`，剩余距离不超过步长时吸附到目标角。
- **装载校验**：按文件出现顺序逐条校验。重复序号 → `E_DUP`（并指向首次出现的原指令）；同学员内序号小于上一条 → `E_ORDER`；`tick` 越出窗口闭区间 → `E_TICK`；目标角超出关节 `[min,max]` 或关节未知 → `E_ANGLE`。每条拒绝条目含 `code/student_id/command_index/command/first_conflict_command/detail/message`；被拒指令不进入预测；合法指令按 `(tick, seq)` 稳定排序后按学员分组。
- **预测与快照缓存**：预测器逐 tick 保存完整快照（`angles`、`applied_seq_upper`、`mode`、`hole_id`、`fill_source`），并以 tick 为键建立 `cache`，回滚可直接取用任意确认时刻。
- **空洞策略**：同一学员重叠/相邻的丢包区间合并为空洞，长度按 `end-start+1`。长度 `<= short_hole_max_length` 为短洞：暂缓前瞻、整段冻结并标记 `gap_wait`；超过阈值为长洞：按“保持末位目标角”继续固定步长补齐，标记 `gap_fill` + `hold_last_target`；补齐候选段相邻快照的最大单关节步长（相邻快照预测残差）若 `> residual_limit_deg`，则整段降级为 `gap_downgraded_wait`（冻结等待），不强行预测。每个空洞都输出 `start_tick/end_tick/length_ticks/policy/disposition/fill_source/adjacent_gate`。
- **回滚重演**：`replay_trajectory` 是回滚到学员起始权威锚点后重放**全部已接受合法指令**的完整重演轨迹（不受空洞等待策略影响）。`rollback_ledger` 按快照到达顺序处理事件：当 `confirm_tick < arrival_tick` 时，以该快照权威角度为段首，在独立段结构中重放 `(confirm_tick, arrival_tick]` 内已发出未确认指令，并与段内同刻权威快照比对；偏差超 `replay_tol_deg` 记 `e_replay=true`。段重演不写回预测缓存，不污染更早确认快照（`earlier_snapshots_preserved=true`，并有测试断言）。
- **E_REPLAY**：逐学员比较重演轨迹与全部权威确认时刻；任一时刻最大关节偏差超容差即产出 `E_REPLAY` 条目，记录首次不一致的时刻与字段（`angles.<joint>`）以及全局最大偏差关节与差值。
- **拼装判定**：只取该学员最新一张权威快照的角度，逐关节检查闭区间 `[target-tol, target+tol]`（端点包含）；输出 `completed`、基准快照（`basis.snapshot_id/tick/angles`）、逐关节证据与按关卡关节顺序的首个未达标关节（含 `boundary_delta_deg` 与 `outside_distance_deg`）。判定不读取预测轨迹，因此不受屏幕端中间抖动影响。
- **残差统计**：残差为 `预测角度 - 权威角度`，仅在权威快照 tick 上计算；输出逐点 `residuals`、每学员 `max_residual`（值/时刻/关节）以及 `max_abs > residual_limit_deg` 的连续对照时段 `exceed_periods`。
- **一致性报告**：`students[*].consistency` 给出每个确认时刻的重演/权威角度、有符号差值、最大偏差关节与是否一致，以及 `first_inconsistency` 与 `worst`；顶层 `consistency_summary` 与 `replay_errors` 汇总。

## 输出文件

- `results/result.json`：结构化结果，顶层键顺序固定为 `schema → kernel → run → level → summary → rejections → rejected_commands_by_code → network_report → consistency_summary → replay_errors → students`。`rejected_commands_by_code` 按 `E_DUP/E_ORDER/E_TICK/E_ANGLE` 固定分组，便于教师区分“输入非法”与“网络偏差”。
- `results/report.md`：教师可读报告（汇总、四类拒绝清单、逐学员判定证据表、空洞处置、残差超限、一致性/E_REPLAY）。
- `data/sample/manifest.json`：种子、参数与四个输入文件的 sha256。

结果中不写入时间戳或随机量；同一输入重复运行两次，`result.json` 逐字节一致（测试 `test_engine_result_byte_deterministic` 与 CLI 字节一致性测试覆盖）。

## 基线场景说明（seed=20261203）

生成的六名学员刻意覆盖全部业务分支：

| 学员 | 场景设计 | 预期结论 |
| --- | --- | --- |
| stu_a 林晓 | 短洞 `[2,4]` 等待；末态踩三个容忍端点 | 完成；tick8 残差峰值 24°（与权威时序错位） |
| stu_b 陈二 | 长洞 `[12,15]` 补齐；洞内含丢失的终态指令 seq2，重放与权威在 tick16 偏差 40° | 权威末态完成；`E_REPLAY`（首次不一致 tick16 `angles.base`=40°） |
| stu_c 陈三 | 长洞 `[10,14]` 补齐；丢失指令为无影响同值调整 | 完成；预测/重演/权威全部一致 |
| stu_d 陈四 | 短洞 `[6,8]` 等待 | 完成；tick8 残差峰值 24° |
| stu_e 陈五 | 终态 base=100，低于下界 116 | 未完成；首个未达标关节 base，边界差值 -16° |
| stu_f 陈六 | 注入 E_DUP/E_ORDER/E_TICK/E_ANGLE 各一条 | 4 条拒绝全部隔离；合法指令仍完成 |

不同种子会改变延迟抽签等网络时序，但同种子同参数产出的四个输入文件逐字节相同。

## 验收与自测

```bash
# 1) 单元 + 手算边界测试（20 个用例）
python3 -m unittest discover -s tests -v

# 2) 独立参考预测器逐学员逐时刻核对（不导入 robot_kernel 实现）
python3 tests/verify_reference.py data/sample results/result.json
```

- `tests/reference_predictor.py` 用独立代码重写校验、固定步长推进、空洞策略、全量重演、闭区间判定、残差与一致性；`verify_reference.py` 逐 tick 比对预测/重演角度（容差 1e-9）并交叉核对拒绝集合、完成判定、边界差值、残差序列与首次不一致。
- `tests/test_handcalc.py` 用窗口 0..4、步长 10 的手算样本验证：端点 `98/102` 包含、`102.5` 超上界 0.5、残差 `+5` 序列与超限时段、E_REPLAY `5°@tick1`、短洞冻结 `[10,10,10,20,30]`、长洞残差闸门（步长 10 > 上限 4）降级等待。
- `tests/test_kernel.py` 覆盖四类业务码、稳定排序、拒绝指令不入预测、生成器/内核/CLI 三层字节确定性、缓存可直接索引且回滚不污染缓存。

## 接入自定义场景

按“输入文件契约”准备一个目录（可直接复制 `data/sample/` 后修改），然后：

```bash
python3 run_kernel.py --input /path/to/scenario --output /path/to/result.json
```

也可在 Python 中调用：

```python
from robot_kernel.engine import run_kernel
result = run_kernel("/path/to/scenario")   # 普通 dict，可自行 json.dumps
```

`generate_scenario(seed=..., out_dir=...)` 可作为库函数生成新的确定性场景；测试中的 `tests/scenario_builder.py` 演示了最小场景的构造方式。
