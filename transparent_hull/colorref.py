"""Loading and analytic construction of the spherical-shell color reference."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from .models import ColorReference


REFERENCE_FIELDS = [
    "thickness_m",
    "ior",
    "path_length_m",
    "transmission_r",
    "transmission_g",
    "transmission_b",
    "shell_r",
    "shell_g",
    "shell_b",
]


def analytic_shell_reference(
    thicknesses: np.ndarray | None = None,
    iors: np.ndarray | None = None,
) -> ColorReference:
    """Generate an analytic Beer-Lambert reference for a transparent shell.

    For the central ray through a spherical shell, path length equals the
    radial shell thickness (outer radius - inner radius). Refractive index
    changes the effective optical path and therefore the channel attenuation.
    """
    ts = (
        np.linspace(0.0, 0.060, 61, dtype=np.float64)
        if thicknesses is None
        else np.asarray(thicknesses, dtype=np.float64)
    )
    is_ = (
        np.linspace(1.30, 1.72, 22, dtype=np.float64)
        if iors is None
        else np.asarray(iors, dtype=np.float64)
    )
    optical = ts[:, None] * (is_[None, :] / 1.50) ** 0.65
    mu = np.array([36.0, 22.0, 13.0], dtype=np.float64)
    trans = np.exp(-optical[:, :, None] * mu[None, None, :])
    shell = 0.12 + 0.88 * trans
    return ColorReference(
        thickness_m=ts,
        ior=is_,
        transmission_rgb=trans,
        shell_rgb=shell,
        source="analytic_transparent_sphere_shell",
    )


def write_reference_csv(path: Path, ref: ColorReference) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REFERENCE_FIELDS)
        writer.writeheader()
        for ti, thickness in enumerate(ref.thickness_m):
            for ii, ior in enumerate(ref.ior):
                tr = ref.transmission_rgb[ti, ii]
                sh = ref.shell_rgb[ti, ii]
                writer.writerow(
                    {
                        "thickness_m": f"{thickness:.10f}",
                        "ior": f"{ior:.10f}",
                        "path_length_m": f"{thickness:.10f}",
                        "transmission_r": f"{tr[0]:.10f}",
                        "transmission_g": f"{tr[1]:.10f}",
                        "transmission_b": f"{tr[2]:.10f}",
                        "shell_r": f"{sh[0]:.10f}",
                        "shell_g": f"{sh[1]:.10f}",
                        "shell_b": f"{sh[2]:.10f}",
                    }
                )


def load_reference_csv(path: Path) -> ColorReference:
    rows: list[dict[str, str]] = []
    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    if not rows:
        raise ValueError(f"empty color reference: {path}")
    ts = sorted({float(r["thickness_m"]) for r in rows})
    is_ = sorted({float(r["ior"]) for r in rows})
    t_idx = {v: i for i, v in enumerate(ts)}
    i_idx = {v: i for i, v in enumerate(is_)}
    trans = np.empty((len(ts), len(is_), 3), dtype=np.float64)
    shell = np.empty_like(trans)
    for r in rows:
        ti = t_idx[float(r["thickness_m"])]
        ii = i_idx[float(r["ior"])]
        trans[ti, ii] = [
            float(r["transmission_r"]),
            float(r["transmission_g"]),
            float(r["transmission_b"]),
        ]
        shell[ti, ii] = [float(r["shell_r"]), float(r["shell_g"]), float(r["shell_b"])]
    return ColorReference(
        thickness_m=np.asarray(ts, dtype=np.float64),
        ior=np.asarray(is_, dtype=np.float64),
        transmission_rgb=trans,
        shell_rgb=shell,
        source=str(path),
    )
