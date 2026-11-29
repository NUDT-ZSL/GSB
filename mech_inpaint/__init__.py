"""Deterministic mechanical-component image inpainting toolkit.

Modules:
    generator    deterministic texture/component generator + ground truth
    structure    structure tensor, orientation field, local scale
    samples      annular sample patches around the defect mask
    synthesis    directional block-matching texture synthesis
    blending     multi-scale feather blending + boundary gradient/seam report
    structural   edge-continuation + anisotropic diffusion inpainting
    metrics      LBP / HOG chi-square distance and continuity score
    accuracy     ground-truth based precision report
    incremental  affected-region recompute with exact-consistency check
    server       stdlib http.server demo on 127.0.0.1
"""

__all__ = [
    "util",
    "generator",
    "structure",
    "samples",
    "synthesis",
    "blending",
    "structural",
    "metrics",
    "accuracy",
    "incremental",
    "server",
]
