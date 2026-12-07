from __future__ import annotations

REASON_VISIBLE = "visible"
REASON_UNCOMMITTED = "uncommitted_write"
REASON_ROLLED_BACK = "rolled_back_write"
REASON_SNAPSHOT_OLD = "snapshot_too_old"

REASON_LABELS = {
    REASON_VISIBLE: "可见",
    REASON_UNCOMMITTED: "未提交写入",
    REASON_ROLLED_BACK: "已回滚写入",
    REASON_SNAPSHOT_OLD: "版本过旧",
}

ACTION_CONTINUE = "continue_wait"
ACTION_ABORT = "abort_statement"
ACTION_ROLLBACK = "rollback_transaction"

ACTION_LABELS = {
    ACTION_CONTINUE: "继续等待",
    ACTION_ABORT: "中止当前写语句",
    ACTION_ROLLBACK: "回滚整个事务",
}

ISOLATION_LABELS = {
    "read_committed": "读已提交",
    "repeatable_read": "可重复读",
}
