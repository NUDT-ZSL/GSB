康复训练师在假肢适配训练中按整数定点参数调整膝关节与踝关节的力矩上限，并让一组训练动作在同一训练时段内叠加执行。多次试训显示：当蹲起与踏步动作在相邻时刻共同作用时，受力会越过安全阈值，训练师无法判断是某一动作的力矩设定不当，还是连续动作造成的疲劳积累把状态推到了临界。训练师手上有假肢关节层级、各关节力矩与角度限制、动作指令序列及优先级、疲劳积累与恢复参数、目标受力阈值与安全范围，希望在本机反复推演逐时刻受力状态、裁决动作叠加冲突、触发保护动作并给出可复核的账目与归因，从而安全地调整适配参数。

任务环境与准备：
准备 Linux（WSL Ubuntu）下的 Python 3 运行环境，仅使用语言标准库即可运行。
在工作目录中放置假肢关节与动作参数文件，以及按固定整数种子运行的样本生成入口。

业务要求：
1. 读取假肢关节层级定义、各关节力矩与角度上限、动作指令序列及优先级、互斥规则与疲劳参数，校验关节层级无环、力矩为正整数定点值、动作引用的关节存在且优先级唯一，输出可推演结构摘要与非法参数清单。
2. 按逻辑时刻推进训练动作，以整数定点数维护关节力矩与角度状态，结合疲劳积累与恢复模型逐时刻计算关节角度与受力值，并输出逐时刻状态账目。
3. 当同一时刻有多个动作作用于同一关节时，按优先级与互斥规则裁决生效顺序，输出唯一执行序列与被顺延或压制的动作及裁决依据。
4. 在受力值越过安全阈值时按关节所属层级触发保护动作，记录异常受力事件的时刻、关节、触发来源动作与疲劳贡献，输出事件清单与归因依据。
5. 修改单个关节的力矩上限后，沿受影响的动作依赖闭包确定需重算的时刻集合，仅重算该集合并输出受影响时刻清单与原因。
6. 将局部重算结果与全量重算逐时刻、逐关节比对，输出一致性结论、首个分歧时刻与分歧关节，并说明分歧所对应的动作或疲劳阶段。
7. 提供按固定整数种子生成确定性假肢关节样本的生成器，包含已知力矩与角度真值清单、含越限与疲劳临界的动作序列，同一配置重复生成结果完全相同。
8. 将各时刻关节状态、执行序列、异常事件与比对结论保存为可由参数指定路径的记录文件，重启后从最后完整时刻续算，并与重放全部动作得到的账目逐时刻一致。

验收：
以生成器真值核对逐时刻关节受力与角度，用越限叠加样本验证保护裁决，修订参数后局部与全量重算逐时刻一致。

---

## 交付实现与运行方式

本目录已交付一套仅依赖 Python 3 标准库的完整实现，规格见 `SPEC.md`，一键验收：

```bash
bash run_acceptance.sh
```

该脚本依次运行 20 项单元测试、参数校验（含非法夹具）、内置参数推演、固定种子样本生成与
独立真值核对、膝力矩上限修订的闭包局部/全量比对、t=9 崩溃检查点续算一致性、生成器重复
确定性，并生成 `evidence/ACCEPTANCE_REPORT.md`（当前 9 项验收全部 PASS）。

关键入口：

- 参数文件：`params/joints.json`（关节层级与定点限制）、`params/actions.json`（动作序列与唯一优先级）、`params/rules.json`（互斥规则、疲劳模型、层级保护策略）。
- 样本生成入口：`python3 generate_sample.py --seed 20261206 --out samples/seed_20261206`（同种子产物逐字节相同，内含 `truth.json` 已知力矩/角度真值清单）。
- 结构校验与非法清单：`python3 -m prosthetic_train.cli validate --config params`。
- 逐时刻推演与记录：`python3 -m prosthetic_train.cli run --config params --output records/canonical/record.json`（伴生 `ledger.csv`/`events.csv`/`arbitration.csv` 与 `.checkpoint.json`）。
- 真值核对：`python3 -m prosthetic_train.cli verify-truth --truth samples/seed_20261206/truth.json --record records/sample/record.json`。
- 修订与增量比对：`python3 -m prosthetic_train.cli revise --config samples/seed_20261206 --joint knee --limit-fp 48000 --baseline records/sample/record.json --out-dir records/revise_sample`。
- 崩溃续算：`run --simulate-crash-after 9`（退出码 42 并写检查点）后 `run --resume --output <同一记录路径>`。
- 单元测试：`python3 -m unittest discover -s tests -v`。

核心结论（内置场景，Q=1000 整数定点）：t=4–7 膝关节蹲起+踏步叠加越安全阈值（归因
`multi_action_overlay`，L1 `LOCK_JOINT` 限矩）；t=14–15 踝关节在连续踏步疲劳积累后被
单动作推过阈值（归因 `fatigue_assisted`，L2 `CLAMP_JOINT` 钳到安全阈值）；t=19 髋关节
高力矩冲击触发 L0 `EMERGENCY_STOP`。修订膝上限后闭包局部重算与全量重算 60 个关节单元
零分歧，崩溃续算与全量重放账目完全一致。
