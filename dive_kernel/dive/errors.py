"""确定的业务错误码。

所有拒绝行为都在任何状态提交之前发生，既有快照不会被污染。
"""


class DiveError(Exception):
    """携带稳定业务错误码的内核异常。"""

    def __init__(self, code, message, field=None, value=None):
        super().__init__(message)
        self.code = code
        self.field = field
        self.value = value

    def to_record(self):
        return {
            "error_code": self.code,
            "message": str(self),
            "field": self.field,
            "value": _json_safe(self.value),
        }


E_UNKNOWN_VERSION = "E_UNKNOWN_VERSION"
E_UNKNOWN_UNIT = "E_UNKNOWN_UNIT"
E_RATIO_SUM = "E_RATIO_SUM"
E_TIME_REGRESSION = "E_TIME_REGRESSION"
E_BAD_FIELD = "E_BAD_FIELD"
E_SNAPSHOT_VERSION = "E_SNAPSHOT_VERSION"
E_SNAPSHOT_CORRUPT = "E_SNAPSHOT_CORRUPT"


def _json_safe(value):
    try:
        if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
            return value
        return repr(value)
    except Exception:
        return repr(value)
