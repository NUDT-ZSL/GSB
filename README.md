# 中央厨房调度与补偿内核

一个可反复推演的本地调度服务：读入确定性生成的订单、菜品与工位数据，排出各菜品在兼容工位上的连续制作批次；在工位故障或订单插入时，按逆序撤回受影响批次、生成补偿记录、执行局部重排，并把局部结果与全量重排逐单核对。计划版本、事件、补偿和核对报告全部写入本地 SQLite，进程重启后从已提交状态继续。

## 目录

```
kitchen/
  validation.py   输入校验与整批拒绝
  scheduler.py    批次切分、工位时间线、全量重排、差异与核对
  engine.py       故障/插入事件、依赖闭包、逆序回滚、局部重排、持久化编排
  storage.py      SQLite 状态、计划版本、事件、补偿、核对报告
  generator.py    固定种子样本生成器
  api.py          FastAPI 服务
main.py           uvicorn main:app 入口
samples/          生成的确定性 JSON 样本
tests/            校验、调度、回滚、重启与 API 测试
```

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 生成固定种子样本（默认 seed=20260501）
python3 -m kitchen.generator --seed 20260501 --out samples

# 启动服务
uvicorn main:app --host 127.0.0.1 --port 8000
# 或 python3 -m kitchen --port 8000
```

默认数据库为 `data/kitchen.db`，可通过环境变量覆盖：

```bash
KITCHEN_DB=/tmp/kitchen.db KITCHEN_SAMPLE_DIR=/path/to/samples uvicorn main:app
```

加载样本并提交事件：

```bash
curl -X POST http://127.0.0.1:8000/api/sample/load

curl -X POST http://127.0.0.1:8000/api/events \
  -H 'Content-Type: application/json' \
  -d '{"event_id":"EV001","type":"station_failure","station_id":"WOK-B","at":4}'

curl -X POST http://127.0.0.1:8000/api/events \
  -H 'Content-Type: application/json' \
  -d '{
    "event_id":"EV002",
    "type":"order_insert",
    "at":5,
    "order":{
      "order_id":"O-INS-001",
      "placed_at":5,
      "priority":5,
      "promised_at":58,
      "items":[
        {"dish_id":"D02","quantity":3},
        {"dish_id":"D04","quantity":2},
        {"dish_id":"D07","quantity":4}
      ]
    }
  }'

curl http://127.0.0.1:8000/api/plan
curl 'http://127.0.0.1:8000/api/compensations?event_id=EV001'
curl http://127.0.0.1:8000/api/reconciliation
```

## 数据格式

时间单位为整数时间槽。菜品 `work_units` 是每份菜占用的工位工作量；工位 `capacity` 是每个时间槽可提供的工作量。工位产能按菜品切分批次：一个批次最多处理 `max(1, capacity // work_units)` 份，批次时长为 `max(1, ceil(份数 * work_units / capacity))`，同一菜品的批次在工位时间线上连续排列。

`dishes.json`

```json
{
  "dishes": [
    {"dish_id": "D01", "name": "宫保鸡丁", "work_units": 2}
  ]
}
```

`stations.json`

```json
{
  "stations": [
    {
      "station_id": "WOK-A",
      "type": "wok",
      "dishes": ["D01", "D02"],
      "capacity": 8,
      "status": "available"
    }
  ]
}
```

`status` 取 `available`、`maintenance`、`failed`。初始加载时只有 `available` 工位参与排产；故障事件会把工位改为 `failed`。

`orders.json`

```json
{
  "orders": [
    {
      "order_id": "O001",
      "placed_at": 0,
      "priority": 5,
      "promised_at": 40,
      "items": [
        {"dish_id": "D01", "quantity": 3},
        {"dish_id": "D07", "quantity": 2}
      ]
    }
  ]
}
```

订单的 `items` 也接受别名 `dishes`。同一订单内的 `dish_id` 不允许重复。

### 校验规则

- 订单号、工位号、菜品号必须是非空标识符；重复 ID 整批拒绝。
- `placed_at`、`priority`、`promised_at`、`quantity`、`capacity`、`work_units` 必须是合法整数；数量、产能、工作量必须为正。
- `promised_at >= placed_at`。
- 订单菜品、工位可制作菜品必须存在于菜品表；引用了不存在的菜品或工位会返回具体错误条目。
- 每个订单菜品至少要有一个初始可用工位，否则加载失败。
- 任一错误都会导致整批不落库；响应中的 `errors` 给出 `scope`、`code`、`message` 和原始 `value`。

加载响应中的 `validation` 即校验摘要，例如：

```json
{
  "valid": true,
  "counts": {"dishes": 12, "stations": 6, "orders": 18, "order_items": 33},
  "errors": [],
  "error_count": 0
}
```

## 排产规则

1. 订单按 `priority` 降序、`promised_at` 升序、`placed_at` 升序、`order_id` 升序排序。
2. 每个订单的菜品按 `dish_id` 排序，逐个选择兼容且 `available` 的工位。
3. 选择使该菜品最早完成的工位，平局按 `station_id` 升序。
4. 批次追加到该工位当前时间线尾部，不抢占、不重叠；`start`/`end` 为整数时间槽。
5. 批次 ID 为 `order_id:dish_id:chunk_index`，同一菜品跨不同工位的批次数量可能变化，差异报告会区分新增、删除和调整。
6. 订单预测出餐时刻为该订单所有批次的最大 `end`；`on_time` 表示不超过 `promised_at`。

计划响应同时包含：

- `orders[]`：订单信息、批次列表、`predicted_completion`、`on_time`、`delay`。
- `stations{}`：每个工位的时间线、忙碌槽数、时间跨度、利用率、状态。
- `summary`：订单数、批次数、makespan、超时订单、总份数、被阻塞订单。

## 故障事件

```json
{"event_id":"EV001","type":"station_failure","station_id":"WOK-B","at":4}
```

处理过程：

1. 将 `end <= at` 的已下发批次标记为 `completed`，不再回滚。
2. 找出故障工位上所有未完成的已下发批次，得到直接受影响订单。
3. 加入所有“部分完成”订单（同时有 completed 和未完成批次），然后按全局订单顺序取最早受影响订单及其后的全部订单，形成依赖闭包。这样资源时间线后续可能被间接推移的订单不会被遗漏。
4. 对闭包内订单的全部未完成批次，按 `dispatch_seq` 逆序释放，生成补偿记录。
5. 在剩余工位时间线上只重排这些订单，输出新增/删除/调整批次差异。
6. 对同一状态执行一次全量重排（锁定已完成批次），逐订单比较批次顺序与起止时刻，写入核对报告。

故障响应中的关键字段：

```json
{
  "station_failure": {
    "station_id": "WOK-B",
    "failed_station_batch_count": 4,
    "failed_station_batches": [],
    "direct_affected_orders": ["O017", "O011"],
    "affected_orders": ["O017", "O014", "O007", "..."],
    "indirect_affected_orders": ["O014", "O007", "..."]
  },
  "rollback": {
    "compensation_count": 24,
    "reverse_dispatch_order": ["...", "..."],
    "all_station_timelines_match": true,
    "verification": [
      {
        "station_id": "WOK-B",
        "earliest_rolled_back_batch": "O017:D02:0",
        "expected_timeline": [],
        "actual_timeline": [],
        "slot_fingerprint_expected": [[0, 1, "O004:D01:0"]],
        "slot_fingerprint_actual": [[0, 1, "O004:D01:0"]],
        "match": true
      }
    ]
  },
  "diff": {
    "added_batches": [],
    "deleted_batches": [],
    "adjusted_batches": [],
    "counts": {"added": 0, "deleted": 0, "adjusted": 6, "unchanged": 52}
  },
  "reconciliation": {
    "consistent": true,
    "orders_checked": 18,
    "divergent_order_count": 0,
    "first_divergence": null
  }
}
```

### 补偿记录

`GET /api/compensations` 返回：

```json
{
  "compensation_id": "CMP-000001",
  "event_id": "EV001",
  "version": 2,
  "rollback_index": 1,
  "batch_id": "O017:D02:0",
  "order_id": "O017",
  "station_id": "WOK-B",
  "released_interval": {"start": 4, "end": 5},
  "reason": "station_failure:WOK-B",
  "batch_snapshot": {}
}
```

`rollback.verification` 对每个有释放批次的工位，比较“最早被回滚批次下发前的时间线”和“回滚后实际时间线”，`match=true` 表示逐槽一致。补偿记录持久化在 SQLite，可用 `event_id` 过滤复现。

## 订单插入

```json
{
  "event_id": "EV002",
  "type": "order_insert",
  "at": 5,
  "order": {
    "order_id": "O-INS-001",
    "placed_at": 5,
    "priority": 5,
    "promised_at": 58,
    "items": [{"dish_id": "D04", "quantity": 2}]
  }
}
```

也可以把订单字段直接放在事件顶层（`order_id`、`placed_at`、`priority`、`promised_at`、`items`）。

服务会：

1. 计算插入订单在每个兼容可用工位上的剩余产能占用与利用率，给出 `capacity_assessment` 和最紧工位 `tightest_station`。
2. 做一次包含插入订单的试探性全量排产。
3. 若插入订单本身超时，或会让原本准时的订单变成超时，则拒绝插入，不修改当前计划，并返回具体原因：`inserted_order_deadline_missed`、`would_make_existing_orders_late` 或 `no_available_station`。
4. 若可行，将订单加入数据集，回滚受影响后缀中已有订单的未完成批次，执行局部重排，更新预测出餐时刻，并做一致性与差异报告。

拒绝响应示例：

```json
{
  "status": "rejected",
  "insertion": {
    "accepted": false,
    "order_id": "O-BIG",
    "reason": "inserted_order_deadline_missed",
    "tightest_station": "STEAM-A",
    "constraint": {"predicted_completion": 200, "promised_at": 5, "delay": 195},
    "capacity_assessment": []
  }
}
```

## 一致性核对

每次故障或插入事件都会生成核对报告：

- `consistent=true`：局部回滚重排后的计划与全量重排计划，逐订单批次顺序、工位、起止时刻一致。
- `divergent_orders`：所有分歧订单。
- `first_divergence`：首个分歧订单，包含 `local` 和 `full` 两边的批次签名与预测完成时刻。

`GET /api/reconciliation` 返回最新报告；`GET /api/reconciliations` 返回历史报告。计划版本和事件都可查询。

## FastAPI 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 服务、加载状态、版本、事件序号 |
| GET | `/api/summary` | 数据、计划、补偿、最近核对摘要 |
| GET | `/api/validation` | 当前已加载样本的校验摘要 |
| POST | `/api/sample/load` | 从 `KITCHEN_SAMPLE_DIR` 加载并校验样本；`{"force":true}` 覆盖，`{"replay_events":true}` 加载后顺序回放 `events.json` |
| POST | `/api/sample/generate` | 按 `{"seed":20260501,"force":true}` 生成并加载样本；同样支持 `replay_events` |
| GET | `/api/sample/events` | 查看生成器写入的事件序列 |
| POST | `/api/events` | 提交单个故障或插入事件 |
| POST | `/api/events/batch` | 按 `{"events":[...]}` 顺序提交 |
| GET | `/api/events?limit=100` | 事件历史 |
| GET | `/api/events/{event_id}` | 单个事件及结果 |
| GET | `/api/plan` | 当前计划 |
| GET | `/api/plan/full` | 对当前状态执行全量重排得到的计划 |
| GET | `/api/plan/versions` | 所有计划版本摘要 |
| GET | `/api/plan/versions/{version}` | 指定版本完整计划 |
| GET | `/api/compensations?event_id=...` | 补偿记录，可按事件过滤 |
| GET | `/api/reconciliation` | 最新一致性核对报告 |
| POST | `/api/reconciliation/recompute` | 用当前计划与当前全量重排即时重算核对 |
| GET | `/api/reconciliations?limit=100` | 历史核对报告 |
| POST | `/api/reset` | 清空内存与 SQLite 状态 |

兼容别名：`/load`、`/load-sample`、`/submit_event`、`/events`、`/current_plan`、`/plan`、`/compensation_records`、`/compensations`、`/consistency_report`、`/reconciliation`。

`POST /api/sample/load` 也支持直接传内联数据：

```json
{
  "force": true,
  "stations": {
    "stations": [
      {
        "station_id": "S1",
        "type": "wok",
        "dishes": ["D1"],
        "capacity": 4,
        "status": "available"
      }
    ]
  },
  "orders": {
    "orders": [
      {
        "order_id": "O1",
        "placed_at": 0,
        "priority": 1,
        "promised_at": 20,
        "items": [{"dish_id": "D1", "quantity": 2}]
      }
    ]
  }
}
```

省略 `dishes` 时，服务会从工位和订单引用中推断菜品，默认 `work_units=1`（上例即这种用法）。校验失败返回 HTTP 422，且不会替换当前已加载计划。

## SQLite 持久化

默认文件 `data/kitchen.db`，表结构：

- `state`：当前完整状态快照（数据集、工位状态、当前计划、事件/补偿/核对、计数器和版本）。
- `plan_versions`：每个版本的完整计划。
- `events`：事件请求、处理结果、状态与时间。
- `compensations`：可复现的补偿记录。
- `reconciliations`：一致性核对历史。

加载样本写入版本 1；每次事件提交写入新版本。相同 `event_id` 重复提交会返回已存结果并标记 `duplicate=true`。进程重启后，`state` 和以上表会恢复到最后一个已提交版本，后续事件继续累加。

## 测试

```bash
python3 -m pytest -q
```

测试覆盖：

- 整批校验拒绝、未知菜品/工位、字段格式错误、重复 ID。
- 初始计划优先级顺序、工位时间线不重叠。
- 故障逆序回滚、逐槽时间线恢复、补偿区间可复现。
- 插入可行性、拒绝原因、最紧工位。
- 局部重排与全量重排逐单一致。
- SQLite 重启恢复及重启后继续提交事件。
- 多随机种子的连续事件序列。

## 样例场景

固定种子 `20260501` 生成 12 个菜品、6 个工位、18 个订单。初始计划 58 个批次、makespan=14、全部准时。样例事件：

1. `EV001`：`WOK-B` 在第 4 槽故障，回滚该工位未完成批次及依赖后缀，生成补偿并局部重排。
2. `EV002`：第 5 槽插入 `O-INS-001`，优先级 5，承诺 58；服务评估剩余产能后接受，局部重排并核对。

实际数值以生成器输出为准；所有差异和核对结果都在事件响应及查询接口中可审计。

## 设计说明

- 内核使用整数时间槽和确定性列表调度，保证同一订单集合、工位状态、完成批次集合得到相同计划。
- 局部重排只重算受影响闭包；已完成批次作为历史锁定，不重复制作。
- 故障后的依赖闭包会包含部分完成订单和其后继订单，宁可保守扩大，也不遗漏间接依赖。
- 事件时刻 `at` 用于判定已完成批次和插入可行性；局部重排是假设性推演，可能把被释放的工作重新排到规划时间线中更早的空位。
