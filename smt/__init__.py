"""离线、确定性、纯标准库实现的短语统计翻译基线（SMT baseline）。

子模块：
  errors      业务错误码与错误记录
  corpus      平行句对 / 词对齐 / 单语语料 / 测试句读写
  phrasetable 对齐一致性短语抽取、概率估计与增量更新
  langmodel   加一平滑 n-gram 语言模型
  segment     全短语切分与字符级未登录回退
  decoder     单调柱搜索解码器与独立穷举参考解码器
  snapshot    可持久化快照与版本校验
  cli         命令行入口
"""

__all__ = [
    "errors",
    "corpus",
    "phrasetable",
    "langmodel",
    "segment",
    "decoder",
    "snapshot",
    "cli",
]
