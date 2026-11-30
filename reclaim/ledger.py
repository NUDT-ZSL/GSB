"""空间回收账目：回收前后分配/使用量、批次明细、保护清单与快照引用统计。"""

import json

from . import db as dbmod
from .analyze import volume_metrics
from .ingest import diagnose_payload


def _raw_reclaimable(payload):
    """从原始输入独立复算：每卷引用计数为零的物理块集合 + 异常卷集合。"""
    snaps = {s["snapshot_id"]: s for s in payload.get("snapshots", [])}
    refs = {}
    for entry in payload.get("block_map", []):
        refs.setdefault(entry["volume_id"], set()).add(entry["phys_addr"])
    for ref in payload.get("snapshot_refs", []):
        snap = snaps.get(ref["snapshot_id"])
        if snap:
            refs.setdefault(snap["volume_id"], set()).add(ref["phys_addr"])
    reclaimable = {}
    allocated = {}
    for block in payload.get("physical_blocks", []):
        vid = block["volume_id"]
        reclaimable.setdefault(vid, set())
        allocated[vid] = allocated.get(vid, 0) + 1
        if block["phys_addr"] not in refs.get(vid, set()):
            reclaimable[vid].add(block["phys_addr"])
    anomalous = {d["volume_id"] for d in diagnose_payload(payload) if d["volume_id"]}
    return reclaimable, allocated, anomalous


def build_ledger(conn):
    """汇总账目并附带由原始输入独立复算的校验结果。"""
    volumes_section = {}
    for vol in conn.execute("SELECT * FROM volumes ORDER BY volume_id"):
        vid = vol["volume_id"]
        bs = vol["block_size"]
        metrics = volume_metrics(conn, vid)
        reclaimed = [r["phys_addr"] for r in conn.execute(
            "SELECT DISTINCT phys_addr FROM reclaim_log"
            " WHERE volume_id = ? ORDER BY phys_addr", (vid,))]
        allocated_after = metrics["allocated_blocks"]
        allocated_before = allocated_after + len(reclaimed)
        batches = []
        for batch in conn.execute(
                "SELECT batch_id, COUNT(*) AS n FROM reclaim_log"
                " WHERE volume_id = ? GROUP BY batch_id ORDER BY batch_id", (vid,)):
            addrs = [r["phys_addr"] for r in conn.execute(
                "SELECT phys_addr FROM reclaim_log WHERE batch_id = ?"
                " ORDER BY phys_addr", (batch["batch_id"],))]
            batches.append({"batch_id": batch["batch_id"], "blocks": batch["n"],
                            "bytes": batch["n"] * bs, "phys_addrs": addrs})
        snap_stats = []
        for snap in conn.execute(
                "SELECT snapshot_id FROM snapshots WHERE volume_id = ?"
                " ORDER BY snapshot_id", (vid,)):
            rows = conn.execute(
                "SELECT phys_addr FROM snapshot_refs WHERE snapshot_id = ?",
                (snap["snapshot_id"],)).fetchall()
            snap_stats.append({
                "snapshot_id": snap["snapshot_id"],
                "refs": len(rows),
                "distinct_blocks": len({r["phys_addr"] for r in rows})})
        volumes_section[vid] = {
            "block_size": bs,
            "allocated_before_blocks": allocated_before,
            "allocated_after_blocks": allocated_after,
            "allocated_before_bytes": allocated_before * bs,
            "allocated_after_bytes": allocated_after * bs,
            "effective_used_blocks": len(metrics["effective_blocks"]),
            "effective_used_bytes": len(metrics["effective_blocks"]) * bs,
            "mapped_zero_blocks": len(metrics["mapped_zero_logical"]),
            "unmapped_hole_blocks": len(metrics["hole_logical"]),
            "reserved_blocks": len(metrics["reserved_logical"]),
            "reclaimed_blocks": reclaimed,
            "reclaimed_bytes": len(reclaimed) * bs,
            "batches": batches,
            "protected_blocks": metrics["protected"],
            "snapshot_stats": snap_stats,
        }
    raw_reclaimable = {}
    raw_allocated = {}
    anomalous = set()
    for row in conn.execute("SELECT payload FROM raw_inputs ORDER BY id"):
        payload = json.loads(row["payload"])
        reclaimable, allocated, anom = _raw_reclaimable(payload)
        for vid, addrs in reclaimable.items():
            raw_reclaimable.setdefault(vid, set()).update(addrs)
        raw_allocated.update(allocated)
        anomalous |= anom
    pending = {r["volume_id"] for r in conn.execute(
        "SELECT DISTINCT volume_id FROM batches WHERE status != 'done'")}
    threshold = float(dbmod.get_config(conn, "reclaim_threshold_ratio"))
    checks = []
    ok = True

    def check(vid, name, passed, detail):
        nonlocal ok
        ok = ok and passed
        checks.append({"volume_id": vid, "check": name,
                       "status": "PASS" if passed else "FAIL", "detail": detail})

    for vid, section in volumes_section.items():
        reclaimed_set = set(section["reclaimed_blocks"])
        expected = raw_reclaimable.get(vid, set())
        check(vid, "no_over_reclaim", reclaimed_set <= expected,
              f"已回收 {sorted(reclaimed_set)} 均为原始输入中引用计数为零的块")
        ratio = (len(expected) / raw_allocated[vid]) if raw_allocated.get(vid) else 0.0
        triggered = bool(expected) and ratio >= threshold
        if vid not in anomalous and vid not in pending and triggered:
            check(vid, "reclaim_complete", reclaimed_set == expected,
                  f"独立复算可回收集合 {sorted(expected)}")
        else:
            if vid in anomalous:
                reason = "异常卷"
            elif vid in pending:
                reason = "存在未完成批次"
            else:
                reason = f"空洞占比 {ratio:.3f} 未达阈值 {threshold:.3f}，未触发回收"
            checks.append({"volume_id": vid, "check": "reclaim_complete",
                           "status": "SKIP", "detail": reason})
        check(vid, "allocation_math",
              section["allocated_before_blocks"] - section["allocated_after_blocks"]
              == len(reclaimed_set),
              "分配量差值等于回收块数")
    return {
        "volumes": volumes_section,
        "independent_recompute": {
            "status": "PASS" if ok else "FAIL",
            "checks": checks,
        },
    }


def print_ledger(ledger, out=print):
    for vid, section in ledger["volumes"].items():
        out(f"== 账目 {vid} ==")
        out(f"  分配量: {section['allocated_before_blocks']} 块"
            f"（{section['allocated_before_bytes']}B）->"
            f" {section['allocated_after_blocks']} 块"
            f"（{section['allocated_after_bytes']}B）")
        out(f"  有效使用: {section['effective_used_blocks']} 块"
            f"（{section['effective_used_bytes']}B）；"
            f"映射全零 {section['mapped_zero_blocks']} 块；"
            f"未映射空洞 {section['unmapped_hole_blocks']} 块；"
            f"元数据保留 {section['reserved_blocks']} 块")
        out(f"  已回收: {len(section['reclaimed_blocks'])} 块"
            f"（{section['reclaimed_bytes']}B）{section['reclaimed_blocks']}")
        for batch in section["batches"]:
            out(f"    批次 #{batch['batch_id']}: {batch['blocks']} 块"
                f"（{batch['bytes']}B）{batch['phys_addrs']}")
        for block in section["protected_blocks"]:
            out(f"    受保护 P{block['phys_addr']}:"
                f" [{', '.join(block['sources'])}]")
        for stat in section["snapshot_stats"]:
            out(f"    快照 {stat['snapshot_id']}: 引用 {stat['refs']} 条，"
                f"覆盖物理块 {stat['distinct_blocks']} 个")
    recompute = ledger["independent_recompute"]
    out(f"== 独立复算: {recompute['status']} ==")
    for chk in recompute["checks"]:
        out(f"  [{chk['status']}] {chk['volume_id']}/{chk['check']}: {chk['detail']}")
