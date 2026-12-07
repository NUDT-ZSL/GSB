样本交接高峰期，实验室管理员对同一批次质检汇总连续查询两次却得到不同数值：一次读到已提交的交接状态，一次读到的仍是尚未提交的写入。与此同时，部分样本条码交接写入长时间无法获得行锁，管理员无法判断是几个事务彼此等待成环，还是某个长事务一直持有锁未释放。样本交接记录本身以条码为主键，同一批次存在多条交错插入、更新与回滚，隔离级别配置又区分读已提交与可重复读，读请求还各自声明了快照版本。管理员需要一套在本机反复运行的诊断内核，把交接事务流还原为可复核的时间线，为每个读请求复算可见行集合并解释不可见原因，对写写冲突构建行锁等待图并给出等待链与裁决，最终让同一批次两次汇总差异能被定位到具体快照版本或等待事件上。

任务环境与准备：
准备 Python 3 运行环境；题面使用 SQLite 作为持久化存储与 tkinter 作为诊断视图，须在本机安装 Python 自带的 sqlite3 模块及系统级 python3-tk 运行库（如 Ubuntu 的 python3-tk 包），tkinter 依赖本机图形环境。
在 Linux（WSL Ubuntu） 工作目录下创建项目，仓库内提供固定种子的样本数据与配置，运行 `python3 -m venv` 非必需，直接使用系统 Python 即可执行入口脚本。

业务要求：
1. 解析样本交接事务流与隔离级别配置，按逻辑时刻分别建立各事务的开始序与提交序，输出事务时间线以及每笔事务对应的快照版本编号对照表，其中的逻辑时刻不得取自挂钟时间。
2. 对每个并发读请求绑定其声明的快照版本，逐行判定可见性，并把不可见行分别归入未提交写入、已回滚写入与版本过旧三类，输出可见行集合及每行的不可见原因。
3. 依据写写冲突构建行级锁等待图，检测等待环，输出每个被阻塞事务的等待链、链上各持有者的持锁时长以及该链的首个持有者。
4. 结合锁定保持时长、事务优先级与等待超时阈值，对长期等待事务给出继续等待、中止或回滚的裁决，并输出裁决依据与受影响的行集合，其中超时阈值以逻辑时刻差值衡量。
5. 以按提交序逐条重放得到的可见行集合为独立基准，核对每个读请求的快照读结果，输出不一致行清单与首个差异所在的行位置。
6. 提供固定种子的样本交接事务流生成器，按种子产出包含提交与回滚交错、快照版本差异以及无环与成环写写冲突的事务序列，相同种子重复运行须得到完全相同的事务序列。
7. 提供管理员可查看的诊断视图，逐读请求展示该请求的快照版本、某条交接状态不可见的原因，并展示持锁形成等待环的事务链条，便于定位补录还是等待。
8. 把可见性判定明细与锁等待链裁决写入 SQLite 并在下次启动时回读，使跨班次复核某批次汇总时能取回当时所依据的快照版本与等待记录，回读后的裁决与写入时逐项一致。

验收：
以提交序重放得到的可见行集合为基准核对快照读，并用未提交被读、已回滚被读、快照过旧与写写成环样本检查原因分类与等待链裁决。

---

# 样本交接高峰诊断内核

本仓库实现了一个只依赖 Python 标准库的确定性诊断内核，并用 SQLite 持久化诊断明细、用 tkinter 提供管理员视图。默认场景种子为 `20261208`，批次为 `BATCH-QC-20261208`；所有时间坐标都是事件流中的整数逻辑时刻 `seq`，不读取挂钟时间。

## 快速运行

```bash
# 内置验收 + 固定种子复现检查
python3 main.py verify

# 完整诊断：生成 JSON/Markdown 报告并写入 SQLite
python3 main.py analyze

# 单元测试
python3 main.py selftest

# 启动 tkinter 诊断视图（首次会回读 SQLite；无记录时自动分析并写入）
python3 main.py gui

# 回读 SQLite 并逐项核对裁决/可见性明细
python3 main.py db-check
```

也可以使用 `scripts/run_diagnosis.sh`、`scripts/run_gui.sh`。重新生成默认种子流：

```bash
python3 main.py generate --seed 20261208 --output data/sample_handover_stream.json
```

## Tk 环境说明

Ubuntu/WSL Ubuntu 推荐安装系统包：

```bash
sudo apt-get update
sudo apt-get install -y python3-tk
bash scripts/install_tk.sh
```

当前运行环境没有免密 sudo，因此仓库附带了 `vendor/tk-runtime/` 本地 Tk 8.6 运行库、文泉驿中文字体和 `handover_diagnosis/tk_bootstrap.py`。当系统 `tkinter` 不可用时，`python3 main.py gui` 会自动加载该回退运行库并注册中文字体；在有 `DISPLAY=:0` 的 WSLg/X11 环境中已验证可创建窗口、切换读请求和绘制锁图。需要重新下载该本地运行库时可执行 `bash scripts/bootstrap_vendor_tk.sh`。

## 主要产物

- `data/handover_config.json`：固定种子、隔离策略、优先级和逻辑拍超时阈值。
- `data/sample_handover_stream.json`：默认种子生成的 68 个逻辑事件、17 个事务、8 个读请求和 6 条锁等待冲突。
- `output/diagnosis_result.json`：完整结构化诊断结果。
- `output/diagnosis_report.md`：可复核的中文报告。
- `data/handover_diagnosis.db`：SQLite 持久化库，包含运行、事务、快照、读请求、可见行、可见性明细、锁边/环/链/裁决、重放核对和验收检查表。
- `tests/test_kernel.py`：9 个单元/集成测试，覆盖种子字节级复现、三类可见性、差异定位、锁环裁决和 SQLite 回读。

## 诊断语义

- 快照版本 `SV<n>` 表示按提交序包含前 `n` 个已提交事务的提交前缀；`SV0` 为空初始状态。每个事务输出开始序、开始逻辑时刻、开始快照、提交序、提交逻辑时刻和提交快照。
- 每个读请求绑定声明的 `declared_snapshot_version`。读已提交请求在本场景中声明其当前提交水位；可重复读请求可固定在旧快照。
- 每行候选版本按原因分为 `uncommitted_write`（未提交写入）、`rolled_back_write`（已回滚写入）、`snapshot_too_old`（版本过旧）或 `visible`。
- 以提交序逐条重放作为独立基准：先核对每个声明快照的前缀重放，再与全量提交序最终行集比较，输出差异清单和按条码主键排序的首个差异位置。
- 锁图由 `lock_wait` 写写冲突构建，边方向为 `等待事务 → 持有者`。Tarjan SCC 检测等待环；链记录包含路径、每个持有者的获得/释放逻辑时刻与持锁时长、直接首个持有者和链根持有者。
- 裁决使用逻辑拍差值、等待超时阈值、长持锁阈值和 `P1/P2/P3` 优先级：环内选择低优先级/高压力受害者执行 `rollback_transaction`，其他环成员 `continue_wait`；超时的低优先级无环等待回滚整事务；中优先级超时先 `abort_statement`；未超阈值继续等待。

## 默认场景的关键结论

- 两次汇总 `Q-SUMMARY-BEFORE` 与 `Q-SUMMARY-AFTER` 的 `submitted_count` 为 `1 → 2`。
- 首个差异行是 `BC-HO-001`，根因是 `T-DUP-SUBMIT` 在逻辑时刻 19 提交，使读快照从 `SV3` 跨到 `SV4`；前一次读取中该写入归因为 `uncommitted_write`。
- `Q-ROLLBACK-INSERT/BC-HO-003` 与 `Q-ROLLBACK-UPDATE/BC-HO-002` 覆盖已回滚写入。
- `Q-RR-STALE-SV2` 固定在 `SV2`，可看到后续提交的 `BC-HO-002` 等版本被归为 `snapshot_too_old`。
- 锁环为 `T-CYC-A → T-CYC-B → T-CYC-C → T-CYC-A`，裁决 `T-CYC-B` 回滚。
- 无环链为 `T-CHAIN-LEAF → T-CHAIN-MID → T-CHAIN-ROOT`；直接首个持有者是 `T-CHAIN-MID`，链根持有者是 `T-CHAIN-ROOT`；裁决分别为回滚、中止当前语句和继续等待短等待。

## 代码结构

- `handover_diagnosis/generator.py`：固定种子事务流生成器。
- `handover_diagnosis/timeline.py`：事件流解析、开始/提交序、快照对照表。
- `handover_diagnosis/visibility.py`：快照行集与逐行原因判定。
- `handover_diagnosis/replay.py`：提交序重放与行集差异。
- `handover_diagnosis/locks.py`：锁图、环、等待链和裁决。
- `handover_diagnosis/persistence.py`：SQLite schema、写入和回读校验。
- `handover_diagnosis/reporting.py`：控制台和 Markdown 报告。
- `handover_diagnosis/gui.py`：tkinter 五页诊断视图。
- `handover_diagnosis/cli.py` 与 `main.py`：命令行入口。
