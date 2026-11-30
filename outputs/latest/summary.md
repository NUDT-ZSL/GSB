# 酒店旺季容量账目摘要

- 运行指纹：`970c8523b9fc9d847eabbf3b334ce84aca3aa54c214096d31fd2bd19a7e428ea`
- 请求记录：364 条，接受 364，拒绝 0
- 班次记录：4 条，有效 4
- 输入校验：通过

## 方法判定
- 送物（delivery）：analytic_cross_check；到达检验 p=0.770，服务检验 p=0.607
- 清洁（cleaning）：analytic_cross_check；到达检验 p=0.625，服务检验 p=0.879
- 维修（maintenance）：simulation_only；到达检验 p=0.981，服务检验 p=0.454

## 当前配置等待时延（高峰窗口，离散事件仿真）
- delivery：请求 110，均值 13.870 分钟，P50 0.979 分钟，P90 42.534 分钟，P95 48.618 分钟，SLA 0.564 / 目标 90%
- cleaning：请求 37，均值 1.378 分钟，P50 0.591 分钟，P90 3.942 分钟，P95 6.341 分钟，SLA 1.000 / 目标 85%
- maintenance：请求 17，均值 10.861 分钟，P50 2.344 分钟，P90 38.299 分钟，P95 42.878 分钟，SLA 0.706 / 目标 85%

## Erlang C 交叉近似
- delivery：等待概率 0.004，P95 0.000 分钟，SLA 1.000，所需有效坐席 6
- cleaning：等待概率 0.309，P95 25.471 分钟，SLA 0.926，所需有效坐席 6
- maintenance：不适用（not analytic-eligible: interarrival and/or service-duration exponentiality test failed or sample is insufficient）

## 最小增配
- 最小总增配：2 人；建议：DAY+1, EVENING+1
- 推荐总人数：19 -> 21

## 缺口排序
- 最大缺口：delivery @ 2026-11-15T19:00:00+08:00，超标 24/24，方向性坐席差 5.000，涉及班次 DAY, EVENING，优先级 HIGH

## 到达率敏感性
- 热点类别：delivery, cleaning
- 对到达率波动最敏感：delivery, cleaning（席位需求变化同幅）
- delivery：Capacity knee at 1.2x arrival rate: required additional seats jump by 1 versus the previous point.
- cleaning：Capacity knee at 1.2x arrival rate: required additional seats jump by 1 versus the previous point.

## 独立参考校验
- 参考仿真与主仿真：一致
- 等待分位阈值：1e-06 分钟；最小坐席一致性：通过
