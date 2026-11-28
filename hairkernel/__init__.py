"""离线发型造型推演内核（仅依赖 Python 标准库）。

模块划分：

* ``models``    发型工程、操作指令、目标容差等数据结构与业务异常；
* ``geometry``  二维正投影可见区间、外轮廓折线、面积差与点偏移；
* ``engine``    操作校验、状态演化、撤销/重做局部重算；
* ``matching``  三维度容差判定、轮廓度量与差异归因；
* ``lookahead`` 剩余操作前瞻推演与参数允许区间；
* ``samplegen`` 固定种子样本生成器与装载器；
* ``reference`` 独立的全量重算参考实现，用于核验局部重算；
* ``cli``       本地命令行入口。
"""

__all__ = [
    "models",
    "geometry",
    "engine",
    "matching",
    "lookahead",
    "samplegen",
    "reference",
    "cli",
]
