"""Solver / analysis configuration with a stable content hash."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from . import (
    DEFAULT_VIS_THRESHOLD_LUX,
    CONFIG_SCHEMA,
)


@dataclass
class SolveConfig:
    # form-factor quadrature: GL nodes per axis on the SOURCE patch when the
    # target-patch integral is evaluated by the exact differential-to-rectangle
    # closed form.
    form_quad_order: int = 16
    form_analytic_order: int = 24
    viewpoint_quad_order: int = 16

    # transmittance path integration
    path_samples: int = 128          # composite Simpson intervals (even)
    sensitivity_counts: tuple[int, ...] = (8, 16, 32, 64, 128, 256)

    # radiosity fixed-point iteration
    radiosity_max_iter: int = 400
    radiosity_tol: float = 1e-11     # relative update residual
    radiosity_eq_tol: float = 1e-9  # equation residual gate

    # visibility / recommendations
    visibility_threshold_lux: float = DEFAULT_VIS_THRESHOLD_LUX
    recommend_safety_factor: float = 1.25
    affect_rel_tol: float = 1e-9     # below this a revision delta is "not affected"

    # acceptance tolerances
    ff_analytic_tol: float = 2e-3        # matrix entries vs closed form
    ff_canonical_tol: float = 1e-6      # high-order canonical checks
    ff_recip_rel_tol: float = 1e-2
    ff_rowsum_tol: float = 0.05
    trans_ref_tol: float = 2e-3          # Simpson vs exact bilinear integration
    trans_sens_tol: float = 2e-3
    ref_irradiance_rel_tol: float = 0.06
    incr_patch_tol: float = 1e-6
    incr_view_tol: float = 1e-7
    order_indep_tol: float = 1e-10

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["sensitivity_counts"] = list(self.sensitivity_counts)
        data["schema"] = CONFIG_SCHEMA
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SolveConfig":
        if not data:
            return cls()
        kwargs: dict[str, Any] = {}
        known = {f.name for f in cls.__dataclass_fields__.values()}
        for key, value in data.items():
            if key in known:
                kwargs[key] = tuple(value) if key == "sensitivity_counts" else value
        return cls(**kwargs)

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))

    def config_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:12]
