"""高校科研共享计算平台作业剖析组件（仅依赖 Python 标准库）。

模块划分：
- common:      公共数据结构、业务码、有理数与稳定排序工具
- tree:        调用树还原、阶段自身耗时与三类异常检出
- alignment:   采样下采样、窗口对齐、阶段-资源账目与守恒校验
- hotspots:    热点阶段/热点节点排序
- contention:  同阶段跨作业重叠区间识别与资源归因
- bottleneck:  瓶颈节点与课题组调度配额建议
- incremental: 增量重算与全量/增量一致性比对
- generator:   固定整数种子的确定性样本与解析真值生成器
- engine:      工程声明校验与全流程编排
"""

from .common import BusinessError

__all__ = ["BusinessError"]
