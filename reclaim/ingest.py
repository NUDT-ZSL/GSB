"""载入卷声明、块映射、快照引用与回收配置，并对异常输入逐条诊断。"""

import hashlib
import json

from . import db as dbmod


def decode_content(spec, block_size, volume_id, phys_addr):
    """把样本中的内容规格解码为确定性的块内容字节串。"""
    if spec is None or spec == "auto":
        seed = hashlib.sha256(f"{volume_id}:{phys_addr}".encode("utf-8")).digest()
        return (seed * (block_size // len(seed) + 1))[:block_size]
    if spec == "zero":
        return b"\x00" * block_size
    if spec.startswith("text:"):
        data = spec[len("text:"):].encode("utf-8")
    elif spec.startswith("hex:"):
        data = bytes.fromhex(spec[len("hex:"):])
    else:
        raise ValueError(f"unknown content spec: {spec!r}")
    if not data:
        raise ValueError("empty content spec")
    return (data * (block_size // len(data) + 1))[:block_size]


def _diag(diags, volume_id, severity, code, detail):
    diags.append({"volume_id": volume_id, "severity": severity,
                  "code": code, "detail": detail})


def diagnose_payload(payload):
    """对原始输入做静态诊断，返回逐条告警列表（不依赖数据库状态）。"""
    diags = []
    volumes = {v["volume_id"]: v for v in payload.get("volumes", [])}
    pools = {}
    for block in payload.get("physical_blocks", []):
        vid = block["volume_id"]
        if vid not in volumes:
            _diag(diags, vid, "error", "UNKNOWN_VOLUME",
                  f"物理块 P{block['phys_addr']} 属于未声明的卷 {vid}")
        pool = pools.setdefault(vid, set())
        if block["phys_addr"] in pool:
            _diag(diags, vid, "error", "DUPLICATE_PHYSICAL",
                  f"物理块 P{block['phys_addr']} 被重复声明")
        pool.add(block["phys_addr"])
    maps = {}
    for entry in payload.get("block_map", []):
        maps.setdefault(entry["volume_id"], []).append(entry)
    for vid, entries in maps.items():
        vol = volumes.get(vid)
        if vol is None:
            _diag(diags, vid, "error", "UNKNOWN_VOLUME",
                  f"块映射属于未声明的卷 {vid}")
            continue
        seen_phys = {}
        in_range = 0
        for entry in entries:
            logical, phys = entry["logical_addr"], entry["phys_addr"]
            if logical < 0 or logical >= vol["logical_blocks"]:
                _diag(diags, vid, "error", "LOGICAL_OUT_OF_RANGE",
                      f"逻辑块 L{logical} 超出声明范围 0..{vol['logical_blocks'] - 1}"
                      f"（映射到 P{phys}）")
            else:
                in_range += 1
            if phys in seen_phys:
                _diag(diags, vid, "error", "DUPLICATE_MAPPING",
                      f"物理块 P{phys} 被逻辑块 L{seen_phys[phys]} 与 L{logical} 重复映射")
            else:
                seen_phys[phys] = logical
            if phys not in pools.get(vid, set()):
                _diag(diags, vid, "error", "UNKNOWN_PHYSICAL_MAP",
                      f"逻辑块 L{logical} 映射到不存在的物理块 P{phys}")
        declared = vol.get("declared_mapped_blocks")
        if declared is not None and declared != in_range:
            _diag(diags, vid, "warning", "MAPPED_COUNT_MISMATCH",
                  f"卷声明映射条目数 {declared} 与实际有效映射条目数 {in_range} 不一致")
    snaps = {s["snapshot_id"]: s for s in payload.get("snapshots", [])}
    for snap in snaps.values():
        if snap["volume_id"] not in volumes:
            _diag(diags, snap["volume_id"], "error", "UNKNOWN_VOLUME",
                  f"快照 {snap['snapshot_id']} 属于未声明的卷 {snap['volume_id']}")
    for ref in payload.get("snapshot_refs", []):
        snap = snaps.get(ref["snapshot_id"])
        if snap is None:
            _diag(diags, None, "error", "UNKNOWN_SNAPSHOT",
                  f"快照引用指向未声明的快照 {ref['snapshot_id']}")
            continue
        vid = snap["volume_id"]
        if ref["phys_addr"] not in pools.get(vid, set()):
            _diag(diags, vid, "error", "UNKNOWN_PHYSICAL_SNAPSHOT",
                  f"快照 {ref['snapshot_id']} 引用不存在的物理块 P{ref['phys_addr']}")
    for vid, vol in volumes.items():
        reserved = vol.get("metadata_reserved", 0)
        if reserved < 0 or reserved > vol["logical_blocks"]:
            _diag(diags, vid, "error", "RESERVED_RANGE_INVALID",
                  f"元数据保留块数 {reserved} 超出逻辑块数 {vol['logical_blocks']}")
    return diags


def load_payload(conn, payload, source="<memory>"):
    """把一份输入载入数据库（重复载入同一卷会覆盖该卷旧数据），返回诊断列表。"""
    for key, value in payload.get("config", {}).items():
        dbmod.set_config(conn, key, value)
    volumes = {v["volume_id"]: v for v in payload.get("volumes", [])}
    diagnostics = diagnose_payload(payload)
    with conn:
        for vid in volumes:
            conn.execute("DELETE FROM diagnostic WHERE volume_id = ?", (vid,))
            conn.execute("DELETE FROM physical_blocks WHERE volume_id = ?", (vid,))
            conn.execute("DELETE FROM block_map WHERE volume_id = ?", (vid,))
        for snap in payload.get("snapshots", []):
            conn.execute("DELETE FROM snapshot_refs WHERE snapshot_id = ?",
                         (snap["snapshot_id"],))
            conn.execute("DELETE FROM snapshots WHERE snapshot_id = ?",
                         (snap["snapshot_id"],))
        for vol in payload.get("volumes", []):
            conn.execute(
                "INSERT OR REPLACE INTO volumes(volume_id, logical_blocks, block_size,"
                " metadata_reserved, declared_mapped_blocks, reclaimed_total)"
                " VALUES (?, ?, ?, ?, ?, 0)",
                (vol["volume_id"], vol["logical_blocks"], vol["block_size"],
                 vol.get("metadata_reserved", 0), vol.get("declared_mapped_blocks")))
        for block in payload.get("physical_blocks", []):
            vid = block["volume_id"]
            block_size = volumes.get(vid, {}).get("block_size", 64)
            content = decode_content(block.get("content", "auto"),
                                     block_size, vid, block["phys_addr"])
            conn.execute(
                "INSERT OR REPLACE INTO physical_blocks(volume_id, phys_addr, content, state)"
                " VALUES (?, ?, ?, 'allocated')",
                (vid, block["phys_addr"], content))
        for entry in payload.get("block_map", []):
            conn.execute(
                "INSERT OR REPLACE INTO block_map(volume_id, logical_addr, phys_addr)"
                " VALUES (?, ?, ?)",
                (entry["volume_id"], entry["logical_addr"], entry["phys_addr"]))
        for snap in payload.get("snapshots", []):
            conn.execute(
                "INSERT OR REPLACE INTO snapshots(snapshot_id, volume_id, created_at)"
                " VALUES (?, ?, ?)",
                (snap["snapshot_id"], snap["volume_id"], snap.get("created_at", "")))
        for ref in payload.get("snapshot_refs", []):
            conn.execute(
                "INSERT OR REPLACE INTO snapshot_refs(snapshot_id, logical_addr, phys_addr)"
                " VALUES (?, ?, ?)",
                (ref["snapshot_id"], ref["logical_addr"], ref["phys_addr"]))
        for diag in diagnostics:
            conn.execute(
                "INSERT INTO diagnostic(volume_id, severity, code, detail)"
                " VALUES (?, ?, ?, ?)",
                (diag["volume_id"], diag["severity"], diag["code"], diag["detail"]))
        conn.execute(
            "INSERT INTO raw_inputs(source, payload) VALUES (?, ?)",
            (source, json.dumps(payload, ensure_ascii=False, sort_keys=True)))
    return diagnostics


def load_file(conn, path):
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    return load_payload(conn, payload, source=path)
