"""Float16 loss-scaling / overflow accounting layer.

This mirrors the state machine of ``torch.amp.GradScaler`` (scale used for the
loss backward, fp16 representability/finite probe on the scaled gradients,
skip-on-overflow, backoff, growth after a run of clean windows) while keeping
every decision explicit and serializable for the window ledger.

The audited parameter gradients themselves stay in fp32 master storage; the
probe performs a real ``torch.float16`` cast so that gradient magnitudes near
the float16 maximum (65504) produce genuine overflow events.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Mapping

import torch

from .config import FP16_MAX_FINITE


OVERFLOW_FP16 = "FP16_SCALED_GRAD_OVERFLOW"
OVERFLOW_NONFINITE = "NON_FINITE_SCALED_GRADIENT"


@dataclass
class OverflowProbe:
    overflow: bool
    reason: str | None
    max_abs_scaled_grad: float
    offending_param: str | None
    fp16_max_finite: float = FP16_MAX_FINITE
    fp16_cast_nonfinite: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class LossScaler:
    """Deterministic AMP-style loss scaler with per-window accounting."""

    def __init__(
        self,
        init_scale: float = 1024.0,
        growth_factor: float = 2.0,
        backoff_factor: float = 0.5,
        growth_interval: int = 16,
        scale_max: float = 32768.0,
    ):
        if init_scale <= 0 or growth_factor <= 1 or not (0 < backoff_factor < 1):
            raise ValueError("invalid LossScaler parameters")
        self.scale = float(init_scale)
        self.init_scale = float(init_scale)
        self.growth_factor = float(growth_factor)
        self.backoff_factor = float(backoff_factor)
        self.growth_interval = int(growth_interval)
        self.scale_max = float(scale_max)
        self.growth_tracker = 0
        self.overflow_count = 0

    def probe(self, scaled_grads: Mapping[str, torch.Tensor]) -> OverflowProbe:
        """Inspect scaled gradients (``p.grad`` after scaled-loss backward).

        Two independent overflow signals are checked:
        1. non-finite fp32 gradients (NaN/Inf from the autograd chain);
        2. values whose real float16 cast becomes non-finite, i.e. the scaled
           gradient exceeds the float16 representable range.
        """
        worst_abs = 0.0
        worst_param = None
        fp16_nonfinite = False
        fp32_nonfinite = False
        for name, grad in scaled_grads.items():
            if grad is None or grad.numel() == 0:
                continue
            if not bool(torch.isfinite(grad).all()):
                fp32_nonfinite = True
            max_abs = float(grad.detach().abs().max().item())
            if max_abs > worst_abs:
                worst_abs = max_abs
                worst_param = name
            cast16 = grad.detach().to(torch.float16)
            if not bool(torch.isfinite(cast16).all()):
                fp16_nonfinite = True
        if fp32_nonfinite:
            return OverflowProbe(True, OVERFLOW_NONFINITE, worst_abs,
                                 worst_param, fp16_cast_nonfinite=fp16_nonfinite)
        if fp16_nonfinite:
            return OverflowProbe(True, OVERFLOW_FP16, worst_abs, worst_param,
                                 fp16_cast_nonfinite=True)
        return OverflowProbe(False, None, worst_abs, worst_param)

    def after_window(self, overflow: bool) -> tuple[float, float]:
        """Advance the scale state machine after a window decision.

        Returns ``(scale_used, scale_after)``.  On overflow the scale is backed
        off and the growth counter resets; on a clean window the counter grows
        and the scale is multiplied after ``growth_interval`` clean windows.
        """
        scale_used = self.scale
        if overflow:
            self.overflow_count += 1
            self.scale = max(1.0, self.scale * self.backoff_factor)
            self.growth_tracker = 0
        else:
            self.growth_tracker += 1
            if self.growth_tracker >= self.growth_interval:
                self.scale = min(self.scale_max, self.scale * self.growth_factor)
                self.growth_tracker = 0
        return scale_used, self.scale

    def state(self) -> dict:
        return {
            "scale": self.scale,
            "init_scale": self.init_scale,
            "growth_factor": self.growth_factor,
            "backoff_factor": self.backoff_factor,
            "growth_interval": self.growth_interval,
            "scale_max": self.scale_max,
            "growth_tracker": self.growth_tracker,
            "overflow_count": self.overflow_count,
        }
