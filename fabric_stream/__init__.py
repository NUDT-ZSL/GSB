"""Fabric archive stream reconstruction package (Python standard library only)."""

from .generator import DEFAULT_SEED, Corpus, generate_corpus, write_benchmark_corpus
from .parser import StreamParser, parse_bytes
from .schemes import SCHEME_NAMES, iter_scheme_chunks, split_positions

__version__ = "1.0.0"

__all__ = [
    "DEFAULT_SEED",
    "Corpus",
    "generate_corpus",
    "write_benchmark_corpus",
    "StreamParser",
    "parse_bytes",
    "SCHEME_NAMES",
    "iter_scheme_chunks",
    "split_positions",
]
