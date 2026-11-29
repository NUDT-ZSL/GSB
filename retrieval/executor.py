"""按裁决出的访问路径执行检索，输出稳定排序的命中消息与关联字幕片段。"""

from .schema import MESSAGE_COLUMNS

SELECT_COLS = ", ".join(MESSAGE_COLUMNS)


def _branch_where(merged):
    clauses, params = [], []
    for col in sorted(merged):
        pred = merged[col]
        if pred[0] == "eq":
            clauses.append("%s = ?" % col)
            params.append(pred[1])
        else:
            clauses.append("%s BETWEEN ? AND ?" % col)
            params.extend((pred[1], pred[2]))
    return " AND ".join(clauses), params


def _sort_rows(rows):
    return sorted(rows, key=lambda row: (row[3], row[0]))  # logical_time, message_id


def _attach_captions(conn, rows):
    hits = []
    for row in rows:
        message = dict(zip(MESSAGE_COLUMNS, row))
        captions = conn.execute(
            "SELECT caption_id, start_ms, end_ms, text FROM captions "
            "WHERE message_id = ? ORDER BY caption_id",
            (message["message_id"],),
        ).fetchall()
        message["captions"] = [
            {"caption_id": c[0], "start_ms": c[1], "end_ms": c[2], "text": c[3]}
            for c in captions
        ]
        hits.append(message)
    return hits


def execute_index_path(conn, decision, merged_branches):
    """索引扫描路径：逐分支用裁决选定的索引（INDEXED BY）取数后归并去重。"""
    chosen = {
        item["branch"]: item["index"]
        for item in decision["per_branch"]
        if item.get("satisfiable")
    }
    seen = {}
    for branch_no, merged in enumerate(merged_branches, start=1):
        if merged is None:
            continue
        where, params = _branch_where(merged)
        sql = "SELECT %s FROM messages INDEXED BY %s" % (
            SELECT_COLS, chosen[branch_no],
        )
        if where:
            sql += " WHERE " + where
        for row in conn.execute(sql, params):
            seen[row[0]] = row
    return _attach_captions(conn, _sort_rows(seen.values()))


def execute_full_scan_path(conn, merged_branches):
    """全表扫描路径：不命中任何索引，逐行取出后按归并谓词过滤。"""
    satisfiable = [m for m in merged_branches if m is not None]
    rows = []
    for row in conn.execute("SELECT %s FROM messages" % SELECT_COLS):
        record = dict(zip(MESSAGE_COLUMNS, row))
        if any(_row_matches(record, merged) for merged in satisfiable):
            rows.append(row)
    return _attach_captions(conn, _sort_rows(rows))


def _row_matches(record, merged):
    for col, pred in merged.items():
        value = record[col]
        if pred[0] == "eq":
            if value != pred[1]:
                return False
        elif not (pred[1] <= value <= pred[2]):
            return False
    return True


def execute(conn, decision, merged_branches):
    if decision["path"] == "index_scan":
        return execute_index_path(conn, decision, merged_branches)
    return execute_full_scan_path(conn, merged_branches)
