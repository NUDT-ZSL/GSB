"""固定配置：网格、观测季、schema 版本与裁决规则，全部离线可复算。"""

import os

SEED = 20261130
BASE_YEAR = 2015
N_SEASONS = 12
HOT_SEASONS = 2
SAVE_TERM_SEASONS = 2
SEASON_WINDOW_DAYS = 120

RA_BIN_WIDTH = 60.0
DEC_BIN_WIDTH = 45.0
OVERLAP_MARGIN = 1.0
RA_MIN = 0.0
RA_MAX = 360.0
DEC_MIN = -90.0
DEC_MAX = 90.0

FILTERS = ("u", "g", "r", "i", "z")
DETECTOR_CONFIGS = ("CCD-A", "CCD-B", "CCD-C")
SCHEMA_VERSIONS = ("v1", "v2", "v3")

MERGE_GENERATION = 1
PARTITION_OVERHEAD_BYTES = 4096
MEMBERSHIP_ROW_BYTES = 96

TARGET_FIELDS = (
    "ra",
    "dec",
    "filter",
    "exposure",
    "detector_config",
    "obs_ts",
)


def season_schema_version(season):
    if season <= 4:
        return "v1"
    if season <= 8:
        return "v2"
    return "v3"


def season_priority(season):
    """来源季优先级：季号越大优先级越高（越新的观测季裁决越优先）。"""
    return season


def is_cold_season(season, n_seasons=N_SEASONS, hot_seasons=HOT_SEASONS):
    return season <= n_seasons - hot_seasons


def season_window_start(season):
    from datetime import datetime

    return datetime(BASE_YEAR + season - 1, 2, 1, 0, 0, 0)


def default_out_dir():
    return os.path.join(os.getcwd(), "output")

