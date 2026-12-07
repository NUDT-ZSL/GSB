分子筛选研究组每天把多批性质预测与批量打分作业提交到本地计算队列，作业按分子结构文件、性质标注与实验批次配置组织，落到由不同 CPU、GPU 与内存规格组成的异构节点上。高峰时高优先级的候选化合物打分作业常常等在队列里，而只申请少量资源的小作业却占住了大内存节点，研究员看不出延迟究竟来自资源不足还是分配策略不当。调度管理员需要一套能反复运行在相同输入上的编排内核，从作业与节点声明出发给出分配结论、模拟队列推进、留下可回查的负载账目和饥饿归因。

任务环境与准备：
准备 Python 3 运行环境，并安装 NumPy 用于节点容量与时间区间的数值累计。
在仓库根目录放置作业清单、节点声明与事件样本的输入目录，调度内核与本地业务接口均从该目录读取，输出写入同级的 SQLite 账目文件。
SQLite 通过 Python 标准库 sqlite3 访问本地文件数据库，无需另外启动数据库服务；业务接口使用标准库 http.server 在本机回环地址监听。

业务要求：
1. 读取分子计算作业清单与节点资源声明，把 CPU 核数、GPU 型号与显存、内存、本地暂存等写成不同单位与省略字段的声明归一为统一量纲的作业资源画像与节点能力表；无法解析或超出节点总量的声明须给出定位到作业标识与字段的业务错误码，不得静默截断。
2. 按作业优先级、资源需求与节点能力匹配生成初始调度方案，对每个作业输出分配节点标识与预计启动逻辑时刻；当同一作业可落入多个节点时采用确定性的择优顺序，并把未分配作业与原因单独列出。
3. 在初始方案上模拟队列推进：按逻辑时刻处理作业完成、执行失败与高优先级插队三类事件，失败作业依重试上限回到队列或在耗尽后标记终止，插队作业抢占可回填空隙，输出逐事件的状态流转记录与重调度后的新分配结果。
4. 对各节点按时间区间累计已分配与空闲的 CPU、GPU 显存与内存容量，输出节点负载账目；任一时刻的已分配量不得超过节点声明容量，超过则拒绝该分配并记录触发拒绝的作业与容量项。
5. 统计每个作业自到达至首次启动的等待时长，识别在可分配空隙存在的前提下仍长期未被调度的饥饿作业，给出回填或提权的候选建议并说明该建议所依据的空隙位置与释放时刻。
6. 内置按固定种子生成作业到达、执行时长、失败次数与节点能力的确定性生成器，同一种子下作业属性、事件逻辑时刻与节点能力逐字段一致，覆盖大内存作业、小作业密集与节点故障样本，使分配结论可在相同输入上复核。
7. 将每次调度的分配结果、状态流转与节点负载账目持久化到本地 SQLite，支持按批次标识回查某作业被分配到某节点的原因与等待时长构成，供研究员调整优先级与节点配置时对照。
8. 提供本地业务接口，接收作业清单与节点声明后返回分配结果、状态流转记录、负载账目与异常作业清单；同一请求重复提交时返回快照逐字段一致，供研究员在工作台核对调度结论。

验收：
以固定种子生成器产物核对逐作业分配节点、启动时刻与负载账目，并检查插队、大内存作业与节点故障样本的重调度分支。

---

## 实现与运行指南

本仓库已实现一套可重复运行的分子计算调度编排内核，代码位于 `molecular_scheduler/`：

- `molecular_scheduler/units.py`：CPU 核数、时间、内存/暂存/GPU 显存的多单位归一与优先级解析。
- `molecular_scheduler/normalize.py`：读取 `input/jobs.json`、`input/nodes.json`、`input/events.json`，输出统一作业画像、节点能力表和定位到 `job_id/node_id/field` 的错误码。
- `molecular_scheduler/capacity.py`：时间区间容量检查、最早可行窗口、GPU 型号/显存/设备选择和确定性节点择优。
- `molecular_scheduler/engine.py`：初始方案、事件队列、完成/失败/重试、优先级抢占、节点故障与恢复、重调度快照。
- `molecular_scheduler/accounting.py`：使用 NumPy 边界差分累计 CPU、内存、存储和 GPU 显存/数量区间账目，并审计超卖。
- `molecular_scheduler/hunger.py`：等待时长构成、饥饿作业识别、可行空隙位置、释放时刻和回填/提权建议。
- `molecular_scheduler/storage.py`：标准库 `sqlite3` 持久化运行、作业账目、分配历史、事件、区间账目、饥饿报告和错误。
- `molecular_scheduler/api.py`：`http.server` 回环业务接口。
- `molecular_scheduler/generator.py`：固定种子 `20261208` 的确定性样本生成器。
- `molecular_scheduler/acceptance.py`：固定种子双跑、Golden 快照和关键分支验收。

### 环境与生成输入

```bash
python3 -m pip install -r requirements.txt
python3 -m molecular_scheduler.cli generate --seed 20261208 --input-dir input
```

`input/` 中包含：

- `jobs.json`：50 条作业声明；49 条通过归一化进入内核，其中 1 条超过节点总量被拒绝调度，另有 1 条单位无法解析并进入异常清单；覆盖大内存、36 个种子密集小作业、GPU、重试成功、重试耗尽、插队目标、事件失败和饥饿样本。
- `nodes.json`：8 个有效异构节点和 1 个故意非法节点；声明混用核数、`cores/核`、`GB/MB/GiB/TB`、`gpu`、`gpus`、`gpu_models` 等形式。
- `events.json`：逻辑时刻 `120` 的高优先级插队、`150` 的注入执行失败、`240` 的 RTX-A 节点故障及 `600s` 后恢复。
- `manifest.json`：种子和覆盖场景说明。

### 调度、账目与回查

```bash
python3 -m molecular_scheduler.cli run \
  --input-dir input \
  --db scheduler_accounts.db \
  --output snapshots/latest_schedule.json

python3 -m molecular_scheduler.cli query-batch --batch BATCH-MOL-20261208
python3 -m molecular_scheduler.cli query-job \
  --batch BATCH-MOL-20261208 \
  --job J-GPU-RTX-A-FAIL-001
```

SQLite 文件 `scheduler_accounts.db` 与输入目录 `input/` 同级。同一输入的 `run_id` 由规范化输入哈希决定，重复运行按 `run_id` 幂等更新。

### HTTP 业务接口

```bash
python3 -m molecular_scheduler.cli serve --host 127.0.0.1 --port 8765 \
  --input-dir input --db scheduler_accounts.db
```

- `GET /health`
- `POST /api/v1/schedule`：请求体直接包含 `jobs`、`nodes`、可选 `events/batch_id/seed`；返回 `initial_plan`、`assignments`、`assignment_history`、`events`、`reschedule_snapshots`、`node_ledger`、`wait_statistics`、`hunger_reports`、`validation_issues`、`abnormal_jobs` 和 `capacity_violations`。
- `POST /api/v1/run-input`：直接运行仓库 `input/` 目录。
- `GET /api/v1/runs?batch_id=...`
- `GET /api/v1/runs/{run_id}`
- `GET /api/v1/batches/{batch_id}/jobs/{job_id}/account`
- `GET /api/v1/batches/{batch_id}/nodes/{node_id}/ledger`

同一请求重复提交时，响应中的调度快照逐字段一致；接口不返回墙钟时间，数据库的 `created_at` 仅作为台账审计元数据。

### 验收与测试

```bash
python3 scripts/acceptance_check.py
python3 -m molecular_scheduler.cli verify
python3 -m unittest discover -s tests -v
```

Golden 基线位于 `tests/fixtures/golden_seed_20261208.json`，锁定默认种子下逐作业初始/最终节点与时刻、逐事件流转、节点区间负载、等待统计和饥饿证据。确认内核有意变更后，可运行 `python3 -m molecular_scheduler.cli verify --update-golden` 更新基线。

默认种子的关键验收结论：大内存作业 `J-BIGMEM-CANDIDATE-001` 固定落在 `NODE-MEM-GAMMA@0`；事件指定的受害者 `J-PREEMPT-VICTIM-001` 在 `NODE-CPU-BETA` 于逻辑时刻 `120` 被 `J-CAND-JUMP-001` 抢占，插队作业接管 `[120, 720)`；`J-GPU-RTX-A-FAIL-001` 在 `240` 节点故障（窗口至 `840`）后重调度到 `NODE-GPU-RTX-B@1800` 并完成；重试成功、外部事件失败与耗尽终止分支均有完整记录；全部节点区间账目无容量违规。
