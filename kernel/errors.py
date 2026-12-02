"""统一错误码与异常类型。

错误码:
  E_INPUT   场景输入非法（越界坐标、重复编号、非法坡向、非正生长率等）
  E_LAYOUT  分区布局失败（景点被禁建带与坡向规则隔离）
  E_SEASON  逐月植被参数缺失（缺月相生长率）
  E_LIGHT   太阳高度角序列缺失
  E_VERSION 快照版本或内容校验失败
  E_DIFF    快照续算与连续推演结果不一致
"""

import sys


class KernelError(Exception):
    """携带业务错误码的内核异常。details 中会带涉事区块编号与字段名。"""

    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def emit(self, stream=None):
        stream = stream or sys.stderr
        stream.write("[%s] %s\n" % (self.code, self.message))
        for key in sorted(self.details):
            stream.write("  %s: %s\n" % (key, self.details[key]))
