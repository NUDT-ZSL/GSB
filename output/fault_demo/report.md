# 温室灰度路由与镜像核验报告

- 运行编号：`RUN-cddcdffa81bf`
- 生成时间：`2026-12-05T20:26:34Z`
- 输入目录：`samples/fault_demo`
- 输出目录：`output/fault_demo`
- 确定性种子：`20261206`
- 流水线状态：`completed`

## 1. 总体结论

- 消息总数：180；通过字段/时刻校验：180；最终拒绝：0；成功路由：180。
- 镜像判定复制：62 条；镜像批次：6 个；批次容量：12。
- 镜像一致性：发现不一致；缺失 1 条消息，重复消息标识 1 个，多余回执 0 个。
- 内嵌真值核对：PASS；核对消息 180 条、批次 6 个，不一致项 0 个。

## 2. 配置校验

- 路由配置：有效；规则数 7；错误 0；警告 0。
- 镜像配置：有效；规则数 6；错误 0。
- 批次配置：有效；容量 `12`。

## 3. 消息校验诊断

字段完整性与逻辑时刻单调性校验完成：通过 180 条，校验拒绝 0 条；路由阶段拒绝 0 条。

## 4. 路由决策分布

| 路由结论 | 条数 |
| --- | --- |
| ROUTE_PRIMARY | 120 |
| ROUTE_NEW_VERSION | 60 |

| 命中规则 | 目标服务 | 条数 |
| --- | --- | --- |
| RR-001-STABLE-CLIMATE | coord-legacy-east | 30 |
| RR-002-STABLE-IRRIGATION | coord-legacy-west | 30 |
| RR-003-V25-VENTILATION | coord-canary-01 | 10 |
| RR-003-V25-VENTILATION | coord-legacy-east | 20 |
| RR-004-V25-LIGHT | coord-legacy-west | 30 |
| RR-005-V31-YIELD | coord-canary-01 | 20 |
| RR-005-V31-YIELD | coord-legacy-east | 10 |
| RR-006-V31-FUSION | coord-canary-01 | 30 |

## 5. 镜像批次清单

| 批次序号 | 批次编号 | 条数 | 首逻辑时刻 | 末逻辑时刻 | 一致性 | 首个不一致消息 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | MB-0001 | 12 | 2026-12-06T00:00:14.000Z | 2026-12-06T00:03:30.000Z | INCONSISTENT | MSG-000009 |
| 2 | MB-0002 | 12 | 2026-12-06T00:03:37.000Z | 2026-12-06T00:07:00.000Z | INCONSISTENT | MSG-000032 |
| 3 | MB-0003 | 12 | 2026-12-06T00:07:21.000Z | 2026-12-06T00:12:22.000Z | CONSISTENT | - |
| 4 | MB-0004 | 12 | 2026-12-06T00:12:43.000Z | 2026-12-06T00:16:27.000Z | CONSISTENT | - |
| 5 | MB-0005 | 12 | 2026-12-06T00:16:34.000Z | 2026-12-06T00:20:25.000Z | CONSISTENT | - |
| 6 | MB-0006 | 2 | 2026-12-06T00:20:32.000Z | 2026-12-06T00:20:39.000Z | CONSISTENT | - |

## 6. 一致性核对与首个问题定位

| 批次 | 消息标识 | 类别 | 终端 | 版本分组 | 回执数 |
| --- | --- | --- | --- | --- | --- |
| 1 | MSG-000009 | MISSING_RECEIPT | GH-T-009 | v2.5.0 | 0 |
| 2 | MSG-000032 | DUPLICATE_RECEIPT | GH-T-014 | v3.1.2 | 2 |

## 7. 终端诊断视图

| 终端 | 诊断分类 | 问题批次 | 版本分组 | 镜像问题 | 路由偏差 |
| --- | --- | --- | --- | --- | --- |
| GH-T-009 | MIRROR_COPY_ISSUE | 1 | v2.5.0 | 1 | 0 |
| GH-T-014 | MIRROR_COPY_ISSUE | 2 | v3.1.2 | 1 | 0 |

## 8. 账目回溯

```bash
python main.py query --ledger output/fault_demo/ledger.sqlite3 --terminal GH-T-001
python main.py query --ledger output/fault_demo/ledger.sqlite3 --batch 1
```
