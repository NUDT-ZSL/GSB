"""结构化错误码：所有非法输入以 E_XXX 形式抛出，CLI 捕获后以非零退出码终止。"""


class SimError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self):
        return {
            "error_code": self.code,
            "message": self.message,
            "details": self.details,
        }
