"""业务错误码定义。

CLI 遇到样本缺帧、特征维度不一致等可预期问题时抛出 :class:`BusinessError`，
进程以退出码 2 终止，并在 stderr 输出 ``[业务错误 E_xxxx]`` 形式的信息。
"""


class BusinessError(Exception):
    """携带业务错误码的可预期错误。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


E_SAMPLE_NOT_FOUND = "E_SAMPLE_NOT_FOUND"
E_SAMPLE_FORMAT = "E_SAMPLE_FORMAT"
E_FRAME_MISSING = "E_FRAME_MISSING"
E_FEATURE_DIM_MISMATCH = "E_FEATURE_DIM_MISMATCH"
E_CONFIG_INVALID = "E_CONFIG_INVALID"
