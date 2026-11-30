# 单证流转审计内核

本项目是一个仅依赖 Python 3 标准库的本地审计内核，用于证明保险理赔单证事件的追加顺序和内容完整性。事件按逻辑时刻写入链式 JSONL 审计日志，校验点持久化到 SQLite；校验时从创世摘要开始全量重放，定位截断、改写和失效批次，并可从最近可信校验点恢复后续链。

## 项目结构

```text
audit.py                        命令行入口
audit_kernel/
  canonical.py                  字段校验、规范 JSON、SHA-256 链摘要
  storage.py                    JSONL 与 SQLite 原子持久化
  engine.py                     追加、重放校验、异常定位、恢复
  cli.py                        append / verify / recover 子命令
samples/
  normal_events.json            7 条正常事件，3 个批次
  tail_truncated_events.json    尾部截断场景的存活事件前缀
  middle_rewritten_events.json  中间事件被改写后的序列
examples/run_scenarios.py       一键生成正常、截断、篡改、恢复证据
tests/test_audit.py             标准库 unittest 验收测试
```

运行环境只需 Python 3，不需要安装第三方包：

```bash
python3 --version
python3 -m unittest discover -v
```

## 快速开始

生成正常审计日志和证据报告：

```bash
mkdir -p artifacts/demo
python3 audit.py append \
  --input samples/normal_events.json \
  --db artifacts/demo/audit.db \
  --log artifacts/demo/audit.jsonl \
  --batch-size 3

python3 audit.py verify \
  --db artifacts/demo/audit.db \
  --log artifacts/demo/audit.jsonl \
  --report artifacts/demo/report.json
```

`append` 会自动创建父目录和不存在的 SQLite 数据库。`--batch-size` 可覆盖输入 JSON 中的 `batch_size`；`--checkpoint-interval` 是同一参数的别名，两者同时给出时必须相等。已有数据库的批大小固定在 `audit_metadata` 中，后续追加不能改变。

一次运行全部场景：

```bash
python3 examples/run_scenarios.py --output artifacts/scenarios
```

脚本会生成：

- `normal/`：完整链和通过报告。
- `truncated/`：保留前 4 条记录后的截断报告及恢复报告。
- `tampered/`：第 2 条记录内容被改写后的失败报告、恢复报告及恢复后验证报告。
- `summary.json`：各场景结论和恢复前后链头。

## 输入事件格式

输入可以直接是事件数组，也可以是带批参数的对象。事件字段支持英文名，也兼容常用中文别名：

```json
{
  "batch_size": 3,
  "checkpoint_interval": 3,
  "events": [
    {
      "event_id": "EVT-0001",
      "document_id": "DOC-1001",
      "event_type": "upload",
      "operator_id": "EMP-0011",
      "logical_time": "2026-12-01T09:00:00+08:00",
      "payload_digest": "0a2c44528aef1fabd191511fe66a50e4811f4bcf1081049d83c4713fdff7f0ec"
    }
  ]
}
```

约束：

- 所有字段必须存在且非空；`event_id` 在整份日志内唯一。
- `logical_time` 必须是带显式 UTC 偏移的 ISO-8601 时刻，例如 `+08:00` 或 `Z`。
- 输入先按解析后的逻辑时刻升序排序；同一时刻按 `event_id` 的 UTF-8 字节序排序。
- 追加到已有日志时，新序列不得早于现有日志尾记录，以免破坏全局追加顺序。

## 链摘要规范

日志记录字段固定为：

```text
record_seq, event_id, document_id, event_type,
operator_id, logical_time, payload_digest, chain_hash
```

第一条记录的 `previous_hash` 为 64 个 `0`。第 `n` 条记录按以下对象计算：

```json
{
  "previous_hash": "前一条记录的 chain_hash",
  "record": {
    "record_seq": 1,
    "document_id": "DOC-1001",
    "event_id": "EVT-0001",
    "event_type": "upload",
    "logical_time": "2026-12-01T09:00:00+08:00",
    "operator_id": "EMP-0011",
    "payload_digest": "0a2c..."
  }
}
```

规范化编码规则：

- `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)`
- 编码为 UTF-8。
- `chain_hash = SHA-256(canonical_json).hexdigest()`

该输入同时覆盖前一条链摘要、记录序号和当前记录除 `chain_hash` 外的全部字段。JSONL 每行使用相同的规范 JSON 编码。

## 校验点与 SQLite

记录按 `batch_size` 分组，批次号从 1 开始，最后不足一批的记录也形成一个批次。`checkpoints` 表包含：

- `batch_seq`：批次序号，主键并额外声明 `UNIQUE`。
- `first_seq`、`last_seq`：该批首尾记录序号。
- `cumulative_count`：截至该批的累计记录数。
- `end_chain_hash`：该批最后一条记录的链摘要。
- `chain_hashes`：该批全部链摘要的规范 JSON 数组。
- `generated_at`：校验点生成时刻。
- `status`：`valid`、`invalid` 或 `missing`。
- `invalidated_at`、`invalidation_reason`、`recovery_operation_id`：失效与恢复关联信息。

其他表：

- `checkpoint_history`：恢复或扩展部分批次前的旧校验点快照，保留原失效/缺失状态。
- `recovery_operations`：恢复起点、恢复前后链头、影响区间、缺失区间和涉及的批次。
- `audit_metadata`：算法、格式版本和固定批大小。

## 校验与异常定位

`verify` 从第 1 条记录和创世摘要开始重算，不信任日志中已有的 `chain_hash`。验证内容：

1. 逐条比较重算摘要与日志存储摘要。
2. 逐批比较完整摘要列表、批尾摘要、累计记录数和首条序号。
3. 用最大校验点累计记录数与当前日志比较，识别尾部截断。
4. 在摘要自洽但校验点不一致时，通过校验点中的逐记录摘要列表定位首个改写记录。

若第 `i` 条内容被改写，重算从该条起使用新的前向哈希，因此会标记 `[i, 当前最后记录]` 为受影响区间。若改写位于批次边界或任一批内，该批及后续不匹配批次会标记为 `invalid`。

尾部截断时：

- `truncation_position_record_seq` 和 `last_present_record_seq` 给出截断位置。
- `missing_record_seq` 输出缺失区间。
- 若截断发生在批次中间，`unusable_batch_seq` 标记不可用批。
- `last_trusted_record_seq` 取此前完整且与重算一致的批次尾部。
- `recovery_pending_range` 标记该不完整批中仍然存在、需要恢复校验的部分。
- 完全消失的后续批状态为 `missing`。

`verify` 发现审计失败时仍会写入报告，但命令退出码为 `1`，stderr 输出 `E_AUDIT_INTEGRITY`。正常通过时退出码为 `0`。

## 恢复

```bash
python3 audit.py recover \
  --db artifacts/demo/audit.db \
  --log artifacts/demo/audit.jsonl \
  --report artifacts/demo/recovery.json
```

恢复步骤：

1. 找到从第 1 批开始连续有效、且与当前重算前缀一致的最近校验点；没有可用批次时从创世状态开始。
2. 从可信边界之后，以当前日志内容重新计算所有记录的链摘要。
3. 原子替换 JSONL 日志，生成新的有效校验点并替换当前行。
4. 将旧失效/缺失校验点写入 `checkpoint_history`，写入 `recovery_operations` 操作记录。
5. 恢复后再次验证，结论为 `recovery_success`，且日志链与从第 1 条全量重算逐条一致。

尾部截断恢复不会凭空补造缺失事件。恢复后的链覆盖仍然存在的记录，缺失区间保存在恢复操作记录和恢复报告中，作为审计证据保留。

## 证据报告

`verify` 和 `recover` 的 `--report` 输出 UTF-8 JSON。主要字段：

- `audit_evidence`：总记录数、期望记录数、批大小、批次数、存储链头和重算链头。
- `checkpoint_summary.statuses`：每批 `valid` / `invalid` / `missing` 状态及原因。
- `first_anomaly`：首个异常记录序号、字段和类型。
- `affected_interval`：受影响记录区间和数量；截断时为缺失区间。
- `truncation`：截断位置、缺失区间、不可用批、最后可信记录和待恢复区间。
- `tampering`：首个不一致、是否批次边界改写、受影响批次。
- `chain_head_before_recovery`、`chain_head_after_recovery`：恢复前后链头。
- `final_conclusion`：`complete`、`truncated`、`tampered` 或 `recovery_success`。
- `final_conclusion_label`：对应中文 `完整`、`截断`、`篡改`、`恢复成功`。

报告不包含当前时间、绝对路径或随机值，状态列表和批次列表均排序；对同一日志/数据库/操作重复运行，输出逐字节一致。

## 事务与错误码

追加和恢复先把日志、报告和数据库变更放入补偿事务：

- 输入全部校验完成后才开始写库。
- 校验点更新在 SQLite 事务中执行。
- 日志和报告通过同目录临时文件、`fsync`、`os.replace` 原子替换。
- 任一 SQLite、文件或报告写入失败时回滚数据库，并恢复原日志/报告；新建数据库在失败后不会留下已追加记录。
- `--reset` 会先备份现有日志和数据库，失败时恢复原状态。

错误统一写入 stderr 并以非零码退出，格式为：

```text
E_AUDIT_<CATEGORY>: 具体原因
```

常见前缀包括 `E_AUDIT_INPUT_JSON`、`E_AUDIT_EVENT_FIELD`、`E_AUDIT_TIME_FORMAT`、`E_AUDIT_DUPLICATE_EVENT`、`E_AUDIT_LOG_FORMAT`、`E_AUDIT_SQLITE`、`E_AUDIT_IO`、`E_AUDIT_STATE`、`E_AUDIT_RECOVERY_GAP`。

## 手工复现截断和改写

先按快速开始生成 `artifacts/demo/audit.db` 和 `audit.jsonl`。复制一份状态后截断尾部：

```bash
mkdir -p artifacts/truncated
cp artifacts/demo/audit.db artifacts/truncated/audit.db
python3 - <<'PY'
from pathlib import Path
lines = Path("artifacts/demo/audit.jsonl").read_bytes().splitlines(keepends=True)
Path("artifacts/truncated/audit.jsonl").write_bytes(b"".join(lines[:4]))
PY
python3 audit.py verify \
  --db artifacts/truncated/audit.db \
  --log artifacts/truncated/audit.jsonl \
  --report artifacts/truncated/report.json
```

复制基线后改写第 2 条记录的内容、保留原链摘要：

```bash
mkdir -p artifacts/tampered
cp artifacts/demo/audit.db artifacts/tampered/audit.db
python3 - <<'PY'
import json
from pathlib import Path
path = Path("artifacts/demo/audit.jsonl")
records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
records[1]["event_type"] = "ARCHIVED-BY-ATTACKER"
Path("artifacts/tampered/audit.jsonl").write_text(
    "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for r in records) + "\n",
    encoding="utf-8",
)
PY
python3 audit.py verify \
  --db artifacts/tampered/audit.db \
  --log artifacts/tampered/audit.jsonl \
  --report artifacts/tampered/report.json
python3 audit.py recover \
  --db artifacts/tampered/audit.db \
  --log artifacts/tampered/audit.jsonl \
  --report artifacts/tampered/recovery.json
```

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖：

- 字段排序、链式摘要和 3 个批次校验点复算。
- 正常报告和恢复报告重复运行逐字节一致。
- 尾部截断的缺失区间、不可用批、最后可信记录和待恢复区间。
- 中间改写及前向哈希传播影响区间。
- 批次边界改写。
- 攻击者重算日志摘要但未更新 SQLite 校验点。
- 从创世或最近完整批次恢复，历史校验点状态和恢复操作保留。
- 重复事件、非法字段、非法时间、日志写失败和 SQLite 写失败的原子回滚。
- CLI 非零退出码和 `E_AUDIT_` 错误前缀。
