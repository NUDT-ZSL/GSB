# 光谱实验室范围读取内核

一个仅依赖 Python 3 标准库（`sqlite3`、`struct`、`json`、`hashlib` 等）的本地确定性项目。它从本地生成的共享块卷映像中完成：请求解析、版本可见性筛选、键范围到块映射、SHA-256 摘要校验、损坏/副本选择、区间片段解码、不可读区间归因、SQLite 账目和全量参考对账。

## 快速开始

```bash
cd spectral-range-kernel
python3 --version   # 推荐 Python 3.10+，开发验证环境为 Python 3.14

# 一键生成样本、读取、对账、验收、查询账目，并验证异常请求退出码
bash run_demo.sh

# 或手动执行
PYTHONPATH=. python3 -m spectral_kernel generate \
  --output sample_data/demo_seed_20261207 \
  --seed 20261207

DATA=sample_data/demo_seed_20261207
PYTHONPATH=. python3 -m spectral_kernel read \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/read_result.json"

PYTHONPATH=. python3 -m spectral_kernel compare \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/comparison.json"

PYTHONPATH=. python3 -m spectral_kernel acceptance \
  --image-dir "$DATA/image" \
  --requests "$DATA/requests.jsonl" \
  --ledger "$DATA/ledger.sqlite" \
  --output "$DATA/acceptance_report.json"

PYTHONPATH=. python3 -m spectral_kernel query-ledger \
  --ledger "$DATA/ledger.sqlite"

PYTHONPATH=. python3 -m unittest discover -s tests -v
```

不安装第三方包，也不需要网络或真实光谱数据。

## 目录结构

```text
spectral-range-kernel/
  spectral_kernel/
    generator.py    # 固定种子样本、块、清单、请求、参考真值、验收预期生成器
    codec.py        # 确定性二进制块格式与按索引选择性片段解码
    repository.py   # 映像目录、JSONL 请求、字段校验与路径安全加载
    kernel.py       # 版本可见性、块校验、副本选择、区间读取与不可读区间归并
    compare.py      # 区间结果 vs 同版本全量参考逐键对账与归因
    ledger.py       # SQLite 账目写入与查询
    acceptance.py   # 固定样本逐项验收
    cli.py          # generate/read/compare/acceptance/query-ledger 命令行
  tests/test_kernel.py
  run_demo.sh
  sample_data/demo_seed_20261207/  # 运行生成器后产生的本地样本与账目
```

## 输入契约

生成的 `image/` 目录包含：

- `volume_layout.json`：块卷布局。每个块声明 `block_id`、相对 `path`、`sample_id`、`version`、`revision`、`segment_id`、`copy_role`（`primary`/`replica`）、`replica_of`、`key_start`、`key_end`、`entry_count`。
- `version_records.jsonl`：键值版本记录，每行包含 `sample_id`、`wavelength_key`（整数纳米键）、`version`、`block_id`、`tombstone`，可选 `revision`、`record_id`。
- `checksums.json`：登记 SHA-256 与块大小。内核每次逐请求重算块摘要并与登记值常量时间比较。
- `corruption_injections.json`：损坏注入点及原始/损坏摘要；仅用于审计标注，健康判定始终以重算摘要为准。
- `reference_reads.json`：生成器保留的同版本全量逻辑参考值。
- `expected_acceptance.json`：固定场景的命中块、状态、替代关系和不可读区间预期。
- `blocks/*.blk`：自定义二进制块。

请求文件支持 JSONL（推荐）或 JSON 数组/`{"requests": [...]}`。每个请求至少包含：

```json
{
  "request_id": "REQ-005-B-CORRUPT-NO-REPLICA",
  "sample_id": "SMP-BOREALIS-02",
  "start_key": 510,
  "end_key": 570
}
```

可选 `"version": 2` 固定修订版本；省略或 `"version": "latest"` 时选择该样品最高的非墓碑版本。也接受 `start_wavelength_nm`/`end_wavelength_nm` 别名；本样本波长键本身就是整数 nm。

## 读取语义

1. 先用 `sample_id` 与闭区间 `[start_key, end_key]` 选出候选版本记录。
2. 解析版本可见性：默认选择最高非墓碑版本；固定 `version` 时只观察该版本。每条候选记录都输出 `included` 与 `reason_code`，例如 `VISIBLE_RECORD`、`TOMBSTONED_RECORD`、`OLDER_VERSION_SUPERSEDED`、`PINNED_VERSION_MISMATCH`。
3. 由可见记录得到实际命中主块；同时输出布局中同样品、同键区间重叠的 `layout_range_mappings` 供审计。
4. 对每个命中块重算 SHA-256：
   - 摘要一致：`USABLE`，直接作为来源。
   - 摘要不符或文件缺失：`CORRUPT`，按 `segment_id`/`replica_of` 查找同样品、同版本副本。
   - 健康副本：副本块记为 `REPLICA_USABLE`，主块账目中写入 `replacement_block_id`，结果标记 `replica_used=true`。
   - 无健康副本：该块负责的可见键进入 `BLOCK_CORRUPT` 不可读区间。
5. 块内索引按波长键排序；内核只 seek 并解码目标键/请求闭区间内的 JSON 帧，未命中片段不解析。`decoded_bytes` 统计实际解码帧的编码字节数。
6. 对请求区间内每个整数键做闭环核对：返回值数 + 不可读键数等于区间键数。相邻且归因签名相同的缺键合并为区间。
7. 不可读区间 `reason_code` 只有两大类：
   - `VERSION_NOT_COVERED`：子因为 `NO_VERSION_RECORD`、`SELECTED_VERSION_GAP`、`TOMBSTONE_COVERED`、`PINNED_VERSION_NOT_COVERED`。
   - `BLOCK_CORRUPT`：子因为 `UNRECOVERABLE_BLOCK`，并列出具体 `source_block_ids`。
   - 同一请求中两类原因相邻或并存时分别生成区间，不合并归因。

## 二进制块格式

```text
MAGIC(8) = SPKBLK01
固定小头头部(52 bytes): format/identity lengths/version/key_count/
                       index_offset/index_length/payload_offset/payload_length
UTF-8 block_id + sample_id + revision
排序索引: key(int64), frame_offset(uint64), frame_length(uint32), flags(uint16)
载荷: 每个键对应一个 canonical JSON 对象帧
```

校验和覆盖整个原始块字节；损坏注入在生成清单后翻转载荷字节，因此重算必然与登记摘要不同。

## 固定种子样本场景

默认种子 `20261207` 生成 3 台仪器、8 个版本规划、59 个物理块（含 1 个副本块）、2001 条版本记录、10 个主请求和 4 行故障请求文件。

| 请求 | 覆盖点 | 预期结论 |
|---|---|---|
| `REQ-001-A-REPLICA-CROSS` | A v3，430–490，跨 3 块 | C440 主块损坏，C440-R1 同版本副本接管；61/61 键返回 |
| `REQ-002-A-VERSION-HOLE` | A v3，630–660 | 650–652 版本缺口；28/31 键返回 |
| `REQ-003-A-PIN-TOMBSTONE` | A v1，400–420 | 固定墓碑版本；400–420 全部 `TOMBSTONE_COVERED` |
| `REQ-004-A-PIN-V2` | A v2，450–500 | 470–474 版本内缺口；46/51 键返回 |
| `REQ-005-B-CORRUPT-NO-REPLICA` | B v2，510–570 | C520 损坏无副本；520–559 块损坏区间；21/61 键返回 |
| `REQ-006-B-BROAD-MIXED` | B v2，460–620 | 500–502 版本缺口与 520–559 块损坏分别列账；118/161 键返回 |
| `REQ-007-C-CROSS-MISSING` | C v2，440–480 | 跨块且 455–458 整键缺失；37/41 键返回 |
| `REQ-008-C-FULL-RANGE` | C v2，400–700 | 跨全部 8 块；455–458、610–612 缺口；294/301 键返回 |
| `REQ-009-UNKNOWN-SAMPLE` | 未知样品 400–500 | 101 键均为 `NO_VERSION_RECORD` |
| `REQ-010-A-FULL-REPLICA` | A v3，400–700 | 副本接管损坏 C440；650–652 缺口；298/301 键返回 |

验收器执行 1015 项检查，包括每个返回值与参考值逐键相等、命中块/状态/替代关系/不可读区间精确匹配，以及区间结果与当前块卷同版本全量解码参考的 903 个返回键完全一致。默认 golden 对账总计 1130 个请求键：903 个匹配，80 个差异全部归因于无副本块损坏（REQ-005 的 40 键 + REQ-006 的 40 键），147 个双侧缺键观察中 21 个为墓碑覆盖、126 个为版本缺口。

这里的 80 个对账差异是**预期降级差异**：区间内核正确地不返回不可恢复损坏键，验收账目同时证明这些键已被归入 `BLOCK_CORRUPT` 区间；所有成功读出的键均与参考逐键一致。

## 退出码与错误码

- `0`：命令成功；主请求全部被处理。业务上的 `DEGRADED_*` 属于正常读取结论，不视为进程失败。
- `2`：请求文件中存在被隔离的异常请求（如区间反向、缺样品、JSONL 行损坏、单请求处理失败）；其余请求继续处理。stderr 每行给出 `E_` 开头业务码。
- `1`：映像目录、输入文件、JSON、SQLite 等致命启动/加载错误。
- `3`：`acceptance` 发现固定样本账目或对账预期不一致。

常见业务码包括 `E_IMAGE_DIR_MISSING`、`E_LAYOUT_MISSING`、`E_RECORDS_PARSE`、`E_CHECKSUMS_MISSING`、`E_REQUEST_FILE_MISSING`、`E_REQUEST_PARSE`、`E_INVALID_REQUEST_*`、`E_BLOCK_MAGIC`、`E_FRAME_DECODE`、`E_LEDGER`、`E_ACCEPTANCE_FAILED`。

## SQLite 账目

`ledger.sqlite` 包含：

- `runs`：稳定 `run_id`、输入路径、计数。
- `request_accounts`：每请求结论、计数、错误码和完整 JSON 账目。
- `candidate_accounts`：每条候选记录的纳入/排除依据。
- `block_accounts`：每块登记/实际摘要、校验结论、状态、选择、替代来源、解码键数和字节数。
- `unreadable_intervals`：不可读区间及原因归属。
- `result_items`：逐键结果、来源块、是否副本、帧字节和值 JSON。
- `comparison_runs` / `comparison_diffs`：对账统计与逐键差异。

`run_id` 由请求文件和整个映像文件字节的 SHA-256 派生。相同输入重复运行时，同一 `run_id` 的账目行被事务性替换；报告 JSON 不含时间戳，逐项内容一致。可直接用 `sqlite3` 或 Python `sqlite3` 查询，例如：

```bash
python3 - <<'PY'
import sqlite3
conn = sqlite3.connect("sample_data/demo_seed_20261207/ledger.sqlite")
conn.row_factory = sqlite3.Row
for row in conn.execute(
    "SELECT request_id, conclusion_code, result_count, unreadable_key_count "
    "FROM request_accounts ORDER BY ordinal"
):
    print(dict(row))
PY
```

## 确定性与测试

- 生成器不写当前时间、随机路径或外部元数据；值由 `seed + sample + instrument + version + revision + key` 的 SHA-256 派生 RNG 生成。
- `tests/test_kernel.py` 会生成两份同种子样本并逐字节比较整个 `image/` 树，同时验证场景、CLI 部分失败退出码、SQLite 重放一致性和对账归因。
- 运行：`PYTHONPATH=. python3 -m unittest discover -s tests -v`。

## 需求覆盖

- 样本生成器、内核、CLI 同在 `spectral-range-kernel/` 仓库目录，全部使用标准库。
- 候选记录与纳入/排除依据写入报告和 `candidate_accounts`。
- 块摘要重算、三类状态、副本来源写入 `block_accounts`。
- 仅解码区间/目标片段，并统计块数与字节数。
- 版本缺口、墓碑覆盖、块损坏分别形成区间与归属。
- SQLite 保存完整逐请求账目，固定种子可重复核对。
- 生成器提供跨块、整键缺失、未知样品、副本损坏、无副本损坏和异常请求。
- CLI 隔离单请求错误，stderr 输出 `E_` 码，退出码区分成功/部分失败/致命错误/验收失败。
- `compare` 与 `acceptance` 提供双层逐键对账：区间结果 vs 当前块卷同版本全量解码应零差异；区间结果 vs 生成器 pristine 全量参考则列出来自预期损坏、墓碑覆盖和版本缺口的归因差异。
