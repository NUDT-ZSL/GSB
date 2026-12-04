"""递增版本快照存储、载入比对与 E_VER 检测。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .constants import E_VER, SCHEMA_SNAPSHOT
from .io_utils import canonical_json, dump_json, load_json, sha256_text

SNAPSHOT_FILE_RE = re.compile(r"^snapshot_v(\d+)\.json$")


def build_snapshot(
    *,
    version: int,
    tag: str,
    seed: int,
    config: dict[str, Any],
    cells: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    summary: dict[str, Any],
) -> dict[str, Any]:
    ordered_cells = sorted(cells, key=lambda c: (c["site_id"], c["type"]))
    content = {"config": config, "cells": ordered_cells}
    content_hash = sha256_text(canonical_json(content))
    return {
        "schema": SCHEMA_SNAPSHOT,
        "version": int(version),
        "tag": tag,
        "seed": seed,
        "content_hash": content_hash,
        "summary": summary,
        "finding_counts": _count_codes(findings),
        "config": config,
        "cells": ordered_cells,
    }


def _count_codes(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        code = finding.get("code", "UNKNOWN")
        counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def save_snapshot(snapshot: dict[str, Any], snapshot_dir: str | Path) -> Path:
    snapshot_dir = Path(snapshot_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    path = snapshot_dir / f"snapshot_v{int(snapshot['version']):03d}.json"
    dump_json(path, snapshot)
    return path


def next_version(snapshot_dir: str | Path) -> int:
    snapshot_dir = Path(snapshot_dir)
    max_version = 0
    if snapshot_dir.exists():
        for path in snapshot_dir.iterdir():
            match = SNAPSHOT_FILE_RE.match(path.name)
            if match:
                max_version = max(max_version, int(match.group(1)))
    return max_version + 1


def load_snapshot(path: str | Path) -> dict[str, Any]:
    return load_json(path)


def project_cells(cell_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把报告中的逐单元记录投影为快照单元结构（与 pipeline 落盘快照同口径）。"""
    projected = [
        {
            "site_id": r["site_id"],
            "type": r["type"],
            "desired_stride": r["desired_stride"],
            "allocated_stride": r["allocated_stride"],
            "final_stride": r["final_stride"],
            "original_count": r["original_count"],
            "kept_count": r["kept_count"],
            "deviation": r["deviation"],
            "relative_deviation": r["relative_deviation"],
            "reconstructable": r["reconstructable"],
            "inherited_from": (r.get("arbitration") or {}).get("inherited_from"),
            "arbitration_direction": (r.get("arbitration") or {}).get("direction"),
        }
        for r in cell_records
    ]
    return sorted(projected, key=lambda c: (c["site_id"], c["type"]))


def snapshot_from_report(report: dict[str, Any], *, tag: str = "current") -> dict[str, Any]:
    """从内存/落盘的 sampling_report 重建一个快照对象（用于旧版本 vs 当前比对）。"""
    info = report.get("snapshot") or {}
    return build_snapshot(
        version=int(info.get("version", 0)),
        tag=tag,
        seed=int(report.get("summary", {}).get("seed", 0)),
        config=report.get("config", {}),
        cells=project_cells(report.get("cell_records", [])),
        findings=report.get("findings", []),
        summary=report.get("summary", {}),
    )


def _cell_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{c['site_id']}|{c['type']}": c for c in snapshot.get("cells", [])}


def compare_snapshots(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """逐站点逐类型比对采样率与偏差，识别可重建状态翻转与 E_VER。"""
    old_version = old.get("version")
    new_version = new.get("version")
    e_ver = None
    if old_version == new_version and old.get("content_hash") != new.get("content_hash"):
        e_ver = {
            "code": E_VER,
            "severity": "error",
            "kind": "SAME_VERSION_CONTENT_CHANGED",
            "version": old_version,
            "old_content_hash": old.get("content_hash"),
            "new_content_hash": new.get("content_hash"),
            "message": f"快照版本号均为 {old_version} 但内容哈希不同"
            f"（{old.get('content_hash','')[:12]} ≠ {new.get('content_hash','')[:12]}），"
            "版本号相同而内容变化，报 E_VER",
        }

    old_map = _cell_map(old)
    new_map = _cell_map(new)
    keys = sorted(set(old_map) | set(new_map))
    cell_diffs: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    stride_changes = 0
    deviation_changes = 0

    for key in keys:
        old_cell = old_map.get(key)
        new_cell = new_map.get(key)
        site_id, event_type = key.split("|", 1)
        old_k = (old_cell or {}).get("final_stride")
        new_k = (new_cell or {}).get("final_stride")
        old_rel = (old_cell or {}).get("relative_deviation")
        new_rel = (new_cell or {}).get("relative_deviation")
        old_ok = (old_cell or {}).get("reconstructable")
        new_ok = (new_cell or {}).get("reconstructable")
        k_changed = old_k != new_k
        dev_changed = old_rel != new_rel
        if k_changed:
            stride_changes += 1
        if dev_changed:
            deviation_changes += 1
        transition = None
        if old_ok is True and new_ok is False:
            transition = "RECONSTRUCTABLE_TO_UNRECONSTRUCTABLE"
        elif old_ok is False and new_ok is True:
            transition = "UNRECONSTRUCTABLE_TO_RECONSTRUCTABLE"
        if transition:
            transitions.append(
                {
                    "site_id": site_id,
                    "type": event_type,
                    "transition": transition,
                    "old_stride": old_k,
                    "new_stride": new_k,
                    "old_relative_deviation": old_rel,
                    "new_relative_deviation": new_rel,
                }
            )
        if k_changed or dev_changed or transition:
            cell_diffs.append(
                {
                    "site_id": site_id,
                    "type": event_type,
                    "old_final_stride": old_k,
                    "new_final_stride": new_k,
                    "old_relative_deviation": old_rel,
                    "new_relative_deviation": new_rel,
                    "old_reconstructable": old_ok,
                    "new_reconstructable": new_ok,
                    "transition": transition,
                }
            )

    transitions.sort(key=lambda t: (t["site_id"], t["type"]))
    cell_diffs.sort(key=lambda d: (d["site_id"], d["type"]))
    return {
        "compare_schema": "edge-snapshot-compare/v1",
        "old_version": old_version,
        "new_version": new_version,
        "old_tag": old.get("tag"),
        "new_tag": new.get("tag"),
        "e_ver": e_ver,
        "e_ver_findings": [e_ver] if e_ver else [],
        "summary": {
            "cells_compared": len(keys),
            "stride_changes": stride_changes,
            "deviation_changes": deviation_changes,
            "transitions": len(transitions),
            "reconstructable_to_unreconstructable": sum(
                1 for t in transitions if t["transition"] == "RECONSTRUCTABLE_TO_UNRECONSTRUCTABLE"
            ),
            "unreconstructable_to_reconstructable": sum(
                1 for t in transitions if t["transition"] == "UNRECONSTRUCTABLE_TO_RECONSTRUCTABLE"
            ),
        },
        "transitions": transitions,
        "cell_diffs": cell_diffs,
    }
