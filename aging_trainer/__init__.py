"""纸质老化判定微批次训练与复核框架。"""

from .config import Config, BUCKETS, DELIVERY_SCHEMES, TOLERANCES
from .rng import SplitMix64, stable_fingerprint
from .corpus import Corpus, Pages, build_corpus

__all__ = [
    "Config",
    "BUCKETS",
    "DELIVERY_SCHEMES",
    "TOLERANCES",
    "SplitMix64",
    "stable_fingerprint",
    "Corpus",
    "Pages",
    "build_corpus",
]
