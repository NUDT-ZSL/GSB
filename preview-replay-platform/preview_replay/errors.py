"""可定位的配置/运行错误类型。"""


class ConfigIssue:
    """一条可定位的配置校验问题。"""

    __slots__ = ("path", "message")

    def __init__(self, path: str, message: str):
        self.path = path
        self.message = message

    def to_dict(self) -> dict:
        return {"path": self.path, "message": self.message}

    def __str__(self) -> str:
        return f"[{self.path}] {self.message}"


class ConfigValidationError(Exception):
    """启动校验失败：携带全部可定位错误，拒绝以部分配置继续回放。"""

    def __init__(self, issues: list):
        self.issues = issues
        super().__init__("配置校验失败，共 %d 项问题:\n%s" % (
            len(issues), "\n".join(f"  - {issue}" for issue in issues)))

    def to_dict(self) -> dict:
        return {"ok": False, "error": "CONFIG_VALIDATION_FAILED",
                "issues": [issue.to_dict() for issue in self.issues]}


class ReplayStateError(Exception):
    """回放产物缺失或内部状态不一致。"""
