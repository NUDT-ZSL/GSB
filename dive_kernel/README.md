# 潜水测量调用链重试预算内核

纯 Python 标准库实现，可在本机反复运行。内核把三跳调用链（采集接入
`acquire`、质量校验 `quality`、预警聚合 `alert`）的多版本调用工程归一为
统一内部模型，按逻辑时刻推进事件流，切分并消耗重试预算，裁决重试与
超时竞争，产出按跳统计，并通过单文件原子快照支持中断续算。

## 目录

- `dive/adapters.py`：v1/v2/v3 版本适配器与统一工厂；新增版本只需追加适配器。
- `dive/model.py`：版本无关的内部模型、事件类型序号与预算切分。
- `dive/arbiter.py`：同逻辑时刻竞争事件的固定裁决器与复算依据。
- `dive/engine.py`：按逻辑时刻推进的内核推进器。
- `dive/snapshot.py`：临时文件落盘 + `os.replace` 原子替换的单文件快照。
- `dive/reference.py`：独立参考推进器与逐调用逐跳核对。
- `dive/reports.py`：按跳重试率、重试到达时延、终态分布、预算耗尽占比。
- `dive/generator.py`：整数种子确定性事件流生成器。
- `dive/serializers.py`：同一内部模型到三个 schema 版本的序列化。
- `dive/compare.py`：只读取内部模型的跨版本一致性比对。
- `dive/badcases.py`：确定的异常输入样例。
- `main.py`：CLI 入口；`run_demo.py`：端到端演练。

## 核心规则

### 版本适配

- v1：snake_case、毫秒、布尔 `is_retry`。
- v2：camelCase、秒（换算为毫秒）、`retryReason` 原因枚举。
- v3：kebab-case、显式 `time-unit`、布尔 `retry-flag` + 原因码。
- 来源引用只包含 `adapter_id` 与原始 `record_index`/`event_index`。

### 预算切分

三跳各取发起时剩余重试次数的声明比例并向下取整，余数补入采集接入跳。
例如预算 5、比例 0.5/0.3/0.2 得到 `[3,1,1]`。比例和不等于 1 时以
`E_RATIO_SUM` 拒绝，且拒绝发生在任何状态提交之前。

### 逻辑时刻与裁决

- 同一调用的事件逻辑时刻必须严格不减，倒退触发 `E_TIME_REGRESSION`。
- 事件类型序号：arrive=1、fail=2、disconnect=3、timeout=4、retry=5、complete=6。
- 同刻竞争先比事件类型序号，再比跳序号，最后比调用开始时刻；
  裁决结果包含胜者、被压制事件与逐条比较依据。
- 同类型重复事件不互相压制；跨跳事件独立消耗各自预算；
  同跳不同类型竞争仅胜者生效。
- 非重试失败立即裁决为 `rejected`，冻结后续跳预算，重试不向任一跳传播。

### 快照

每次提交包含推进位点、每跳剩余预算、已裁决终态集合、已处理事件键与提交
序号。读取时校验状态版本 `dive-snapshot-1`、提交序号与必备字段；版本不符
或文件残缺时拒绝续算并保留原快照。

## 运行

```bash
# 端到端演练：生成、归一化、全流程、比对、续算、异常拒绝
python3 run_demo.py

# 单元测试
python3 -m unittest discover -s tests -v

# CLI
python3 main.py generate --seed 42 \
  --canonical data/event-stream.canonical.json \
  --project-1_0 data/p1.json --project-2_0 data/p2.json --project-3_0 data/p3.json
python3 main.py normalize --project data/p1.json --output results/norm.json
python3 main.py run --project data/p1.json --snapshot results/snap/s.json --output results/run.json
python3 main.py compare --projects data/p1.json data/p2.json data/p3.json --output results/cmp.json
python3 main.py verify --project data/p1.json --state results/snap/s.json --output results/verify.json
```

## 错误码

| 错误码 | 触发条件 |
| --- | --- |
| `E_UNKNOWN_VERSION` | 未知 schema 版本标识 |
| `E_UNKNOWN_UNIT` | 时间单位无法识别 |
| `E_RATIO_SUM` | 跳预算比例之和超过/不等于 1 |
| `E_TIME_REGRESSION` | 事件逻辑时刻倒退 |
| `E_BAD_FIELD` | 必需字段缺失或字段类型非法 |
| `E_SNAPSHOT_VERSION` | 快照状态版本不符 |
| `E_SNAPSHOT_CORRUPT` | 快照残缺、序号非法或必备字段缺失 |
