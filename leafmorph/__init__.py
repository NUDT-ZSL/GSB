"""Offline deterministic leaf morphology drawing pipeline."""

__all__ = ["run_pipeline", "verify_pipeline"]
__version__ = "1.0.0"


def run_pipeline(*args, **kwargs):
    from .pipeline import run_pipeline as _run_pipeline

    return _run_pipeline(*args, **kwargs)


def verify_pipeline(*args, **kwargs):
    from .pipeline import verify_pipeline as _verify_pipeline

    return _verify_pipeline(*args, **kwargs)

