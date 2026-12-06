"""可追溯片段目录与历史确认沿用。

每个片段写入 catalog/segments/<segment_id>.json 自包含记录（切分边界、特征、
相似度、判定、证据、配置版本），catalog/index.json 提供检索索引。

片段标识:
- segment_id 由 批次+配置版本+整数边界 哈希得到，同批次同配置重跑保持稳定；
- recurrence_key 由粗量化中心频率/带宽与最佳干扰参考组成，用于跨批次识别同一
  台站设备的复现片段；已人工确认的判定可按标识/复现键沿用到后续批次，
  复核清单通过 from_history / verdict_source 标注来源。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import dump_json, load_json

CATALOG_VERSION = "segment-catalog-v1.0.0"
RECUR_FREQ_TOL_MHZ = 6.0
RECUR_BW_TOL_MHZ = 6.0


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_segment_id(batch_id: str, config_version: str, seg: dict[str, Any]) -> str:
    raw = f"{batch_id}|{config_version}|{seg['t0']}|{seg['t1']}|{seg['f0']}|{seg['f1']}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12].upper()
    return f"SEG-{digest}"


def make_recurrence_key(seg: dict[str, Any]) -> str:
    values = seg["features"]["values"]
    fc_q = int(round(float(values["center_freq_mhz"]) / 4.0)) * 4
    bw_q = int(round(float(values["bandwidth_mhz"]) / 4.0)) * 4
    dominant = seg["features"].get("best_rfi_ref_id") or seg["features"].get("best_astro_ref_id") or "none"
    return f"REC|fc{fc_q}|bw{bw_q}|{dominant}"


def catalog_dir_for(repo_root: Path, catalog_dir: str | Path | None = None) -> Path:
    if catalog_dir is not None:
        p = Path(catalog_dir)
        return p if p.is_absolute() else repo_root / p
    return repo_root / "output" / "segment_catalog"


def _index_path(catalog_dir: Path) -> Path:
    return catalog_dir / "index.json"


def _record_path(catalog_dir: Path, segment_id: str) -> Path:
    return catalog_dir / "segments" / f"{segment_id}.json"


def load_index(catalog_dir: Path) -> dict[str, Any]:
    path = _index_path(catalog_dir)
    if path.exists():
        return load_json(path)
    return {"catalog_version": CATALOG_VERSION, "updated_at": None, "segments": []}


def _compact_index_entry(record: dict[str, Any]) -> dict[str, Any]:
    cls = record.get("classification", {})
    vals = record.get("features", {}).get("values", {})
    confirmation = record.get("confirmation")
    return {
        "segment_id": record["segment_id"],
        "batch_id": record["batch_id"],
        "recurrence_key": record.get("recurrence_key"),
        "label": cls.get("label"),
        "confidence": cls.get("confidence"),
        "verdict_source": cls.get("verdict_source", "rule_engine"),
        "from_history": bool(cls.get("from_history", False)),
        "inherited_from": cls.get("inherited_from"),
        "confirmed": bool(confirmation),
        "confirmed_label": confirmation.get("label") if confirmation else None,
        "confirmed_by": confirmation.get("confirmed_by") if confirmation else None,
        "confirmed_at": confirmation.get("confirmed_at") if confirmation else None,
        "center_freq_mhz": vals.get("center_freq_mhz"),
        "bandwidth_mhz": vals.get("bandwidth_mhz"),
        "config_version": record.get("config_version"),
        "written_at": record.get("written_at"),
    }


def upsert_record(catalog_dir: Path, record: dict[str, Any]) -> dict[str, Any]:
    catalog_dir.mkdir(parents=True, exist_ok=True)
    (catalog_dir / "segments").mkdir(exist_ok=True)
    record["written_at"] = utc_now_iso()
    dump_json(_record_path(catalog_dir, record["segment_id"]), record)

    index = load_index(catalog_dir)
    entries = [e for e in index.get("segments", []) if e["segment_id"] != record["segment_id"]]
    entries.append(_compact_index_entry(record))
    entries.sort(key=lambda e: (e.get("batch_id", ""), e["segment_id"]))
    index["catalog_version"] = CATALOG_VERSION
    index["updated_at"] = utc_now_iso()
    index["segments"] = entries
    dump_json(_index_path(catalog_dir), index)
    return record


def confirm_segment(
    catalog_dir: Path,
    segment_id: str,
    label: str,
    note: str = "",
    by: str = "researcher",
    confidence: float | None = None,
) -> dict[str, Any]:
    if label not in ("astro", "rfi"):
        raise ValueError("确认标签必须是 astro 或 rfi")
    path = _record_path(catalog_dir, segment_id)
    if not path.exists():
        raise FileNotFoundError(f"片段目录中不存在 {segment_id}，请先运行 analyze")
    record = load_json(path)
    confirmation = {
        "label": label,
        "label_zh": "天体信号" if label == "astro" else "射频干扰",
        "confirmed_by": by,
        "confirmed_at": utc_now_iso(),
        "note": note,
    }
    if confidence is not None:
        confirmation["confidence"] = float(confidence)
    record["confirmation"] = confirmation
    cls = record.setdefault("classification", {})
    cls["label"] = label
    cls["label_zh"] = confirmation["label_zh"]
    cls["confidence"] = float(confidence if confidence is not None else max(float(cls.get("confidence", 0.9)), 0.95))
    cls["confidence_band"] = "high"
    cls["verdict_source"] = "history_confirmed"
    cls["from_history"] = True
    cls["inherited_from"] = segment_id
    cls["history_note"] = "已由研究员在片段目录中人工确认"
    upsert_record(catalog_dir, record)
    return record


def _apply_confirmation(seg: dict[str, Any], confirmation: dict[str, Any], source_id: str) -> None:
    cls = seg["classification"]
    cls["label"] = confirmation["label"]
    cls["label_zh"] = confirmation.get("label_zh") or ("天体信号" if confirmation["label"] == "astro" else "射频干扰")
    cls["confidence"] = float(confirmation.get("confidence", 0.99))
    cls["confidence_band"] = "high" if cls["confidence"] >= 0.85 else "medium"
    cls["verdict_source"] = "history_confirmed"
    cls["from_history"] = True
    cls["inherited_from"] = source_id
    cls["history_note"] = (
        f"沿用片段 {source_id} 的人工确认结论（确认人 {confirmation.get('confirmed_by', 'unknown')}，"
        f"时间 {confirmation.get('confirmed_at', '未知')}）"
    )


def reconcile_and_store(catalog_dir: Path, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """对本次片段做历史确认沿用，然后写入片段目录。"""
    catalog_dir.mkdir(parents=True, exist_ok=True)
    index = load_index(catalog_dir)
    confirmed_by_key: dict[str, dict[str, Any]] = {}
    for entry in index.get("segments", []):
        if entry.get("confirmed") and entry.get("recurrence_key"):
            confirmed_by_key.setdefault(entry["recurrence_key"], entry)
    confirmed_entries = [e for e in index.get("segments", []) if e.get("confirmed")]

    for seg in segments:
        seg_id = seg["segment_id"]
        exact_path = _record_path(catalog_dir, seg_id)
        existing = load_json(exact_path) if exact_path.exists() else None

        if existing and existing.get("confirmation"):
            seg["confirmation"] = existing["confirmation"]
            _apply_confirmation(seg, existing["confirmation"], seg_id)
        else:
            prior = confirmed_by_key.get(seg["recurrence_key"])
            if prior is None:
                prior = _fuzzy_recurrence_match(seg, confirmed_entries)
            if prior and prior["segment_id"] != seg_id:
                prior_record = load_json(_record_path(catalog_dir, prior["segment_id"]))
                confirmation = prior_record.get("confirmation") if prior_record else None
                if confirmation:
                    _apply_confirmation(seg, confirmation, prior["segment_id"])
                    seg["history_inherited_from"] = prior["segment_id"]

        upsert_record(catalog_dir, seg)
    return segments


def _fuzzy_recurrence_match(seg: dict[str, Any], confirmed_entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """粗量化键不一致时，按中心频率/带宽容差与主导参考做最近邻复现匹配。"""
    values = seg["features"]["values"]
    fc = float(values["center_freq_mhz"])
    bw = float(values["bandwidth_mhz"])
    dominant = seg["recurrence_key"].split("|")[-1]
    best = None
    best_distance = float("inf")
    for entry in confirmed_entries:
        if not entry.get("recurrence_key", "").endswith(dominant):
            continue
        entry_fc = entry.get("center_freq_mhz")
        entry_bw = entry.get("bandwidth_mhz")
        if entry_fc is None or entry_bw is None:
            continue
        fc_diff = abs(float(entry_fc) - fc)
        bw_diff = abs(float(entry_bw) - bw)
        if fc_diff <= RECUR_FREQ_TOL_MHZ and bw_diff <= RECUR_BW_TOL_MHZ:
            distance = fc_diff + 0.5 * bw_diff
            if distance < best_distance:
                best_distance = distance
                best = entry
    return best
