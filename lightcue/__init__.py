"""GSB 舞台灯光 cue 解析程序包。

把混排的拍号/绝对时刻 cue 映射到统一整数时间基（1/100 秒，centisecond, cs），
逐级解析 灯位 -> 图案片 -> 材质 引用链，计算灯位姿态与光束方向，
检测时序冲突，并支持固定种子样本生成、真值核对与依赖闭包局部重解析。
"""

__version__ = "1.0.0"

TIME_BASE_UNIT = "centisecond"
CS_PER_SECOND = 100
MS_PER_CS = 10
