# 精简配置卷空间回收内核

面向公共档案开放目录平台的本地可反复运行的回收内核：读入卷声明、逻辑到物理块
映射、快照引用表与回收触发配置，精确判定每卷的可回收空洞块与受保护块，分批
执行回收，逐块核验一致性，并输出可复核的空间回收账目。仅依赖 Python 3 标准库，
全部状态持久化于 SQLite。

## 运行环境

- WSL Ubuntu + Python 3（无需第三方包）

## 快速开始

```bash
# 载入确定性样本输入（normal：两卷正常；anomaly：一卷异常一卷正常）
python3 -m reclaim --db demo.db load samples/normal.json samples/anomaly.json
python3 -m reclaim --db demo.db analyze    # 块分类、引用计数、空间指标、诊断
python3 -m reclaim --db demo.db plan       # 按阈值与批量上限生成分批计划
python3 -m reclaim --db demo.db execute --crash-after 2   # 模拟第 2 批后中途失败
python3 -m reclaim --db demo.db replay     # 重放回收日志，收敛到一致状态
python3 -m reclaim --db demo.db verify     # 逐块核验回收前后内容摘要
python3 -m reclaim --db demo.db ledger --out ledger.json  # 输出空间回收账目

# 或一键跑完（崩溃后自动重放）
python3 -m reclaim --db run.db run --crash-after 1

# 单元测试（16 个用例覆盖全部业务要求）
python3 -m unittest discover -s tests -v
```

也可以直接运行 `bash scripts/demo.sh` 查看完整演示。

## 输入格式（JSON）

```json
{
  "config": {"reclaim_threshold_ratio": "0.20", "batch_limit": "2"},
  "volumes": [{"volume_id": "vol-a", "logical_blocks": 16, "block_size": 64,
               "metadata_reserved": 1, "declared_mapped_blocks": 5}],
  "physical_blocks": [{"volume_id": "vol-a", "phys_addr": 100, "content": "auto"}],
  "block_map": [{"volume_id": "vol-a", "logical_addr": 0, "phys_addr": 100}],
  "snapshots": [{"snapshot_id": "snap-a1", "volume_id": "vol-a",
                 "created_at": "2024-06-01T00:00:00"}],
  "snapshot_refs": [{"snapshot_id": "snap-a1", "logical_addr": 1, "phys_addr": 101}]
}
```

- `content` 支持 `auto`（按卷与地址确定性生成）、`zero`（全零块）、
  `text:...`、`hex:...`，缺省为 `auto`。
- `metadata_reserved`：卷起始的元数据保留逻辑块数。
- `declared_mapped_blocks`：卷声明的映射条目数，与实际不一致时给出
  `MAPPED_COUNT_MISMATCH` 诊断，不做静默补齐。

## 设计要点

- **块分类**：逻辑块分为元数据保留 / 已映射 / 未映射空洞三态；物理块按引用
  计数（卷自身映射 + 各快照引用）分为受保护（>0）与可回收空洞（=0），每个块
  都输出判定理由与引用来源列表。
- **空间指标**：区分"映射但内容全零"与"真正未映射"两类空洞，均不计入有效
  使用但分别计数；空洞占比 = 可回收物理块 / 精简分配物理块。
- **分批计划**：空洞占比达到 `reclaim_threshold_ratio` 才触发；批内按物理地址
  排序，每批不超过 `batch_limit` 块；重复规划幂等，已被未完成批次占用的块不会
  重复计入。
- **事务与重放**：每个批次在单个事务内更新物理块状态、卷元数据
  （`reclaimed_total`）并写入 `reclaim_log`；`--crash-after N` 注入中途失败
  （批次停留在 `executing`），`replay` 幂等重放所有未完成批次，随后检查不
  存在指向已回收块的悬空引用。
- **核验**：回收前在 `content_digests` / `snapshot_digests` 记录内容摘要基线；
  回收后逐块比对——受保护块内容不变、已回收块在卷与快照中不可见、快照每条
  引用仍可读且内容一致，结果写入 `verify_report`。
- **账目**：每卷回收前后分配量与有效使用量、每批回收块数与释放字节、受保护
  块清单（含引用来源）、按快照归并的引用统计；`independent_recompute` 从
  `raw_inputs` 保存的原始输入独立复算可回收集合，校验不多收、不漏收、分配
  量差值吻合。
- **异常输入**：引用不存在的物理块、缺映射条目 / 声明数不符、同一块被重复
  映射等逐条告警（`diagnostic` 表），异常卷不进入回收批次；核验阶段也会把
  快照的悬空引用标为 FAIL。

## 目录结构

```
reclaim/            内核包
  db.py             SQLite 模式与确定性逻辑时钟
  ingest.py         输入载入与静态诊断
  analyze.py        块分类、引用计数、空间指标
  plan.py           分批回收计划
  execute.py        事务执行、模拟故障、日志重放、一致性检查
  verify.py         逐块内容摘要核验
  ledger.py         空间回收账目与独立复算
  cli.py            命令行入口
samples/            人工构造的确定性样本输入
tests/              单元测试（unittest，标准库）
scripts/demo.sh     端到端演示脚本
```
