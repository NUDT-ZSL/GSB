"""Offline legal citation verification component."""

__version__ = "1.0.0"

SUPPORT_LABELS = ("支持", "部分支持", "不支持")
GAP_CAUSES = ("doc_not_found", "chain_time_broken", "no_version_at_time")
GAP_CAUSE_LABELS = {
    "doc_not_found": "回答给出的文献编号在库中不存在",
    "chain_time_broken": "引用链在时间上断裂",
    "no_version_at_time": "被引条文在引用时刻无任何版本",
}
