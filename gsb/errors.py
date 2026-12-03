"""Typed errors used by the command line and the analysis pipeline."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AnalysisError(Exception):
    """An error with a stable machine-readable code and field name."""

    code: str
    field: str
    detail: str

    def __str__(self) -> str:
        return f"{self.code} [{self.field}] {self.detail}"

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field, "detail": self.detail}


class ConfigError(AnalysisError):
    def __init__(self, field: str, detail: str) -> None:
        super().__init__("E_CONF", field, detail)


class ParameterError(AnalysisError):
    def __init__(self, field: str, detail: str) -> None:
        super().__init__("E_PARA", field, detail)


class EmptyCandidatesError(AnalysisError):
    def __init__(self, roll_id: str) -> None:
        super().__init__("E_EMPTY", "residual_threshold", f"卷 {roll_id} 未提取到候选异常块")


class RunError(AnalysisError):
    def __init__(self, field: str, detail: str) -> None:
        super().__init__("E_RUN", field, detail)
