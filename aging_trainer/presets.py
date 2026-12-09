"""复核配置预设：覆盖种子、桶宽、乱序方案、重复比例的 8 组以上组合，
以及空批次、单页、全等高、全高补齐短页、页数少于微批次等边界。"""

from __future__ import annotations

from .config import Config

# 要求 5：改变种子、桶宽、乱序方案与重复投递比例的不少于 8 组配置。
MATRIX_PRESETS = [
    Config("P01_seed11_wide_dup005", seed=11, n_pages=240,
           bucket_scheme="wide", microbatch_size=8, accum_pages=16,
           delivery="shuffle", duplicate_fraction=0.05),
    Config("P02_seed23_narrow_dup01", seed=23, n_pages=300,
           bucket_scheme="narrow", microbatch_size=4, accum_pages=8,
           delivery="block_shuffle", duplicate_fraction=0.10),
    Config("P03_seed37_medium_inorder", seed=37, n_pages=256,
           bucket_scheme="medium", microbatch_size=16, accum_pages=32,
           delivery="in_order", duplicate_fraction=0.0),
    Config("P04_seed41_wide_dupheavy", seed=41, n_pages=320,
           bucket_scheme="wide", microbatch_size=8, accum_pages=16,
           delivery="duplicate_heavy", duplicate_fraction=0.25),
    Config("P05_seed53_narrow_shuffle", seed=53, n_pages=288,
           bucket_scheme="narrow", microbatch_size=16, accum_pages=16,
           delivery="shuffle", duplicate_fraction=0.15),
    Config("P06_seed67_medium_block", seed=67, n_pages=352,
           bucket_scheme="medium", microbatch_size=4, accum_pages=32,
           delivery="block_shuffle", duplicate_fraction=0.20),
    Config("P07_seed71_wide_dup03", seed=71, n_pages=272,
           bucket_scheme="wide", microbatch_size=16, accum_pages=8,
           delivery="shuffle", duplicate_fraction=0.30),
    Config("P08_seed83_medium_dupheavy", seed=83, n_pages=336,
           bucket_scheme="medium", microbatch_size=8, accum_pages=16,
           delivery="duplicate_heavy", duplicate_fraction=0.18),
    Config("P09_seed97_narrow_inorder", seed=97, n_pages=264,
           bucket_scheme="narrow", microbatch_size=4, accum_pages=8,
           delivery="in_order", duplicate_fraction=0.08),
]

# 要求 8：边界配置。
EDGE_PRESETS = [
    Config("E01_empty", seed=5, n_pages=0),
    Config("E02_single_page", seed=6, n_pages=1, microbatch_size=8,
           accum_pages=16),
    Config("E03_fewer_than_microbatch", seed=7, n_pages=3,
           microbatch_size=16, accum_pages=32),
    Config("E04_all_equal_length", seed=8, n_pages=48,
           short_page_fraction=0.0, high_padding_fraction=0.0,
           bucket_scheme="wide"),
    Config("E05_all_high_padding", seed=9, n_pages=40,
           short_page_fraction=0.0, high_padding_fraction=1.0,
           bucket_scheme="wide", microbatch_size=8, accum_pages=16),
]

ALL_PRESETS = MATRIX_PRESETS + EDGE_PRESETS

# 要求 4：最大档（不少于 20 万页）与最小档，用于耗时/内存界限。
MAX_SCALE_PRESET = Config(
    "MAX_200K", seed=20261209, n_pages=200_000,
    bucket_scheme="wide", microbatch_size=16, accum_pages=32,
    delivery="duplicate_heavy", duplicate_fraction=0.2,
)
MIN_SCALE_PRESET = Config(
    "MIN_50", seed=20261209, n_pages=50,
    bucket_scheme="wide", microbatch_size=16, accum_pages=32,
    delivery="duplicate_heavy", duplicate_fraction=0.2,
)


def get_preset(name: str) -> Config:
    for cfg in ALL_PRESETS + [MAX_SCALE_PRESET, MIN_SCALE_PRESET]:
        if cfg.name == name:
            return cfg
    raise KeyError(f"未知预设: {name}")
