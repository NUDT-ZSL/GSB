# 变电站监测事件分页可见性内核

这是一个只使用 Python 标准库 `sqlite3` 与 `json` 的离线项目。它把监测事件和修正流物化为 SQLite 中的行版本链，再按每页携带的逻辑快照时刻裁决可见版本，以稳定排序键推进游标，并输出逐页可回查的审计与人工期望核对结果。

整个过程不读取真实挂钟，只使用整数 `commit_tick` / `snapshot_tick`。

## 快速运行

```bash
# 生成固定种子样本、人工期望和 SQLite 数据库，并完成重放与核对
python3 -m monitor_pagination demo

# 单独执行
python3 -m monitor_pagination generate --seed 20261203
python3 -m monitor_pagination replay

# 读取某页审计记录
python3 -m monitor_pagination audit --session-id ST-A-REPLAY --page-no 7

# 测试
python3 -m unittest discover -s tests -v
```

当前固定种子样例的验收结果为：`12` 个合法页全部与人工期望 `PASS` 比对通过，`3` 个非法请求均以 `E_CURSOR_BAD_REQUEST` 拒绝，跨页重复为 `0`，遗漏为 `0`。

## 工作区文件

```text
monitor_pagination/
  storage.py       JSONL 解析、SQLite 建库与审计表
  engine.py        版本裁决、撤销回退、游标分页、期望比对
  generator.py     固定种子样本与人工期望
  cli.py           命令行入口
sample/
  monitor_events.jsonl               监测事件表
  correction_stream.jsonl            修正/撤销事件流
  concurrent_operation_stream.jsonl  合并后的逻辑时刻交错清单
  page_requests.jsonl                12 个合法页 + 3 个非法请求
  manual_expected_pages.json         独立人工推导的逐页行版本集合
  generation_manifest.json           种子与文件 SHA-256
data/
  monitor.sqlite3                    物化数据库
out/
  pages.json                         逐页输出及可见性明细
  errors.json                        非法请求与冲突位置
  version_structures.json            最终快照下每行版本链
  reconciliation.json               会话级重复/遗漏结论
  expected_vs_actual.json            逐页人工期望比对
  run_result.json                    完整重放结果
```

生成命令会重建 `data/monitor.sqlite3`，随后重放不再依赖网络或第三方包。

## 版本链语义

每个事件至少有基线版本 `v1`，版本类型为 `insert`。修正会产生 `correct` 数据版本；撤销会产生 `revoke` 控制版本。撤销版本自身不输出为监测行，而是否决其 `target_version`。

快照 `S` 的裁决顺序如下：

1. 未提交版本：`UNCOMMITTED`，不可见。
2. 提交时刻晚于快照：`AFTER_SNAPSHOT`，不可见。
3. 已提交且提交时刻 `<= S`，但被同样可见的撤销操作否决：`REVOKED_BY_VERSION`，不可见。
4. 其余数据版本中版本号最高者可见；较低者记为 `SUPERSEDED_BY_VERSION`。
5. 撤销后没有更高有效版本时，按版本号回退到最高未撤销版本，例如修正 `v2` 被撤销后回到 `v1`。

提交时刻等于快照时刻是可见的。未提交修正即使 `commit_tick` 已经写入也永远不可见。

## 游标分页

行排序键为：

```text
(sampled_at, version_no, event_id)
```

游标不是行号偏移，而是上一页已扫描到的精确排序键。每页执行：

1. 在当前快照重新求每行的有效版本。
2. 已输出过的 `(event_id, version_no)` 键直接跳过。
3. 对当前有效但排序键位于扫描游标之后的未输出版本，正常向后扫描并推进游标。
4. 对修正、撤销或补传导致“排序键位于游标之前、但版本尚未输出”的行，放入 `supplemental` 补出段。
5. 本页先输出补出段，再输出正常扫描段；补出段内部仍按稳定排序键升序。
6. 只有正常扫描段会推进 `scan_key`，补出段不会让游标倒退。

因此，已读行出现新版本时可以补出；未读行只输出快照内当前有效版本；旧版本已读后因撤销重新有效时不会跨页重复。

每页只输出 `(event_id, version_no)` 一次。`visibility_details` 同时记录每个版本的裁决原因，`skipped_versions` 记录未输出或重复跳过的版本。

## 请求与错误

请求是 JSONL 一行一个对象。核心字段：

```json
{
  "session_id": "ST-A-REPLAY",
  "request_id": "A-P4",
  "station_id": "ST-A",
  "page_no": 4,
  "page_size": 4,
  "snapshot_tick": 90,
  "target_row_no": 2,
  "cursor": {
    "after_request_id": "A-P3",
    "scan_key": {
      "sampled_at": "2026-12-03T09:10:00+08:00",
      "version_no": 1,
      "event_id": "E-A08"
    }
  }
}
```

`target_row_no` 是兼容性行号完整性检查，只校验是否为当前快照可见行范围内的正整数，不参与游标推进。游标真正依据 `scan_key`。

以下非法请求返回 `E_CURSOR_BAD_REQUEST`，不推进会话状态，后续合法请求仍从最后已接受页继续：

- `page_no` 不连续；
- `snapshot_tick` 小于上一已接受页快照；
- `after_request_id` 或 `scan_key` 不匹配上一已接受页游标；
- `target_row_no` 越界；
- 非法 `page_size`、缺失字段、站点切换或同一会话重复 `request_id`。

错误会带冲突位置：

```json
{
  "error_code": "E_CURSOR_BAD_REQUEST",
  "conflict": {
    "position": {
      "request_index": 4,
      "line_no": 4,
      "field": "target_row_no"
    }
  }
}
```

## 审计与回查

`page_audit` 表保存每页的：

- 会话、请求、页号、当页 `snapshot_tick`；
- 输入和输出游标、`scan_key_in/out`、最后输出版本键；
- 当页实际输出行版本；
- 每个版本在本快照下的裁决、跳过原因、是否先前已输出；
- 当页 `has_more`。

任意页可直接回查：

```bash
python3 -m monitor_pagination audit --session-id ST-A-REPLAY --page-no 4
```

`out/pages.json` 与 `out/expected_vs_actual.json` 提供同样的可读版本，便于离线申诉复核。

## 固定种子样例覆盖

| 场景 | 样例位置 | 结果 |
|---|---|---|
| 已读行修正 | `E-A05`、`E-A06`、`E-A07` | 在后续页以新版本补出 |
| 未读行修正后被撤销 | `E-A08 v2` | v2 从未输出，撤销后输出 v1 |
| 已读修正撤销且回退版本未读 | `E-A02 v2 -> v1` | 后续页补出 v1 |
| 已读修正撤销且回退版本已读 | `E-A05 v2 -> v1` | v1 已输出，按版本键跳过 |
| 快照边界 | `tick=100` 的 `E-A04 v3` | 边界相等即可见 |
| 版本号连续边界 | `E-A04 v2/v3/v4` | v2 已输出，v3/v4 各输出一次 |
| 未提交修正 | `E-A03 v2`、`E-A07 v3` | 始终不可见 |
| 游标前补传插入 | `E-A09`，采集时刻 `07:50` | 作为 `supplemental` 补出 |
| 游标后补传插入 | `E-A10`，采集时刻 `09:20` | 作为正常扫描输出 |
| 空页 | `A-P9`、`B-P3` | 合法返回空行集合 |
| 非法请求后继续 | `A-BAD-SNAPSHOT` 后的 `A-P2` | 合法页继续推进 |

人工期望页集合在 `sample/manual_expected_pages.json` 中逐页列出，重放后由 `verify_expected_pages` 逐页比较请求、快照、行顺序和 `(event_id, version_no)` 集合，并汇总重复与遗漏。
