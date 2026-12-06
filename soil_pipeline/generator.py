"""固定种子的确定性土壤采样台账生成器。

生成一套带已知空间簇真值的采样数据，覆盖三类情形：
1. continuous_chain 连续土链：一条蜿蜒的链式采样带，性质沿链平滑渐变，
   传统非空间聚类会把它从中间切开；其中 S009 的有机质录入值被植入
   约一个数量级的小数/单位错误（邻点约 35 g/kg，录入约 4 g/kg）。
2. isolated_anomaly 孤立异常点 S040：空间上无登记邻接、性质极端。
3. east_calcic_shift 性质系统性偏移片区：pH 整体系统性偏高（石灰性片区），
   是区分性特征筛选应找回的信号。

同时注入台账数据质量缺陷（空层位、越界坐标、缺失坐标字段、未登记端点的
非法邻接），用于装载校验。同一配置 + 同一 seed 下写出的文件字节级可复现。
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import PROPERTIES, config_sha256


@dataclass
class WorldPoint:
    sample_id: str
    x: float | None
    y: float | None
    true_cluster: int
    scenario: str
    chain_position: int = -1
    horizon: str = ""
    true_props: dict[str, float] = field(default_factory=dict)
    measured_props: dict[str, float] = field(default_factory=dict)
    flags: dict[str, int] = field(default_factory=dict)
    coord_raw: tuple[str, str] | None = None  # 原始坐标字符串（用于缺陷行）


@dataclass
class GeneratedWorld:
    seed: int
    points: list[WorldPoint]
    adjacency_rows: list[dict[str, str]]
    truth_path_note: str = ""

    def point(self, sample_id: str) -> WorldPoint:
        for point in self.points:
            if point.sample_id == sample_id:
                return point
        raise KeyError(sample_id)


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def _chain_xy(t: float) -> tuple[float, float]:
    """连续土链的蜿蜒中心线（米），t∈[0,1] 从西北坡顶到东南坡脚。"""
    x = 120.0 + 760.0 * t + 35.0 * np.sin(2.5 * np.pi * t)
    y = 760.0 - 640.0 * t + 25.0 * np.sin(2.0 * np.pi * t + 0.5)
    return float(x), float(y)


def _chain_horizon(t: float) -> str:
    if t < 0.33:
        return "Ah 0-18cm 浅棕壤质; Bs 18-52cm 淋溶淀积层; C 52-95cm 砂砾母质"
    if t < 0.66:
        return "Ah 0-22cm 暗棕壤; Bt 22-58cm 黏化层; C 58-100cm 坡积母质"
    return "Ah 0-30cm 厚腐殖质; Bg 30-68cm 锈斑潜育层; C 68-105cm 黏重母质"


def _chain_true_props(t: float) -> dict[str, float]:
    return {
        "organic_matter_gkg": 20.0 + 22.0 * t + 4.0 * np.sin(np.pi * t),
        "ph_h2o": 6.5 - 0.6 * t + 0.15 * np.sin(2.0 * np.pi * t),
        "total_nitrogen_gkg": 1.2 + 1.5 * t + 0.25 * np.sin(np.pi * t),
        "available_phosphorus_mgkg": 15.0 + 14.0 * t + 3.0 * np.sin(np.pi * t),
        "clay_pct": 16.0 + 26.0 * t,
    }


def _noisy_measurements(true_props: dict[str, float], rng: np.random.Generator,
                        noise_sd: dict[str, float]) -> dict[str, float]:
    return {
        name: float(true_props[name] + rng.normal(0.0, noise_sd[name]))
        for name in PROPERTIES
    }


def build_world(cfg: dict[str, Any]) -> GeneratedWorld:
    """按配置构建完整真值世界与台账行（纯内存、确定性）。"""
    gcfg = cfg["generator"]
    seed = int(cfg["seed"])
    rng = np.random.default_rng(seed)
    jitter = float(gcfg.get("geom_jitter_scale", 42.0))

    meas_noise = {
        "organic_matter_gkg": 0.7,
        "ph_h2o": 0.05,
        "total_nitrogen_gkg": 0.05,
        "available_phosphorus_mgkg": 1.4,
        "clay_pct": 0.7,
    }
    points: list[WorldPoint] = []

    # ---- 情形一：连续土链 S001..S017（真实簇标签 0） --------------------
    n_chain = int(gcfg["n_chain"])
    error_id = gcfg["om_decimal_error_sample"]
    error_index = int(error_id.split("S")[-1]) - 1  # S009 -> 下标 8
    for i in range(n_chain):
        sid = f"S{i + 1:03d}"
        t = i / (n_chain - 1)
        x, y = _chain_xy(t)
        true_props = {k: float(v) for k, v in _chain_true_props(t).items()}
        measured = _noisy_measurements(true_props, rng, meas_noise)
        flags = {"chain": 1}
        if sid == error_id:
            # 植入近一个数量级的有机质录入错误（真值约 35，录入约 4.0）
            measured["organic_matter_gkg"] = round(true_props["organic_matter_gkg"] / 8.75, 2)
            flags["planted_om_decimal_error"] = 1
        points.append(WorldPoint(
            sample_id=sid, x=x, y=y, true_cluster=0, scenario="continuous_chain",
            chain_position=i, horizon=_chain_horizon(t),
            true_props=true_props, measured_props=measured, flags=flags,
        ))

    # ---- 情形二：西部草甸片区 S018..S028（真实簇标签 1，高有机质） ------
    n_west = int(gcfg["n_west_meadow"])
    west_center = np.array([230.0, 170.0])
    west_base = {
        "organic_matter_gkg": (47.0, 3.5),
        "ph_h2o": (6.7, 0.16),
        "total_nitrogen_gkg": (2.8, 0.22),
        "available_phosphorus_mgkg": (30.0, 4.5),
        "clay_pct": (30.0, 3.5),
    }
    for k in range(n_west):
        sid = f"S{18 + k:03d}"
        xy = west_center + rng.normal(0.0, jitter * 0.7, size=2)
        xy = np.clip(xy, west_center - 78, west_center + 78)
        true_props = {name: float(mu + rng.normal(0.0, sd)) for name, (mu, sd) in west_base.items()}
        measured = _noisy_measurements(true_props, rng, meas_noise)
        points.append(WorldPoint(
            sample_id=sid, x=float(xy[0]), y=float(xy[1]), true_cluster=1,
            scenario="west_meadow", chain_position=-1,
            horizon="Ah 0-28cm 厚黑土层; AB 28-45cm 过渡层; Bt 45-80cm 黏化层; C 80-110cm",
            true_props=true_props, measured_props=measured,
            flags={"west_meadow": 1},
        ))

    # ---- 情形三：东部石灰性片区 S029..S039（真实簇标签 2，pH 系统性偏移）
    n_east = int(gcfg["n_east_calcic"])
    east_center = np.array([830.0, 640.0])
    east_base = {
        "organic_matter_gkg": (15.0, 2.2),
        "ph_h2o": (7.9, 0.14),
        "total_nitrogen_gkg": (1.0, 0.14),
        "available_phosphorus_mgkg": (11.0, 2.6),
        "clay_pct": (36.0, 3.2),
    }
    for k in range(n_east):
        sid = f"S{29 + k:03d}"
        xy = east_center + rng.normal(0.0, jitter * 0.7, size=2)
        xy = np.clip(xy, east_center - 78, east_center + 78)
        true_props = {name: float(mu + rng.normal(0.0, sd)) for name, (mu, sd) in east_base.items()}
        measured = _noisy_measurements(true_props, rng, meas_noise)
        points.append(WorldPoint(
            sample_id=sid, x=float(xy[0]), y=float(xy[1]), true_cluster=2,
            scenario="east_calcic_shift", chain_position=-1,
            horizon="Ah 0-15cm 浅灰腐殖质; Bk 15-45cm 钙积层; Ck 45-90cm 石灰性母质",
            true_props=true_props, measured_props=measured,
            flags={"east_calcic": 1, "systematic_ph_shift": 1},
        ))

    # ---- 孤立异常点 S040（真实簇标签 3，无登记邻接，性质极端） ----------
    iso_id = gcfg["isolated_sample"]
    iso_true = {
        "organic_matter_gkg": 94.0,
        "ph_h2o": 4.9,
        "total_nitrogen_gkg": 4.3,
        "available_phosphorus_mgkg": 58.0,
        "clay_pct": 13.0,
    }
    iso_meas = _noisy_measurements(iso_true, rng, meas_noise)
    points.append(WorldPoint(
        sample_id=iso_id, x=1060.0, y=380.0, true_cluster=3,
        scenario="isolated_anomaly", chain_position=-1,
        horizon="Ah 0-40cm 泥炭状有机质层; C 40-80cm 粗砂; 无明显淀积层",
        true_props=iso_true, measured_props=iso_meas,
        flags={"isolated_outlier": 1},
    ))

    # ---- 台账缺陷点 S041/S042/S043（不进入有效样本） -------------------
    defect_horizon_id = gcfg["defect_horizon_sample"]
    points.append(WorldPoint(
        sample_id=defect_horizon_id, x=500.0, y=520.0, true_cluster=-1,
        scenario="ledger_defect", horizon="",
        true_props={name: 25.0 for name in PROPERTIES},
        measured_props={
            "organic_matter_gkg": 26.1, "ph_h2o": 6.3, "total_nitrogen_gkg": 1.8,
            "available_phosphorus_mgkg": 20.0, "clay_pct": 28.0,
        },
        flags={"defect_empty_horizon": 1},
    ))
    defect_coord_id = gcfg["defect_coord_sample"]
    points.append(WorldPoint(
        sample_id=defect_coord_id, x=1420.5, y=420.0, true_cluster=-1,
        scenario="ledger_defect",
        horizon="Ah 0-20cm; Bt 20-55cm; C 55-90cm（坐标录入越界）",
        true_props={name: 25.0 for name in PROPERTIES},
        measured_props={
            "organic_matter_gkg": 24.6, "ph_h2o": 6.4, "total_nitrogen_gkg": 1.7,
            "available_phosphorus_mgkg": 19.0, "clay_pct": 27.0,
        },
        flags={"defect_coord_range": 1},
    ))
    defect_missing_y_id = gcfg["defect_missing_y_sample"]
    points.append(WorldPoint(
        sample_id=defect_missing_y_id, x=700.0, y=None, true_cluster=-1,
        scenario="ledger_defect", horizon="",
        true_props={name: 25.0 for name in PROPERTIES},
        measured_props={},
        flags={"defect_missing_y": 1}, coord_raw=("700.0", ""),
    ))

    # ---- 邻接关系登记行 -------------------------------------------------
    adjacency_rows: list[dict[str, str]] = []
    edge_seq = 1

    def add_edge(a: str, b: str, edge_id: str | None = None) -> None:
        nonlocal edge_seq
        adjacency_rows.append({
            "edge_id": edge_id or f"E{edge_seq:04d}",
            "sample_id_a": a,
            "sample_id_b": b,
        })
        edge_seq += 1

    # 连续土链：逐点相连的完整路径
    chain_ids = [f"S{i + 1:03d}" for i in range(n_chain)]
    for i in range(n_chain - 1):
        add_edge(chain_ids[i], chain_ids[i + 1])

    # 片区内部：每个点连接最近的 2 个邻点（无向并集），模拟已登记邻接
    id_to_point = {p.sample_id: p for p in points}
    for group_ids in ([f"S{18 + k:03d}" for k in range(n_west)],
                      [f"S{29 + k:03d}" for k in range(n_east)]):
        registered: set[tuple[str, str]] = set()
        for sid in group_ids:
            origin = id_to_point[sid]
            distances = []
            for other in group_ids:
                if other == sid:
                    continue
                op = id_to_point[other]
                d = float(np.hypot(origin.x - op.x, origin.y - op.y))
                distances.append((d, other))
            distances.sort(key=lambda item: (round(item[0], 6), item[1]))
            for _, other in distances[:2]:
                pair = tuple(sorted((sid, other)))
                if pair in registered:
                    continue
                registered.add(pair)
                add_edge(pair[0], pair[1])

    # 故意登记的非法/缺陷邻接
    for edge_id, a, b in (
        tuple(gcfg["bad_adjacency_unknown_endpoint"]),
        tuple(gcfg["bad_adjacency_blank_endpoint"]),
        tuple(gcfg["edge_invalid_endpoints"]),
    ):
        adjacency_rows.append({"edge_id": edge_id, "sample_id_a": a, "sample_id_b": b})

    return GeneratedWorld(seed=seed, points=points, adjacency_rows=adjacency_rows)


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def write_dataset(cfg: dict[str, Any], root: Path,
                  ledger_dir: Path | None = None,
                  truth_dir: Path | None = None) -> GeneratedWorld:
    """生成并写出四张台账表、真值表与生成清单。"""
    ledger_dir = ledger_dir or (root / cfg["paths"]["ledger_dir"])
    truth_dir = truth_dir or (root / cfg["paths"]["truth_dir"])
    ledger_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)

    world = build_world(cfg)
    points_by_id = {p.sample_id: p for p in world.points}

    # 坐标表
    coord_rows: list[list[Any]] = []
    for point in world.points:
        if point.coord_raw is not None:
            x_raw, y_raw = point.coord_raw
        else:
            x_raw, y_raw = _fmt(point.x, 3), _fmt(point.y, 3)
        coord_rows.append([point.sample_id, x_raw, y_raw])
    _write_csv(ledger_dir / "coordinates.csv",
               ["sample_id", "x_m", "y_m"], coord_rows)

    # 层位描述表（S041 故意为空字符串）
    horizon_rows = [[p.sample_id, p.horizon] for p in world.points
                    if p.scenario != "ledger_defect" or p.sample_id != cfg["generator"]["defect_missing_y_sample"]]
    # S043 没有层位行（模拟层位表缺录）；S041 有行但描述为空
    _write_csv(ledger_dir / "horizons.csv",
               ["sample_id", "horizon_description"], horizon_rows)

    # 实验测量表（S043 无测量行）
    measurement_header = ["sample_id"] + PROPERTIES
    measurement_rows: list[list[Any]] = []
    for point in world.points:
        if not point.measured_props:
            continue
        row = [point.sample_id]
        for name in PROPERTIES:
            digits = 2 if name in ("organic_matter_gkg", "available_phosphorus_mgkg", "clay_pct") else 3
            row.append(_fmt(point.measured_props[name], digits))
        measurement_rows.append(row)
    _write_csv(ledger_dir / "measurements.csv", measurement_header, measurement_rows)

    # 邻接关系表
    adjacency_header = ["edge_id", "sample_id_a", "sample_id_b"]
    _write_csv(ledger_dir / "adjacency.csv", adjacency_header,
               [[row["edge_id"], row["sample_id_a"], row["sample_id_b"]]
                for row in world.adjacency_rows])

    # 内嵌真值（仅供验收核对，管线不读取）
    truth_header = (
        ["sample_id", "x_m", "y_m", "true_cluster", "scenario", "chain_position"]
        + [f"true_{name}" for name in PROPERTIES]
        + [f"measured_{name}" for name in PROPERTIES]
        + ["planted_om_decimal_error", "isolated_outlier", "systematic_ph_shift"]
    )
    truth_rows: list[list[Any]] = []
    for point in world.points:
        row = [
            point.sample_id,
            _fmt(point.x, 6) if point.x is not None else "",
            _fmt(point.y, 6) if point.y is not None else "",
            point.true_cluster, point.scenario, point.chain_position,
        ]
        for name in PROPERTIES:
            value = point.true_props.get(name)
            row.append(_fmt(value, 6) if value is not None else "")
        for name in PROPERTIES:
            value = point.measured_props.get(name)
            row.append(_fmt(value, 6) if value is not None else "")
        row.extend([
            point.flags.get("planted_om_decimal_error", 0),
            point.flags.get("isolated_outlier", 0),
            point.flags.get("systematic_ph_shift", 0),
        ])
        truth_rows.append(row)
    _write_csv(truth_dir / "truth.csv", truth_header, truth_rows)

    manifest = {
        "seed": world.seed,
        "pipeline_version": cfg.get("pipeline_version", "1.0.0"),
        "config_sha256": config_sha256(cfg),
        "n_points": len(world.points),
        "n_adjacency_rows": len(world.adjacency_rows),
        "true_cluster_counts": {
            str(cluster): sum(1 for p in world.points if p.true_cluster == cluster)
            for cluster in sorted({p.true_cluster for p in world.points})
        },
        "scenario_counts": {
            scenario: sum(1 for p in world.points if p.scenario == scenario)
            for scenario in sorted({p.scenario for p in world.points})
        },
        "files": ["coordinates.csv", "horizons.csv", "measurements.csv",
                  "adjacency.csv", "truth.csv"],
    }
    (truth_dir / "generator_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return world
