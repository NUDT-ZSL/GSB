# 污水化验室补传裁决内核使用说明

本项目只使用 Python 标准库（`sqlite3`、`argparse`、`json`、`csv`、`random`、`unittest` 等），不需要安装第三方包或启动外部服务。

## 快速运行

在仓库根目录执行：

```bash
bash scripts/check_env.sh
bash scripts/run_demo.sh
```

`run_demo.sh` 会依次完成：

1. 检查 Python 与 `sqlite3`；
2. 用 `config/default.json` 中的固定种子生成 `data/events.jsonl` 与 `data/generator_truth.jsonl`；
3. 连续生成两次并比较 SHA-256，确认同一配置输入流逐字节一致；
4. 运行裁决内核，写入 `data/dispatch.sqlite3`；
5. 执行独立幂等核算、生成器真值比对和汇总复算；
6. 运行人工双主样本 `config/manual_switch.json` / `fixtures/dual_master_events.jsonl`；
7. 运行 `tests/test_dispatch.py`。

也可以分步执行：

```bash
python3 -m lab_dispatch generate --config config/default.json
python3 -m lab_dispatch run --config config/default.json
python3 -m lab_dispatch verify --config config/default.json
python3 -m lab_dispatch reconcile --config config/default.json
python3 -m unittest discover -s tests -v
```

人工切换窗口样本：

```bash
python3 -m lab_dispatch run --config config/manual_switch.json
python3 -m lab_dispatch verify --config config/manual_switch.json
python3 -m lab_dispatch query timeline --config config/manual_switch.json --shard SHARD-DUAL
```

## 输入文件

- `config/default.json`：固定种子、观察区间、节点优先级/承载分片、上下线、租约时间表和关键样本参数。
- `config/tasks.csv`：化验设备定时任务清单，表头为 `任务编号,分片键,执行周期,优先级,幂等键前缀`。
- `fixtures/dual_master_events.jsonl`：人工构造的切换窗口双主同键提交样本，请求事件中带 `expected` 真值。
- `config/manual_switch.json`：人工样本对应的路径与观察区间配置。

任务清单校验规则：

- 五个字段均不能为空；
- 执行周期必须是正整数秒；
- 优先级必须是整数，按数值降序参与候选排序；
- 同一 `(分片键, 任务编号)` 只允许一条有效记录；
- 拒绝项保留 CSV 物理行号、原始行和原因，写入控制台、`task_rejections` 表和文本报告，不中断其他任务装载。

## 裁决语义

逻辑时间为整数时刻。租约区间采用半开区间 `[start_time, end_time)`，即到达 `end_time` 时租约失效。

1. 候选节点必须在请求/边界时刻有已发生的 `node_up` 且未被后续 `node_down` 置为不存活，并在节点事件或节点声明中承载该分片。
2. 候选序列按 `(-节点优先级, 节点标识字典序)` 排序；每个节点的存活事件、下线事件、声明分片和覆盖租约写入 `candidate_evaluations.evidence_json`。
3. 在候选节点的覆盖租约中选择 `(-续期代数, 候选排名, 节点标识)` 最小者。最高代数租约持有者成为主属；同代际按候选顺序取先者。
4. 没有覆盖租约或没有可用候选时，分片进入 `unowned`，不会顺延给次优候选；时间线记录无主开始、原因码和原因时刻。
5. 幂等键为 `幂等键前缀:任务编号:执行序号(6位)`。只有成功回执处理后才写入 `idempotency_keys`；此前已确认的键再次出现时判为 `DUPLICATE_BLOCKED`，并附带首次执行节点、逻辑时刻和回执编号。
6. 切换窗口由两条不同节点、高代数新租约与低代数旧租约的重叠区间派生。窗口内旧主和新主提交同一幂等键时，当前新主/当前主请求为胜出方并进入执行，另一方为 `SWITCH_LOSER_BLOCKED`，记录窗口起止、胜出请求和节点。该拦截不是已执行集合意义上的重复。
7. 窗口外旧主请求、节点下线/未知、未声明分片、分片无租约等请求判为 `OWNERSHIP_REJECTED`，计入资格失效拒绝。

## SQLite 回看查询

数据库默认路径由配置 `paths.db` 决定，默认场景为 `data/dispatch.sqlite3`。

```bash
python3 -m lab_dispatch query summary --config config/default.json
python3 -m lab_dispatch query ownership --config config/default.json
python3 -m lab_dispatch query timeline --config config/default.json --shard SHARD-UPLOAD
python3 -m lab_dispatch query interceptions --config config/default.json --shard SHARD-UPLOAD
python3 -m lab_dispatch query requests --config config/default.json
python3 -m lab_dispatch query candidates --config config/default.json --shard SHARD-UPLOAD --at 560
python3 -m lab_dispatch query rejections --config config/default.json
python3 -m lab_dispatch query verification-runs --config config/default.json
python3 -m lab_dispatch query mismatches --config config/default.json
```

主要表：

- `tasks` / `task_rejections`：有效任务与带行号拒绝条目；
- `event_log`：按全局顺序保存的原始事件流；
- `leases` / `candidate_evaluations`：租约与候选纳入/排除证据；
- `ownership_timeline` / `ownership_current`：主属变化片段、前主、新主、触发事件、代数、时刻和原因；
- `requests` / `receipts` / `request_decisions`：请求、回执和逐请求裁决；
- `interceptions`：重复、切换竞争和资格拒绝清单；
- `idempotency_keys` / `confirmed_executions`：成功回执确认的幂等集合；
- `summary`：按分片和 `__ALL__` 汇总；
- `verification_runs` / `verification_mismatches`：验收结果与不一致清单。

## 独立核算与验收

文件版独立核算器只读取请求顺序和成功回执集合：

```bash
python3 -m lab_dispatch audit --config config/default.json --format json
```

数据库版独立核算器从 `event_log`、`receipts` 和 `tasks` 复算：

```bash
python3 -m lab_dispatch audit --config config/default.json --db data/dispatch.sqlite3
```

`verify` 会执行三类比对：

- 独立幂等核算结果 vs `request_decisions.idem_check/decision`；
- 生成器事件内嵌 `expected`（以及 `generator_truth.jsonl`）vs 内核最终裁决、原因、窗口和胜出方；
- `summary` vs 裁决表、确认回执表和时间线逐段复算结果。

任一不一致都会写入配置中的 `paths.verification` JSONL 与 `verification_mismatches` 表，命令退出码为 1。`reconcile` 命令可单独执行汇总复算；若手工篡改 `summary`，会返回不一致项并在 `run/verify` 中报错。

## 可复现性

生成器使用 `random.Random(config["seed"])`，不读取当前时间、随机系统源或外部状态；事件 ID、排序键、JSON 序列化键序和换行均固定。相同配置重复运行会覆盖生成相同的 `events.jsonl` 与 `generator_truth.jsonl`。SQLite 为派生结果，`run` 默认重建数据库以保证反复运行结果稳定。
