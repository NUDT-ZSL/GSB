"""检索请求的业务校验：非法列、区间颠倒、发言人不在参会者表。"""

from .dnf import to_dnf
from .schema import MESSAGE_COLUMNS


def validate_query(conn, query):
    """返回拒绝原因字符串；合法则返回 None。"""
    branches = to_dnf(query["where"])
    for branch in branches:
        for pred in branch:
            col = pred["col"]
            if col not in MESSAGE_COLUMNS:
                return "谓词引用了不存在的列: %s" % col
            if "range" in pred:
                lo, hi = pred["range"]
                if lo > hi:
                    return "闭区间上下界颠倒: %s in [%r, %r]" % (col, lo, hi)
    speaker_ids = set()
    for branch in branches:
        for pred in branch:
            if pred["col"] == "speaker_id" and "eq" in pred:
                speaker_ids.add(pred["eq"])
    if speaker_ids:
        known = {
            row[0]
            for row in conn.execute("SELECT participant_id FROM participants")
        }
        missing = sorted(speaker_ids - known)
        if missing:
            return "发言人标识不在参会者表中: %s" % missing
    return None
