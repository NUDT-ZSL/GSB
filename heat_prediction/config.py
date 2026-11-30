"""Fixed configuration and deterministic conventions for the pipeline.

Every value that affects output is defined once here so that a fixed seed
fully determines the produced artifacts.
"""

from __future__ import annotations

from dataclasses import dataclass


# Observation / future windows (hours relative to each topic's first event).
EARLY_WINDOW_HOURS = 6.0
FUTURE_WINDOW_HOURS = 24.0

# Half-open time bins: bin_index = floor((t - t0) / width); boundary events at
# exactly a bin edge belong to the later bin. The last bin includes t == t0+W
# through the filter rule [t0, t0 + W], see dedup.
TIME_BIN_HOURS = (1.0, 2.0, 3.0, 6.0)
DECAY_HALF_LIFE_HOURS = 2.0
DECAY_LAMBDA = 0.6931471805599453 / DECAY_HALF_LIFE_HOURS

# Canonical vocabularies (training-batch reference口径).
PLATFORMS = ("P0", "P1", "P2", "P3")
CONTENT_TYPES = ("TEXT", "LNK", "VID", "PIC")

# Holdout-batch alias encodings (different platform batch / coding convention).
PLATFORM_ALIASES = {
    "P0": "plat-alpha",
    "P1": "plat-beta",
    "P2": "plat-gamma",
    "P3": "plat-delta",
}
CONTENT_ALIASES = {
    "TEXT": "text",
    "LNK": "link",
    "VID": "video",
    "PIC": "image",
}
# Deliberately inconsistent holdout values that must resolve to __UNK__.
UNKNOWN_HOLDOUT_VALUES = ("platform_x", "story", "clip", "UNKNOWN")

UNKNOWN_TOKEN = "__UNK__"
COLD_START_TOKEN = "COLD"

# Account generation.
LOG_FOLLOWER_MEAN = 9.0
LOG_FOLLOWER_SD = 2.2
FOLLOWER_CAP = 5_000_000
COLD_FOLLOWER_THRESHOLD = 50
COLD_ACTIVITY_THRESHOLD = 2

# Target encoding smoothing: TE = (sum_y + alpha * global_mean) / (n + alpha).
TE_ALPHA = 20.0
TE_FOLDS = 5

# Restricted pairwise cross features.
MAX_CROSS_FEATURES = 8
CROSS_MIN_GAIN_R2 = 0.001
CROSS_CV_FOLDS = 5

# Gradient boosted tree (fixed hyper-parameters; iteration count via early stop).
GBT_LR = 0.05
GBT_MAX_DEPTH = 3
GBT_MIN_SAMPLES_LEAF = 8
GBT_SUBSAMPLE = 0.85
GBT_MAX_ITER = 400
GBT_TOL = 1e-4
GBT_LOSS = "squared_error"
QUANTILE_ALPHA_LOW = 0.1
QUANTILE_ALPHA_HIGH = 0.9

# Permutation importance.
PERM_REPEATS = 10
TOP_ERROR_CASES = 10


@dataclass(frozen=True)
class BatchSpec:
    """Size and batch convention for a generated topic batch."""

    name: str
    n_topics: int
    use_aliases: bool
    inject_unknown: bool
    cold_fraction: float
    missing_fraction: float
    burst_fraction: float
    duplicate_fraction: float
    seed: int


DEFAULT_TRAIN_SPEC = BatchSpec(
    name="train",
    n_topics=240,
    use_aliases=False,
    inject_unknown=False,
    cold_fraction=0.08,
    missing_fraction=0.04,
    burst_fraction=0.10,
    duplicate_fraction=0.03,
    seed=20240101,
)

DEFAULT_HOLDOUT_SPEC = BatchSpec(
    name="holdout",
    n_topics=120,
    use_aliases=True,
    inject_unknown=True,
    cold_fraction=0.18,
    missing_fraction=0.09,
    burst_fraction=0.15,
    duplicate_fraction=0.03,
    seed=20240202,
)

