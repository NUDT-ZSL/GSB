"""回收后逐块核验：受保护块内容不变、已回收块不可见、快照整体可读。"""

from .analyze import digest_of, physical_refs, record_digests


def verify(conn, out=print):
    """比对回收前记录的内容摘要，生成核验报告；返回是否全部通过。"""
    record_digests(conn)
    report = []

    def add(category, item, status, detail):
        report.append((category, item, status, detail))

    baselines = {(r["volume_id"], r["phys_addr"]): r["digest"]
                 for r in conn.execute("SELECT * FROM content_digests")}
    for row in conn.execute(
            "SELECT volume_id, phys_addr, content, state FROM physical_blocks"
            " ORDER BY volume_id, phys_addr"):
        key = (row["volume_id"], row["phys_addr"])
        current = digest_of(row["content"])
        baseline = baselines.get(key)
        item = f"{row['volume_id']}:P{row['phys_addr']}"
        if row["state"] == "allocated":
            if baseline is not None and current != baseline:
                add("protected_content", item, "FAIL", "受保护块内容摘要发生变化")
            else:
                add("protected_content", item, "OK", "内容摘要与回收前一致")
        else:
            refs = physical_refs(conn, row["volume_id"]).get(row["phys_addr"], [])
            if refs:
                add("reclaimed_invisible", item, "FAIL",
                    f"已回收块仍被引用: {', '.join(refs)}")
            else:
                add("reclaimed_invisible", item, "OK",
                    "已回收块在卷与快照中不可见")
    snap_baselines = {(r["snapshot_id"], r["logical_addr"]): r["digest"]
                      for r in conn.execute("SELECT * FROM snapshot_digests")}
    for row in conn.execute(
            "SELECT r.snapshot_id, r.logical_addr, r.phys_addr, p.content, p.state"
            " FROM snapshot_refs r"
            " JOIN snapshots s ON s.snapshot_id = r.snapshot_id"
            " LEFT JOIN physical_blocks p"
            "   ON p.volume_id = s.volume_id AND p.phys_addr = r.phys_addr"
            " ORDER BY r.snapshot_id, r.logical_addr"):
        item = f"{row['snapshot_id']}:L{row['logical_addr']}"
        baseline = snap_baselines.get((row["snapshot_id"], row["logical_addr"]))
        if row["content"] is None or row["state"] != "allocated":
            add("snapshot_readable", item, "FAIL",
                "快照引用的物理块缺失或已被回收")
        elif baseline is not None and digest_of(row["content"]) != baseline:
            add("snapshot_readable", item, "FAIL",
                "快照可见内容摘要与回收前不一致")
        else:
            add("snapshot_readable", item, "OK", "快照可读且内容一致")
    with conn:
        conn.execute("DELETE FROM verify_report")
        for category, item, status, detail in report:
            conn.execute(
                "INSERT INTO verify_report(category, item, status, detail)"
                " VALUES (?, ?, ?, ?)", (category, item, status, detail))
    counts = {}
    ok = True
    for category, item, status, detail in report:
        ok = ok and status != "FAIL"
        counts[(category, status)] = counts.get((category, status), 0) + 1
    for (category, status), count in sorted(counts.items()):
        out(f"[核验] {category}: {status} x{count}")
    for category, item, status, detail in report:
        if status == "FAIL":
            out(f"[核验] FAIL {category} {item}: {detail}")
    out(f"[核验] 总体: {'通过' if ok else '失败'}")
    return ok
