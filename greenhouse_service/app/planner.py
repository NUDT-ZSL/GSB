"""汇总 SQL 解析与执行计划切分：标注可中断检查点与不可中断区段。"""

import re
import sqlite3

SCAN_CHUNK = 10
AGG_CHUNK = 4

WINDOW_FINALIZE_REASON = "窗口函数结果收尾：窗口结果需整体物化后才能安全中断"
CURSOR_CLOSE_REASON = "游标关闭：游标与连接上下文释放期间不可中断"


def _grab(sql, pattern):
    match = re.search(pattern, sql, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else ""


def parse_sql(sql):
    where = _grab(sql, r"\bWHERE\b(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|$)")
    group_raw = _grab(sql, r"\bGROUP\s+BY\b(.*?)(?:\bORDER\s+BY\b|$)")
    order_raw = _grab(sql, r"\bORDER\s+BY\b(.*?)$")
    windows = re.findall(r"(\w+)\s*\(\s*\)\s*OVER\s*\(", sql, re.IGNORECASE)
    return {
        "where": where,
        "group_by": [c.strip() for c in group_raw.split(",") if c.strip()],
        "order_by": [k.strip() for k in order_raw.split(",") if k.strip()],
        "window_functions": [w.upper() for w in windows],
    }


def _chunks(seq, size):
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def build_plan(db_path, statement_id, sql):
    """依据真实数据行数切分检查点；每个检查点占 1 个逻辑时刻。"""
    parsed = parse_sql(sql)
    where_clause = f"WHERE {parsed['where']}" if parsed["where"] else ""
    group_cols = ", ".join(parsed["group_by"])

    conn = sqlite3.connect(str(db_path))
    try:
        ids = [
            r[0]
            for r in conn.execute(
                f"SELECT id FROM trial_records {where_clause} ORDER BY id"
            )
        ]
        groups = []
        if group_cols:
            groups = conn.execute(
                f"SELECT {group_cols} FROM trial_records {where_clause} "
                f"GROUP BY {group_cols} ORDER BY {group_cols}"
            ).fetchall()
    finally:
        conn.close()

    checkpoints = []
    tick = 0

    def add(segment_type, interruptible, expected_rows, position, reason=None):
        nonlocal tick
        tick += 1
        checkpoints.append(
            {
                "checkpoint_id": tick,
                "segment_type": segment_type,
                "interruptible": interruptible,
                "reason": reason,
                "expected_rows": expected_rows,
                "end_time": tick,
                "position": position,
            }
        )

    for chunk in _chunks(ids, SCAN_CHUNK):
        add("scan_filter", True, len(chunk), f"scan:rowid<={chunk[-1]}")

    for chunk in _chunks(groups, AGG_CHUNK):
        last = "/".join(str(v) for v in chunk[-1])
        add("group_aggregate", True, len(chunk), f"aggregate:group<={last}")

    if parsed["order_by"]:
        add("sort", True, len(groups), "sort:keys_ordered")

    if parsed["window_functions"]:
        add(
            "window_finalize",
            False,
            len(groups),
            "window:finalize",
            reason=WINDOW_FINALIZE_REASON,
        )

    add("cursor_close", False, 0, "cursor:close", reason=CURSOR_CLOSE_REASON)

    return {
        "statement_id": statement_id,
        "sql": sql,
        "parsed": parsed,
        "filtered_rows": len(ids),
        "group_rows": len(groups),
        "total_ticks": len(checkpoints),
        "checkpoints": checkpoints,
    }
