"""工作台错误码与异常类型。

错误码约定：
- E_POSE    姿态文本存在矛盾方向
- E_COND    条件张量输入不合法（空掩码、断链、坐标出界）
- E_OUTLINE 生成结果未通过轮廓一致性阈值
"""

E_POSE = "E_POSE"
E_COND = "E_COND"
E_OUTLINE = "E_OUTLINE"


class WorkbenchError(Exception):
    """所有可预期业务错误的基类。"""

    code = "E_WORKBENCH"

    def __init__(self, message, details=None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self):
        data = {"code": self.code, "message": self.message}
        data.update(self.details)
        return data


class PoseTextError(WorkbenchError):
    """姿态文本冲突。"""

    code = E_POSE


class ConditionError(WorkbenchError):
    """条件张量输入不合法。"""

    code = E_COND


class OutlineError(WorkbenchError):
    """轮廓核验未通过（同时保留完整核验数据）。"""

    code = E_OUTLINE

    def to_dict(self):
        data = super().to_dict()
        if "report" in self.details:
            data.update(self.details["report"])
        return data
