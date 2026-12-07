"""Business errors returned by the CLI and used by the Python API."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    """A recoverable, machine-readable pipeline error.

    ``component`` is populated for asset errors so an operator can immediately
    identify the malformed blendshape or mesh field.
    """

    code: str
    message: str
    component: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.component is not None:
            result["component"] = self.component
        if self.details:
            result["details"] = self.details
        return result


E_ASSET = "E_ASSET"
E_AUDIO = "E_AUDIO"
E_ANNOTATION = "E_ANNOTATION"
E_EMOTION = "E_EMOTION"
E_INPUT = "E_INPUT"
E_CONFIG = "E_CONFIG"
E_SNAPSHOT = "E_SNAPSHOT"
E_REPRO = "E_REPRO"
E_OUTPUT = "E_OUTPUT"
E_INTERNAL = "E_INTERNAL"
