"""离线巡检批次合并裁决内核。

模块划分：

* :mod:`arbiter.versioning`  语义版本与版本范围解析；
* :mod:`arbiter.model`        批次、制品、依赖图等不可变数据结构；
* :mod:`arbiter.parser`       离线批次清单与规则配置解析；
* :mod:`arbiter.graph`        批次-制品依赖图构建与循环依赖检测；
* :mod:`arbiter.diagnosis`    就绪/阻塞判定与根因反向追溯；
* :mod:`arbiter.scheduler`    加权合并顺序裁决；
* :mod:`arbiter.merger`       统一巡检制品合并；
* :mod:`arbiter.promotion`    正式版本提升裁决；
* :mod:`arbiter.checkpoint`   SQLite 检查点持久化与断点续算；
* :mod:`arbiter.pipeline`     分阶段编排；
* :mod:`arbiter.cli`          命令行入口。
"""

__all__ = ["__version__"]

__version__ = "1.0.0"
