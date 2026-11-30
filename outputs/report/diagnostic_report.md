# 梯度冲突诊断报告

- 运行名称: `heritage-sft-dynamic`
- 随机种子: `2026`
- 基座模型状态: `frozen`（freeze_base=True）
- 训练任务: era_dating, museum_guide, restoration_search

## 冲突最严重的任务对

| 任务 A | 任务 B | 平均冲突强度 | 峰值冲突 | 平均余弦 |
| --- | --- | --- | --- | --- |
| museum_guide | restoration_search | 0.568707 | 0.584192 | -0.137415 |
| era_dating | museum_guide | 0.566726 | 0.579538 | -0.133452 |
| era_dating | restoration_search | 0.557851 | 0.572942 | -0.115702 |

## 逐任务损失曲线

- `era_dating`: ▇▆▆▆▆▄█▄▂▁▄▁▃▃▁▂▆▄ 首值=2.7805 末值=2.7166
- `museum_guide`: ▅▅▅▆█▆▄▄▅▆▄▆▃▅▃▄▁▂ 首值=2.5904 末值=2.5165
- `restoration_search`: ▆█▆▇▅▃▆▇▃▂▄▅▁▇▅▇▁▄ 首值=2.8085 末值=2.7785

## 任务权重演变

- `era_dating`: ▃▅▇▇▇█▇▅▃▃▃▃▃▃▁▁▁▂ 首权=0.3394 末权=0.2360
- `museum_guide`: ▇▄▁▁▁▁▁▄▇█▇▇▇▇▃▁▁▄ 首权=0.3303 末权=0.2353
- `restoration_search`: ▃▂▁▁▁▁▁▂▃▃▃▃▃▃▆█▇▅ 首权=0.3303 末权=0.5286

## 课程暂存事件

- 第 3 轮暂存: museum_guide, restoration_search
- 第 13 轮暂存: museum_guide, era_dating, restoration_search

## 验证指标与通用问答保持率

- `museum_guide`: loss=2.5554 accuracy=0.0000 n=15
- `restoration_search`: loss=2.7265 accuracy=0.0000 n=15
- `general_qa`: loss=2.2104 accuracy=0.3333 n=15
- `era_dating`: loss=2.6808 accuracy=0.0000 n=15
- 通用问答保持率: **1.0000**

## 动态重加权 vs 均匀采样消融

| 任务 | 动态末损失 | 均匀末损失 | 动态下降 | 均匀下降 |
| --- | --- | --- | --- | --- |
| era_dating | 2.7166 | 2.7526 | 0.0639 | 0.0279 |
| museum_guide | 2.5165 | 2.4658 | 0.0740 | 0.1246 |
| restoration_search | 2.7785 | 2.7747 | 0.0300 | 0.0339 |

- 动态重加权通用保持率: 1.0000
- 均匀采样通用保持率: 1.0000
