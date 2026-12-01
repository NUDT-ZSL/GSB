"""空间强度特征构建。

对每片晶圆按等角扇区与径向环带划分网格，统计每个扇区-环带单元内的
缺陷密度，并叠加缺陷类型的分类型计数比。同时输出每个特征取值依据，
供人工/审计复核。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .generator import WaferRecord


@dataclass
class FeatureBasis:
    wafer_id: str
    n_sectors: int
    n_rings: int
    radius: float
    cell_counts: np.ndarray          # (n_rings, n_sectors) 缺陷计数
    cell_areas: np.ndarray           # (n_rings, n_sectors) 单元面积
    cell_densities: np.ndarray       # (n_rings, n_sectors) 密度 = 计数/面积
    type_names: list[str]
    type_counts: np.ndarray          # (n_types,)
    type_ratios: np.ndarray          # (n_types,) 和为 1
    feature_names: list[str]


def feature_dimension(cfg: Config) -> int:
    n_sectors = int(cfg.get("features", "n_sectors"))
    n_rings = int(cfg.get("features", "n_rings"))
    n_types = len(cfg.get("generation", "defect_types"))
    return n_sectors * n_rings + n_types


def build_feature_names(cfg: Config) -> list[str]:
    n_sectors = int(cfg.get("features", "n_sectors"))
    n_rings = int(cfg.get("features", "n_rings"))
    type_names = list(cfg.get("generation", "defect_types"))
    names: list[str] = []
    for ring in range(n_rings):
        for sector in range(n_sectors):
            names.append(f"density_r{ring}_s{sector}")
    for t in type_names:
        names.append(f"type_ratio_{t}")
    return names


def _cell_areas(radius: float, n_rings: int, n_sectors: int) -> np.ndarray:
    edges = np.linspace(0.0, radius, n_rings + 1)
    areas = np.empty((n_rings, n_sectors), dtype=float)
    for ring in range(n_rings):
        ring_area = np.pi * (edges[ring + 1] ** 2 - edges[ring] ** 2)
        areas[ring, :] = ring_area / n_sectors
    return areas


def wafer_basis(wafer: WaferRecord, n_sectors: int, n_rings: int,
                type_names: list[str]) -> FeatureBasis:
    radius = float(wafer.radius)
    coords = wafer.coordinates
    rho = np.hypot(coords[:, 0], coords[:, 1])
    theta = np.mod(np.arctan2(coords[:, 1], coords[:, 0]), 2.0 * np.pi)

    ring_idx = np.minimum((rho / radius * n_rings).astype(int), n_rings - 1)
    sector_idx = np.minimum((theta / (2.0 * np.pi) * n_sectors).astype(int), n_sectors - 1)

    counts = np.zeros((n_rings, n_sectors), dtype=float)
    for r, s in zip(ring_idx, sector_idx):
        counts[int(r), int(s)] += 1.0
    areas = _cell_areas(radius, n_rings, n_sectors)
    densities = counts / areas

    type_to_idx = {name: i for i, name in enumerate(type_names)}
    type_counts = np.zeros(len(type_names), dtype=float)
    for t in wafer.defect_types:
        type_counts[type_to_idx[t]] += 1.0
    total = type_counts.sum()
    type_ratios = type_counts / total if total > 0 else np.full(len(type_names),
                                                                1.0 / len(type_names))
    names: list[str] = []
    for ring in range(n_rings):
        for sector in range(n_sectors):
            names.append(f"density_r{ring}_s{sector}")
    names.extend(f"type_ratio_{t}" for t in type_names)
    return FeatureBasis(
        wafer_id=wafer.wafer_id,
        n_sectors=n_sectors,
        n_rings=n_rings,
        radius=radius,
        cell_counts=counts,
        cell_areas=areas,
        cell_densities=densities,
        type_names=list(type_names),
        type_counts=type_counts,
        type_ratios=type_ratios,
        feature_names=names,
    )


def build_feature_matrix(cfg: Config, wafers: list[WaferRecord]):
    """返回特征矩阵 (n_wafers, D)、特征名列表与逐片依据列表。"""
    n_sectors = int(cfg.get("features", "n_sectors"))
    n_rings = int(cfg.get("features", "n_rings"))
    type_names = list(cfg.get("generation", "defect_types"))
    dim = feature_dimension(cfg)
    matrix = np.empty((len(wafers), dim), dtype=float)
    bases: list[FeatureBasis] = []
    for i, wafer in enumerate(wafers):
        basis = wafer_basis(wafer, n_sectors, n_rings, type_names)
        density_flat = basis.cell_densities.reshape(-1)
        matrix[i, :] = np.concatenate([density_flat, basis.type_ratios])
        bases.append(basis)
    return matrix, build_feature_names(cfg), bases
