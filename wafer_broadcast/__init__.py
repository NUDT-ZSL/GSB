"""带广播复合激活的晶圆检测评分算子（离线复算 + 梯度核对）。"""

from .errors import (
    E_BROADCAST,
    E_NEG_STRIDE,
    E_NO_INPUT,
    E_PARAM_OVERFLOW,
    BusinessError,
)

__all__ = [
    "E_BROADCAST",
    "E_NEG_STRIDE",
    "E_NO_INPUT",
    "E_PARAM_OVERFLOW",
    "BusinessError",
]
