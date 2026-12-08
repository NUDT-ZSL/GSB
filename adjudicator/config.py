"""Central constants, seed validation, paths and the coverage combo grid."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .errors import BizCode, BusinessError


# --- Fixed generation seed / sizes (task workspace, no external data) --------
MASTER_SEED = 20261209
SEED_MIN = 0
SEED_MAX = 2**31 - 1

N_MAIN_CLIPS = 3000
N_STRESS_CLIPS = 384
N_CLASSES = 6
STUDENTS_PER_CLASS = 5
N_STUDENTS = N_CLASSES * STUDENTS_PER_CLASS

FEATURE_DIM = 8
HIDDEN_DIM = 16
SCORER_SEED_OFFSET = 17
SCORER_SEED = MASTER_SEED + SCORER_SEED_OFFSET
ARRIVAL_SHUFFLE_STREAM = 0xA771
STEP_SHUFFLE_STREAM = 0x57E9

# --- Acceptance thresholds (from the task statement) -------------------------
SCORE_MISMATCH_TOL = 1e-6          # raw score abs diff that counts as mismatch
BATCHED_SCORE_TOL = 1e-5           # batched-collation vs per-clip certified
GRADE_CENTER = 50.0
GRADE_SCALE = 45.0                 # grade = 50 + 45*tanh(score) -> roughly [5,95]

GRAD_REL_TOL = 1e-4
SKIP_RATIO_LIMIT = 0.05
RECOVER_WINDOW_LIMIT = 3
SPIKE_GRAD_MAGNITUDE = 60000.0    # ~91.6% of float16 max finite (65504)
FP16_MAX_FINITE = 65504.0

TIME_LIMIT_SECONDS = 240.0         # optimization target for 3000-clip B4/W4 run
MEM_LIMIT_MB = 1200.0              # hard peak-RSS ceiling on CPU
PAD_TIME_RATIO_LIMIT = 1.35        # heavy-padding vs straight-padding completion
ARRIVAL_TIME_RATIO_LIMIT = 1.5     # out-of-order vs ordered arrival completion

LR = 0.05

DETERMINISM_FIELDS = ("scores", "grad_dev_list", "scale_sequence",
                      "skip_windows", "update_count")


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def default_data_dir() -> Path:
    return repo_root() / "data"


def default_reports_dir() -> Path:
    return repo_root() / "reports"


def validate_seed(seed) -> int:
    """Validate a seed parameter; raise the distinguished seed business code."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise BusinessError(
            BizCode.SEED_OUT_OF_RANGE,
            f"种子参数必须是整数，收到 {type(seed).__name__}: {seed!r}；"
            f"允许范围 [{SEED_MIN}, {SEED_MAX}]。",
            received=repr(seed), allowed_range=[SEED_MIN, SEED_MAX],
        )
    if seed < SEED_MIN or seed > SEED_MAX:
        raise BusinessError(
            BizCode.SEED_OUT_OF_RANGE,
            f"种子参数越界: {seed} 不在允许范围 [{SEED_MIN}, {SEED_MAX}] 内；"
            "请使用固定正整数种子后重试，组件不会沿用上一窗口状态继续推进。",
            received=seed, allowed_range=[SEED_MIN, SEED_MAX],
        )
    return seed


def grade_from_score(score: float) -> float:
    """Map the unbounded model score to a readable 0..100-style grade."""
    return GRADE_CENTER + GRADE_SCALE * math.tanh(float(score))


@dataclass(frozen=True)
class CoverageCombo:
    tag: str
    n_foot: int
    n_pad: int
    axis: str          # "ratio" | "share" | "straight"
    group: str         # "straight" | "heavy" | "grid"

    @property
    def pad_ratio(self) -> float:
        total = self.n_foot + self.n_pad
        return self.n_pad / total if total else 0.0

    @property
    def foot_pad_ratio(self) -> str:
        return f"1:{self.n_pad / self.n_foot:g}"


def build_coverage_combos() -> list[CoverageCombo]:
    """Grid covering effective:padding 1:1..1:8 and pad share 0%..70%.

    Ratio axis uses E=6 with P=6*r for r=1..8 (E:P = 1:r).
    Share axis uses E=10 and target pad shares 0/10/25/50/70 percent.
    Two extra pure-straight (P=0) long-foot combos anchor the timing baseline.
    """
    combos: list[CoverageCombo] = []
    for r in range(1, 9):
        e = 6
        p = 6 * r
        group = "heavy" if r >= 4 else "grid"
        combos.append(CoverageCombo(f"ratio_1_{r}_e{e}_p{p}", e, p, "ratio", group))
    for q in (0.0, 0.10, 0.25, 0.50, 0.70):
        e = 10
        p = int(round(q / (1.0 - q) * e)) if q < 1.0 else 0
        tag = f"share_{int(round(q * 100)):03d}_e{e}_p{p}"
        group = "heavy" if q >= 0.70 else ("straight" if q == 0.0 else "grid")
        combos.append(CoverageCombo(tag, e, p, "share", group))
    combos.append(CoverageCombo("straight_e12_p0", 12, 0, "straight", "straight"))
    return combos


COVERAGE_COMBOS = build_coverage_combos()
COVERAGE_REPLICAS = 6
N_COVERAGE_EXTRA = 7
N_COVERAGE = len(COVERAGE_COMBOS) * COVERAGE_REPLICAS + N_COVERAGE_EXTRA  # 97

# Matched-size timing groups (12 clips each): straight/no-pad vs heavy padding.
TIMING_STRAIGHT_TAGS = {"share_000_e10_p0", "straight_e12_p0"}
TIMING_HEAVY_TAGS = {"share_070_e10_p23", "ratio_1_8_e6_p48"}

# Class length/padding profiles that create the short-clip/high-pad shift risk
# described in the incident (C03 is the affected low-grade class).
CLASS_PROFILES = {
    "C01": {"e_range": (10, 18), "pad_share": (0.00, 0.15), "bias": 0.55},
    "C02": {"e_range": (8, 14),  "pad_share": (0.00, 0.30), "bias": 0.25},
    "C03": {"e_range": (3, 7),   "pad_share": (0.35, 0.70), "bias": -0.45},
    "C04": {"e_range": (6, 12),  "pad_share": (0.10, 0.40), "bias": 0.05},
    "C05": {"e_range": (5, 10),  "pad_share": (0.20, 0.55), "bias": -0.10},
    "C06": {"e_range": (4, 16),  "pad_share": (0.00, 0.60), "bias": 0.10},
}
CLASS_IDS = tuple(CLASS_PROFILES.keys())


def student_id(class_id: str, student_idx: int) -> str:
    return f"S_{class_id}_{student_idx:02d}"


def clip_sequence_number(clip_id: str) -> int:
    """Extract the numeric suffix of ids like CLIP-000123 / STRESS-0007."""
    digits = "".join(ch for ch in clip_id if ch.isdigit())
    return int(digits) if digits else abs(hash(clip_id)) % (SEED_MAX + 1)
