废物收运平台的车载称重终端每趟收运都会向接入服务推送重量与收运事件，接入服务按版本分多组副本跑在若干可用区节点池上。平台最近新增了一个可用区，运维在把新版接入服务声明为按可用区均摊的硬约束、旧版只写了软偏好之后，观察到新版副本全部落进新可用区，旧版副本仍堆在旧可用区，另有若干 Pod 长时间排不上队而平台只回一句不可放置，单侧可用区的接入实例开始出现运单积压。运维无法区分这是声明本身在节点池上无解、还是评估顺序把顺序敏感的部分放错了位置，也无法向收运业务方交代到底是该扩节点池还是该改声明。现在需要一套能在本机对一批节点池、多版本声明与待放置 Pod 请求给出逐 Pod 裁决与可解释归因的放置可行域判定内核，并把整批判定结果写入本地库供复盘。

运行条件：
运行环境为 Linux（WSL Ubuntu），Python 解释器可用，jsonschema 与 PyYAML 用于声明校验与解析，SQLite 以 Python 标准库 sqlite3 访问。
输入为本地工作区内以 JSON 与 YAML 文件形式提供的节点池清单、多版本工作负载声明与待放置 Pod 请求，规模在题面给出的区间内，业务语义由平台字段定义确定。
结果判定依据为节点池清单与声明定义本身，正确性以字段语义与拓扑分布规则的一致关系确定，不依赖外部服务或线上集群。

业务要求：
1. 对每份工作负载声明，凡 whenUnsatisfiable 为硬约束的拓扑分布规则，在全部已放置 Pod 上按 topologyKey 聚合后的实际最大偏斜值不得超过声明的 maxSkew，违反硬约束的 Pod 数必须为零；声明在给定节点池上本身无解时，该声明下全部相关 Pod 进入不可放置且结果中指明相互冲突的规则，不得把硬约束静默降级为软偏好。
2. 在节点 12 至 60 个、声明 5 至 20 份、单版本副本 2 至 40 个的评估负载下，从加载节点池清单与待到全部裁决落定，端到端耗时不超过 90 s 且进程峰值常驻内存不超过 400 MiB；若峰值常驻内存不超过 260 MiB，端到端耗时可放宽至 140 s；两种组合下其余各条要求的目标界限均不得放宽，也不得通过丢弃 Pod、跳过资源核验或省略硬约束校验来换取资源指标。
3. whenUnsatisfiable 为软偏好时，已放置 Pod 的实际最大偏斜值不得超过其 maxSkew；若在该声明的可行域内确实无法达到偏斜阈值，则每个超出阈值的 Pod 必须出现在降级清单中，并附所属拓扑域以及该域当前的副本计数，未被列入降级清单的软约束 Pod 的偏斜超限数必须为零。
4. 字段缺省、同一版本重复提交声明、以及节点池中可用拓扑域数量少于 maxSkew 所要求的域数这三类情形，评估结论须与节点池实际状态一致：缺省字段补齐平台缺省语义后的偏斜结果与显式声明一致，同版本重复声明按版本标签合并后副本总数与放置结果一致，域数不足的声明判为不可满足且其相关 Pod 全部列入不可放置，三类情形的判定错误数合计为零。
5. 每个不可放置或排队 Pod 的归因类别必须与其真实阻塞条件相符：被标为资源不足的 Pod 放进候选拓扑域内的任一节点后仍应无法放置，被标为拓扑域不足的 Pod 所在声明换到域数足够的节点池后仍应不可放置，上述两类反例合计不超过归因总数的 5%；任何被标为硬约束互斥的 Pod 必须能指出至少两条相互冲突的声明规则。
6. 同一份节点池清单与同一批待放置请求，在 Pod 请求顺序任意排列、节点清单条目顺序被打乱后，逐 Pod 的放置节点、所属拓扑域以及每份声明的硬约束可满足性结论保持不变，出现差异的 Pod 数不超过 Pod 总数的 1%，且差异只允许出现在声明明确依赖放置顺序的软约束降级路径上，硬约束判定结果不得随顺序变化。
7. 逐 Pod 的放置裁决、每份声明的可满足性结论、软约束实际偏斜值与降级清单、不可放置归因以及运行期聚合统计写入本地数据库后，在无人工干预的情况下再次读取得到与写入时一致的裁决内容；数据库中的记录量不超过 Pod 总数加声明数加归因条目数之和，聚合统计只保留端到端耗时与峰值常驻内存两项，逐 Pod 明细不重复留档。
8. 当被标为污点不匹配或资源不足的 Pod 因节点池变化而出现新可行域时，其裁决必须在新一轮评估中随节点池状态更新，旧结论不得残留；一次评估中污点不匹配类的误判与残留旧结论数合计不得超过该类 Pod 数的 5%，同时承载这些 Pod 的声明其硬约束判定结论须与更新后的节点池一致。

验收：
硬约束零违反、归因与顺序无关性达标，且耗时内存按两种允许组合之一共同成立。

---

# 实现说明：多版本拓扑放置可行域内核

本仓库提供完全本地、确定性、单进程的放置裁决内核。它读取节点池清单、多版本工作负载声明和待放置 Pod 请求，输出逐 Pod 裁决、声明级硬约束结论、软约束偏斜与降级清单、可解释归因，并将整批结果写入 SQLite。

## 一键验证

```bash
./scripts/verify.sh
```

该脚本依次执行编译检查、`pytest` 和 `tools/acceptance.py`。验收会生成 60 节点、20 份合并声明、358 个 Pod 的固定种子全规模数据，运行 CLI、独立审计、文件/Pod 顺序重排、拓扑域扩容反事实和两轮节点池更新，并写入 `artifacts/acceptance-report.json`。

当前环境最近一次完整结果为 22 项验收全部通过；全规模 CLI 内部端到端约 0.25–0.35 秒，进程峰值 RSS 约 38 MiB。另构造过 60 节点、20 声明、每声明 40 Pod（800 Pod）的极限负载，单次评估约 0.7 秒且硬约束零违反。

## 常用命令

```bash
# 生成固定种子演示/全规模数据
python3 main.py generate --out data/mixed --scale full --seed 20261212

# 对任意输入目录执行裁决并写库
python3 main.py run --input data/mixed --db artifacts/placement.db --summary artifacts/placement-summary.json

# 回读 SQLite 并打印记录数与两项运行指标
python3 main.py verify-db --db artifacts/placement.db

# 运行单元测试
python3 -m pytest -q
```

`run --input` 可以指向目录或单个 JSON/YAML/JSONL 文件。加载器按文件名和内容键自动区分节点池、声明与 Pod；同一目录中的 `.json`、`.yaml`、`.yml`、`.jsonl` 都会解析。`expectations.json`、`summary.json`、验收报告等非输入文件会被跳过。

## 输入契约

内核同时接受题面风格的 Kubernetes 驼峰字段和平台 snake_case 别名，并在内部归一化为：

- 节点：`node_id`、`pool_id`、`labels`、`taints`、`capacity`、`used`、`free`、`ready`、`unschedulable`。
- 节点池：`nodePools/node_pools` 包装对象，或带 `poolId/nodePool` 的节点列表；池级标签和污点会继承给节点。
- 声明：`declarationId`、`workloadId/app`、`version`、`replicas`、`nodePoolIds`、`resources.requests`、`tolerations`、`topologySpreadConstraints`。
- 拓扑规则：`ruleId`、`topologyKey/topology_key`、`maxSkew/max_skew`、`whenUnsatisfiable`、`minDomains` 或 `requiredDomains`、`labelSelector`、`nodePools/scope`。
- Pod：`podId`、`declarationId` 或 `workloadId+version`、`resources.requests`、`tolerations`、`nodeSelector/nodeAffinity`、`labels`。

资源量支持 `500m`、`1` 核、`512Mi`、`1Gi`、数值 MiB 以及 `cpu_millicores/memory_mib` 规范字段。污点支持 `key=value:NoSchedule` 字符串和对象；容忍支持 `Equal` 与 `Exists`。节点选择器支持 `matchLabels` 和常用 `matchExpressions` 操作。

缺省语义为：`topologyKey=topology.kubernetes.io/zone`、`maxSkew=1`、`whenUnsatisfiable=soft`（旧版平台缺省偏好）、`minDomains=1`。因此省略 `maxSkew` 的规则与显式 `maxSkew:1` 归一化后一致。

## 裁决与归因语义

- 同一 `workloadId + version`（或版本标签签名）的重复提交会合并为一份声明；声明 ID、来源记录数和副本数保留在结果中，重复拓扑规则去重。
- 拓扑域集合取“声明节点池范围”与“规则自身 `nodePools/scope`”的交集；偏斜按该拓扑键下全部域计数，`actual_max_skew=max(counts)-min(counts)`。
- 硬约束（`DoNotSchedule/hard/硬约束`）在放置过程中逐候选节点校验，最终再独立重算；有已放置 Pod 时硬违反数必须为零。声明的硬拓扑集合在给定节点池上无解时，该声明全部相关 Pod 置为 `unplaceable`，并给出规则 ID、可用域、冲突类型或联合搜索诊断。
- 软约束（`ScheduleAnyway/soft/软偏好`）不阻断放置；内核用确定性平衡评分和局部移动最小化偏斜。若资源/节点范围使阈值不可达，则把高负载溢出域中的每个 Pod 写入 `degradations`，包含 `topology_domain` 与 `domain_replica_count`。
- 归因码包括 `RESOURCE_INSUFFICIENT`、`TAINT_MISMATCH`、`NODE_SELECTOR_MISMATCH`、`TOPOLOGY_DOMAIN_INSUFFICIENT`、`HARD_CONSTRAINT_CONFLICT` 和 `HARD_RULE_UNSATISFIABLE`。验收器会做反事实探针：资源归因要求候选域内节点按最终已分配量仍无法容纳；污点归因要求不存在可通过污点/选择器的节点；域不足要求可用域少于要求；硬冲突归因必须列出至少两条规则。
- 所有排序均按规范 ID 和确定性评分完成，不使用随机数或输入数组顺序。Pod 顺序、节点顺序和节点池条目顺序重排后，逐 Pod 节点/域/状态与声明硬结论保持一致；验收中的差异数为 0。
- 新一轮评估使用同一数据库路径时会重建三张明细表，因此节点池扩容、污点移除或容量增加后的结论不会残留旧归因。

## SQLite 复盘库

数据库只保留三张业务记录表：

- `pod_decisions`：每个 Pod 一行，保存状态、节点、拓扑域、归因码和完整规范 JSON。
- `declaration_results`：每份合并声明一行，保存可满足性、偏斜指标、降级清单、冲突规则和完整 JSON。
- `attributions`：每条不可放置/排队归因一行，保存类别、原因、证据和完整 JSON。

业务记录总数恒为 `Pod 数 + 声明数 + 归因条目数`。端到端耗时（毫秒）写入 SQLite `user_version`，峰值 RSS（KiB）写入 `application_id`，并通过 `run_metrics` 视图暴露 `elapsed_seconds` 与 `peak_rss_mib` 两项聚合统计；不另建重复的 Pod 明细归档。`storage.assert_readback_matches` 会在写入后重新读取并逐数组比对。

`artifacts/placement.db` 是对 `data/mixed` 固定种子场景运行得到的演示复盘库；`artifacts/placement-summary.json` 是不含逐 Pod 重复明细的摘要。重新运行 `python3 main.py run ...` 会覆盖该批次结果。

## 代码结构

- `placement_kernel/loader.py`：文件发现、YAML/JSON/JSONL 解析、别名归一、版本合并和 jsonschema 校验。
- `placement_kernel/matching.py`：资源无关的污点、容忍、标签、亲和和节点池匹配。
- `placement_kernel/topology.py`：拓扑域索引、偏斜计算和小规模硬约束搜索。
- `placement_kernel/engine.py`：确定性批量裁决、资源分配、软约束平衡、降级与归因生成。
- `placement_kernel/auditor.py`：独立不变量、反事实归因、记录边界和顺序等价审计。
- `placement_kernel/storage.py`：SQLite schema、事务写入、回读比对和指标持久化。
- `placement_kernel/generator.py`：固定种子全规模/边界场景和节点池更新夹具。
- `tools/acceptance.py`：端到端验收；`tests/test_kernel.py`：回归测试。
