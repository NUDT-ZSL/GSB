"""统一错误码与异常类型。

每个异常携带稳定的 ``exit_code``，命令行层据此返回进程退出码，
便于在脚本中以错误码注入方式检查异常输入处理。
"""


class ReorderError(Exception):
    """所有可预期业务错误的基类。"""

    exit_code = 1

    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


class EmptyInputError(ReorderError):
    """条文片段为空或切句后没有有效句子。"""

    exit_code = 2


class DuplicateIdError(ReorderError):
    """句子编号重复。"""

    exit_code = 3


class TermNotFoundError(ReorderError):
    """术语表缺失要求的条目（严格模式）。"""

    exit_code = 4


class AnchorOutOfRangeError(ReorderError):
    """引用锚点指向不存在的条项编号。"""

    exit_code = 5


class VersionMismatchError(ReorderError):
    """修订/回看请求与快照版本标识不一致。"""

    exit_code = 6


class EvidenceNotFoundError(ReorderError):
    """按句子或线索编号回看时没有任何证据记录。"""

    exit_code = 7


class RevisionTargetError(ReorderError):
    """修订目标句不存在或修订载荷非法。"""

    exit_code = 8


class InjectionError(ReorderError):
    """通过 ``--inject-error`` 注入的异常。"""

    exit_code = 9


ERROR_CODE_TABLE = {
    1: "未分类业务错误",
    2: "条文片段为空",
    3: "句子编号重复",
    4: "术语表缺失对应条目",
    5: "引用锚点越界",
    6: "版本标识冲突",
    7: "证据记录不存在",
    8: "修订目标缺失或非法",
    9: "命令行注入的异常输入",
}
