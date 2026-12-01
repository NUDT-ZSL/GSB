"""Domain and validation error types carrying business error codes."""
from __future__ import annotations

from .config import ErrorCode


class GraphAuditError(Exception):
    """Base class for graph audit failures.

    Attributes
    ----------
    code:
        Business error code from :class:`ErrorCode`.
    node_id:
        Identifier of the operator/node that produced the error, when known.
    details:
        Machine-readable context (values, indices, shapes, ...).
    """

    def __init__(self, code: str, message: str, node_id: str | None = None,
                 details: dict | None = None):
        super().__init__(f"[{code}]" + (f" node={node_id}" if node_id else "")
                         + f" {message}")
        self.code = code
        self.node_id = node_id
        self.message = message
        self.details = details or {}

    def to_issue(self) -> dict:
        return {"code": self.code, "node_id": self.node_id,
                "message": self.message, "details": self.details}


class GraphValidationError(GraphAuditError):
    pass


class GraphDomainError(GraphAuditError):
    """Raised at evaluation time when an operator domain is violated."""

    def __init__(self, code: str, message: str, node_id: str | None = None,
                 details: dict | None = None):
        super().__init__(code, message, node_id, details)
