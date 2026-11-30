# 车辆调度平台周值班排班工具

本工具仅使用 Python 3.10+ 标准库，为共享出行平台生成一周一级/二级值班排班，核对班次技能覆盖、人员休息间隔、连续夜班和负载均衡，并将结果持久化到 SQLite。

## 快速开始

确认 Python 版本：

```bash
python3 --version
```

初始化数据库并生成样本周排班：

```bash
python3 init_db.py --db output/duty.db --reset

python3 scheduler.py solve \
  --staff sample_data/staff.json \
  --shifts sample_data/shifts.json \
  --availability sample_data/availability.json \
  --config sample_data/config.json \
  --db output/duty.db \
  --out output/week-plan.json \
  --label "2026-12-01 周排班"
```

查询、导出和查看运行记录：

```bash
python3 scheduler.py query --db output/duty.db --view coverage
python3 scheduler.py query --db output/duty.db --view fatigue
python3 scheduler.py query --db output/duty.db --view contacts
python3 scheduler.py export --db output/duty.db --out output/export.json
python3 scheduler.py list-runs --db output/duty.db
```

`query --view` 可选值：`all`、`plan`、`coverage`、`fatigue`、`contacts`、`load`、`replan`、`replans`。省略 `--run-id` 时读取最新运行。

如果已有人工排班方案，可直接核对而不重新求解：

```bash
python3 scheduler.py audit-plan \
  --staff sample_data/staff.json \
  --shifts sample_data/shifts.json \
  --availability sample_data/availability.json \
  --config sample_data/config.json \
  --plan output/week-plan.json
```

## 排班规则

- 每个班次按 `required_people` 填充；技能需求表示为“技能 -> 最少覆盖人数”。
- 同一人员每天最多一个班次，班次开始时间必须落在其可用时段内。
- 同一人员相邻班次的休息间隔不得小于 `min_rest_minutes`，连续夜班不得超过人员或全局上限。
- 休息不足和夜班超限是硬约束，求解器不会主动生成违规；若可用人员不足，宁可保留覆盖缺口并报告，也不安排疲劳违规。
- 贪心分配后执行替换、交接、补位等局部搜索。目标按字典序排列：先最小化技能覆盖缺口总和，再最小化全体人员班次负载方差。
- 覆盖缺口按技能维度累加：`max(0, 技能需求人数 - 当班持有该技能的唯一个人数)`。
- 负载方差以全体人员清单为分母，包含本周未排班人员，避免把工作集中到少数人。
- 每个班次按需求技能匹配数排序，输出当班人员中的第一、第二升级联系人。

## 输入格式

### 人员清单

```json
{
  "staff": [
    {
      "id": "S01",
      "name": "林晓",
      "level": "L1",
      "skills": ["payment_callback", "order_incident"],
      "max_consecutive_nights": 2
    }
  ]
}
```

`level` 和 `max_consecutive_nights` 可省略。人员级夜班上限优先于全局配置。

### 配置

```json
{
  "timezone": "Asia/Shanghai",
  "min_rest_hours": 11,
  "max_consecutive_nights": 3
}
```

也可使用 `min_rest_minutes`。ISO 时间可带时区，工具会统一转换到配置时区。

### 班次需求

支持按日展开模板。`end_time` 不晚于 `start_time` 时自动视为跨日班次：

```json
{
  "days": ["2026-12-01", "2026-12-02"],
  "templates": [
    {
      "type": "night",
      "label": "夜班",
      "start_time": "22:00",
      "end_time": "06:00",
      "required_people": 2,
      "required_skills": {
        "dispatch_engine": 1,
        "gps_anomaly": 1
      }
    }
  ]
}
```

也可使用 `shifts` 列出显式班次；`start`/`end` 使用完整 ISO 时间。可选 `required_levels` 用于要求特定等级人数。模板班次 ID 默认为 `YYYY-MM-DD-类型`。

### 可用时段

支持完整时间窗口，也支持按日重复的上下班时间：

```json
{
  "availability": {
    "S01": [
      {
        "days": "all",
        "start_time": "05:30",
        "end_time": "14:30"
      }
    ],
    "S07": [
      {
        "start": "2026-12-01T21:30:00",
        "end": "2026-12-02T06:30:00"
      }
    ]
  }
}
```

`days` 可为 `"all"`、单个日期或日期列表。未提供可用时段的人员视为不可排班。

## 增量重排

变更文件支持人员请假和班次需求调整：

```json
{
  "label": "S03 周三请假，且周三夜班增加支付回调技能",
  "leaves": [
    {
      "staff_id": "S03",
      "start": "2026-12-03T00:00:00",
      "end": "2026-12-04T00:00:00"
    }
  ],
  "shift_updates": [
    {
      "shift_id": "2026-12-03-night",
      "required_skills": {
        "dispatch_engine": 1,
        "gps_anomaly": 1,
        "payment_callback": 1
      }
    }
  ]
}
```

执行重排：

```bash
python3 scheduler.py replan \
  --staff sample_data/staff.json \
  --shifts sample_data/shifts.json \
  --availability sample_data/availability.json \
  --config sample_data/config.json \
  --previous-plan output/week-plan.json \
  --changes sample_data/changes_weekday.json \
  --db output/duty.db \
  --out output/replan.json
```

重排范围规则：

1. 直接受影响：请假人员已排班且与请假区间有交集的班次，以及需求被修改的班次。
2. 一跳扩展：与直接受影响班次共享任一当班人员、但自身不属于直接范围的班次。
3. 其余班次保持原方案不变。输出仍包含全周覆盖核对表，并用 `replanned: true/false` 标注重算范围。

也可通过 `--previous-db output/duty.db --previous-run-id N` 从数据库读取上期方案。重排结果会写入独立的运行记录，并在 `replan_comparisons` 表保存重排前后目标、影响范围和逐班次人员变化。

## 输出内容

主要字段：

- `objective`：技能覆盖缺口、人数缺口、总班次数和负载方差。
- `coverage_check`：每班每技能的 `required/covered/gap`，以及全周重排标记。
- `load_distribution`：全体人员负载、均值、方差、标准差、偏差和均衡原因说明。
- `fatigue.violations`：违规类型、涉及班次、实际休息、要求休息、剩余间隔或夜班余量。
- `fatigue.staff_status`：每人最短休息、最长连续夜班和合规状态。
- `escalation_contacts`：每班第一、第二升级联系人及技能匹配度。
- `solver`：贪心后局部搜索的初始/最终目标和搜索工作量。
- `hard_constraint_check`：最终方案硬约束与疲劳合规复核。
- `replan`：增量重排的直接/一跳范围、原因、前后目标与人员变化。

## SQLite 表

初始化脚本 `init_db.py` 创建以下表：

- `schedule_runs`：每次运行的目标、时间、标签和完整 JSON 快照。
- `shifts`、`assignments`：班次和值班人员明细。
- `coverage_checks`：逐班逐技能覆盖。
- `fatigue_risks`：疲劳违规。
- `escalation_contacts`：升级联系人。
- `load_stats`：人员负载分布。
- `replan_comparisons`：重排前后对比和影响范围。

## 验收

运行标准库测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖技能覆盖、每日唯一班次、休息间隔、连续夜班、疲劳提示、增量范围、SQLite 往返，并用小规模穷举验证覆盖缺口最优下界。

也可直接运行 CLI 穷举对照：

```bash
python3 scheduler.py brute-force \
  --staff sample_data/small_staff.json \
  --shifts sample_data/small_shifts.json \
  --availability sample_data/small_availability.json \
  --config sample_data/config.json
```

输出中的 `coverage_gap_matches_optimum: true` 表示启发式结果与穷举最优缺口一致。
