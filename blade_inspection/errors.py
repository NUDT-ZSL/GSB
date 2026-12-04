from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PipelineError(Exception):
    code: str
    message: str
    field_path: str | None = None
    region: str | None = None
    path_segment_index: int | None = None
    path_segment_id: str | None = None
    missing_versions: list[int] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.path_segment_index is not None and self.path_segment_id is None:
            self.path_segment_id = segment_id(self.path_segment_index)

    def as_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.field_path is not None:
            error["field_path"] = self.field_path
        if self.region is not None:
            error["region"] = self.region
        if self.path_segment_index is not None:
            error["path_segment_index"] = self.path_segment_index
            error["path_segment_id"] = segment_id(self.path_segment_index)
            self.path_segment_id = segment_id(self.path_segment_index)
        if self.path_segment_id is not None:
            error["path_segment_id"] = self.path_segment_id
        if self.missing_versions:
            error["missing_versions"] = self.missing_versions
        if self.details:
            error["details"] = self.details
        return error

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def segment_id(index: int) -> str:
    return f"S{index + 1:04d}"


class SchemaError(PipelineError):
    def __init__(self, field_path: str, message: str | None = None):
        super().__init__(
            code="E_SCHEMA",
            message=message or f"missing or invalid field: {field_path}",
            field_path=field_path,
        )


class GeometryError(PipelineError):
    def __init__(
        self,
        message: str,
        *,
        region: str | None = None,
        path_segment_index: int | None = None,
        field_path: str | None = None,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(
            code="E_GEOM",
            message=message,
            region=region,
            path_segment_index=path_segment_index,
            field_path=field_path,
            details=details or {},
        )


class VersionError(PipelineError):
    def __init__(
        self,
        message: str,
        *,
        missing_versions: list[int] | None = None,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(
            code="E_VERSION",
            message=message,
            missing_versions=missing_versions or [],
            details=details or {},
        )

