from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_stratum(stratum: Mapping[str, Any], keys: Sequence[str]) -> str:
    return canonical_json([[key, str(stratum[key])] for key in keys])


def assign_arm(
    seed: Any,
    stratum_key: str,
    target_treatment_ratio: float,
    control_strategy: str,
    treatment_strategy: str,
) -> str:
    """Return an arm using a stable SHA-256 projection of the configured seed."""

    material = canonical_json({"seed": seed, "stratum": stratum_key}).encode("utf-8")
    digest = hashlib.sha256(material).digest()
    uniform = int.from_bytes(digest[:8], "big") / 18446744073709551616.0
    return treatment_strategy if uniform < target_treatment_ratio else control_strategy
