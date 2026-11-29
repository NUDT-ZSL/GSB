"""Deterministic execution-summary construction."""

from __future__ import annotations

import hashlib
import json
from typing import Iterable

from .request_model import Request


def build_output_summary(
    request: Request, version: str, ordered_group_ids: Iterable[str]
) -> dict[str, object]:
    """Build the logical inference output summary.

    Residency mode does not alter model weights or activations. The output
    therefore depends on the selected version, request fields and the logical
    layer groups, while residency hits/loads are reported separately.
    """

    groups = sorted(ordered_group_ids)
    payload = {
        "request_id": request.request_id,
        "version": version,
        "dataset_id": request.dataset_id,
        "field_digest": request.field_digest,
        "input_length": request.input_length,
        "expected_output_length": request.expected_output_length,
        "groups": groups,
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    group_digest = hashlib.sha256(
        "\n".join(groups).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "output_digest": f"sha256:{digest}",
        "output_length": request.expected_output_length,
        "selected_version": version,
        "group_fingerprint": group_digest,
    }
