电子合同与印章服务的签署平台横跨签约网关、合同服务、身份核验、印章服务与存证服务等多个节点，签署请求失败后SRE只能看到各节点按自身时钟打点的span，节点间的漂移让父子span的时间顺序错乱，用印事件也常常挂不到正确的调用节点上，延迟到底出在核验还是盖章难以判断。平台每日新增的签署调用链数量可观，全量重算代价高，而失败链路又必须尽快给出可解释的归因结论。SRE需要在本地把原始span、用印事件和调用标识整理成可校正、可重建、可增量刷新的诊断视图，既能对历史批次做一致性核验，也能在追加新链路后快速给出受影响的调用链结论。

任务环境与准备：
准备 Linux（WSL Ubuntu）下的 Python 运行环境，仅使用标准库 sqlite3、http.server 等模块，无需安装第三方包。
在本地工作目录创建项目结构，样本由内置固定种子生成器产出的span集与用印事件文件提供，不依赖真实签署平台或外部服务。
确认本机可启动本地HTTP服务并写入SQLite快照文件，验收过程通过追加批次与注入缺失span复现增量重建。

业务要求：
1. 读取按逻辑时刻排列的原始span集（trace标识、span标识、父span标识、服务标识、操作名、本地起止时间与状态）以及用印事件，建立以服务为单位的调用标识索引，并按trace标识把span划分为待重建的调用链分组。
2. 对每个服务与基准服务之间的同一调用标识父子span对，利用子span在父span本地时间范围内的往返边界估计时钟偏差，给出偏差点估计与不确定性区间，并明确标记因边界过窄或父子缺失而无法可靠估计的服务对。
3. 用估计出的偏差校正所有span时间戳，校正后必须保持父span覆盖子span、同一span结束不早于开始的因果不变量；当校正导致区间倒置或越界时，按可追溯规则修正并记录修正原因，而不是静默丢弃。
4. 依据校正后的时间戳与父子关系重建每条签署调用链的树形拓扑，识别孤儿span与缺失父span并归入相应诊断类别，同时生成跨服务的调用边与边的耗时与状态。
5. 把印章服务的用印事件按请求标识与时间邻近度关联到调用链中最可能的span节点，输出关联依据置信度，对同时匹配多个节点的事件给出歧义记录而不是强行绑定。
6. 在重建的调用链上计算关键路径与各节点对端到端延迟的贡献占比，输出可用于延迟归因的排序清单，并能区分由核验、盖章还是存证阶段贡献的主要延迟。
7. 当追加新span或某条已有span缺失时，仅对受影响的调用链做增量重建，并通过版本号与调用链指纹判定哪些结果需要重算，最终结果必须与全量重建一致。
8. 提供本地HTTP接口接收批次数据并返回偏差估计、校正后调用链树、关键路径与归因清单，以SQLite保存调用链快照支持中断后按版本恢复与查询，对非法span集返回整数退出码与E_xxx业务码。

验收：
用已知时钟偏差的span集核对偏差估计、校正后拓扑与关键路径，注入乱序缺失span验证增量重建与全量重建一致。

---

## 项目实现（sigdiag）

纯标准库实现（`sqlite3` / `http.server` / `argparse`），无需第三方包，Python 3.8+。

### 目录结构

- `sigdiag/models.py` — span / 用印事件校验、按服务的调用标识索引、按 trace 分组（需求 1）
- `sigdiag/skew.py` — 父子 span 往返边界交集的时钟偏差估计，点估计 + 不确定性区间，标记 `BOUND_TOO_NARROW` / `MISSING_PAIR` / `INCONSISTENT_BOUNDS` / `NO_PATH_TO_BASELINE`（需求 2）
- `sigdiag/correct.py` — 按服务偏移校正时间戳，强制父覆盖子、结束不早于开始，修复全部落 `repairs` 记录（需求 3）
- `sigdiag/rebuild.py` — 树形拓扑重建，`MISSING_PARENT` / `ORPHAN_SPAN` / `CYCLE_DETECTED` 诊断分类，跨服务调用边（需求 4）
- `sigdiag/sealassoc.py` — 用印事件按请求标识 + 时间邻近度关联，输出置信度，多候选保留歧义记录（需求 5）
- `sigdiag/critical.py` — 关键路径、节点独占耗时占比、按 核验/盖章/存证 阶段归因排序（需求 6）
- `sigdiag/engine.py` — 版本号 + 调用链指纹 + 偏移摘要（量化滞回）判定重算范围，增量与全量一致（需求 7）
- `sigdiag/store.py` — SQLite 快照：批次、span、事件、按版本的 trace 结果与偏差快照，支持中断恢复（需求 8）
- `sigdiag/server.py` — 本地 HTTP 接口；`sigdiag/cli.py` — 命令行；`sigdiag/generator.py` — 固定种子（20261201）样本生成器
- `sigdiag/verify.py` / `tests/verify.py` — 验收检查（30 项）

### 快速开始

```bash
# 生成固定种子样本（含已知时钟偏差与异常注入）
python3 -m sigdiag generate --out artifacts/sample

# 依次摄入三个批次（追加批次 + 撤回 span 注入），默认增量重建
python3 -m sigdiag rebuild --db artifacts/sigdiag.db \
  --batch artifacts/sample/batch_001.json \
  --batch artifacts/sample/batch_002.json \
  --batch artifacts/sample/batch_003.json

# 强制全量重建（用于与增量结果比对）
python3 -m sigdiag rebuild --db artifacts/sigdiag.db --full

# 启动本地 HTTP 服务
python3 -m sigdiag serve --db artifacts/sigdiag.db --port 8765

# 查询单条调用链诊断结果
python3 -m sigdiag query --db artifacts/sigdiag.db --trace t-0003

# 运行全部验收检查
python3 tests/verify.py        # 或 python3 -m sigdiag verify
```

### HTTP 接口

- `POST /v1/batches` — 摄入批次（`spans` / `seal_events` / `retract_span_ids`），返回偏差估计、校正后调用链树、关键路径与归因清单
- `GET /v1/traces/{trace_id}` — 单条调用链最新诊断结果
- `GET /v1/skew` — 最新时钟偏差估计；`GET /v1/versions` — 版本列表；`GET /v1/index` — 服务→调用标识索引；`GET /health`

### 错误码与退出码

非法输入返回 HTTP 400 并以整数退出码退出 CLI：
`E_INVALID_SPAN=2`、`E_INVALID_EVENT=3`、`E_EMPTY_BATCH=4`、`E_BAD_JSON=5`、`E_DUPLICATE_SPAN=6`、`E_UNKNOWN_TRACE=7`、`E_UNKNOWN_VERSION=8`。
