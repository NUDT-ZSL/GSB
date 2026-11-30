"""清单读取、类别表解析与整批嵌入提取（条目级容错）。"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field

import numpy as np

from . import features


@dataclass
class EntryError:
    """可定位到清单条目的错误说明。"""

    manifest: str
    row: int
    path: str
    reason: str

    def as_dict(self) -> dict:
        return {
            "manifest": self.manifest,
            "row": self.row,
            "path": self.path,
            "reason": self.reason,
        }


@dataclass
class LoadResult:
    paths: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    embeddings: list[np.ndarray] = field(default_factory=list)
    errors: list[EntryError] = field(default_factory=list)

    def matrix(self) -> np.ndarray:
        if not self.embeddings:
            return np.empty((0, features.EMBED_DIM), dtype=np.float64)
        return np.vstack(self.embeddings)


def read_classes(path: str) -> list[str]:
    """读取类别表，每行一个类别名，'#' 开头为注释，空行忽略。"""
    classes: list[str] = []
    with open(path, "r", encoding="utf-8", newline="") as handle:
        for line in handle:
            name = line.strip()
            if not name or name.startswith("#"):
                continue
            classes.append(name)
    if not classes:
        raise ValueError(f"类别表为空: {path}")
    if len(set(classes)) != len(classes):
        raise ValueError(f"类别表存在重复类别: {path}")
    return classes


def _read_rows(path: str) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    labels: list[str] = []
    with open(path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        start = 1
        if header is not None:
            normalized = [cell.strip().lower() for cell in header]
            if normalized[:2] != ["path", "label"]:
                # 无表头：首行即数据
                if header:
                    paths.append(header[0].strip())
                    labels.append(header[1].strip() if len(header) > 1 else "")
            start = 2
        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            paths.append(raw[0].strip())
            labels.append(raw[1].strip() if len(raw) > 1 else "")
    return paths, labels


def load_manifest(
    manifest_path: str,
    *,
    require_label: bool,
    known_classes: list[str] | None,
    base_dir: str,
) -> LoadResult:
    """读取一份清单并逐条提取嵌入。

    任何单条错误（空路径、重复路径、文件缺失、标签缺失/未登记、
    特征提取失败）都记录为 EntryError，不中断整批处理。
    """
    result = LoadResult()
    seen: set[str] = set()
    rows, labels = _read_rows(manifest_path)
    manifest_name = os.path.basename(manifest_path)
    class_set = set(known_classes or [])

    for offset, (rel_path, label) in enumerate(zip(rows, labels)):
        row_no = offset + 2  # 含表头的 1 基行号（无表头时为数据行号+1，仍可定位）
        if not rel_path:
            result.errors.append(
                EntryError(manifest_name, row_no, rel_path, "路径为空")
            )
            continue
        if rel_path in seen:
            result.errors.append(
                EntryError(
                    manifest_name, row_no, rel_path, "重复路径，该条目已跳过"
                )
            )
            continue
        if require_label:
            if not label:
                result.errors.append(
                    EntryError(
                        manifest_name, row_no, rel_path, "缺少类别标签"
                    )
                )
                continue
            if known_classes is not None and label not in class_set:
                result.errors.append(
                    EntryError(
                        manifest_name,
                        row_no,
                        rel_path,
                        f"标签 '{label}' 未在类别表中登记",
                    )
                )
                continue
        image_path = rel_path if os.path.isabs(rel_path) else os.path.join(
            base_dir, rel_path
        )
        if not os.path.isfile(image_path):
            result.errors.append(
                EntryError(
                    manifest_name, row_no, rel_path, "引用的图像文件缺失"
                )
            )
            continue
        try:
            embedding = features.extract(image_path)
        except features.FeatureError as exc:
            result.errors.append(
                EntryError(manifest_name, row_no, rel_path, f"特征提取失败: {exc}")
            )
            continue
        seen.add(rel_path)
        result.paths.append(rel_path)
        result.labels.append(label)
        result.embeddings.append(embedding.astype(np.float64))
    return result
