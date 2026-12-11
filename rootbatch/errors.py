"""错误类型：契约错误带文件与行号，便于定位。"""

from __future__ import annotations


class RootBatchError(Exception):
    """内核所有可预期错误的基类；CLI 以退出码 2 结束。"""

    exit_code = 2


class InputContractError(RootBatchError):
    """输入序列/参照文件不符合契约，消息中带文件路径与行号/标识。"""


class GateFailure(RootBatchError):
    """严格模式下对齐闸门未通过；CLI 以退出码 3 结束。"""

    exit_code = 3


class ResourceGateError(RootBatchError):
    """资源界限无法满足。"""

    exit_code = 4
