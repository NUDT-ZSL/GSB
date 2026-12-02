# 海岸巡测缓存内核（Coast Survey Cache Kernel）

面向海岸巡测平台“无人机影像 + 潮位 + 卫星切片 → 岸线变化评估模型 → 推理网关缓存 → 多台巡测终端”
链路的**可核对缓存内核**。它在本机用固定种子反复生成确定性样本，把请求流与模型版本事件解析、
`区域编码 + 模型版本` 联合缓存键、LRU 容量驱逐、TTL 过期驱逐、版本失效、缓存值与直接推理逐请求比对、
SQLite 持久化与重启恢复、三项指标运行时累加与日志独立复算、一致性差异诊断视图串成一条完整链路，
供运维在版本切换当晚指认旧版本残留并判定清空范围。

## 环境准备

- WSL Ubuntu + Python 3（开发验证环境为 Python 3.14 + NumPy 2.5.5；要求 Python 3.10+）。
- 依赖仅 `numpy`（特征向量生成与统计复算）；SQLite 使用标准库 `sqlite3`，无需额外服务。

```bash
cd coast_cache_kernel
python3 -m pip install -r requirements.txt   # 仅 numpy（pytest 可选，用于跑单元测试）
```

## 一键运行与验收

```bash
cd coast_cache_kernel
python3 run.py        # 生成数据 -> 全链路运行 -> 重启恢复演示 -> 指标复算比对
python3 verify.py     # 29 项验收断言（含字节级复现、并发场景、重复运行统计相等）
python3 -m pytest tests/ -q   # 可选：内核单元测试
```

`run.py` 可重复执行：每次都用固定种子 `20261203` 重新生成 `data/`（同种子逐字节一致），
并重建 `output/cache_state.db` 与全部诊断产物。也支持：

```bash
python3 run.py --seed 20261203 --data-dir /path/data --output-dir /path/output
python3 recompute_metrics.py --output-dir output   # 仅从请求日志独立复算三项指标
```

## 目录结构

```
coast_cache_kernel/
├── run.py                 # 一键入口：生成 + 流水线 + 重启演示 + 复算比对
├── verify.py              # 验收脚本（29 项断言，输出 output/acceptance_report.json）
├── recompute_metrics.py   # 从 request_log.jsonl 独立复算指标的 CLI
├── restart_restore.py     # 独立进程的 SQLite 恢复 / 快照替换不匹配演示
├── requirements.txt
├── coast_cache/
│   ├── spec.py            # 固定常量、缓存键构造、事件序列指纹、确定性 JSON 工具
│   ├── inference.py       # NumPy 版本化线性推理模型、等级阈值、边界探针向量构造
│   ├── generator.py       # 确定性样本生成器（请求流/版本事件/配置/真值表/摘要）
│   ├── timeline.py        # 事件重放、当前版本解析、键索引与首现记录、键完整性校验
│   ├── kernel.py           # CacheKernel：命中判定、LRU、TTL、版本失效、恢复装载
│   ├── store.py           # SqliteStore：条目+版本归属、事件序列、指纹校验、丢弃旧归属
│   ├── metrics.py         # 运行时累加器 + 日志独立复算 + 逐项比对（含 NumPy 交叉核算）
│   ├── diagnostics.py      # 一致性差异诊断视图（CSV / Markdown / JSON）
│   └── pipeline.py        # 端到端编排与全部日志/报告落盘
├── tests/test_kernel.py   # LRU/TTL/失效/键/指标单元测试
├── data/                  # 生成器输出（7 个文件，同种子逐字节一致）
└── output/                # 运行产物：日志、报告、诊断视图、SQLite 状态库
```

## 数据与场景设计

- 6 个区域 `R01..R06`、8 台终端 `T01..T08`、8 维融合特征向量（岸线位移/潮位异常/卫星水体指数/
  波能/泥沙/开发压力/无云率/置信度），特征版本 `fv-8d-v1`。
- 模型版本链：基线 `mv-2025-01`（t=0 全区域）→ 波浪 A 六个区域在 t=300..525  staggered 切换到
  `mv-2025-07` → 波浪 B `R01/R02/R03` 在 t=1150..1230 切换到 `mv-2025-11`，共 **10 个版本事件**
  （1 基线 + 9 更新）。
- 缓存容量 `4`（小于区域数，强制 LRU  churn）、绝对 TTL `240s`（自条目创建时刻起，命中不延长）、
  时间跨度 1800s、252 条请求；含早高峰、切换波、静默窗口（制造 TTL 驱逐）、恢复流量与晚高峰。
- 每次版本更新前 10s 有 canonical 预热请求保证旧条目仍驻留可被失效，更新后 8s 有 canonical
  切换后请求产生可归因重推理；另有 6 个定向边界探针构造确定性 `E_DIVERGE`，常规观测噪声产生额外
  自然差异。
- 真值表 `data/truth_levels.json` 给出每个区域在每个模型版本下、对 canonical 特征向量的等级
  （0 稳定 / 1 轻度 / 2 中度 / 3 严重）；推理服务是唯一基准，生成器、流水线与验收共用。

## 核心链路与业务要求对应

1. **确定性生成器**：`coast_cache/generator.py` 使用 `np.random.default_rng(SEED)` 与固定序列化，
   产出 `data/` 全部文件；`generation_summary.json` 给出区域数 6、终端数 8、版本事件数 10。
   `verify.py` 重新生成到临时目录并逐字节比对。
2. **解析与键**：键为 `shoreline|<region>|<model_version>`（另附 sha256 短指纹）。同一区域同一版本
   键稳定，不同版本键不同；`output/key_distribution.json/.csv` 记录每条键首次出现的请求 ID、终端与
   时刻，并含 `integrity_check`。
3. **命中/驱逐**：每个请求先做纯读命中判定（`CacheKernel.get_fresh`，不删除、不改序），命中后才
   更新 LRU；随后执行 TTL 清扫，未命中写入后按 LRU 容量逐出。`output/eviction_log.jsonl` 逐次记录
   `eviction_seq`（从 1 连续）、键、所属版本、`reason=capacity|ttl`、触发请求与驱逐前容量。
4. **版本失效**：事件到达时失效该区域所有非新版本条目，`output/invalidation_log.jsonl` 给出受影响
   清单（事件 ID、旧版本、键、等级、命中数等）；切换后该区域新键的首个未命中请求标记
   `reinfer_due_to_invalidation=true` 并归因到事件，计入重推理数；结束时 `residual_old_version_entries_at_end=0`。
5. **逐请求比对**：每请求都调用 `infer_level` 直接推理并与缓存返回等级比较；不一致写
   `output/divergence_log.jsonl`，业务码 `E_DIVERGE`，记录区域、缓存版本、缓存/直接等级与评分，
   `retained=true`，不覆盖任一结果；请求日志保留完整 `divergence` 差异对象。
6. **SQLite 持久化与重启**：`output/cache_state.db` 的 `cache_entries` 表保存键与
   `region_code/model_version` 归属及 LRU/命中字段，`applied_version_events` 保存事件序列，
   `cache_meta.event_sequence_hash` 保存事件序列指纹。`restart_restore.py` 以独立进程打开库：
   指纹匹配才恢复（`output/restart_restore.json`，2026-12-03 运行时恢复 4 条驻留条目且归属一致）；
   复制一份库并篡改为另一条序列指纹（模拟整份快照被替换），恢复校验失败后清空旧归属记录
   （`output/restore_mismatch_report.json`）。
7. **统计与复算**：`output/metrics_runtime.json` 为运行时累加；`recompute_metrics.py` 只读
   `request_log.jsonl`（每条请求内嵌其触发的驱逐记录）独立复算 `metrics_recomputed.json`，
   `metrics_check.json` 逐项比对，`run.py` 失败即非零退出。三项口径：
   - 命中率 `hit_rate = hits / total_requests`（按请求数）；
   - 驱逐率 `eviction_rate = (capacity 驱逐 + ttl 驱逐) / 曾驻留条目实例数`
     （每次 miss 插入一个条目实例；版本失效移除的条目仍在分母内，单独统计）；
   - 重推理比例 `reinfer_ratio = 失效对应重推理请求数 / total_requests`。
   NumPy 向量化计数与 `np.mean` 作为交叉核算一并写入复算文件。
8. **诊断视图**：`output/diagnostics_view.csv` / `.md` / `.json` 按区域列出全部缓存键、所属版本、
   是否当前版本、是否仍驻留、最近命中时刻与该次命中的缓存/直接等级、累计差异数、最近一次
   E_DIVERGE 等级、状态（CONSISTENT / DIVERGED / RETIRED_VERSION_KEY）与建议动作，并给出
   `clear_scope`：`FULL_CACHE_CLEAR`（发现旧版本驻留）/ `TARGETED_REGION_CLEAR`（当前版本有差异）/
   `NO_CLEAR_ONLY_AUDIT`（差异均在退役版本）/ `NO_CLEAR_NEEDED`。

## 本次确定性运行的典型结果（种子 20261203）

| 指标 | 数值 |
| --- | --- |
| 请求数 /  distinct 键数 | 252 / 15（6 个 v1 + 6 个 v2 + 3 个 v3） |
| 命中 / 未命中 | 155 / 97，命中率 ≈ 0.6151 |
| 容量 LRU 驱逐 / TTL 过期驱逐 | 74 / 10，驱逐率 ≈ 0.8660（84/97） |
| 版本失效条目 / 失效归因重推理 | 9 / 9，重推理比例 ≈ 0.0357（9/252） |
| E_DIVERGE 差异条目 | 18（含 6 个定向探针，全部命中并记录） |
| 结束时旧版本残留 | 0；终态驻留 4 条（= 容量） |

重复运行 `python3 run.py && python3 verify.py`，`metrics_runtime.json` 与四份 JSONL 日志逐字节一致
（`verify.py` 的“重复运行统计与逐请求日志逐项相等”项会在临时目录再跑一次流水线比对）。

## 验收对照

- `python3 verify.py` 输出 `output/acceptance_report.json`，29 项检查全部 PASS，覆盖：
  生成字节级复现、键稳定/版本区分/首现元数据、驱逐序号连续与原因合法、命中先于驱逐、
  失效清单与重推理归因、零旧版本残留、E_DIVERGE 字段与交叉一致、真值基准与首键对齐、
  直接推理可复算、诊断视图覆盖、SQLite 重启恢复与快照替换丢弃、指标复算逐项相等、
  版本更新+容量满并发小场景（旧条目失效/被 LRU 逐出、新条目保留）、重复运行相等。
- 单元测试：`python3 -m pytest tests/ -q`（5 项）。

## 设计约束与边界

- 所有时间均为相对固定基准 `2026-12-03T08:00:00+08:00` 的模拟秒，不读取系统时钟，保证可复现。
- 本内核实现的是**正确参考链路**：键含模型版本 + 事件驱动失效 + 序列指纹恢复，因此版本切换后
  不会把旧版本结论当作当前结论返回；`E_DIVERGE` 用于捕获观测向量边界波动等“缓存值 vs 当场推理”
  的差异并保留证据，而非静默择优覆盖。
- `output/cache_state_foreign.db` 是“快照被替换”负向演示的副本，其中旧归属记录已被演示流程清空；
  正式状态库为 `output/cache_state.db`。
