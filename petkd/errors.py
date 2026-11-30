"""业务错误码定义。

所有非法参数或非法状态都通过 BizError 抛出，CLI 捕获后打印错误码并继续运行。
"""

E_OK = "E_OK"
E_TEMP_INVALID = "E_TEMP_INVALID"      # 温度非法（零、负、非有限）
E_RATIO_INVALID = "E_RATIO_INVALID"    # 配比非法（负、大于 1、非有限）
E_INDEX_RANGE = "E_INDEX_RANGE"        # 词表索引越界
E_CKPT_VERSION = "E_CKPT_VERSION"      # 检查点版本不兼容
E_CKPT_MISSING = "E_CKPT_MISSING"      # 无可用检查点
E_STATE = "E_STATE"                    # 前置步骤未完成
E_PARAM = "E_PARAM"                    # 其他非法参数


class BizError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
