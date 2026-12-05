from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


BUSINESS_CODES = {
    "WEIGHT_SUM_INVALID": 2,
    "DEPTH_OUT_OF_RANGE": 3,
    "MISSING_LIGHT": 4,
    "MISSING_MATERIAL": 5,
    "SCENE_SCHEMA_INVALID": 6,
    "RECORD_ALREADY_EXISTS": 7,
    "REPLAY_MISMATCH": 8,
    "REFERENCE_TRACER_FAILED": 9,
    "OUTPUT_WRITE_FAILED": 10,
}


@dataclass
class VerificationError(Exception):
    business_code: str
    message: str
    field: str | None = None
    location: str | None = None
    exit_code: int | None = None

    def __post_init__(self) -> None:
        super().__init__(self.message)
        if self.exit_code is None:
            self.exit_code = BUSINESS_CODES.get(self.business_code, 64)

    def to_diagnostic(self) -> dict[str, Any]:
        return {
            "ok": False,
            "business_code": self.business_code,
            "exit_code": self.exit_code,
            "field": self.field,
            "location": self.location,
            "message": self.message,
        }


def write_diagnostic(path: str | Path, error: VerificationError) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = error.to_diagnostic()
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
