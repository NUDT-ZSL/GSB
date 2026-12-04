"""确定性电池试验平台：多级预取与梯度桶通信重叠内核。

模块组成：
- generator: 固定种子的分片样本 / 清单 / 配置 / 训练步事件生成器
- workspace: 工作区文件读写与哈希校验
- engine: 单进程离散事件内核（队列、背压、桶就绪、通信调度）
- accounting: 重叠账目、命中率、空等归因与瓶颈摘要
- checkpoint: 检查点持久化与续训前清单对应关系校验
- pipeline: 单次运行 / 中断续训 / 重放比对的编排与产物落盘
- cli: 命令行入口
"""

__version__ = "1.0.0"

CHECKPOINT_SCHEMA = "battery-kernel-checkpoint/v1"
MANIFEST_SCHEMA = "battery-prefetch-manifest/v1"
CONFIG_SCHEMA = "battery-kernel-config/v1"
SCRIPT_SCHEMA = "battery-step-script/v1"
