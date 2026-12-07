"""领域数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class LoadError:
    """带标识的装载错误条目（不中断整体装载）。"""

    code: str
    record_type: str  # product / position / event
    record_id: str
    message: str
    raw: dict[str, Any] = field(default_factory=dict)

    def to_row(self, batch_id: str, store_id: str) -> dict[str, Any]:
        import json

        return {
            "batch_id": batch_id,
            "store_id": store_id,
            "error_code": self.code,
            "record_type": self.record_type,
            "record_id": self.record_id,
            "message": self.message,
            "raw_json": json.dumps(self.raw, ensure_ascii=False, sort_keys=True),
        }


@dataclass
class Product:
    product_id: str
    name: str
    category: str
    topic_tags: list[str]  # 第一个为主主题标签
    feature: np.ndarray  # 已 L2 归一化
    position_id: str

    @property
    def primary_topic(self) -> str:
        return self.topic_tags[0]

    def feature_list(self) -> list[float]:
        return [float(x) for x in self.feature]


@dataclass
class Position:
    position_id: str
    primary_category: str
    zone_topic: str
    layer_height_cm: float
    eye_height_cm: float
    left_category: str | None
    right_category: str | None
    adjacent_categories: list[str]
    capacity_max: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "primary_category": self.primary_category,
            "zone_topic": self.zone_topic,
            "layer_height_cm": self.layer_height_cm,
            "eye_height_cm": self.eye_height_cm,
            "left_category": self.left_category,
            "right_category": self.right_category,
            "adjacent_categories": list(self.adjacent_categories),
            "capacity_max": self.capacity_max,
        }


@dataclass
class SessionEvent:
    event_id: str
    session_id: str
    seq: int  # 会话内事件序号（1 基，按货架浏览顺序）
    product_id: str
    event_type: str  # view / click
    timestamp: str
    dwell_seconds: float


@dataclass
class SessionMeta:
    session_id: str
    designer: str
    start_time: str


@dataclass
class Dataset:
    data_dir: str
    products: dict[str, Product]
    positions: dict[str, Position]
    events_by_session: dict[str, list[SessionEvent]]
    session_meta: dict[str, SessionMeta]
    errors: list[LoadError]
    ground_truth: dict[str, Any]
    manifest: dict[str, Any]

    @property
    def session_ids(self) -> list[str]:
        """按会话元数据/事件中出现的顺序返回全部会话标识。"""
        ids: list[str] = []
        for sid in list(self.session_meta.keys()) + list(self.events_by_session.keys()):
            if sid not in ids:
                ids.append(sid)
        return ids

    def occupancy(self) -> dict[str, int]:
        """陈列位当前占用 = 识别记录中登记到该位的商品数。"""
        occ: dict[str, int] = {pid: 0 for pid in self.positions}
        for product in self.products.values():
            if product.position_id in occ:
                occ[product.position_id] += 1
        return occ
