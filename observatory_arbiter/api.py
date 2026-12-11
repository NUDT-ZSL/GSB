"""Small embedding API for batch arbitration."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .arbiter import ArbitrationResult, Arbiter
from .loader import Bundle, load_bundle
from .models import PlatformSpec


def arbitrate(
    namespaces: str | Path | Mapping[str, Any] | PlatformSpec,
    requests: Any = None,
    events: Any = None,
    workloads: Any = None,
) -> ArbitrationResult:
    """Run one deterministic batch and return the full result object."""

    bundle = load_bundle(namespaces, requests, events, workloads)
    return Arbiter(bundle.platform).run(bundle=bundle)


def arbitrate_files(
    namespaces: str | Path,
    requests: str | Path | None = None,
    events: str | Path | None = None,
    workloads: str | Path | None = None,
) -> ArbitrationResult:
    return arbitrate(namespaces, requests, events, workloads)


def arbitrate_bundle(bundle: Bundle) -> ArbitrationResult:
    return Arbiter(bundle.platform).run(bundle=bundle)


def run_batch(*args: Any, **kwargs: Any) -> ArbitrationResult:
    """Compatibility alias for batch runners."""

    return arbitrate(*args, **kwargs)
