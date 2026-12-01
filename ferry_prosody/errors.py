from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    EMPTY_TEXT = "EMPTY_TEXT"
    INVALID_CONTEXT = "INVALID_CONTEXT"
    INVALID_WINDOW = "INVALID_WINDOW"
    DICTIONARY_INVALID = "DICTIONARY_INVALID"
    DICT_PHONEME_MISSING = "DICT_PHONEME_MISSING"
    PHONEME_FALLBACK = "PHONEME_FALLBACK"
    PHRASE_BOUNDARY_AMBIGUITY = "PHRASE_BOUNDARY_AMBIGUITY"
    WINDOW_UNREACHABLE = "WINDOW_UNREACHABLE"
    DURATION_CLOSURE_EXCEEDED = "DURATION_CLOSURE_EXCEEDED"
    INCREMENTAL_FULL_MISMATCH = "INCREMENTAL_FULL_MISMATCH"
    INCREMENTAL_SCOPE_FALLBACK = "INCREMENTAL_SCOPE_FALLBACK"
    INTERNAL_SENTENCE_ERROR = "INTERNAL_SENTENCE_ERROR"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(slots=True)
class Diagnostic:
    code: ErrorCode
    severity: Severity
    message: str
    recoverable: bool = True
    action: str = ""
    sentence_id: str | None = None
    syllable_index: int | None = None
    token_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["code"] = self.code.value
        result["severity"] = self.severity.value
        return result


def diagnostic(
    code: ErrorCode,
    severity: Severity,
    message: str,
    *,
    recoverable: bool = True,
    action: str = "",
    sentence_id: str | None = None,
    syllable_index: int | None = None,
    token_index: int | None = None,
) -> Diagnostic:
    return Diagnostic(
        code=code,
        severity=severity,
        message=message,
        recoverable=recoverable,
        action=action,
        sentence_id=sentence_id,
        syllable_index=syllable_index,
        token_index=token_index,
    )
