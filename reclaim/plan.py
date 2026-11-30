"""按回收触发阈值与批量上限生成分批回收计划。"""

from . import db as dbmod
from .analyze import blocked_volumes, volume_metrics


def _chunked(items, size):
    for index in range(0, len(items), size):
        yield items[index:index + size]


def make_plan(conn, out=print):
    """为每个达标且非异常的卷生成批次；重复运行会重建未执行的 planned 批次。"""
    threshold = float(dbmod.get_config(conn, "reclaim_threshold_ratio"))
    batch_limit = int(dbmod.get_config(conn, "batch_limit"))
    blocked = blocked_volumes(conn)
    summary = []
    with conn:
        conn.execute(
            "DELETE FROM batch_blocks WHERE batch_id IN"
            " (SELECT batch_id FROM batches WHERE status = 'planned')")
        conn.execute("DELETE FROM batches WHERE status = 'planned'")
        for vol in conn.execute("SELECT volume_id FROM volumes ORDER BY volume_id"):
            vid = vol["volume_id"]
            if vid in blocked:
                out(f"[计划] 跳过 {vid}: 存在诊断告警，异常卷不进入回收批次")
                continue
            metrics = volume_metrics(conn, vid)
            claimed = {row["phys_addr"] for row in conn.execute(
                "SELECT b.phys_addr FROM batch_blocks b"
                " JOIN batches t ON t.batch_id = b.batch_id"
                " WHERE t.volume_id = ? AND t.status != 'done'", (vid,))}
            reclaimable = sorted(b["phys_addr"] for b in metrics["reclaimable"]
                                 if b["phys_addr"] not in claimed)
            if not reclaimable and not claimed:
                out(f"[计划] {vid}: 无可回收空洞块")
                continue
            ratio = metrics["hole_ratio"]
            if ratio < threshold and not claimed:
                out(f"[计划] {vid}: 空洞占比 {ratio:.3f} 低于阈值"
                    f" {threshold:.3f}，不触发回收")
                continue
            seen = set()
            batches = []
            for chunk in _chunked(reclaimable, batch_limit):
                chunk = [p for p in chunk if p not in seen]
                if not chunk:
                    continue
                seen.update(chunk)
                cur = conn.execute(
                    "INSERT INTO batches(volume_id, status, created_at)"
                    " VALUES (?, 'planned', ?)",
                    (vid, dbmod.timestamp(conn)))
                batch_id = cur.lastrowid
                for phys in chunk:
                    conn.execute(
                        "INSERT INTO batch_blocks(batch_id, phys_addr) VALUES (?, ?)",
                        (batch_id, phys))
                batches.append({"batch_id": batch_id, "phys_addrs": chunk,
                                "bytes": len(chunk) * metrics["block_size"]})
            if batches:
                summary.append({"volume_id": vid, "batches": batches})
            for batch in batches:
                out(f"[计划] {vid} 批次 #{batch['batch_id']}:"
                    f" {len(batch['phys_addrs'])} 块 {batch['phys_addrs']}"
                    f" 预计释放 {batch['bytes']} 字节")
    return summary
