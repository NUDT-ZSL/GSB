"""固定种子晶圆样本生成器。

输出每片晶圆的缺陷坐标、缺陷类型、晶圆半径、工序编号序列，
并为每个缺陷记录真实空间模式标签（隐藏标签），全部可复现。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .rng import stream


@dataclass
class WaferRecord:
    wafer_id: str
    batch_id: str
    radius: float
    coordinates: np.ndarray          # (n_defects, 2)
    point_labels: list[str]          # 每个缺陷的真实空间模式标签
    defect_types: list[str]          # 每个缺陷的类型标记
    process_steps: list[str]         # 该晶圆经过的工序编号序列
    hidden_pattern: str              # 晶圆级隐藏主模式（过渡形态为 TRANSITION）
    transition_components: list[str] = field(default_factory=list)
    mix_weights: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "wafer_id": self.wafer_id,
            "batch_id": self.batch_id,
            "radius": self.radius,
            "hidden_pattern": self.hidden_pattern,
            "transition_components": list(self.transition_components),
            "mix_weights": list(self.mix_weights),
            "process_steps": list(self.process_steps),
            "n_defects": int(self.coordinates.shape[0]),
        }


def _sample_in_disk(rng: np.random.Generator, radius: float) -> tuple[float, float]:
    rho = radius * np.sqrt(rng.random())
    theta = 2.0 * np.pi * rng.random()
    return rho * np.cos(theta), rho * np.sin(theta)


def _random_points(rng: np.random.Generator, n: int, radius: float, params: dict) -> np.ndarray:
    pts = np.empty((n, 2))
    for i in range(n):
        pts[i] = _sample_in_disk(rng, radius)
    return pts


def _ring_points(rng: np.random.Generator, n: int, radius: float, params: dict) -> np.ndarray:
    r0 = radius * float(params["r_inner_frac"])
    r1 = radius * float(params["r_outer_frac"])
    jitter = radius * float(params["r_jitter_frac"])
    pts = np.empty((n, 2))
    for i in range(n):
        theta = 2.0 * np.pi * rng.random()
        # 在环带内取半径，再加抖动并保证不越出晶圆、不落入圆心。
        rho = rng.uniform(r0, r1) + rng.normal(0.0, jitter)
        rho = float(np.clip(rho, 1e-6, radius))
        pts[i] = (rho * np.cos(theta), rho * np.sin(theta))
    return pts


def _edge_points(rng: np.random.Generator, n: int, radius: float, params: dict) -> np.ndarray:
    inner = radius * float(params["inner_frac"])
    pts = np.empty((n, 2))
    for i in range(n):
        # 环带面积均匀采样。
        rho = np.sqrt(rng.uniform(inner ** 2, radius ** 2))
        theta = 2.0 * np.pi * rng.random()
        pts[i] = (rho * np.cos(theta), rho * np.sin(theta))
    return pts


def _cluster_points(rng: np.random.Generator, n: int, radius: float, params: dict) -> np.ndarray:
    k = int(params["n_clusters"])
    sigma = radius * float(params["cluster_sigma_frac"])
    r_min = radius * float(params["center_r_min_frac"])
    r_max = radius * float(params["center_r_max_frac"])
    centers = np.empty((k, 2))
    for c in range(k):
        theta = 2.0 * np.pi * c / k + rng.uniform(-0.2, 0.2)
        rho = rng.uniform(r_min, r_max)
        centers[c] = (rho * np.cos(theta), rho * np.sin(theta))
    pts = np.empty((n, 2))
    for i in range(n):
        c = int(rng.integers(0, k))
        while True:
            point = centers[c] + rng.normal(0.0, sigma, size=2)
            if np.hypot(point[0], point[1]) <= radius:
                pts[i] = point
                break
    return pts


_POINT_SAMPLERS = {
    "RANDOM": _random_points,
    "RING": _ring_points,
    "EDGE": _edge_points,
    "CLUSTER": _cluster_points,
}


def _draw_types(rng: np.random.Generator, labels: list[str],
                defect_types: list[str], profiles: dict[str, list[float]]) -> list[str]:
    out: list[str] = []
    for label in labels:
        idx = rng.choice(len(defect_types), p=np.asarray(profiles[label], dtype=float))
        out.append(defect_types[int(idx)])
    return out


def _draw_process_steps(rng: np.random.Generator, pattern_name: str,
                        gen_cfg: dict) -> list[str]:
    p_cfg = gen_cfg["process"]
    steps = list(p_cfg["steps"])
    lo, hi = (int(x) for x in p_cfg["steps_per_wafer"])
    count = int(rng.integers(lo, hi + 1))
    chosen = set(rng.choice(steps, size=min(count, len(steps)), replace=False).tolist())
    forced = (p_cfg["pattern_steps"] or {}).get(pattern_name)
    if forced and rng.random() < float(p_cfg["include_prob"]):
        chosen.update(forced)
    # 按工序列表的规范顺序返回，保证确定性与可读性。
    return [s for s in steps if s in chosen]


def generate_batch(cfg: Config) -> list[WaferRecord]:
    gen = cfg.get("generation")
    master_seed = int(cfg.get("master_seed"))
    batch_id = str(gen["batch_id"])
    n_wafers = int(gen["n_wafers"])
    radius = float(gen["wafer_radius"])
    patterns = list(gen["patterns"])
    pattern_names = [p["name"] for p in patterns]
    shares = np.asarray([float(p["share"]) for p in patterns], dtype=float)
    type_cfg = gen["defect_types"]
    profiles = gen["type_profiles"]
    params_by_name = {p["name"]: p.get("params", {}) for p in patterns}

    assign_rng = stream(master_seed, "pattern_assignment")
    n_transition = int(round(n_wafers * float(gen["transition"]["fraction"])))
    transition_slots = set(assign_rng.choice(n_wafers, size=n_transition, replace=False).tolist())
    mix_weights = [float(w) for w in gen["transition"]["mix_weights"]]

    wafers: list[WaferRecord] = []
    for w in range(n_wafers):
        wafer_id = f"{batch_id}-W{w:03d}"
        count_rng = stream(master_seed, "defect_count", w)
        n_defects = int(count_rng.integers(
            int(gen["defect_count"]["min"]),
            int(gen["defect_count"]["max"]) + 1,
        ))

        if w in transition_slots:
            pair_rng = stream(master_seed, "transition_pair", w)
            pair = pair_rng.choice(
                pattern_names, size=2, replace=False,
                p=shares / shares.sum(),
            ).tolist()
            split_rng = stream(master_seed, "transition_split", w)
            n_first = int(round(n_defects * mix_weights[0]))
            n_second = n_defects - n_first
            coord_parts, label_parts = [], []
            for component, n_part in zip(pair, (n_first, n_second)):
                rng = stream(master_seed, "coords", w, component)
                pts = _POINT_SAMPLERS[component](rng, n_part, radius, params_by_name[component])
                coord_parts.append(pts)
                label_parts.extend([component] * n_part)
            coordinates = np.vstack(coord_parts)
            point_labels = label_parts
            hidden_pattern = "TRANSITION"
            transition_components = list(pair)
            wafer_mix = list(mix_weights)
            primary_for_steps = pair[0]
        else:
            primary = str(assign_rng.choice(pattern_names, p=shares / shares.sum()))
            rng = stream(master_seed, "coords", w, primary)
            coordinates = _POINT_SAMPLERS[primary](
                rng, n_defects, radius, params_by_name[primary],
            )
            point_labels = [primary] * n_defects
            hidden_pattern = primary
            transition_components = []
            wafer_mix = []
            primary_for_steps = primary

        type_rng = stream(master_seed, "defect_types", w)
        defect_types = _draw_types(type_rng, point_labels, type_cfg, profiles)
        step_rng = stream(master_seed, "process_steps", w)
        process_steps = _draw_process_steps(step_rng, primary_for_steps, gen)

        wafers.append(WaferRecord(
            wafer_id=wafer_id,
            batch_id=batch_id,
            radius=radius,
            coordinates=np.asarray(coordinates, dtype=float),
            point_labels=point_labels,
            defect_types=defect_types,
            process_steps=process_steps,
            hidden_pattern=hidden_pattern,
            transition_components=transition_components,
            mix_weights=wafer_mix,
        ))
    return wafers
