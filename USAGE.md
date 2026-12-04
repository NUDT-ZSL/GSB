# 样本容器交接提交内核

纯 Python 标准库实现（`sqlite3` 持久化，无第三方依赖）。以一次交接动作内的
全部容器状态变更与交接事件发布为事务单元，支持两阶段提交、失败注入、
两类部分提交检出、事务日志重放恢复、发布序号审计与交接总账查询。

## 目录结构

- `handoff/models.py`：裁决/阶段/失败类型常量与领域模型
- `handoff/generator.py`：固定种子确定性生成动作清单、台账、注入配置
- `handoff/loader.py`：动作归并、同容器最后意图去重、无效动作标记
- `handoff/storage.py`：sqlite 表结构（事务日志、暂存区、事件、状态提交等）
- `handoff/kernel.py`：两阶段提交、原子提交点、失败注入与终止语义
- `handoff/audit.py`：发布序号跳号/重号审计、重排、部分提交扫描
- `handoff/recovery.py`：日志重放恢复、逐项修复（补发事件/回退状态/清暂存）
- `handoff/reports.py`：逐动作裁决账目、恢复后总账、样本路径查询
- `handoff/reference.py`：独立参考实现与逐动作核对器
- `handoff/cli.py`、`handoff/__main__.py`、`run.py`：命令行入口
- `demo.sh`：生成 → 注入中断 → 重启恢复 → 独立核对 → 样本查询 全流程演示
- `tests/`：12 个单元/子进程测试

## 快速开始

```bash
# 全流程演示（内部会经历多次进程中断与重启）
./demo.sh

# 等价的手动步骤
python3 run.py --workdir ./demo_workspace generate --seed 42
python3 run.py --workdir ./demo_workspace run       # 注入点中断，退出码 143/2
python3 run.py --workdir ./demo_workspace run       # 反复重启同一入口
python3 run.py --workdir ./demo_workspace recover   # 再启动一次验证幂等
python3 run.py --workdir ./demo_workspace verify    # 独立参考实现核对
python3 run.py --workdir ./demo_workspace query S01 # 样本位置与交接路径
```

## 外部 SIGTERM 中断恢复

```bash
python3 run.py --workdir ./w run --pause-after 2 --pause-seconds 30 &
kill -TERM <pid>          # 在暂停窗口内发送终止信号
python3 run.py --workdir ./w recover  # 重启同一入口，从日志重放继续
```

## 失败注入语义

注入配置位于 `input/injections.json`，字段为 `action_id + stage + failure_type`：

- `STAGE / CRASH`：暂存写到一半硬终止，留下暂存区残留，恢复清理后续跑
- `STATE_COMMIT / CRASH`：仅落状态提交，制造 `STATE_ONLY`，恢复补发事件
- `EVENT_PUBLISH / CRASH`：仅发事件，制造 `EVENT_ONLY`，恢复回退并作废悬空事件
- `EVENT_PUBLISH / SEQ_GAP|SEQ_DUP`：发布序号跳号/重号，动作仍提交，恢复重排
- `STAGE / ERROR`：可恢复异常，进程非零退出，重启后注入不再重复引爆

注入触发记录持久化在 `injection_fired`，同一注入点只引爆一次。

## 报告与核对

`reports/` 下产出五份 JSON：

- `action_ledger.json`：逐动作声明、去重、暂存、裁决依据与事务轨迹
- `partial_commits.json`：部分提交清单、证据与逐项修复动作
- `sequence_audit.json`：跳号/重号/孤儿事件审计及 OPEN/CLOSED 状态
- `recovery.json`：本次启动的修复前检出、修复动作、重排与修复后残留
- `master_ledger.json`：恢复后容器/样本总账、来源动作与加总一致性检查

`verify` 使用独立参考实现（不依赖内核执行模块）重算期望裁决与样本位置，
逐动作核对裁决、两类部分提交、序号一一对应及总账加总。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

