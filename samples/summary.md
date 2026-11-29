# 城市消防调度增量重排报告

- 确定性种子：`20261130`
- 批次数：`3`
- 事件数：`21`
- 警情数：`12`
- 编组方案数：`12`
- 主战时限满足警情数：`11`
- 增援与供水完整警情数：`5`
- 约束冲突警情数：`7`

## 增量与全量一致性

- 逐警情比较字段：`primary_station_code`, `support_station_order`, `estimated_arrival_minutes`
- 相同警情数：`12`
- 不一致警情数：`0`
- 首个差异：`无`
- 逐事件范围外未改动：`是`

## 占用与守恒

- 编组条数：`39`
- 占用曲线超载段数：`0`
- 编组追踪完整：`是`
- 站点车辆与人员守恒：`是`
- 基础校验项：`16` 通过 / `0` 失败

## 输出文件

`stations.json`、`events.json`、`incidents.json`、`candidates.json`、`dispatch_incremental.json`、`dispatch_full.json`、`conflicts.json`、`consistency_report.json`、`occupancy_curve.json`、`validation.json`。

