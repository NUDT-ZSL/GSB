"""业务错误码与异常定义。

所有可预期的非法输入都抛出 :class:`PipelineError`，其 ``code`` 以 ``E_`` 为前缀，
命令行入口统一捕获并以非零退出码结束，且不产生部分写入的产物。
"""


class PipelineError(Exception):
    """带业务码的管线异常。"""

    def __init__(self, code: str, message: str):
        if not code.startswith("E_"):
            raise ValueError("业务错误码必须以 E_ 前缀开头: %r" % code)
        super().__init__("[%s] %s" % (code, message))
        self.code = code
        self.message = message


#: 图像尺寸与真值/掩码不匹配
E_SHAPE_MISMATCH = "E_SHAPE_MISMATCH"
#: 候选编码参数越界
E_PARAM_OUT_OF_RANGE = "E_PARAM_OUT_OF_RANGE"
#: 阈值配置缺少分区
E_THRESHOLD_MISSING_ZONE = "E_THRESHOLD_MISSING_ZONE"
#: 色温真值缺失
E_MISSING_GAIN_TRUTH = "E_MISSING_GAIN_TRUTH"
#: 其它必需真值缺失
E_MISSING_TRUTH = "E_MISSING_TRUTH"
#: 样本/数据库记录不存在
E_NOT_FOUND = "E_NOT_FOUND"
#: 不支持的格式或参数组合
E_UNSUPPORTED_FORMAT = "E_UNSUPPORTED_FORMAT"
#: 数据校验失败（位深、块尺寸等声明不一致）
E_INVALID_DECLARATION = "E_INVALID_DECLARATION"
