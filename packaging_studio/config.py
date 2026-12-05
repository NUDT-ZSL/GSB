from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "config" / "default.json"
FIXED_SEED = 20261206


@dataclass
class KernelConfig:
    seed: int = FIXED_SEED
    output_dir: Path = ROOT / "outputs"
    boundary_sigma_px: float = 22.0
    boundary_gain: float = 0.25
    protection_priority: float = 0.40
    seam_transition: int = 1
    seam_cost_gradient_weight: float = 1.0
    seam_cost_boundary_weight: float = 0.08
    seam_cost_protection_penalty: float = 1.0e6
    seam_transition_penalty: float = 0.12
    center_tolerance_px: float = 2.0
    phase_alignment_px: float = 2.0
    phase_excess_ratio: float = 0.08
    key_offset_tolerance_px: float = 12.0
    phase_residual_max: float = 0.45
    array_atol: float = 0.0
    gui_window: tuple[int, int] = (1680, 980)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path | None = None, seed: int | None = None) -> "KernelConfig":
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        data = json.loads(config_path.read_text(encoding="utf-8"))
        kernel = data.get("kernel", {})
        tolerances = data.get("tolerances", {})
        gui = data.get("gui", {})
        output_dir = Path(data.get("output_dir", "outputs"))
        if not output_dir.is_absolute():
            output_dir = ROOT / output_dir
        return cls(
            seed=seed if seed is not None else int(data.get("seed", FIXED_SEED)),
            output_dir=output_dir,
            boundary_sigma_px=float(kernel.get("boundary_sigma_px", 22.0)),
            boundary_gain=float(kernel.get("boundary_gain", 0.25)),
            protection_priority=float(kernel.get("protection_priority", 0.40)),
            seam_transition=int(kernel.get("seam_transition", 1)),
            seam_cost_gradient_weight=float(kernel.get("seam_cost_gradient_weight", 1.0)),
            seam_cost_boundary_weight=float(kernel.get("seam_cost_boundary_weight", 0.08)),
            seam_cost_protection_penalty=float(kernel.get("seam_cost_protection_penalty", 1.0e6)),
            seam_transition_penalty=float(kernel.get("seam_transition_penalty", 0.12)),
            center_tolerance_px=float(tolerances.get("center_displacement_px", 2.0)),
            phase_alignment_px=float(tolerances.get("phase_alignment_px", 2.0)),
            phase_excess_ratio=float(tolerances.get("phase_excess_ratio", 0.08)),
            key_offset_tolerance_px=float(tolerances.get("key_offset_px", 12.0)),
            phase_residual_max=float(tolerances.get("phase_residual_max", 0.45)),
            array_atol=float(tolerances.get("array_atol", 0.0)),
            gui_window=(int(gui.get("window_width", 1680)), int(gui.get("window_height", 980))),
            raw=data,
        )
