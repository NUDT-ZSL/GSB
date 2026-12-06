from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import ACTION_KEYS, GRADE_KEYS, Config


@dataclass
class Dataset:
    kind: str
    name: str
    X: np.ndarray
    sample_ids: list[str]
    actions: np.ndarray
    grades: np.ndarray
    feature_names: list[str]
    feature_blocks: np.ndarray
    source_config: dict[str, Any]
    seed: int
    latent: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def n_samples(self) -> int:
        return self.X.shape[0]

    @property
    def n_features(self) -> int:
        return self.X.shape[1]


def allocate_counts(n_samples: int, proportions: dict[str, float], keys: tuple[str, ...]) -> dict[str, int]:
    raw = {k: n_samples * float(proportions.get(k, 1.0 / len(keys))) for k in keys}
    counts = {k: int(np.floor(v)) for k, v in raw.items()}
    remainder = n_samples - sum(counts.values())
    fractional = sorted(keys, key=lambda k: raw[k] - counts[k], reverse=True)
    for key in fractional[:remainder]:
        counts[key] += 1
    return counts


def _bump(t: np.ndarray, mu: float, sigma: float) -> np.ndarray:
    return np.exp(-0.5 * ((t - mu) / sigma) ** 2)


JOINT_NAMES = (
    "pelvis_rot",
    "hip_l",
    "hip_r",
    "knee_l",
    "knee_r",
    "ankle_l",
    "ankle_r",
    "trunk_lean",
)

JOINT_OFFSET = np.array([7.0, 13.0, 13.0, 30.0, 30.0, 11.0, 11.0, 6.0])
JOINT_GAIN = np.array([5.0, 9.0, 9.0, 24.0, 24.0, 13.0, 13.0, 9.0])
JOINT_PHASE = np.array([0.2, 0.0, 0.9, 0.4, 1.1, 0.7, 1.6, 0.1])
PAIR_ASYM = np.array([0.25, -1.0, 1.0, -0.85, 0.85, -0.6, 0.6, 0.3])


FORCE_CORE_NAMES = (
    "force_peak_vertical",
    "force_peak_braking",
    "force_peak_lateral",
    "force_loading_rate_vertical",
    "force_loading_rate_braking",
    "force_impulse_vertical",
    "force_impulse_braking",
    "force_mean_vertical",
    "force_cop_sway_path",
    "force_cop_ml_range",
    "force_cop_ap_range",
    "force_cop_velocity",
    "force_left_right_asym",
    "force_timing_peak_braking",
    "force_timing_peak_vertical",
    "force_braking_duration",
    "force_release_rate",
    "force_jerk_rms",
    "force_power_peak",
    "force_fatigue_drift",
)

FORCE_CANONICAL = {
    "turn": np.array([1.15, 0.55, 0.95, 8.0, 4.0, 0.90, 0.35, 0.85, 1.60, 1.40, 0.90, 1.20, 0.35, 0.52, 0.50, 0.35, 6.0, 2.5, 3.2, 0.20]),
    "emergency_stop": np.array([1.85, 1.35, 0.50, 22.0, 18.0, 1.25, 0.95, 0.90, 1.10, 0.80, 1.50, 1.80, 0.12, 0.45, 0.42, 0.28, 14.0, 5.5, 8.5, 0.15]),
    "downhill": np.array([1.05, 0.35, 0.45, 6.0, 2.5, 1.10, 0.25, 0.95, 2.20, 1.00, 1.30, 0.90, 0.18, 0.60, 0.55, 0.50, 5.0, 2.0, 2.8, 0.60]),
}


def _smooth_curve(rng: np.random.Generator, t: np.ndarray, scale: float) -> np.ndarray:
    c1, c2, c3 = rng.normal(0.0, scale, size=3)
    return c1 * np.sin(2.0 * np.pi * t) + c2 * np.cos(2.0 * np.pi * t) + c3 * np.sin(4.0 * np.pi * t + 0.7)


def _action_signature(action: str, t: np.ndarray, depth: float, peak_mu: float) -> np.ndarray:
    j_count = len(JOINT_NAMES)
    grid = np.zeros((j_count, len(t)))
    if action == "turn":
        weight_shift = _bump(t, 0.50, 0.22)
        for j in range(j_count):
            grid[j] = (
                0.55 * np.sin(2.0 * np.pi * t + JOINT_PHASE[j])
                + 0.95 * weight_shift * PAIR_ASYM[j]
            )
    elif action == "emergency_stop":
        dip = _bump(t, peak_mu, 0.085)
        for j in range(j_count):
            flexion_weight = 1.0 if j in (3, 4) else (0.75 if j in (1, 2, 5, 6) else 0.45)
            grid[j] = -depth * flexion_weight * dip + 0.18 * np.sin(np.pi * t + JOINT_PHASE[j] * 0.3)
    else:
        ramp_up = 1.0 / (1.0 + np.exp(-(t - 0.22) / 0.07))
        ramp_down = 1.0 / (1.0 + np.exp((t - 0.86) / 0.09))
        plateau = ramp_up * ramp_down
        for j in range(j_count):
            flexion_weight = 1.0 if j in (3, 4) else (0.8 if j in (1, 2) else 0.5)
            grid[j] = depth * flexion_weight * plateau + 0.22 * np.sin(6.0 * np.pi * t + JOINT_PHASE[j])
    return grid


def _shift_time(row: np.ndarray, t: np.ndarray, dt: float) -> np.ndarray:
    if abs(dt) < 1e-9:
        return row
    return np.interp(t, t - dt, row, left=row[0], right=row[-1])


def _generate_angle_grid(
    rng: np.random.Generator,
    action: str,
    grade: str,
    t: np.ndarray,
) -> tuple[np.ndarray, dict[str, float | str]]:
    is_good = grade == "pass"
    mode = "canonical"
    joint_dt = np.zeros(len(JOINT_NAMES))
    if is_good:
        depth = float(rng.normal(1.0, 0.05))
        peak_mu = {"turn": 0.50, "emergency_stop": 0.45, "downhill": 0.54}[action] + rng.normal(0.0, 0.015)
        smooth_scale = 0.85
        sensor_sd = 0.35
        time_dt = rng.normal(0.0, 0.012)
        extra_asym = 0.0
    else:
        depth = float(rng.normal(0.95, 0.10))
        peak_mu = {"turn": 0.50, "emergency_stop": 0.45, "downhill": 0.54}[action] + rng.normal(0.0, 0.03)
        smooth_scale = 1.9
        sensor_sd = 0.7
        time_dt = rng.normal(0.0, 0.04)
        extra_asym = rng.uniform(1.5, 3.5)
        if action == "emergency_stop":
            roll = rng.random()
            if roll < 0.34:
                mode = "shallow"
                depth = float(rng.uniform(0.35, 0.60))
                peak_mu = 0.45 + rng.normal(0.0, 0.02)
            elif roll < 0.62:
                mode = "late"
                depth = float(rng.uniform(0.85, 1.10))
                peak_mu = float(rng.uniform(0.58, 0.68))
                time_dt = peak_mu - 0.45
            elif roll < 0.87:
                mode = "desync"
                depth = float(rng.uniform(0.90, 1.12))
                peak_mu = 0.45 + rng.normal(0.0, 0.02)
                extra_asym = rng.uniform(4.0, 7.0)
                left_dt = rng.uniform(0.07, 0.15)
                right_dt = rng.uniform(0.07, 0.15)
                left_sign = float(rng.choice([-1.0, 1.0]))
                right_sign = float(rng.choice([-1.0, 1.0]))
                joint_dt[1] = left_sign * left_dt
                joint_dt[3] = left_sign * left_dt * 1.1
                joint_dt[5] = left_sign * left_dt * 0.8
                joint_dt[2] = right_sign * right_dt
                joint_dt[4] = right_sign * right_dt * 1.1
                joint_dt[6] = right_sign * right_dt * 0.8
            else:
                mode = "mild"
                depth = float(rng.uniform(0.70, 0.95))
        elif action == "turn":
            mode = "asymmetric"
            extra_asym = rng.uniform(3.0, 6.0)
        else:
            mode = "crouch_loss"
            depth = float(rng.uniform(0.45, 0.75))

    signature = _action_signature(action, t, depth, peak_mu)
    base = JOINT_OFFSET[:, None] + JOINT_GAIN[:, None] * signature
    grid = np.empty_like(base)
    for j in range(len(JOINT_NAMES)):
        row = base[j] + _smooth_curve(rng, t, smooth_scale)
        if not is_good and j in (1, 2, 3, 4, 5, 6):
            row = row + PAIR_ASYM[j] * extra_asym * (0.5 + rng.random())
        row = row + rng.normal(0.0, sensor_sd, size=len(t))
        row = _shift_time(row, t, time_dt + float(joint_dt[j]))
        grid[j] = row

    latent = {
        "motion_depth": depth,
        "peak_timing": peak_mu,
        "asymmetry": extra_asym,
        "variability": smooth_scale,
        "mode": mode,
    }
    return grid, latent


def _generate_force_features(
    rng: np.random.Generator,
    action: str,
    grade: str,
    latent: dict[str, float | str],
    plate_loading: np.ndarray,
) -> np.ndarray:
    core = FORCE_CANONICAL[action].astype(float).copy()
    is_good = grade == "pass"
    noise_scale = 0.04 if is_good else 0.09
    core = core * rng.normal(1.0, noise_scale, size=len(core))
    if not is_good:
        core[8] *= rng.uniform(1.25, 1.7)
        core[11] *= rng.uniform(1.2, 1.6)
        core[12] *= rng.uniform(1.6, 2.2)
        core[17] *= rng.uniform(1.3, 1.8)
        core[19] *= rng.uniform(1.5, 2.2)

    mode = str(latent["mode"])
    depth = float(latent["motion_depth"])
    peak_mu = float(latent["peak_timing"])
    if action == "emergency_stop" and mode == "shallow":
        factor = float(np.clip(depth / 1.0, 0.45, 0.75))
        core[1] *= factor
        core[4] *= factor
        core[6] *= factor
        core[18] *= factor
    elif action == "emergency_stop" and mode == "late":
        core[13] = peak_mu
        core[14] = float(np.clip(peak_mu - 0.03, 0.4, 0.7))
        core[16] *= rng.uniform(1.15, 1.35)
        core[15] *= rng.uniform(1.1, 1.3)
    elif action == "emergency_stop" and mode == "desync":
        core[12] *= rng.uniform(2.2, 3.2)
        core[14] += rng.uniform(0.06, 0.14)
        core[17] *= rng.uniform(1.5, 2.0)
        core[11] *= rng.uniform(1.3, 1.7)
        core[10] *= rng.uniform(1.2, 1.5)
    elif action == "turn" and mode == "asymmetric":
        core[12] *= rng.uniform(1.8, 2.6)
        core[9] *= rng.uniform(1.3, 1.7)
    elif action == "downhill" and mode == "crouch_loss":
        core[8] *= rng.uniform(1.4, 1.9)
        core[19] *= rng.uniform(1.6, 2.4)
        core[7] *= rng.uniform(0.82, 0.95)

    core = core + rng.normal(0.0, 0.02 * np.abs(core) + 0.01, size=len(core))
    plate_channels = plate_loading @ core + rng.normal(0.0, 0.05, size=plate_loading.shape[0])
    return np.concatenate([core, plate_channels])


def generate_biomech(cfg: Config, seed: int | None = None, n_samples: int | None = None) -> Dataset:
    seed = int(cfg.seed if seed is None else seed)
    n_samples = int(cfg.n_samples if n_samples is None else n_samples)
    rng = np.random.default_rng(seed)
    loading_rng = np.random.default_rng(seed + 9173)
    angle_dim, force_dim, noise_dim = cfg.block_dims()
    n_force_core = len(FORCE_CORE_NAMES)
    n_plate = force_dim - n_force_core
    if n_plate < 4:
        raise ValueError("n_force_features 至少需要 24（20 个核心测力特征 + 4 个台体通道）")
    plate_loading = loading_rng.normal(0.0, 0.35, size=(n_plate, n_force_core))

    action_counts = allocate_counts(n_samples, cfg.action_proportions, ACTION_KEYS)
    t = np.linspace(0.0, 1.0, cfg.n_timepoints)

    rows: list[np.ndarray] = []
    row_actions: list[str] = []
    row_grades: list[str] = []
    latent_depth: list[float] = []
    latent_timing: list[float] = []
    latent_asym: list[float] = []
    latent_var: list[float] = []
    latent_mode: list[str] = []

    for action in ACTION_KEYS:
        cell_total = action_counts[action]
        n_imp = int(round(cell_total * float(cfg.grade_proportion)))
        n_imp = max(1, min(cell_total - 1, n_imp)) if cell_total >= 2 else 0
        grade_plan = [("pass", cell_total - n_imp), ("needs_improvement", n_imp)]
        for grade, count in grade_plan:
            for _ in range(count):
                angle_grid, latent = _generate_angle_grid(rng, action, grade, t)
                force_vec = _generate_force_features(rng, action, grade, latent, plate_loading)
                noise_vec = rng.normal(0.0, 1.0, size=noise_dim)
                rows.append(np.concatenate([angle_grid.reshape(-1), force_vec, noise_vec]))
                row_actions.append(action)
                row_grades.append(grade)
                latent_depth.append(float(latent["motion_depth"]))
                latent_timing.append(float(latent["peak_timing"]))
                latent_asym.append(float(latent["asymmetry"]))
                latent_var.append(float(latent["variability"]))
                latent_mode.append(str(latent["mode"]))

    X = np.asarray(rows, dtype=float)
    actions = np.asarray(row_actions)
    grades = np.asarray(row_grades)
    perm = rng.permutation(X.shape[0])
    X = X[perm]
    actions = actions[perm]
    grades = grades[perm]
    ambiguity_rng = np.random.default_rng(seed + 31337)
    ambiguous_mask = ambiguity_rng.random(X.shape[0]) < 0.06
    if ambiguous_mask.any():
        col_scale = X.std(axis=0) + 1e-9
        noise = ambiguity_rng.normal(
            0.0, 0.7, size=(int(ambiguous_mask.sum()), X.shape[1])
        ) * col_scale
        X[ambiguous_mask] = X[ambiguous_mask] + noise
    latent_arrays = {
        "motion_depth": np.asarray(latent_depth)[perm],
        "peak_timing": np.asarray(latent_timing)[perm],
        "asymmetry": np.asarray(latent_asym)[perm],
        "variability": np.asarray(latent_var)[perm],
        "mode": np.asarray(latent_mode)[perm],
        "ambiguous": ambiguous_mask,
    }

    feature_names: list[str] = []
    feature_blocks: list[str] = []
    for j, joint in enumerate(JOINT_NAMES[: cfg.n_joints]):
        for ti in range(cfg.n_timepoints):
            feature_names.append(f"angle__{joint}__t{ti:02d}")
            feature_blocks.append("angle")
    for name in FORCE_CORE_NAMES:
        feature_names.append(name)
        feature_blocks.append("force")
    for k in range(n_plate):
        feature_names.append(f"force_plate_channel_{k:02d}")
        feature_blocks.append("force")
    for k in range(noise_dim):
        feature_names.append(f"noise__{k:03d}")
        feature_blocks.append("noise")

    sample_ids = [f"BIO-{i + 1:05d}" for i in range(X.shape[0])]
    source_config = {
        "dataset": "biomech_joint_force",
        "generator": "ski_biomech.generator.generate_biomech",
        "seed": seed,
        "config": json_safe(asdict_config(cfg)),
    }
    return Dataset(
        kind="biomech",
        name="滑雪动作关节角度序列+测力台特征（固定种子合成）",
        X=X,
        sample_ids=sample_ids,
        actions=actions,
        grades=grades,
        feature_names=feature_names,
        feature_blocks=np.asarray(feature_blocks),
        source_config=source_config,
        seed=seed,
        latent=latent_arrays,
    )


def asdict_config(cfg: Config) -> dict[str, Any]:
    from dataclasses import asdict

    return asdict(cfg)


def json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    return obj


def build_synthetic_dataset(
    kind: str,
    seed: int,
    n_samples: int = 240,
    n_features: int = 8,
    latent_dim: int = 4,
) -> Dataset:
    if kind not in ("linear_separable", "nonlinear"):
        raise ValueError(f"未知构造集类型: {kind}")
    rng = np.random.default_rng(seed)
    loading_rng = np.random.default_rng(seed + 4242)
    action_counts = allocate_counts(n_samples, {k: 1.0 / 3 for k in ACTION_KEYS}, ACTION_KEYS)

    action_centers = np.array(
        [
            [2.3, 0.0],
            [-1.15, 2.0],
            [-1.15, -2.0],
        ]
    )
    linear_dir = np.array([1.0, 0.55])
    linear_dir = linear_dir / np.linalg.norm(linear_dir)

    z_rows: list[np.ndarray] = []
    actions: list[str] = []
    grades: list[str] = []
    for ai, action in enumerate(ACTION_KEYS):
        cell = action_counts[action]
        n_imp = cell // 2
        for grade in (GRADE_KEYS[0], GRADE_KEYS[1]):
            count = cell - n_imp if grade == "pass" else n_imp
            for _ in range(count):
                z = np.zeros(latent_dim)
                z[2:4] = action_centers[ai] + rng.normal(0.0, 0.55, size=2)
                sign = 1.0 if grade == "pass" else -1.0
                if kind == "linear_separable":
                    z[0:2] = sign * 2.3 * linear_dir + rng.normal(0.0, 0.45, size=2)
                else:
                    radius = 0.60 if grade == "pass" else 1.80
                    theta = rng.uniform(0.0, 2.0 * np.pi)
                    r = radius + rng.normal(0.0, 0.08)
                    z[0] = r * np.cos(theta)
                    z[1] = r * np.sin(theta)
                z_rows.append(z)
                actions.append(action)
                grades.append(grade)

    Z = np.asarray(z_rows)
    perm = rng.permutation(Z.shape[0])
    Z = Z[perm]
    actions_arr = np.asarray(actions)[perm]
    grades_arr = np.asarray(grades)[perm]

    loading, _ = np.linalg.qr(loading_rng.normal(0.0, 1.0, size=(n_features, latent_dim)))
    X = Z @ loading.T + rng.normal(0.0, 0.03, size=(n_samples, n_features))
    prefix = "LIN" if kind == "linear_separable" else "NLN"
    sample_ids = [f"{prefix}-{i + 1:05d}" for i in range(n_samples)]
    feature_names = [f"syn_{prefix.lower()}__f{i:02d}" for i in range(n_features)]
    source_config = {
        "dataset": kind,
        "generator": "ski_biomech.generator.build_synthetic_dataset",
        "seed": seed,
        "n_samples": n_samples,
        "n_features": n_features,
        "latent_dim": latent_dim,
        "construction": (
            "grade=linear_hyperplane(in z0,z1); action=3_gaussian_clusters(in z2,z3)"
            if kind == "linear_separable"
            else "grade=concentric_rings(in z0,z1); action=3_gaussian_clusters(in z2,z3)"
        ),
    }
    name = "线性可分人工构造集" if kind == "linear_separable" else "强非线性同心环人工构造集"
    return Dataset(
        kind=kind,
        name=name,
        X=X,
        sample_ids=sample_ids,
        actions=actions_arr,
        grades=grades_arr,
        feature_names=feature_names,
        feature_blocks=np.asarray(["synthetic"] * n_features),
        source_config=source_config,
        seed=seed,
        latent={"Z": Z},
    )
