"""业务错误码定义。

所有可预期的参数/数据错误都抛出 :class:`ArchiveError`，
命令行入口据此返回稳定的退出码，绝不留下半成品归档目录。
"""


class ArchiveError(Exception):
    """带稳定业务错误码的异常。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.exit_code = exit_code


ERR_CONFIG = "E1001"          # 配置文件无法解析
ERR_SEED = "E1002"            # 种子非法
ERR_PARAM_RANGE = "E1003"     # 数值参数越界（如质量因子）
ERR_DIMENSION = "E1004"       # 掩码/影像尺寸与底图不符
ERR_LANDMARK = "E1005"        # 特征点数量或坐标非法
ERR_CODEC = "E1006"           # 编码器不支持或写盘失败
ERR_THRESHOLD = "E1007"       # 临床阈值配置非法
ERR_IO = "E1008"              # 输出目录/文件 IO 错误


def require(condition: bool, code: str, message: str, exit_code: int = 2) -> None:
    """条件不满足时抛出带业务码的异常。"""
    if not condition:
        raise ArchiveError(code, message, exit_code)
