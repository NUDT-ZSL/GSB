"""Business errors exposed by the audit command line interface."""

from __future__ import annotations


class AuditError(Exception):
    """An expected failure that must be reported with an E_AUDIT_ code."""

    def __init__(self, code: str, message: str, exit_code: int = 1) -> None:
        if not code.startswith("E_AUDIT_"):
            raise ValueError(f"invalid audit error code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class IntegrityError(AuditError):
    """Verification completed but the audited evidence is not trustworthy."""

    def __init__(self, message: str) -> None:
        super().__init__("E_AUDIT_INTEGRITY", message)
