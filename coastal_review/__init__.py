"""Deterministic coastal segment multi-model review kernel."""

from __future__ import annotations

import os as _os

for _name in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    _os.environ.setdefault(_name, "1")

__version__ = "1.0.0"

RANDOM_SEED = 20261212

CLASS_ORDER = ("erosion", "accretion", "stable", "artificial")
CLASS_ZH = {
    "erosion": "侵蚀",
    "accretion": "淤积",
    "stable": "稳定",
    "artificial": "疑似人工改造",
}

CAUSE_MISSING = "missing_dominant"
CAUSE_OBSERVED = "observed_dominant"
CAUSE_WET_JUMP = "observed_wet_sand_jump"
CAUSE_WAVE_TIDE = "observed_wave_tide"
CAUSE_INDICATOR_CONFLICT = "observed_indicator_conflict"
CAUSE_RARE_STRUCTURE = "rare_artificial_structure"
CAUSE_BOUNDARY = "observed_boundary"

CAUSE_ZH = {
    CAUSE_MISSING: "缺测主导",
    CAUSE_OBSERVED: "观测值主导",
    CAUSE_WET_JUMP: "观测值主导-湿沙带跳变",
    CAUSE_WAVE_TIDE: "观测值主导-潮波扰动",
    CAUSE_INDICATOR_CONFLICT: "观测值主导-指标冲突",
    CAUSE_RARE_STRUCTURE: "稀有类-人工改造",
    CAUSE_BOUNDARY: "观测值主导-临界边界",
}
