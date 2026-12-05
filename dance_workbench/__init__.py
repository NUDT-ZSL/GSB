"""群舞多机位排练复盘工作台。

模块：config 配置路径；generate 固定种子素材生成；pcm 16-bit PCM；
delays 互相关时延；timebase 整数时基映射；geometry/conflicts 遮挡检测；
switching 切换裁决（DP + 独立贪心）；incremental 增量闭包重算；
pipeline 编排；verify 真值验收；determinism 双跑稳定性；api Flask；cli 入口。
"""

__version__ = "1.0.0"
