"""参数快照、输入哈希守卫与重跑逐字段核对（要求 6）。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .config import PipelineConfig, canonical_hash, canonical_json, text_sha256
from .errors import SnapshotHashMismatch, SnapshotNotFound
from .skeleton import Skeleton
from .textparse import AlignmentResult


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def make_snapshot_id(record_id: str, version: int, skeleton_hash: str, text_hash: str) -> str:
    return (
        f"SNAP-{record_id}-v{version}-"
        f"{skeleton_hash[:8]}{text_hash[:8]}"
    )


def build_snapshot(
    *,
    record_id: str,
    version: int,
    config: PipelineConfig,
    skeleton: Skeleton,
    alignment: AlignmentResult,
    input_hashes: dict[str, str],
    data_dir: str,
    skeleton_path: str,
    text_path: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    snapshot_id = make_snapshot_id(
        record_id, version, input_hashes["skeleton_hash"], input_hashes["text_hash"]
    )
    return {
        "snapshot_id": snapshot_id,
        "record_id": record_id,
        "version": version,
        "created_at": created_at or utc_now_iso(),
        "data_dir": data_dir,
        "skeleton_path": skeleton_path,
        "text_path": text_path,
        "skeleton_version": skeleton.version,
        "skeleton_hash": input_hashes["skeleton_hash"],
        "text_hash": input_hashes["text_hash"],
        "seed": int(config.seed),
        "gen_steps": int(config.gen_steps),
        "threshold_config": config.threshold_config(),
        "condition_summary": alignment.condition_summary(),
        "config": config.to_dict(),
    }


def current_input_hashes(skeleton_path: str, text_path: str) -> dict[str, str]:
    skeleton = Skeleton.from_file(skeleton_path)
    text = open(text_path, encoding="utf-8").read()
    return {
        "skeleton_hash": skeleton.topology_hash(),
        "text_hash": text_sha256(text),
    }


def guard_snapshot_hashes(snapshot: dict[str, Any]) -> dict[str, str]:
    """重跑前核对快照引用的骨架/文本哈希；不符则拒绝并给出业务错误码。"""
    skeleton_path = snapshot.get("skeleton_path")
    text_path = snapshot.get("text_path")
    if not skeleton_path or not text_path:
        raise SnapshotHashMismatch(
            "快照缺少骨架或动作文本路径，无法校验输入哈希",
            details={"snapshot_id": snapshot.get("snapshot_id")},
        )
    try:
        current = current_input_hashes(skeleton_path, text_path)
    except FileNotFoundError as exc:
        raise SnapshotHashMismatch(
            f"快照引用的输入文件已不可读: {exc}",
            details={"snapshot_id": snapshot.get("snapshot_id")},
        ) from exc

    mismatches: dict[str, dict[str, str]] = {}
    if current["skeleton_hash"] != snapshot["skeleton_hash"]:
        mismatches["skeleton_hash"] = {
            "snapshot": snapshot["skeleton_hash"],
            "current": current["skeleton_hash"],
            "path": skeleton_path,
        }
    if current["text_hash"] != snapshot["text_hash"]:
        mismatches["text_hash"] = {
            "snapshot": snapshot["text_hash"],
            "current": current["text_hash"],
            "path": text_path,
        }
    if mismatches:
        raise SnapshotHashMismatch(
            "快照引用的骨架拓扑或动作文本哈希与当前输入不符，拒绝按快照重跑",
            details={
                "snapshot_id": snapshot["snapshot_id"],
                "error_code": "E_SNAPSHOT_INPUT_HASH_MISMATCH",
                "mismatches": mismatches,
            },
        )
    return current


def deep_diff(expected: Any, actual: Any, path: str = "$", cap: int = 200) -> list[dict[str, Any]]:
    """有限深度的逐字段差异列表（用于重跑核对报告）。"""
    diffs: list[dict[str, Any]] = []

    def walk(a: Any, b: Any, p: str) -> None:
        if len(diffs) >= cap:
            return
        if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
            diffs.append({"path": p, "expected": _brief(a), "actual": _brief(b)})
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                if key not in a or key not in b:
                    diffs.append(
                        {"path": f"{p}.{key}", "expected": _brief(a.get(key, "<missing>")),
                         "actual": _brief(b.get(key, "<missing>"))}
                    )
                else:
                    walk(a[key], b[key], f"{p}.{key}")
        elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            if len(a) != len(b):
                diffs.append({"path": f"{p}.length", "expected": len(a), "actual": len(b)})
            for i, (ai, bi) in enumerate(zip(a, b)):
                walk(ai, bi, f"{p}[{i}]")
        else:
            if a != b:
                diffs.append({"path": p, "expected": _brief(a), "actual": _brief(b)})

    walk(expected, actual, path)
    return diffs


def _brief(value: Any, limit: int = 120) -> Any:
    text = canonical_json(value) if isinstance(value, (dict, list)) else repr(value)
    return text if len(text) <= limit else text[:limit] + "...<truncated>"


def compare_rerun_sections(first_bundle: dict[str, Any], rerun_bundle: dict[str, Any]) -> dict[str, Any]:
    """逐字段核对姿态序列、越限清单、滑步清单。"""
    section_pairs = {
        "pose_rotations_and_root": (
            {
                "rotations_deg": first_bundle["pose"]["rotations_deg"],
                "root_positions": first_bundle["pose"]["root_positions"],
                "latent_summary": first_bundle["pose"]["latent_summary"],
            },
            {
                "rotations_deg": rerun_bundle["pose"]["rotations_deg"],
                "root_positions": rerun_bundle["pose"]["root_positions"],
                "latent_summary": rerun_bundle["pose"]["latent_summary"],
            },
        ),
        "violations": (
            first_bundle.get("violations", []),
            rerun_bundle.get("violations", []),
        ),
        "slips": (
            first_bundle.get("slips", []),
            rerun_bundle.get("slips", []),
        ),
    }
    section_hashes = {
        name: {
            "first_hash": canonical_hash(first),
            "rerun_hash": canonical_hash(second),
            "identical": canonical_hash(first) == canonical_hash(second),
        }
        for name, (first, second) in section_pairs.items()
    }
    all_match = all(item["identical"] for item in section_hashes.values())
    diffs: list[dict[str, Any]] = []
    if not all_match:
        for name, (first, second) in section_pairs.items():
            if not section_hashes[name]["identical"]:
                diffs.extend(
                    deep_diff(first, second, path=f"${name}")
                )
                if len(diffs) >= 200:
                    break
    return {
        "match": all_match,
        "section_hashes": section_hashes,
        "diff_count": len(diffs),
        "diffs": diffs,
    }


def load_snapshot_or_raise(db: Any, snapshot_id: str) -> dict[str, Any]:
    snapshot = db.get_snapshot(snapshot_id)
    if snapshot is None:
        raise SnapshotNotFound(
            f"数据库中找不到快照 {snapshot_id}",
            details={"snapshot_id": snapshot_id, "db_path": str(db.path)},
        )
    return snapshot
