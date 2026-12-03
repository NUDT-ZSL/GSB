"""Structured business errors used by the preprocessing kernel."""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from typing import Any


ERROR_CATEGORIES = {
    "E_INPUT_RANK": "input_shape",
    "E_EMPTY_BATCH": "input_shape",
    "E_EMPTY_FEATURE_DIM": "input_shape",
    "E_ALL_NAN_ROW": "input_value",
    "E_NONFINITE_VALUE": "input_value",
    "E_PARAMETER_LENGTH": "layernorm_parameter",
    "E_NONFINITE_PARAMETER": "layernorm_parameter",
    "E_INVALID_BLOCK_SIZE": "block_size",
    "E_BLOCK_SIZE_EXCEEDS_FEATURES": "block_size",
    "E_INVALID_PRECISION": "precision",
    "E_INVALID_EPS": "layernorm_parameter",
    "E_NONFINITE_RESULT": "numeric_result",
    "E_EMPTY_BLOCK_SIZE_LIST": "block_size",
    "E_CONFIG": "config",
}


@dataclass
class BusinessError(ValueError):
    """A failure that callers can handle without parsing free-form messages."""

    code: str
    message: str
    row: int | None = None
    feature: int | None = None
    block: int | None = None
    field: str | None = None
    detail: Any = None
    category: str = dataclass_field(init=False)

    def __post_init__(self) -> None:
        self.category = ERROR_CATEGORIES.get(self.code, "business")
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "category": self.category,
            "message": self.message,
        }
        if self.row is not None:
            payload["row"] = int(self.row)
        if self.feature is not None:
            payload["feature"] = int(self.feature)
        if self.block is not None:
            payload["block"] = int(self.block)
        if self.field is not None:
            payload["field"] = self.field
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload

    @classmethod
    def from_path(
        cls,
        code: str,
        message: str,
        *,
        row: int | None = None,
        feature: int | None = None,
        block: int | None = None,
        field: str | None = None,
        detail: Any = None,
    ) -> "BusinessError":
        return cls(
            code=code,
            message=message,
            row=row,
            feature=feature,
            block=block,
            field=field,
            detail=detail,
        )
