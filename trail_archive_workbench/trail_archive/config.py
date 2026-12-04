"""工作台路径与可调阈值配置。"""
from __future__ import annotations

import os
from pathlib import Path


WORKBENCH_ROOT = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("TRAIL_ARCHIVE_HOME", str(WORKBENCH_ROOT)))
DATA_DIR = ROOT / "data"
ASSETS_DIR = DATA_DIR / "assets"
SAMPLES_DIR = DATA_DIR / "samples"
BAD_FIXTURES_DIR = DATA_DIR / "bad_fixtures"
OUTPUT_DIR = ROOT / "output"
PAGES_DIR = OUTPUT_DIR / "pages"
REPORTS_DIR = OUTPUT_DIR / "reports"
REVIEW_DIR = OUTPUT_DIR / "review"
SEARCH_DIR = OUTPUT_DIR / "search"
VERIFY_DIR = OUTPUT_DIR / "verify"
DASHBOARD = OUTPUT_DIR / "dashboard.html"

MANIFEST_PATH = SAMPLES_DIR / "manifest.json"
PAPER_REF_PATH = ASSETS_DIR / "paper_texture_ref.png"
EXEMPLAR_SHEET_PATH = ASSETS_DIR / "stroke_exemplars.png"
EXEMPLAR_JSON_PATH = ASSETS_DIR / "stroke_exemplars.json"
VERDICTS_JSONL = REVIEW_DIR / "verdicts.jsonl"
LEDGER_MD = REVIEW_DIR / "review_ledger.md"
VERDICTS_SORTED_JSON = REVIEW_DIR / "verdicts_sorted.json"
ERROR_LIST_CSV = REPORTS_DIR / "separation_error_list.csv"
ERROR_LIST_JSON = REPORTS_DIR / "separation_error_list.json"
SEARCH_MANIFEST = SEARCH_DIR / "search_manifest.json"
SEARCH_LIBRARY = SEARCH_DIR / "library"
ACCEPTANCE_JSON = VERIFY_DIR / "acceptance_report.json"
ACCEPTANCE_MD = VERIFY_DIR / "acceptance_report.md"

PAGE_W = 1240
PAGE_H = 1754

SEAL_RED_RGB = (198, 40, 34)
INK_RGB = (27, 25, 23)
PAPER_BASE_RGB = (243, 238, 228)


class ReviewThresholds:
    """误差清单触发人工复核的具体指标阈值。"""

    break_count = 1            # 重建笔画断裂数 >= 1
    deleted_strokes = 1        # 疑似被误删笔画数 >= 1
    crossing_conf_mean = 0.90  # 交叉判定平均置信度低于该值
    ambiguous_ratio = 0.25      # 交叉区低置信像素占比
    seal_coverage_min = 0.004
    seal_coverage_max = 0.09
    text_coverage_min = 0.002
    text_coverage_max = 0.12
    bg_red_residual = 12.0      # 背景层印章区平均红度
    bg_crease_edge = 22.0       # 背景层折痕带梯度残差
    bg_mae_self = 10.0          # 背景修补区与纸张参考统计偏差
    lab_seed_min = 200          # 两类颜色种子像素下限


def ensure_dirs() -> None:
    for path in (
        DATA_DIR,
        ASSETS_DIR,
        SAMPLES_DIR,
        BAD_FIXTURES_DIR,
        OUTPUT_DIR,
        PAGES_DIR,
        REPORTS_DIR,
        REVIEW_DIR,
        SEARCH_DIR,
        VERIFY_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
