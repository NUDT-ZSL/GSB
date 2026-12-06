"""GSB 机场地面保障调度裁决内核（仅标准库）。

模块组成：
- model:      领域对象与常量
- urgency:    紧急度分值与排序键
- matching:    事件 -> 班组/订阅规则匹配
- io_utils:   JSON/JSONL 读写与来源行号
- loader:     输入目录/文件装载与校验
- generator:  固定种子样本生成器
- engine:     逻辑时刻推演、窗口批次、插队、回执缺口、去重归因、订阅变更
- cli:        命令行入口
"""

__version__ = "1.0.0"
SCHEMA_VERSION = "gsb-kernel/v1"
