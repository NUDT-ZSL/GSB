# 木材分级传输分选线故障推演

- 输入：`artifacts/sample`
- 输入摘要：`f17cb4b6c6f98659ca5dcb31404bbf93d1f35eccbe45f60654ee2caff862e92b`
- 输出目录：`artifacts/run-low-limit`
- 结论：`ok`
- 推荐预案：`bypass`
- 历史版本：`2`（created）

## 逐事件故障传播

| 事件 | 时刻 | 类型 | 目标 | 失效服务数 | 区段损失 | 窗口阻断 | 累计阻断 |
|---|---:|---|---|---:|---:|---:|---:|
| C001 | 1 | fault | `svc:edge-timeout` | 8 | 0.208766 | 216 | 216 |
| C002 | 4 | recovery | `svc:edge-timeout` | 0 | 0.000000 | 0 | 216 |
| C003 | 6 | fault | `svc:dimension-eval` | 4 | 0.000000 | 0 | 216 |
| C004 | 6 | fault | `svc:defect-eval` | 5 | 0.000000 | 0 | 216 |
| C005 | 6 | fault | `svc:audit-trail` | 5 | 0.209248 | 215 | 431 |
| C006 | 9 | recovery | `svc:dimension-eval` | 4 | 0.000000 | 0 | 431 |
| C007 | 9 | recovery | `svc:defect-eval` | 1 | 0.025980 | 23 | 454 |
| C008 | 11 | recovery | `svc:audit-trail` | 0 | 0.000000 | 0 | 454 |
| C009 | 13 | fault | `link:primary` | 8 | 0.208163 | 144 | 598 |
| C010 | 15 | recovery | `link:primary` | 0 | 0.000000 | 0 | 598 |

## 降级预案对比

| 预案 | 权重可用性损失 | 阻断检测 | 送达检测 | 受影响服务数 |
|---|---:|---:|---:|---:|
| `baseline` | 0.114229 | 598 | 486 | 8 |
| `throttle` | 0.157676 | 823 | 261 | 8 |
| `bypass` | 0.125752 | 658 | 426 | 8 |

**推荐理由：** bypass 的权重可用性损失为 0.125752，低于 throttle 的 0.157676；如损失相同则依次比较受影响服务数、服务负载与稳定优先项。

## 阈值敏感性

| 阈值缩放 | 限流损失 | 旁路损失 | 推荐 |
|---:|---:|---:|---|
| 0.25 | 0.184096 | 0.125752 | `bypass` |
| 0.5 | 0.157676 | 0.125752 | `bypass` |
| 0.75 | 0.133016 | 0.125752 | `bypass` |
| 1 | 0.114229 | 0.125752 | `throttle` |

## 恢复顺序

| 顺序 | 节点 | 层 | 恢复代价 | 依赖深度 |
|---:|---|---:|---:|---:|
| 1 | `link:primary` | 0 | 4 | 0 |
| 2 | `svc:edge-timeout` | 1 | 3 | 1 |
| 3 | `svc:dimension-eval` | 2 | 2 | 4 |
| 4 | `svc:defect-eval` | 2 | 4 | 4 |
| 5 | `svc:audit-trail` | 3 | 5 | 6 |

- 恢复顺序可行性：`True`
- 原事件序列冲突：0

## 独立校验

- 逐事件逐服务核对：`True`，差异 0 条
- 核对服务单元：90
- 核对区段单元：50
- `independent_recompute_consistent`：`True`
- `recovery_order_feasible`：`True`
- `all_sections_reachable_after_recovery`：`True`
- `throttle_impacted_services_non_increasing`：`True`
- `bypass_capacity_respected`：`True`
- `threshold_changes_recommendation`：`True`

## 留档

- 版本文件：`version-0002-f17cb4b6c6f9.json`
- 运行记录：`runs/run-0002.json`
- 校验文件：`verification.json`
