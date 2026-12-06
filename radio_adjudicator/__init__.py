"""射电频谱候选信号离线裁定流水线。

模块划分:
- synthesize: 固定种子合成批次与真值标注
- loading: 读取频率轴/时间轴/强度数组/指向/时刻表
- baseline: 时间方向滑动基线、基线偏差与突变帧
- segmentation: 自适应门限切分、短中断回并
- features: 形态/带宽/指向特征与参考相似度分量
- classify: 规则组合、可信度打分与证据条目
- catalog: 可追溯片段目录与历史确认沿用
- evaluate: 真值逐片段核对与验收报告
- scan: 门限参数网格扫描评估
- pipeline/cli: 运行入口
"""

__version__ = "1.0.0"
