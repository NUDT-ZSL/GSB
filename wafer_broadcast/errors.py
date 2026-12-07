"""形状/步幅异常码与错误收集。

所有配置问题都收集成结构化的 ``BusinessError`` 而不是抛出中断，
由上层决定中止该样本还是继续后续样本。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


E_BROADCAST = "E_BROADCAST"
"""逐维广播不兼容（对应维既不相等也不含长度 1 的可扩展轴）。"""

E_PARAM_OVERFLOW = "E_PARAM_OVERFLOW"
"""参数维度长度大于特征对应维度，且不满足可扩展广播。"""

E_NO_INPUT = "E_NO_INPUT"
"""复合激活的特征输入数量为零。"""

E_NEG_STRIDE = "E_NEG_STRIDE"
"""步幅视图出现负步长。"""


@dataclass(frozen=True)
class BusinessError:
    code: str
    sample: str
    tensor: str | None
    dim_index: int | None
    feature_size: int | None
    param_size: int | None
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def make_dim_error(
    code: str,
    sample: str,
    tensor: str,
    dim_index: int,
    feature_size: int,
    param_size: int,
) -> BusinessError:
    """构造带名称、维度下标与两输入尺寸的定位错误。"""
    if code == E_PARAM_OVERFLOW:
        message = (
            f"样本 {sample} 的参数 {tensor} 第 {dim_index} 维长度 {param_size} "
            f"大于特征对应维长度 {feature_size}，无法可扩展广播"
        )
    else:
        message = (
            f"样本 {sample} 的参数 {tensor} 第 {dim_index} 维广播不兼容："
            f"特征尺寸 {feature_size} 与参数尺寸 {param_size}"
        )
    return BusinessError(
        code=code,
        sample=sample,
        tensor=tensor,
        dim_index=dim_index,
        feature_size=feature_size,
        param_size=param_size,
        message=message,
    )
