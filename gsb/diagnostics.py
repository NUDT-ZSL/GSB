from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .model import Batch, ParameterSpec


@dataclass
class GradientHealth:
    total_norm: float
    masked_leak_norm: float
    repeated_routes: list[int]
    absent_routes: list[int]
    missing_geometry_samples: int
    missing_material_tokens: int
    anomalies: list[dict[str, Any]]


class GradientMonitor:
    """Spike monitor with attribution by graph node and route location."""

    def __init__(
        self,
        specs: tuple[ParameterSpec, ...],
        spike_factor: float = 12.0,
        num_routes: int | None = None,
    ):
        self.specs = {spec.name: spec for spec in specs}
        self.spike_factor = spike_factor
        self.ema_sq: dict[str, float] = {}
        classifier = self.specs.get("W_cls")
        if num_routes and classifier and classifier.shape[0] % num_routes == 0:
            self.num_routes = num_routes
            self.route_width = classifier.shape[0] // num_routes
        else:
            self.num_routes = 0
            self.route_width = 0

    def scan(
        self,
        grads: Mapping[str, np.ndarray],
        batch: Batch,
        diagnostics: Mapping[str, Any],
    ) -> GradientHealth:
        route_counts = np.asarray(
            diagnostics.get("route_counts", np.zeros(1, dtype=np.int64)), dtype=np.int64
        )
        repeated = np.flatnonzero(route_counts > 1)
        absent = np.flatnonzero(route_counts == 0)
        missing_geometry = (
            int(np.asarray(batch.missing_geometry).sum())
            if batch.missing_geometry is not None
            else int(((batch.view_mask.sum(axis=2) == 0).any(axis=1)).sum())
        )
        missing_material = (
            int(np.asarray(batch.missing_material).sum())
            if batch.missing_material is not None
            else int(((batch.route_index < 0) & batch.token_mask.astype(bool)).any(axis=1).sum())
        )
        masked_leak = float(diagnostics.get("masked_leak_norm", 0.0))
        anomalies: list[dict[str, Any]] = []
        if masked_leak > 1e-9:
            anomalies.append(
                {
                    "parameter": "grad_token_u.masked_views",
                    "node": "masked_view_mean",
                    "shape": [],
                    "location": "masked",
                    "attribution_evidence": {
                        "masked_leak_norm": masked_leak,
                        "missing_geometry_samples": missing_geometry,
                    },
                    "cause": "kernel_mask_boundary_leak",
                    "gradient_norm": masked_leak,
                    "finite": bool(np.isfinite(masked_leak)),
                    "spike_limit": 1e-9,
                }
            )
        route_norms = np.asarray(diagnostics.get("route_row_grad_norms", []), dtype=np.float64)
        aggregated_norms = np.asarray(
            diagnostics.get("aggregated_row_norms", []), dtype=np.float64
        )
        for route in np.flatnonzero(~np.isfinite(route_norms)):
            anomalies.append(
                {
                    "parameter": f"route_gradient[{int(route)}]",
                    "node": "scatter_add",
                    "shape": [],
                    "location": "repeated_index" if route in set(repeated.tolist()) else "ordinary",
                    "attribution_evidence": {
                        "route": int(route),
                        "route_count": int(route_counts[route]),
                    },
                    "cause": "kernel_non_finite",
                    "gradient_norm": float(route_norms[route]),
                    "finite": False,
                    "spike_limit": 0.0,
                }
            )
        for route in absent:
            if int(route) < aggregated_norms.size and aggregated_norms[route] > 0.0:
                anomalies.append(
                    {
                        "parameter": f"aggregated_row[{int(route)}]",
                        "node": "scatter_add",
                        "shape": [],
                        "location": "ordinary",
                        "attribution_evidence": {
                            "route": int(route),
                            "route_count": 0,
                            "aggregated_row_norm": float(aggregated_norms[route]),
                        },
                        "cause": "kernel_absent_route_update",
                        "gradient_norm": float(aggregated_norms[route]),
                        "finite": True,
                        "spike_limit": 0.0,
                    }
                )
        total_sq = 0.0
        for name, grad in grads.items():
            norm = float(np.linalg.norm(grad))
            total_sq += norm * norm
            finite = bool(np.isfinite(grad).all())
            previous_sq = self.ema_sq.get(name, norm * norm)
            limit = max(1.0, np.sqrt(max(previous_sq, 0.0)) * self.spike_factor)
            triggered = (not finite) or norm > limit
            if triggered:
                spec = self.specs[name]
                location, evidence = self._attribute(
                    name, grad, repeated, absent, masked_leak, missing_material, missing_geometry
                )
                cause = self._cause(
                    finite, masked_leak, missing_material, missing_geometry, location, spec.node
                )
                anomalies.append(
                    {
                        "parameter": name,
                        "node": spec.node,
                        "shape": list(spec.shape),
                        "location": location,
                        "attribution_evidence": evidence,
                        "cause": cause,
                        "gradient_norm": norm,
                        "finite": finite,
                        "spike_limit": limit,
                    }
                )
            decay = 0.90
            self.ema_sq[name] = decay * previous_sq + (1.0 - decay) * norm * norm
        return GradientHealth(
            total_norm=float(np.sqrt(total_sq)),
            masked_leak_norm=masked_leak,
            repeated_routes=[int(v) for v in repeated],
            absent_routes=[int(v) for v in absent],
            missing_geometry_samples=missing_geometry,
            missing_material_tokens=missing_material,
            anomalies=anomalies,
        )

    def _attribute(
        self,
        name: str,
        grad: np.ndarray,
        repeated: np.ndarray,
        absent: np.ndarray,
        masked_leak: float,
        missing_material: int,
        missing_geometry: int,
    ) -> tuple[str, dict[str, Any]]:
        evidence: dict[str, Any] = {
            "masked_leak_norm": masked_leak,
            "repeated_routes": [int(v) for v in repeated],
            "absent_routes": [int(v) for v in absent],
            "missing_material_tokens": missing_material,
            "missing_geometry_samples": missing_geometry,
        }
        if masked_leak > 1e-9:
            evidence["masked_boundary"] = "non-zero gradient propagated through a masked view"
            return "masked", evidence
        if name == "W_cls" and grad.ndim == 2:
            if self.num_routes > 0:
                blocks = grad.reshape(self.num_routes, self.route_width, grad.shape[-1])
                block_norms = np.linalg.norm(blocks, axis=(1, 2))
                evidence["classifier_gradient_norm_by_route"] = block_norms.tolist()
                dominant_route = int(np.argmax(block_norms))
                evidence["dominant_route"] = dominant_route
                if repeated.size and dominant_route in set(int(v) for v in repeated):
                    evidence["location_reason"] = "dominant classifier block belongs to a repeated route"
                    return "repeated_index", evidence
                if absent.size and block_norms[absent].max(initial=0.0) > 0.0:
                    evidence["location_reason"] = "absent route block received a gradient"
                    return "ordinary", evidence
        if repeated.size and name in {"b_in", "gamma", "beta", "W_in", "b_cls"}:
            evidence["location_reason"] = "parameter receives contributions from repeated material route rows"
            return "repeated_index", evidence
        evidence["location_reason"] = "no masked leak and no repeated route dominance"
        return "ordinary", evidence

    @staticmethod
    def _cause(
        finite: bool,
        masked_leak: float,
        missing_material: int,
        missing_geometry: int,
        location: str,
        node: str,
    ) -> str:
        if not finite:
            return "kernel_non_finite"
        if masked_leak > 1e-9 or location == "masked":
            return "kernel_mask_boundary_leak"
        if missing_material and node in {"scatter_add", "classifier"}:
            return "data_missing_material_index"
        if missing_geometry and node in {"linear_broadcast", "chunk_norm_gelu"}:
            return "data_missing_geometry_view"
        return "kernel_gradient_spike"


def health_record(step: int, health: GradientHealth) -> dict[str, Any]:
    return {
        "step": int(step),
        "grad_norm": health.total_norm,
        "masked_leak_norm": health.masked_leak_norm,
        "repeated_routes": health.repeated_routes,
        "absent_routes": health.absent_routes,
        "missing_geometry_samples": health.missing_geometry_samples,
        "missing_material_tokens": health.missing_material_tokens,
        "anomaly_count": len(health.anomalies),
    }


def write_anomalies(path: str | Path, step: int, anomalies: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for item in anomalies:
            record = {"step": int(step), **item}
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
