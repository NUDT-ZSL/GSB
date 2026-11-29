"""独立全表扫描基准：不经过索引与归并逻辑，直接对原始条件树逐行求值。"""

from .schema import MESSAGE_COLUMNS


def _eval_node(node, record):
    if "and" in node:
        return all(_eval_node(child, record) for child in node["and"])
    if "or" in node:
        return any(_eval_node(child, record) for child in node["or"])
    value = record[node["col"]]
    if "eq" in node:
        return value == node["eq"]
    lo, hi = node["range"]
    return lo <= value <= hi


def run_baseline(conn, query):
    """逐条全表扫描基准：返回与执行器同构的命中消息列表。"""
    rows = []
    cursor = conn.execute(
        "SELECT %s FROM messages" % ", ".join(MESSAGE_COLUMNS)
    )
    for row in cursor:
        record = dict(zip(MESSAGE_COLUMNS, row))
        if _eval_node(query["where"], record):
            rows.append(row)
    rows.sort(key=lambda row: (row[3], row[0]))  # logical_time, message_id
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


def diff_results(actual, expected):
    """比对命中集合与排序键顺序，差异定位到消息主键与比较键落点。"""
    diffs = []
    actual_keys = [(m["logical_time"], m["message_id"]) for m in actual]
    expected_keys = [(m["logical_time"], m["message_id"]) for m in expected]
    actual_ids = [m["message_id"] for m in actual]
    expected_ids = [m["message_id"] for m in expected]

    missing = [mid for mid in expected_ids if mid not in actual_ids]
    extra = [mid for mid in actual_ids if mid not in expected_ids]
    for mid in missing:
        pos = expected_ids.index(mid)
        diffs.append(
            "缺失消息 message_id=%d，基准落点 position=%d 比较键=%s"
            % (mid, pos, expected_keys[pos])
        )
    for mid in extra:
        pos = actual_ids.index(mid)
        diffs.append(
            "多出消息 message_id=%d，执行落点 position=%d 比较键=%s"
            % (mid, pos, actual_keys[pos])
        )
    if not missing and not extra:
        for pos, (akey, ekey) in enumerate(zip(actual_keys, expected_keys)):
            if akey != ekey:
                diffs.append(
                    "顺序不一致 position=%d：执行 message_id=%d 比较键=%s，"
                    "基准 message_id=%d 比较键=%s"
                    % (pos, akey[1], akey, ekey[1], ekey)
                )
    for mid in set(actual_ids) & set(expected_ids):
        amsg = actual[actual_ids.index(mid)]
        emsg = expected[expected_ids.index(mid)]
        acaps = [c["caption_id"] for c in amsg["captions"]]
        ecaps = [c["caption_id"] for c in emsg["captions"]]
        if acaps != ecaps:
            diffs.append(
                "字幕片段不一致 message_id=%d：执行=%s，基准=%s"
                % (mid, acaps, ecaps)
            )
    return diffs
