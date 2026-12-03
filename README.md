# 谱页目录内核

这是一个只依赖 Python 3 标准库和仓库本地文件的族谱扫描页目录内核。它为谱页建立“族支 / 世系 / 逻辑页”三级键，使用不可变逻辑快照提供稳定游标分页，并把游标、会话和对象缓存持久化到 SQLite。

## 快速开始

```bash
python3 catalog.py demo
python3 -m unittest discover -s tests -v
```

`demo` 会创建或重建默认数据库 `var/catalog.db`，执行一次完整的固定种子验收，并输出 `all_checks_passed: true`。

手工运行：

```bash
python3 catalog.py build --reset
python3 catalog.py publish --all
python3 catalog.py run-config
python3 catalog.py entries --snapshot snap-0001 --prefix 'A支'
python3 catalog.py scan --snapshot snap-0001 --prefix 'A支'
python3 catalog.py page --snapshot snap-0001 --prefix 'A支' --page-size 3
python3 catalog.py page --cursor '<上一页返回的 next_cursor>'
python3 catalog.py diff --from snap-0001 --to snap-0003 --prefix 'A支'
python3 catalog.py reconcile --snapshot snap-0003 --prefix 'A支'
python3 catalog.py status
```

所有命令输出 UTF-8 JSON。业务错误也输出 JSON，并返回非零退出码：

| 错误码 | 含义 | 退出码 |
| --- | --- | --- |
| `E_INDEX` | 单条谱页校验失败，记录在构建/发布结果的 `rejected` 数组中，不影响其他谱页入索引 | 构建成功时为 0 |
| `E_INPUT` | 输入或命令参数错误 | 2 |
| `E_CURSOR` | 游标签名、快照、范围、页大小或会话状态不匹配 | 3 |
| `E_REBUILD` | 索引版本不匹配且无法安全复用旧游标 | 4 |
| `E_SOURCE` | 对象分片或本地清单读取失败 | 5 |

## 固定种子样本

样本由 `tools/generate_sample.py` 以 `seed=20260418` 生成，可直接重复生成：

```bash
python3 tools/generate_sample.py
```

- `data/pages.json`：初始快照 `snap-0001`，包含 27 条有效谱页、5 条应拒绝记录。
- `data/events.json`：`snap-0002` 和 `snap-0003` 的新增/修订事件。
- `data/object_store/shard-*.json`：本地对象分片，保存实际谱页版本。
- `config/traversal.json`：遍历请求、默认页大小和数据库路径。

样本覆盖多族支、多世系、版本替换、相邻族支 `A支` / `A支二号`、空字段、非法版本和重复对象标识。

## 数据处理规则

谱页记录核心字段：

```json
{
  "object_id": "scan-a-001-v1",
  "page_id": "page-A-001",
  "branch": "A支",
  "lineage": "一世",
  "version": 1,
  "shard": "shard-0001",
  "effective_at": 0
}
```

- `page_id` 是逻辑谱页身份，`object_id` 是该版本对应的扫描对象。未提供 `page_id` 时使用 `object_id`。
- 同一 `(branch, lineage, page_id)` 的多个版本按 `version` 取快照逻辑时刻内可见的最高版本；低版本只保留在旧快照中。
- 同一快照的同一世系内，可见对象标识不能重复。空族支、空世系、非正整数版本、空分片位置等记录以 `E_INDEX` 拒绝，并返回精确字段路径。
- 索引键为可读的 `族支/世系/逻辑页`，`/` 和 `%` 在键段中分别转义为 `%2F` 和 `%25`；同时返回原始 `path` 数组。

## 快照与分页

`build` 只创建初始快照；`publish` 为事件批次创建新快照，绝不更新旧快照行。因此开始于 `snap-0001` 的遍历在 `snap-0002` 发布后仍只读取 `snap-0001` 的 27 条固定目录项。

游标是不透明字符串，内部携带：

- 快照标识 `sid`
- 上一页末条目位置 `p` 和索引键 `k`
- 页大小 `ps`
- 范围摘要 `sc`
- 会话与游标标识

游标使用 SQLite 内持久化的 HMAC 密钥签名。SQLite 还记录游标是否为当前活动游标，因此可以识别：

- 篡改位置或签名
- 翻页时改变 `page_size`
- 使用其他快照或其他族支范围的游标
- 重放已消费游标或跳过页尾后使用旧游标

正常续翻直接传回 `next_cursor`：

```bash
python3 catalog.py page --cursor "$CURSOR"
```

`next_cursor` 为 `null` 表示该会话已完整结束。`session_stats` 给出本次会话跨页累计的缓存统计。

## 前缀范围

前缀采用结构化路径而非未加边界的字符串包含：

- `A支`：只匹配族支字段恰好为 `A支` 的项，不匹配 `A支二号`。
- `A支/一世`：只匹配该族支下世系恰好为 `一世` 的项。
- 空串或 `*`：全库。
- 族支名本身含 `/` 时用 JSON 数组形式传入前缀，例如 `'["A/B","一世"]'`。

SQLite 索引按 `(snapshot_id, branch, lineage, page_id, position)` 组织，范围过滤使用结构字段的精确边界。

## 缓存与回源统计

分页或范围扫描解析每个条目时，先查 `object_cache`。命中条目不读取对象分片；未命中条目会实际打开对应 `data/object_store/<shard>.json`，并同时写入：

- `cache_access`：逐条记录 `HIT` / `MISS`
- `source_reads`：每次真实分片读取记录一行

输出中的 `stats.branches.<族支>` 含 `cache_hits`、`cache_misses`、`source_reads`、`hit_rate` 和 `miss_rate`。重复扫描同一快照可观察到命中率从 `0` 上升到 `1`，而 `source_reads` 与冷缓存时的未命中条数逐项一致。

## 新增谱页与差异

```bash
python3 catalog.py publish --snapshot snap-0002
python3 catalog.py diff --from snap-0001 --to snap-0002 --prefix 'A支' --cursor "$OLD_CURSOR"
```

`branch_diff` 按族支统计新增页、删除页、版本替换和受影响页。每个差异条目都带 `affected: true`；传入旧快照游标时，还会标记 `after_cursor`，用于判断本次翻阅之后哪些族支已有新增待看。相邻族支不会因为 `A支` 前缀误入差异集合。

## 独立一致性核对

```bash
python3 catalog.py reconcile --snapshot snap-0003 --prefix 'A支'
```

`reconcile` 不通过索引读取候选集合，而是直接遍历本地对象分片、按快照逻辑时刻选择可见版本，再与当前快照索引集合比较。输出：

- `version_consistent` 与 `conclusion`
- `INDEX_MISSING_PAGE`：对象存储存在但索引遗漏
- `INDEX_STALE_PAGE`：索引存在但对象存储没有对应有效版本
- 每个差异的族支、世系、逻辑页、对象标识和版本
- `affected`：受影响族支及其世系

## 中断恢复与重建

`page` 每页在一个 SQLite `BEGIN IMMEDIATE` 事务内提交会话位置、新游标、页记录和缓存日志。数据库启用 WAL 和 `synchronous=FULL`，因此 `kill -9` 后只保留最后一次完整提交。

可处理信号下的连续遍历：

```bash
python3 catalog.py walk --snapshot snap-0001 --prefix 'A支' --page-size 1 \
  --delay-ms 80 --out /tmp/walk.jsonl
python3 catalog.py resume --session '<walk 输出的 session_id>' --drain
```

`walk` 在每页提交后追加 JSONL；被 `SIGINT` / `SIGTERM` 打断时在页边界退出。`SIGKILL` 后使用 `status` 找到活动会话，再执行 `resume`。

`resume` 会校验：

- 持久化快照标识是否存在
- 会话记录的 `index_generation` 是否等于快照当前代次
- 会话快照摘要是否匹配
- 整个快照重新计算出的内容摘要是否匹配存储摘要

任一校验失败都会依据本地固定样本整段重建该快照，并写入 `rebuild_log`。重建后若内容摘要与会话原摘要一致，旧游标可继续；若内容已改变而无法安全复用，则返回 `E_REBUILD`，不会用漂移后的位置假装续翻。

## 测试覆盖

`python3 -m unittest discover -s tests -v` 覆盖：

- E_INDEX 字段路径与合法记录继续入索引
- `A支` / `A支二号` 前缀边界及世系前缀
- 分页并集无重复、无遗漏，页大小变化、签名篡改、跨快照和重放游标拒绝
- 遍历中发布新快照后的旧快照隔离与版本替换
- 新旧快照族支级差异和受影响页标记
- 冷/热缓存命中率与真实回源次数一致
- 独立列举的遗漏/失效谱页分类
- SQLite 关闭重开后续翻、索引代次/摘要损坏后的整段重建
- 子进程 `kill -9` 后的 `resume --drain` 完整续翻
