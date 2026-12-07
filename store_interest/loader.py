"""样本装载与数据质量校验（业务要求 1、8 的预检部分）。

装载原则：单条记录问题只产生带标识的 LoadError，不中断整体装载；
无法参与计算的坏记录不进入活动目录，但错误条目全部留痕。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .codes import (
    Diagnostic,
    EXIT_POSITION_CAPACITY_ZERO,
    EXIT_SESSION_NO_EVENTS,
)
from .models import Dataset, LoadError, Position, Product, SessionEvent, SessionMeta

REQUIRED_FILES = ["products.json", "positions.json", "events.json"]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _records(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict) and isinstance(payload.get(key), list):
        return [r for r in payload[key] if isinstance(r, dict)]
    return []


def load_dataset(data_dir: str | Path, expected_dim: int = 24) -> Dataset:
    directory = Path(data_dir)
    missing = [name for name in REQUIRED_FILES if not (directory / name).exists()]
    if missing:
        from .codes import DataNotFoundError

        raise DataNotFoundError(f"样本目录 {directory} 缺少文件: {', '.join(missing)}")

    errors: list[LoadError] = []

    # ---------- 陈列位规则（先装载，供商品引用校验） ----------
    position_payload = _read_json(directory / "positions.json")
    positions: dict[str, Position] = {}
    for raw in _records(position_payload, "positions"):
        pid = str(raw.get("position_id", "")).strip()
        if not pid:
            errors.append(
                LoadError("W3006_POSITION_BAD_CAPACITY", "position", "<missing-id>",
                          "陈列位记录缺少 position_id", raw)
            )
            continue
        if pid in positions:
            errors.append(
                LoadError(
                    "W3002_POSITION_DUPLICATE_REGISTRATION",
                    "position",
                    pid,
                    "同一陈列位在几何规则表中重复登记，保留首次登记记录",
                    raw,
                )
            )
            continue
        try:
            capacity = int(raw.get("capacity_max", 0))
        except (TypeError, ValueError):
            errors.append(
                LoadError("W3006_POSITION_BAD_CAPACITY", "position", pid,
                          f"容量上限非法: {raw.get('capacity_max')!r}", raw)
            )
            capacity = 0
        if capacity < 0:
            errors.append(
                LoadError("W3006_POSITION_BAD_CAPACITY", "position", pid,
                          f"容量上限为负: {capacity}", raw)
            )
        adjacent = [str(x) for x in raw.get("adjacent_categories", []) if x]
        left = raw.get("left_category")
        right = raw.get("right_category")
        positions[pid] = Position(
            position_id=pid,
            primary_category=str(raw.get("primary_category", "")),
            zone_topic=str(raw.get("zone_topic", "")),
            layer_height_cm=float(raw.get("layer_height_cm", 0.0)),
            eye_height_cm=float(raw.get("eye_height_cm", 0.0)),
            left_category=str(left) if left else None,
            right_category=str(right) if right else None,
            adjacent_categories=adjacent,
            capacity_max=capacity,
        )

    # ---------- 商品识别记录 ----------
    product_payload = _read_json(directory / "products.json")
    products: dict[str, Product] = {}
    for raw in _records(product_payload, "products"):
        pid = str(raw.get("product_id", "")).strip()
        if not pid:
            errors.append(LoadError("W3003_PRODUCT_DUPLICATE_ID", "product", "<missing-id>",
                                    "商品记录缺少 product_id", raw))
            continue
        if pid in products:
            errors.append(
                LoadError(
                    "W3003_PRODUCT_DUPLICATE_ID",
                    "product",
                    pid,
                    "商品标识重复登记，保留首次识别记录",
                    raw,
                )
            )
            continue
        pos_id = str(raw.get("position_id", "")).strip()
        if pos_id not in positions:
            errors.append(
                LoadError(
                    "W3001_PRODUCT_UNKNOWN_POSITION",
                    "product",
                    pid,
                    f"商品引用不存在的陈列位: {pos_id}",
                    raw,
                )
            )
            continue  # 坏引用商品不进入活动目录
        vec_raw = raw.get("image_feature")
        try:
            vec = np.asarray(vec_raw, dtype=float)
        except (TypeError, ValueError):
            errors.append(LoadError("W3007_PRODUCT_BAD_FEATURE", "product", pid,
                                    "图像特征向量无法解析", raw))
            continue
        if vec.ndim != 1 or vec.size == 0:
            errors.append(LoadError("W3007_PRODUCT_BAD_FEATURE", "product", pid,
                                    "图像特征向量必须为非空一维向量", raw))
            continue
        if vec.size != expected_dim:
            errors.append(
                LoadError(
                    "W3007_PRODUCT_BAD_FEATURE",
                    "product",
                    pid,
                    f"特征维度 {vec.size} 与配置 {expected_dim} 不一致，按零填充/截断对齐",
                    raw,
                )
            )
            padded = np.zeros(expected_dim, dtype=float)
            take = min(expected_dim, vec.size)
            padded[:take] = vec[:take]
            vec = padded
        norm = float(np.linalg.norm(vec))
        if norm <= 0:
            errors.append(LoadError("W3007_PRODUCT_BAD_FEATURE", "product", pid,
                                    "图像特征向量为零向量", raw))
            continue
        vec = vec / norm
        tags = [str(t) for t in raw.get("topic_tags", []) if t]
        if not tags:
            category = str(raw.get("category", "未知品类"))
            tags = [f"T_CAT::{category}"]
        products[pid] = Product(
            product_id=pid,
            name=str(raw.get("name", pid)),
            category=str(raw.get("category", "")),
            topic_tags=tags,
            feature=vec,
            position_id=pos_id,
        )

    # ---------- 会话元数据 ----------
    session_meta: dict[str, SessionMeta] = {}
    sessions_path = directory / "sessions.json"
    if sessions_path.exists():
        for raw in _records(_read_json(sessions_path), "sessions"):
            sid = str(raw.get("session_id", "")).strip()
            if sid:
                session_meta[sid] = SessionMeta(
                    session_id=sid,
                    designer=str(raw.get("designer", "")),
                    start_time=str(raw.get("start_time", "")),
                )

    # ---------- 事件流 ----------
    event_payload = _read_json(directory / "events.json")
    events_by_session: dict[str, list[SessionEvent]] = {}
    for raw in _records(event_payload, "events"):
        sid = str(raw.get("session_id", "")).strip()
        eid = str(raw.get("event_id", "")).strip() or f"EV-{sid}-{raw.get('seq')}"
        pid = str(raw.get("product_id", "")).strip()
        if not sid:
            errors.append(LoadError("W3004_EVENT_UNKNOWN_PRODUCT", "event", eid,
                                    "事件缺少 session_id", raw))
            continue
        if pid not in products:
            errors.append(
                LoadError("W3004_EVENT_UNKNOWN_PRODUCT", "event", eid,
                          f"事件 {eid} 引用不存在/未装载商品: {pid}", raw)
            )
            continue
        try:
            dwell = float(raw.get("dwell_seconds", 0.0))
            seq = int(raw.get("seq", 0))
        except (TypeError, ValueError):
            errors.append(LoadError("W3005_EVENT_INVALID_DWELL", "event", eid,
                                    "事件序号或停留时长非法", raw))
            continue
        if seq <= 0 or dwell <= 0:
            errors.append(
                LoadError("W3005_EVENT_INVALID_DWELL", "event", eid,
                          f"事件序号/停留非法: seq={seq}, dwell={dwell}", raw)
            )
            continue
        event = SessionEvent(
            event_id=eid,
            session_id=sid,
            seq=seq,
            product_id=pid,
            event_type=str(raw.get("event_type", "view")),
            timestamp=str(raw.get("timestamp", "")),
            dwell_seconds=dwell,
        )
        events_by_session.setdefault(sid, []).append(event)

    ground_truth: dict[str, Any] = {}
    gt_path = directory / "ground_truth.json"
    if gt_path.exists():
        ground_truth = _read_json(gt_path)
    manifest: dict[str, Any] = {}
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        manifest = _read_json(manifest_path)

    return Dataset(
        data_dir=str(directory),
        products=products,
        positions=positions,
        events_by_session=events_by_session,
        session_meta=session_meta,
        errors=errors,
        ground_truth=ground_truth,
        manifest=manifest,
    )


def preflight_diagnostics(dataset: Dataset) -> list[Diagnostic]:
    """业务要求 8 的致命预检：空会话 / 容量为零。"""
    diagnostics: list[Diagnostic] = []
    for sid in dataset.session_ids:
        events = dataset.events_by_session.get(sid, [])
        if not events:
            meta = dataset.session_meta.get(sid)
            who = meta.designer if meta and meta.designer else "未知设计师"
            diagnostics.append(
                Diagnostic(
                    code="E1001_SESSION_NO_EVENTS",
                    exit_code=EXIT_SESSION_NO_EVENTS,
                    message=f"会话 {sid}（{who}）没有任何事件，无法计算兴趣与推荐",
                    record_id=sid,
                )
            )
    for pid, pos in dataset.positions.items():
        if pos.capacity_max == 0:
            diagnostics.append(
                Diagnostic(
                    code="E1002_POSITION_CAPACITY_ZERO",
                    exit_code=EXIT_POSITION_CAPACITY_ZERO,
                    message=(
                        f"陈列位 {pid}（{pos.zone_topic}/{pos.primary_category}，"
                        f"层高 {pos.layer_height_cm}cm）容量上限为 0，无法承载陈列/补货"
                    ),
                    record_id=pid,
                )
            )
    return diagnostics


def build_category_topic_map(dataset: Dataset) -> dict[str, str]:
    """品类 -> 主题标识 映射（用于冲突策略中主题级配对展开）。"""
    mapping: dict[str, str] = {}
    for product in dataset.products.values():
        mapping.setdefault(product.category, product.primary_topic)
    for pos in dataset.positions.values():
        if pos.primary_category:
            mapping.setdefault(pos.primary_category, pos.zone_topic)
        for adj in pos.adjacent_categories:
            mapping.setdefault(adj, pos.zone_topic)
    return mapping
