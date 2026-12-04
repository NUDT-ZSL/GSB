"""Business error codes and the validation issue record."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


class GSBError(Exception):
    """Base class for expected kernel failures."""


class LedgerNotReady(GSBError):
    """Raised when a drill action runs before a successful ``load``."""


# Stable business error codes. They are persisted in validation_errors and
# printed by the CLI so duty engineers can grep/filter the ledger.
CODE_STREAM_ID_MISSING = "E_STREAM_ID_MISSING"
CODE_STREAM_FIVETUPLE_INCOMPLETE = "E_STREAM_FIVETUPLE_INCOMPLETE"
CODE_STREAM_IP_INVALID = "E_STREAM_IP_INVALID"
CODE_STREAM_PORT_INVALID = "E_STREAM_PORT_INVALID"
CODE_STREAM_PROTOCOL_INVALID = "E_STREAM_PROTOCOL_INVALID"
CODE_STREAM_PRIORITY_INVALID = "E_STREAM_PRIORITY_INVALID"
CODE_STREAM_BANDWIDTH_INVALID = "E_STREAM_BANDWIDTH_INVALID"
CODE_STREAM_BURST_INVALID = "E_STREAM_BURST_INVALID"
CODE_DUPLICATE_STREAM_ID = "E_DUPLICATE_STREAM_ID"

CODE_MEMBER_ID_MISSING = "E_MEMBER_ID_MISSING"
CODE_MEMBER_CAPACITY_INVALID = "E_MEMBER_CAPACITY_INVALID"
CODE_MEMBER_UTILIZATION_INVALID = "E_MEMBER_UTILIZATION_INVALID"
CODE_MEMBER_HEALTH_INVALID = "E_MEMBER_HEALTH_INVALID"
CODE_MEMBER_WEIGHT_INVALID = "E_MEMBER_WEIGHT_INVALID"
CODE_DUPLICATE_LINK_ID = "E_DUPLICATE_LINK_ID"

CODE_FAULT_LINK_UNKNOWN = "E_FAULT_LINK_UNKNOWN"
CODE_FAULT_TYPE_INVALID = "E_FAULT_TYPE_INVALID"

CODE_JSON_PARSE = "E_JSON_PARSE"
CODE_CONFIG_INVALID = "E_CONFIG_INVALID"


@dataclass
class Issue:
    """One rejected input entry. The ``ref_id`` always carries the stream or
    link identifier when it can be recovered, otherwise the source index."""

    code: str
    ref_type: str  # "stream" | "member" | "fault" | "file"
    ref_id: str
    message: str
    field: str = ""
    raw: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.raw is not None:
            data["raw"] = self.raw
        return data
