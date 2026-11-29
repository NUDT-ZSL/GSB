# 法院卷宗归档版本内核

这是一个仅使用 Python 3 标准库实现的本地归档存储内核。它把三套卷宗
声明 schema 归一为统一材料模型，按逻辑时刻推进归档、补正替换、撤回和
再审追加事件，维护有效版本、版本追溯链、归档完整性与调阅检索结果。

运行环境不依赖第三方包、数据库服务或网络。

## 快速开始

```bash
# 1. 确定性生成三套 schema 声明、内容摘要与事件流
python3 generate_samples.py --out sample_data --seed 20261130

# 2. 运行完整演示（默认 JSON）
python3 demo.py \
  --data sample_data \
  --db runtime/archive_demo.sqlite3 \
  --clearance internal

# 更易读的终端报告
python3 demo.py \
  --data sample_data \
  --db runtime/archive_demo.sqlite3 \
  --clearance internal \
  --format text

# 3. 对 SQLite 中的当前状态做调阅检索
python3 -m archive_kernel.cli query \
  --data sample_data \
  --db runtime/archive_demo.sqlite3 \
  --case-no C-2026-001 \
  --party 张三 \
  --material-type complaint \
  --clearance internal

# 4. 测试
python3 -m unittest discover -s tests -v
```

`demo.py` 在样本目录不存在时会自动生成样本。`demo` 默认清空并重建演示
数据库；使用 `--keep-db` 可保留已有数据库并从已处理事件之后续算。

## 确定性样本

`generate_samples.py` 根据固定种子生成：

- `schema_v1.json`：扁平记录格式。
- `schema_v2.json`：`case` / `material` 嵌套格式，摘要使用对象形式。
- `schema_v3.json`：`dossiers[].documents[]` 深层格式。
- `content_manifest.json`：每个材料的内容摘要与可读内容摘录。
- `events.json`：按逻辑时刻排序的归档、替换、撤回、再审追加事件。
- `sample_manifest.json`：种子、文件摘要与演示检索条件。

默认样本有 20 条可归一材料和 3 条故意不可映射记录。三套 schema 都会
把统一字段、来源 schema 版本、来源文件、记录行和 JSON 路径写入归一模型；
不可映射记录进入拒绝列表，并带 `code`、`reason`、`source_ref`，不会静默
丢弃。

## 三版本归一映射

统一材料模型字段：

```text
material_id, case_no, trial_stage, material_type, security_level,
formed_at, version_no, content_digest, parties,
source_schema_version, source_ref, declared_predecessor_id
```

| 统一字段 | v1 扁平记录 | v2 嵌套声明 | v3 深层文书 |
| --- | --- | --- | --- |
| 案件编号 | `case_no` | `case.number` | `case.identifier` |
| 审判阶段 | `trial_stage` | `case.stage.code` | `case.phase` |
| 材料类型 | `material_type` | `material.type` | `document.category` |
| 密级 | `security_level` | `material.level` | `secrecy.level` |
| 形成时刻 | `formed_at` | `material.formedAt` | `timeline.formed_at` |
| 版本号 | `version_no` | `material.version.number` | `document.revision` |
| 内容摘要 | `content_digest` | `material.digest` | `integrity.sha256` |
| 当事人 | `parties` | `material.people` | `participants[].name` |
| 前任版本 | `predecessor_id` | `material.replaces` | `previous_version_id` |

`source_ref` 示例：

```json
{
  "file": "/path/schema_v3.json",
  "row": 3,
  "column": "$.dossiers[0].documents[2].document.id",
  "json_path": "$.dossiers[0].documents[2]"
}
```

阶段统一为 `first_instance`、`second_instance`、`retrial`。材料类型支持
`complaint`、`appeal_petition`、`retrial_application`、`evidence`、
`hearing_record`、`judgment`、`service_proof`，并接受常用中文别名。
密级由低到高为 `public`、`internal`、`secret`、`confidential`、
`top_secret`。

## 版本偏序与冲突

同一案件、同一审判阶段内，按材料类型分区。两个候选版本只有同时满足
“版本号不降低且形成时刻不提前”且至少一项严格推进时，才可判定先后。
形成时刻相同、版本号相同、版本号增大但形成时刻回退等情况均不可判定。

不可判定时内核不会擅自选择有效版本，而是：

- 保留全部候选；
- 把候选统一标为 `pending_manual`；
- 把材料类型结论标为 `conflict` 并计入阻断；
- 在候选的 `conflict_reason` 中记录完整冲突依据。

正常替换事件只有在旧版本早于新版本时，才会把旧版本标为 `replaced`、
新版本标为 `effective`。若替换本身形成偏序冲突，则旧版本保留
`replaced_by` 痕迹，但旧、新候选都进入待人工裁决状态。

## 事件格式

事件按 `(logical_time, sequence, event_id)` 排序。示例：

```json
{
  "event_id": "ev-002",
  "event_type": "replace",
  "logical_time": "2026-03-12T09:00:00Z",
  "sequence": 20,
  "case_no": "C-2026-001",
  "trial_stage": "first_instance",
  "material_type": "complaint",
  "old_material_id": "a-complaint-v1",
  "new_material_id": "a-complaint-v2"
}
```

支持的事件：

- `archive`：归档一组已声明材料。
- `replace`：用新版本替换旧版本，并建立 `new -> old` 追溯边。
- `withdraw`：标记材料失效，状态和历史痕迹保留。
- `retrial_append`：归档再审阶段追加材料，可沿用声明的 `previous_version_id`
  建立跨版本链。

追溯链从有效版本向初始归档版本回溯。链中出现循环、未声明版本或未归档
前任版本时，向 stderr 输出 `E_VERSION_CHAIN`，并保留可定位的上下文。

## 完整性与密级

各阶段必备材料：

| 阶段 | 必备材料类型 |
| --- | --- |
| 一审 | `complaint`, `evidence`, `hearing_record`, `judgment` |
| 二审 | `appeal_petition`, `evidence`, `hearing_record`, `judgment` |
| 再审 | `retrial_application`, `evidence`, `hearing_record`, `judgment` |

完整性结论只采用当前 `effective` 且追溯链有效的版本。被替换、被自动
取代、被撤回、待人工裁决或超出调阅密级的材料不会计入完整归档。
每个必备类型的证据对象包含实际有效版本的 `material_id`、
`content_digest`、`version_no`、`source_schema_version` 与追溯链。

案件结论包括：

- `complete`：全部必备类型均达到可调阅完整；
- `missing_material_types`：没有任何有效候选的必备类型；
- `blocked_material_types`：被密级、版本冲突或链错误阻断的类型名；
- `blocked_material_details`：阻断类型的状态、原因与关联有效材料；
- `evidence_by_material_type`：逐类型有效材料摘要依据。

## 增量重算

归档、替换、撤回或再审追加事件只重算事件涉及的
`(case_no, trial_stage, material_type)`。案件级结论由该案件受影响类型
重新汇总，其他案件与其他材料类型的结论对象及修订号保持不变。

`benchmark.py` 会建立独立的全量重算基准，逐案件逐材料类型比较：

- 完整性状态、缺失、阻断、有效材料摘要与候选集合；
- 有效版本集合、内容摘要、来源 schema 与追溯链；
- 调阅检索命中及追溯链；
- 增量重算范围审计。

## SQLite 持久化与续算

`SQLiteStore` 将以下状态持久化到 SQLite：

- `materials`：归一材料模型与来源定位；
- `material_states`：有效、替换、撤回、待裁决等版本状态；
- `effective_versions`：当前有效版本集合；
- `version_chains`：每个材料的追溯链及链错误；
- `type_conclusions` / `case_conclusions`：完整性与阻断结论；
- `processed_events`：事件 ID、内容摘要、逻辑时刻、序号和处理结果；
- `recompute_log`：增量重算范围审计；
- `normalization_rejections`：归一层拒绝记录。

内核重启后恢复材料、状态、有效集合、结论、追溯链和已处理事件集合。
再次提交完整事件流时，已处理事件按 `event_id + event_hash` 识别并跳过；
不同内容复用同一事件 ID 会报 `E_EVENT_HASH_MISMATCH`。续算结果与不中断
一次性处理结果逐项一致。

## 演示输出

JSON 报告主要包括：

- `normalization`：三版本归一键齐情况、来源计数与拒绝项；
- `event_processing`：事件状态、诊断和精确重算范围；
- `archive_conclusions`：逐案件归档结论、缺失、阻断和有效摘要；
- `type_conclusions`：逐案件逐材料类型的完整性结论；
- `effective_versions`：当前有效材料集合；
- `effective_version_chains`：全部版本追溯链；
- `search`：演示检索命中；
- `consistency`：归一核对、重启等价、增量与全量逐案件逐材料类型差异项。

`consistency.ok` 为 `true` 表示归一可定位、重启续算等价、增量范围精确，
且与全量基准没有差异。进程退出码为 `0` 表示一致，`2` 表示存在差异。

## 代码结构

```text
archive_kernel/
  models.py       统一模型、枚举、时间与摘要规范化
  normalizer.py   三版本解析、字段映射、拒绝定位
  engine.py       版本偏序、事件状态机、完整性、检索
  storage.py      SQLite 持久化与恢复
  benchmark.py    全量基准、增量/重启一致性报告
  sample_data.py  确定性样本生成
  cli.py          generate/demo/query 入口
generate_samples.py
demo.py
tests/
```

