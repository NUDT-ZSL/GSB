"""Business error codes shared by the CLI and the processing pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


EXIT_OK = 0
EXIT_PARAMETER = 2
EXIT_DATA = 3


@dataclass
class BusinessError(Exception):
    code: str
    category: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def exit_code(self) -> int:
        if self.category == "parameter":
            return EXIT_PARAMETER
        return EXIT_DATA

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "exit_code": self.exit_code,
            "message": self.message,
            "details": self.details,
        }

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def config_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E1000_CONFIG_INVALID", "parameter", message, details)


def unsupported_audio_format(message: str, **details: Any) -> BusinessError:
    return BusinessError("E1001_UNSUPPORTED_AUDIO_FORMAT", "parameter", message, details)


def invalid_detector_threshold(message: str, **details: Any) -> BusinessError:
    return BusinessError("E1002_INVALID_DETECTOR_THRESHOLD", "parameter", message, details)


def degenerate_detection(message: str, **details: Any) -> BusinessError:
    return BusinessError("E1003_DETECTOR_ALL_SAMPLES", "parameter", message, details)


def invalid_repair_parameter(message: str, **details: Any) -> BusinessError:
    return BusinessError("E1004_INVALID_REPAIR_PARAMETER", "parameter", message, details)


def turn_coverage_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E2001_TURN_COVERAGE_MISMATCH", "data", message, details)


def turn_record_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E2002_TURN_RECORD_INVALID", "data", message, details)


def wav_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E2003_WAV_UNREADABLE", "data", message, details)


def truth_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E2004_TRUTH_INCONSISTENT", "data", message, details)


def output_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E2005_OUTPUT_FAILED", "data", message, details)
