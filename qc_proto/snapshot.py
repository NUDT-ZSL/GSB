"""带版本号的快照导出/加载，含维度与标注集指纹核对。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np

from . import features
from .model import Prototype, ScaleStats

SNAPSHOT_SCHEMA_VERSION = "1.0.0"


class SnapshotError(Exception):
    """快照版本、维度或指纹核对失败。"""


@dataclass
class Snapshot:
    schema_version: str
    extractor_id: str
    embedding_dim: int
    labeled_fingerprint: str
    classes: list[str]
    good_label: str | None
    scale_median: list[float]
    scale_mad: list[float]
    prototypes: list[dict]
    temperature: float
    temperature_fallback: bool
    calibration_note: str
    threshold: float
    cost_params: dict

    def scale_stats(self) -> ScaleStats:
        return ScaleStats(
            median=np.asarray(self.scale_median, dtype=np.float64),
            mad=np.asarray(self.scale_mad, dtype=np.float64),
        )

    def prototype_objects(self) -> list[Prototype]:
        return [
            Prototype(
                label=item["label"],
                vector=np.asarray(item["vector"], dtype=np.float64),
                dispersion=float(item["dispersion"]),
                sample_count=int(item["sample_count"]),
            )
            for item in self.prototypes
        ]


def compute_labeled_fingerprint(
    paths: list[str], labels: list[str], embeddings: np.ndarray
) -> str:
    """标注集指纹：规范化条目（路径、标签、确定性嵌入）与提取器标识的哈希。"""
    if len(paths) != len(labels) or embeddings.shape[0] != len(paths):
        raise ValueError("指纹输入长度不一致")
    order = sorted(range(len(paths)), key=lambda idx: (paths[idx], labels[idx]))
    digest = hashlib.sha256()
    digest.update(features.EXTRACTOR_ID.encode("utf-8"))
    for idx in order:
        row = np.asarray(embeddings[idx], dtype=np.int64)
        digest.update(
            json.dumps(
                [paths[idx], labels[idx], row.tolist()],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
    return digest.hexdigest()


def build_snapshot(
    *,
    labeled_fingerprint: str,
    classes: list[str],
    good_label: str | None,
    stats: ScaleStats,
    prototypes: list[Prototype],
    temperature: float,
    temperature_fallback: bool,
    calibration_note: str,
    threshold: float,
    cost_params: dict,
) -> Snapshot:
    return Snapshot(
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        extractor_id=features.EXTRACTOR_ID,
        embedding_dim=features.EMBED_DIM,
        labeled_fingerprint=labeled_fingerprint,
        classes=list(classes),
        good_label=good_label,
        scale_median=stats.median.tolist(),
        scale_mad=stats.mad.tolist(),
        prototypes=[
            {
                "label": item.label,
                "vector": item.vector.tolist(),
                "dispersion": float(item.dispersion),
                "sample_count": item.sample_count,
                "single_sample": item.single_sample,
            }
            for item in prototypes
        ],
        temperature=float(temperature),
        temperature_fallback=bool(temperature_fallback),
        calibration_note=calibration_note,
        threshold=float(threshold),
        cost_params=dict(cost_params),
    )


def save_snapshot(snapshot: Snapshot, path: str) -> None:
    payload = {
        "schema_version": snapshot.schema_version,
        "extractor_id": snapshot.extractor_id,
        "embedding_dim": snapshot.embedding_dim,
        "labeled_fingerprint": snapshot.labeled_fingerprint,
        "classes": snapshot.classes,
        "good_label": snapshot.good_label,
        "scale_median": snapshot.scale_median,
        "scale_mad": snapshot.scale_mad,
        "prototypes": snapshot.prototypes,
        "temperature": snapshot.temperature,
        "temperature_fallback": snapshot.temperature_fallback,
        "calibration_note": snapshot.calibration_note,
        "threshold": snapshot.threshold,
        "cost_params": snapshot.cost_params,
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def load_snapshot(path: str, expected_fingerprint: str) -> Snapshot:
    """加载快照并逐项核对版本、维度与标注集指纹，任一不符即拒绝加载。"""
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if payload.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise SnapshotError(
            f"快照版本不兼容: {payload.get('schema_version')} != "
            f"{SNAPSHOT_SCHEMA_VERSION}"
        )
    if payload.get("extractor_id") != features.EXTRACTOR_ID:
        raise SnapshotError(
            f"提取器标识不一致: {payload.get('extractor_id')} != "
            f"{features.EXTRACTOR_ID}"
        )
    dim = payload.get("embedding_dim")
    if dim != features.EMBED_DIM:
        raise SnapshotError(f"嵌入维度不一致: {dim} != {features.EMBED_DIM}")
    if payload.get("labeled_fingerprint") != expected_fingerprint:
        raise SnapshotError(
            "标注集指纹不一致，拒绝沿用旧原型；请使用当前标注集重新训练"
        )

    median = payload.get("scale_median")
    mad = payload.get("scale_mad")
    if not isinstance(median, list) or len(median) != dim:
        raise SnapshotError("scale_median 维度核对失败")
    if not isinstance(mad, list) or len(mad) != dim:
        raise SnapshotError("scale_mad 维度核对失败")

    prototype_labels: list[str] = []
    for index, item in enumerate(payload.get("prototypes", [])):
        vector = item.get("vector")
        if not isinstance(vector, list) or len(vector) != dim:
            raise SnapshotError(f"第 {index} 个原型向量维度核对失败")
        if item.get("label") in prototype_labels:
            raise SnapshotError(f"第 {index} 个原型类别重复")
        prototype_labels.append(item.get("label"))

    missing = set(payload.get("classes", [])) - set(prototype_labels)
    if missing:
        raise SnapshotError(f"快照缺少类别原型: {sorted(missing)}")

    return Snapshot(
        schema_version=payload["schema_version"],
        extractor_id=payload["extractor_id"],
        embedding_dim=dim,
        labeled_fingerprint=payload["labeled_fingerprint"],
        classes=list(payload["classes"]),
        good_label=payload.get("good_label"),
        scale_median=list(median),
        scale_mad=list(mad),
        prototypes=list(payload["prototypes"]),
        temperature=float(payload["temperature"]),
        temperature_fallback=bool(payload["temperature_fallback"]),
        calibration_note=str(payload.get("calibration_note", "")),
        threshold=float(payload["threshold"]),
        cost_params=dict(payload.get("cost_params", {})),
    )
