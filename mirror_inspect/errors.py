"""业务错误码与异常定义。"""

E_GEOM = "E_GEOM"   # 几何求交失败（越界 / 无解 / 退化）
E_FIT = "E_FIT"     # 泽尼克拟合残差超限
E_PARA = "E_PARA"   # 输入参数非法


class MirrorInspectError(Exception):
    """带业务码与参数快照的异常。"""

    def __init__(self, code, message, context=None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.context = context or {}

    def to_dict(self):
        return {"code": self.code, "message": self.message, "context": self.context}
