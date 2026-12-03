"""CSV / 样本束读取（仅用标准库 csv，数值统一转 float64）。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .generator import EDGES_FILE, MANIFEST_FILE, NODES_FILE, PHASES_FILE
from .models import Dataset, EdgeRecord, PhaseRecord


def read_node_set(data_dir: str | Path) -> list[str]:
    path = Path(data_dir) / NODES_FILE
    with path.open("r", encoding="utf-8") as fh:
        nodes = [line.strip() for line in fh if line.strip()]
    if not nodes:
        raise ValueError(f"节点集合为空: {path}")
    return nodes


def read_edges(data_dir: str | Path) -> list[EdgeRecord]:
    path = Path(data_dir) / EDGES_FILE
    edges: list[EdgeRecord] = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for orig_index, row in enumerate(reader):
            edges.append(
                EdgeRecord(
                    edge_id=(row.get("edge_id") or "").strip(),
                    src=(row.get("src") or "").strip(),
                    dst=(row.get("dst") or "").strip(),
                    weight=float((row.get("weight") or "").strip()),
                    orig_index=orig_index,
                )
            )
    if not edges:
        raise ValueError(f"边表为空: {path}")
    return edges


def read_phases(data_dir: str | Path) -> dict[str, PhaseRecord]:
    path = Path(data_dir) / PHASES_FILE
    phases: dict[str, PhaseRecord] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            edge_id = (row.get("edge_id") or "").strip()
            truth: dict[str, Any] = {
                "truth_m": row.get("truth_m") or "",
                "truth_offset": row.get("truth_offset") or "",
                "truth_k": row.get("truth_k") or "",
                "truth_note": row.get("truth_note") or "",
            }
            phases[edge_id] = PhaseRecord(
                edge_id=edge_id,
                phase=float((row.get("phase") or "").strip()),
                kind=(row.get("kind") or "unknown").strip(),
                truth=truth,
            )
    if not phases:
        raise ValueError(f"相位序列为空: {path}")
    return phases


def read_manifest(data_dir: str | Path) -> dict[str, Any]:
    path = Path(data_dir) / MANIFEST_FILE
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_dataset(data_dir: str | Path) -> Dataset:
    """读取完整样本束。"""
    data_path = Path(data_dir)
    node_ids = read_node_set(data_path)
    edges = read_edges(data_path)
    phases = read_phases(data_path)
    manifest = read_manifest(data_path)
    return Dataset(
        data_dir=str(data_path),
        node_ids=node_ids,
        edges=edges,
        phases=phases,
        manifest=manifest,
    )
