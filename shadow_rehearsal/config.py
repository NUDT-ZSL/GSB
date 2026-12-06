"""仓库路径与全局约定。"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = REPO_ROOT / "shadow_rehearsal"
SAMPLES_DIR = REPO_ROOT / "samples"
OUTPUT_DIR = REPO_ROOT / "output"
SCRIPTS_DIR = REPO_ROOT / "scripts"
TESTS_DIR = REPO_ROOT / "tests"

DEFAULT_SEED = 20261206
DEFAULT_SAMPLE_PATH = SAMPLES_DIR / f"shadow_sample_seed_{DEFAULT_SEED}.json"

# 增量/全量逐项比对的数值容差
COMPARE_REL_TOL = 1e-12
COMPARE_ABS_TOL = 1e-12

# 档位边界比较前的量化位数，消除浮点噪声；边界规则本身是预定且可复现的
BOUNDARY_SCORE_DIGITS = 6
