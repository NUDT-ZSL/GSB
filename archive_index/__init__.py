"""archive_index —— 公共档案馆开放审核内核（离线、本地文件、无外部服务）。

模块划分：
- model:      档案记录 / 无效条目 / 密级规则等领域模型
- catalog:    档案目录解析、校验、按主题词归集与排序去重
- codec:      差值编码 + 分块变长字节（ULEB128）压缩与逐块回归
- accounting: 基于 NumPy 的压缩字节 / 块偏移批量核算
- generator:  固定种子、可配置、逐字节可复现的目录生成器
- index:      倒排压缩块层 + 块级跳跃表（双视图交叉校验，E_INDEX）
- query:      查询模型与“年份窗口 -> 档案号跳跃窗口”解析
- search:     跳跃访问检索引擎（只解压候选块 + 年份/密级过滤 + 集合运算）
- reference:  全量顺序扫描独立参考实现
- consistency: 逐查询一致性比对与跳块/解码错误定位
- ledger:     访问账目 JSONL 持久化
- report:     按查询 / 按主题词汇总统计报告导出
- demo:       端到端演示与损坏注入演练
- cli:        命令行入口
"""

__version__ = "1.0.0"

from .errors import (
    ArchiveIndexError,
    BlockDecodeError,
    CatalogFormatError,
    IndexCorruptionError,
    QueryError,
)
from .model import (
    SECURITY_ORDER,
    Record,
    InvalidEntry,
    TermStat,
    normalize_security,
    normalize_levels,
)

__all__ = [
    "__version__",
    "ArchiveIndexError",
    "BlockDecodeError",
    "CatalogFormatError",
    "IndexCorruptionError",
    "QueryError",
    "SECURITY_ORDER",
    "Record",
    "InvalidEntry",
    "TermStat",
    "normalize_security",
    "normalize_levels",
]
