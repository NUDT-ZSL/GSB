"""Business error types carrying the required error codes."""

from . import ERROR_HIER, ERROR_OP, ERROR_SNAPSHOT


class KernelError(Exception):
    code = "E_KERNEL"

    def __init__(self, message, node=None, details=None):
        super().__init__(message)
        self.message = message
        self.node = node
        self.details = details or {}

    def to_dict(self):
        return {
            "code": self.code,
            "message": self.message,
            "node": self.node,
            "details": self.details,
        }


class HierarchyError(KernelError):
    code = ERROR_HIER


class SnapshotError(KernelError):
    code = ERROR_SNAPSHOT


class OpError(KernelError):
    code = ERROR_OP
