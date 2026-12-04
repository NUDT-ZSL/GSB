"""Pipeline error codes and a single structured exception type.

All input / storage failures raise :class:`StudioError` carrying a stable
machine-readable code so callers (CLI, tests) can branch on ``err.code``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


E_INPUT = "E_INPUT"          # missing / conflicting sample inputs
E_FORMAT = "E_FORMAT"        # unsupported bit depth / color mode
E_STORAGE = "E_STORAGE"      # write / read-back / integrity failure
E_STATE = "E_STATE"          # invalid pipeline stage ordering


@dataclass
class StudioError(Exception):
    code: str
    message: str
    locations: list[str] = field(default_factory=list)

    def __str__(self) -> str:  # pragma: no cover - trivial
        loc = ""
        if self.locations:
            loc = " @ " + ", ".join(self.locations)
        return f"[{self.code}] {self.message}{loc}"
