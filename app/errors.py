from __future__ import annotations

from typing import Any


class ServiceError(Exception):
    code = "service_error"
    status_code = 500

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if status_code is not None:
            self.status_code = status_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "error_code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class InvalidAudioError(ServiceError):
    code = "invalid_audio"
    status_code = 422

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)


class UnsupportedSampleRateError(ServiceError):
    code = "unsupported_sample_rate"
    status_code = 415

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)


class MissingDictionaryEntryError(ServiceError):
    code = "missing_dictionary_entry"
    status_code = 422

    def __init__(
        self, word: str, position: int, *, sentence_index: int = 0
    ) -> None:
        super().__init__(
            f"词典中缺少词条：{word!r}（字符位置 {position}）",
            details={
                "word": word,
                "position": position,
                "sentence_index": sentence_index,
                "reason": "target text contains a word absent from the phoneme lexicon",
            },
        )


class AssignmentNotFoundError(ServiceError):
    code = "assignment_not_found"
    status_code = 404


class JobNotFoundError(ServiceError):
    code = "job_not_found"
    status_code = 404


class InvalidThresholdsError(ServiceError):
    code = "invalid_thresholds"
    status_code = 422

