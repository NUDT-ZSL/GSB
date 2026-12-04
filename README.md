# 艺术品来源索引租约裁决内核

一个仅使用 Python 标准库、完全离线运行的多机构索引目录裁决程序。程序读取注册记录与续期事件，在逻辑时间轴上推进租约状态，裁决每个机构当前可见的索引入口，并把每次目录变化、隔离归因和回退依据保存为不可变 SQLite 快照版本。

## 快速开始

要求 Python 3.11 或更高版本，不需要安装任何第三方包。

```bash
# 生成固定种子样本、运行主流程、独立重算比对、核对查询真值
python3 main.py demo

# 分步执行
python3 main.py generate --out-dir data --seed 20261204
python3 main.py run \
  --registrations data/registrations.json \
  --renewals data/renewals.json \
  --db data/directory.db \
  --report data/adjudication.json
python3 main.py verify \
  --registrations data/registrations.json \
  --renewals data/renewals.json \
  --db data/directory.db \
  --report data/verification.json

# 按具体目录版本检索
python3 main.py query \
  --db data/directory.db \
  --start 2016-01-01 --end 2017-12-31 \
  --directory-version 10

# 精确回看某机构在某版本的入口来源、隔离归因和回退凭据
python3 main.py snapshot \
  --db data/directory.db \
  --org isolated-auction-house \
  --directory-version 20

# 完整测试
python3 -m unittest discover -v
```

`demo` 会重新生成 `data/` 下的样本和数据库。`verify` 在发现主流程与独立参考计算器有任何差异时退出码为 `1`，并输出差异所在的逻辑时刻、机构、实例和字段。查询未命中时退出码为 `3`。

## 输入格式

注册文件：

```json
{
  "default_grace_seconds": 120,
  "registrations": [
    {
      "instance_id": "museum-index-v1",
      "org_id": "museum-archive",
      "version": 1,
      "coverage_start": "1980-01-01",
      "coverage_end": "2005-12-31",
      "lease_seconds": 1200,
      "grace_seconds": 300,
      "registered_at": "2026-01-01T00:00:00Z"
    }
  ]
}
```

续期文件：

```json
{
  "renewals": [
    {
      "instance_id": "museum-index-v1",
      "event_seq": 11,
      "at": "2026-01-01T00:12:00Z",
      "result": "success"
    }
  ]
}
```

- 注册根节点也可直接是数组；续期根节点也可直接是数组。
- 兼容字段别名：`institution_id`、`index_version`、`service_instance_id`、`requested_at`、`timestamp`、`outcome`、`status` 等。
- `version` 是非负整数；`lease_seconds` 是正整数秒；`grace_seconds` 是非负整数秒，缺省时使用文件级或命令行宽限期，再缺省为 `0`。
- 时间戳接受 ISO-8601 或 Unix 秒；输出统一规范为 UTC `YYYY-MM-DDTHH:MM:SSZ`。覆盖时间段接受 `YYYY-MM-DD`，按闭区间处理。
- 非法或缺失必填字段的注册记录会跳过，并产生同时包含 `org_id` 和 `instance_id` 的错误项；重复实例、未知实例续期、注册前续期及同刻重复事件序号也会进入错误清单。

## 租约与目录语义

- 初始租约到期时刻为 `registered_at + lease_seconds`。
- 状态边界：`remaining > grace_seconds` 为 `valid`，`0 < remaining <= grace_seconds` 为 `expiring`，`remaining <= 0` 为 `expired`。
- 成功续期仅在请求时刻租约尚未过期时生效，到期时刻为原到期时刻再加一个 `lease_seconds`。失败续期不延长；在到期时刻或之后到达的成功请求也不会复活租约。
- 所有检查点按逻辑时间单调推进。同一时刻先按当前到期时刻判定过期，再按 `event_seq` 稳定处理续期事件。到期时刻与临期阈值本身也是检查点，不读取系统时钟。
- 同机构有效候选先按索引版本号降序，再按覆盖天数降序、覆盖起点升序、实例标识字典序裁决。未胜出的有效实例仍保留在状态中，标记 `version_lagging`。
- 同机构无有效实例时，目录回退到隔离前最后可见入口，并记录来源实例、版本号、回退判定时刻和上次可见时刻。若从来没有可见版本，则入口为 `unavailable`。
- 查询在指定不可变目录版本中，只选择完整覆盖查询闭区间的入口；先按版本号降序，再按实例标识字典序。未命中时返回每个可见候选相对查询区间的覆盖缺口。

## 版本历史与凭据

`data/directory.db` 中的表：

- `directory_snapshots`：全局目录版本及逻辑时刻。
- `institution_snapshots`：某版本下每个机构的入口来源、覆盖段、路由依据、隔离清单及回退信息。
- `isolation_attributions`：按版本和机构规范化的隔离归因。
- `fallback_provenance`：按版本和机构规范化的回退来源与判定时刻。
- `validation_errors`：跳过记录的错误清单。

快照只追加，不更新历史行。按 `(org_id, directory_version)` 查询时只返回该版本；版本不存在时返回错误，不会回退到更新或更旧的快照。

## 程序结构

- `main.py`：纯标准库 CLI 入口。
- `adjudicator/parser.py`：输入校验、错误清单与事件稳定排序。
- `adjudicator/engine.py`：主租约状态机、目录裁决、回退和快照生成。
- `adjudicator/reference.py`：独立的重放式参考可见性计算器，不调用主状态机或裁决辅助函数。
- `adjudicator/verification.py`：逐检查点、逐机构和逐实例比对。
- `adjudicator/store.py`：SQLite 不可变版本历史及凭据查询。
- `adjudicator/query.py`：按目录版本的时间段查询和覆盖缺口说明。
- `adjudicator/generator.py`：固定种子生成器、五类场景和内置租约/可见性真值。
- `tests/`：标准库 `unittest` 验收测试。

固定种子样本覆盖续期成功延长、续期超时过期、同机构双版本并存、同版本覆盖重叠、全机构隔离回退，以及从未可见机构和非法记录。
