from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

ACTION_KEYS = ("turn", "emergency_stop", "downhill")
ACTION_CN = {
    "turn": "转向",
    "emergency_stop": "急停",
    "downhill": "滑降",
}
GRADE_KEYS = ("pass", "needs_improvement")
GRADE_CN = {
    "pass": "合格",
    "needs_improvement": "需改进",
}

KERNEL_CN = {
    "linear": "线性核",
    "poly": "多项式核",
    "rbf": "RBF 核",
}

KERNEL_COMPLEXITY_RANK = {"linear": 0, "poly": 1, "rbf": 2}


@dataclass
class Config:
    seed: int = 20261207
    n_samples: int = 360
    n_features: int = 120
    action_proportions: dict[str, float] = field(
        default_factory=lambda: {"turn": 0.34, "emergency_stop": 0.33, "downhill": 0.33}
    )
    grade_proportion: float = 0.5
    n_joints: int = 8
    n_timepoints: int = 10
    n_force_features: int = 40
    cv_splits: int = 5
    knn_k: int = 5
    pca_components: int = 16
    pca_whiten: bool = False
    accuracy_tie_threshold: float = 0.02
    rbf_gamma_scales: tuple[float, ...] = (0.2, 1.0, 5.0)
    poly_degrees: tuple[int, ...] = (2, 3)
    poly_coef0: float = 1.0
    run_synthetic_checks: bool = True
    synthetic_n_samples: int = 240
    synthetic_latent_dim: int = 4
    synthetic_n_features: int = 8
    synthetic_pca_components: int = 4
    synthetic_seed_offset_linear: int = 101
    synthetic_seed_offset_nonlinear: int = 202
    fresh_replay_n: int = 12
    db_path: str = "results/biomech_kernels.db"
    artifact_dir: str = "results/artifacts"
    report_dir: str = "results/reports"

    @classmethod
    def from_json(cls, path: str | Path) -> "Config":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        kwargs = {k: v for k, v in data.items() if k in known}
        cfg = cls(**kwargs)
        cfg.normalize_dimensions()
        return cfg

    def normalize_dimensions(self) -> None:
        angle_dim = self.n_joints * self.n_timepoints
        if self.n_features < angle_dim + 8:
            self.n_force_features = max(8, self.n_features - angle_dim)
            self.n_features = angle_dim + self.n_force_features
        else:
            if self.n_force_features < 8:
                self.n_force_features = 8
            self.n_features = angle_dim + self.n_force_features
        if self.pca_components >= self.n_features:
            self.pca_components = max(2, self.n_features - 1)

    def block_dims(self) -> tuple[int, int, int]:
        angle_dim = self.n_joints * self.n_timepoints
        force_dim = self.n_force_features
        noise_dim = max(0, self.n_features - angle_dim - force_dim)
        return angle_dim, force_dim, noise_dim

    def canonical_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def config_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:10]

    def with_overrides(self, overrides: dict[str, Any]) -> "Config":
        data = asdict(self)
        data.update({k: v for k, v in overrides.items() if v is not None})
        cfg = Config.from_dict(data)
        return cfg

    def with_seed_and_n(self, seed: int, n_samples: int) -> "Config":
        return replace(self, seed=seed, n_samples=n_samples)

    def resolve_path(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else ROOT / path


def make_batch_id(config_hash: str, kind: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    kind_tag = {"biomech": "BIO", "linear_separable": "LIN", "nonlinear": "NLN"}.get(kind, "DS")
    return f"{kind_tag}-{stamp}-{config_hash}-{suffix}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
