"""Shared business constants for the pottery analysis pipeline."""

MORPHOLOGY_FEATURES = ("length", "width", "height", "caliber", "base_diameter")

# Millimetre ranges used by the business rule and by the synthetic generator.
PHYSICAL_RANGES = {
    "length": (0.0, 500.0),
    "width": (0.0, 420.0),
    "height": (0.0, 520.0),
    "caliber": (0.0, 360.0),
    "base_diameter": (0.0, 260.0),
}

RELATIVE_DEVIATION_THRESHOLD = 0.50
ROBUST_Z_THRESHOLD = 3.50
MAD_NORMALIZATION = 1.4826
DENOMINATOR_FLOOR = 1.0e-12

ERROR_RANK_EXCEEDS_DIMENSION = "RANK_EXCEEDS_DIMENSION"
ERROR_INPUT_SCHEMA = "INPUT_SCHEMA_ERROR"
ERROR_COOCCURRENCE_ALIGNMENT = "COOCCURRENCE_ALIGNMENT_ERROR"
ERROR_INVALID_MATRIX = "INVALID_MATRIX_ERROR"
ERROR_INVALID_RANK_SEQUENCE = "INVALID_RANK_SEQUENCE"
ERROR_INVALID_CLUSTER_RANGE = "INVALID_CLUSTER_RANGE"
