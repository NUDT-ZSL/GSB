"""Business error codes used by the buoy merge workbench."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class BusinessError(RuntimeError):
    """A failure that must be reported with a stable machine-readable code.

    ``adapter_id`` is populated whenever the failure can be attributed to a
    particular adapter declaration.  The CLI serialises this object as JSON so
    operators can see both the code and the offending adapter.
    """

    code: str
    message: str
    adapter_id: Optional[str] = None

    def __str__(self) -> str:
        suffix = f" adapter={self.adapter_id}" if self.adapter_id else ""
        return f"[{self.code}]{suffix} {self.message}"

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "adapter_id": self.adapter_id,
        }


E_ADAPTER_CONFIG = "E_ADAPTER_CONFIG"
E_ADAPTER_RANK = "E_ADAPTER_RANK"
E_ADAPTER_SCALE = "E_ADAPTER_SCALE"
E_ADAPTER_TARGET = "E_ADAPTER_TARGET"
E_ADAPTER_SHAPE = "E_ADAPTER_SHAPE"
E_ADAPTER_KEY = "E_ADAPTER_KEY"
E_BASE_DIM = "E_BASE_DIM"
E_LABEL_MISSING = "E_LABEL_MISSING"
E_BASE_DIFF_BUDGET = "E_BASE_DIFF_BUDGET"
E_MERGE_EMPTY = "E_MERGE_EMPTY"
E_RELOAD_MISMATCH = "E_RELOAD_MISMATCH"
E_ACCEPTANCE_FAILED = "E_ACCEPTANCE_FAILED"

