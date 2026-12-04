"""带版本号的渲染快照：记录房间参数指纹、材质版本与各声源能量占比。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import SNAPSHOT_FORMAT, __version__, TOOL_NAME
from .errors import (
    E_SNAPSHOT_FINGERPRINT_MISMATCH,
    E_SNAPSHOT_INVALID_JSON,
    E_SNAPSHOT_NOT_FOUND,
    E_SNAPSHOT_VERSION_UNSUPPORTED,
    BusinessError,
)
from .schema import Room


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_snapshot(path: str | Path, snapshot: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def read_snapshot(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise BusinessError(E_SNAPSHOT_NOT_FOUND, f"快照文件不存在: {p}", {"path": str(p)})
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise BusinessError(E_SNAPSHOT_INVALID_JSON, f"快照不是合法 JSON: {exc}",
                             {"path": str(p)}) from exc
    if not isinstance(data, dict):
        raise BusinessError(E_SNAPSHOT_INVALID_JSON, "快照顶层必须是对象", {"path": str(p)})
    fmt = data.get("snapshot_format")
    if fmt != SNAPSHOT_FORMAT:
        raise BusinessError(
            E_SNAPSHOT_VERSION_UNSUPPORTED,
            f"快照版本/格式 {fmt!r} 不受支持（当前 {SNAPSHOT_FORMAT}），请重新渲染",
            {"snapshot_format": fmt, "supported": SNAPSHOT_FORMAT},
        )
    return data


def build_snapshot(
    *,
    seq: int,
    room: Room,
    report: dict[str, Any],
    outputs: dict[str, str],
    based_on: str | None = None,
    incremental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sources_snapshot = []
    for src in report["sources"]:
        sources_snapshot.append(
            {
                "source_id": src["source_id"],
                "name": src["name"],
                "position_cm": src["position_cm"],
                "azimuth_deg": src["azimuth_deg"],
                "elevation_deg": src["elevation_deg"],
                "ild_db_right_minus_left": src["binaural"]["ild_db_right_minus_left"],
                "itd_s": src["binaural"]["itd_s"],
                "energy_shares": src["energy_shares"],
                "stereo_wav_sha256": src.get("stereo_wav_sha256"),
                "source_artifact": src.get("stereo_wav"),
                "source_metrics": src.get("metrics_json"),
                "source_input_fingerprint": src.get("source_input_fingerprint"),
            }
        )
    return {
        "snapshot_format": SNAPSHOT_FORMAT,
        "snapshot_seq": seq,
        "snapshot_version": f"v{seq}",
        "created_at_utc": utc_now_iso(),
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "room_name": room.name,
        "room_fingerprint": room.fingerprint(),
        "material_version": room.material_version_hash(),
        "seed": room.seed,
        "sample_rate": room.sample_rate,
        "based_on_snapshot": based_on,
        "outputs": outputs,
        "global_metrics": report["global_metrics"],
        "sources": sources_snapshot,
        "incremental": incremental or {"mode": "full"},
    }


def validate_snapshot_against_room(
    snapshot: dict[str, Any], room: Room, *, strict_material: bool = True
) -> dict[str, Any]:
    """重新载入快照时校验参数指纹；不符则抛业务错误拒绝复用。"""
    expected_fp = room.fingerprint()
    actual_fp = snapshot.get("room_fingerprint")
    checks = {
        "snapshot_format": snapshot.get("snapshot_format"),
        "expected_format": SNAPSHOT_FORMAT,
        "snapshot_room_fingerprint": actual_fp,
        "current_room_fingerprint": expected_fp,
        "fingerprint_match": actual_fp == expected_fp,
        "snapshot_material_version": snapshot.get("material_version"),
        "current_material_version": room.material_version_hash(),
        "material_version_match": snapshot.get("material_version") == room.material_version_hash(),
    }
    if not checks["fingerprint_match"]:
        raise BusinessError(
            E_SNAPSHOT_FINGERPRINT_MISMATCH,
            "快照参数指纹与当前房间描述不一致，拒绝复用该快照；请基于当前房间重新渲染。",
            checks,
        )
    if strict_material and not checks["material_version_match"]:
        raise BusinessError(
            E_SNAPSHOT_FINGERPRINT_MISMATCH,
            "快照材质版本与当前材质表不一致，拒绝复用；请重新渲染或改用增量材质更新。",
            checks,
        )
    return checks
