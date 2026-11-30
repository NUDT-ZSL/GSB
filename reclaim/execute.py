"""分批执行回收：每批一个事务，保留可重放日志，支持模拟中途失败与重放。"""

from . import db as dbmod
from .analyze import digest_of, physical_refs, record_digests


class SimulatedCrash(Exception):
    """注入的模拟故障：批次已标记 executing 但未应用任何块。"""


def _apply_batch(conn, batch_id, out):
    """在调用方的事务内应用一个批次；幂等，可安全重放。"""
    batch = conn.execute(
        "SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
    vid = batch["volume_id"]
    conn.execute("UPDATE batches SET status = 'executing' WHERE batch_id = ?",
                 (batch_id,))
    applied, skipped = 0, 0
    rows = conn.execute(
        "SELECT phys_addr FROM batch_blocks WHERE batch_id = ? ORDER BY phys_addr",
        (batch_id,)).fetchall()
    for row in rows:
        phys = row["phys_addr"]
        block = conn.execute(
            "SELECT state, content FROM physical_blocks"
            " WHERE volume_id = ? AND phys_addr = ?", (vid, phys)).fetchone()
        if block is None or block["state"] == "reclaimed":
            skipped += 1
            continue
        refs = physical_refs(conn, vid).get(phys, [])
        if refs:
            conn.execute(
                "INSERT INTO diagnostic(volume_id, severity, code, detail)"
                " VALUES (?, 'warning', 'RECLAIM_REFERENCED', ?)",
                (vid, f"批次 #{batch_id} 跳过仍被引用的物理块 P{phys}:"
                      f" {', '.join(refs)}"))
            skipped += 1
            continue
        conn.execute(
            "UPDATE physical_blocks SET state = 'reclaimed'"
            " WHERE volume_id = ? AND phys_addr = ?", (vid, phys))
        conn.execute(
            "INSERT INTO reclaim_log(batch_id, volume_id, phys_addr, digest, applied_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (batch_id, vid, phys, digest_of(block["content"]),
             dbmod.timestamp(conn)))
        applied += 1
    conn.execute(
        "UPDATE volumes SET reclaimed_total = reclaimed_total + ? WHERE volume_id = ?",
        (applied, vid))
    conn.execute("UPDATE batches SET status = 'done' WHERE batch_id = ?", (batch_id,))
    out(f"[执行] 批次 #{batch_id}（{vid}）: 回收 {applied} 块，跳过 {skipped} 块")
    return applied


def execute(conn, crash_after=None, out=print):
    """顺序执行所有 planned 批次；crash_after=N 时在第 N 批完成后模拟崩溃。"""
    record_digests(conn)
    done = 0
    rows = conn.execute(
        "SELECT batch_id FROM batches WHERE status = 'planned'"
        " ORDER BY batch_id").fetchall()
    for row in rows:
        batch_id = row["batch_id"]
        if crash_after is not None and done == crash_after:
            with conn:
                conn.execute(
                    "UPDATE batches SET status = 'executing' WHERE batch_id = ?",
                    (batch_id,))
            raise SimulatedCrash(
                f"批次 #{batch_id} 在执行中崩溃"
                f"（已提交 executing 标记，未应用任何块）")
        with conn:
            _apply_batch(conn, batch_id, out)
        done += 1
    return done


def replay(conn, out=print):
    """重放所有未完成批次（executing/planned），随后做一致性检查。"""
    rows = conn.execute(
        "SELECT batch_id FROM batches WHERE status IN ('executing', 'planned')"
        " ORDER BY batch_id").fetchall()
    if not rows:
        out("[重放] 无待重放批次")
    for row in rows:
        with conn:
            _apply_batch(conn, row["batch_id"], out)
    problems = check_consistency(conn)
    if problems:
        for problem in problems:
            out(f"[一致性] 问题: {problem}")
    else:
        out("[一致性] 引用计数一致，无指向已回收块的悬空引用")
    return problems


def check_consistency(conn):
    """检查是否存在指向已回收物理块的悬空引用（卷映射或快照引用）。"""
    problems = []
    for row in conn.execute(
            "SELECT m.volume_id, m.logical_addr, m.phys_addr FROM block_map m"
            " JOIN physical_blocks p"
            "   ON p.volume_id = m.volume_id AND p.phys_addr = m.phys_addr"
            " WHERE p.state = 'reclaimed'"):
        problems.append(
            f"块映射悬空: {row['volume_id']} L{row['logical_addr']}"
            f" -> P{row['phys_addr']}")
    for row in conn.execute(
            "SELECT s.volume_id, r.snapshot_id, r.logical_addr, r.phys_addr"
            " FROM snapshot_refs r"
            " JOIN snapshots s ON s.snapshot_id = r.snapshot_id"
            " JOIN physical_blocks p"
            "   ON p.volume_id = s.volume_id AND p.phys_addr = r.phys_addr"
            " WHERE p.state = 'reclaimed'"):
        problems.append(
            f"快照引用悬空: {row['snapshot_id']} L{row['logical_addr']}"
            f" -> P{row['phys_addr']}")
    return problems
