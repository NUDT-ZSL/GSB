"""Shared constants and parameter contracts."""

from __future__ import annotations

SCHEMA_DATASET = "parkphoto-v1"
SCHEMA_RUN = "parkphoto-batch-v1"
SCHEMA_STATE = "parkphoto-state-v1"
SCHEMA_REPORT = "parkphoto-inspection-report-v1"

GROUP_ORDER = ("morning", "afternoon", "evening")
GROUP_TIME_RANGES = {
    "morning": (6, 11),
    "afternoon": (15, 18),
    "evening": (18, 23),
}

DEFAULT_WIDTH = 512
DEFAULT_HEIGHT = 384
DEFAULT_SEED = 20261129
DEFAULT_SUPERSAMPLE = 2

DEFAULT_PARAMETERS = {
    "semi_threshold": 0.50,
    "reflection_floor": 0.055,
    "semi_morph_radius": 0,
    "fg_threshold": 0.48,
    "fg_alpha_gain": 1.0,
    "hair_alpha_boost": 1.0,
    "splash_alpha_boost": 1.0,
    "edge_band": 6,
    "decontaminate_edges": True,
    "completion_radius": 5,
    "completion_texture_offset": 34,
    "completion_blend": 0.72,
    "hood_fill_radius": 7,
    "residue_suppression": 0.92,
    "preserve_hair": True,
    "preserve_splash": True,
}

INTEGER_PARAMETERS = {
    "semi_morph_radius",
    "edge_band",
    "completion_radius",
    "completion_texture_offset",
    "hood_fill_radius",
}

BOOLEAN_PARAMETERS = {
    "decontaminate_edges",
    "preserve_hair",
    "preserve_splash",
}

PARAMETER_RANGES = {
    "semi_threshold": (0.01, 0.99),
    "reflection_floor": (0.0, 0.5),
    "semi_morph_radius": (0, 8),
    "fg_threshold": (0.01, 0.99),
    "fg_alpha_gain": (0.2, 3.0),
    "hair_alpha_boost": (0.2, 3.0),
    "splash_alpha_boost": (0.2, 3.0),
    "edge_band": (0, 32),
    "completion_radius": (1, 24),
    "completion_texture_offset": (0, 96),
    "completion_blend": (0.0, 1.0),
    "hood_fill_radius": (0, 24),
    "residue_suppression": (0.0, 1.0),
}

PARAMETER_DEPENDENCIES = {
    "semi_threshold": ("transmission", "alpha", "completion", "composite"),
    "reflection_floor": ("transmission", "alpha", "completion", "composite"),
    "semi_morph_radius": ("transmission", "alpha", "completion", "composite"),
    "fg_threshold": ("alpha", "completion", "composite"),
    "fg_alpha_gain": ("alpha", "composite"),
    "hair_alpha_boost": ("alpha", "composite"),
    "splash_alpha_boost": ("alpha", "composite"),
    "edge_band": ("alpha", "composite"),
    "decontaminate_edges": ("completion", "composite"),
    "completion_radius": ("completion", "composite"),
    "completion_texture_offset": ("completion", "composite"),
    "completion_blend": ("completion", "composite"),
    "hood_fill_radius": ("alpha", "completion", "composite"),
    "residue_suppression": ("composite",),
    "preserve_hair": ("alpha", "composite"),
    "preserve_splash": ("alpha", "composite"),
}

QUALITY_LIMITS = {
    "semi_accuracy": 0.90,
    "semi_iou": 0.68,
    "foreground_edge_accuracy": 0.85,
    "foreground_edge_iou": 0.75,
    "foreground_alpha_mae": 0.06,
    "completion_anomaly_ratio": 0.005,
    "completion_min_confidence": 0.42,
    "hood_residue_ratio": 0.006,
    "splash_loss_ratio": 0.025,
    "hair_break_count": 2,
}
