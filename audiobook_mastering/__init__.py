"""Deterministic audiobook dialogue/music mastering toolkit."""

from .gating import build_gates
from .masking import estimate_masking, stft, istft
from .mixing import mix_chapter, solve_gains
from .pipeline import (
    analyze_project,
    build_local_master,
    compare_masters,
    project_summary,
    validate_project,
    verify_remix,
)
from .project import (
    apply_pause_edit,
    array_sha256,
    build_chapter_annotations,
    chapter_accompaniment,
    generate_project,
    load_array,
    load_project,
    recompute_timeline,
    rewrite_timeline,
)
from .service import create_app

__all__ = [
    "apply_pause_edit",
    "analyze_project",
    "array_sha256",
    "build_local_master",
    "build_chapter_annotations",
    "build_gates",
    "chapter_accompaniment",
    "compare_masters",
    "create_app",
    "estimate_masking",
    "generate_project",
    "istft",
    "load_array",
    "load_project",
    "mix_chapter",
    "project_summary",
    "recompute_timeline",
    "rewrite_timeline",
    "solve_gains",
    "stft",
    "validate_project",
    "verify_remix",
]
