# 制品分发确定性内核

这是一个仅依赖 Python 标准库的本地内核，用于复核生产仓库、预发布通道和灾备仓库之间的制品镜像。固定种子样本由内核生成，覆盖三种通道策略 schema、仓库镜像环、制品依赖环、配额/带宽临界、上传、删除、策略回退、拓扑变更和仓库下线事件。

## 快速运行

环境要求：Linux / WSL Ubuntu，Python 3.10+，不需要第三方包，不需要外部服务。

```bash
# 生成固定种子样本（写入 samples/fixed-seed-621）
python3 main.py generate fixed-seed-621 samples

# 运行并写入全部报告；样本缺失时也会自动生成
python3 main.py run fixed-seed-621 out

# 也支持位置参数简写
python3 main.py fixed-seed-621 out

# 自动化验收
python3 -m unittest discover -s tests -v
```

运行成功时应看到：

```text
sample=fixed-seed-621 decisions=39 batches=3 mirror_bytes=850 deferred=791
incremental_vs_full=PASS ledger=PASS cleanup=PASS boundaries=PASS
```

如果增量与全量基准分歧、账目不守恒、清理候选冲突或任一检查点复核失败，入口返回非零退出码。

## 目录与入口

| 路径 | 作用 |
| --- | --- |
| `main.py` | 命令入口，接受样本标识和输出目录 |
| `artkernel/sample.py` | 固定种子样本生成、加载 |
| `artkernel/policies.py` | v1/v2/v3 schema 适配、归一、覆盖与来源追踪 |
| `artkernel/graph.py` | 仓库图、SCC 缩点、环检测、可达性、依赖闭包 |
| `artkernel/engine.py` | 逐制品逐通道判定、批次、事件重放、增量/全量比对、账目、清理 |
| `artkernel/report.py` | JSON/CSV 报告与运行清单 |
| `samples/fixed-seed-621/` | 已生成的固定样本 |
| `tests/test_kernel.py` | 12 项标准库验收测试 |

样本文件：

- `manifest.json`：制品坐标、版本、指纹、字节数、依赖坐标与来源仓库。
- `topology.json`：仓库、单向镜像边、必需路径、通道配额与批次带宽。
- `policies.json`：`channel-policy/v1`、`/v2`、`/v3` 三份声明及初始生效集合。
- `state.json`：初始存活制品、仓库在线状态和各仓库库存指纹。
- `events.json`：上传、删除、策略回退/恢复、拓扑变更、仓库下线/上线。
- `sample.json`：种子、内容摘要和人工边界说明。

## 输出文件

`out/` 下的 JSON 是权威结果，CSV 是同口径表格视图。

| 文件 | 内容 |
| --- | --- |
| `summary.json` | 判定计数、验收状态、边界核验、文件说明 |
| `decisions.json` / `decisions.csv` | 逐制品逐通道判定、首阻塞依赖、依赖路径、配额与批次 |
| `policies.normalized.json` | 三版本归一规则、原始 schema/版本/声明序号、被覆盖条目 |
| `topology.json` | 最终/初始仓库环、SCC 缩点、通道可达性、缺失拓扑边业务码、依赖环 |
| `batches.json` / `batches.csv` | 依赖优先的镜像批次、批次字节数、带宽上限 |
| `deferred.csv` | 容量暂缓制品、累计字节数、所属通道与原因码 |
| `incremental.json` | 事件种子、反向依赖闭包、重算通道、增量结果、检查点复核 |
| `full-baseline.json` | 从初始状态独立重放事件后的全量基准 |
| `comparison.json` | 增量/全量逐制品逐通道指纹、集合、首阻塞依赖、账目、批次、清理比对 |
| `ledger.json` | 通道镜像字节、带宽、磁盘前后占用、守恒检查与差额分解字段 |
| `cleanup.json` / `cleanup.csv` | 孤儿/断链清理候选、原因码、互斥审计 |
| `dual-review.json` | 策略回退、拓扑变更、仓库上下线检查点的双重口径结果 |
| `run-manifest.json` | 启动命令、样本文件哈希、输出文件哈希与运行摘要 |

## 核心口径

### 策略归一

三份策略文档分别使用 v1 的 `channel/match/effect`、v2 的 `channels/select/action`、v3 的 `channel_selector/artifact_selector/effect` 表达。内核统一为：

```text
channel selector + coordinate glob + version pattern + labels + action
+ allow_replace + require_dependencies + priority
```

每条生效规则保留 `document_id`、`schema`、`version`、`declared_seq`、`rule_id` 和原始规则体。相同冲突键按声明序号取最新，旧条目进入 `overridden_rules`。不同规则同时匹配时按声明序号、优先级、规则键稳定选出唯一的生效动作。

### 图与可达性

仓库镜像边方向为“上游可向目标镜像”。内核用 Tarjan SCC 检测镜像环，输出闭环仓库序列；缩点后在 DAG 上分别计算结构和运行态通道可达性。运行态可达性同时要求路径节点在线。`required_paths` 缺失时不静默忽略，而是输出 `MISSING_TOPOLOGY_EDGE`；未知端点输出 `TOPOLOGY_NODE_MISSING` / `TOPOLOGY_EDGE_ENDPOINT_MISSING`。

制品依赖图也做 SCC 和环检测。不存在目标库存的环成员被判为 `missing_dependency`，原因码 `DEPENDENCY_CYCLE`，并保留闭环路径。

### 判定优先级

每项“制品 × 通道”结果只取以下四类之一：

```text
mirrorable
missing_dependency
capacity_insufficient
policy_forbidden
```

计算顺序：

1. 策略未选中、显式 deny、无替换权限的指纹冲突、仓库下线或拓扑不可达 → `policy_forbidden`。
2. 目标已有同指纹 → `mirrorable` 且 `needs_write=false`。
3. 依赖制品不存在、依赖自身受阻或依赖环 → `missing_dependency`。
4. 替换后的磁盘占用或单制品批次带宽超限 → `capacity_insufficient`。
5. 其余可写入项 → `mirrorable`。

`first_blocking_dependency` 是直接阻塞依赖，`root_blocking_cause` 是沿依赖链找到的首个根因，二者一同写入 `dependency_path`。

### 批次与暂缓

通道按依赖优先的 SCC DAG 顺序处理制品。批次只包含 `needs_write=true` 的可镜像项，同一批内总字节不超过 `batch_bandwidth_bytes`，且依赖项总在依赖者之前。替换项按“新字节数”计带宽，按“新大小 - 旧大小”计磁盘增量。

磁盘配额不足或单制品大于批次带宽的项进入暂缓清单，输出逐项字节数、通道累计字节数、配额余量投影和原因码。

### 增量与全量

增量路径从初始全量计划开始，每个事件：

1. 比较事件前后的制品、策略选择、库存、仓库在线状态和运行态可达性签名。
2. 以变化制品为种子，沿真实“依赖者”反向边计算传递闭包。
3. 只重算受影响通道；通道配额会耦合同一通道内的制品，因此受影响通道整体重建。
4. 对策略回退、策略激活、拓扑变更、仓库上下线检查点运行一次独立全量重建并比对。

最终全量基准完全独立地重放 `state.json + events.json`，不使用增量缓存。比对包括决策指纹、可镜像集合、暂缓集合、禁止集合、首阻塞依赖、批次、账目和清理候选；首个分歧定位到通道、制品和字段。

### 账目守恒

每条通道账目同时计算：

```text
mirror_bytes = Σ needs_write.transfer_bytes
             = Σ batch.items.size_bytes
disk_after  = disk_before + Σ needs_write.disk_delta_bytes
```

所有通道和全局都执行守恒检查。若失败，`ledger.discrepancies` 会给出 `source_channel`、涉及制品、按事件序排列的 `event_sequence`、失败检查和两侧账目数字。

### 孤儿与断链

清理候选必须同时满足：未被任何通道仓库引用、未进入镜像批次、未暂缓、未命中硬禁止。原因码：

- `NO_CHANNEL_REFERENCE`：所有通道均无引用。
- `BROKEN_DEPENDENCY_CHAIN`：依赖被删除，保留完整断链路径。

`cleanup.consistency_audit` 显式检查候选与镜像、暂缓、硬禁止集合无交集。

## 固定样本边界

`fixed-seed-621` 的人工边界：

- 预发布通道配额 `900` 字节，初始占用 `420`；写入 `api=300`、`cli=150`、`dr-tool` 替换增量 `0`、`new=30` 后恰好为 `900`。
- `tiny=1` 字节在余量为 `0` 时投影为 `-1`，进入容量不足。
- 灾备批次 `dr-tool=120` + `audit=130` 恰好等于带宽上限 `250`，依赖在前。
- 制品环 `cycle-a ↔ cycle-b` 与仓库环 `pre → dr → pre` 均被识别。
- 策略回退到 v2 时，替换冻结和 optional deny 生效；恢复 v3 后重新允许替换。
- 预发布仓库下线时，灾备路径中断；加入 `prod → dr` 直连后恢复；检查点与最终全量基准完全一致。
- 删除 `shared` 后，`optional` 通过反向依赖闭包进入受影响集合，并成为 `BROKEN_DEPENDENCY_CHAIN` 清理候选。
