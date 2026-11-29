# 再生资源包件凭证切片归档内核

纯 Python 3 标准库实现（`sqlite3`、`hashlib`、`struct`、`json`、`random`，
时间计算使用 `datetime`），无第三方依赖，无外部服务。样本与事件流由固定
种子 `20261130` 生成，切片与索引持久化在本机单个 SQLite 文件中。

## 目录结构

- `main.py`：命令行入口，可分步执行或一键 `demo`。
- `recycle_archive/storage.py`：SQLite 建表、连接包装与读取跟踪。
- `recycle_archive/common.py`：头部 struct 编解码、SHA-256 摘要、千分舍入口径。
- `recycle_archive/generator.py`：固定种子的凭证、照片与事件流生成。
- `recycle_archive/archiver.py`：头部/数据切片归档、引用计数、结算、重包差异。
- `recycle_archive/retrieval.py`：复合键定位、头部调阅与按需数据重组。
- `recycle_archive/reclamation.py`：保留期 + 版本数双判定回收。
- `recycle_archive/lineage.py`：重包链追溯与异常标记。
- `recycle_archive/audit.py`：全量扫描原始凭证的独立基准核对。
- `recycle_archive/accounting.py`：可复原存储账目与引用计数校验。

## 切片模型与复合键

复合键为 `(package_id, version_no, slice_no)`：

- `slice_no=0` 固定为头部索引切片，存放类别、毛重、皮重、称重设备号、
  含杂率、含水率、质检员、检验时刻 8 个字段，使用长度前缀 + struct 编码。
- `slice_no>=1` 为照片数据切片，按 2048 字节定长切分（尾片更短），
  以切片内容 SHA-256 摘要寻址存入 `data_slices`，相同内容只存一份。
- `slice_manifest` 记录每个版本的切片顺序、类型、长度与摘要；
  `data_slices.refcount` 等于引用该切片的清单行数，回收时逐行递减，
  归零即删除并释放字节。

## 结算口径（整数克 / 千分）

- 净重 = 毛重 − 皮重。
- 扣杂 = `round_half_up(净重 × 含杂率 / 1000)`。
- 扣水 = `round_half_up((净重 − 扣杂) × 含水率 / 1000)`。
- 结算重量 = 净重 − 扣杂 − 扣水。
- 半值向上通过整数式 `(分子 + 500) // 1000` 实现，账目内附 `rounding_basis`。

## 版本与回收

- 退回重包事件写入新版本，旧版本转为 `superseded` 基线保留，不覆盖。
- 新版本未变化字段在 `field_digests` 中标记 `reused_from_version`，
  差异清单声明 `reused_old_digest=true`；照片内容不变时数据切片摘要复用，
  引用计数相应累加而不重新切分。
- 回收保护集合：同包件最新 `keep_last=2` 个版本与任何 `active` 版本。
- 其余版本同时满足年龄 ≥ `retention_days=30` 天才可回收。
- 回收只释放数据切片，头部索引切片始终保留；回收版本标记为
  `reclaimed`，其重量与质检字段仍可通过头部复合键调阅。

## 命令

```bash
python3 main.py demo                 # 一键完整流程，输出单个 JSON 报告
python3 main.py init --force         # 固定种子生成样本与事件流
python3 main.py archive              # 切片归档 + 结算账目 + 切片清单
python3 main.py retrieve --package PKG-001 --mode header_only
python3 main.py retrieve --start-ts 2026-10-10T00:00:00 --end-ts 2026-10-20T23:59:59
python3 main.py retrieve --package PKG-001 --mode full
python3 main.py repack               # 处理退回重包并输出逐字段差异
python3 main.py gc                   # 回收旧版本数据切片
python3 main.py lineage              # 重包链追溯
python3 main.py audit                # 独立基准核对
python3 main.py accounts             # 可复原存储账目
```

默认数据库为 `data/archive.sqlite`，可用 `--db` 覆盖。所有步骤可反复运行：
已归档/已应用事件自动跳过；重新打开数据库即沿用持久化状态，无需重新切分。

## 验收映射

- 逐包整数克结算与头部切片来源：`archive` 输出的 `settlement_accounts[*].field_sources`。
- 头部调阅不读数据切片证明：`retrieve` 输出的 `data_slice_read_count=0` 与 `no_data_slice_proof`。
- 重包差异与摘要复用：`repack` 输出的 `field_diffs` 与 `reused_field_digests`。
- 回收账目与零引用：`gc` 的 `released_bytes`、`accounts` 的 `zero_reference_live_slices=0`。
- 追溯链与异常：`lineage` 的 `chain_integrity` 与 `anomalies`。
- 全量基准核对：`audit` 的 `result=consistent`，不一致时给出首个包件、版本、字段、切片键与重算口径。
