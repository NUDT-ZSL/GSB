"""波形数据集装载与逐段校验。

波形文件为单通道 NPZ，字段：
    signal      一维 float 波形
    fs          采样率 Hz
    channel_id  通道编号（整数）
    record_id   记录组编号（同一测点同一工况的多通道共享）
    point_id    测点编号
    condition_code 工况代码
    t0          起始时间戳（秒）
    timestamp   可选，逐样点时间戳数组（用于单调性校验）

校验失败原因码：
    E_METADATA_INVALID        文件无法读取或元数据缺失
    E_FS_CONFLICT             采样率与工况标称值/同组不一致
    E_LENGTH_SHORT            波形长度低于最小样点数
    E_LENGTH_MISMATCH         同一记录组各通道长度不一致
    E_CHANNEL_GAP             通道编号不连续/重复
    E_TIMESTAMP_REGRESSION    时间戳非严格单调（回退或倒退）
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np


REASON_CODES: dict[str, str] = {
    "E_METADATA_INVALID": "元数据缺失或文件不可读",
    "E_FS_CONFLICT": "采样率冲突",
    "E_LENGTH_SHORT": "波形长度不足",
    "E_LENGTH_MISMATCH": "同组通道波形长度不一致",
    "E_CHANNEL_GAP": "通道编号不连续",
    "E_TIMESTAMP_REGRESSION": "时间戳回退（非单调）",
}

REQUIRED_FIELDS = ("signal", "fs", "channel_id", "record_id", "point_id", "condition_code")


def load_condition_labels(labels_path: str | Path) -> dict[str, dict[str, str]]:
    """读取工况标签 CSV：condition_code -> 行字典。"""
    path = Path(labels_path)
    labels: dict[str, dict[str, str]] = {}
    if not path.exists():
        return labels
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = (row.get("condition_code") or "").strip()
            if code:
                labels[code] = {key: (value or "").strip() for key, value in row.items()}
    return labels


def find_waveform_files(wave_dir: str | Path) -> list[Path]:
    root = Path(wave_dir)
    if not root.exists():
        return []
    return sorted(path for path in root.rglob("*.npz") if path.is_file())


def read_waveform_file(path: str | Path) -> dict[str, Any]:
    """读取单个 NPZ 波形文件，返回元数据与信号数组。"""
    path = Path(path)
    with np.load(path, allow_pickle=False) as archive:
        missing = [field for field in REQUIRED_FIELDS if field not in archive]
        if missing:
            raise ValueError(f"缺少字段 {missing}")
        signal = np.asarray(archive["signal"], dtype=np.float64)
        if signal.ndim != 1 or signal.shape[0] == 0:
            raise ValueError("signal 必须是非空一维数组")
        meta: dict[str, Any] = {
            "path": path,
            "file": str(path),
            "signal": signal,
            "n_samples": int(signal.shape[0]),
            "fs_hz": float(np.asarray(archive["fs"]).item()),
            "channel_id": int(np.asarray(archive["channel_id"]).item()),
            "record_id": str(np.asarray(archive["record_id"]).item()),
            "point_id": str(np.asarray(archive["point_id"]).item()),
            "condition_code": str(np.asarray(archive["condition_code"]).item()),
        }
        if "t0" in archive:
            meta["t0"] = float(np.asarray(archive["t0"]).item())
        if "timestamp" in archive:
            meta["timestamp"] = np.asarray(archive["timestamp"], dtype=np.float64)
        if "known_main_hz" in archive:
            raw = np.asarray(archive["known_main_hz"]).item()
            meta["known_main_hz"] = None if raw is None else float(raw)
        if "seed" in archive:
            meta["seed"] = int(np.asarray(archive["seed"]).item())
        if "source" in archive:
            meta["source"] = str(np.asarray(archive["source"]).item())
    return meta


def _relative_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def validate_dataset(wave_dir: str | Path, cfg: dict[str, Any],
                      labels: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """装载并校验整个波形目录，返回逐测点装载表与异常清单。"""
    wave_root = Path(wave_dir)
    if labels is None:
        from .config import resolve_path

        labels = load_condition_labels(resolve_path(cfg, "labels"))

    validation_cfg = cfg["validation"]
    expected_fs = float(validation_cfg["expected_fs_hz"])
    fs_tol = float(validation_cfg["fs_tolerance_hz"])
    min_samples = int(validation_cfg["min_samples"])
    min_duration = float(validation_cfg["min_duration_s"])

    rows: list[dict[str, Any]] = []
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    for path in find_waveform_files(wave_root):
        row: dict[str, Any] = {
            "file": _relative_path(path, Path(cfg["_root"])) if "_root" in cfg else str(path),
            "file_name": path.name,
            "point_id": "",
            "point_name": "",
            "condition_code": "",
            "condition_name": "",
            "record_id": "",
            "channel_id": None,
            "fs_hz": None,
            "n_samples": 0,
            "duration_s": None,
            "t_start": None,
            "t_end": None,
            "status": "REJECTED",
            "reason_codes": [],
            "reason_detail": [],
        }
        try:
            meta = read_waveform_file(path)
        except Exception as exc:  # 文件级元数据损坏
            row["reason_codes"] = ["E_METADATA_INVALID"]
            row["reason_detail"] = [f"读取失败: {exc}"]
            rows.append(row)
            continue

        condition_code = meta["condition_code"]
        label = labels.get(condition_code, {})
        condition_name = label.get("condition_name", condition_code)
        point_name = ""
        for point in cfg.get("generation", {}).get("points", []):
            if point["point_id"] == meta["point_id"]:
                point_name = point.get("point_name", "")
                break

        row.update({
            "file": meta["file"] if Path(meta["file"]).is_absolute() else _relative_path(path, Path(cfg["_root"])) if "_root" in cfg else meta["file"],
            "point_id": meta["point_id"],
            "point_name": point_name,
            "condition_code": condition_code,
            "condition_name": condition_name,
            "record_id": meta["record_id"],
            "channel_id": meta["channel_id"],
            "fs_hz": meta["fs_hz"],
            "n_samples": meta["n_samples"],
            "duration_s": meta["n_samples"] / meta["fs_hz"] if meta["fs_hz"] > 0 else None,
            "t_start": meta.get("t0"),
            "t_end": meta.get("t0", 0.0) + meta["n_samples"] / meta["fs_hz"] if "t0" in meta else None,
        })
        row["_meta"] = meta

        codes: list[str] = []
        details: list[str] = []

        nominal_fs = float(label.get("nominal_fs_hz") or expected_fs) if label.get("nominal_fs_hz") else expected_fs
        if abs(meta["fs_hz"] - nominal_fs) > fs_tol:
            codes.append("E_FS_CONFLICT")
            details.append(f"文件采样率 {meta['fs_hz']:g} Hz 与工况标称 {nominal_fs:g} Hz 偏差超过 {fs_tol:g} Hz")

        duration = row["duration_s"] or 0.0
        if meta["n_samples"] < min_samples or duration < min_duration:
            codes.append("E_LENGTH_SHORT")
            details.append(f"长度 {meta['n_samples']} 样点 / {duration:.4f} s，低于最小 {min_samples} 样点 / {min_duration:g} s")

        timestamp = meta.get("timestamp")
        if timestamp is not None:
            if timestamp.shape[0] != meta["n_samples"]:
                codes.append("E_METADATA_INVALID")
                details.append("时间戳长度与波形长度不一致")
            elif bool(np.any(np.diff(timestamp) <= 0.0)):
                codes.append("E_TIMESTAMP_REGRESSION")
                first_bad = int(np.argmax(np.diff(timestamp) <= 0.0))
                details.append(f"时间戳在第 {first_bad}->{first_bad + 1} 点非严格递增（回退/重复）")

        row["reason_codes"] = codes
        row["reason_detail"] = details
        groups.setdefault((meta["point_id"], condition_code, meta["record_id"]), []).append(row)
        rows.append(row)

    # 记录组级校验：通道连续性、组内长度/采样率一致性
    for (point_id, condition_code, record_id), group_rows in groups.items():
        channel_ids = sorted(int(row["channel_id"]) for row in group_rows if row["channel_id"] is not None)
        unique_channels = sorted(set(channel_ids))
        channel_gap = channel_ids != list(range(len(channel_ids))) or len(unique_channels) != len(channel_ids)
        if cfg["validation"].get("require_channel_continuity", True) and channel_gap:
            for row in group_rows:
                if "E_CHANNEL_GAP" not in row["reason_codes"]:
                    row["reason_codes"].append("E_CHANNEL_GAP")
                row["reason_detail"].append(
                    f"记录组 {record_id} 通道编号 {channel_ids} 不构成从 0 开始的连续编号"
                )

        lengths = {int(row["n_samples"]) for row in group_rows}
        if len(lengths) > 1:
            for row in group_rows:
                if "E_LENGTH_MISMATCH" not in row["reason_codes"]:
                    row["reason_codes"].append("E_LENGTH_MISMATCH")
                row["reason_detail"].append(f"记录组 {record_id} 各通道长度不一致: {sorted(lengths)}")

        fs_values = {round(float(row["fs_hz"]), 6) for row in group_rows if row["fs_hz"]}
        if len(fs_values) > 1:
            for row in group_rows:
                if "E_FS_CONFLICT" not in row["reason_codes"]:
                    row["reason_codes"].append("E_FS_CONFLICT")
                row["reason_detail"].append(f"记录组 {record_id} 组内采样率不一致: {sorted(fs_values)}")

    for row in rows:
        row["status"] = "OK" if not row["reason_codes"] else "REJECTED"
        row["reason_text"] = "；".join(REASON_CODES.get(code, code) for code in row["reason_codes"])

    anomalies = [row for row in rows if row["status"] == "REJECTED"]
    point_load = build_point_load_table(rows)

    return {
        "wave_dir": str(wave_root),
        "total_files": len(rows),
        "ok_files": sum(1 for row in rows if row["status"] == "OK"),
        "rejected_files": len(anomalies),
        "rows": rows,
        "anomalies": anomalies,
        "point_load_table": point_load,
        "reason_code_legend": REASON_CODES,
    }


def build_point_load_table(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按测点聚合的逐测点装载表。"""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row["point_id"] or "(未知测点)"
        entry = grouped.setdefault(key, {
            "point_id": key,
            "point_name": row.get("point_name", ""),
            "files": 0,
            "ok_files": 0,
            "rejected_files": 0,
            "conditions": sorted({row["condition_code"] for row in rows if row["point_id"] == key and row["condition_code"]}),
            "channels": sorted({int(row["channel_id"]) for row in rows if row["point_id"] == key and row["channel_id"] is not None}),
            "reason_codes": [],
        })
        entry["files"] += 1
        if row["status"] == "OK":
            entry["ok_files"] += 1
        else:
            entry["rejected_files"] += 1
            for code in row["reason_codes"]:
                if code not in entry["reason_codes"]:
                    entry["reason_codes"].append(code)
    return [grouped[key] for key in sorted(grouped)]


def serializable_loading(loading: dict[str, Any]) -> dict[str, Any]:
    """去除内存信号元数据，得到可 JSON 持久化的装载结果。"""
    rows = []
    for row in loading["rows"]:
        clean = {key: value for key, value in row.items() if not key.startswith("_")}
        rows.append(clean)
    anomalies = []
    for row in loading["anomalies"]:
        anomalies.append({key: value for key, value in row.items() if not key.startswith("_")})
    return {
        "wave_dir": loading["wave_dir"],
        "total_files": loading["total_files"],
        "ok_files": loading["ok_files"],
        "rejected_files": loading["rejected_files"],
        "reason_code_legend": loading["reason_code_legend"],
        "point_load_table": loading["point_load_table"],
        "rows": rows,
        "anomalies": anomalies,
    }
