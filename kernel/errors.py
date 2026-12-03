"""业务错误码：异常输入以 E_xxx 形式写入 stderr，并映射为整数退出码。"""
from __future__ import annotations


class KernelError(Exception):
    """检索内核业务异常基类。"""

    code = "E_KERNEL"


class DictMissError(KernelError):
    """词典缺失某查询词。"""

    code = "E_DICT_MISS"


class LangPairError(KernelError):
    """查询语种对不存在。"""

    code = "E_LANG_PAIR"


class EmptyFragmentError(KernelError):
    """文献片段为空（候选级警告，不使查询失败）。"""

    code = "E_EMPTY_FRAG"


class QueryNotFoundError(KernelError):
    """指定的查询号不存在。"""

    code = "E_NO_QUERY"
