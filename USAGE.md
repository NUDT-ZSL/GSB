# 城市树木巡检会话—资源裁决内核

仅使用 Python 3 标准库，不需要第三方包、网络或外部服务。推荐 Python 3.10+；当前环境已用 Python 3.14 验证。

## 一键运行

```bash
python3 run_pipeline.py all --seed 20261206
```

该命令会：

1. 用固定种子生成 `data/events.json`、`data/ground_truth.json` 和 `data/coordinator_occupancy_ledger.json`。
2. 解析 `configs/` 下三份不同 schema 的配置并归一为同一会话—资源模型。
3. 分别用三个版本的归一模型推进同一事件序列。
4. 运行被测引擎与独立参考判定器逐项比对，并执行 7 个人工边界/引用样本。
5. 写出 `output/01_...txt` 到 `output/08_run_summary.txt` 以及机器可读的 `output/results.json`。

## 常用命令

```bash
# 只重新生成确定性输入
python3 scripts/generate_events.py --seed 20261206

# 不重新生成事件，直接运行已有 data/ 输入
python3 run_pipeline.py run

# 运行参考判定器比对和内置样本
python3 run_pipeline.py check

# 只运行人工构造样本
python3 run_pipeline.py selftest

# 标准库单元测试（含三版本等价、边界分类、引用计数、逐字节复现）
python3 -m unittest discover -s tests -v
```

也可以直接执行 `./run_pipeline.py all` 或 `./scripts/generate_events.py`。

## 输入样本

- `configs/coordination_schema_v1_legacy.json`：扁平 legacy schema，秒级 `lease_seconds/warning_seconds`，`channel/lock/snapshot` 枚举和 `verb:target` 字符串释放策略。
- `configs/coordination_schema_v2_mixed.json`：嵌套 `session_map`，毫秒/`milliseconds` 混合单位，`UPLOAD_SLOT/DEVICE_LOCK_TOKEN/SNAPSHOT_FD` 等枚举和对象动作。
- `configs/coordination_schema_v3_modern.json`：现代 `engineering.entries`，十进制秒，数字资源类型码 `1/2/3` 和命令式释放声明。
- 三份配置语义等价：7 个规范会话、18 个规范资源键、20 条会话—资源声明；其中 `res:channel:gate-north` 与 `res:lock:gate-north` 被 `TREE-S04`、`TREE-S05` 交叉引用。
- `data/events.json`：62 个确定性事件，包含续约、资料分片、终端离线和逻辑超时；固定种子同时决定普通分片数量与到达时刻。
- `data/ground_truth.json`：由独立参考判定器重算的真值状态、轨迹、超时归属和资源归属。
- `data/coordinator_occupancy_ledger.json`：合并时协调侧观测到的资源台账，用于识别裁决内核已释放但协调侧仍占用的残留。

## 关键裁决口径

- 逻辑时间单位统一为毫秒；不读取系统时钟。
- 事件按 `(time_ms, seq)` 稳定排序；`seq` 是一基到达序号。
- 会话在第一条续约或资料分片到达时进入 `ACTIVE`；首条分片也建立租约锚点，但只有续约会刷新 `deadline = event.time_ms + lease_ms`。
- 到达 `deadline - warning_ms` 后进入 `EXPIRING`；若在到期前续约，则恢复 `ACTIVE` 并刷新到期时刻。
- 到期判定采用 `event.time_ms >= deadline`，并在处理该事件的续约/超时动作前执行。因此“续约恰在到期边界到达”会被判定为超时，原因码为 `BOUNDARY_RENEWAL_AT_DEADLINE`。
- 同一逻辑时刻若超时事件序号小于续约序号，超时先处理；后续续约记入忽略事件，原因码为 `SAME_TIME_TIMEOUT_PREEMPTED_RENEWAL`。
- 离线事件只记录终端状态，不直接修改租约；离线后到期且无到期前有效续约时，原因码为 `OFFLINE_NO_SUBSEQUENT_RENEWAL`。
- 每次释放前保存资源状态、引用计数和全部活跃 owner 快照。共享资源在仍有其他活跃引用时只写 `REFERENCE_DECREMENTED`；最后一个活跃引用消失才写 `ACTUAL_RELEASE`。
- 可选 `active_release` 事件走同一套引用释放逻辑，用于主动释放路径；canonical 生成序列只包含任务要求的四类事件。

## 输出文件

- `output/01_normalization_report.txt`：三版本归一后的会话、租约毫秒值、资源列表、释放声明和字段映射证据。
- `output/02_state_trajectory.txt`：三版本逐会话状态链与事件级轨迹。
- `output/03_timeout_attribution.txt`：超时原因码、理由、到期时刻、关键事件序号、证据链和释放清单。
- `output/04_release_records.txt`：每条释放动作、对象、释放前归属快照、实际释放/引用递减和资源终态。
- `output/05_residual_report.txt`：内核台账与协调观测台账中的残留资源、最后占用会话、最后变更事件序号和内核释放核对。
- `output/06_cross_version_diff.txt`：逐字段三版本取值、归一匹配项、88 项 schema 表层可解释差异和语义差异结论。
- `output/07_reference_comparison.txt`：被测引擎与独立参考判定器的逐项比对、首个不一致位置和人工样本结果。
- `output/08_run_summary.txt`：运行结论、计数和所有确定性产物的 SHA-256。
- `output/results.json`：完整机器可读结果。

## 确定性与验证

所有报告均使用排序后的会话/资源键和固定处理顺序写出，不包含当前时间、随机运行时状态或绝对时间戳。固定种子生成器使用 `random.Random(seed)`；同一输入重复运行时，`data/` 与 `output/` 中文件的 SHA-256 逐字节一致。

测试 `tests/test_arbiter.py` 覆盖：

- 三份配置归一语义签名一致；
- 边界续约、离线无续约、多会话共享引用、同刻抢占、提前续约、分片首激活和主动释放；
- 被测引擎与参考判定器在生成事件和三版本配置上完全一致；
- 比对器能输出首个不一致会话、序号和字段；
- 完整流水线第二次运行所有输出字节不变。

## 代码结构

- `tree_arbiter/model.py`：统一领域模型与枚举。
- `tree_arbiter/normalize.py`：三 schema 解析、单位换算、枚举/动作归一和校验。
- `tree_arbiter/generator.py`：固定种子事件、真值和协调台账生成。
- `tree_arbiter/engine.py`：被测状态机与引用计数释放内核。
- `tree_arbiter/referee.py`：独立字典式参考判定器与逐项比对器。
- `tree_arbiter/residual.py`：残留资源扫描与双台账核对。
- `tree_arbiter/crosscheck.py`：三版本差异行生成与一致性判定。
- `tree_arbiter/report.py`：确定性中文文本报告渲染。
- `tree_arbiter/pipeline.py`、`tree_arbiter/cli.py`：流水线编排和命令行入口。
