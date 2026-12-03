"""Structured error codes for ingestion and validation.

``E_DECODE`` covers corrupted/unreadable images or label files.
``E_SCHEMA`` covers missing or malformed fields and always carries the page
identifier and the dotted field path that failed validation.
"""

from __future__ import annotations


class ContractReviewError(Exception):
    """Base class for all structured review-pipeline errors."""

    code = "E_INTERNAL"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        page_id: str | None = None,
        field_path: str | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.page_id = page_id
        self.field_path = field_path

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": str(self),
            "page_id": self.page_id,
            "field_path": self.field_path,
        }


class DecodeError(ContractReviewError):
    """An image or label artifact could not be decoded."""

    code = "E_DECODE"


class SchemaError(ContractReviewError):
    """A required field is missing or has an invalid type/value."""

    code = "E_SCHEMA"
