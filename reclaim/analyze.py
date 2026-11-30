"""块分类、引用计数与空间指标分析。"""

import hashlib
from collections import defaultdict


def digest_of(content):
    return hashlib.sha256(bytes(content)).hexdigest()


def is_zero_content(content):
    return not any(content)


def physical_refs(conn, volume_id):
    """每个物理块的引用来源列表：卷自身映射 + 各快照引用。"""
    refs = defaultdict(list)
    for row in conn.execute(
            "SELECT logical_addr, phys_addr FROM block_map"
            " WHERE volume_id = ? ORDER BY logical_addr", (volume_id,)):
        refs[row["phys_addr"]].append(f"volume:L{row['logical_addr']}")
    for row in conn.execute(
            "SELECT r.snapshot_id, r.logical_addr, r.phys_addr"
            " FROM snapshot_refs r"
            " JOIN snapshots s ON s.snapshot_id = r.snapshot_id"
            " WHERE s.volume_id = ? ORDER BY r.snapshot_id, r.logical_addr",
            (volume_id,)):
        refs[row["phys_addr"]].append(f"{row['snapshot_id']}:L{row['logical_addr']}")
    return refs


def volume_metrics(conn, volume_id):
    """单卷的完整指标：逻辑块三态分类、物理块保护/可回收判定、空间统计。"""
    vol = conn.execute(
        "SELECT * FROM volumes WHERE volume_id = ?", (volume_id,)).fetchone()
    if vol is None:
        raise KeyError(f"unknown volume: {volume_id}")
    logical_blocks = vol["logical_blocks"]
    reserved_upto = min(vol["metadata_reserved"], logical_blocks)
    mapping = {row["logical_addr"]: row["phys_addr"] for row in conn.execute(
        "SELECT logical_addr, phys_addr FROM block_map WHERE volume_id = ?",
        (volume_id,))}
    refs = physical_refs(conn, volume_id)
    blocks = conn.execute(
        "SELECT phys_addr, content, state FROM physical_blocks"
        " WHERE volume_id = ? ORDER BY phys_addr", (volume_id,)).fetchall()
    content_by_phys = {b["phys_addr"]: bytes(b["content"]) for b in blocks}
    allocated = [b["phys_addr"] for b in blocks if b["state"] == "allocated"]
    reclaimed = [b["phys_addr"] for b in blocks if b["state"] == "reclaimed"]
    protected, reclaimable = [], []
    for phys in allocated:
        sources = refs.get(phys, [])
        entry = {"phys_addr": phys, "sources": sources}
        (protected if sources else reclaimable).append(entry)
    reserved_logical = list(range(reserved_upto))
    mapped_logical = sorted(mapping)
    hole_logical = [la for la in range(logical_blocks)
                    if la not in mapping and la >= reserved_upto]
    mapped_zero, mapped_data = [], []
    for logical in mapped_logical:
        if logical < reserved_upto:
            continue
        content = content_by_phys.get(mapping[logical])
        if content is None:
            continue
        (mapped_zero if is_zero_content(content) else mapped_data).append(logical)
    effective_blocks = sorted({mapping[la] for la in mapped_data})
    return {
        "volume_id": volume_id,
        "block_size": vol["block_size"],
        "logical_blocks": logical_blocks,
        "reserved_logical": reserved_logical,
        "mapped_logical": mapped_logical,
        "hole_logical": hole_logical,
        "allocated_blocks": len(allocated),
        "reclaimed_blocks": reclaimed,
        "protected": protected,
        "reclaimable": reclaimable,
        "mapped_zero_logical": mapped_zero,
        "effective_blocks": effective_blocks,
        "hole_ratio": (len(reclaimable) / len(allocated)) if allocated else 0.0,
    }


def blocked_volumes(conn):
    """存在任意诊断（error 或 warning）的卷不进入回收批次。"""
    return {row["volume_id"] for row in conn.execute(
        "SELECT DISTINCT volume_id FROM diagnostic"
        " WHERE severity IN ('error', 'warning') AND volume_id IS NOT NULL")}


def record_digests(conn):
    """记录回收前的内容摘要基线（幂等，已记录的不会覆盖）。"""
    with conn:
        for row in conn.execute(
                "SELECT volume_id, phys_addr, content FROM physical_blocks"):
            conn.execute(
                "INSERT OR IGNORE INTO content_digests(volume_id, phys_addr, digest)"
                " VALUES (?, ?, ?)",
                (row["volume_id"], row["phys_addr"], digest_of(row["content"])))
        for row in conn.execute(
                "SELECT r.snapshot_id, r.logical_addr, r.phys_addr, p.content"
                " FROM snapshot_refs r"
                " JOIN snapshots s ON s.snapshot_id = r.snapshot_id"
                " LEFT JOIN physical_blocks p"
                "   ON p.volume_id = s.volume_id AND p.phys_addr = r.phys_addr"):
            digest = (digest_of(row["content"])
                      if row["content"] is not None else "MISSING")
            conn.execute(
                "INSERT OR IGNORE INTO snapshot_digests"
                " (snapshot_id, logical_addr, phys_addr, digest) VALUES (?, ?, ?, ?)",
                (row["snapshot_id"], row["logical_addr"], row["phys_addr"], digest))


def analyze(conn, out=print):
    """输出每卷的分类、判定理由与空间指标报告。"""
    record_digests(conn)
    blocked = blocked_volumes(conn)
    result = {}
    for vol in conn.execute("SELECT volume_id FROM volumes ORDER BY volume_id"):
        vid = vol["volume_id"]
        m = volume_metrics(conn, vid)
        result[vid] = m
        bs = m["block_size"]
        out(f"== {vid}（块大小 {bs}B，逻辑块 {m['logical_blocks']}，"
            f"元数据保留 {len(m['reserved_logical'])}）==")
        out(f"  逻辑块分类: 已映射 {len(m['mapped_logical'])}，"
            f"未映射空洞 {len(m['hole_logical'])}，"
            f"元数据保留 {len(m['reserved_logical'])}")
        out(f"  精简分配: {m['allocated_blocks']} 块"
            f"（{m['allocated_blocks'] * bs}B），已回收 {len(m['reclaimed_blocks'])} 块")
        out(f"  有效使用: {len(m['effective_blocks'])} 块"
            f"（{len(m['effective_blocks']) * bs}B）；"
            f"映射但全零 {len(m['mapped_zero_logical'])} 块；"
            f"真正未映射空洞 {len(m['hole_logical'])} 块")
        out(f"  空洞占比: {m['hole_ratio']:.3f}"
            f"（可回收 {len(m['reclaimable'])} / 分配 {m['allocated_blocks']}）")
        for block in m["reclaimable"]:
            out(f"    可回收 P{block['phys_addr']}: 引用计数 0，"
                f"判定理由：无卷映射也无快照引用")
        for block in m["protected"]:
            out(f"    受保护 P{block['phys_addr']}: 引用来源"
                f" [{', '.join(block['sources'])}]")
        diags = conn.execute(
            "SELECT severity, code, detail FROM diagnostic"
            " WHERE volume_id = ? ORDER BY id", (vid,)).fetchall()
        if diags:
            out(f"  诊断（{'异常卷，不进入回收批次' if vid in blocked else '无阻断'}）:")
            for diag in diags:
                out(f"    [{diag['severity']}] {diag['code']}: {diag['detail']}")
        else:
            out("  诊断: 无")
    return result
