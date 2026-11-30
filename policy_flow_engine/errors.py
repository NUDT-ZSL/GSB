"""Business error types used by the compiler."""

from __future__ import annotations

from dataclasses import dataclass


class InputDataError(Exception):
    """An error that belongs to one policy or one topology entry."""

    def __init__(self, code: int, entry_id: str, message: str, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.entry_id = entry_id
        self.message = message
        self.field = field

    def to_dict(self) -> dict:
        result = {
            "code": self.code,
            "entry_id": self.entry_id,
            "message": self.message,
        }
        if self.field:
            result["field"] = self.field
        return result


@dataclass(frozen=True)
class ErrorCode:
    POLICY_SCHEMA: int = 1001
    ADDRESS_GROUP_NOT_FOUND: int = 1002
    ADDRESS_GROUP_INVALID: int = 1003
    PORT_RANGE_REVERSED: int = 1004
    PORT_INVALID: int = 1005
    PROTOCOL_INVALID: int = 1006
    PRIORITY_TIE_NOT_DISTINGUISHABLE: int = 1007
    POLICY_ID_DUPLICATE: int = 1008
    ADDRESS_INVALID: int = 1009
    PRIORITY_INVALID: int = 1010
    ACTION_INVALID: int = 1011
    ADDRESS_GROUP_CYCLE: int = 1012
    TOPOLOGY_ENDPOINT_MISSING: int = 3001
    TOPOLOGY_NODE_INVALID: int = 3002
    TOPOLOGY_LINK_INVALID: int = 3003
    INPUT_FILE_INVALID: int = 4001
    SNAPSHOT_INVALID: int = 5001
    INTERNAL_INVARIANT: int = 9001


ERROR_CODES = ErrorCode()

