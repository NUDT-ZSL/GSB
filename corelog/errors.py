"""统一错误码。

E_MASK  ：图像/掩码尺寸或取值校验失败（指出分段与坐标）。
E_RECORD：编录条目字段或区间/评分数量不一致（指出条目与字段）。
"""


class CorelogError(Exception):
    code = "E_CORE"

    def __init__(self, message, **context):
        super().__init__(message)
        self.context = context

    def __str__(self):
        ctx = " ".join(f"{k}={v!r}" for k, v in self.context.items())
        return f"[{self.code}] {super().__str__()} ({ctx})" if ctx else f"[{self.code}] {super().__str__()}"


class MaskError(CorelogError):
    code = "E_MASK"

    def __init__(self, message, segment=None, coord=None):
        super().__init__(message, segment=segment, coord=coord)
        self.segment = segment
        self.coord = coord


class RecordError(CorelogError):
    code = "E_RECORD"

    def __init__(self, message, entry=None, field=None):
        super().__init__(message, entry=entry, field=field)
        self.entry = entry
        self.field = field
